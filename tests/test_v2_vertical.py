"""영상 스펙 v2 세로 장면 — 이슈 #175의 완료 조건.

장면 스크립트(`html/vertical.js`)를 실제 Chromium 페이지에 올리고 엔진(`engine.seek`)으로 시각을
고정해 DOM과 화면을 잰다. 인코딩은 하지 않는다 — 결정성·장면 경계는 mp4까지 가는
`test_html_renderer.py`가 v2 세로 장면으로 지킨다.

- **시안 대조**는 시안 보드에서 뽑아 둔 픽스처(`fixtures/v2/vertical-boards.json`,
  `tools/v2_board_geometry.py`)와 비교한다. 두 쪽을 같은 함수(`fixtures/v2/measure.js`)로 잰다.
- 페이지 하나를 모듈 내내 쓰고 경우마다 다시 연다(`load`).
"""

from __future__ import annotations

import json
import random
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from shorts_maker import html_renderer
from shorts_maker.assets import theme_names
from shorts_maker.video_renderer import Timeline, align
from test_html_renderer import _browser_ready, needs_engine, project_for

FIXTURES = Path(__file__).with_name("fixtures") / "v2"
BOARDS = json.loads((FIXTURES / "vertical-boards.json").read_text(encoding="utf-8"))
MEASURE = (FIXTURES / "measure.js").read_text(encoding="utf-8")

INK_TOLERANCE_PX = 2.0
"""시안 대조의 잉크 상자 허용 오차 (#175 완료 조건)."""

FPS = 30
QUESTION_SEC, COUNTDOWN_SEC, ANSWER_SEC, HOOK_SEC, CTA_SEC = 3.0, 3, 4.0, 3.0, 3.0

# 시안 `VScene`의 기본 속성 — 보드가 주지 않은 칸은 이 값으로 그려졌다.
DEFAULTS = {
    "question": "대한민국에서 가장 높은 산으로 제주도 한가운데에 솟아 있는 산의 이름은?",
    "answer": "한라산",
    "explanation": "해발 1947미터로 남한에서 가장 높고 정상에는 백록담이라는 화구호가 있습니다",
    "hook": "이 열 문제를 전부 맞히면 상식 상위 일 퍼센트라고 봐도 됩니다",
    "cta": "몇 개 맞혔는지 댓글로 남겨 주세요!",
    "kicker": "상식 퀴즈",
    "m": "3",
}


# --- 입력 만들기 ----------------------------------------------------------------------------


def block(
    question: str,
    answer: str,
    caption: str | None,
    choices: list[str] | None = None,
    *,
    question_sec: float = QUESTION_SEC,
    seconds: int = COUNTDOWN_SEC,
    answer_sec: float = ANSWER_SEC,
) -> list[dict[str, Any]]:
    """장면 템플릿이 만드는 모양의 블록 하나 (`types/quiz/scene_template.py`)."""
    shared: dict[str, Any] = {"heading": question}
    if choices:
        shared["choices"] = list(choices)
    final: dict[str, Any] = {"role": "answer", **shared, "text": answer, "duration": answer_sec}
    if caption:
        final["caption"] = caption
    if choices:
        final["correct_choice"] = choices.index(answer)
    return [
        {"role": "question", **shared, "text": question, "duration": question_sec},
        {"role": "countdown", **shared, "seconds": seconds, "duration": float(seconds)},
        final,
    ]


def video(*parts: list[dict[str, Any]]) -> dict[str, Any]:
    scenes = [scene for part in parts for scene in part]
    return {"schema_version": 1, "type": "quiz", "format": "short", "scenes": scenes}


def hook(text: str = DEFAULTS["hook"], sec: float = HOOK_SEC) -> list[dict[str, Any]]:
    return [{"role": "hook", "kicker": DEFAULTS["kicker"], "text": text, "duration": sec}]


def cta(text: str = DEFAULTS["cta"], sec: float = CTA_SEC) -> list[dict[str, Any]]:
    return [{"role": "cta", "text": text, "duration": sec}]


def board_video(props: dict[str, str]) -> dict[str, Any]:
    """보드 하나 → 그 보드가 첫 블록(또는 hook·cta)인 영상. 블록 수는 보드의 M이다."""
    value = DEFAULTS | props
    choices = [item.strip() for item in value["choices"].split("|")] if "choices" in value else None
    first = block(value["question"], value["answer"], value["explanation"], choices)
    filler = [block(DEFAULTS["question"], DEFAULTS["answer"], DEFAULTS["explanation"])
              for _ in range(int(value["m"]) - 1)]
    return video(hook(value["hook"]), first, *filler, cta(value["cta"]))


