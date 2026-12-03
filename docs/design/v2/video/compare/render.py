"""Claude Design 시안(.dc.html)을 Chromium으로 실제 렌더해 대조한다 (#115).

시안을 손으로 다시 짜지 않는다. 시안 파일의 마크업과 `renderVals()`를 그대로 실행하고,
Design Component 런타임이 하던 일(`{{hole}}` 치환, `<sc-if>`, `<sc-for>`)만 아래의 작은
템플릿 엔진이 대신한다. 폰트는 시안의 업로드 URL 대신 번들 `assets/fonts/`를 쓴다.

    .venv/Scripts/python docs/design/v2/video/compare/render.py [step1|step2]

결과: `compare/out/<단계>/`에 PNG(절반 크기)와 `report.json`, 문서가 쓰는 것만
`compare/images/<단계>/`에 JPEG.
"""

from __future__ import annotations

import json
import re
import sys
import tempfile
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
# 단계별 시안. step1은 D1 좌표(x 80–920)로 그려져 가운데 변형을 따로 렌더하고,
# step2는 처음부터 v2 좌표(x 160–920)다.
STEPS = {
    "step1": dict(
        design="aurora-step1", variants=("asis", "centered"),
        selected=[
            "asis-long-question", "centered-long-question", "centered-long-countdown",
            "centered-long-reveal", "centered-long-answer", "centered-short-answer",
            "centered-one-answer", "centered-max-question", "centered-max-answer",
            "flow-q-in-0.30", "flow-cd-mid-7.90", "flow-reveal-9.55", "flow-caption-10.80",
        ],
    ),
    "step2": dict(
        design="aurora-step2", variants=("asis",),
        selected=[
            "asis-long-question", "asis-long-countdown", "asis-long-answer", "asis-short-answer",
            "asis-one-answer", "asis-max-countdown", "asis-max-answer",
            "flow-reveal-9.45", "flow-reveal-9.55", "flow-reveal-9.90", "flow-caption-10.80",
        ],
    ),
}
FONTS = {
    "500": ROOT / "assets/fonts/Pretendard-Medium.otf",
    "700": ROOT / "assets/fonts/Pretendard-Bold.otf",
    "800": ROOT / "assets/fonts/Pretendard-ExtraBold.otf",
}

# 브리프 6.1. 2026-12-03 사용자 결정으로 v2는 좌우 160/160 — 텍스트 컬럼 중심이 540이다
# (현행 D1은 80/160, 중심 500). 시안 원본은 현행 값으로 그려져 있다.
SAFE = {"x0": 160, "x1": 920, "y0": 260, "y1": 1500}
GOOGLE_Y1 = 1248

# #108 4장의 결정성 스위치. 없으면 큰 radial-gradient가 직전에 찍은 시각에 따라 1단계씩
# 달라진다(실측, 2단계 시안의 정답 글로우). GPU도 끈다 — #108의 disableHardwareAcceleration.
CHROMIUM_ARGS = [
    "--run-all-compositor-stages-before-draw", "--disable-threaded-animation",
    "--disable-threaded-scrolling", "--disable-checker-imaging",
    "--disable-new-content-rendering-timeout", "--disable-gpu",
]

LONG_Q = "대한민국에서 가장 높은 산으로 제주도 한가운데에 솟아 있는 산의 이름은?"
LONG_E = "해발 1947미터로 남한에서 가장 높고 정상에는 백록담이라는 화구호가 있습니다"
# 현행 상한(config.quiz.*) 꽉 채운 합성 문장: 질문 45자, 정답 20자, 해설 60자
MAX_Q = "조선 세종 때 집현전 학자들과 함께 만들어 1446년에 반포한 우리 고유 문자의 이름은?"
MAX_A = "훈민정음 해례본과 언해본 두 가지 판본"
MAX_E = "세종대왕이 백성이 쉽게 글을 익히도록 만든 문자로 오늘날 한글이라고 부르며 1997년 유네스코 세계기록유산이 되었다"

