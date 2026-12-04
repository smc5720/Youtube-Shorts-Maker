"""장면 HTML을 Playwright headless Chromium으로 캡처해 최종 mp4를 만든다 (#174, PRD 14.1 "새 렌더러").

렌더러(#135)의 엔진이고 #177부터 유일한 경로다. **그리는 것은 페이지이고 FFmpeg는 인코딩과 오디오만
맡는다** — 프레임마다 시각을 고정해 찍은 PNG를 FFmpeg stdin으로 흘리고, 오디오 체인과 인코더 설정은
`video_renderer.build_audio`·`encode_command`를 지난다. 입구는 `video_renderer.render`·`preview`다.

- **타임라인은 `video_renderer.align()` 하나다.** 페이지에는 그 값(장면별 시작 프레임·프레임
  수)을 넘기고 JS에서 다시 계산하지 않는다 (`html/engine.js`).
- **결정성은 세 가지의 조합이다** (#108 4장, 영상 스펙 v2 5장). Chromium 실행 인자
  (`LAUNCH_ARGS`), 페이지마다 첫 캡처 버리기, 시킹 뒤 rAF 두 번. 이 저장소의 Playwright
  Chromium 159에서 스위치 없이 띄우면 같은 프레임이 실행마다 채널값 최대 68까지 달랐다(PRD 14.1).
- **지키는 계약.** 확정 `scenes.json`만 읽고(타입을 모른다), 임시 파일에 렌더한 뒤 성공했을 때만
  바꿔 끼우고(#36), 진행은 `RenderProgress`로 보고하고, 돌고 있는 ffmpeg는
  `video_renderer.kill_active`가 죽일 수 있다.
- 장면은 두 캔버스 모두 영상 스펙 v2이고 한 스크립트(`html/scenes.js`)가 배치 표만 바꿔 그린다
  (세로 #175, 가로 #176).
"""

from __future__ import annotations

import asyncio
import base64
import logging
import subprocess
import tempfile
import time
from collections.abc import Callable, Mapping, Sequence
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from typing import IO, Any, AsyncIterator

from . import PACKAGE_LOGGER, text_fit, video_renderer
from .assets import DEFAULT_THEME, FONT_FILES, AssetError, font_path, theme_presets
from .run_context import commit_staged, staging_path
from .schemas.scenes import validate_scenes_final
from .video_renderer import (
    PREVIEW_NAME,
    ProgressHook,
    RenderError,
    RenderProgress,
    Timeline,
    align,
    apply_scene_overrides,
    representative_frames,
)

LOGGER = logging.getLogger(f"{PACKAGE_LOGGER}.html_renderer")

PAGE = Path(__file__).with_name("html") / "index.html"
"""렌더 페이지. 엔진(`engine.js`)과 장면 스크립트를 싣는다. 패키지 데이터로 함께 설치된다."""

INSTALL_HINT = "python -m playwright install chromium --only-shell"
"""브라우저를 받는 명령. 일반 Chromium(453MB)이 아니라 headless shell(288MB)만 있으면 된다
(스파이크 #108 6장)."""

LAUNCH_ARGS = (
    "--run-all-compositor-stages-before-draw",
    "--disable-threaded-animation",
    "--disable-threaded-scrolling",
    "--disable-checker-imaging",
    "--disable-new-content-rendering-timeout",
    "--disable-gpu",
)
"""결정성 스위치 다섯 개(#108 4장)와 하드웨어 가속 끄기 (영상 스펙 v2 5장).

#108은 이 구성을 Electron에서만 검증했다. Playwright Chromium 159에서 다시 쟀다(#174): 스위치
없이 띄운 브라우저 두 개가 같은 시각을 찍은 결과가 채널값 최대 68까지 달랐고(3회 모두),
스위치를 켜면 페이지 1개·6개 모두 240프레임이 같았다. 스위치 이름은 Chromium 내부 플래그라
예고 없이 바뀔 수 있다 — 그 신호가 결정성 테스트(`tests/test_html_renderer.py`)다.
"""

