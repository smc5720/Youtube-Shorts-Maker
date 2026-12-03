"""2단계 이후 시안(장면 컴포넌트 VScene·HScene + 키프레임 보드)을 실제 렌더로 검사한다 (#115).

render.py가 1·2단계의 장면 하나를 재는 것과 달리, 이 스크립트는 시안에 있는 것을 전부 돈다.

1. 보드: 키프레임 보드마다 시안이 `<dc-import>`에 준 속성 그대로 컴포넌트를 렌더하고, 보이는
   글자마다 잉크 상자·줄 수를 재서 안전 영역 이탈과 글자끼리의 겹침을 찾는다.
2. 상한: 현행 상한을 꽉 채운 합성 문장으로 모든 장면을 같은 검사에 넣는다.
3. 단계 추정: 컴포넌트는 글자 크기 단계를 자체 글자 폭 추정식(`lineCount`)으로 고른다. 어절
   1–7자 합성 문장으로 "추정 줄 수"와 "Chromium이 실제로 그린 줄 수"를 비교하고, 단계의 최대
   줄 수를 넘는 경우를 센다. #135 렌더러와 입력 단계 줄 수 검사가 이 추정식에 기대므로 가장
   중요한 검사다.
4. 루프 애니메이션: 같은 시각 두 번 → 바이트 비교, 몇 시각 캡처.

    .venv/Scripts/python docs/design/v2/video/compare/audit.py [aurora-step3]
"""

from __future__ import annotations

import json
import random
import re
import sys
import tempfile
from pathlib import Path

from playwright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parent))
from render import CHROMIUM_ARGS, ENGINE, HERE, MAX_A, MAX_E, MAX_Q, font_faces, split  # noqa: E402

CANVAS = {
    "VScene": dict(w=1080, h=1920, safe=dict(x0=160, x1=920, y0=260, y1=1500)),  # 브리프 6.1 (v2)
    "HScene": dict(w=1920, h=1080, safe=dict(x0=200, x1=1720, y0=80, y1=960)),  # 브리프 6.2
}
# 표(tables.md 3장)의 마지막 단계 최대 줄 수
MAX_LINES = {
    "VScene": dict(question=4, answer=3, explanation=3, hook=4, cta=3),
    "HScene": dict(question=3, answer=2, explanation=2, hook=2, cta=2),
}
# 현행 config.quiz.*_max_len
LIMITS = dict(question=45, answer=20, explanation=60, hook=36, cta=24, choice=14)

MAX_HOOK = "이 열 문제를 전부 맞히면 상식 상위 일 퍼센트라고 봐도 될까요"  # 36자를 넘지 않게 아래에서 자른다
MAX_CTA = "몇 문제나 맞혔는지 댓글로 꼭 남겨 주세요!"
MAX_CHOICES = "훈민정음 해례본 초판|용비어천가 목판 인쇄본|월인천강지곡 상권 판|석보상절 언해 활자본"

MEASURE_ALL = r"""
(props) => {
  const vis = (el) => { let o = 1; for (let e = el; e && e !== document.body; e = e.parentElement) {
    const s = getComputedStyle(e); if (s.display === 'none' || s.visibility === 'hidden') return 0; o *= parseFloat(s.opacity); } return o; };
  const roleOf = (txt) => { for (const k of ['question', 'answer', 'explanation', 'hook', 'cta', 'punch', 'tail'])
    if (props[k] && txt === String(props[k]).trim()) return k;
    if (props.choices && String(props.choices).split('|').map(s => s.trim()).includes(txt)) return 'choice';
    return null; };
  const out = [];
  for (const el of document.querySelectorAll('#root *')) {
    if (el.closest('[aria-hidden="true"]')) continue;
    const own = Array.from(el.childNodes).some(n => n.nodeType === 3 && n.data.trim());
    if (!own || el.parentElement.closest('[data-measured]')) continue;
    el.setAttribute('data-measured', '');
    const o = vis(el); if (o < 0.05) continue;
    const range = document.createRange(); range.selectNodeContents(el);
    const rects = Array.from(range.getClientRects()).filter(r => r.width > 0.5 && r.height > 0.5);
    if (!rects.length) continue;
    const tops = []; for (const r of rects) if (!tops.some(t => Math.abs(t - r.top) < 4)) tops.push(r.top);
    const ink = rects.reduce((a, r) => ({ x0: Math.min(a.x0, r.left), y0: Math.min(a.y0, r.top), x1: Math.max(a.x1, r.right), y1: Math.max(a.y1, r.bottom) }),
      { x0: 1e9, y0: 1e9, x1: -1e9, y1: -1e9 });
    for (const k in ink) ink[k] = Math.round(ink[k]);
    const txt = el.textContent.trim();
    out.push({ text: txt.slice(0, 24), role: roleOf(txt), lines: tops.length, size: parseFloat(getComputedStyle(el).fontSize),
               ink, clipped: el.scrollWidth > el.clientWidth + 1 && getComputedStyle(el).overflow !== 'visible' });
  }
  return out;
}
"""