CASES = {
    # 브리프 3장 실측의 최장·최단 + 정답 길이 경계 + 현행 상한
    "long": dict(question=LONG_Q, answer="한라산", explanation=LONG_E),
    "short": dict(question="세계에서 가장 긴 강은?", answer="나일강", explanation="길이가 약 6650킬로미터다"),
    "one": dict(question="1 더하기 1은?", answer="2", explanation="둘이다"),
    "longanswer": dict(
        question="빛이 진공에서 1초 동안 나아가는 거리는 대략 몇 킬로미터일까요?",
        answer="약 30만 킬로미터",
        explanation="정확히는 초속 299792킬로미터이고 지구를 일곱 바퀴 반 도는 거리입니다",
    ),
    "max": dict(question=MAX_Q, answer=MAX_A, explanation=MAX_E),
}
STATES = {
    "question": dict(scene="question"),
    "countdown": dict(scene="countdown", count="2", bar="0.5"),
    "reveal": dict(scene="answer", caption="false"),
    "answer": dict(scene="answer"),
}

ENGINE = r"""
class DCLogic { constructor(props) { this.props = props; } }
function lookup(vals, path) {
  return path.trim().split('.').reduce((o, k) => (o == null ? undefined : o[k]), vals);
}
function fill(s, vals) {
  return s.replace(/\{\{\s*([\w.]+)\s*\}\}/g, (_, p) => { const v = lookup(vals, p); return v == null ? '' : String(v); });
}
function expand(node, vals) {
  for (const el of Array.from(node.children)) {
    const tag = el.tagName.toLowerCase();
    if (tag === 'sc-if') {
      const m = /\{\{\s*([\w.]+)\s*\}\}/.exec(el.getAttribute('value'));
      if (lookup(vals, m[1])) { expand(el, vals); el.replaceWith(...el.childNodes); } else el.remove();
    } else if (tag === 'sc-for') {
      const m = /\{\{\s*([\w.]+)\s*\}\}/.exec(el.getAttribute('list'));
      const as = el.getAttribute('as'), tpl = el.innerHTML, frag = document.createDocumentFragment();
      for (const item of lookup(vals, m[1]) || []) {
        // 항목마다 펼친다 — 안쪽 <sc-if>까지 (먼저 문자열로 채우면 조건이 글자가 되어 늘 보인다)
        const box = document.createElement('div');
        box.innerHTML = tpl;
        expand(box, Object.assign({}, vals, { [as]: item }));
        frag.append(...box.childNodes);
      }
      el.replaceWith(frag);
    } else {
      for (const a of Array.from(el.attributes)) if (a.value.includes('{{')) el.setAttribute(a.name, fill(a.value, vals));
      for (const t of Array.from(el.childNodes)) if (t.nodeType === 3 && t.data.includes('{{')) t.data = fill(t.data, vals);
      expand(el, vals);
    }
  }
}
window.renderScene = (props) => {
  const vals = new Component(props).renderVals();
  const root = document.getElementById('root');
  root.innerHTML = document.getElementById('tpl').innerHTML;
  expand(root, vals);
};
"""

MEASURE = r"""
() => {
  const out = {};
  const box = (r) => ({ x0: Math.round(r.left), y0: Math.round(r.top), x1: Math.round(r.right), y1: Math.round(r.bottom) });
  for (const el of document.querySelectorAll('[data-role]')) {
    if (!el.isConnected || el.getClientRects().length === 0) continue;
    const range = document.createRange(); range.selectNodeContents(el);
    const rects = Array.from(range.getClientRects()).filter(r => r.width > 0);
    const tops = new Set(rects.map(r => Math.round(r.top)));
    const ink = rects.reduce((a, r) => ({ left: Math.min(a.left, r.left), top: Math.min(a.top, r.top),
      right: Math.max(a.right, r.right), bottom: Math.max(a.bottom, r.bottom) }), { left: 1e9, top: 1e9, right: -1e9, bottom: -1e9 });
    out[el.dataset.role] = { lines: tops.size, text: box(ink), box: box(el.getBoundingClientRect()) };
    // 감싼 상자: 질문·정답·해설은 카드, 숫자는 카운트다운 링
    if (el.dataset.role !== 'progress') out[el.dataset.role].card = box(el.parentElement.getBoundingClientRect());
  }
  return out;
}
"""


def font_faces() -> str:
    return "".join(
        f'@font-face{{font-family:"Pretendard";font-weight:{w};src:url("{p.as_uri()}") format("opentype")}}'
        for w, p in FONTS.items()
    )


def split(dc: str) -> tuple[str, str, str]:
    """시안 파일 → (helmet 스타일, x-dc 본문 마크업, Component 스크립트)."""
    helmet = re.search(r"<helmet>\s*<style>(.*?)</style>\s*</helmet>", dc, re.S).group(1)
    helmet = re.sub(r"@font-face\{[^}]*\}", "", helmet)
    body = re.search(r"</helmet>(.*)</x-dc>", dc, re.S).group(1)
    script = re.search(r"<script type=\"text/x-dc\"[^>]*>(.*?)</script>", dc, re.S).group(1)
    return helmet, body, script


