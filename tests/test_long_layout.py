"""가로 1920×1080 롱폼 배치 — 이슈 #152의 완료 조건 (D1 확정 스펙 11장).

`test_overlay.py`·`test_video_renderer.py`와 같은 두 층이다. 필터 문자열은 FFmpeg 없이 보고,
규격·안전 영역·프레임 경계는 진짜 렌더에서 본다. **10문제 렌더는 모듈 스코프 픽스처 한 번이다**
— 테스트마다 돌리면 1920×1080 인코딩이 그만큼 붙는다(`test_e2e_smoke.py`와 같은 판단).

수치를 다시 적지 않고 성질(안전 영역 안, 중심 x=960, 세로와 같은 크기)을 본다. 좌표 상수는
확정 스펙 11.1의 안전 영역 하나뿐이다.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

from shorts_maker import overlay, video_renderer
from shorts_maker.assets import caption_styles
from shorts_maker.overlay import LAYOUTS, build, resolve_fonts
from shorts_maker.video_renderer import CANVASES, align, build_command

needs_ffmpeg = pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="FFmpeg가 없다 — 필터 생성 테스트만 돈다",
)

LONG = CANVASES["long"]
WIDTH, HEIGHT = LONG.width, LONG.height

SAFE_LEFT, SAFE_RIGHT = 200, 1720
SAFE_TOP, SAFE_BOTTOM = 80, 960
"""확정 스펙 11.1의 안전 영역. 상 80 / 하 120(=1080-960) / 좌우 200."""

PUNCH = "구독 · 좋아요"
TAIL = "매일 새 상식 퀴즈"

# 각 요소의 글자 수 상한을 채운 문구 (`quiz.*_max_len`, 확정 스펙 11.3의 "최장 텍스트").
HOOK_MAX = "서른여섯 글자를 꽉 채운 후킹 문구를 여기에 적어서 두 줄로 쓴다"
QUESTION_T1_MAX = "서른아홉 글자를 채운 질문은 가장 큰 티어에서 두 줄로 나뉘어서 보인다"
QUESTION_T2_MAX = "마흔다섯 글자를 꽉 채운 질문을 여기에 적으면 가장 작은 티어에서 두 줄로 나뉜다"
ANSWER_T1_MAX = "여섯글자정답"
ANSWER_T2_MAX = "스무 글자를 가득 채워서 쓴 정답이다"
EXPLANATION_MAX = (
    "예순 글자를 꽉 채운 해설을 적으면 서른여섯 픽셀 티어에서 두 줄이 되고 그 아래는 비어 있는 상태가 된다."
)
CTA_MAX = "스물네 글자를 꽉 채운 마지막 인사 문구예요"


def test_the_fixture_texts_sit_on_the_length_limits() -> None:
    """픽스처가 "최장"이라는 전제를 지킨다 — 문구를 다듬다 상한 아래로 내려가면 이 파일이 보는
    것이 최악이 아니게 된다."""
    assert [len(text) for text in (
        HOOK_MAX, QUESTION_T1_MAX, QUESTION_T2_MAX, ANSWER_T1_MAX, ANSWER_T2_MAX,
        EXPLANATION_MAX, CTA_MAX,
    )] == [36, 39, 45, 6, 20, 60, 24]


def scene(role: str, duration: float, **fields: Any) -> dict[str, Any]:
    return {"role": role, "duration": duration, **fields}


def long_scenes(count: int = 10, *, first_id: int = 1) -> dict[str, Any]:
    """`count`문제짜리 가로 장면 목록. 문제마다 질문·정답 티어를 번갈아 최장 문구로 채운다.

    길이는 짧게 잡는다 — 보는 것이 규격·배치·경계라 길이를 늘려도 검증력이 늘지 않는다. 첫
    문제만 카운트다운을 3초로 둬 숫자 셋과 진행 바 계단이 다 지나간다.
    """
    scenes = [scene("hook", 2.5, kicker="상식 퀴즈", text=HOOK_MAX)]
    for number in range(count):
        question_id = first_id + number
        question = QUESTION_T2_MAX if number % 2 == 0 else QUESTION_T1_MAX
        answer = ANSWER_T2_MAX if number % 2 == 0 else ANSWER_T1_MAX
        seconds = 3 if number == 0 else 1
        scenes += [
            scene("question", 1.2, question_id=question_id, heading=question, text=question),
            scene("countdown", float(seconds), question_id=question_id, heading=question,
                  seconds=seconds),
            scene("answer", 1.5, question_id=question_id, heading=question, text=answer,
                  caption=EXPLANATION_MAX),
        ]
    scenes.append(scene("cta", 3.0, text=CTA_MAX))
    return {"schema_version": 1, "type": "quiz", "format": "long", "scenes": scenes}


def long_project(**overrides: Any) -> dict[str, Any]:
    """`project.build`가 `format: long`에서 만드는 초기 상태와 같은 모양 (#150)."""
    project = {
        "schema_version": 1,
        "type": "quiz",
        "language": "ko",
        "scenes": "scenes.json",
        "background": {"kind": "color", "value": "#101A33"},
        "audio": {"voice": None, "music": None, "sfx_volume": 1.0},
        "render": {
            "width": WIDTH, "height": HEIGHT, "fps": 30, "output": LONG.output,
            "caption_style": "impact_yellow", "font_path": None,
            "cta_punch": PUNCH, "cta_tail": TAIL, "caption_onset_sec": 0.90,
        },
    }
    return project | overrides


def filters(scenes: dict[str, Any]) -> list[str]:
    timeline = align(scenes)
    return build(
        scenes, timeline.frame_spans, fps=timeline.fps,
        style=caption_styles()["impact_yellow"], fonts=resolve_fonts(None),
        cta_punch=PUNCH, cta_tail=TAIL, caption_onset=0.90,
    )


def option(filter_string: str, name: str) -> str:
    """필터 문자열에서 옵션 하나 (`test_overlay.option`과 같다)."""
    match = re.search(rf"(?:^|[:=]){name}=('[^']*'|[^:]*)", filter_string)
    assert match is not None, f"{name}이 없다: {filter_string}"
    return match.group(1).strip("'")


def drawtexts(filter_list: list[str]) -> list[str]:
    return [item for item in filter_list if item.startswith("drawtext=")]


def texts(filter_list: list[str]) -> list[str]:
    return [option(item, "text") for item in drawtexts(filter_list)]


# --- 배치 표 (FFmpeg 불필요) --------------------------------------------------


def test_every_format_has_a_layout() -> None:
    from shorts_maker.schemas.scenes import FORMATS

    assert set(LAYOUTS) == set(FORMATS)


def test_the_long_layout_keeps_the_vertical_sizes_weights_and_borders() -> None:
    """**바뀌는 것은 좌표·컬럼·줄 수뿐이다** (확정 스펙 11.1). 크기·웨이트·`borderw`·그림자·
    티어 경계가 갈리면 세로 실측(2.1의 외곽선 비율)이 가로에서 성립하지 않는다."""
    short, long = LAYOUTS["short"].elements, LAYOUTS["long"].elements
    assert set(short) == set(long)
    for name in short:
        a, b = short[name], long[name]
        assert (a.weight, a.color, a.borderw, a.shadow_offset, a.shadow_alpha, a.border_color) \
            == (b.weight, b.color, b.borderw, b.shadow_offset, b.shadow_alpha, b.border_color), name
        assert [(t.max_chars, t.size, t.line_height, t.borderw, t.grow_from) for t in a.tiers] \
            == [(t.max_chars, t.size, t.line_height, t.borderw, t.grow_from) for t in b.tiers], name


def test_every_long_line_is_centred_on_960() -> None:
    """세로의 `x=500` 비대칭은 Shorts 사이드 버튼 때문이고 가로 플레이어에는 없다 (11.2)."""
    for item in drawtexts(filters(long_scenes(2))):
        assert option(item, "x") == "(960-text_w/2)"


def test_the_vertical_scene_list_still_centres_on_500() -> None:
    """`format`이 없으면 세로다 — 가로 표가 세로 장면 목록에 새지 않는다."""
    scenes = long_scenes(2)
    del scenes["format"]
    for item in drawtexts(filters(scenes)):
        assert option(item, "x") == "(500-text_w/2)"


def test_the_progress_label_counts_questions_in_order_not_by_id() -> None:
    """`문제 n / 총 M`의 n은 영상 안의 순번이다 (11.5) — id가 6부터여도 1부터 센다."""
    drawn = texts(filters(long_scenes(2, first_id=6)))

    assert "문제 1 / 총 2" in drawn
    assert "문제 2 / 총 2" in drawn
    assert not any(text.startswith("Q") for text in drawn)


def test_the_progress_label_follows_scene_order() -> None:
    """id가 거꾸로 매겨져도 먼저 나온 문제가 1번이다."""
    scenes = long_scenes(2)
    for item in scenes["scenes"]:
        if "question_id" in item:
            item["question_id"] = 3 - item["question_id"]

    labels = [text for text in texts(filters(scenes)) if text.startswith("문제 ") and "/" in text]

    assert labels[0] == "문제 1 / 총 2"


@pytest.mark.parametrize(
    ("seconds", "label"),
    [(612, "10분 12초"), (600, "10분"), (48, "48초"), (60, "1분")],
)
def test_the_long_meta_reads_minutes_and_seconds(seconds: int, label: str) -> None:
    """롱폼은 5~15분이라 `612초`는 길이가 읽히지 않는다 (11.4)."""
    scenes = {
        "schema_version": 1, "type": "quiz", "format": "long",
        "scenes": [
            scene("hook", 2.0, kicker="상식 퀴즈", text="시작"),
            scene("question", seconds - 2.0, question_id=1, heading="질문", text="질문"),
        ],
    }

    assert f"문제 1개 · {label}" in texts(filters(scenes))


def test_the_long_countdown_bar_sits_under_the_digit() -> None:
    """바는 컬럼 폭이 아니라 숫자 아래 가운데 800이다 (11.6). 계단은 세로와 같다."""
    boxes = [item for item in filters(long_scenes(1)) if item.startswith("drawbox=")]

    assert {option(box, "x") for box in boxes} == {"560"}
    assert {option(box, "y") for box in boxes} == {"790"}
    assert [int(option(box, "w")) for box in boxes] == [800, 800, 533, 267]


def test_the_longest_texts_take_two_lines_in_the_long_column() -> None:
    """11.3의 줄 수 — 상한을 채운 질문·정답·해설·hook·cta가 전부 2줄이다."""
    drawn = texts(filters(long_scenes(2)))

    for text in (HOOK_MAX, QUESTION_T1_MAX, QUESTION_T2_MAX, ANSWER_T2_MAX, EXPLANATION_MAX,
                 CTA_MAX):
        pieces = [line for line in drawn if line and line in text]
        assert len(set(pieces)) == 2, f"{text!r}가 {sorted(set(pieces))}로 나뉘었다"


def test_a_long_gradient_ends_at_its_own_height(tmp_path: Path) -> None:
    """`y1`은 높이 − 1이다 — 가로에서는 1079 (11.9, 6.2의 함정)."""
    project = long_project(background={"kind": "preset", "value": "purple_gradient"})

    command = build_command(project, run_dir=tmp_path, total_sec=1.0)
    source = command[command.index("-i") + 1]

    assert "s=1920x1080" in source
    assert "y1=1079" in source
    assert "speed=0" in source


def test_long_motion_names_the_landscape_canvas(tmp_path: Path) -> None:
    """`zoompan`의 `s`를 빼면 `hd720`이 된다 — 가로에서도 캔버스를 그대로 적는다 (#34)."""
    image = tmp_path / "bg.png"
    image.write_bytes(b"")
    project = long_project(
        background={"kind": "image", "value": image.name,
                    "motion": {"kind": "zoom_in", "strength": 0.08}},
    )

    command = build_command(project, run_dir=tmp_path, total_sec=1.0)
    chain = command[command.index("-filter_complex") + 1]

    assert "scale=1920:1080:force_original_aspect_ratio=increase,crop=1920:1080" in chain
    assert "s=1920x1080" in chain


# --- 실제 렌더 (FFmpeg 필요) -------------------------------------------------


def probe(path: Path, entries: str) -> Any:
    completed = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", entries, "-of", "json", str(path)],
        capture_output=True, text=True, check=True,
    )
    return json.loads(completed.stdout)