RENDER_LAYOUT = (3, 2)
"""최종 렌더가 띄우는 (브라우저 수, 브라우저당 페이지 수). 동시에 찍는 프레임은 그 곱이다.

**페이지만 늘리면 빨라지지 않는다.** 페이지는 렌더러 프로세스가 따로지만 래스터·합성은 브라우저
하나의 GPU 프로세스(하드웨어 가속을 껐으므로 소프트웨어)가 몰아서 한다. 이 머신(12코어
20스레드)에서 #174의 검증용 최소 장면(지금은 없다) 1080x1920을 쟀다: 브라우저 1개에 페이지 4 / 6 / 8 / 12개가
12.0 / 12.8 / 12.9 / 13.0fps로 막혔고, 같은 여섯 페이지를 브라우저 1·2·3·6개로 나누면
12.1 / 20.4 / 24.3 / 26.6fps였다. 3×2는 시작 비용(4.6초)과 처리량의 절충이다 — 페이지 하나를
여는 데 0.7~1.9초가 들고 실행 인자와 무관했다.
"""

PREVIEW_LAYOUT = (1, 2)
"""정지 프레임(`preview`)의 배치. 찍을 것이 장면 수(10여 장)뿐이라 처리량보다 시작 비용이
지배한다."""

FRAME_TIMEOUT_SEC = 60.0
"""페이지 묶음 하나(동시에 찍는 프레임들)를 찍는 상한. **영상 전체가 아니라 멈춤을 잰다** —
롱폼 30문제(약 9,000프레임)와 쇼츠 한 편의 렌더 시간이 열 배 넘게 차이 나서, 총 시간 상한은
어느 한쪽에 맞지 않는다. 묶음 하나가 정상이면 1초 안이다."""

ENCODER_WAIT_SEC = 120.0
"""마지막 프레임을 넘긴 뒤 ffmpeg가 끝나기를 기다리는 상한. 남은 것은 인코더 버퍼 비우기와
`+faststart`의 moov 이동뿐이다."""

MARKER_BITS = 8
"""검증용 마커의 셀 수. 장면 인덱스를 이진수로 그리므로 256장면까지 담는다 — 롱폼 최대가
후킹 + 30문제 × 3 + CTA = 92장면이다."""

CTA_PUNCH_MAX_LEN = 9
CTA_TAIL_MAX_LEN = 21
"""CTA 고정 두 줄(`render.cta_punch`·`cta_tail`)의 글자 수 상한 (D1 확정 스펙 5.5에서 이어 온 값).

설정값이라 초과는 사람의 오타이고, 브라우저를 띄우기 전에 멈춘다. **v2에서도 유효한지 #177에서
확인했다** — 강조 줄은 알약 안 한 줄(`white-space: nowrap`, 80px·800)이라 넘치면 알약이 컬럼을
뚫고, 꼬리 줄(34px·700)은 줄을 바꾼다. 한글로 꽉 채운 9자·21자가 두 캔버스의 칸 안에 드는지는
`tests/test_html_renderer.py`가 추정식(`text_fit`)으로 잰다.
"""

FrameHook = Callable[[int, bytes], None]
"""캡처한 원본 프레임(PNG 바이트)을 받는 훅. 결정성 테스트가 mp4가 아니라 이것을 비교한다 —
원본 하나의 차이가 H.264 참조 프레임을 타고 뒤 프레임 전부로 번지기 때문이다 (#108 4장)."""


