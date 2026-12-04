"""입력 단계 줄 수 추정식(`text_fit`)이 장면 스크립트와 같은 답을 내는가 (#186).

- **두 구현의 일치**: 합성 문장을 요소 × 캔버스로 만들어 Python과 페이지의 `window.v2`가 같은 단계·
  줄 수·폭을 내야 한다. 추정과 Chromium의 *실제* 줄 수 대조는 `test_v2_scenes.py`가 한다 — 여기서
  고정하는 것은 같은 추정식이 두 자리에 있다는 것이다(영상 스펙 v2 3장).
- **보기 폭**: 보기 칸은 줄을 바꾸지 않으므로 추정이 아니라 Chromium의 실제 글자 폭과 대조한다 —
  검사가 통과시킨 보기가 화면에서 칸을 넘으면 안 된다.
- **최대 줄 수**: 스펙 9장·8.1·시안 tables 3장의 숫자를 고정한다.
"""

from __future__ import annotations

import importlib.util
import random
from pathlib import Path
from typing import Any

import pytest

from shorts_maker import html_renderer, text_fit
from shorts_maker.video_renderer import align
from test_html_renderer import needs_engine, project_for
from test_v2_scenes import LAYOUT, block, cta, hook, load, mixed, page, seek, synth, video

__all__ = ["page"]  # 모듈 스코프 픽스처를 이 모듈에서도 쓴다

each_canvas = pytest.mark.parametrize("canvas", ["short", "long"])

SEED = 186
SAMPLES = 300
"""요소 × 캔버스마다 문장 수."""

# 요소 → 길이 범위. 상한(`config.quiz.*_max_len`)보다 길게 잡아 마지막 단계·넘침까지 지나게 한다.
LENGTHS = {
    "question": (8, 100),
    "answer": (1, 44),
    "hook": (6, 60),
    "cta": (4, 64),
    "explanation": (10, 90),
    "choice": (1, 26),
}

PAGE_FIT = """
([canvas, items]) => {
  const G = v2.layouts[canvas];
  const S = v2.sizes[canvas];
  const tiered = {
    question: ["qTiers", "qInner", -0.02],
    answer: ["aTiers", "qInner", -0.03],
    hook: ["hookTiers", "hookW", -0.02],
    cta: ["ctaTiers", "hookW", -0.02],
  };
  return items.map(([name, s]) => {
    if (tiered[name]) {
      const [tiers, width, ls] = tiered[name];
      const tier = v2.pick(G[tiers], s, G[width], ls, 800);
      return [tier[0], v2.lineCount(s, tier[0], G[width], ls, 800)];
    }
    if (name === "explanation") {
      return [S.caption[0], v2.lineCount(s, S.caption[0], G.qInner, -0.01, 500)];
    }
    return [S.row.text[0], v2.textW(s, S.row.text[0], -0.01, 700)];
  });
}
"""


def sentence(rng: random.Random, name: str) -> str:
    text = synth(rng, rng.randint(*LENGTHS[name]))
    return mixed(rng, text) if rng.random() < 0.3 else text


@needs_engine
@each_canvas
def test_python_and_the_scene_script_estimate_the_same(page: Any, canvas: str) -> None:
    load(page, video(hook(), block("질문?", "정답", None), cta(), canvas=canvas))
    rng = random.Random(f"{SEED}/{canvas}")
    items = [(name, sentence(rng, name)) for name in text_fit.ELEMENTS for _ in range(SAMPLES)]
    expected = page.evaluate(PAGE_FIT, [LAYOUT[canvas], items])

    width = text_fit.choice_width(LAYOUT[canvas])
    overflowed: dict[str, int] = {name: 0 for name in text_fit.ELEMENTS}
    for (name, text), (size, measure) in zip(items, expected, strict=True):
        result = text_fit.fit(name, text, LAYOUT[canvas])
        assert result.size == size, (name, text)
        if name == "choice":
            assert text_fit.text_width(text, size, -0.01, 700) == measure, text
            assert result.overflows == (measure > width), text
        else:
            assert result.lines == measure, (name, text)
        overflowed[name] += result.overflows
    # 표본이 넘치는 문장까지 지났다 — 통과만 하는 표본은 경계를 시험하지 않는다
    assert all(count > 0 for count in overflowed.values()), overflowed


