"""확정 `scenes.json` + `project.json` → 최종 mp4·정지 프레임의 입구 (PRD 6.3·7.7, 이슈 #19·#177).

**그리는 것은 장면 페이지이고**(`html_renderer`, 영상 스펙 v2) 이 모듈은 렌더러가 무엇이든 같아야 하는
것을 소유한다 — 캔버스 규격, 장면 경계의 프레임 정렬, 사람이 얹은 장면 편집, 오디오 체인과 인코딩
명령, 돌고 있는 ffmpeg의 표. FFmpeg에는 인코딩·오디오·`ffprobe`만 남았다 (#108 7.1, #177에서
D1의 `drawtext`·`drawbox`·`gradients`·`zoompan` 그리기 코드를 지웠다).

- **입력은 `project.json`이다.** 오디오·출력 규격·테마를 config에서 다시 읽지 않는다 — 값을 정하는
  경로가 둘이 되면 앱(#26)이 편집한 프로젝트와 CLI 렌더가 갈린다 (PRD 7.10). `scenes.json`을 함께
  받는 이유는 프로젝트가 장면 배열을 복사하지 않기 때문이다 (7.4.1).
- **프레임 경계 정렬은 이 모듈이 소유한다** (`align`). `duration`은 밀리초 자리 실수이고 30fps 한
  프레임은 33.33ms라, 장면 시작 시각을 각자 누적하면 그림과 소리의 경계가 갈린다.
- **오디오 스트림은 항상 정확히 하나다.** 낭독 장면이 없어도 무음 트랙을 넣고, 효과음이 얹혀도
  믹스 결과가 하나로 나온다 — 필터 체인은 `audio_mix`가 만들고 이 모듈은 명령에 옮겨 담는다.
- **이 단계도 타입을 모른다.** 장면 필드를 해석하는 것은 장면 스크립트다 (PRD 7.4.1).
"""

from __future__ import annotations

import logging
import subprocess
import tempfile
import threading
from collections.abc import Callable, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any, NamedTuple

from . import PACKAGE_LOGGER, audio_mix
from .audio_mix import AudioChain, AudioMixError
from .schemas.project import (
    DEFAULT_MUSIC_DUCK,
    DEFAULT_MUSIC_DUCK_FADE_SEC,
    DEFAULT_MUSIC_VOLUME,
    DEFAULT_VOICE_VOLUME,
)
from .schemas.scenes import FORMATS, scenes_format

LOGGER = logging.getLogger(f"{PACKAGE_LOGGER}.video_renderer")

@dataclass(frozen=True)
class Canvas:
    """화면 형식 하나의 캔버스 크기와 출력 파일명."""

    width: int
    height: int
    output: str


CANVASES: dict[str, Canvas] = {
    "short": Canvas(1080, 1920, "final_short.mp4"),
    "long": Canvas(1920, 1080, "final_long.mp4"),
}
"""형식 → 캔버스·파일명 (PRD 6.2 표·6.3·14.1 "롱폼", 이슈 #150).

**이 표가 그 대응의 유일한 자리다.** 출력 파일명을 문자열로 적는 코드를 다른 곳에 두지 않는다 —
파일명은 `project.json`의 `render.output`을 지나 읽는다. 키는 `schemas/scenes.FORMATS`와 같아야
하고(아래 확인), 형식이 무엇인지는 `scenes.json`이 든다(`scenes_format`).

값은 `project.json`의 `render` 섹션에 옮겨 담기고(`project.build`) 렌더는 그 파일에서 읽는다.
초기 상태의 값이지 렌더가 강제하는 값이 아니다 — 앱이 해상도를 바꾸면 바뀐 값으로 렌더된다.
"""

if set(CANVASES) != set(FORMATS):  # pragma: no cover - 계약과 표가 갈렸을 때만 걸린다
    raise RuntimeError(f"CANVASES의 키 {sorted(CANVASES)}가 형식 {sorted(FORMATS)}와 다르다")

FPS = 30

CANVAS_WIDTH = CANVASES["short"].width
CANVAS_HEIGHT = CANVASES["short"].height
OUTPUT_NAME = CANVASES["short"].output
"""세로 쇼츠의 값. 형식을 따지지 않는 테스트·호출부의 편의이고 새 값이 아니다."""