def render(
    project: Mapping[str, Any],
    scenes: Mapping[str, Any],
    *,
    run_dir: Path,
    on_progress: ProgressHook | None = None,
    on_frame: FrameHook | None = None,
    marker: bool = False,
) -> Path:
    """최종 mp4(`render.output`)를 만들고 그 경로를 돌려준다. 계약은 `video_renderer.render`와 같다.

    Args:
        on_frame: 캡처한 원본 프레임마다 `(프레임 번호, PNG 바이트)`로 부른다. 검증용이다.
        marker: 장면 인덱스 마커를 좌상단에 그린다. 경계 테스트용이고 출하 렌더는 끈다.

    Raises:
        RenderError: playwright·Chromium·FFmpeg가 없거나, 페이지·인코딩이 실패하거나 멈췄을 때.
        SchemaError: 장면 목록이 확정 상태가 아닐 때.
    """
    validate_scenes_final(scenes)
    # 사람이 얹은 장면 편집은 검증 다음, 정렬 앞이다 (`video_renderer.render`와 같은 자리, #82).
    scenes = apply_scene_overrides(project, scenes)
    fps = video_renderer._int_field(project, "fps")
    timeline = align(scenes, fps=fps)
    # 오디오 체인을 브라우저보다 먼저 만든다 — 번들에 없는 효과음이나 없는 음악 파일은 여기서
    # 걸리고, 그때는 브라우저도 ffmpeg도 아직 뜨지 않았다.
    audio = video_renderer.build_audio(project, scenes, timeline=timeline, run_dir=run_dir)

    output = run_dir / str(project["render"]["output"])
    staged = staging_path(output)
    command = video_renderer.encode_command(
        project,
        run_dir=run_dir,
        total_sec=timeline.total_sec,
        # PNG 연속을 stdin으로 받는다. 원본 비트맵(BGRA)이 아닌 이유는 Chromium의 캡처 API가
        # 이미 인코딩한 이미지만 주기 때문이다 — 무손실이라 그림은 같다.
        video_input=["-f", "image2pipe", "-framerate", str(fps), "-c:v", "png", "-i", "-"],
        video_chain="setsar=1",
        audio=audio,
        destination=staged,
    )
    # 오디오 체인(효과음·ducking)이 장면 수에 비례해 자란다 — 명령줄 상한의 안전망이다 (#152).
    command, graph = video_renderer._spill_filtergraph(command)
    LOGGER.debug("렌더 명령 %s", subprocess.list2cmdline(command))
    LOGGER.debug(
        "장면 %d개 / %d프레임 / %.3f초 — HTML 렌더러",
        len(timeline.frames),
        timeline.total_frames,
        timeline.total_sec,
    )

    encoder = _Encoder(command, staged, output)
    started = time.perf_counter()
    try:
        asyncio.run(
            _render(
                project,
                scenes,
                timeline=timeline,
                encoder=encoder,
                on_progress=on_progress,
                on_frame=on_frame,
                marker=marker,
            )
        )
    except BaseException:
        # 실패·타임아웃·Ctrl-C 모두 여기를 지난다 — 잘린 임시 파일이 남으면 이어 돌리기(#36)의
        # 판단이 흔들리지는 않지만(이름이 다르다) run 디렉터리에 쌓인다.
        encoder.abort()
        raise
    finally:
        encoder.close()
        if graph is not None:
            video_renderer._discard(graph)

    LOGGER.debug("HTML 렌더 %.1f초", time.perf_counter() - started)
    # 여기까지 왔으면 실패할 것이 남아 있지 않다 (`run_context.commit_staged`와 같은 규칙).
    commit_staged([(staged, output)])
    return output


def preview(
    project: Mapping[str, Any],
    scenes: Mapping[str, Any],
    *,
    run_dir: Path,
    out_dir: Path,
    indices: Sequence[int] | None = None,
) -> dict[int, Path]:
    """장면 대표 프레임(장면 한가운데) PNG를 쓰고 `{장면 인덱스: 경로}`를 돌려준다.

    계약은 `video_renderer.preview`와 같다 — `--frames`(#163)가 이 입구를 지난다. **인코딩이
    없다.** 캡처 결과가 이미 PNG라 그대로 쓴다. `run_dir`은 계약을 맞추려고 받는다(배경
    파일 같은 run 상대 경로를 장면이 쓰게 되면 그 기준이다).

    Raises:
        RenderError: 장면 인덱스가 범위를 벗어났거나 playwright·Chromium이 없거나 페이지가
            실패했을 때.
        SchemaError: 장면 목록이 확정 상태가 아닐 때.
    """
    del run_dir  # 아직 쓰지 않는다 — 위 설명.
    validate_scenes_final(scenes)
    return stills(project, apply_scene_overrides(project, scenes), out_dir=out_dir, indices=indices)