@needs_engine
@each_canvas
def test_the_page_draws_with_the_same_tables(page: Any, canvas: str) -> None:
    scenes = video(hook(), block("질문?", "정답", None), cta(), canvas=canvas)
    data = html_renderer.payload(project_for(canvas), scenes, timeline=align(scenes))
    assert data["tables"] == text_fit.tables()
    assert data["glyphs"] == text_fit.glyphs()

    load(page, scenes)
    assert page.evaluate("v2.layouts") == text_fit.tables()["layouts"]
    assert page.evaluate("v2.sizes") == text_fit.tables()["sizes"]


CHOICE_TEXTS = """
([]) => [...document.querySelectorAll('#stage p')]
  .filter((p) => p.style.whiteSpace === 'nowrap')
  .map((p) => {
    const range = document.createRange();
    range.selectNodeContents(p);
    return { text: p.textContent, ink: range.getBoundingClientRect().width, room: p.clientWidth };
  })
"""


@needs_engine
@each_canvas
def test_a_choice_that_passes_the_check_fits_its_row(page: Any, canvas: str) -> None:
    """보기 칸의 폭과 검사의 폭이 같고, 통과한 보기는 화면에서 칸을 넘지 않는다."""
    width = text_fit.choice_width(LAYOUT[canvas])
    size = text_fit.tables()["sizes"][LAYOUT[canvas]]["row"]["text"][0]
    rng = random.Random(f"{SEED}/choice/{canvas}")
    # 경계 근처 길이: 한글 한 자가 약 0.854em이므로 폭을 그 값으로 나눈 글자 수 ± 3
    middle = round(width / (0.854 * size))
    blocks = []
    for _ in range(12):
        choices: list[str] = []
        while len(choices) < 4:
            text = synth(rng, rng.randint(middle - 3, middle + 3))
            if text not in choices:
                choices.append(text)
        blocks.append(block("질문?", choices[0], None, choices))
    scenes = video(hook(), *blocks, cta(), canvas=canvas)
    timeline = load(page, scenes)
    spans = timeline.frame_spans

    rejected_but_fit = 0
    seen: dict[str, Any] = {}
    wanted = {text for part in blocks for text in part[0]["choices"]}
    for position in range(len(blocks)):
        seek(page, spans[1 + 3 * position][1] - 2)  # 보기 진입이 끝난 question 장면 끝
        for item in page.evaluate(CHOICE_TEXTS, []):
            if item["text"] in wanted:  # 후킹 알약처럼 줄을 바꾸지 않는 다른 글자는 뺀다
                seen[item["text"]] = item
    assert len(seen) == 4 * len(blocks)

    for text, item in seen.items():
        assert abs(item["room"] - width) <= 1, item  # 검사 폭 = 실제 칸의 글자 폭
        passes = text_fit.line_overflow("choice", text, formats=[canvas]) is None
        if passes:
            assert item["ink"] <= item["room"], item  # 통과한 보기가 넘치면 안 된다
        elif item["ink"] <= item["room"]:
            rejected_but_fit += 1
    # 경계 양쪽이 모두 나왔고, 멀쩡한 보기를 거부한 것은 드물다
    verdicts = {text_fit.line_overflow("choice", text, formats=[canvas]) is None for text in seen}
    assert verdicts == {True, False}
    assert rejected_but_fit <= len(seen) // 10, rejected_but_fit


# --- 글자 폭 표 (#187) ------------------------------------------------------------------------