def gray_frames(video: Path, indices: list[int]) -> dict[int, bytes]:
    """프레임 여럿을 한 번에 (gray). `select`가 고른 순서대로 이어 나온다."""
    wanted = sorted(set(indices))
    select = "+".join(rf"eq(n\,{index})" for index in wanted)
    completed = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(video), "-vf", f"select='{select}'",
         "-fps_mode", "passthrough", "-f", "rawvideo", "-pix_fmt", "gray", "-"],
        capture_output=True, check=True,
    )
    size = WIDTH * HEIGHT
    assert len(completed.stdout) == size * len(wanted)
    return {
        index: completed.stdout[position * size : (position + 1) * size]
        for position, index in enumerate(wanted)
    }


_INK = bytes(1 if value > 90 else 0 for value in range(256))
"""밝은 픽셀 → 1. 배경(#101A33)은 gray로 약 26이고 외곽선색도 어둡다."""


def ink_box(frame: bytes) -> tuple[int, int, int, int] | None:
    """밝은 픽셀의 (x0, y0, x1, y1). 행마다 C 수준 `find`로 훑는다 — 1920×1080을 픽셀 단위
    파이썬 루프로 돌면 프레임 하나에 초 단위가 든다."""
    x0, y0, x1, y1 = WIDTH, HEIGHT, -1, -1
    for y in range(HEIGHT):
        row = frame[y * WIDTH : (y + 1) * WIDTH].translate(_INK)
        first = row.find(1)
        if first < 0:
            continue
        x0, x1 = min(x0, first), max(x1, row.rfind(1))
        y0, y1 = min(y0, y), max(y1, y)
    return None if x1 < 0 else (x0, y0, x1, y1)