TIER_N = 1000  # 단계 요소 하나당 합성 문장 수
EXPL_N = 2000  # 해설
EXPL_MARGINS = (1.0, 0.99, 0.98)  # 해설 줄 수 검사 폭 (video-spec 8.1)

PRELOAD = "Promise.all(['500', '700', '800'].map(w => document.fonts.load(w + ' 40px Pretendard'))).then(() => true)"

# 컴포넌트가 고른 단계와 추정 줄 수 (컴포넌트 스크립트의 전역 함수를 그대로 부른다)
PREDICT = r"""
([s, key, width, ls]) => { const tiers = G[key]; const t = pick(tiers, s, G[width], ls);
  return { size: t[0], maxLines: t[2], predicted: lineCount(s, t[0], G[width], ls) }; }
"""


def component_page(path: Path) -> str:
    helmet, body, script = split(path.read_text(encoding="utf-8"))
    return (
        '<!doctype html><html lang="ko"><head><meta charset="utf-8"><style>'
        + font_faces() + helmet + "</style></head><body>"
        + f'<template id="tpl">{body}</template><div id="root"></div>'
        + f"<script>{ENGINE}\n{script}\n</script></body></html>"
    )


def boards(design: Path) -> list[tuple[str, str, dict]]:
    """키프레임 보드 → (보드 이름, 컴포넌트, 속성)."""
    out = []
    for f in sorted(design.glob("*.dc.html")):
        m = re.search(r"<dc-import ([^>]*)>", f.read_text(encoding="utf-8"))
        if not m:
            continue
        attrs = dict(re.findall(r'([\w-]+)="([^"]*)"', m.group(1)))
        comp = attrs.pop("name")
        attrs.pop("hint-size", None)
        out.append((f.name.removesuffix(".dc.html"), comp, attrs))
    return out


def check(items: list[dict], comp: str, props: dict) -> list[str]:
    safe, issues = CANVAS[comp]["safe"], []
    for it in items:
        i = it["ink"]
        if i["x0"] < safe["x0"] or i["x1"] > safe["x1"] or i["y0"] < safe["y0"] or i["y1"] > safe["y1"]:
            issues.append(f"안전 영역 밖: '{it['text']}' {i}")
        lim = MAX_LINES[comp].get(it["role"] or "")
        if lim and it["lines"] > lim:
            issues.append(f"{it['role']} {it['lines']}줄 > 최대 {lim}줄: '{it['text']}'")
        if it["clipped"]:
            issues.append(f"잘림: '{it['text']}'")
    for a in range(len(items)):
        for b in range(a + 1, len(items)):
            p, q = items[a]["ink"], items[b]["ink"]
            ox, oy = min(p["x1"], q["x1"]) - max(p["x0"], q["x0"]), min(p["y1"], q["y1"]) - max(p["y0"], q["y0"])
            if ox > 2 and oy > 2:
                issues.append(f"겹침: '{items[a]['text']}' × '{items[b]['text']}' ({ox}×{oy}px)")
    return issues


