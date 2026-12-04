"""HTML 렌더 엔진 — 이슈 #174의 완료 조건.

**두 층이다.** 페이지에 넘기는 값과 입구는 브라우저 없이 돌고, 결정성·장면 경계·
산출물 규격·실패 시 산출물은 진짜 Chromium과 FFmpeg로 렌더해 확인한다. 후자는 playwright·
headless shell·FFmpeg 중 하나라도 없으면 건너뛴다.

**렌더는 모듈 스코프 픽스처의 세 번뿐이다** — 같은 세로 입력 두 번(결정성)과 가로 한 번.
두 캔버스 모두 v2 장면이다(세로 #175, 가로 #176).
렌더 하나가 이 머신에서 10초 남짓이라 테스트마다 돌리면 그만큼 붙는다.
"""

from __future__ import annotations

import functools
import hashlib
import importlib.util
import json
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from shorts_maker import html_renderer, video_renderer
from shorts_maker.html_renderer import INSTALL_HINT, MARKER_BITS, payload
from shorts_maker.video_renderer import (
    CANVASES,
    PREVIEW_NAME,
    RenderError,
    RenderProgress,
    align,
)
from test_video_renderer import project_with, scenes_with


@functools.cache
def _browser_ready() -> bool:
    """실제로 한 번 띄워 본다. 설치 위치(headless shell은 일반 Chromium과 다른 폴더)를 추측하지
    않는다."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return False
    try:
        with sync_playwright() as playwright:
            playwright.chromium.launch().close()
    except Exception:  # noqa: BLE001 - 어떤 이유로든 띄울 수 없으면 건너뛴다
        return False
    return True


needs_playwright = pytest.mark.skipif(
    importlib.util.find_spec("playwright") is None, reason="playwright가 없다"
)
needs_engine = pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None or not _browser_ready(),
    reason=f"FFmpeg 또는 Chromium이 없다 — {INSTALL_HINT}",
)


V2_SHORT = (
    {"role": "hook", "kicker": "상식 퀴즈", "text": "상식 고수만 다 맞히는 퀴즈", "duration": 1.0},
    {"role": "question", "heading": "세계에서 가장 긴 강은?", "text": "세계에서 가장 긴 강은?",
     "duration": 0.517},
    {"role": "countdown", "heading": "세계에서 가장 긴 강은?", "seconds": 1, "duration": 1.0},
    {"role": "answer", "heading": "세계에서 가장 긴 강은?", "text": "나일강",
     "caption": "길이가 약 6650킬로미터다", "duration": 1.233},
    {"role": "question", "heading": "태양계에서 가장 큰 행성은?", "text": "태양계에서 가장 큰 행성은?",
     "choices": ["수성", "목성", "토성"], "duration": 0.7},
    {"role": "countdown", "heading": "태양계에서 가장 큰 행성은?", "choices": ["수성", "목성", "토성"],
     "seconds": 1, "duration": 1.0},
    {"role": "answer", "heading": "태양계에서 가장 큰 행성은?", "text": "목성", "choices": ["수성", "목성", "토성"],
     "correct_choice": 1, "caption": "지름이 지구의 약 11배다", "duration": 1.1},
    {"role": "cta", "text": "몇 개 맞혔는지 댓글로!", "duration": 0.45},
)
"""세로 입력 — v2 장면(#175)이 그리는 실제 구성이다: 주관식 블록과 보기형 블록 하나씩. 정답
글로우(큰 `radial-gradient`)와 카운트다운 링처럼 결정성이 깨지던 요소가 들어 있다. 장면 길이는
**정수 초가 아닌 값으로 둔다** — `align()`의 반올림이 경계에 걸려야 경계 테스트가 반올림을 다시
계산한 엔진을 잡는다(30 / 16 / 30 / 37 / 21 / 30 / 33 / 14프레임 = 211프레임). 프레임 수가 동시에
찍는 페이지 수(6)의 배수가 아니어서 마지막 묶음이 짧다."""


V2_LONG = tuple(
    scene | {"choices": ["수성", "목성", "토성", "해왕성"]} if "choices" in scene else scene
    for scene in V2_SHORT
)
"""가로 입력 — 세로와 같은 구성에 보기만 넷이다. 가로 보기는 2×2 격자라(스펙 1장) 세로와 다른
마크업이 그 자리에서 갈린다. 장면 길이는 세로와 같다(211프레임)."""


def scenes_for(format_: str) -> dict[str, Any]:
    source = V2_SHORT if format_ == "short" else V2_LONG
    scenes = {"schema_version": 1, "type": "quiz", "scenes": [dict(s) for s in source]}
    scenes["format"] = format_
    return scenes


def project_for(format_: str) -> dict[str, Any]:
    canvas = CANVASES[format_]
    project = project_with()
    project["render"] = project["render"] | {
        "width": canvas.width,
        "height": canvas.height,
        "output": canvas.output,
    }
    return project


# --- 페이지에 넘기는 값 -------------------------------------------------------------


def test_the_page_gets_the_frame_boundaries_from_align() -> None:
    """JS가 길이로 경계를 다시 셈하지 않도록 시작 프레임과 프레임 수를 그대로 넘긴다."""
    scenes = scenes_for("short")
    timeline = align(scenes)

    data = payload(project_for("short"), scenes, timeline=timeline)

    assert [(s["start"], s["start"] + s["frames"]) for s in data["scenes"]] == list(
        timeline.frame_spans
    )
    assert [s["index"] for s in data["scenes"]] == list(range(len(scenes["scenes"])))
    assert (data["fps"], data["width"], data["height"]) == (30, 1080, 1920)


def test_the_page_gets_the_scene_fields_as_they_are() -> None:
    """무엇을 그릴지는 장면 스크립트가 정한다 — 공통 코드는 필드를 고르지 않는다."""
    scenes = scenes_for("long")
    scenes["scenes"][0]["text"] = "50% 확률"

    data = payload(project_for("long"), scenes, timeline=align(scenes))

    assert data["scenes"][0]["text"] == "50% 확률"
    assert data["scenes"][0]["role"] == "hook"
    assert (data["width"], data["height"]) == (1920, 1080)


def test_the_page_preloads_the_three_bundled_weights() -> None:
    data = payload(project_for("short"), scenes_for("short"), timeline=align(scenes_for("short")))

    assert [font["weight"] for font in data["fonts"]] == [500, 700, 800]
    assert all(font["url"].startswith("file:") for font in data["fonts"])


def test_the_marker_is_off_unless_asked() -> None:
    scenes = scenes_for("short")
    assert payload(project_for("short"), scenes, timeline=align(scenes))["marker"] == 0
    assert (
        payload(project_for("short"), scenes, timeline=align(scenes), marker=True)["marker"]
        == MARKER_BITS
    )


# --- 입구 -------------------------------------------------------------------------


def test_render_and_preview_go_to_the_html_renderer_without_a_switch(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """#177 — 기본이자 유일한 렌더러다. 생성·`--resume`·`--frames`·앱 백엔드가 모두 이 두 입구를
    지나고, 켜는 환경 변수(`SHORTS_MAKER_RENDERER`)는 없다."""
    calls: list[str] = []
    monkeypatch.setattr(html_renderer, "render", lambda *a, **k: calls.append("render"))
    monkeypatch.setattr(html_renderer, "preview", lambda *a, **k: calls.append("preview"))

    video_renderer.render(project_with(), scenes_with(1.0), run_dir=tmp_path)
    video_renderer.preview(project_with(), scenes_with(1.0), run_dir=tmp_path, out_dir=tmp_path)

    assert calls == ["render", "preview"]
    assert not hasattr(video_renderer, "RENDERER_ENV")


def test_the_cta_lines_over_their_limits_stop_before_the_browser() -> None:
    """CTA 고정 줄은 설정값이라 넘치면 사람의 오타다 — 브라우저를 띄우기 전에 멈춘다."""
    scenes = scenes_for("short")
    for key, limit in (("cta_punch", html_renderer.CTA_PUNCH_MAX_LEN),
                       ("cta_tail", html_renderer.CTA_TAIL_MAX_LEN)):
        project = project_for("short")
        project["render"] = project["render"] | {key: "가" * (limit + 1)}
        with pytest.raises(RenderError, match=f"render.{key}는 {limit}자 이하"):
            payload(project, scenes, timeline=align(scenes))


@pytest.mark.parametrize("canvas", ["vertical", "horizontal"])
def test_the_cta_line_limits_still_fit_the_v2_cta(canvas: str) -> None:
    """D1에서 이어 온 상한이 v2에서도 넘치지 않는다 (#177). 강조 줄은 알약 안 한 줄(줄을 바꾸지
    않는다)이고 꼬리 줄은 컬럼 안 한 줄이다 — 한글로 꽉 채운 문구를 추정식(`text_fit`)으로 잰다.
    알약의 좌우 여백 56px·테두리 3px은 `scenes.js`의 `drawCta`다."""
    from shorts_maker import text_fit

    g = text_fit.tables()["layouts"][canvas]
    s = text_fit.tables()["sizes"][canvas]
    punch = text_fit.text_width("가" * html_renderer.CTA_PUNCH_MAX_LEN, s["punch"][0], -0.02, 800)
    tail = text_fit.text_width("가" * html_renderer.CTA_TAIL_MAX_LEN, s["tail"][0], 0.0, 700)

    assert punch <= g["colW"] - 2 * 56 - 2 * 3
    assert tail <= g["colW"]


def test_a_missing_playwright_package_says_what_to_install(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setitem(sys.modules, "playwright.async_api", None)

    with pytest.raises(RenderError, match="playwright install chromium --only-shell"):
        html_renderer.preview(project_with(), scenes_with(1.0), run_dir=tmp_path, out_dir=tmp_path)


@needs_playwright
def test_a_missing_browser_stops_with_the_install_command_and_leaves_nothing(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """브라우저를 빈 자리에서 찾게 한다 — 미설치 환경과 같은 상태다."""
    monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", str(tmp_path / "no-browsers"))

    with pytest.raises(RenderError, match="playwright install chromium --only-shell") as caught:
        html_renderer.render(project_with(), scenes_with(1.0), run_dir=tmp_path)

    assert caught.value.raw  # Playwright의 원문(찾은 경로)이 함께 온다
    assert list(tmp_path.glob("*.mp4")) == []


# --- 실제 렌더 ---------------------------------------------------------------------


@dataclass
class Rendered:
    output: Path
    frames: dict[int, str] = field(default_factory=dict)
    """프레임 번호 → 캡처한 원본 PNG의 SHA-1."""
    progress: list[RenderProgress] = field(default_factory=list)
    registered: list[int] = field(default_factory=list)
    """진행 보고 시점의 실행 중 ffmpeg 수 (`kill_active`가 죽일 수 있는가)."""


def _render(format_: str, run_dir: Path) -> Rendered:
    run_dir.mkdir(parents=True)
    result = Rendered(output=run_dir)

    def keep(number: int, image: bytes) -> None:
        result.frames[number] = hashlib.sha1(image).hexdigest()

    def progress(report: RenderProgress) -> None:
        result.progress.append(report)
        result.registered.append(len(video_renderer._ACTIVE))

    result.output = html_renderer.render(
        project_for(format_),
        scenes_for(format_),
        run_dir=run_dir,
        on_frame=keep,
        on_progress=progress,
        marker=True,
    )
    return result


@pytest.fixture(scope="module")
def renders(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Rendered]:
    if shutil.which("ffmpeg") is None or not _browser_ready():
        pytest.skip(f"FFmpeg 또는 Chromium이 없다 — {INSTALL_HINT}")
    root = tmp_path_factory.mktemp("html-render")
    return {
        "short": _render("short", root / "short-1"),
        "again": _render("short", root / "short-2"),
        "long": _render("long", root / "long"),
    }


def probe(path: Path) -> dict[str, Any]:
    completed = subprocess.run(
        ["ffprobe", "-v", "error", "-count_frames", "-show_entries",
         "stream=codec_type,codec_name,width,height,pix_fmt,r_frame_rate,nb_read_frames",
         "-of", "json", str(path)],
        capture_output=True, text=True, check=True,
    )
    return {stream["codec_type"]: stream for stream in json.loads(completed.stdout)["streams"]}


def markers(path: Path, frames: list[int]) -> dict[int, int]:
    """mp4의 프레임들에서 좌상단 마커를 읽는다. 셀 하나가 24x24이고 흰색이 1이다."""
    cell = 24
    select = "+".join(rf"eq(n\,{number})" for number in frames)
    completed = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(path), "-vf",
         f"select='{select}',crop={cell * MARKER_BITS}:{cell}:0:0",
         "-fps_mode", "passthrough", "-f", "rawvideo", "-pix_fmt", "gray", "-"],
        capture_output=True, check=True,
    )
    size = cell * MARKER_BITS * cell
    assert len(completed.stdout) == size * len(frames)
    read: dict[int, int] = {}
    for position, number in enumerate(sorted(frames)):
        plane = completed.stdout[position * size : (position + 1) * size]
        middle = (cell // 2) * cell * MARKER_BITS
        read[number] = sum(
            1 << bit
            for bit in range(MARKER_BITS)
            if plane[middle + bit * cell + cell // 2] > 128
        )
    return read


@needs_engine
def test_two_renders_of_the_same_input_capture_identical_frames(
    renders: dict[str, Rendered],
) -> None:
    """mp4가 아니라 캡처한 원본을 비교한다 (#108 4장) — 원본 하나의 차이가 H.264 참조
    프레임을 타고 뒤로 번지면 몇 프레임이 달랐는지가 흐려진다."""
    first, second = renders["short"].frames, renders["again"].frames
    total = align(scenes_for("short")).total_frames

    assert sorted(first) == list(range(total))
    assert [n for n in first if first[n] != second[n]] == []


@needs_engine
@pytest.mark.parametrize("format_", ["short", "long"])
def test_every_scene_boundary_lands_on_the_frame_align_chose(
    renders: dict[str, Rendered], format_: str
) -> None:
    """경계마다 `start-1`은 앞 장면, `start`는 이 장면이다."""
    timeline = align(scenes_for(format_))
    expected: dict[int, int] = {}
    for index, (start, _) in enumerate(timeline.frame_spans[1:], start=1):
        expected[start - 1] = index - 1
        expected[start] = index
    expected[0] = 0
    expected[timeline.total_frames - 1] = len(timeline.frames) - 1

    assert markers(renders[format_].output, sorted(expected)) == expected


@needs_engine
@pytest.mark.parametrize("format_", ["short", "long"])
def test_the_output_keeps_the_delivery_spec(renders: dict[str, Rendered], format_: str) -> None:
    canvas = CANVASES[format_]
    streams = probe(renders[format_].output)

    assert renders[format_].output.name == canvas.output
    assert (streams["video"]["width"], streams["video"]["height"]) == (canvas.width, canvas.height)
    assert streams["video"]["codec_name"] == "h264"
    assert streams["video"]["pix_fmt"] == "yuv420p"
    assert streams["video"]["r_frame_rate"] == "30/1"
    assert streams["audio"]["codec_name"] == "aac"
    assert int(streams["video"]["nb_read_frames"]) == align(scenes_for(format_)).total_frames


@needs_engine
def test_progress_ends_on_the_last_frame_and_the_encoder_can_be_killed(
    renders: dict[str, Rendered],
) -> None:
    rendered = renders["short"]
    timeline = align(scenes_for("short"))

    assert rendered.progress[-1] == RenderProgress(
        frame=timeline.total_frames,
        total_frames=timeline.total_frames,
        scene_index=len(timeline.frames) - 1,
    )
    assert [p.frame for p in rendered.progress] == sorted(p.frame for p in rendered.progress)
    assert all(count >= 1 for count in rendered.registered)
    assert video_renderer._ACTIVE == {}


@needs_engine
def test_a_failed_encode_leaves_no_output_and_keeps_the_previous_one(tmp_path: Path) -> None:
    """이어 돌리기(#36)의 전제 — 잘린 mp4가 남으면 "산출물이 있다"가 그것을 넘긴다."""
    project = project_for("short")
    (tmp_path / "voice.mp3").write_bytes(b"not an mp3")
    project["audio"] = project["audio"] | {"voice": "voice.mp3"}
    previous = tmp_path / project["render"]["output"]
    previous.write_bytes(b"previous render")

    with pytest.raises(RenderError, match="final_short.mp4") as caught:
        html_renderer.render(project, scenes_for("short"), run_dir=tmp_path)

    assert caught.value.raw  # ffmpeg stderr
    assert previous.read_bytes() == b"previous render"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["final_short.mp4", "voice.mp3"]
    assert video_renderer._ACTIVE == {}


@needs_engine
def test_still_frames_are_named_by_scene(tmp_path: Path) -> None:
    """`--frames`(#163)가 지나는 입구. 장면 한가운데 프레임을 장면 인덱스 이름으로 쓴다."""
    produced = video_renderer.preview(
        project_for("long"), scenes_for("long"), run_dir=tmp_path, out_dir=tmp_path / "frames",
        indices=[1, 3],
    )

    assert produced == {
        index: tmp_path / "frames" / PREVIEW_NAME.format(index=index) for index in (1, 3)
    }
    for path in produced.values():
        assert path.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"


def test_a_still_frame_index_out_of_range_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(RenderError, match="범위를 벗어났다"):
        html_renderer.preview(
            project_with(), scenes_with(1.0), run_dir=tmp_path, out_dir=tmp_path, indices=[3]
        )