@pytest.fixture(scope="module")
def ten_questions(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, dict[str, Any]]:
    """10문제 최장 문구 롱폼 한 편. 이 모듈의 실제 렌더 테스트가 함께 쓴다."""
    if shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None:
        pytest.skip("FFmpeg가 없다")
    run_dir = tmp_path_factory.mktemp("long")
    scenes = long_scenes(10)
    video = video_renderer.render(long_project(), scenes, run_dir=run_dir)
    return video, scenes


@needs_ffmpeg
def test_ten_questions_render_to_the_long_format_spec(
    ten_questions: tuple[Path, dict[str, Any]],
) -> None:
    """1920×1080 / h264 / yuv420p / 30fps / aac, 파일명은 `render.output` (#152 완료 조건)."""
    video, _ = ten_questions
    streams = probe(video, "stream=codec_type,codec_name,width,height,r_frame_rate,pix_fmt")
    picture = next(item for item in streams["streams"] if item["codec_type"] == "video")
    sound = [item for item in streams["streams"] if item["codec_type"] == "audio"]

    assert video.name == LONG.output
    assert (picture["width"], picture["height"]) == (WIDTH, HEIGHT)
    assert picture["codec_name"] == "h264"
    assert picture["pix_fmt"] == "yuv420p"
    assert picture["r_frame_rate"] == "30/1"
    assert [item["codec_name"] for item in sound] == ["aac"]