def describe(project: Mapping[str, Any]) -> str:
    """로그에 적는 출력 규격 한 줄 (`1080x1920 30fps`). `project.json`에서 읽는다."""
    spec = project.get("render", {})
    return f"{spec.get('width')}x{spec.get('height')} {spec.get('fps')}fps"


def canvas_for(scenes: Mapping[str, Any]) -> Canvas:
    """`scenes.json`의 형식 → 캔버스. `format`이 없으면 세로 쇼츠다."""
    return CANVASES[scenes_format(scenes)]

PREVIEW_NAME = "scene-{index:03d}.png"
"""프리뷰 프레임 파일명. **장면 인덱스로 매긴다** — 세그먼트 오디오(`segment_path`)와 같은
규칙이라 어느 장면의 그림인지가 파일명에서 드러난다."""

CRF = 20
"""libx264 품질. **config 키가 아니다** — 파일 크기보다 글자 경계가 중요해서 기본값 23보다 한 단계
올려 잡았다. 실측으로 고른 값은 아니므로 글자 외곽이 뭉개지면 이 값부터 본다."""

COMMAND_LINE_LIMIT = 32_000
"""이 길이를 넘는 명령은 필터 그래프를 파일로 넘긴다 (#152, `_spill_filtergraph`).

**Windows `CreateProcess`의 명령줄 상한이 32,767자다.** 넘기면 `Popen`이 **`FileNotFoundError`
(WinError 206)**를 내 "ffmpeg를 찾을 수 없다"로 보인다 — 원인이 설치처럼 보이지만 길이다. 그리기
필터가 있던 때(D1)는 롱폼에서 넘었고, #177 뒤에 남은 그래프는 오디오 체인(효과음·ducking)뿐이라
장면 수에 비례하지만 훨씬 짧다 — 실측은 `_spill_filtergraph`. 상한 아래 767자는 여유다.
"""

_AUDIO_BITRATE = "192k"
"""출력 오디오 비트레이트. 샘플레이트·레이아웃은 `audio_mix`가 소유한다 — 효과음을 섞는 쪽이
입력 규격을 맞추므로(#23) 같은 값이 두 모듈에 있으면 한쪽만 바뀔 수 있다."""

class RenderError(Exception):
    """최종 영상을 만들 수 없다.

    **사람이 읽는 문구와 기계가 낸 원문을 갈라 둔다** (#30). 앱의 실패 카드가 둘을 다르게
    그리므로(원인은 본문, 원문은 `mono`) 한 문자열에 섞으면 화면에서 다시 갈라야 하고,
    그 분리는 문구를 다듬는 순간 깨진다 (D2 확정 스펙 3.3).
    """

    def __init__(self, message: str, *, raw: str = "") -> None:
        super().__init__(message)
        self.raw = raw
        """ffmpeg stderr처럼 그대로 복사해야 쓸모가 있는 값. 없으면 빈 문자열이다."""


@dataclass(frozen=True)
class Timeline:
    """프레임 경계에 맞춘 장면 배치.

    장면 하나의 길이를 프레임 수로 바꾸고, 시작 시각을 그 누계에서 낸다. `duration`을 직접
    더하지 않는 이유는 밀리초 자리 실수의 누계가 프레임 경계와 어긋나기 때문이다.
    """

    fps: int
    frames: tuple[int, ...]
    """장면별 프레임 수. 순서는 `scenes.json`의 장면 배열과 같다."""

    @property
    def total_frames(self) -> int:
        return sum(self.frames)

    @property
    def total_sec(self) -> float:
        return self.total_frames / self.fps

    @property
    def starts(self) -> tuple[float, ...]:
        """장면별 시작 시각(초). 영상 시작 기준이고 프레임 경계 위에 있다.

        각자 `duration`을 다시 누적하면 같은 장면의 경계가 쓰는 곳마다 갈린다.
        """
        starts: list[float] = []
        elapsed = 0
        for count in self.frames:
            starts.append(elapsed / self.fps)
            elapsed += count
        return tuple(starts)

    def span(self, index: int) -> tuple[float, float]:
        """장면 하나의 (시작, 끝) 시각.

        끝은 **다음 장면의 시작과 정확히 같은 값이다** — `start + frames/fps`로 따로 계산하면
        부동소수점 표현이 갈려 구간 사이에 틈이 생길 수 있다.
        """
        starts = self.starts
        end = starts[index + 1] if index + 1 < len(starts) else self.total_sec
        return starts[index], end

    @property
    def frame_spans(self) -> tuple[tuple[int, int], ...]:
        """장면별 (시작 프레임, 끝 프레임). 끝은 다음 장면의 시작과 같다.

        **장면 페이지(`html_renderer.payload`)와 오디오 체인(`audio_mix`)이 함께 쓰는 값이다** —
        그림과 소리가 같은 프레임 경계를 본다.
        """
        spans: list[tuple[int, int]] = []
        elapsed = 0
        for count in self.frames:
            spans.append((elapsed, elapsed + count))
            elapsed += count
        return tuple(spans)