def stills(
    project: Mapping[str, Any],
    scenes: Mapping[str, Any],
    *,
    out_dir: Path,
    indices: Sequence[int] | None = None,
) -> dict[int, Path]:
    """`preview`에서 확정 검증과 오버라이드를 뺀 것 — 장면마다 `duration`만 있으면 된다 (#205).

    run 없이 편집 중인 내용을 찍는 길(`stills.content_stills`)이 이것을 부른다. 낭독 길이를 모르므로
    오디오 필드가 없는 장면이 온다. **그림은 `preview`와 같은 함수가 찍는다** — 같은 장면·같은 길이면
    `--frames`와 픽셀이 같다(`tests/test_stills.py`).

    Raises:
        RenderError: 위와 같다.
    """
    timeline = align(scenes, fps=video_renderer._int_field(project, "fps"))
    numbers = representative_frames(timeline)
    wanted = tuple(range(len(numbers))) if indices is None else tuple(sorted(set(indices)))
    for index in wanted:
        if not 0 <= index < len(numbers):
            raise RenderError(f"장면 인덱스가 범위를 벗어났다: {index} (장면 {len(numbers)}개)")

    images = asyncio.run(
        _capture(project, scenes, timeline=timeline, frames=[numbers[i] for i in wanted])
    )
    out_dir.mkdir(parents=True, exist_ok=True)
    produced: dict[int, Path] = {}
    for index, image in zip(wanted, images):
        target = out_dir / PREVIEW_NAME.format(index=index)
        target.write_bytes(image)
        produced[index] = target
    return produced


# --- 캡처 -------------------------------------------------------------------------


def payload(
    project: Mapping[str, Any],
    scenes: Mapping[str, Any],
    *,
    timeline: Timeline,
    marker: bool = False,
) -> dict[str, Any]:
    """페이지의 `engine.init`에 넘기는 값. **장면 경계는 `timeline`에서 그대로 온다.**

    장면 필드는 `scenes.json`의 것을 그대로 싣는다 — 무엇을 그릴지는 장면 스크립트가 정하고
    이 함수는 고르지 않는다(공통 코드가 장면 필드를 알게 되는 자리를 만들지 않는다).

    장면 밖에서 오는 것은 둘이다 (#175). 테마의 색 토큰(`assets.theme_presets` — 색을 장면
    스크립트에 적지 않는다)과, 장면이 아니라 프로젝트 설정인 문구·시각(`render.cta_punch`·
    `cta_tail`·`caption_onset_sec`). 테마는 `render.theme`에서 읽고(config `render.theme`, #177)
    없으면 기본 테마다 — 그 칸이 생기기 전의 `project.json`이다. 그리고 배치 표(`html/layouts.json`,
    #186)와 글자 폭 표(`html/glyphs.json`, #187)다 — 입력 단계 줄 수 검사(`text_fit`)와 같은 파일을
    보게 하려고 페이지가 직접 읽지 않고 여기서 넘긴다.

    Raises:
        RenderError: 번들 폰트·테마 프리셋이 없거나, `render.theme`이 모르는 이름이거나, CTA 고정
            줄이 상한을 넘을 때.
    """
    try:
        fonts = [
            {"family": "Pretendard", "weight": weight, "url": font_path(weight).as_uri()}
            for weight in sorted(FONT_FILES)
        ]
        themes = theme_presets()
    except AssetError as error:
        raise RenderError(f"번들 에셋을 읽을 수 없다 — {error}") from error

    render_section = project["render"]
    theme = render_section.get("theme", DEFAULT_THEME)
    if theme not in themes:
        raise RenderError(f"모르는 테마다: {theme!r}. 있는 테마: {', '.join(themes)}")

    for key, limit in (("cta_punch", CTA_PUNCH_MAX_LEN), ("cta_tail", CTA_TAIL_MAX_LEN)):
        value = str(render_section[key])
        if len(value) > limit:
            raise RenderError(
                f"render.{key}는 {limit}자 이하여야 한다. 받은 값: {value!r} ({len(value)}자)"
            )

    entries = []
    for index, (scene, (start, end)) in enumerate(zip(scenes["scenes"], timeline.frame_spans)):
        entries.append({**scene, "index": index, "start": start, "frames": end - start})
    return {
        "fps": timeline.fps,
        "width": video_renderer._int_field(project, "width"),
        "height": video_renderer._int_field(project, "height"),
        "fonts": fonts,
        "marker": MARKER_BITS if marker else 0,
        "theme": {"name": theme, "tokens": themes[theme]},
        # 배치 표 (#186). 입력 단계 줄 수 검사(`text_fit`)가 같은 파일을 읽는다.
        "tables": text_fit.tables(),
        # 글자 폭 표 (#187). 추정식이 단계를 고를 때 쓰고, 입력 검사가 같은 파일을 읽는다.
        "glyphs": text_fit.glyphs(),
        "text": {
            "cta_punch": render_section["cta_punch"],
            "cta_tail": render_section["cta_tail"],
            "caption_onset_sec": render_section["caption_onset_sec"],
        },
        "scenes": entries,
    }


