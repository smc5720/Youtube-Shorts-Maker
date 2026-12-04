"""해설 줄 수 검사 폭 대조 (#190, 영상 스펙 v2 8.1).

주관식 정답 박스 안의 해설을 실제 장면 페이지(`html/scenes.js`)로 그리고 Chromium이 그린 줄 수를
`text_fit.line_count`의 추정과 검사 폭 비율별로 비교한다. 비율마다 **놓친 넘침**(추정은 상한 안,
실제는 넘침)과 **거부**(추정은 넘침)를 센다.

    python tools/caption_fit_audit.py [--per 2000] [--batch 150]

표본은 캔버스마다 한글 합성 문장(`test_v2_scenes.synth`, 어절 1–7자) `--per`개와 같은 수의 라틴·숫자를
섞은 문장(`test_v2_scenes.mixed`)이다. 길이는 기본이 해설 상한(`quiz.explanation_max_len`, 60자)이고,
`--lengths`로 상한보다 긴 문장을 주면 줄 수 상한 경계에 걸친 문장을 많이 캘 수 있다. **`under`**(추정이
실제보다 적게 센 수)가 0이면 그 비율에서 놓친 넘침이 원리상 0이다. 보기 선택형의 해설은 더 넓은 칸(`colW`)에 그려져 이 검사보다 늘 여유가 있다.
"""

from __future__ import annotations

import argparse
import json
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests")]

from shorts_maker import html_renderer, text_fit  # noqa: E402
from test_v2_scenes import FORMATS, LAYOUT, block, load, measure, mixed, seek, synth, video  # noqa: E402

RATIOS = (1.0, 0.99, 0.98)
LENGTH = 60


def samples(canvas: str, per: int, lengths: tuple[int, int]) -> list[tuple[str, str]]:
    rng = random.Random((190 if canvas == "short" else 1190) + lengths[0] * 1000 + lengths[1])
    out: list[tuple[str, str]] = []
    for _ in range(per):
        out.append(("hangul", synth(rng, rng.randint(*lengths))))
    while len(out) < 2 * per:
        limit = rng.randint(*lengths)
        text = mixed(rng, synth(rng, limit))
        if len(text) <= limit:
            out.append(("mixed", text))
    return out


def drawn_lines(page, canvas: str, texts: list[str]) -> list[int]:
    scenes = video(
        *[block(f"질문 {i}", "정답", text, seconds=1, question_sec=0.5, answer_sec=2.0)
          for i, text in enumerate(texts)],
        canvas=canvas,
    )
    timeline = load(page, scenes)
    spans = timeline.frame_spans
    lines: list[int] = []
    for index, scene in enumerate(scenes["scenes"]):
        if scene["role"] != "answer":
            continue
        seek(page, spans[index][1] - 10)
        items = {item["text"]: item for item in measure(page)}
        lines.append(items[scene["caption"]]["lines"])
    return lines


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--per", type=int, default=2000)
    parser.add_argument("--batch", type=int, default=150)
    parser.add_argument("--lengths", type=int, nargs=2, default=(LENGTH, LENGTH), metavar=("MIN", "MAX"),
                        help="문장 길이 범위 (기본 60 60 — 상한). 넘침 경계를 캐려면 상한보다 길게 준다")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()

    from playwright.sync_api import sync_playwright

    report: dict[str, dict] = {}
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(args=list(html_renderer.LAUNCH_ARGS))
        page = browser.new_page(viewport={"width": 1080, "height": 1920}, device_scale_factor=1)
        page.errors = []
        page.on("pageerror", lambda error: page.errors.append(str(error)))
        for canvas in FORMATS:
            layout = LAYOUT[canvas]
            g = text_fit.tables()["layouts"][layout]
            size, _, max_lines = text_fit.tables()["sizes"][layout]["caption"]
            pool = samples(canvas, args.per, tuple(args.lengths))
            drawn: list[int] = []
            for start in range(0, len(pool), args.batch):
                drawn += drawn_lines(page, canvas, [text for _, text in pool[start:start + args.batch]])
                print(f"{canvas} {len(drawn)}/{len(pool)}", file=sys.stderr, flush=True)
            result: dict[str, dict] = {}
            for kind in ("hangul", "mixed", "all"):
                rows = [(text, actual) for (k, text), actual in zip(pool, drawn, strict=True)
                        if kind in ("all", k)]
                per_ratio = {}
                for ratio in RATIOS:
                    width = g["qInner"] * ratio
                    missed = rejected = under = over = 0
                    examples = []
                    for text, actual in rows:
                        guess = text_fit.line_count(text, size, width, text_fit._CAPTION_SPACING,
                                                    text_fit._CAPTION_WEIGHT)
                        under += guess < actual
                        over += guess > actual
                        if guess > max_lines:
                            rejected += 1
                        elif actual > max_lines:
                            missed += 1
                            examples.append(text)
                    per_ratio[f"{ratio:.2f}"] = dict(missed=missed, rejected=rejected, under=under, over=over,
                                                     examples=examples[:5])
                result[kind] = dict(n=len(rows), overflowing=sum(a > max_lines for _, a in rows),
                                    ratios=per_ratio)
            report[canvas] = dict(size=size, width=g["qInner"], max_lines=max_lines, **result)
        browser.close()

    text = json.dumps(report, ensure_ascii=False, indent=2)
    if args.out:
        args.out.write_text(text, encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