def tag_roles(body: str) -> str:
    """측정할 텍스트 요소와 그것을 감싼 카드에 표시를 단다 (그림은 바꾸지 않는다)."""
    for hole, role in [("{{question}}", "question"), ("{{answer}}", "answer"),
                       ("{{explanation}}", "caption"), ("{{count}}", "count")]:
        body = re.sub(r"<(h1|p)( [^>]*)?>" + re.escape(hole), lambda m: f'<{m.group(1)} data-role="{role}"{m.group(2) or ""}>{hole}', body, count=1)
    return re.sub(r"<p( [^>]*)>문제 <span", r'<p data-role="progress"\1>문제 <span', body, count=1)


def centered(body: str) -> str:
    """시안을 가운데 컬럼(x 160–920)으로 옮긴 변형. 텍스트 컬럼과 링만 옮기고 나머지는 그대로."""
    google = "left: 48px; top: 288px; width: 840px;"  # Google 광고 영역 안내선은 그대로 둔다
    body = body.replace(google, "@@GOOGLE@@")
    body = body.replace("left: 80px;", "left: 160px;").replace("width: 840px;", "width: 760px;")
    body = body.replace("x 80–920", "x 160–920").replace("@@GOOGLE@@", google)
    return body.replace("left: 280px; top: 820px;", "left: 320px; top: 820px;")


def scene_page(design: Path, variant: str) -> str:
    helmet, body, script = split((design / "VScene.dc.html").read_text(encoding="utf-8"))
    body = tag_roles(body)
    if variant == "centered":
        body = centered(body)
    return (
        '<!doctype html><html lang="ko"><head><meta charset="utf-8"><style>'
        + font_faces() + helmet + "</style></head><body>"
        + f'<template id="tpl">{body}</template><div id="root"></div>'
        + f"<script>{ENGINE}\n{script}\n</script></body></html>"
    )


def flow_page(design: Path) -> str:
    helmet, body, _ = split((design / "V-Flow.dc.html").read_text(encoding="utf-8"))
    return (
        '<!doctype html><html lang="ko"><head><meta charset="utf-8"><style>'
        + font_faces() + helmet + f"</style></head><body>{body}</body></html>"
    )


def check(m: dict, safe: dict) -> list[str]:
    issues = []
    for role, v in m.items():
        t = v["text"]
        if t["x0"] < safe["x0"] or t["x1"] > safe["x1"] or t["y0"] < safe["y0"] or t["y1"] > safe["y1"]:
            issues.append(f"{role} 글자가 안전 영역 밖: {t}")
        if role in ("answer", "count") and t["y1"] > GOOGLE_Y1:
            issues.append(f"{role}가 Google 광고 영역(y<={GOOGLE_Y1}) 밖: y1={t['y1']} (권장 위반)")
        for side in ("card",):
            c = v.get(side)
            if c and (c["y0"] < safe["y0"] or c["y1"] > safe["y1"]):
                issues.append(f"{role} 카드가 안전 영역 밖: {c}")
    q, p = m.get("question", {}).get("card"), m.get("progress", {}).get("box")
    if q and p and q["y0"] < p["y1"] + 24:
        issues.append(f"질문 카드 위끝 {q['y0']}가 진행 표시 아래끝 {p['y1']}와 24px 안쪽 (겹침/붙음)")
    a = m.get("answer", {}).get("card")
    if q and a and a["y0"] < q["y1"]:
        issues.append("정답 카드가 질문 카드와 겹침")
    ring = m.get("count", {}).get("card")
    if q and ring and ring["y0"] < q["y1"] + 24:
        issues.append(f"카운트다운 링 위끝 {ring['y0']}가 질문 카드 아래끝 {q['y1']}와 24px 안쪽")
    return issues


# 장면 경계에서 카운트다운(링·숫자)과 정답 카드가 함께 보이는 프레임을 찾는다
OVERLAP = r"""
t => {
  const op = (re) => Math.max(0, ...document.getAnimations().filter(a => re.test(a.animationName))
    .map(a => parseFloat(getComputedStyle(a.effect.target).opacity)));
  return { countdown: op(/^au-(ring|n\d)$/), answer: op(/^au-acard$/) };
}
"""