def _glyph_tool() -> Any:
    path = Path(__file__).resolve().parents[1] / "tools" / "glyph_advances.py"
    spec = importlib.util.spec_from_file_location("glyph_advances", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_glyph_table_is_the_bundled_fonts_advances() -> None:
    """`html/glyphs.json`이 번들 폰트에서 다시 만든 표와 같다 — 폰트를 바꾸고 도구를 돌리지 않으면 깨진다."""
    pytest.importorskip("fontTools")
    assert _glyph_tool().build() == text_fit.glyphs()


def test_latin_letters_and_question_marks_are_counted_at_their_real_width() -> None:
    """#187의 실측(800, em)이 표에서 나온다. 예전 근사는 `m` 0.56 · `?` 0.42였다."""
    measured = {"m": 0.895, "w": 0.833, "W": 1.027, "?": 0.558, "M": 0.893}
    for char, em in measured.items():
        assert text_fit.cw(char, 800) == pytest.approx(em, abs=0.001), char
    assert text_fit.cw("?", 500) < text_fit.cw("?", 800)  # 웨이트마다 다르다
    assert text_fit.cw("가", 500) == text_fit.cw("가", 800) == text_fit.glyphs()["hangul"]
    assert text_fit.cw("😀", 800) == text_fit.glyphs()["missing"]  # 폰트에 없는 글자


# --- 최대 줄 수 -------------------------------------------------------------------------------


def test_the_maximum_lines_follow_the_v2_spec() -> None:
    """스펙 9장(세로 질문 4 · 정답 3 · CTA 3 · 후킹 4), 시안 tables 3장(해설 세로 3 · 가로 2)."""
    expected = {
        "vertical": {"question": 4, "answer": 3, "hook": 4, "cta": 3, "explanation": 3, "choice": 1},
        "horizontal": {"question": 3, "answer": 2, "hook": 2, "cta": 2, "explanation": 2, "choice": 1},
    }
    for canvas, limits in expected.items():
        for name, limit in limits.items():
            assert text_fit.fit(name, "가", canvas).max_lines == limit, (canvas, name)


def test_a_question_drops_to_the_last_tier_before_it_is_rejected() -> None:
    """앞 단계에서 넘치는 문장은 다음 단계로 내려갈 뿐 거부되지 않는다."""
    rng = random.Random(SEED)
    dropped = rejected = None
    for _ in range(20_000):
        if dropped is not None and rejected is not None:
            break
        text = synth(rng, rng.randint(40, 80))
        result = text_fit.fit("question", text, "vertical")
        if result.size == 56 and not result.overflows:
            dropped = text
        if result.overflows:
            rejected = text
    assert text_fit.line_overflow("question", dropped, formats=["short"]) is None
    overflow = text_fit.line_overflow("question", rejected, formats=["short"])
    assert overflow is not None
    assert (overflow.fmt, overflow.max_lines, overflow.size) == ("short", 4, 56)
    assert overflow.lines > 4


def test_an_explanation_is_counted_on_the_full_width_of_the_answer_box() -> None:
    """스펙 8.1 (#190) — 해설은 정답 박스의 글자 칸(`qInner`) 전폭으로 센다. 98% 여유를 걷었으므로
    전폭에서 3줄인 해설은 통과한다."""
    width = text_fit.tables()["layouts"]["vertical"]["qInner"]
    rng = random.Random(SEED)
    for _ in range(20_000):
        text = synth(rng, 60)
        full = text_fit.line_count(text, 36, width, -0.01, 500)
        if full == 3 and text_fit.line_count(text, 36, width * 0.98, -0.01, 500) == 4:
            break
    else:  # pragma: no cover - 표본에서 경계 문장을 찾지 못했을 때만
        pytest.fail("98% 폭에서만 넘치는 해설을 찾지 못했다")
    assert text_fit.fit("explanation", text, "vertical").lines == 3
    assert text_fit.line_overflow("explanation", text, formats=["short"]) is None


def test_every_format_is_checked_unless_narrowed() -> None:
    """한 파일이 두 형식을 만들 수 있어 기본은 둘 다 본다. 세로 정답은 68px 3줄, 가로는 72px 2줄이다."""
    rng = random.Random(SEED)
    for _ in range(20_000):
        text = synth(rng, rng.randint(12, 40))
        if (
            text_fit.fit("answer", text, "vertical").overflows
            and not text_fit.fit("answer", text, "horizontal").overflows
        ):
            break
    else:  # pragma: no cover - 표본에서 찾지 못했을 때만
        pytest.fail("세로에서만 넘치는 정답을 찾지 못했다")
    overflow = text_fit.line_overflow("answer", text)
    assert overflow is not None and overflow.fmt == "short"
    assert text_fit.line_overflow("answer", text, formats=["long"]) is None


def test_an_unknown_element_is_named() -> None:
    with pytest.raises(KeyError, match="heading"):
        text_fit.fit("heading", "가", "vertical")