def scene_key(value: Mapping[str, Any]) -> tuple[str, Any]:
    """오버라이드 항목과 장면을 짝짓는 키 — `(role, question_id)` (PRD 14.1).

    **장면 인덱스가 아니다.** 인덱스는 문제를 추가·삭제하면 밀리고, 그러면 사람이 조정한
    값이 다른 장면에 붙는다 (#28이 새 문제 번호에서 같은 함정을 밟았다).

    장면과 오버라이드 양쪽에 쓴다 — 두 어휘가 `scenes.json`의 공통 필드라 같은 함수로
    읽힌다. 재생성(#77)이 가리킬 장면이 없어진 항목을 정리할 때도 이 키를 쓴다.
    """
    return (str(value["role"]), value.get("question_id"))


def apply_scene_overrides(
    project: Mapping[str, Any], scenes: Mapping[str, Any]
) -> Mapping[str, Any]:
    """사람이 얹은 장면 편집을 반영한 장면 목록 사본 (#82, #83, PRD 14.1).

    **`align()`보다 먼저, 확정 검증보다 나중에 부른다.** 낭독보다 짧은 길이는
    `validate_scenes_final`이 거부하는 값이므로(그래서 `scenes.json`에 쓸 수 없다) 검증을
    지난 뒤에 얹어야 하고, 프레임 정렬은 여전히 `align()` 하나가 소유해야 하므로 그 앞이다.

    얹는 것은 둘이다 — 길이(`duration`, #82)와 자막 문구(`text`, #83). **두 값이 오버라이드 항목
    하나에 함께 있다** (PRD 14.1). 텍스트 오버레이(`overlays`, #83)는 D1 그리기 코드와 함께 지웠다
    (#177) — 옛 `project.json`의 그 칸은 읽을 때 버린다(`schemas.project.drop_retired`).

    얹을 것이 없으면 **받은 객체를 그대로 돌려준다** — 사본을 만들면 오버라이드가 없는
    경로에서도 장면 배열이 두 벌 생긴다.

    Args:
        project: `project.json` 내용. `render.scene_overrides`를 읽는다.
        scenes: 확정 `scenes.json` 내용.

    Returns:
        얹은 값이 갈린 장면 목록. 원본은 바뀌지 않는다.
    """
    overrides = project.get("render", {}).get("scene_overrides") or []
    if not overrides:
        return scenes

    pending = {scene_key(item): item for item in overrides}
    applied: list[dict[str, Any]] = []
    for scene in scenes["scenes"]:
        override = pending.pop(scene_key(scene), None)
        edits = _scene_edits(override)
        applied.append(dict(scene) if not edits else {**scene, **edits})

    # **남은 오버라이드를 조용히 버리지 않는다.** 문제를 지우면 그 문제의 오버라이드가 가리킬
    # 장면이 없어지고, 그 상태로 렌더가 도는 것은 정상이지만(#77이 정리한다) 왜 값이 반영되지
    # 않았는지는 로그에 남아야 한다.
    for role, question_id in pending:
        LOGGER.warning(
            "가리키는 장면이 없는 scene_overrides — role=%s question_id=%s", role, question_id
        )
    return {**scenes, "scenes": applied}