async def _render(
    project: Mapping[str, Any],
    scenes: Mapping[str, Any],
    *,
    timeline: Timeline,
    encoder: _Encoder,
    on_progress: ProgressHook | None,
    on_frame: FrameHook | None,
    marker: bool,
) -> None:
    """브라우저를 띄우고 프레임을 차례로 찍어 인코더에 흘린다.

    **다음 묶음을 찍는 동안 앞 묶음을 쓴다.** stdin 쓰기는 파이프가 차면 막히는 동기 호출이라
    스레드로 내보내고, 그 사이 페이지들은 다음 시각을 찍는다. 순서는 묶음 단위로 지켜진다 —
    다음 묶음은 앞 묶음을 다 받은 뒤에 시작한다.
    """
    total = timeline.total_frames
    width = RENDER_LAYOUT[0] * RENDER_LAYOUT[1]
    batches = [range(base, min(base + width, total)) for base in range(0, total, width)]
    async with _session(
        project, scenes, timeline=timeline, marker=marker, layout=RENDER_LAYOUT
    ) as shoot:
        # 브라우저가 뜬 뒤에 ffmpeg를 띄운다 — Chromium이 없으면 인코더도 임시 파일도 생기지 않는다.
        encoder.start()
        pending = asyncio.ensure_future(shoot(batches[0])) if batches else None
        done = 0
        try:
            for position, batch in enumerate(batches):
                assert pending is not None
                images = await _within(pending, f"프레임 {batch.start}~{batch.stop - 1}")
                pending = (
                    asyncio.ensure_future(shoot(batches[position + 1]))
                    if position + 1 < len(batches)
                    else None
                )
                if on_frame is not None:
                    for number, image in zip(batch, images):
                        on_frame(number, image)
                await asyncio.to_thread(encoder.write, images)
                done += len(images)
                if on_progress is not None:
                    on_progress(
                        RenderProgress(
                            frame=done,
                            total_frames=total,
                            scene_index=video_renderer._scene_at(done, timeline),
                        )
                    )
        finally:
            if pending is not None:
                pending.cancel()
                with suppress(BaseException):
                    await pending
    await asyncio.to_thread(encoder.finish)


async def _capture(
    project: Mapping[str, Any],
    scenes: Mapping[str, Any],
    *,
    timeline: Timeline,
    frames: Sequence[int],
) -> list[bytes]:
    """주어진 프레임들을 찍어 순서대로 돌려준다 (정지 프레임용)."""
    images: list[bytes] = []
    width = PREVIEW_LAYOUT[0] * PREVIEW_LAYOUT[1]
    async with _session(
        project, scenes, timeline=timeline, marker=False, layout=PREVIEW_LAYOUT
    ) as shoot:
        for base in range(0, len(frames), width):
            batch = frames[base : base + width]
            images += await _within(shoot(batch), f"프레임 {', '.join(map(str, batch))}")
    return images