@needs_ffmpeg
def test_the_long_video_length_is_the_frame_aligned_total(
    ten_questions: tuple[Path, dict[str, Any]],
) -> None:
    video, scenes = ten_questions
    duration = float(probe(video, "format=duration")["format"]["duration"])

    assert duration == pytest.approx(align(scenes).total_sec, abs=1 / 30)


@needs_ffmpeg
def test_every_long_scene_keeps_its_text_inside_the_safe_area(
    ten_questions: tuple[Path, dict[str, Any]],
) -> None:
    """**모든 장면의 가운데와 마지막 프레임**을 본다 (#152 완료 조건). 마지막 프레임이라야
    정답이 다 자라고 해설이 떠 있다 — 가장 많이 그려진 순간이다."""
    video, scenes = ten_questions
    spans = align(scenes).frame_spans
    wanted = {index: ((start + end) // 2, end - 1) for index, (start, end) in enumerate(spans)}
    frames = gray_frames(video, [number for pair in wanted.values() for number in pair])

    for index, pair in wanted.items():
        role = scenes["scenes"][index]["role"]
        for number in pair:
            box = ink_box(frames[number])
            assert box is not None, f"scenes[{index}]({role}) 프레임 {number}에 글자가 없다"
            x0, y0, x1, y1 = box
            assert SAFE_LEFT <= x0 and x1 <= SAFE_RIGHT, \
                f"scenes[{index}]({role}) 프레임 {number}: 가로 {x0}~{x1}이 컬럼을 벗어난다"
            assert SAFE_TOP <= y0 and y1 <= SAFE_BOTTOM, \
                f"scenes[{index}]({role}) 프레임 {number}: 세로 {y0}~{y1}이 안전 영역을 벗어난다"


@needs_ffmpeg
def test_a_long_element_turns_on_at_exactly_its_first_frame(tmp_path: Path) -> None:
    """장면 경계가 `align()`의 프레임 번호와 맞는다 — 세로와 같은 측정이다
    (`test_overlay.test_an_element_turns_on_at_exactly_its_first_frame`)."""
    scenes = {
        "schema_version": 1, "type": "quiz", "format": "long",
        "scenes": [scene("hook", 1.233), scene("cta", 1.0, text="여기부터 보인다")],
    }
    video = video_renderer.render(long_project(), scenes, run_dir=tmp_path)
    first = align(scenes).frame_spans[1][0]

    frames = gray_frames(video, [first - 1, first])

    assert ink_box(frames[first - 1]) is None
    assert ink_box(frames[first]) is not None


@needs_ffmpeg
def test_a_tall_image_background_fills_the_landscape_canvas(tmp_path: Path) -> None:
    """세로 이미지를 가로 캔버스에 채운다 — 모션이 걸려도 빈 영역이 남지 않는다 (#34)."""
    image = tmp_path / "tall.png"
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "color=c=white:s=360x1920",
         "-frames:v", "1", str(image)],
        check=True, capture_output=True,
    )
    project = long_project(
        background={"kind": "image", "value": image.name,
                    "motion": {"kind": "zoom_in", "strength": 0.08}},
    )
    scenes = {"schema_version": 1, "type": "quiz", "format": "long",
              "scenes": [scene("hook", 0.5)]}

    video = video_renderer.render(project, scenes, run_dir=tmp_path)

    frame = gray_frames(video, [0, 14])
    for number, pixels in frame.items():
        assert min(pixels) > 200, f"프레임 {number}에 배경이 덮지 못한 자리가 있다"