def _scene_edits(override: Mapping[str, Any] | None) -> dict[str, Any]:
    """오버라이드 항목 하나가 장면에 갈아 끼우는 값 (`schemas/project.OVERRIDE_EDITS`).

    **없는 키는 손대지 않는다.** 항목 하나에 둘이 함께 있을 수 있고 그중 일부만 얹힌 상태가
    정상이다 — 길이만 고친 장면에 빈 문구가 들어가면 그 장면의 문구가 사라진다.
    """
    if not override:
        return {}
    edits: dict[str, Any] = {}
    if "duration" in override:
        edits["duration"] = float(override["duration"])
    if "text" in override:
        edits["text"] = str(override["text"])
    return edits


def align(scenes: Mapping[str, Any], *, fps: int = FPS) -> Timeline:
    """확정 장면 목록을 프레임 경계에 맞춘다.

    `frames_i = round(duration_i * fps)` / `start_i = sum(frames_0..i-1) / fps`.

    Raises:
        RenderError: `fps`가 1 미만이거나 확정되지 않은 장면 목록일 때.
    """
    if fps < 1:
        raise RenderError(f"fps는 1 이상이어야 한다. 받은 값: {fps}")

    frames: list[int] = []
    for index, scene in enumerate(scenes["scenes"]):
        duration = scene.get("duration")
        if duration is None:
            raise RenderError(
                f"scenes[{index}]: duration이 없다 — 타임라인 확정을 거치지 않은 장면 목록이다"
            )
        count = round(float(duration) * fps)
        if count < 1:
            # 반 프레임보다 짧은 장면. 0프레임이면 다음 장면과 시작 시각이 같아져 빈 구간이 된다.
            LOGGER.warning(
                "scenes[%d](%s): %.3f초는 %dfps에서 한 프레임보다 짧다 — 한 프레임으로 늘린다",
                index,
                scene["role"],
                float(duration),
                fps,
            )
            count = 1
        frames.append(count)

    return Timeline(fps=fps, frames=tuple(frames))


class RenderProgress(NamedTuple):
    """렌더가 어디까지 왔는가 (#30).

    **퍼센트도 남은 시간도 여기 없다.** 그 둘은 화면의 표현이고(D2 확정 스펙 3.3), 이 모듈이
    아는 것은 프레임 수와 그것이 어느 장면인지다 — 총 프레임은 `align()`의 지식이다.
    """

    frame: int
    """인코더에 넘긴 프레임 수."""

    total_frames: int
    """프레임 정렬 총 프레임 수 (`Timeline.total_frames`)."""

    scene_index: int
    """`frame`이 속한 장면. 마지막 프레임을 넘어선 보고는 마지막 장면으로 잡는다."""


ProgressHook = Callable[[RenderProgress], None]

_ACTIVE: dict[subprocess.Popen[Any], Path] = {}
_ACTIVE_LOCK = threading.Lock()
"""돌고 있는 렌더 프로세스 → 그것이 쓰고 있는 임시 파일. `kill_active()`가 이 표를 본다.

**값이 최종 경로가 아니라 임시 경로인 이유는 죽인 뒤에 치울 것이 그것이기 때문이다** (#36).
최종 파일은 렌더가 성공했을 때만 그 자리에 놓이므로, 죽은 렌더가 남기는 것은 항상 임시
파일 하나다.
"""

_KILL_WAIT_SEC = 5.0
"""죽인 ffmpeg가 실제로 끝나기를 기다리는 시간. **Windows는 열려 있는 파일을 지우지 못하므로**
이것을 기다리지 않으면 임시 파일이 run 디렉터리에 남는다 (#36)."""


