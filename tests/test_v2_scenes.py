"""영상 스펙 v2 장면 — 세로 #175, 가로 #176의 완료 조건.

장면 스크립트(`html/scenes.js`)를 실제 Chromium 페이지에 올리고 엔진(`engine.seek`)으로 시각을
고정해 DOM과 화면을 잰다. 인코딩은 하지 않는다 — 결정성·장면 경계는 mp4까지 가는
`test_html_renderer.py`가 두 캔버스의 v2 장면으로 지킨다.

- **두 캔버스가 같은 시험을 지난다** — 장면 스크립트가 한 벌이고 배치 표만 갈리므로 시험도 한
  벌이다(`canvas` 매개변수: `short` 세로 · `long` 가로).
- **시안 대조**는 시안 보드에서 뽑아 둔 픽스처(`fixtures/v2/*-boards.json`,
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

from shorts_maker import html_renderer, text_fit
from shorts_maker.assets import theme_names
from shorts_maker.video_renderer import Timeline, align
from test_html_renderer import _browser_ready, needs_engine, project_for

FIXTURES = Path(__file__).with_name("fixtures") / "v2"
FORMATS = ("short", "long")
"""형식 → 캔버스. 세로가 쇼츠, 가로가 롱폼이다 (`video_renderer.CANVASES`)."""
LAYOUT = {"short": "vertical", "long": "horizontal"}
BOARDS = {
    canvas: json.loads((FIXTURES / f"{LAYOUT[canvas]}-boards.json").read_text(encoding="utf-8"))
    for canvas in FORMATS
}
MEASURE = (FIXTURES / "measure.js").read_text(encoding="utf-8")

INK_TOLERANCE_PX = 2.0
"""시안 대조의 잉크 상자 허용 오차 (#175 완료 조건)."""

FPS = 30
QUESTION_SEC, COUNTDOWN_SEC, ANSWER_SEC, HOOK_SEC, CTA_SEC = 3.0, 3, 4.0, 3.0, 3.0

# 시안 `VScene`·`HScene`의 기본 속성(두 시안이 같다) — 보드가 주지 않은 칸은 이 값으로 그려졌다.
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


def video(*parts: list[dict[str, Any]], canvas: str = "short") -> dict[str, Any]:
    scenes = [scene for part in parts for scene in part]
    return {"schema_version": 1, "type": "quiz", "format": canvas, "scenes": scenes}


def hook(text: str = DEFAULTS["hook"], sec: float = HOOK_SEC) -> list[dict[str, Any]]:
    return [{"role": "hook", "kicker": DEFAULTS["kicker"], "text": text, "duration": sec}]


def cta(text: str = DEFAULTS["cta"], sec: float = CTA_SEC) -> list[dict[str, Any]]:
    return [{"role": "cta", "text": text, "duration": sec}]


def board_video(props: dict[str, str], canvas: str) -> dict[str, Any]:
    """보드 하나 → 그 보드가 n번째 블록(또는 hook·cta)인 영상. 블록 수는 보드의 M이다 — 진행
    표시(`문제 n / 총 M`과 막대)가 보드와 같아야 해서다."""
    value = DEFAULTS | props
    choices = [item.strip() for item in value["choices"].split("|")] if "choices" in value else None
    blocks = [block(DEFAULTS["question"], DEFAULTS["answer"], DEFAULTS["explanation"])
              for _ in range(int(value["m"]))]
    blocks[board_position(props) - 1] = block(
        value["question"], value["answer"], value["explanation"], choices
    )
    return video(hook(value["hook"]), *blocks, cta(value["cta"]), canvas=canvas)


def board_position(props: dict[str, str]) -> int:
    return int(props.get("n", "1"))


def board_frame(props: dict[str, str], timeline: Timeline) -> int:
    """보드가 그린 상태에 해당하는 프레임. 진입 움직임이 끝난 뒤, 블록 사이 전환 전이다."""
    spans = timeline.frame_spans
    scene = props["scene"]
    if scene == "hook":
        return spans[0][0] + int(2.5 * FPS)
    if scene == "cta":
        return spans[-1][0] + int(2.5 * FPS)
    first = 1 + 3 * (board_position(props) - 1)
    question, countdown, answer = spans[first], spans[first + 1], spans[first + 2]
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
    project = project_for(scenes["format"])
    page.set_viewport_size(
        {"width": project["render"]["width"], "height": project["render"]["height"]}
    )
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
@pytest.mark.parametrize(
    ("canvas", "board"),
    [(canvas, board) for canvas in FORMATS for board in sorted(BOARDS[canvas])],
)
def test_the_scene_matches_the_design_board(page: Any, canvas: str, board: str) -> None:
    """보드에 보이는 글자마다 줄 수·글자 크기가 같고 잉크 상자가 ±2px 안이다."""
    props = BOARDS[canvas][board]["props"]
    scenes = board_video(props, canvas)
    timeline = load(page, scenes, theme=props.get("theme", "aurora"))
    seek(page, board_frame(props, timeline))

    ours = measure(page)
    expected = sorted(BOARDS[canvas][board]["items"], key=reading_order)

    assert [item["text"] for item in ours] == [item["text"] for item in expected]
    for got, want in zip(ours, expected, strict=True):
        assert (got["lines"], got["size"]) == (want["lines"], want["size"]), got["text"]
        off = max(abs(got["ink"][key] - want["ink"][key]) for key in ("x0", "y0", "x1", "y1"))
        assert off <= INK_TOLERANCE_PX, f"{got['text']!r}: {got['ink']} vs {want['ink']}"


# --- 타이밍 ---------------------------------------------------------------------------------


def two_blocks(canvas: str = "short") -> dict[str, Any]:
    return video(
        hook(),
        block(DEFAULTS["question"], DEFAULTS["answer"], DEFAULTS["explanation"]),
        block("태양계에서 가장 큰 행성은?", "목성", "지름이 지구의 약 11배다", ["수성", "목성", "토성", "해왕성"]),
        cta(),
        canvas=canvas,
    )


each_canvas = pytest.mark.parametrize("canvas", FORMATS)


@needs_engine
@each_canvas
def test_the_beeps_and_the_answer_sound_land_where_the_picture_changes(page: Any, canvas: str) -> None:
    """효과음의 박자(`audio_mix.countdown_windows`·`ANSWER_ONSET_SEC`)가 v2 장면과 맞는다 (#177).

    D1에서는 그리기 코드가 같은 상수를 읽어 그림과 소리가 한 값이었다. 그 코드를 지운 뒤로 두 값은
    `audio_mix`에 있고 장면 스크립트는 자기 시각으로 그리므로, 여기서 실제 페이지와 맞춰 본다.
    - 비프: 숫자 k가 처음 보이는 프레임과 한 프레임(33ms) 안이다. 첫 숫자는 링 묶음이 투명에서
      들어오므로 비프 다음 프레임에 보이고, 그 뒤 숫자는 비프 프레임에 정확히 바뀐다.
    - 정답음: 정답(주관식 카드 · 보기형 정답 강조)이 처음 보이는 프레임과 한 프레임 안이다.
    """
    from shorts_maker import audio_mix

    scenes = two_blocks(canvas)
    for scene in scenes["scenes"]:
        if scene["role"] == "countdown":
            scene["sfx"] = "beep"
        elif scene["role"] == "answer":
            scene["sfx"] = "correct"
    timeline = load(page, scenes)
    cues = audio_mix.cues(scenes, timeline.frame_spans, fps=FPS)
    beeps = [cue.frame for cue in cues if cue.name == "beep"]
    answers = [cue.frame for cue in cues if cue.name == "correct"]
    assert len(beeps) == 2 * COUNTDOWN_SEC and len(answers) == 2

    def first_frame(near: int, visible: Any) -> int:
        for at in range(near - FPS // 2, near + FPS // 2):
            seek(page, at)
            if visible():
                return at
        raise AssertionError(f"프레임 {near} 근처에서 보이지 않는다")

    for k, frame in enumerate(beeps):
        shown = str(COUNTDOWN_SEC - k % COUNTDOWN_SEC)
        first = first_frame(frame, lambda: shown in {item["text"] for item in measure(page)})
        assert 0 <= first - frame <= 1, (k, first, frame)
        if k % COUNTDOWN_SEC:
            assert first == frame, (k, first, frame)

    for nth, frame in enumerate(answers):
        first = first_frame(frame, lambda: opacity(page, "answer", nth) > 0.02)
        assert abs(first - frame) <= 1, (nth, first, frame)


@needs_engine
@each_canvas
def test_the_countdown_and_the_answer_are_never_on_screen_together(page: Any, canvas: str) -> None:
    """카운트다운 퇴장(answer +0.12)이 끝난 뒤 정답이 나온다 — 그리고 그 퇴장이 잘리지 않는다
    (블록이 한 타임라인이라 answer 장면 첫 프레임에도 링이 남아 있다, 스펙 4장)."""
    timeline = load(page, two_blocks(canvas))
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
@each_canvas
def test_blocks_leave_from_the_end_minus_0_30_seconds_and_the_last_scene_stays(page: Any, canvas: str) -> None:
    timeline = load(page, two_blocks(canvas))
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
@each_canvas
def test_the_progress_counts_blocks_in_order_not_question_ids(page: Any, canvas: str) -> None:
    scenes = two_blocks(canvas)
    for scene in scenes["scenes"]:
        if scene["role"] != "hook" and scene["role"] != "cta":
            scene["question_id"] = 7  # 나눈 쇼츠의 파일 번호 (CLAUDE.md)
    timeline = load(page, scenes)

    seek(page, timeline.frame_spans[4][1] - 2)
    assert "문제 2 / 총 2" in [item["text"] for item in measure(page)]
    seek(page, timeline.frame_spans[0][0] + 75)
    assert "상식 퀴즈 · 2문제" in [item["text"] for item in measure(page)]


@needs_engine
@each_canvas
def test_the_cta_tail_is_drawn_only_when_set(page: Any, canvas: str) -> None:
    scenes = video(hook(), block("질문?", "정답", None), cta(), canvas=canvas)
    for tail, expected in [("", []), ("매일 새 상식 퀴즈", ["매일 새 상식 퀴즈"])]:
        timeline = load(page, scenes, tail=tail)
        seek(page, timeline.total_frames - 1)
        texts = [item["text"] for item in measure(page)]
        assert [text for text in texts if text == "매일 새 상식 퀴즈"] == expected
        assert "구독 · 좋아요" in texts


# --- 테마 -----------------------------------------------------------------------------------


@needs_engine
@each_canvas
def test_every_theme_renders_the_same_layout_in_its_own_colors(page: Any, canvas: str) -> None:
    scenes = two_blocks(canvas)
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
        "cta_tail": "",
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


# 섞어 넣는 어절 (#187) — 라틴 대소문자의 넓은 글자(m·w·W·M)·숫자·문장부호. 추정식의 대조 표본이
# 한글뿐이어서 라틴 글자와 `?`를 좁게 센 것을 놓쳤다.
ODD_WORDS = [
    "1947미터", "GPS", "DNA는", "iPhone", "99%", "(약)", "A4", "3.14", "x-ray", "UN", "WWW", "Wi-Fi",
    "mm", "MBTI", "World", "momentum", "Q&A", "K-pop", "MW급", "2,026년", "e-mail", "Windows", "summer",
]


def mixed(rng: random.Random, text: str, rate: float = 0.5) -> str:
    """`text`의 어절 일부를 `ODD_WORDS`로 바꾸고 절반은 `?`로 끝낸다."""
    words = text.split(" ")
    for index in range(len(words)):
        if rng.random() < rate / 2:
            words[index] = rng.choice(ODD_WORDS)
    if rng.random() < rate:
        words[rng.randrange(len(words))] = rng.choice(ODD_WORDS)
    text = " ".join(words)
    return text + "?" if rng.random() < 0.5 else text


PREDICT = """
([canvas, s, tiers, width, ls]) => {
  const G = v2.layouts[canvas];
  const t = v2.pick(G[tiers], s, G[width], ls, 800);
  return {
    size: t[0],
    lines: v2.lineCount(s, t[0], G[width], ls, 800),
    // 폭을 1% 늘렸을 때의 줄 수 — 다르면 줄 끝 어절이 폭 경계 1% 안에 걸린 문장이다
    roomy: v2.lineCount(s, t[0], G[width] * 1.01, ls, 800),
    last: G[tiers][G[tiers].length - 1][0],
  };
}
"""

# 요소 → (단계 키, 폭 키, 자간, 최대 글자 수) — 스펙 3장, config.quiz.*_max_len
ELEMENTS = {
    "question": ("qTiers", "qInner", -0.02, 45),
    "answer": ("aTiers", "qInner", -0.03, 20),
    "hook": ("hookTiers", "hookW", -0.02, 36),
    "cta": ("ctaTiers", "hookW", -0.02, 24),
}

# 마지막 단계로 내려가는 문장을 캐는 길이 범위. 세로는 상한 근처에서 드물게 내려가고(질문 1%, 스펙
# 8.2), 가로 질문은 상한(45자)에서 첫 단계 3줄을 넘지 않아 **입력으로는 내려가지 않는다** — 그래도
# 추정식이 마지막 단계에서 Chromium과 같은 답을 내는지는 재야 하므로 상한보다 긴 문장으로 캔다.
# 가로 후킹은 단계가 하나다.
DROPS = {
    "short": {"question": (37, 45), "hook": (28, 36)},
    "long": {"question": (64, 80)},
}


def predict(page: Any, canvas: str, name: str, text: str) -> dict[str, Any]:
    tiers, width, spacing, _ = ELEMENTS[name]
    return page.evaluate(PREDICT, [LAYOUT[canvas], text, tiers, width, spacing])


@needs_engine
@each_canvas
def test_the_tier_estimate_predicts_the_lines_chromium_draws(page: Any, canvas: str) -> None:
    """단계를 고른 추정식의 줄 수가 실제로 그려진 줄 수와 같다. 입력 단계 줄 수 검사(#177)가
    같은 추정식으로 거부하므로, 갈리면 검사를 통과한 문장이 화면에서 넘친다."""
    rng = random.Random(175 if canvas == "short" else 176)
    per = 24
    # 절반은 라틴·숫자·문장부호를 섞는다 (#187)
    samples = {
        name: [
            mixed(rng, text) if index % 2 else text
            for index, text in enumerate(synth(rng, rng.randint(max(2, limit // 3), limit)) for _ in range(per))
        ]
        for name, (_, _, _, limit) in ELEMENTS.items()
    }
    load(page, two_blocks(canvas))
    for name, (low, high) in DROPS[canvas].items():
        drops = []
        while len(drops) < 6:
            text = synth(rng, rng.randint(low, high))
            if len(drops) % 2:
                text = mixed(rng, text)
            guess = predict(page, canvas, name, text)
            if guess["size"] == guess["last"]:
                drops.append(text)
        samples[name][:6] = drops
    scenes = video(
        *[hook(text) for text in samples["hook"]],
        *[block(question, answer, None, seconds=1, question_sec=1.0, answer_sec=1.5)
          for question, answer in zip(samples["question"], samples["answer"], strict=True)],
        *[cta(text) for text in samples["cta"]],
        canvas=canvas,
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
    misses = []
    for name in ELEMENTS:
        for text, item in zip(samples[name], shown[name], strict=True):
            predicted = predict(page, canvas, name, text)
            assert item["size"] == predicted["size"], text
            if item["lines"] != predicted["lines"]:
                # 줄 끝 어절이 폭 경계 1% 안에 걸린 문장만 추정이 한 줄 많을 수 있다(가로 후킹 72px에서
                # 1201.1px로 추정 → Chromium 1줄). **적게 세는 쪽은 안 된다** — 검사를 통과한 문장이
                # 화면에서 넘친다(스펙 8.1).
                assert predicted["roomy"] <= item["lines"] < predicted["lines"], text
                misses.append(text)
        sizes[name] = {item["size"] for item in shown[name]}
    assert len(misses) <= 1, misses
    # 단계 경계를 넘나드는 문장이 실제로 섞였다 (단계가 하나인 요소는 빼고)
    tiered = {name for name in ELEMENTS
              if page.evaluate("([c, k]) => v2.layouts[c][k].length", [LAYOUT[canvas], ELEMENTS[name][0]]) > 1}
    assert all(len(sizes[name]) >= 2 for name in tiered), sizes
    assert tiered >= {"question", "answer"}


# 해설 줄 수 경계를 캐는 길이 — 상한(60자)보다 길게 잡아 최대 줄 수(세로 3 · 가로 2)를 넘나들게 한다.
CAPTION_LENGTHS = {"short": (55, 80), "long": (85, 120)}


@needs_engine
@each_canvas
def test_the_explanation_estimate_never_counts_fewer_lines_than_chromium_draws(page: Any, canvas: str) -> None:
    """해설은 정답 박스 글자 칸 전폭으로 센다(스펙 8.1, #190). 추정이 실제보다 적으면 검사를 통과한
    해설이 화면에서 넘치므로 **적게 세는 경우가 하나도 없어야 한다** — 많이 세는 쪽(거부)은 된다."""
    rng = random.Random(190 if canvas == "short" else 1190)
    layout = LAYOUT[canvas]
    _, _, max_lines = text_fit.tables()["sizes"][layout]["caption"]
    texts = []
    while len(texts) < 60:
        limit = rng.randint(*CAPTION_LENGTHS[canvas])
        text = synth(rng, limit)
        if len(texts) % 2:
            text = mixed(rng, text)
        texts.append(text)
    scenes = video(
        *[block(f"질문 {index}", "정답", text, seconds=1, question_sec=0.5, answer_sec=2.0)
          for index, text in enumerate(texts)],
        canvas=canvas,
    )
    timeline = load(page, scenes)
    drawn = []
    for index, scene in enumerate(scenes["scenes"]):
        if scene["role"] == "answer":
            seek(page, timeline.frame_spans[index][1] - 10)
            drawn.append({item["text"]: item for item in measure(page)}[scene["caption"]]["lines"])

    under = [
        text for text, lines in zip(texts, drawn, strict=True)
        if text_fit.fit("explanation", text, layout).lines < lines
    ]
    assert under == []
    # 경계를 실제로 넘나들었다
    assert any(lines > max_lines for lines in drawn) and any(lines <= max_lines for lines in drawn), drawn


# --- 가로 진행 표시 ---------------------------------------------------------------------------


@needs_engine
def test_the_landscape_progress_is_a_continuous_bar_of_n_over_m(page: Any) -> None:
    """가로는 칸 막대가 아니라 폭 480 연속 막대다(스펙 2장). 채움 = 영상 안의 순번 / 블록 수."""
    blocks = [block(DEFAULTS["question"], DEFAULTS["answer"], None) for _ in range(4)]
    timeline = load(page, video(hook(), *blocks, cta(), canvas="long"))
    spans = timeline.frame_spans
    widths = []
    for n in range(4):
        seek(page, spans[1 + 3 * n][1] - 2)
        widths.append(page.evaluate(
            "n => document.querySelectorAll('[data-part=\"progress-fill\"]')[n].getBoundingClientRect().width", n
        ))
    assert widths == [120, 240, 360, 480]