def main() -> int:
    step = sys.argv[1] if len(sys.argv) > 1 else "step2"
    conf = STEPS[step]
    design = HERE.parent / "claude-design" / conf["design"]
    out = HERE / "out" / step  # 전부 (커밋하지 않는다)
    images = HERE / "images" / step  # 문서가 가리키는 것만 (커밋한다)
    out.mkdir(parents=True, exist_ok=True)
    report: dict = {"cases": {}, "flow": {}}
    with tempfile.TemporaryDirectory() as tmp, sync_playwright() as pw:
        flow_html = Path(tmp) / "flow.html"
        flow_html.write_text(flow_page(design), encoding="utf-8")
        browser = pw.chromium.launch(args=CHROMIUM_ARGS)
        # 문서용 이미지는 절반 크기로 찍는다. 측정은 CSS px라 배율과 무관하다.
        page = browser.new_page(viewport={"width": 1080, "height": 1920}, device_scale_factor=0.5)
        for variant in conf["variants"]:
            # step1 원본은 자기가 그려진 D1 기준(x0=80)으로, 나머지는 v2 기준으로 잰다
            safe = dict(SAFE, x0=80) if (step, variant) == ("step1", "asis") else SAFE
            scene_html = Path(tmp) / f"scene-{variant}.html"
            scene_html.write_text(scene_page(design, variant), encoding="utf-8")
            page.goto(scene_html.as_uri())
            page.evaluate("document.fonts.ready")
            for cname, texts in CASES.items():
                for sname, st in STATES.items():
                    props = dict(n="1", m="3", guides="false", **texts, **st)
                    page.evaluate("p => renderScene(p)", props)
                    page.evaluate("document.fonts.ready")
                    m = page.evaluate(MEASURE)
                    report["cases"][f"{variant}/{cname}/{sname}"] = {"measure": m, "issues": check(m, safe)}
                    page.evaluate("p => renderScene(p)", dict(props, guides="true"))
                    page.screenshot(path=str(out / f"{variant}-{cname}-{sname}.png"))
        # 애니메이션 루프: Web Animations API로 시각을 고정해 찍는다 (#108 방식)
        page.goto(flow_html.as_uri())
        page.evaluate("document.fonts.ready")
        # 시각을 고정한 뒤 rAF 두 번을 기다려 찍는다 (#108 4장)
        seek = ("t => { for (const a of document.getAnimations()) { a.pause(); a.currentTime = t; }"
                " return new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r))); }")
        frames = {"q-in-0.30": 0.30, "q-hold-3.00": 3.00, "cd-start-6.50": 6.50, "cd-mid-7.90": 7.90,
                  "reveal-9.45": 9.45, "reveal-9.55": 9.55, "reveal-9.90": 9.90, "caption-10.80": 10.80,
                  "end-14.00": 14.00}
        for name, t in frames.items():
            page.evaluate(seek, t * 1000)
            page.screenshot(path=str(out / f"flow-{name}.png"))
        overlap = []
        for f in range(270, 300):  # 9.0–10.0초, 프레임 단위
            page.evaluate(seek, f * 1000 / 30)
            o = page.evaluate(OVERLAP)
            if o["countdown"] > 0.02 and o["answer"] > 0.02:
                overlap.append({"t": round(f / 30, 3), **o})
        report["flow"]["countdown_answer_overlap_frames"] = overlap
        # 결정성·비용은 실제 출력 배율(1.0)로 잰다
        page = browser.new_page(viewport={"width": 1080, "height": 1920})
        page.goto(flow_html.as_uri())
        page.evaluate("document.fonts.ready")
        # 결정성: 같은 시각을 두 번 찍어 바이트 비교
        page.evaluate(seek, 9_700)
        a = page.screenshot()
        page.evaluate(seek, 3_000)
        page.evaluate(seek, 9_700)
        b = page.screenshot()
        report["flow"]["deterministic_same_time"] = a == b
        # 캡처 비용: 15초 루프 450프레임
        start = time.perf_counter()
        for i in range(450):
            page.evaluate(seek, i * 1000 / 30)
            page.screenshot(type="png")
        report["flow"]["capture_450_frames_sec"] = round(time.perf_counter() - start, 1)
        browser.close()
    from PIL import Image

    images.mkdir(parents=True, exist_ok=True)
    for name in conf["selected"]:
        Image.open(out / f"{name}.png").convert("RGB").save(images / f"{name}.jpg", quality=82)
    (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    for k, v in report["cases"].items():
        print(k, {r: x["lines"] for r, x in v["measure"].items()}, *v["issues"], sep="\n  " if v["issues"] else " ")
    print(report["flow"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