def synth(rng: random.Random, pool: list[str], n: int) -> str:
    """어절 1–7자, 공백 포함 정확히 n자 (마지막 어절로 맞춘다)."""
    words, length = [], 0
    while True:
        k = rng.randint(1, 7)
        room = n - length - (1 if words else 0)
        if room <= 0:
            break
        k = min(k, room)
        words.append("".join(rng.choice(pool) for _ in range(k)))
        length += k + (1 if len(words) > 1 else 0)
    return " ".join(words)


def main() -> int:
    name = sys.argv[1] if len(sys.argv) > 1 else "aurora-step3"
    design = HERE.parent / "claude-design" / name
    out = HERE / "out" / name
    images = HERE / "images" / name
    out.mkdir(parents=True, exist_ok=True)
    images.mkdir(parents=True, exist_ok=True)
    report: dict = {"boards": {}, "limits": {}, "tiers": {}, "flows": {}}

    samples = (HERE.parents[1] / "brief-samples.yaml").read_text(encoding="utf-8")
    pool = sorted({c for c in samples if "가" <= c <= "힣"})
    rng = random.Random(115)

    with tempfile.TemporaryDirectory() as tmp, sync_playwright() as pw:
        browser = pw.chromium.launch(args=CHROMIUM_ARGS)
        pages = {}
        for comp, c in CANVAS.items():
            html = Path(tmp) / f"{comp}.html"
            html.write_text(component_page(design / f"{comp}.dc.html"), encoding="utf-8")
            page = browser.new_page(viewport={"width": c["w"], "height": c["h"]}, device_scale_factor=0.5)
            page.goto(html.as_uri())
            # 폰트는 처음 쓰일 때 로드된다 — 미리 불러 두지 않으면 첫 보드를 대체 폰트로 잰다
            page.evaluate(PRELOAD)
            pages[comp] = page

        def render(comp: str, props: dict) -> list[dict]:
            page = pages[comp]
            page.evaluate("p => renderScene(p)", dict(props, guides="false"))
            page.evaluate("document.fonts.ready.then(() => true)")
            return page.evaluate(MEASURE_ALL, props)

        # 1. 보드
        for board, comp, props in boards(design):
            if comp not in CANVAS:
                continue
            items = render(comp, props)
            report["boards"][board] = {"items": items, "issues": check(items, comp, props)}
            pages[comp].evaluate("p => renderScene(p)", dict(props, guides="true"))
            pages[comp].screenshot(path=str(out / f"{board}.png"))

        # 2. 상한
        hook, cta = MAX_HOOK[: LIMITS["hook"]].strip(), MAX_CTA[: LIMITS["cta"]].strip()
        base = dict(question=MAX_Q, answer=MAX_A, explanation=MAX_E, hook=hook, cta=cta, n="30", m="30")
        for comp in CANVAS:
            for scene in ("hook", "question", "countdown", "answer", "cta"):
                for kind, extra in (("open", {}), ("choice4", dict(choices=MAX_CHOICES, answer=MAX_CHOICES.split("|")[2]))):
                    if kind == "choice4" and scene in ("hook", "cta"):
                        continue
                    props = dict(base, scene=scene, **extra)
                    if comp == "VScene":
                        props.update(n="5", m="5")
                    items = render(comp, props)
                    key = f"{comp}/{kind}/{scene}"
                    report["limits"][key] = {"items": items, "issues": check(items, comp, props)}
                    pages[comp].evaluate("p => renderScene(p)", dict(props, guides="true"))
                    pages[comp].screenshot(path=str(out / f"max-{comp}-{kind}-{scene}.png"))

        # 3. 단계 추정 vs 실제 줄 수
        cases = [  # (요소, 장면, 단계 키, 폭 키, 자간)
            ("question", "countdown", "qTiers", "qInner", -0.02),
            ("answer", "answer", "aTiers", "qInner", -0.03),
            ("hook", "hook", "hookTiers", "hookW", -0.02),
            ("cta", "cta", "ctaTiers", "hookW", -0.02),
            ("explanation", "answer", None, None, None),  # 단계 없음 — 검사 폭 여유별로 본다
        ]
        expl = dict(VScene=(36, 672), HScene=(34, 1120))  # 해설 글자 크기·폭
        for comp in CANVAS:
            for role, scene, tiers, width, ls in cases:
                stats = {"n": 0, "mismatch": 0, "over_max": 0, "examples": []}
                margins = {m: {"missed": 0, "rejected": 0} for m in EXPL_MARGINS}
                for _ in range(EXPL_N if role == "explanation" else TIER_N):
                    s = synth(rng, pool, LIMITS[role])
                    pred = (pages[comp].evaluate(PREDICT, [s, tiers, width, ls]) if tiers
                            else {"maxLines": MAX_LINES[comp][role], "predicted": None})
                    props = dict(base, scene=scene, **{role: s})
                    if role == "answer":
                        props["choices"] = ""
                    items = [i for i in render(comp, props) if i["role"] == role]
                    actual = items[0]["lines"] if items else None
                    stats["n"] += 1
                    if role == "explanation" and actual is not None:
                        size, w = expl[comp]
                        for m in EXPL_MARGINS:
                            est = pages[comp].evaluate("([s,sz,w]) => lineCount(s, sz, w, -0.01)", [s, size, w * m])
                            over = est > MAX_LINES[comp][role]
                            margins[m]["rejected"] += over
                            margins[m]["missed"] += actual > MAX_LINES[comp][role] and not over
                    if tiers and actual != pred["predicted"]:
                        stats["mismatch"] += 1
                    if actual is not None and actual > pred["maxLines"]:
                        stats["over_max"] += 1
                        if len(stats["examples"]) < 3:
                            stats["examples"].append({"text": s, **pred, "actual": actual})
                if role == "explanation":
                    stats["margins"] = {f"{m:.2f}": v for m, v in margins.items()}
                report["tiers"][f"{comp}/{role}"] = stats

        # 4. 루프 애니메이션
        seek = ("t => { for (const a of document.getAnimations()) { a.pause(); a.currentTime = t; }"
                " return new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r))); }")
        for flow in sorted(design.glob("*Flow.dc.html")):
            helmet, body, _ = split(flow.read_text(encoding="utf-8"))
            html = Path(tmp) / flow.name.replace(".dc.html", ".html")
            html.write_text('<!doctype html><html lang="ko"><head><meta charset="utf-8"><style>'
                            + font_faces() + helmet + f"</style></head><body>{body}</body></html>", encoding="utf-8")
            w, h = (1920, 1080) if flow.name.startswith("H-") else (1080, 1920)
            page = browser.new_page(viewport={"width": w, "height": h})
            page.goto(html.as_uri())
            page.evaluate(PRELOAD)
            dur = page.evaluate("Math.max(...document.getAnimations().map(a => a.effect.getComputedTiming().duration))")
            shots = []
            for t in (dur * 0.3, dur * 0.7):
                page.evaluate(seek, t)
                a = page.screenshot()
                page.evaluate(seek, 0)
                page.evaluate(seek, dur - 1)
                page.evaluate(seek, t)
                shots.append(a == page.screenshot())
            stem = flow.name.removesuffix(".dc.html")
            small = browser.new_page(viewport={"width": w, "height": h}, device_scale_factor=0.5)
            small.goto(html.as_uri())
            small.evaluate(PRELOAD)
            for k in range(1, 8):
                small.evaluate(seek, dur * k / 8)
                small.screenshot(path=str(out / f"{stem}-{k}of8.png"))
            report["flows"][stem] = {"duration_ms": dur, "deterministic": all(shots)}
        browser.close()

    (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    for sec in ("boards", "limits"):
        bad = {k: v["issues"] for k, v in report[sec].items() if v["issues"]}
        print(f"[{sec}] {len(report[sec])}개 중 문제 {len(bad)}개")
        for k, v in bad.items():
            print(" ", k, *v, sep="\n    ")
    print("[tiers]")
    for k, v in report["tiers"].items():
        print(" ", k, {x: v[x] for x in ("n", "mismatch", "over_max", "margins") if x in v}, *v["examples"], sep="\n    " if v["examples"] else " ")
    print("[flows]", report["flows"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