def kill_active() -> int:
    """돌고 있는 ffmpeg를 죽이고 그 개수를 돌려준다 (#30).

    **앱 백엔드가 종료될 때 필요하다.** 렌더는 daemon 스레드에서 돌아 stdin EOF로 백엔드가
    끝날 때 그 스레드는 그냥 사라지는데, **자식 ffmpeg는 남아 최종 mp4를 계속 쓴다** —
    사용자가 앱을 닫은 뒤에 완성되는 파일이고, 그것을 앱이 만들었다고 말할 방법도 없다.
    호출부는 `api.serve`의 `atexit`이다.

    CLI에는 필요 없다 — 그쪽은 `render()`를 부른 스레드가 곧 프로세스이고, 죽으면 stdin 파이프가
    닫혀 ffmpeg도 끝난다.

    **죽인 렌더의 임시 파일도 치운다** (#36). 최종 파일은 성공했을 때만 놓이므로 여기서
    잘린 최종 mp4가 생기지는 않지만, 앱을 렌더 중에 닫는 것은 정상 사용이라
    치우지 않으면 run 디렉터리에 임시 파일이 쌓인다.
    """
    with _ACTIVE_LOCK:
        running = list(_ACTIVE.items())
    for process, staged in running:
        if process.poll() is None:
            process.kill()
            with suppress(subprocess.TimeoutExpired):
                process.wait(timeout=_KILL_WAIT_SEC)
        _discard(staged)
    return len(running)


def _discard(staged: Path) -> None:
    """임시 파일을 치운다. **지우지 못해도 렌더 결과를 바꾸지 않는다.**

    지우지 못하는 경우는 하나다 — 죽인 ffmpeg가 아직 파일을 열고 있는 Windows. 그때 남는
    것은 최종 산출물과 이름이 다른 임시 파일이라 성공한 결과물로 오인되지 않는다 (#36).
    """
    with suppress(OSError):
        staged.unlink(missing_ok=True)


def render(
    project: Mapping[str, Any],
    scenes: Mapping[str, Any],
    *,
    run_dir: Path,
    on_progress: ProgressHook | None = None,
) -> Path:
    """최종 mp4(`render.output`)를 만들고 그 경로를 돌려준다.

    **제자리에 쓰지 않는다** (#36). 임시 파일에 인코딩하고 성공했을 때만 바꿔 끼우므로,
    실패하거나 도중에 죽어도 잘린 mp4가 남지 않는다 — 이전 성공본이 있으면 그것이 그대로 남는다.

    그리는 것은 `html_renderer`다(#177에서 기본이자 유일한 경로가 됐다). 입구를 이 모듈에 남긴
    이유는 생성·이어 돌리기·재생성·앱 백엔드가 모두 이 이름을 부르기 때문이다.

    Args:
        project: `project.json` 내용. 오디오·출력 규격·테마를 여기서 읽는다.
        scenes: `scenes.json` 내용. **확정 상태여야 한다** — 초안의 목표치로 렌더하면
            영상 길이가 `voice.mp3`와 어긋난다.
        run_dir: 이번 run의 출력 디렉터리. 상대 경로의 기준이다.
        on_progress: 진행 상황을 받는 훅 (#30).

    Raises:
        RenderError: playwright·Chromium·FFmpeg가 없거나 렌더가 실패했을 때.
        SchemaError: 장면 목록이 확정 상태가 아닐 때.
    """
    # 순환 import를 피해 여기서 부른다 — `html_renderer`가 이 모듈의 타임라인·오디오·인코딩
    # 명령을 쓴다 (#174).
    from . import html_renderer

    return html_renderer.render(project, scenes, run_dir=run_dir, on_progress=on_progress)


def _scene_at(frame: int, timeline: Timeline) -> int:
    """프레임 번호 → 장면 인덱스. 마지막을 넘어선 값은 마지막 장면이다.

    **`frame`은 "지금까지 넘긴 개수"라 1부터 센다.** 그대로 구간에 대면 장면 경계에서
    다음 장면이 한 프레임 일찍 보고되므로 1을 뺀다.
    """
    position = max(0, frame - 1)
    for index, (start, end) in enumerate(timeline.frame_spans):
        if start <= position < end:
            return index
    return max(0, len(timeline.frames) - 1)