def board_frame(props: dict[str, str], timeline: Timeline) -> int:
    """보드가 그린 상태에 해당하는 프레임. 진입 움직임이 끝난 뒤, 블록 사이 전환 전이다."""
    spans = timeline.frame_spans
    scene = props["scene"]
    if scene == "hook":
        return spans[0][0] + int(2.5 * FPS)
    if scene == "cta":
        return spans[-1][0] + int(2.5 * FPS)
    question, countdown, answer = spans[1], spans[2], spans[3]
    if scene == "question":
        return question[1] - 2
    if scene == "countdown":
        # 숫자 c가 보이는 1초의 가운데
        return countdown[0] + (COUNTDOWN_SEC - int(props["count"])) * FPS + FPS // 2
    if props.get("caption") == "false":
        return answer[0] + int(0.75 * FPS)  # 해설 등장(+0.90) 전
    return answer[0] + int(3.5 * FPS)


# --- 페이지 ---------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def page() -> Iterator[Any]:
    if not _browser_ready():
        pytest.skip(f"Chromium이 없다 — {html_renderer.INSTALL_HINT}")
    from playwright.sync_api import sync_playwright

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(args=list(html_renderer.LAUNCH_ARGS))
        tab = browser.new_page(viewport={"width": 1080, "height": 1920}, device_scale_factor=1)
        errors: list[str] = []
        tab.on("pageerror", lambda error: errors.append(str(error)))
        tab.errors = errors
        yield tab
        browser.close()


def load(page: Any, scenes: dict[str, Any], *, theme: str = "aurora", tail: str = "") -> Timeline:
    project = project_for("short")
    project["render"] = project["render"] | {"theme": theme, "cta_tail": tail}
    timeline = align(scenes)
    data = html_renderer.payload(project, scenes, timeline=timeline)
    page.goto(html_renderer.PAGE.as_uri())
    page.evaluate("p => engine.init(p)", data)
    assert page.errors == []
    return timeline


def seek(page: Any, frame: int) -> None:
    page.evaluate("n => engine.seek(n)", frame)


def measure(page: Any) -> list[dict[str, Any]]:
    return sorted(page.evaluate(MEASURE, "#stage"), key=reading_order)


def reading_order(item: dict[str, Any]) -> tuple[float, float]:
    return item["ink"]["y0"], item["ink"]["x0"]


OPACITY = """
([part, nth]) => {
  const node = document.querySelectorAll(`[data-part="${part}"]`)[nth];
  if (!node) return null;
  let o = 1;
  for (let x = node; x && x !== document.body; x = x.parentElement) {
    const s = getComputedStyle(x);
    if (s.visibility === 'hidden' || s.display === 'none') return 0;
    o *= parseFloat(s.opacity);
  }
  return o;
}
"""


def opacity(page: Any, part: str, nth: int = 0) -> float:
    value = page.evaluate(OPACITY, [part, nth])
    assert value is not None, f"{part}[{nth}]가 없다"
    return value


# --- 시안 대조 ------------------------------------------------------------------------------


@needs_engine
@pytest.mark.parametrize("board", sorted(BOARDS))
def test_the_scene_matches_the_design_board(page: Any, board: str) -> None:
    """보드에 보이는 글자마다 줄 수·글자 크기가 같고 잉크 상자가 ±2px 안이다."""
    props = BOARDS[board]["props"]
    scenes = board_video(props)
    timeline = load(page, scenes, theme=props.get("theme", "aurora"))
    seek(page, board_frame(props, timeline))

    ours = measure(page)
    expected = sorted(BOARDS[board]["items"], key=reading_order)

    assert [item["text"] for item in ours] == [item["text"] for item in expected]
    for got, want in zip(ours, expected, strict=True):
        assert (got["lines"], got["size"]) == (want["lines"], want["size"]), got["text"]
        off = max(abs(got["ink"][key] - want["ink"][key]) for key in ("x0", "y0", "x1", "y1"))
        assert off <= INK_TOLERANCE_PX, f"{got['text']!r}: {got['ink']} vs {want['ink']}"


# --- 타이밍 ---------------------------------------------------------------------------------


def two_blocks() -> dict[str, Any]:
    return video(
        hook(),
        block(DEFAULTS["question"], DEFAULTS["answer"], DEFAULTS["explanation"]),
        block("태양계에서 가장 큰 행성은?", "목성", "지름이 지구의 약 11배다", ["수성", "목성", "토성", "해왕성"]),
        cta(),
    )


