"""시안의 글자 수·줄 수 판정을 백엔드 `text_fit`과 대조한다 (#197).

시안 `App.dc.html`은 입력칸 옆 "영상 n / m줄"을 자기 안의 추정식(`checkText`)으로 센다. 그 식과
표가 렌더러·입력 검사의 것(`text_fit`, `html/layouts.json`, `html/glyphs.json`)과 같은 답을 내는지,
그리고 세로만 세는 시안이 가로(롱폼)에서 무엇을 놓치는지 시안의 데이터 전부로 잰다.

    .venv/Scripts/python docs/design/v2/app/compare/fit_check.py

결과: `compare/out/fit_check.json`과 요약 출력. 시안 스크립트는 Chromium에서 그대로 실행한다.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(HERE))

from render import DESIGN, split  # noqa: E402

from shorts_maker import text_fit  # noqa: E402

# 시안의 칸 이름 → text_fit 요소 이름
ELEMENT = {"hook": "hook", "q": "question", "a": "answer", "e": "explanation", "cta": "cta"}

COLLECT = r"""
() => {
  const out = [];
  const seen = new Set();
  for (const [key, f] of Object.entries(DATA)) {
    const add = (kind, where, s) => {
      const k = kind + '|' + s; if (!s || seen.has(k)) return; seen.add(k);
      const r = checkText(kind, s);
      const m = /영상 (\d+) \/ (\d+)줄/.exec(r.meta) || /영상에서 (\d+)줄이 돼요\(최대 (\d+)줄\)/.exec(r.err);
      out.push({ data: key, where, kind, text: s, lines: m ? Number(m[1]) : null, max: m ? Number(m[2]) : null, err: r.err });
    };
    add('hook', 'hook', f.hook); add('cta', 'cta', f.cta);
    f.qs.forEach((x, i) => { add('q', 'q' + (i + 1), x.q); if (!x.ch.length) add('a', 'q' + (i + 1), x.a); add('e', 'q' + (i + 1), x.e); });
  }
  return out;
}
"""


def main() -> int:
    _, _, script = split((DESIGN / "App.dc.html").read_text(encoding="utf-8"))
    page_html = (
        "<!doctype html><meta charset='utf-8'><script>class DCLogic {}\n"
        + script + "\n</script>"
    )
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page()
        page.set_content(page_html)
        rows = page.evaluate(COLLECT)
        browser.close()
    disagree, long_misses = [], []
    for row in rows:
        name = ELEMENT[row["kind"]]
        v = text_fit.fit(name, row["text"], "vertical")
        h = text_fit.fit(name, row["text"], "horizontal")
        row["backend"] = {
            "vertical": [v.lines, v.max_lines, v.overflows],
            "horizontal": [h.lines, h.max_lines, h.overflows],
        }
        if row["lines"] is not None and (row["lines"], row["max"]) != (v.lines, v.max_lines):
            disagree.append(row)
        if h.overflows and not row["err"]:
            long_misses.append(row)
    report = {"rows": rows, "vertical_disagree": disagree, "horizontal_overflow_not_flagged": long_misses}
    out = HERE / "out"
    out.mkdir(exist_ok=True)
    (out / "fit_check.json").write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"칸 {len(rows)}개 · 세로 줄 수가 백엔드와 다름 {len(disagree)} · 가로에서 넘치는데 시안이 통과 {len(long_misses)}")
    for row in disagree:
        print("  세로 불일치", row["where"], row["kind"], row["text"], "시안", row["lines"], "/", row["max"], "백엔드", row["backend"]["vertical"])
    for row in long_misses:
        print("  가로 놓침", row["data"], row["where"], row["kind"], row["text"], "백엔드 가로", row["backend"]["horizontal"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