async def _within(work: Any, what: str) -> list[bytes]:
    try:
        return await asyncio.wait_for(work, FRAME_TIMEOUT_SEC)
    except TimeoutError:
        raise RenderError(f"페이지가 {FRAME_TIMEOUT_SEC:g}초 안에 {what}을 찍지 못했다") from None


@asynccontextmanager
async def _session(
    project: Mapping[str, Any],
    scenes: Mapping[str, Any],
    *,
    timeline: Timeline,
    marker: bool,
    layout: tuple[int, int],
) -> AsyncIterator[Callable[[Sequence[int]], Any]]:
    """브라우저와 페이지를 `layout`대로 준비하고 "프레임 묶음 → PNG 목록" 함수를 내준다.

    묶음의 k번째 프레임은 k번째 페이지가 찍는다 — 묶음 길이는 페이지 수 이하여야 한다.

    Raises:
        RenderError: playwright가 없거나 Chromium을 띄울 수 없거나 페이지가 실패했을 때.
    """
    try:
        from playwright.async_api import Error as PlaywrightError
        from playwright.async_api import async_playwright
    except ImportError as error:
        raise RenderError(
            "렌더에는 playwright 패키지가 필요하다 — "
            f"pip install -e . 로 의존성을 설치한 뒤 {INSTALL_HINT}"
        ) from error

    data = payload(project, scenes, timeline=timeline, marker=marker)
    width, height = data["width"], data["height"]
    errors: list[str] = []

    browsers: list[Any] = []
    async with async_playwright() as playwright:
        try:
            try:
                browsers += await asyncio.gather(
                    *(
                        playwright.chromium.launch(args=list(LAUNCH_ARGS))
                        for _ in range(layout[0])
                    )
                )
            except PlaywrightError as error:
                # 원인을 문자열로 가르지 않는다 — 미설치가 가장 흔하지만 무엇이든 같은 안내가 맞다.
                # 원문(찾아본 실행 파일 경로)은 run.log에 남긴다. 상자 문자가 섞여 있어 cp949
                # 콘솔에 그대로 찍으면 `UnicodeEncodeError`가 난다(실측) — 콘솔은 CLI가 UTF-8로
                # 바꿔 두지만 다른 호출부가 있을 수 있다.
                LOGGER.debug("Chromium 기동 실패 원문 %s", error)
                raise RenderError(
                    f"Chromium을 띄우지 못했다. 설치하지 않았다면 {INSTALL_HINT}를 실행한다",
                    raw=str(error),
                ) from None

            async def open_page(browser: Any) -> tuple[Any, Any]:
                page = await browser.new_page(
                    viewport={"width": width, "height": height}, device_scale_factor=1
                )
                page.on("pageerror", lambda error: errors.append(str(error)))
                await page.goto(PAGE.as_uri())
                await page.evaluate("p => engine.init(p)", data)
                return page, await page.context.new_cdp_session(page)

            # 페이지를 함께 연다 — 차례로 열면 페이지 기동과 폰트 로드가 페이지 수만큼 줄을 선다.
            pages = list(
                await asyncio.gather(
                    *(open_page(browser) for browser in browsers for _ in range(layout[1]))
                )
            )

            async def one(page: Any, cdp: Any, number: int) -> bytes:
                await page.evaluate("n => engine.seek(n)", number)
                # `optimizeForSpeed`는 PNG 압축 수준만 낮춘다 — 무손실 그대로이고 파일이 두 배
                # 크지만 캡처가 약 세 배 빠르다(같은 장면 6.2 → 13.8fps, 페이지 1개).
                shot = await cdp.send(
                    "Page.captureScreenshot", {"format": "png", "optimizeForSpeed": True}
                )
                return base64.b64decode(shot["data"])

            # **페이지마다 첫 캡처를 버린다** (#108 4장). 스위치만 켜고 첫 캡처를 쓰면 프레임
            # 하나가 실행마다 달랐다.
            await asyncio.gather(*(one(page, cdp, 0) for page, cdp in pages))

            async def shoot(frames: Sequence[int]) -> list[bytes]:
                return list(
                    await asyncio.gather(
                        *(one(*pages[k], number) for k, number in enumerate(frames))
                    )
                )

            yield shoot
        except PlaywrightError as error:
            raise RenderError(
                "렌더 페이지가 실패했다" + (f" — {errors[0]}" if errors else ""),
                raw="\n".join([str(error), *errors]),
            ) from None
        finally:
            # 일부만 떠서 실패한 브라우저는 목록에 없지만 `async_playwright`를 나가며 함께 죽는다.
            for browser in browsers:
                with suppress(Exception):
                    await browser.close()


