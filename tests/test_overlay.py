"""자막·텍스트 오버레이 번인 — 이슈 #20~#22의 완료 조건.

**두 층으로 갈라져 있다** (`test_video_renderer.py`와 같은 이유). 필터 문자열을 만드는 층은
FFmpeg 없이 돌고, 좌표·이스케이프·프레임 경계가 실제로 그렇게 나오는지는 진짜 렌더의 픽셀에서
확인한다. 후자는 FFmpeg가 없는 환경에서 건너뛴다.

수치의 출처는 전부 `docs/design/d1-video-design-spec.md` 5장이다. 이 파일은 그 표를 다시 적지
않고, 표가 요구하는 **성질**(안전 영역 안, 중심 x=500, 프리셋 교체가 레이아웃을 안 바꿈)을
확인한다 — 숫자를 두 곳에 적으면 스펙을 고칠 때 테스트가 함께 틀린다.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

from shorts_maker import overlay, video_renderer
from shorts_maker.assets import caption_styles
from shorts_maker.overlay import (
    CENTER_X,
    LAYOUTS,
    OverlayError,
    build,
    line_overflow,
    resolve_fonts,
)
from shorts_maker.schemas import project as project_schema
from shorts_maker.video_renderer import CANVAS_HEIGHT, CANVAS_WIDTH, align

needs_ffmpeg = pytest.mark.skipif(
    shutil.which("ffmpeg") is None, reason="FFmpeg가 없다 — 필터 생성 테스트만 돈다"
)

SAFE_TOP, SAFE_BOTTOM = 260, 1500
SAFE_LEFT, SAFE_RIGHT = 80, 920
"""확정 스펙 1장의 안전 영역. 상 260 / 하 420(=1920-1500) / 좌 80 / 우 160(=1080-920)."""

PUNCH = "구독 · 좋아요"
TAIL = "매일 새 상식 퀴즈"

CAPTION_ONSET = 0.90
"""`timing.caption_onset_sec` 기본값. 해설이 뜨는 시각이다 (확정 스펙 4장, #22).

렌더러는 이 값을 `project.json`에서 받는다 — 여기 적힌 것은 그 값을 흘려 넣는 테스트의
입력이지 렌더러의 기본값이 아니다.
"""


def scene(role: str, duration: float, **fields: Any) -> dict[str, Any]:
    return {"role": role, "duration": duration, **fields}


def quiz_scenes(
    question: str = "지구 표면의 약 71%를 덮고 있는 것은?",
    answer: str = "바다",
    hook: str = "이 4문제 다 맞히면 상식 천재",
    explanation: str = "태평양만으로도 지구 바다 면적의 약 46%를 차지한다",
) -> dict[str, Any]:
    """hook · (question · countdown · answer) · cta 한 벌. 장면 템플릿(#12)이 만드는 모양."""
    return {
        "schema_version": 1,
        "type": "quiz",
        "scenes": [
            scene("hook", 2.5, kicker="상식 퀴즈", text=hook),
            scene("question", 4.3, question_id=1, heading=question, text=question),
            scene("countdown", 3.0, question_id=1, heading=question, seconds=3),
            scene("answer", 3.4, question_id=1, heading=question, text=answer,
                  caption=explanation),
            scene("cta", 3.0, text="다음 문제도 풀어보세요"),
        ],
    }


def filters(scenes: dict[str, Any], *, style: str = "impact_yellow", **kwargs: Any) -> list[str]:
    timeline = align(scenes)
    return build(
        scenes,
        timeline.frame_spans,
        fps=timeline.fps,
        style=caption_styles()[style],
        fonts=resolve_fonts(None),
        cta_punch=kwargs.pop("cta_punch", PUNCH),
        cta_tail=kwargs.pop("cta_tail", TAIL),
        caption_onset=kwargs.pop("caption_onset", CAPTION_ONSET),
        **kwargs,
    )


def option(filter_string: str, name: str) -> str:
    """필터 문자열에서 옵션 하나를 꺼낸다. 값이 인용돼 있으면 인용을 벗긴다."""
    # 첫 옵션은 `drawtext=` 뒤에 붙으므로 구분자가 `:`가 아니라 `=`다.
    match = re.search(rf"(?:^|[:=]){name}=('[^']*'|[^:]*)", filter_string)
    assert match is not None, f"{name}이 없다: {filter_string}"
    return match.group(1).strip("'")


def drawtexts(filter_list: list[str]) -> list[str]:
    """`drawtext`만. 카운트다운 바는 `drawbox`라 `text`·`fontsize`가 없다 (#21)."""
    return [item for item in filter_list if item.startswith("drawtext=")]


def drawboxes(filter_list: list[str]) -> list[str]:
    return [item for item in filter_list if item.startswith("drawbox=")]


def texts(filter_list: list[str]) -> list[str]:
    return [option(item, "text") for item in drawtexts(filter_list)]


# --- 문구의 출처 (완료 조건: 렌더러에 고정 문자열이 없다) ---------------------


def test_the_kicker_and_heading_come_from_the_scene_fields() -> None:
    """**렌더러가 `상식 퀴즈`를 알지 못한다.** 타입이 통과 필드에 넣은 값을 그대로 그린다
    (#55, 확정 스펙 8장). 여기 고정 문자열이 생기면 두 번째 타입이 화면을 못 바꾼다."""
    scenes = quiz_scenes()
    scenes["scenes"][0]["kicker"] = "과학 퀴즈"
    scenes["scenes"][1]["heading"] = "달의 반지름은?"
    scenes["scenes"][2]["heading"] = "달의 반지름은?"
    scenes["scenes"][3]["heading"] = "달의 반지름은?"

    drawn = texts(filters(scenes))

    assert "과학 퀴즈" in drawn
    assert "달의 반지름은?" in drawn
    assert "상식 퀴즈" not in drawn


def test_the_hook_meta_is_computed_from_the_scene_list() -> None:
    """`문제 N개 · M초` (확정 스펙 5.1). 문제 수는 고유 `question_id` 수, 초는 duration 합이다
    — `quiz.json`을 열지 않고도 나온다 (PRD 7.4.1)."""
    scenes = quiz_scenes()
    # 4.3 + 3.0 + 3.4 = 10.7초짜리 문제 블록을 하나 더 붙인다.
    scenes["scenes"][4:4] = [
        scene("question", 4.3, question_id=2, heading="두 번째?", text="두 번째?"),
        scene("countdown", 3.0, question_id=2, heading="두 번째?", seconds=3),
        scene("answer", 3.4, question_id=2, heading="두 번째?", text="답"),
    ]

    drawn = texts(filters(scenes))

    assert "문제 2개 · 27초" in drawn


def test_the_question_index_counts_the_distinct_questions() -> None:
    """`Q1 / 1`. 총 문제 수도 `scenes.json`에서 나온다 (확정 스펙 5.2)."""
    scenes = quiz_scenes()
    scenes["scenes"][1]["question_id"] = 3
    scenes["scenes"][2]["question_id"] = 3
    scenes["scenes"][3]["question_id"] = 3

    assert "Q1 / 1" in texts(filters(scenes))


def test_the_vertical_index_is_the_ordinal_not_the_question_id() -> None:
    """한 파일을 나눈 쇼츠(#154)의 두 번째 묶음은 id가 5~8이다. id를 그대로 쓰면 `Q8 / 4`가
    된다 — 세로도 가로(11.5)처럼 영상 안의 순번이다 (확정 스펙 5.2)."""
    scenes = quiz_scenes()
    base = scenes["scenes"][1:4]
    body = []
    for question_id in (5, 6, 7, 8):
        for scene in base:
            body.append({**scene, "question_id": question_id})
    scenes["scenes"] = [scenes["scenes"][0], *body, scenes["scenes"][-1]]

    drawn = set(texts(filters(scenes)))
    assert {"Q1 / 4", "Q2 / 4", "Q3 / 4", "Q4 / 4"} <= drawn
    assert not any(text.startswith(("Q5 ", "Q8 ")) for text in drawn)


def test_the_cta_punch_and_tail_come_from_the_settings() -> None:
    """채널 브랜딩이라 콘텐츠가 아니다 (확정 스펙 5.5)."""
    drawn = texts(filters(quiz_scenes(), cta_punch="구독하기", cta_tail="내일 또 만나요"))

    assert "구독하기" in drawn
    assert "내일 또 만나요" in drawn


@pytest.mark.parametrize(
    ("key", "value"),
    [("cta_punch", "열 글자가 넘는 문구다"), ("cta_tail", "스물한 글자를 넘기는 아주 긴 꼬리 문구입니다")],
)
def test_an_overlong_cta_setting_stops_before_rendering(key: str, value: str) -> None:
    """설정값이라 초과는 사람의 오타다 — 인코딩을 시작하기 전에 멈춘다 (확정 스펙 5.5)."""
    with pytest.raises(OverlayError, match=f"render.{key}"):
        filters(quiz_scenes(), **{key: value})


def test_a_scene_without_text_draws_only_its_own_elements() -> None:
    """countdown에는 `text`가 없다 — 화면에 나오는 것은 숫자와 바뿐이다 (#21)."""
    scenes = {
        "schema_version": 1,
        "type": "quiz",
        "scenes": [scene("countdown", 3.0, seconds=3)],
    }

    drawn = filters(scenes)

    assert texts(drawn) == ["3", "2", "1"]
    # 트랙 1 + 채움 3.
    assert len(drawboxes(drawn)) == 4


# --- 카운트다운 (완료 조건: #21) ---------------------------------------------


def countdown_scenes(seconds: int) -> dict[str, Any]:
    """카운트다운 앞뒤로 장면이 있는 목록. 구간을 벗어나는지 보려면 앞뒤가 필요하다."""
    scenes = quiz_scenes()
    scenes["scenes"][2].update(seconds=seconds, duration=float(seconds))
    return scenes


def digit_windows(filter_list: list[str]) -> dict[str, str]:
    """숫자 → `enable` 식. 240px 요소만 카운트다운 숫자다 (확정 스펙 5.3)."""
    return {
        option(item, "text"): option(item, "enable")
        for item in drawtexts(filter_list)
        if option(item, "fontsize") == "240"
    }


def test_the_digits_count_down_one_second_each() -> None:
    """`countdown_sec` 기본값 3에서 3 → 2 → 1이 각 1초씩 (확정 스펙 5.3)."""
    scenes = countdown_scenes(3)
    start, end = align(scenes).frame_spans[2]

    windows = digit_windows(filters(scenes))

    assert list(windows) == ["3", "2", "1"]
    assert windows["3"] == f"gte(t,{start}/30)*lt(t,{start + 30}/30)"
    assert windows["2"] == f"gte(t,{start + 30}/30)*lt(t,{start + 60}/30)"
    # 마지막 숫자만 장면 끝까지 간다 — 프레임 반올림으로 남는 프레임에 화면이 비지 않는다.
    assert windows["1"] == f"gte(t,{start + 60}/30)*lt(t,{end}/30)"


def test_the_digit_count_follows_the_seconds_field() -> None:
    """`countdown_sec`를 4로 올리면 4부터 센다 — 렌더러에 3이 박혀 있지 않다."""
    assert list(digit_windows(filters(countdown_scenes(4)))) == ["4", "3", "2", "1"]


def test_the_countdown_never_draws_outside_its_scene() -> None:
    """숫자와 바 모두 countdown 장면 구간 안에서만 켜진다."""
    scenes = countdown_scenes(3)
    start, end = align(scenes).frame_spans[2]
    drawn = filters(scenes)

    countdown = drawboxes(drawn) + [
        item for item in drawtexts(drawn) if option(item, "fontsize") == "240"
    ]

    assert countdown
    for item in countdown:
        first, last = re.findall(r"t,(\d+)/30", option(item, "enable"))
        assert start <= int(first) < int(last) <= end


def test_the_progress_bar_empties_one_step_per_second() -> None:
    """연속 감소는 `drawbox`로 만들 수 없다 (확정 스펙 2.3의 실측). 숫자와 같은 박자로
    끊어 남은 시간을 전달한다 — 첫 초가 가득 차고 마지막 초가 1/N이다."""
    drawn = filters(countdown_scenes(3))

    widths = [int(option(item, "w")) for item in drawboxes(drawn)]

    # 트랙(가득 참) + 채움 3칸.
    assert widths == [840, 840, 560, 280]


def test_the_progress_bar_track_is_preset_independent() -> None:
    """트랙은 확정 스펙 5.3의 값이라 3종이 공통이고, 채움만 프리셋 강조색을 따른다."""
    for name, style in caption_styles().items():
        boxes = drawboxes(filters(countdown_scenes(3), style=name))
        accent = style.color("accent").replace("#", "0x")

        assert option(boxes[0], "color") == overlay.BAR_TRACK_COLOR
        assert {option(item, "color") for item in boxes[1:]} == {accent}


def test_the_bar_sits_in_the_text_column() -> None:
    """x80 w840 — 텍스트 컬럼과 같은 폭이다 (확정 스펙 1장, 5.3)."""
    boxes = drawboxes(filters(countdown_scenes(3)))

    assert option(boxes[0], "x") == str(SAFE_LEFT)
    assert int(option(boxes[0], "w")) == SAFE_RIGHT - SAFE_LEFT
    assert int(option(boxes[0], "y")) + int(option(boxes[0], "h")) <= SAFE_BOTTOM


def test_a_countdown_without_seconds_warns_instead_of_crashing(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """확정 검증이 요구하는 필드지만(`schemas/scenes.py`) 앱이 만든 프로젝트는 그 경로를
    지나지 않을 수 있다. 화면 하나가 비는 것이 렌더 전체를 잃는 것보다 낫다."""
    scenes = countdown_scenes(3)
    del scenes["scenes"][2]["seconds"]

    drawn = filters(scenes)

    assert not drawboxes(drawn)
    assert "seconds" in caplog.text


# --- 길이 티어 (완료 조건: 22자에서 76→64px, 39자에서 64→56px) ----------------


def target_size(filter_string: str) -> int:
    """이 인스턴스가 도착하는 폰트 크기.

    정답은 `min(132,79+...)` 시간 표현식이라 크기가 하나가 아니다 (#22) — `min`의 상한이
    목표 크기다. 나머지 요소는 정수 하나뿐이라 그대로 읽는다.
    """
    size = option(filter_string, "fontsize")
    grown = re.fullmatch(r"min\((\d+),.+\)", size)
    return int(grown.group(1) if grown else size)


def size_of(filter_list: list[str], text_start: str) -> int:
    found = next(
        item for item in drawtexts(filter_list)
        if option(item, "text").startswith(text_start)
    )
    return target_size(found)


def lines_of(filter_list: list[str], size: int, *, weight: str = "") -> list[str]:
    """그 크기로 그려진 줄들. 질문(700)과 hook(800)이 64px을 공유하므로 웨이트로 가른다.

    정답은 색 구간마다 인스턴스가 있어(5.4) 같은 줄이 여러 번 나온다 — 중복을 지운다.
    """
    return sorted({
        option(item, "text")
        for item in drawtexts(filter_list)
        if target_size(item) == size and weight in option(item, "fontfile")
    })


def test_a_short_hook_uses_the_large_tier() -> None:
    """≤22자 → 76px 2줄 (확정 스펙 5.1)."""
    drawn = filters(quiz_scenes(hook="스물두 글자까지는 큰 티어를 그대로 쓴다"))

    assert size_of(drawn, "스물두") == 76
    assert len(lines_of(drawn, 76, weight="ExtraBold")) == 2


def test_a_long_hook_drops_to_the_small_tier() -> None:
    """23~36자 → 64px. 경계 한 글자로 갈린다 (위 테스트의 22자와 짝이다)."""
    drawn = filters(quiz_scenes(hook="스물세 글자부터는 작은 티어로 내려서 쓴다"))

    assert size_of(drawn, "스물세") == 64


def test_the_longest_hook_still_fits_three_lines() -> None:
    """상한 36자가 13자/줄에서 3줄 안에 들어간다 — `quiz.hook_max_len`이 나온 계산이다."""
    drawn = filters(quiz_scenes(hook="서른여섯 글자를 꽉 채운 후킹 문구를 여기에 적어서 세 줄로 쓴다"))

    assert len(lines_of(drawn, 64, weight="ExtraBold")) == 3


def test_a_long_question_drops_a_tier_and_moves_down() -> None:
    """40~45자 → 56px, y664 (확정 스펙 5.2). 위치까지 함께 바뀐다."""
    short = "서른아홉 글자까지는 큰 티어로 그리고 줄 수는 세 줄을 넘지 않게 쓴다"
    long = "마흔 글자가 되면 작은 티어로 내려가고 시작 위치도 아래로 조금씩 옮긴다"
    assert len(short) == 39 and len(long) == 40

    small = filters(quiz_scenes(question=short))
    smaller = filters(quiz_scenes(question=long))

    assert size_of(small, "서른아홉") == 64
    assert size_of(smaller, "마흔") == 56
    first = next(
        item for item in drawtexts(smaller) if option(item, "text").startswith("마흔")
    )
    assert option(first, "y") == "664"


def test_a_one_word_answer_uses_the_biggest_tier() -> None:
    """1~6자 → 132px 1줄 (확정 스펙 5.4)."""
    drawn = filters(quiz_scenes(answer="바다"))

    assert size_of(drawn, "바다") == 132


def test_a_long_answer_drops_to_two_lines() -> None:
    """7~20자 → 84px 최대 2줄 (10자/줄)."""
    drawn = filters(quiz_scenes(answer="아주 긴 정답 문구가 들어온 경우"))

    assert len(lines_of(drawn, 84)) == 2


def test_an_overlong_text_still_draws_and_warns(caplog: pytest.LogCaptureFixture) -> None:
    """생성 단계가 막는 상한이지만(#56) 사람이 고친 `scenes.json`은 그 경로를 안 지난다.
    그리지 않는 것보다 넘치더라도 그리는 편이 낫다 — 어긋난 것이 보여야 고친다."""
    drawn = filters(quiz_scenes(explanation="해" * 120))

    assert any(option(item, "fontsize") == "36" for item in drawtexts(drawn))
    assert "상한" in caplog.text


# --- 배치 (완료 조건: 중심 x=500, 상단 고정, 한 인스턴스가 두 장면을 덮는다) ---


def test_every_line_is_centred_on_500_not_540() -> None:
    """우측 160px가 Shorts 사이드 버튼 영역이다 (확정 스펙 1장)."""
    for item in drawtexts(filters(quiz_scenes())):
        assert option(item, "x") == f"({CENTER_X}-text_w/2)"


def test_the_question_keeps_its_first_line_fixed_across_line_counts() -> None:
    """상단 정렬이다 — 줄 수가 변해도 첫 줄이 안 움직인다 (확정 스펙 5.2)."""
    two = filters(quiz_scenes(question="두 줄짜리 질문은 여기까지만 쓴다"))
    three = filters(quiz_scenes(question="세 줄이 되는 질문은 이만큼 더 길게 이어서 쓴다"))

    assert option(two[0 + _index_of(two, "두 줄짜리")], "y") == "648"
    assert option(three[_index_of(three, "세 줄이")], "y") == "648"


def _index_of(filter_list: list[str], start: str) -> int:
    return next(
        index for index, item in enumerate(filter_list)
        if item.startswith("drawtext=") and option(item, "text").startswith(start)
    )


ANSWER_BOX = (1000, 1224)
"""정답 박스 y1000 h224 (확정 스펙 5.4). 티어가 갈려도 같은 박스라 해설 y1300이 안전하다."""

ANSWER_CENTRE_Y = 1112


def evaluate(expression: str, *, t: float, text_h: float) -> float:
    """`drawtext`의 `y`·`fontsize` 표현식을 계산한다.

    산술과 `min`뿐이라 파이썬 문법과 같다. 표현식을 문자열로 비교하면 같은 배치를 다르게
    적기만 해도 테스트가 깨지므로, 실제로 어디에 서는지를 본다.
    """
    return eval(  # noqa: S307 — 테스트가 방금 만든 문자열이다
        expression, {"__builtins__": {}}, {"t": t, "text_h": text_h, "min": min}
    )


def window(filter_string: str) -> tuple[int, int]:
    """`enable`이 여는 (시작 프레임, 끝 프레임)."""
    match = re.fullmatch(
        r"gte\(t,(\d+)/30\)\*lt\(t,(\d+)/30\)", option(filter_string, "enable")
    )
    assert match is not None, f"프레임 구간이 아니다: {filter_string}"
    return int(match.group(1)), int(match.group(2))


def answer_lines(filter_list: list[str]) -> list[str]:
    """정답 인스턴스들. 800 웨이트에 표현식 크기를 가진 것이 정답뿐이다 (#22)."""
    return [
        item for item in drawtexts(filter_list) if option(item, "fontsize").startswith("min(")
    ]


@pytest.mark.parametrize(
    ("answer", "size", "lines"),
    [("바다", 132, 1), ("아주 긴 정답 문구가 들어온 경우", 84, 2)],
    ids=["T1", "T2"],
)
def test_the_answer_block_stays_centred_on_its_box(
    answer: str, size: int, lines: int
) -> None:
    """정답 박스는 y1000 h224 고정, 중심 (500, 1112) (확정 스펙 5.4).

    **좌표가 표현식이라 잉크 높이를 넣고 계산한다** (#22). 목표 크기에서 잉크가 글자 크기를
    꽉 채우는 최악의 경우로 재면 박스를 벗어나는지가 드러난다.
    """
    drawn = answer_lines(filters(quiz_scenes(answer=answer)))
    grown = 10.0  # 확대가 끝나고도 남는 시각. `min`이 목표 크기로 묶는다.

    tops = {
        evaluate(option(item, "y"), t=grown, text_h=size) for item in drawn
    }
    assert len(tops) == lines, "줄 수만큼 서로 다른 y가 나와야 한다"

    block_top, block_bottom = min(tops), max(tops) + size
    assert (block_top + block_bottom) / 2 == pytest.approx(ANSWER_CENTRE_Y)
    assert ANSWER_BOX[0] <= block_top and block_bottom <= ANSWER_BOX[1]


def test_the_answer_keeps_its_centre_while_it_grows() -> None:
    """확대 중에도 중심이 (500, 1112)다 (확정 스펙 2.2, #22).

    `text_h`가 매 프레임 갱신되는 것이 실측됐으므로 좌표를 티어별로 미리 고정하지 않는다.
    잉크 높이가 크기에 비례한다고 보면, 어느 시점에서 재도 중심이 같아야 한다.
    """
    drawn = answer_lines(filters(quiz_scenes(answer="바다")))
    assert len(drawn) == 2, "등장색·강조색 두 구간이다 (5.4)"

    for item in drawn:
        for t in (0.2, 0.3, 0.4, 0.5, 3.0):
            size = evaluate(option(item, "fontsize"), t=t, text_h=0)
            # 잉크가 글자 크기를 꽉 채운다고 두고 잰다. 실제 비율이 얼마든 중심은 같다.
            top = evaluate(option(item, "y"), t=t, text_h=size)
            assert top + size / 2 == pytest.approx(ANSWER_CENTRE_Y)


def test_the_answer_reaches_its_tier_size_and_stops() -> None:
    """0.15초 시작 크기 → 0.50초 목표 크기, 그 뒤 고정 (확정 스펙 5.4의 타임라인).

    **시각은 프레임 경계로 읽는다.** 0.15초는 30fps에서 프레임 4.5에 떨어지므로 스펙의 초를
    그대로 넣으면 시작 크기가 나오지 않는다 — 구간과 램프가 같은 프레임에서 시작하는지가
    확인할 값이다 (`overlay._frames`).
    """
    scenes = quiz_scenes(answer="바다")
    start = align(scenes).frame_spans[3][0] / 30
    item = answer_lines(filters(scenes))[0]

    def size(seconds: float) -> float:
        frame = round(seconds * 30)
        return evaluate(option(item, "fontsize"), t=start + frame / 30, text_h=0)

    assert size(overlay.ANSWER_ONSET_SEC) == pytest.approx(79)
    assert size(overlay.ANSWER_GROWN_SEC) == pytest.approx(132)
    # 목표에서 멈춘다 — `min`이 없으면 장면 끝에서 화면 밖까지 자란다.
    assert size(3.0) == 132
    assert size(0.20) < size(0.30) < size(0.40) < size(0.50)


def test_the_answer_switches_colour_without_a_gap_or_an_overlap() -> None:
    """등장색 → 강조색은 1프레임 전환이라 인스턴스 교체다 (확정 스펙 5.4). 두 구간이 겹치면
    같은 자리에 두 색이 함께 그려지고, 벌어지면 정답이 한 프레임 사라진다."""
    scenes = quiz_scenes(answer="바다")
    style = caption_styles()["impact_yellow"]
    drawn = answer_lines(filters(scenes))
    start, end = align(scenes).frame_spans[3]

    windows = {option(item, "fontcolor"): window(item) for item in drawn}
    onset = windows[style.color("answer_onset").replace("#", "0x")]
    accent = windows[style.color("accent").replace("#", "0x")]

    assert onset[0] == start + round(overlay.ANSWER_ONSET_SEC * 30)
    assert onset[1] == accent[0], "전환 프레임에 틈도 겹침도 없다"
    assert accent[0] == start + round(overlay.ANSWER_ACCENT_SEC * 30)
    assert accent[1] == end


def test_the_answer_is_not_drawn_before_its_onset() -> None:
    """t=0.00~0.15는 미표시다 (확정 스펙 5.4). 장면이 시작하자마자 정답이 보이면 질문이
    감쇠색으로 바뀌는 순간과 겹쳐 공개의 인상이 사라진다."""
    scenes = quiz_scenes(answer="바다")
    start = align(scenes).frame_spans[3][0]

    for item in answer_lines(filters(scenes)):
        assert window(item)[0] > start


def test_a_scene_too_short_for_the_animation_falls_back_to_the_target_size(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """확정 검증을 지난 장면은 `min_duration_sec`(1.2초) 이상이라 여기 오지 않는다. 사람이
    길이를 줄인 `scenes.json`에서 반쯤 커진 채로 끝나는 것보다 목표 크기가 낫다."""
    scenes = quiz_scenes()
    scenes["scenes"][3]["duration"] = 0.4

    drawn = filters(scenes)

    assert not answer_lines(drawn), "표현식 크기가 남아 있으면 확대를 그대로 그린 것이다"
    assert size_of(drawn, "바다") == 132
    assert "확대" in caplog.text


def test_the_explanation_waits_for_the_caption_onset() -> None:
    """해설은 장면 시작이 아니라 `caption_onset` 뒤에 뜬다 (확정 스펙 4장, #22).
    **값이 `project.json`에서 온다** — 렌더러에 0.9가 박혀 있으면 #16의 하한 계산과 갈린다."""
    scenes = quiz_scenes()
    start, end = align(scenes).frame_spans[3]

    for onset in (CAPTION_ONSET, 1.5):
        drawn = filters(scenes, caption_onset=onset)
        explanation = next(
            item for item in drawtexts(drawn) if option(item, "text").startswith("태평양만")
        )
        assert option(explanation, "enable") == (
            f"gte(t,{start + round(onset * 30)}/30)*lt(t,{end}/30)"
        )


def test_an_explanation_that_would_never_show_is_drawn_from_the_start(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """#16이 하한에 이 값을 넣으므로 확정된 장면에서는 일어나지 않는다. 사람이 고친 길이에서
    해설을 통째로 잃는 것보다 일찍 띄우는 편이 낫다."""
    scenes = quiz_scenes()
    start, end = align(scenes).frame_spans[3]

    drawn = filters(scenes, caption_onset=99.0)

    explanation = next(
        item for item in drawtexts(drawn) if option(item, "text").startswith("태평양만")
    )
    assert option(explanation, "enable") == f"gte(t,{start}/30)*lt(t,{end}/30)"
    assert "해설" in caplog.text


def test_one_instance_covers_the_question_and_countdown() -> None:
    """좌표·크기·색이 같아야 성립하는 전제라 인스턴스를 나누지 않는다 (확정 스펙 5.3).
    나누면 두 장면 사이에서 질문이 한 프레임 깜빡인다."""
    scenes = quiz_scenes()
    drawn = filters(scenes)
    timeline = align(scenes)
    question_start = timeline.frame_spans[1][0]
    countdown_end = timeline.frame_spans[2][1]

    headings = [
        item for item in drawtexts(drawn) if option(item, "text").startswith("지구 표면")
    ]
    body = [item for item in headings if "0xFFFFFF" in item]

    assert body, "본문색 질문이 없다"
    for item in body:
        assert option(item, "enable") == (
            f"gte(t,{question_start}/30)*lt(t,{countdown_end}/30)"
        )


def test_the_answer_scene_replaces_the_question_with_the_dimmed_colour() -> None:
    """정답 장면에서는 질문·index가 감쇠색이다 (확정 스펙 5.4). 색이 갈리므로 인스턴스도
    갈린다 — 같은 좌표에 두 인스턴스가 구간을 나눠 갖는다."""
    scenes = quiz_scenes()
    drawn = filters(scenes)
    dimmed = caption_styles()["impact_yellow"].color("dimmed").replace("#", "0x")
    answer_span = align(scenes).frame_spans[3]

    faded = [item for item in drawn if dimmed in item]

    assert {option(item, "text") for item in faded} >= {"Q1 / 1"}
    for item in faded:
        assert option(item, "enable") == (
            f"gte(t,{answer_span[0]}/30)*lt(t,{answer_span[1]}/30)"
        )


def test_scene_spans_never_overlap() -> None:
    """`between(t,a,b)`는 양끝을 포함해서 경계 프레임에 앞뒤 요소가 겹친다. `gte`/`lt`로
    열어야 경계 프레임이 새 장면 것이 된다."""
    for item in filters(quiz_scenes()):
        assert re.fullmatch(r"gte\(t,\d+/30\)\*lt\(t,\d+/30\)", option(item, "enable"))


# --- 사람이 얹은 텍스트 오버레이 (#83, D2 확정 스펙 7.2) ---------------------


def overlay_on(scenes: dict[str, Any], index: int, **fields: Any) -> dict[str, Any]:
    """장면 하나에 오버레이를 얹는다.

    **실제 경로는 `project.json` → `apply_scene_overrides`다** (`test_video_renderer.py`가
    그쪽을 지킨다). 여기서 장면에 직접 넣는 것은 이 층의 계약이 "장면에 얹혀 온 값을 그린다"
    이기 때문이고, 실제 렌더 테스트는 프로젝트를 지나는 쪽을 쓴다.
    """
    item = {
        "id": "o1",
        "text": OVERLAY_TEXT,
        "pos": "bottom-center",
        "offset": {"x": 0, "y": 0},
        "color": "preset",
        "size": 40,
        "weight": 700,
        "timing": "scene",
    } | fields
    scenes["scenes"][index][overlay.SCENE_OVERLAYS] = [item]
    return item


OVERLAY_TEXT = "여기 주목"


def overlay_drawn(filter_list: list[str], text: str = OVERLAY_TEXT) -> list[str]:
    return [item for item in drawtexts(filter_list) if option(item, "text") == text]


def test_the_overlay_contract_names_match_the_schema() -> None:
    """색 이름과 크기 후보의 출처는 스키마이고, 이 모듈은 그것을 역할·두께로 옮긴다.

    **두 곳이 갈리면 `KeyError`로 렌더가 죽는다** — 계약이 허용한 값이 그릴 수 없는 값이 된다.
    """
    assert set(overlay.OVERLAY_COLOR_ROLES) == set(project_schema.OVERLAY_COLORS)
    assert set(overlay.OVERLAY_BORDERW) == set(project_schema.OVERLAY_SIZES)
    style = caption_styles()["impact_yellow"]
    for role in overlay.OVERLAY_COLOR_ROLES.values():
        assert style.color(role).startswith("#")


def test_an_overlay_is_drawn_after_the_captions() -> None:
    """필터 순서가 그리는 순서다 — 사람이 나중에 얹은 것이 자막 아래로 들어가면 안 된다."""
    scenes = quiz_scenes()
    overlay_on(scenes, 3)

    drawn = filters(scenes)

    assert option(drawn[-1], "text") == OVERLAY_TEXT


def test_an_overlay_only_shows_on_its_own_scene() -> None:
    scenes = quiz_scenes()
    overlay_on(scenes, 3)
    span = align(scenes).frame_spans[3]

    (item,) = overlay_drawn(filters(scenes))

    assert option(item, "enable") == f"gte(t,{span[0]}/30)*lt(t,{span[1]}/30)"


@pytest.mark.parametrize(
    ("position", "x"),
    [
        ("top-left", str(SAFE_LEFT)),
        ("mid-center", f"({CENTER_X}-text_w/2)"),
        ("bottom-right", f"({SAFE_RIGHT}-text_w)"),
    ],
)
def test_the_nine_cells_anchor_to_the_safe_area(position: str, x: str) -> None:
    """9칸의 모서리가 안전 영역의 모서리다 (확정 스펙 1장 + 7.2). `offset` 0이면 자막과 같은
    사각형 안에 들어온다."""
    scenes = quiz_scenes()
    overlay_on(scenes, 0, pos=position)

    (item,) = overlay_drawn(filters(scenes))

    assert option(item, "x") == x


def test_the_offset_measures_from_the_chosen_corner() -> None:
    """`bottom`에서 `y`를 키우면 **위로** 올라간다 — 값을 키우면 고른 모서리에서 멀어진다."""
    scenes = quiz_scenes()
    overlay_on(scenes, 0, pos="bottom-left", offset={"x": 24, "y": 0})
    (edge,) = overlay_drawn(filters(scenes))

    overlay_on(scenes, 0, pos="bottom-left", offset={"x": 24, "y": 100})
    (raised,) = overlay_drawn(filters(scenes))

    assert int(option(raised, "y")) == int(option(edge, "y")) - 100

    # `top`에서는 같은 값이 아래로 내려간다 — 기준 모서리가 반대편이다.
    overlay_on(scenes, 0, pos="top-left", offset={"x": 24, "y": 100})
    (top,) = overlay_drawn(filters(scenes))
    assert int(option(top, "y")) == SAFE_TOP + 100
    assert option(raised, "x") == option(top, "x") == str(SAFE_LEFT + 24)
    # 오른쪽 칸에서도 같다 — `x`를 키우면 오른쪽 모서리에서 멀어진다.
    overlay_on(scenes, 0, pos="top-right", offset={"x": 24, "y": 0})
    (right,) = overlay_drawn(filters(scenes))
    assert option(right, "x") == f"({SAFE_RIGHT - 24}-text_w)"


def test_the_bottom_row_keeps_the_whole_block_inside() -> None:
    """여러 줄이면 블록 높이만큼 위에서 시작한다 — 마지막 줄이 안전 영역을 넘지 않는다."""
    scenes = quiz_scenes()
    item = overlay_on(scenes, 0, pos="bottom-center", text="첫 줄\n둘째 줄")

    ys = [int(option(drawn, "y")) for drawn in overlay_drawn(filters(scenes), "둘째 줄")]

    assert ys == [SAFE_BOTTOM - item["size"]]


def test_each_line_is_its_own_drawtext() -> None:
    """`drawtext`의 여러 줄은 왼쪽 정렬로만 쌓인다 (모듈 주석). 줄 간격은 우리가 정한 `y`다."""
    scenes = quiz_scenes()
    item = overlay_on(scenes, 0, pos="top-left", text="첫 줄\n둘째 줄\n셋째 줄", size=56)

    first = overlay_drawn(filters(scenes), "첫 줄")
    second = overlay_drawn(filters(scenes), "둘째 줄")

    assert len(first) == len(second) == 1
    step = int(option(second[0], "y")) - int(option(first[0], "y"))
    assert step == round(item["size"] * overlay.OVERLAY_LINE_RATIO)


def test_a_blank_line_takes_space_without_drawing() -> None:
    """사람이 넣은 줄 사이 여백이다. 빈 `drawtext`는 경고만 내고 아무것도 그리지 않는다."""
    scenes = quiz_scenes()
    item = overlay_on(scenes, 0, pos="top-left", text="위\n\n아래")

    drawn = filters(scenes)

    assert len(overlay_drawn(drawn, "")) == 0
    gap = int(option(overlay_drawn(drawn, "아래")[0], "y")) - int(
        option(overlay_drawn(drawn, "위")[0], "y")
    )
    assert gap == 2 * round(item["size"] * overlay.OVERLAY_LINE_RATIO)


def test_the_preset_colour_follows_the_caption_style() -> None:
    """**값을 복사하지 않는다** (확정 스펙 7.2). 복사하면 스타일 교체 후 조합이 △로 내려가도
    드러나지 않는다."""
    scenes = quiz_scenes()
    overlay_on(scenes, 0, color="preset")

    for name, style in caption_styles().items():
        (item,) = overlay_drawn(filters(scenes, style=name))
        assert option(item, "fontcolor") == style.color("accent").replace("#", "0x")


def test_white_and_muted_also_come_from_the_preset() -> None:
    """렌더러에 색값을 적지 않는다 (D1 확정 스펙 6장) — 그래서 `white`도 프리셋의 `body`다."""
    scenes = quiz_scenes()
    style = caption_styles()["neon_mint"]

    overlay_on(scenes, 0, color="white")
    (white,) = overlay_drawn(filters(scenes, style="neon_mint"))
    overlay_on(scenes, 0, color="muted")
    (muted,) = overlay_drawn(filters(scenes, style="neon_mint"))

    assert option(white, "fontcolor") == style.color("body").replace("#", "0x")
    assert option(muted, "fontcolor") == style.color("secondary").replace("#", "0x")


def test_the_size_decides_the_border_thickness() -> None:
    """외곽선이 이 디자인의 지배적 요소라 크기마다 두께가 갈린다 (D1 확정 스펙 2.1)."""
    scenes = quiz_scenes()

    for size, borderw in overlay.OVERLAY_BORDERW.items():
        overlay_on(scenes, 0, size=size)
        (item,) = overlay_drawn(filters(scenes))
        assert int(option(item, "borderw")) == borderw
        assert option(item, "fontsize") == str(size)


def test_each_weight_picks_the_bundled_file() -> None:
    """`drawtext`는 웨이트를 고를 수 없어 파일 1개 = 웨이트 1개다 (확정 스펙 9장)."""
    scenes = quiz_scenes()
    fonts = resolve_fonts(None)

    for weight in project_schema.OVERLAY_WEIGHTS:
        overlay_on(scenes, 0, weight=weight)
        (item,) = overlay_drawn(filters(scenes))
        assert option(item, "fontfile") == overlay.escape_path(fonts.path(weight))


def test_a_timing_window_is_clamped_to_the_scene_end() -> None:
    """끝 시각은 `align()`이 준 장면 끝이다 — `duration`으로 다시 누적하지 않는다 (PRD 7.7)."""
    scenes = quiz_scenes()
    start, end = align(scenes).frame_spans[3]
    overlay_on(scenes, 3, timing={"start": 0.5, "dur": 60.0})

    (item,) = overlay_drawn(filters(scenes))

    assert option(item, "enable") == f"gte(t,{start + 15}/30)*lt(t,{end}/30)"


def test_a_timing_window_shorter_than_the_scene_ends_early() -> None:
    scenes = quiz_scenes()
    start, end = align(scenes).frame_spans[3]
    overlay_on(scenes, 3, timing={"start": 0.0, "dur": 1.0})

    (item,) = overlay_drawn(filters(scenes))

    assert option(item, "enable") == f"gte(t,{start}/30)*lt(t,{start + 30}/30)"
    assert start + 30 < end


def test_a_window_that_starts_after_the_scene_draws_nothing(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """장면 길이를 줄이면 창이 함께 잘린다 (#82와 함께 쓰는 자리). 그릴 것이 없으면 남기지
    않고, 왜 안 보이는지는 로그에 있다."""
    scenes = quiz_scenes()
    overlay_on(scenes, 3, timing={"start": 30.0, "dur": 1.0})

    with caplog.at_level("WARNING"):
        drawn = filters(scenes)

    assert overlay_drawn(drawn) == []
    assert "장면" in caplog.text


@pytest.mark.parametrize("text", ["50% 할인", "시각 12:30", "'따옴표'"])
def test_overlay_text_survives_the_escape_rules(text: str) -> None:
    """자막과 같은 경로를 지난다 — `%`는 `expansion=none`이 막고 `:`·`'`는 이스케이프된다
    (D1 확정 스펙 7.4). 요소가 통째로 비는 종류의 오류다."""
    scenes = quiz_scenes()
    overlay_on(scenes, 0, text=text)

    # 이스케이프를 지난 뒤라 원문과 같은 문자열이 아니다 — 자막과 **같은 함수**를 지났는지를
    # 본다 (`_escape`, 규칙은 D1 확정 스펙 7.4). 따옴표가 든 값은 `option`으로 꺼낼 수 없어
    # (인용이 세 겹이다) 필터 문자열에서 찾는다.
    drawn = [item for item in drawtexts(filters(scenes)) if overlay._escape(text) in item]

    assert len(drawn) == 1
    assert "expansion=none" in drawn[0]


def test_a_line_wider_than_the_column_is_warned_not_wrapped(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """자동 줄바꿈이 없다 (확정 스펙 7.2) — 사람이 넣은 줄과 계산된 줄이 섞이면 화면과 입력이
    갈린다. 넘침은 프리뷰 정지 프레임에 그대로 보인다 (7.5)."""
    scenes = quiz_scenes()
    long_line = "여" * 40
    overlay_on(scenes, 0, text=long_line, size=56)

    with caplog.at_level("WARNING"):
        drawn = filters(scenes)

    assert len(overlay_drawn(drawn, long_line)) == 1
    assert "컬럼" in caplog.text


# --- 프리셋 (완료 조건: 3종이 색만 바꾼다) -----------------------------------


def layout_only(filter_string: str) -> str:
    """색·외곽선·그림자를 지운 필터. 남는 것이 레이아웃이다."""
    return re.sub(
        r"(?:^|:)(fontcolor|bordercolor|borderw|shadowx|shadowy|shadowcolor|color)=[^:]*",
        "",
        filter_string,
    )


def test_swapping_the_style_changes_colours_only() -> None:
    """좌표·크기·줄 수는 3종 공통이다 (확정 스펙 6.1). 프리셋 교체로 레이아웃이 회귀하면
    #38이 프리셋을 뺀 이유가 사라진다."""
    scenes = quiz_scenes()

    layouts = {
        name: [layout_only(item) for item in filters(scenes, style=name)]
        for name in caption_styles()
    }

    reference = layouts["impact_yellow"]
    for name, drawn in layouts.items():
        assert drawn == reference, f"{name}이 레이아웃을 바꾼다"
    # 색은 실제로 갈린다 — 위 비교가 전부를 지워서 통과한 것이 아님을 보인다.
    assert filters(scenes, style="neon_mint") != filters(scenes, style="impact_yellow")


def test_the_shadowless_preset_draws_no_shadow_and_thickens_the_answer() -> None:
    """P2는 그림자 대신 정답 외곽선을 두껍게 한다 (확정 스펙 6.1)."""
    mint = filters(quiz_scenes(), style="neon_mint")
    yellow = filters(quiz_scenes(), style="impact_yellow")

    assert not any("shadowcolor" in item for item in mint)
    assert any("shadowcolor" in item for item in yellow)
    bonus = caption_styles()["neon_mint"].answer_border_bonus
    assert int(option(mint[_index_of(mint, "바다")], "borderw")) == (
        int(option(yellow[_index_of(yellow, "바다")], "borderw")) + bonus
    )


def test_the_shadow_opacity_follows_the_preset() -> None:
    """요소별 값은 P1 기준이고 프리셋이 그 기준을 옮긴다 (`SHADOW_BASELINE`). 절대값으로
    적으면 P3에서 요소 사이의 관계가 깨진다."""
    yellow = filters(quiz_scenes())
    orange = filters(quiz_scenes(), style="orange_card")

    def alpha(filter_list: list[str], start: str) -> float:
        item = filter_list[_index_of(filter_list, start)]
        return float(option(item, "shadowcolor").split("@")[1])

    assert alpha(yellow, "이 4문제") == pytest.approx(0.5)
    assert alpha(orange, "이 4문제") == pytest.approx(0.55)
    # 질문은 기준의 0.9배(0.45/0.5)라 프리셋을 따라 함께 움직인다.
    assert alpha(orange, "지구 표면") == pytest.approx(0.55 * 0.9, abs=0.001)


def test_an_unknown_style_lists_the_bundled_ones() -> None:
    with pytest.raises(OverlayError, match="impact_yellow"):
        overlay.style_for("없는_스타일")


# --- 이스케이프 (실측: docs/design/d1-video-design-spec.md 7.4) ---------------


def test_percent_signs_survive_because_expansion_is_off() -> None:
    """`%`는 `%{...}` 확장의 도입 문자라 기본 모드에서는 그 요소가 통째로 빈다. 백분율은
    퀴즈 문장에 흔하다."""
    drawn = filters(quiz_scenes(question="지구 표면의 약 71%를 덮는 것은?"))

    percent = [item for item in drawtexts(drawn) if "71%" in option(item, "text")]
    assert percent
    for item in percent:
        assert option(item, "expansion") == "none"


@pytest.mark.parametrize(
    "text",
    ["비율은 3:1이다", "오늘's 퀴즈", "역슬래시\\하나", "하나, 둘, 셋", "[정답] 태평양", "a=b;c"],
)
def test_special_characters_are_escaped_not_dropped(text: str) -> None:
    """필터 문법을 깨지 않으면서 문자가 남아야 한다. 픽셀 대조는 아래 렌더 테스트가 한다."""
    escaped = overlay._escape(text)

    assert ":" not in escaped.replace("\\:", "")
    assert escaped.count("'") % 2 == 0 or "\\'" in escaped


# --- 폰트 (완료 조건: 잘못된 폰트를 렌더 시작 전에 잡는다) --------------------


def test_the_bundled_weights_are_used_when_no_font_is_set() -> None:
    """확정 스펙 9장의 세 웨이트. 정답·hook은 800, 질문은 700, 해설은 500이다."""
    fonts = resolve_fonts(None)

    assert {800, 700, 500} == set(fonts.paths)
    assert len({str(path) for path in fonts.paths.values()}) == 3


def test_a_missing_font_file_says_what_to_do(tmp_path: Path) -> None:
    with pytest.raises(OverlayError, match="번들 Pretendard"):
        resolve_fonts(str(tmp_path / "없는폰트.otf"))


@needs_ffmpeg
def test_a_font_without_korean_is_rejected_before_rendering(tmp_path: Path) -> None:
    """한글 글리프가 없는 폰트는 `.notdef`(빈 사각형)를 그리므로 잉크 유무로는 못 잡는다 —
    서로 다른 두 글자가 같은 그림인지를 본다 (`KOREAN_PROBE`)."""
    latin = _latin_only_font(tmp_path)
    if latin is None:
        pytest.skip("한글 없는 폰트를 만들 수 없다 (fontTools 없음)")

    with pytest.raises(OverlayError, match="한글"):
        resolve_fonts(str(latin))


def _latin_only_font(tmp_path: Path) -> Path | None:
    """번들 폰트에서 한글을 들어낸 사본. 라틴 전용 폰트를 저장소에 커밋하지 않기 위함이다."""
    try:
        from fontTools import subset
        from fontTools.ttLib import TTFont
    except ImportError:
        return None

    font = TTFont(overlay.font_path(700))
    subset.Subsetter(options=subset.Options(notdef_outline=True)).subset(font)
    target = tmp_path / "latin-only.otf"
    font.save(target)
    return target


@needs_ffmpeg
def test_a_file_that_is_not_a_font_is_rejected(tmp_path: Path) -> None:
    fake = tmp_path / "fake.otf"
    fake.write_bytes("이것은 폰트가 아니다".encode())

    with pytest.raises(OverlayError, match="폰트 파일을 열 수 없다"):
        resolve_fonts(str(fake))


# --- 실제 렌더 (FFmpeg 필요) -------------------------------------------------


def project_with(**render: Any) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "type": "quiz",
        "language": "ko",
        "scenes": "scenes.json",
        "background": {"kind": "color", "value": "#101A33"},
        "audio": {"voice": None, "music": None, "sfx_volume": 1.0},
        "render": {
            "width": CANVAS_WIDTH, "height": CANVAS_HEIGHT, "fps": 30,
            "output": "final_short.mp4", "caption_style": "impact_yellow",
            "font_path": None, "cta_punch": PUNCH, "cta_tail": TAIL,
            "caption_onset_sec": CAPTION_ONSET, **render,
        },
    }


def ink_box(frame: bytes) -> tuple[int, int, int, int]:
    """밝은 픽셀의 (x0, y0, x1, y1). 배경(#101A33)은 gray로 약 26이라 넉넉히 가른다."""
    x0, y0, x1, y1 = CANVAS_WIDTH, CANVAS_HEIGHT, -1, -1
    for y in range(CANVAS_HEIGHT):
        row = frame[y * CANVAS_WIDTH : (y + 1) * CANVAS_WIDTH]
        for x, value in enumerate(row):
            if value > 90:
                x0, x1 = min(x0, x), max(x1, x)
                y0, y1 = min(y0, y), max(y1, y)
    return x0, y0, x1, y1


def gray_frame(video: Path, index: int) -> bytes:
    """프레임 번호로 한 장. `select`가 디코딩 순서와 무관하게 그 프레임을 고른다."""
    completed = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(video),
         "-vf", f"select=eq(n\\,{index})", "-frames:v", "1",
         "-f", "rawvideo", "-pix_fmt", "gray", "-"],
        capture_output=True, check=True,
    )
    assert len(completed.stdout) == CANVAS_WIDTH * CANVAS_HEIGHT
    return completed.stdout


def ink_count(frame: bytes) -> int:
    return sum(1 for value in frame if value > 90)


@needs_ffmpeg
@pytest.mark.parametrize(
    "index", [0, 1, 2, 3, 4],
    ids=["hook", "question", "countdown", "answer", "cta"],
)
def test_every_scene_keeps_its_text_inside_the_safe_area(
    tmp_path: Path, index: int
) -> None:
    """상 260 / 하 420 / 우 160 / 좌 80 (확정 스펙 1장). 넘치면 Shorts UI에 가린다."""
    scenes = quiz_scenes(
        # 각 요소의 상한을 채운 문구. 티어가 가장 큰 블록을 만드는 경우다.
        hook="서른여섯 글자를 꽉 채운 후킹 문구를 여기에 적어서 세 줄로 쓴다",
        question="마흔다섯 글자를 꽉 채운 질문을 여기에 적으면 가장 작은 티어에서 세 줄로 나뉜다",
        answer="스무 글자를 가득 채워서 쓴 정답이다",
        explanation="예순 글자를 꽉 채운 해설을 적으면 서른여섯 픽셀 티어에서 세 줄이 되고 그 아래는 비어 있는 상태가 된다",
    )
    video = video_renderer.render(project_with(), scenes, run_dir=tmp_path)
    span = align(scenes).frame_spans[index]

    x0, y0, x1, y1 = ink_box(gray_frame(video, (span[0] + span[1]) // 2))

    assert SAFE_LEFT <= x0 and x1 <= SAFE_RIGHT, f"가로 {x0}~{x1}이 컬럼을 벗어난다"
    assert SAFE_TOP <= y0 and y1 <= SAFE_BOTTOM, f"세로 {y0}~{y1}이 안전 영역을 벗어난다"


@needs_ffmpeg
def test_the_drawn_text_is_centred_on_500(tmp_path: Path) -> None:
    """캔버스 중앙 540이면 오른쪽 버튼 영역으로 밀린다. 40px 차이가 실제로 나야 한다."""
    scenes = quiz_scenes(answer="바다")
    video = video_renderer.render(project_with(), scenes, run_dir=tmp_path)
    span = align(scenes).frame_spans[3]

    x0, _, x1, _ = ink_box(gray_frame(video, (span[0] + span[1]) // 2))

    assert (x0 + x1) / 2 == pytest.approx(CENTER_X, abs=4)


@needs_ffmpeg
def test_korean_renders_with_no_missing_glyphs(tmp_path: Path) -> None:
    """번들 폰트로 한국어가 깨짐 없이 나온다 — 빈 사각형이면 잉크 양이 크게 달라진다."""
    scenes = quiz_scenes()
    video = video_renderer.render(project_with(), scenes, run_dir=tmp_path)
    span = align(scenes).frame_spans[0]

    assert ink_count(gray_frame(video, (span[0] + span[1]) // 2)) > 5000


@needs_ffmpeg
def test_a_percent_sign_does_not_erase_the_line(tmp_path: Path) -> None:
    """**일부가 잘리는 것이 아니라 그 요소 전체가 빈다.** `약 71%를`이 통째로 사라지면
    질문 한 줄이 통째로 없어진다 — 잉크 양으로 비교한다."""
    with_percent = quiz_scenes(question="지구 표면의 약 71%를 덮는 것은?")
    without = quiz_scenes(question="지구 표면의 약 71을 덮는 것은?")

    inks = []
    for scenes, name in ((with_percent, "a"), (without, "b")):
        run_dir = tmp_path / name
        run_dir.mkdir()
        video = video_renderer.render(project_with(), scenes, run_dir=run_dir)
        span = align(scenes).frame_spans[1]
        inks.append(ink_count(gray_frame(video, (span[0] + span[1]) // 2)))

    # `%` 하나가 늘어난 만큼만 달라야 한다. 요소가 통째로 빠지면 절반 아래로 떨어진다.
    assert inks[0] == pytest.approx(inks[1], rel=0.15)


@needs_ffmpeg
def test_an_element_turns_on_at_exactly_its_first_frame(tmp_path: Path) -> None:
    """완료 조건의 1프레임 오차다. 경계 시각을 초로 반올림해 적으면 반올림 방향에 따라
    한 프레임 늦게 켜진다 — 그래서 `enable`에 `n/fps`를 그대로 적는다."""
    scenes = {
        "schema_version": 1,
        "type": "quiz",
        "scenes": [
            # 프레임 경계가 정수 초에 떨어지지 않는 길이를 고른다 (1.233초 = 37프레임).
            # 문구가 없는 장면이라 앞쪽 프레임에는 잉크가 하나도 없다.
            scene("hook", 1.233),
            scene("cta", 1.0, text="여기부터 보인다"),
        ],
    }
    video = video_renderer.render(project_with(), scenes, run_dir=tmp_path)
    first_cta_frame = align(scenes).frame_spans[1][0]

    assert ink_count(gray_frame(video, first_cta_frame - 1)) == 0
    assert ink_count(gray_frame(video, first_cta_frame)) > 0


DIGIT_BAND = (1050, 1310)
"""숫자 박스 y1060 h240에 여유를 준 띠. 질문(~y912)도 바(y1330)도 들어오지 않아서, 이 띠의
잉크는 카운트다운 숫자뿐이다."""


def band_mask(frame: bytes, top: int, bottom: int) -> list[bool]:
    """띠 안에서 잉크가 있는 픽셀. 두 프레임을 겹쳐 보면 숫자가 바뀌었는지가 나온다."""
    return [value > 90 for value in frame[top * CANVAS_WIDTH : bottom * CANVAS_WIDTH]]


def band_width(frame: bytes, top: int, bottom: int) -> int:
    """띠 안 잉크의 가로 폭. 글리프를 읽지 않고도 `1`과 `3`을 가른다."""
    columns = [
        index % CANVAS_WIDTH
        for index, inked in enumerate(band_mask(frame, top, bottom)) if inked
    ]
    return max(columns) - min(columns) + 1 if columns else 0


@needs_ffmpeg
def test_each_countdown_digit_holds_for_exactly_one_second(tmp_path: Path) -> None:
    """완료 조건의 프레임 검사다. 숫자 띠의 잉크 패턴이 **1초 동안 그대로**이고 초 경계에서
    바뀌어야 한다 — 개수만 세면 `3`과 `2`처럼 잉크량이 비슷한 글자를 못 가른다."""
    scenes = countdown_scenes(3)
    video = video_renderer.render(project_with(), scenes, run_dir=tmp_path)
    start, end = align(scenes).frame_spans[2]

    def band(index: int) -> list[bool]:
        return band_mask(gray_frame(video, index), *DIGIT_BAND)

    def differing(left: list[bool], right: list[bool]) -> int:
        return sum(1 for a, b in zip(left, right, strict=True) if a != b)

    # 질문 장면 마지막 프레임에는 숫자가 없다.
    assert not any(band(start - 1))
    seconds = [(start + offset * 30, start + offset * 30 + 29) for offset in range(3)]
    for first, last in seconds:
        assert last < end
        # 전환 애니메이션도 펄스도 없다 (확정 스펙 5.3) — 1초 내내 같은 그림이다.
        assert differing(band(first), band(last)) < 200
    for (_, last), (first, _) in zip(seconds, seconds[1:], strict=False):
        assert differing(band(last), band(first)) > 1000, "초 경계에서 숫자가 안 바뀐다"

    # 순서가 3 → 2 → 1이다. `1`은 다른 두 글자보다 확연히 좁다.
    widths = [band_width(gray_frame(video, first + 15), *DIGIT_BAND) for first, _ in seconds]
    assert widths[2] < widths[0] and widths[2] < widths[1]


@needs_ffmpeg
def test_the_question_does_not_move_between_question_and_countdown(
    tmp_path: Path,
) -> None:
    """완료 조건의 프레임 비교다. 인스턴스 하나가 두 장면을 덮으므로(확정 스펙 5.3) 질문과
    index가 **같은 픽셀에** 있어야 한다. 인스턴스를 나누면 여기서 어긋난다."""
    scenes = countdown_scenes(3)
    video = video_renderer.render(project_with(), scenes, run_dir=tmp_path)
    question_span, countdown_span = align(scenes).frame_spans[1:3]

    # 숫자 박스 위쪽 — index(y400)와 질문(y648~)만 있는 영역이다.
    heading = (300, 1000)
    before = gray_frame(video, (question_span[0] + question_span[1]) // 2)
    during = gray_frame(video, (countdown_span[0] + countdown_span[1]) // 2)

    left, right = band_mask(before, *heading), band_mask(during, *heading)

    assert sum(left) > 3000, "질문이 그려지지 않았다"
    # 인코딩이 손실이라 글리프 경계 몇 픽셀은 흔들린다. 한 글자만 밀려도 수천이 어긋난다.
    assert sum(1 for a, b in zip(left, right, strict=True) if a != b) < 200


BAR_ROW = 1337
"""바(y1330 h14)의 가운데 행. 이 행에는 바 말고 아무것도 없다."""


def bar_widths(frame: bytes) -> tuple[int, int]:
    """(채움 폭, 트랙 폭). 채움은 강조색이라 밝고, 트랙은 흰색@0.16이라 배경보다 조금 밝다."""
    row = frame[BAR_ROW * CANVAS_WIDTH : (BAR_ROW + 1) * CANVAS_WIDTH]
    return (
        sum(1 for value in row if value > 150),
        sum(1 for value in row if 45 < value <= 150),
    )


@needs_ffmpeg
def test_the_progress_bar_empties_a_step_at_a_time(tmp_path: Path) -> None:
    """확정 스펙 5.3이 요구한 `840*(1-t/T)` 연속 감소는 `drawbox`로 만들 수 없다 (2.3의
    실측). 남은 초에 비례한 폭이 실제 픽셀에 나오는지 본다 — 트랙은 내내 840이다."""
    scenes = countdown_scenes(3)
    video = video_renderer.render(project_with(), scenes, run_dir=tmp_path)
    start, _ = align(scenes).frame_spans[2]

    measured = [bar_widths(gray_frame(video, start + offset * 30 + 15)) for offset in range(3)]

    for fill, expected in zip(measured, (840, 560, 280), strict=True):
        assert fill[0] == pytest.approx(expected, abs=2)
        assert fill[0] + fill[1] == pytest.approx(840, abs=2)


# --- 사람이 얹은 오버레이의 실제 픽셀 (#83) ----------------------------------


def overriding(project: dict[str, Any], *overrides: dict[str, Any]) -> dict[str, Any]:
    """`render.scene_overrides`를 얹은 프로젝트 — **앱이 저장하는 모양 그대로다.**"""
    project["render"]["scene_overrides"] = list(overrides)
    return project


@needs_ffmpeg
def test_an_overlay_renders_where_the_nine_cells_say(tmp_path: Path) -> None:
    """**프로젝트를 지나 픽셀까지 간다** (#83 완료 조건). 값이 `project.json`에 있고
    `apply_scene_overrides`가 얹은 뒤 필터가 만들어지는 전 구간이다.

    hook 장면의 아래쪽 띠는 원래 비어 있다(요소가 y1060에서 끝난다) — 거기 잉크가 생기고
    오른쪽 정렬이면 `offset`만큼 컬럼 오른쪽 끝에서 떨어져 있어야 한다.
    """
    scenes = quiz_scenes()
    project = overriding(
        project_with(),
        {
            "role": "hook",
            "overlays": [
                {
                    "id": "o1",
                    "text": "여기 주목",
                    "pos": "bottom-right",
                    "offset": {"x": 40, "y": 0},
                    "color": "preset",
                    "size": 56,
                    "weight": 800,
                    "timing": "scene",
                }
            ],
        },
    )

    video = video_renderer.render(project, scenes, run_dir=tmp_path)
    span = align(scenes).frame_spans[0]
    frame = gray_frame(video, (span[0] + span[1]) // 2)

    box = band_box(frame, 1380, SAFE_BOTTOM)
    assert box is not None, "아래쪽 띠에 오버레이 잉크가 없다"
    x0, _, x1, y1 = box
    assert x1 == pytest.approx(SAFE_RIGHT - 40, abs=6)
    assert y1 <= SAFE_BOTTOM
    assert SAFE_LEFT <= x0


@needs_ffmpeg
def test_an_overlay_window_only_shows_inside_its_own_frames(tmp_path: Path) -> None:
    """`{start, dur}`가 장면 시작 기준이고 경계는 `align()`의 프레임이다 (PRD 7.7)."""
    scenes = quiz_scenes()
    project = overriding(
        project_with(),
        {
            "role": "hook",
            "overlays": [
                {
                    "id": "o1",
                    "text": "여기 주목",
                    "pos": "bottom-center",
                    "offset": {"x": 0, "y": 0},
                    "color": "white",
                    "size": 40,
                    "weight": 500,
                    "timing": {"start": 1.0, "dur": 0.5},
                }
            ],
        },
    )

    video = video_renderer.render(project, scenes, run_dir=tmp_path)
    start, _ = align(scenes).frame_spans[0]

    # 1.0초 = 30프레임. 직전 프레임에는 없고, 그 프레임부터 있고, 0.5초 뒤에는 다시 없다.
    assert band_box(gray_frame(video, start + 29), 1380, SAFE_BOTTOM) is None
    assert band_box(gray_frame(video, start + 30), 1380, SAFE_BOTTOM) is not None
    assert band_box(gray_frame(video, start + 45), 1380, SAFE_BOTTOM) is None


@needs_ffmpeg
def test_the_edited_caption_text_replaces_the_scene_text(tmp_path: Path) -> None:
    """자막 문구 편집이 번인까지 간다 (#83). `scenes.json`은 그대로다 (확정 스펙 7.3)."""
    scenes = quiz_scenes()
    project = overriding(
        project_with(), {"role": "hook", "text": "짧게"}
    )

    video = video_renderer.render(project, scenes, run_dir=tmp_path)
    span = align(scenes).frame_spans[0]

    # 원문은 세 줄짜리 hook이고 고친 문구는 두 글자다 — 잉크가 크게 줄어든다.
    assert scenes["scenes"][0]["text"] == quiz_scenes()["scenes"][0]["text"]
    plain_dir = tmp_path / "plain"
    plain_dir.mkdir()
    plain = video_renderer.render(project_with(), scenes, run_dir=plain_dir)
    edited_ink = ink_count(gray_frame(video, (span[0] + span[1]) // 2))
    original_ink = ink_count(gray_frame(plain, (span[0] + span[1]) // 2))
    assert edited_ink < original_ink * 0.8


@needs_ffmpeg
def test_the_background_presets_render_under_the_text(tmp_path: Path) -> None:
    """단색 1 + 수직 2스톱 그라디언트 2 (확정 스펙 6.2). 오버레이가 붙어도 배경이 남는다."""
    scenes = quiz_scenes()
    for name in ("deep_navy", "purple_gradient", "deep_teal_gradient"):
        run_dir = tmp_path / name
        run_dir.mkdir()
        project = project_with()
        project["background"] = {"kind": "preset", "value": name}

        video = video_renderer.render(project, scenes, run_dir=run_dir)

        frame = gray_frame(video, 10)
        # 텍스트가 없는 아래쪽 띠에서 배경이 보인다.
        assert any(value > 0 for value in frame[1700 * CANVAS_WIDTH :])
        assert ink_count(frame) > 0


# --- 정답 강조 애니메이션의 실제 픽셀 (#22) ----------------------------------


def band_box(frame: bytes, top: int, bottom: int) -> tuple[int, int, int, int] | None:
    """띠 안 잉크의 (x0, y0, x1, y1). 좌표는 캔버스 기준이다. 잉크가 없으면 `None`."""
    mask = band_mask(frame, top, bottom)
    inked = [index for index, value in enumerate(mask) if value]
    if not inked:
        return None
    columns = [index % CANVAS_WIDTH for index in inked]
    return (
        min(columns), top + inked[0] // CANVAS_WIDTH,
        max(columns), top + inked[-1] // CANVAS_WIDTH,
    )


def colour_frame(video: Path, index: int) -> bytes:
    """프레임 한 장을 RGB로. 등장색(흰색)과 강조색(노랑)은 회색조에서 둘 다 밝다."""
    completed = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(video),
         "-vf", f"select=eq(n\\,{index})", "-frames:v", "1",
         "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
        capture_output=True, check=True,
    )
    assert len(completed.stdout) == CANVAS_WIDTH * CANVAS_HEIGHT * 3
    return completed.stdout


def band_ink_colours(frame: bytes, top: int, bottom: int) -> tuple[int, int]:
    """띠 안의 (흰 픽셀 수, 노란 픽셀 수). P1 임팩트 옐로 기준이다 (#FFFFFF → #FFE400)."""
    white = yellow = 0
    for offset in range(top * CANVAS_WIDTH, bottom * CANVAS_WIDTH):
        red, green, blue = frame[offset * 3 : offset * 3 + 3]
        if red > 200 and green > 200:
            # 파랑만 갈린다 — 흰색은 255, 강조색은 0이다.
            white += blue > 180
            yellow += blue < 80
    return white, yellow


@needs_ffmpeg
def test_the_answer_grows_from_its_centre(tmp_path: Path) -> None:
    """완료 조건의 프레임 검사다 (확정 스펙 2.2·5.4).

    확대 중 잉크의 **폭과 높이는 커지는데 중심은 안 움직인다.** 좌상단 고정점에서 자라면
    중심이 오른쪽·아래로 흐르고, `text_w`가 매 프레임 갱신되지 않아도 마찬가지다.
    """
    scenes = quiz_scenes(answer="바다")
    video = video_renderer.render(project_with(), scenes, run_dir=tmp_path)
    start, end = align(scenes).frame_spans[3]

    boxes = []
    for seconds in (0.20, 0.30, 0.40, 0.50):
        box = band_box(gray_frame(video, start + round(seconds * 30)), *ANSWER_BOX)
        assert box is not None, f"{seconds}초에 정답이 없다"
        boxes.append(box)

    for (x0, y0, x1, y1), (nx0, ny0, nx1, ny1) in zip(boxes, boxes[1:], strict=False):
        assert nx1 - nx0 > x1 - x0, "가로로 자라지 않는다"
        assert ny1 - ny0 > y1 - y0, "세로로 자라지 않는다"
    for x0, y0, x1, y1 in boxes:
        assert (x0 + x1) / 2 == pytest.approx(CENTER_X, abs=4)
        assert (y0 + y1) / 2 == pytest.approx(ANSWER_CENTRE_Y, abs=4)

    # 도착한 뒤로는 멈춘다. 장면 끝의 그림이 0.50초와 같아야 한다.
    assert band_box(gray_frame(video, end - 1), *ANSWER_BOX) == boxes[-1]


@needs_ffmpeg
def test_the_answer_turns_accent_at_its_transition_frame(tmp_path: Path) -> None:
    """등장색 → 강조색이 한 프레임에 갈린다 (확정 스펙 5.4). 회색조로는 둘 다 밝아서
    구분되지 않으므로 색으로 본다."""
    scenes = quiz_scenes(answer="바다")
    video = video_renderer.render(project_with(), scenes, run_dir=tmp_path)
    start = align(scenes).frame_spans[3][0]
    switch = start + round(overlay.ANSWER_ACCENT_SEC * 30)

    before = band_ink_colours(colour_frame(video, switch - 1), *ANSWER_BOX)
    after = band_ink_colours(colour_frame(video, switch), *ANSWER_BOX)

    assert before[0] > before[1] * 4, "전환 전에 등장색(흰색)이 아니다"
    assert after[1] > after[0] * 4, "전환 프레임에 강조색으로 바뀌지 않았다"


@needs_ffmpeg
def test_the_explanation_appears_at_the_caption_onset(tmp_path: Path) -> None:
    """완료 조건: 해설이 `caption_onset_sec`에 나타난다. **`project.json`의 값이 실제로
    화면을 움직이는지**를 본다 — 렌더러에 0.9가 박혀 있으면 아래 1.5초에서 드러난다."""
    scenes = quiz_scenes()
    start, _ = align(scenes).frame_spans[3]

    for onset in (CAPTION_ONSET, 1.5):
        run_dir = tmp_path / str(onset)
        run_dir.mkdir()
        video = video_renderer.render(
            project_with(caption_onset_sec=onset), scenes, run_dir=run_dir
        )
        first = start + round(onset * 30)

        # 해설 띠. 정답 박스(~1224)와 안전 영역 하단(1500) 사이다.
        assert band_box(gray_frame(video, first - 1), 1260, 1500) is None
        assert band_box(gray_frame(video, first), 1260, 1500) is not None


@needs_ffmpeg
def test_the_longest_answer_and_explanation_never_touch(tmp_path: Path) -> None:
    """완료 조건: 20자 정답 + 60자 해설에서 겹침이 없다. 정답 박스 하단 1224와 해설 상단
    1300 사이의 76px이 비어 있어야 한다 (확정 스펙 5.4)."""
    scenes = quiz_scenes(
        answer="스무 글자를 가득 채워서 쓴 정답이다",
        explanation="예순 글자를 꽉 채운 해설을 적으면 서른여섯 픽셀 티어에서 세 줄이 되고 그 아래는 비어 있는 상태가 된다",
    )
    video = video_renderer.render(project_with(), scenes, run_dir=tmp_path)
    _, end = align(scenes).frame_spans[3]
    frame = gray_frame(video, end - 1)

    answer = band_box(frame, *ANSWER_BOX)
    explanation = band_box(frame, 1260, 1500)

    assert answer is not None and explanation is not None
    # 박스 안에 들어가고, 두 요소 사이의 띠는 비어 있다.
    assert ANSWER_BOX[0] <= answer[1] and answer[3] <= ANSWER_BOX[1]
    assert band_box(frame, ANSWER_BOX[1] + 1, 1300) is None
    assert explanation[1] >= 1300


# --- 입력 단계의 줄 수 검사 (#158) ----------------------------------------


def test_line_overflow_reads_the_render_tables() -> None:
    """입력 검사는 렌더와 같은 표·같은 줄바꿈을 지난다 — 세로에서 넘치고 가로에서는 들어간다."""
    text = "다음 중 대한민국에서 가장 높은 산으로 해발 1,947미터인 산의 이름은?"
    tier = LAYOUTS["short"].elements["heading"].tier_for(text)

    overflow = line_overflow("heading", text)
    assert overflow is not None
    assert (overflow.fmt, overflow.lines) == ("short", 4)
    assert (overflow.max_lines, overflow.size) == (tier.max_lines, tier.size)
    assert line_overflow("heading", text, formats=("long",)) is None
    assert line_overflow("heading", "태양계에서 가장 큰 행성은?") is None