def build_audio(
    project: Mapping[str, Any],
    scenes: Mapping[str, Any],
    *,
    timeline: Timeline,
    run_dir: Path,
) -> AudioChain:
    """낭독 위에 효과음과 배경음악을 얹는 오디오 체인 (#23, #35). 시각은 `audio_mix`가 소유한다.

    **게인들을 `project.json`에서 읽는다.** config를 다시 열지 않는다 — 앱(#81)이 트랙 볼륨을 편집하면 CLI 렌더가 그 값으로 돌아야 한다 (PRD 7.10).

    Args:
        run_dir: 배경음악 경로의 기준 (#35). **기본값을 두지 않는다** — 없으면 음악을 건너뛰게
            하면 인자를 빠뜨린 호출부가 음악 없는 결과를 조용히 받는다.

    Raises:
        RenderError: `sfx` 이름이 번들에 없거나, 게인 값이 계약 밖이거나, 음악 파일의 형식·
            경로가 잘못됐을 때. **인코딩을 시작하기 전에 걸린다.**
    """
    try:
        return audio_mix.build(
            scenes,
            timeline.frame_spans,
            fps=timeline.fps,
            sfx_volume=_audio_number(project, "sfx_volume"),
            # **없으면 기본값이다** (#81). 이 필드가 생기기 전에 만들어진 run 디렉터리가
            # 렌더까지 가야 하므로, 없는 것은 계약 위반이 아니라 "원본 레벨"이다.
            voice_volume=_audio_number(
                project, "voice_volume", default=DEFAULT_VOICE_VOLUME
            ),
            music=_music(project, run_dir=run_dir),
        )
    except AudioMixError as error:
        # 오디오 체인 실패도 렌더 실패다. 부르는 쪽(main)이 잡는 예외를 하나로 유지한다.
        raise RenderError(str(error)) from error


def _music(project: Mapping[str, Any], *, run_dir: Path) -> audio_mix.Music | None:
    """`audio.music`을 섞을 배경음악으로 옮긴다 (#35). 없으면 `None`.

    **형식을 먼저 보고 경로를 나중에 푼다.** 순서를 뒤집으면 받지 않는 형식의 없는 파일이
    "파일을 찾을 수 없다"로 끝나, 사용자가 경로를 고쳐도 다시 거부당한다.

    Raises:
        AudioMixError: 받지 않는 확장자일 때 (`check_music_format`).
        RenderError: 파일이 없을 때 (`_source_file` — 경로와 함께 말한다).
    """
    value = project.get("audio", {}).get("music")
    if value is None:
        return None

    audio_mix.check_music_format(str(value))
    return audio_mix.Music(
        path=_source_file(str(value), run_dir),
        # **셋 다 없으면 기본값이다** (`voice_volume`과 같은 이유, #81) — 이 필드들이 생기기
        # 전에 만들어진 run 디렉터리에 사람이 음악 경로만 적어 넣는 경로가 있다.
        volume=_audio_number(project, "music_volume", default=DEFAULT_MUSIC_VOLUME),
        duck=_audio_number(project, "music_duck", default=DEFAULT_MUSIC_DUCK),
        fade_sec=_audio_number(
            project, "music_duck_fade_sec", default=DEFAULT_MUSIC_DUCK_FADE_SEC
        ),
    )