class _Encoder:
    """PNG를 stdin으로 받는 ffmpeg 하나. `video_renderer`의 실행 중 표에 함께 오른다.

    `video_renderer._run_with_progress`가 지키는 것을 같이 지킨다 — stderr는 파이프가 아니라
    임시 파일(읽지 않는 파이프가 차면 ffmpeg가 거기서 막힌다), 끝나면 실행 중 표에서 뺀다,
    죽이면 임시 mp4를 치운다(#36).
    """

    def __init__(self, command: Sequence[str], staged: Path, output: Path) -> None:
        self.command = list(command)
        self.staged = staged
        self.output = output
        self.process: subprocess.Popen[bytes] | None = None
        self.errors: IO[bytes] | None = None

    def start(self) -> None:
        self.errors = tempfile.TemporaryFile("w+b")
        try:
            self.process = subprocess.Popen(
                self.command,
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=self.errors,
            )
        except FileNotFoundError as error:
            raise RenderError("ffmpeg를 찾을 수 없다. FFmpeg를 설치하고 PATH에 넣는다") from error
        with video_renderer._ACTIVE_LOCK:
            video_renderer._ACTIVE[self.process] = self.staged  # type: ignore[index]

    def write(self, images: Sequence[bytes]) -> None:
        assert self.process is not None and self.process.stdin is not None
        try:
            for image in images:
                self.process.stdin.write(image)
        except OSError:
            # ffmpeg가 먼저 끝났다(입력 오류, kill_active). 원인은 그쪽 stderr에 있다.
            raise self._failure() from None

    def finish(self) -> None:
        assert self.process is not None and self.process.stdin is not None
        with suppress(OSError):
            self.process.stdin.close()
        try:
            self.process.wait(timeout=ENCODER_WAIT_SEC)
        except subprocess.TimeoutExpired:
            raise RenderError(
                f"ffmpeg가 마지막 프레임 뒤 {ENCODER_WAIT_SEC:g}초 안에 끝나지 않았다"
            ) from None
        if self.process.returncode != 0:
            raise self._failure()

    def abort(self) -> None:
        """죽이고 임시 mp4를 치운다. 시작하지 않았어도 부를 수 있다."""
        if self.process is not None and self.process.poll() is None:
            self.process.kill()
            with suppress(subprocess.TimeoutExpired):
                self.process.wait(timeout=video_renderer._KILL_WAIT_SEC)
        video_renderer._discard(self.staged)

    def close(self) -> None:
        if self.process is not None:
            with video_renderer._ACTIVE_LOCK:
                video_renderer._ACTIVE.pop(self.process, None)  # type: ignore[call-overload]
            if self.process.stdin is not None:
                with suppress(OSError):
                    self.process.stdin.close()
        if self.errors is not None:
            self.errors.close()

    def _failure(self) -> RenderError:
        assert self.process is not None
        with suppress(subprocess.TimeoutExpired):
            self.process.wait(timeout=video_renderer._KILL_WAIT_SEC)
        stderr = ""
        if self.errors is not None:
            self.errors.seek(0)
            stderr = self.errors.read().decode("utf-8", errors="replace").strip()
        LOGGER.error("ffmpeg stderr %s", stderr)
        return RenderError(
            f"{self.output.name}을 만들지 못했다 — ffmpeg 종료 코드 {self.process.returncode}",
            raw=stderr,
        )