@needs_engine
def test_the_countdown_and_the_answer_are_never_on_screen_together(page: Any) -> None:
    """카운트다운 퇴장(answer +0.12)이 끝난 뒤 정답이 나온다 — 그리고 그 퇴장이 잘리지 않는다
    (블록이 한 타임라인이라 answer 장면 첫 프레임에도 링이 남아 있다, 스펙 4장)."""
    timeline = load(page, two_blocks())
    spans = timeline.frame_spans
    for nth, (countdown, answer) in enumerate([(spans[2], spans[3]), (spans[5], spans[6])]):
        both = []
        for frame in range(countdown[0], answer[0] + FPS):
            seek(page, frame)
            if opacity(page, "ring", nth) > 0.02 and opacity(page, "answer", nth) > 0.02:
                both.append(frame)
        assert both == []

        seek(page, answer[0] + 1)
        assert opacity(page, "ring", nth) > 0.02
        seek(page, answer[0] + 5)  # +0.167초 — 퇴장(0.12초)이 끝났다
        assert opacity(page, "ring", nth) == 0
        assert opacity(page, "answer", nth) > 0.02


@needs_engine
def test_blocks_leave_from_the_end_minus_0_30_seconds_and_the_last_scene_stays(page: Any) -> None:
    timeline = load(page, two_blocks())
    spans = timeline.frame_spans
    exit_frames = round(0.30 * FPS)
    leaving = [("hook", 0, spans[0][1]), ("block", 0, spans[3][1]), ("block", 1, spans[6][1])]
    for part, nth, end in leaving:
        start = end - exit_frames
        seek(page, start - 1)
        assert opacity(page, part, nth) == 1, (part, nth)
        seek(page, start + 1)
        assert opacity(page, part, nth) < 1, (part, nth)
        seek(page, end - 1)
        assert opacity(page, part, nth) < 0.2, (part, nth)

    seek(page, timeline.total_frames - 1)
    assert opacity(page, "cta") == 1


@needs_engine
def test_the_progress_counts_blocks_in_order_not_question_ids(page: Any) -> None:
    scenes = two_blocks()
    for scene in scenes["scenes"]:
        if scene["role"] != "hook" and scene["role"] != "cta":
            scene["question_id"] = 7  # 나눈 쇼츠의 파일 번호 (CLAUDE.md)
    timeline = load(page, scenes)

    seek(page, timeline.frame_spans[4][1] - 2)
    assert "문제 2 / 총 2" in [item["text"] for item in measure(page)]
    seek(page, timeline.frame_spans[0][0] + 75)
    assert "상식 퀴즈 · 2문제" in [item["text"] for item in measure(page)]


@needs_engine
def test_the_cta_tail_is_drawn_only_when_set(page: Any) -> None:
    scenes = video(hook(), block("질문?", "정답", None), cta())
    for tail, expected in [("", []), ("매일 새 상식 퀴즈", ["매일 새 상식 퀴즈"])]:
        timeline = load(page, scenes, tail=tail)
        seek(page, timeline.total_frames - 1)
        texts = [item["text"] for item in measure(page)]
        assert [text for text in texts if text == "매일 새 상식 퀴즈"] == expected
        assert "구독 · 좋아요" in texts


# --- 테마 -----------------------------------------------------------------------------------


@needs_engine
def test_every_theme_renders_the_same_layout_in_its_own_colors(page: Any) -> None:
    scenes = two_blocks()
    shots: dict[str, bytes] = {}
    layouts: dict[str, list[dict[str, Any]]] = {}
    for theme in theme_names():
        timeline = load(page, scenes, theme=theme)
        spans = timeline.frame_spans
        for name, frame in [("open", spans[3][1] - 20), ("choice", spans[6][1] - 20)]:
            seek(page, frame)
            shots[f"{theme}/{name}"] = page.screenshot()
            layouts[f"{theme}/{name}"] = measure(page)

    assert set(theme_names()) == {"aurora", "paper", "mint"}
    for name in ("open", "choice"):
        images = [shots[f"{theme}/{name}"] for theme in theme_names()]
        assert len(set(images)) == len(images)
        geometry = [layouts[f"{theme}/{name}"] for theme in theme_names()]
        assert all(layout == geometry[0] for layout in geometry)


def test_an_unknown_theme_is_rejected_with_the_choices() -> None:
    project = project_for("short")
    project["render"] = project["render"] | {"theme": "neon"}
    scenes = two_blocks()

    with pytest.raises(html_renderer.RenderError, match="aurora, paper, mint"):
        html_renderer.payload(project, scenes, timeline=align(scenes))