def encode_command(
    project: Mapping[str, Any],
    *,
    run_dir: Path,
    total_sec: float,
    video_input: Sequence[str],
    video_chain: str,
    audio: AudioChain | None = None,
    destination: Path | None = None,
) -> list[str]:
    """영상 입력 하나를 받아 최종 mp4 규격으로 인코딩하는 명령 (#174).

    `html_renderer`가 캡처한 PNG가 흐르는 stdin을 영상 입력으로 준다. 오디오 체인과 인코더
    설정(h264·yuv420p·aac·`-t`·`+faststart`)이 여기 하나에 있다.

    Args:
        video_input: 입력 0번이 되는 인자. 오디오 입력은 그 뒤 1번부터 붙는다.
        video_chain: `[0:v]` 뒤에 걸 필터 체인. 출력 레이블은 붙이지 않는다.
    """
    chain = audio if audio is not None else audio_mix.voice_only()
    fps = _int_field(project, "fps")
    output = destination or run_dir / str(project["render"]["output"])
    length = f"{total_sec:.3f}"
    audio_input = _audio_input(project.get("audio", {}), run_dir=run_dir, length=length)

    # 효과음 입력은 낭독 뒤에 붙는다. `audio_mix`가 그 순서로 인덱스를 매긴다.
    command = ["ffmpeg", "-y", "-v", "error", *video_input, *audio_input, *chain.inputs]
    command += [
        "-filter_complex",
        ";".join(
            [
                f"[0:v]{video_chain}[video]",
                # 오디오는 낭독 하나이거나 효과음이 얹힌 믹스다 (#23). 어느 쪽이든 마지막
                # 단계가 `[audio]`를 내고, 스트림 수는 정확히 하나로 유지된다 (PRD 7.7).
                *chain.steps,
            ]
        ),
        "-map",
        "[video]",
        "-map",
        "[audio]",
        "-c:v",
        "libx264",
        "-crf",
        str(CRF),
        # 일반 재생기와 YouTube가 요구하는 크로마 서브샘플링 (PRD 6.3).
        "-pix_fmt",
        "yuv420p",
        "-r",
        str(fps),
        "-c:a",
        "aac",
        "-b:a",
        _AUDIO_BITRATE,
        # 총 길이를 여기서 끊는다. 프레임 정렬 값이므로 마지막 프레임이 잘리지 않는다.
        "-t",
        length,
        "-movflags",
        "+faststart",
        str(output),
    ]
    return command


# --- 프리뷰 (#27) ---------------------------------------------------------------