def test_human_overlays_follow_the_long_safe_area() -> None:
    """사람이 얹은 오버레이(#83)의 9칸은 형식의 안전 영역 모서리다 — 가로에는 정한 좌표가
    없어(11.9) 세로와 같은 규칙을 가로 안전 영역에 적용한다 (11.10)."""
    scenes = long_scenes(1)
    scenes["scenes"][0][overlay.SCENE_OVERLAYS] = [
        {"text": "왼쪽 위", "pos": "top-left", "size": 40, "weight": 700, "color": "white",
         "timing": "scene"},
        {"text": "오른쪽 아래", "pos": "bottom-right", "size": 40, "weight": 700,
         "color": "white", "timing": "scene"},
    ]

    drawn = {option(item, "text"): item for item in drawtexts(filters(scenes))}

    assert option(drawn["왼쪽 위"], "x") == str(SAFE_LEFT)
    assert option(drawn["왼쪽 위"], "y") == str(SAFE_TOP)
    assert option(drawn["오른쪽 아래"], "x") == f"({SAFE_RIGHT}-text_w)"
    assert option(drawn["오른쪽 아래"], "y") == str(SAFE_BOTTOM - 40)


# --- 명령줄 상한 (Windows 32,767자) -------------------------------------------


def render_command(scenes: dict[str, Any], tmp_path: Path) -> list[str]:
    project = long_project() if scenes.get("format") == "long" else long_project(
        render=long_project()["render"] | {"width": 1080, "height": 1920,
                                           "output": CANVASES["short"].output}
    )
    timeline = align(scenes)
    return build_command(
        project, run_dir=tmp_path, total_sec=timeline.total_sec,
        overlays=video_renderer.build_overlays(project, scenes, timeline=timeline),
        audio=video_renderer.build_audio(project, scenes, timeline=timeline, run_dir=tmp_path),
    )