def test_the_page_gets_the_theme_and_the_cta_lines() -> None:
    scenes = two_blocks()
    data = html_renderer.payload(project_for("short"), scenes, timeline=align(scenes))

    assert data["theme"]["name"] == "aurora"
    assert data["theme"]["tokens"]["bg0"] == "#100D22"
    assert data["text"] == {
        "cta_punch": "구독 · 좋아요",
        "cta_tail": "매일 새 상식 퀴즈",
        "caption_onset_sec": 0.9,
    }


# --- 글자 크기 단계 추정식 ----------------------------------------------------------------------

POOL = "가나다라마바사아자차카타파하고노도로모보소오조초코토포호구누두루무부수우주추쿠투푸후한국산강물불빛"


def synth(rng: random.Random, length: int) -> str:
    """어절 1–7자 합성 문장 (`docs/design/v2/video/compare/audit.py`와 같은 분포)."""
    words: list[str] = []
    used = 0
    while True:
        room = length - used - (1 if words else 0)
        if room <= 0:
            return " ".join(words)
        size = min(rng.randint(1, 7), room)
        words.append("".join(rng.choice(POOL) for _ in range(size)))
        used += size + (1 if len(words) > 1 else 0)


PREDICT = """
([s, tiers, width, ls]) => {
  const t = v2.pick(v2.G[tiers], s, v2.G[width], ls);
  return { size: t[0], lines: v2.lineCount(s, t[0], v2.G[width], ls) };
}
"""

# 요소 → (단계 키, 폭 키, 자간, 최대 글자 수) — 스펙 3장, config.quiz.*_max_len
ELEMENTS = {
    "question": ("qTiers", "qInner", -0.02, 45),
    "answer": ("aTiers", "qInner", -0.03, 20),
    "hook": ("hookTiers", "hookW", -0.02, 36),
    "cta": ("ctaTiers", "hookW", -0.02, 24),
}


@needs_engine
def test_the_tier_estimate_predicts_the_lines_chromium_draws(page: Any) -> None:
    """단계를 고른 추정식의 줄 수가 실제로 그려진 줄 수와 같다. 입력 단계 줄 수 검사(#177)가
    같은 추정식으로 거부하므로, 갈리면 검사를 통과한 문장이 화면에서 넘친다."""
    rng = random.Random(175)
    per = 24
    samples = {
        name: [synth(rng, rng.randint(max(2, limit // 3), limit)) for _ in range(per)]
        for name, (_, _, _, limit) in ELEMENTS.items()
    }
    # 마지막 단계로 내려가는 문장은 드물다(세로 질문 1%, 스펙 8.2) — 추정식으로 골라 섞는다.
    load(page, two_blocks())
    for name in ("question", "hook"):
        tiers, width, spacing, limit = ELEMENTS[name]
        last = page.evaluate("k => v2.G[k][v2.G[k].length - 1][0]", tiers)
        drops = []
        while len(drops) < 6:
            text = synth(rng, rng.randint(limit - 8, limit))
            if page.evaluate(PREDICT, [text, tiers, width, spacing])["size"] == last:
                drops.append(text)
        samples[name][:6] = drops
    scenes = video(
        *[hook(text) for text in samples["hook"]],
        *[block(question, answer, None, seconds=1, question_sec=1.0, answer_sec=1.5)
          for question, answer in zip(samples["question"], samples["answer"], strict=True)],
        *[cta(text) for text in samples["cta"]],
    )
    timeline = load(page, scenes)
    spans = timeline.frame_spans

    shown: dict[str, list[dict[str, Any]]] = {name: [] for name in ELEMENTS}
    for index, scene in enumerate(scenes["scenes"]):
        role = scene["role"]
        if role == "countdown":
            continue
        start, end = spans[index]
        seek(page, end - 10)  # 진입이 끝나고 블록 사이 전환(−0.30초) 전
        items = {item["text"]: item for item in measure(page)}
        if role == "question":
            shown["question"].append(items[scene["heading"]])
        else:
            shown[role].append(items[scene["text"]])

    sizes: dict[str, set[float]] = {}
    for name, (tiers, width, spacing, _) in ELEMENTS.items():
        for text, item in zip(samples[name], shown[name], strict=True):
            predicted = page.evaluate(PREDICT, [text, tiers, width, spacing])
            assert (item["size"], item["lines"]) == (predicted["size"], predicted["lines"]), text
        sizes[name] = {item["size"] for item in shown[name]}
    # 단계 경계를 넘나드는 문장이 실제로 섞였다 (CTA는 단계가 하나다)
    assert all(len(sizes[name]) >= 2 for name in ("question", "answer", "hook")), sizes