def representative_frames(timeline: Timeline) -> tuple[int, ...]:
    """장면별 대표 프레임 번호 — **장면 한가운데다.**

    경계를 피하는 것이 목적이다. 시작 프레임은 카운트다운의 첫 숫자나 정답 확대의 첫 크기처럼
    "아직 시작하지 않은" 그림을 잡고, 끝 프레임은 다음 장면과 한 프레임 차이라 어느 장면을
    고른 것인지 화면에서 구분되지 않는다.
    """
    return tuple((start + end) // 2 for start, end in timeline.frame_spans)


def preview(
    project: Mapping[str, Any],
    scenes: Mapping[str, Any],
    *,
    run_dir: Path,
    out_dir: Path,
    indices: Sequence[int] | None = None,
) -> dict[int, Path]:
    """장면 대표 프레임(`representative_frames`)을 PNG로 쓰고 `{장면 인덱스: PNG 경로}`를 돌려준다
    (PRD 7.9). `--frames`(#163)와 얼린 앱의 프리뷰가 이 입구를 지난다.

    Args:
        project: `project.json` 내용. **앱이 편집 중인 값을 그대로 받는다.**
        scenes: 확정 `scenes.json` 내용.
        out_dir: PNG를 쓸 디렉터리. 이 함수는 만들기만 하고 지우지 않는다 — 언제 버릴지는
            캐시를 소유하는 쪽(`api`)이 안다.
        indices: 만들 장면. `None`이면 전부다.

    Raises:
        RenderError: 장면 인덱스가 범위를 벗어났거나 playwright·Chromium이 없거나 실패했을 때.
        SchemaError: 장면 목록이 확정 상태가 아닐 때.
    """
    from . import html_renderer

    return html_renderer.preview(project, scenes, run_dir=run_dir, out_dir=out_dir, indices=indices)


def _spill_filtergraph(command: Sequence[str]) -> tuple[list[str], Path | None]:
    """명령이 `COMMAND_LINE_LIMIT`를 넘으면 필터 그래프를 임시 파일로 옮긴다 (#152).

    **넘지 않으면 명령을 그대로 둔다** — 파일로 넘기는 문법 `-/filter_complex <파일>`은 **FFmpeg
    7.0에서 생겼고**, 그 전 문법 `-filter_complex_script`는 이 머신의 9.1에 없다(실측, "Unrecognized
    option"). FFmpeg를 동봉하지 않으므로 늘 파일로 넘기면 6.x 사용자까지 멈춘다.

    **#177 뒤로는 실제로 넘는 명령이 없다** — 남은 그래프는 오디오 체인뿐이고, 가장 긴 경우(롱폼
    30문제 + 효과음 120개 + 배경음악 ducking)가 이 저장소 경로에서 약 11,000자다. 효과음 입력마다
    번들 파일 경로가 붙어 설치 경로가 길면 늘지만 상한까지는 멀다(`tests/test_video_renderer.py`가
    본다). 그래서 롱폼도 FFmpeg 7.0을 요구하지 않는다. 오디오 체인이 다시 자랄 때를 위한 안전망이다.

    파일 내용은 명령줄의 그 인자와 **같은 문자열이다** — 셸을 지나지 않는 인자 목록이라 벗길
    인용이 없다. 파일은 run 디렉터리가 아니라 시스템 임시 디렉터리에 둔다.

    Returns:
        (명령, 지울 임시 파일). 옮기지 않았으면 파일이 `None`이다.
    """
    command = list(command)
    if len(subprocess.list2cmdline(command)) <= COMMAND_LINE_LIMIT:
        return command, None

    index = command.index("-filter_complex")
    with tempfile.NamedTemporaryFile(
        "w", encoding="utf-8", suffix=".filtergraph", delete=False
    ) as stream:
        stream.write(command[index + 1])
    graph = Path(stream.name)
    return [*command[:index], "-/filter_complex", str(graph), *command[index + 2 :]], graph


def _audio_input(
    audio: Mapping[str, Any], *, run_dir: Path, length: str
) -> list[str]:
    """오디오 입력 하나. 낭독이 없으면 무음 트랙이다 — 스트림 수가 입력에 따라 달라지면
    효과음을 얹는 쪽이 인덱스를 조건부로 계산해야 한다."""
    voice = audio.get("voice")
    if voice is None:
        return [
            "-f",
            "lavfi",
            "-t",
            length,
            "-i",
            f"anullsrc=r={audio_mix.SAMPLE_RATE}:cl={audio_mix.CHANNEL_LAYOUT}",
        ]

    path = _source_file(str(voice), run_dir)
    return ["-i", str(path)]


def _source_file(value: str, run_dir: Path) -> Path:
    """`project.json`의 파일 경로를 푼다.

    경로 값은 run 디렉터리 기준 상대 경로다 (PRD 7.10). 사용자가 배경음악을 절대 경로로 적는 것도
    받는다 — 그 파일은 run 디렉터리 밖에 있다.
    """
    if not value:
        raise RenderError("파일 경로가 비어 있다")

    path = Path(value)
    resolved = path if path.is_absolute() else run_dir / path
    if not resolved.is_file():
        raise RenderError(f"파일을 찾을 수 없다: {resolved}")
    return resolved


def _audio_number(
    project: Mapping[str, Any], key: str, *, default: float | None = None
) -> float:
    """`audio` 섹션의 실수 값 (#23). 정수도 받는다 — `sfx_volume: 1`은 1.0이다.

    `render` 섹션이 아닌 이유는 이것이 트랙의 성격을 정하는 값이기 때문이다. 트랙별 볼륨이
    같은 자리에 있다 (PRD 7.10, #81).

    Args:
        default: 키가 없을 때 쓸 값. **스키마에서 선택인 필드에만 준다** (#81의
            `voice_volume`) — 필수 필드에 기본값을 주면 앱이 만든 잘못된 프로젝트가 조용히
            다른 레벨로 렌더된다.
    """
    try:
        value = project["audio"][key]
    except (KeyError, TypeError):
        if default is not None:
            return default
        raise RenderError(f"project.json의 audio.{key}가 없다") from None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
        raise RenderError(f"audio.{key}는 0 이상의 수여야 한다. 받은 값: {value!r}")
    return float(value)


def _int_field(project: Mapping[str, Any], key: str) -> int:
    """`render` 섹션의 정수 값. 스키마가 이미 확인하지만, 앱이 만든 프로젝트도 직접 들어온다."""
    try:
        value = project["render"][key]
    except (KeyError, TypeError):
        raise RenderError(f"project.json의 render.{key}가 없다") from None
    if not isinstance(value, int) or isinstance(value, bool) or value < 1:
        raise RenderError(f"render.{key}는 1 이상의 정수여야 한다. 받은 값: {value!r}")
    return value