def test_a_short_command_keeps_its_filtergraph_inline(tmp_path: Path) -> None:
    """세로 5문제는 상한 아래다 — 명령이 바뀌지 않아야 FFmpeg 6.x 사용자의 쇼츠가 그대로 돈다."""
    scenes = long_scenes(5)
    del scenes["format"]
    command = render_command(scenes, tmp_path)

    spilled, graph = video_renderer._spill_filtergraph(command)

    assert graph is None
    assert spilled == command


def test_a_long_command_moves_its_filtergraph_to_a_file(tmp_path: Path) -> None:
    """가로 10문제는 상한을 넘는다 — 그대로 넘기면 `Popen`이 WinError 206을 낸다."""
    command = render_command(long_scenes(10), tmp_path)
    inline = command[command.index("-filter_complex") + 1]
    assert len(subprocess.list2cmdline(command)) > video_renderer.COMMAND_LINE_LIMIT

    spilled, graph = video_renderer._spill_filtergraph(command)
    try:
        assert graph is not None
        assert "-filter_complex" not in spilled
        assert spilled[spilled.index("-/filter_complex") + 1] == str(graph)
        assert graph.read_text(encoding="utf-8") == inline
        assert len(subprocess.list2cmdline(spilled)) <= video_renderer.COMMAND_LINE_LIMIT
    finally:
        if graph is not None:
            graph.unlink()


@needs_ffmpeg
def test_the_render_removes_its_filtergraph_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """임시 그래프 파일은 렌더가 끝나면 지운다 — 실패해도 같다."""
    spilled: list[Path] = []
    original = video_renderer._spill_filtergraph

    def recording(command: list[str]) -> tuple[list[str], Path | None]:
        result = original(command)
        if result[1] is not None:
            spilled.append(result[1])
        return result

    monkeypatch.setattr(video_renderer, "_spill_filtergraph", recording)
    scenes = long_scenes(10)
    for item in scenes["scenes"]:
        item["duration"] = 0.2 if item["role"] != "countdown" else float(item["seconds"])

    video_renderer.render(long_project(), scenes, run_dir=tmp_path)

    assert len(spilled) == 1
    assert not spilled[0].exists()
