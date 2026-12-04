"""앱 디자인 v2 시안(.dc.html)을 Chromium으로 실제 렌더해 대조한다 (#197).

시안을 손으로 다시 짜지 않는다. 시안 파일의 마크업과 `renderVals()`를 그대로 실행하고,
Design Component 런타임이 하던 일(`{{hole}}` 치환, `<sc-if>`, `<sc-for>`, `<dc-import>`)만 아래의
작은 템플릿 엔진이 대신한다(선례: `docs/design/v2/video/compare/render.py`). 화면 파일(S01~S25)은
`App`에 속성만 주는 파일이라 그 속성을 그대로 읽어 `App`을 그린다. 이벤트는 걸지 않는다 — 정지 화면이다.
폰트는 시안의 업로드 URL 대신 번들 `assets/fonts/`를 쓴다.

    .venv/Scripts/python docs/design/v2/app/compare/render.py

결과: `compare/out/`에 화면마다 PNG와 `report.json`(커밋하지 않는다), 문서가 가리키는 것만
`compare/images/`에 JPEG.

report.json이 재는 것 (영상 장면 썸네일 `Scene` 안은 재지 않는다 — 앱은 실제 프레임을 보여 준다):
- `clipped`: 글자가 칸을 넘어 잘린 요소. `ellipsis`는 말줄임표로 줄인 것(의도된 줄임)이고, false는 글자가
  상자 밖으로 나가 바깥 칸에서 그냥 잘린 것이다. 텍스트 전체와 보이는 폭을 적는다.
- `outside`: 창(뷰포트) 밖으로 나간 요소.
- `overlaps`: 서로 겹친 글자 요소 쌍(같은 겹침 층 안에서만 — 대화상자·서랍·작업 패널처럼 z-index를 가진
  절대 위치 층이 화면을 덮는 것은 뺀다).
- `textarea_hidden`: 입력칸 안에서 스크롤해야 보이는 글자가 있는 칸.
- `scrolls`: 내용이 넘쳐 스크롤되는 영역(정보).
"""

from __future__ import annotations

import json
import re
import sys
import tempfile
from pathlib import Path

from playwright.sync_api import sync_playwright

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
DESIGN = HERE.parent / "claude-design" / "step1"
FONTS = {
    "500": ROOT / "assets/fonts/Pretendard-Medium.otf",
    "700": ROOT / "assets/fonts/Pretendard-Bold.otf",
    "800": ROOT / "assets/fonts/Pretendard-ExtraBold.otf",
}
# 문서가 가리키는 화면(스펙에 그림으로 넣는 것)
SELECTED = [
    "S04-editor-quiz", "S05-editor-errors", "S08-editor-choices-max", "S09-editor-long30",
    "S12-editor-upload", "S17-preview-long92", "S18-preview-lightbox", "S19-job-running", "S21-result-all7",
    "S23-job-failed", "S25-editor-1280",
]
# 결정성 스위치(#108 4장)
CHROMIUM_ARGS = [
    "--run-all-compositor-stages-before-draw", "--disable-threaded-animation",
    "--disable-threaded-scrolling", "--disable-checker-imaging",
    "--disable-new-content-rendering-timeout", "--disable-gpu",
]

ENGINE = r"""
class DCLogic { constructor(props) { this.props = props; this.state = {}; } setState() {} forceUpdate() {} }
const REGISTRY = {};
const HOLE = /\{\{\s*([\w.$]+)\s*\}\}/g;
const WHOLE = /^\s*\{\{\s*([\w.$]+)\s*\}\}\s*$/;
const BOOL = new Set(['disabled', 'checked']);
function lookup(vals, path) {
  if (path === 'true') return true; if (path === 'false') return false;
  if (/^-?\d+(\.\d+)?$/.test(path)) return Number(path);
  return path.split('.').reduce((o, k) => (o == null ? undefined : o[k]), vals);
}
const fill = (s, vals) => s.replace(HOLE, (_, p) => { const v = lookup(vals, p); return v == null ? '' : String(v); });
const camel = (s) => s.replace(/-([a-z])/g, (_, c) => c.toUpperCase());
function mount(name, props) {
  const C = REGISTRY[name];
  const el = document.createElement('div');
  el.dataset.dc = name;
  el.style.display = 'contents';
  el.innerHTML = C.tpl;
  expand(el, new C.cls(props).renderVals());
  return el;
}
function expand(node, vals) {
  for (const el of Array.from(node.children)) {
    const tag = el.tagName.toLowerCase();
    if (tag === 'sc-if') {
      const m = WHOLE.exec(el.getAttribute('value'));
      if (lookup(vals, m[1])) { expand(el, vals); el.replaceWith(...el.childNodes); } else el.remove();
    } else if (tag === 'sc-for') {
      const m = WHOLE.exec(el.getAttribute('list'));
      const as = el.getAttribute('as'), tpl = el.innerHTML, frag = document.createDocumentFragment();
      (lookup(vals, m[1]) || []).forEach((item, i) => {
        const box = document.createElement('div');
        box.innerHTML = tpl;
        expand(box, Object.assign({}, vals, { [as]: item, $index: i }));
        frag.append(...box.childNodes);
      });
      el.replaceWith(frag);
    } else if (tag === 'dc-import') {
      const props = {};
      for (const a of Array.from(el.attributes)) {
        if (a.name === 'name' || a.name.startsWith('hint-')) continue;
        const w = WHOLE.exec(a.value);
        props[camel(a.name)] = w ? lookup(vals, w[1]) : fill(a.value, vals);
      }
      el.replaceWith(mount(el.getAttribute('name'), props));
    } else {
      for (const a of Array.from(el.attributes)) {
        if (/^on[a-z]+$/i.test(a.name)) { el.removeAttribute(a.name); continue; }
        if (!a.value.includes('{{')) continue;
        const w = WHOLE.exec(a.value);
        if (w && BOOL.has(a.name)) { if (lookup(vals, w[1])) el.setAttribute(a.name, ''); else el.removeAttribute(a.name); continue; }
        el.setAttribute(a.name, fill(a.value, vals));
      }
      for (const t of Array.from(el.childNodes)) if (t.nodeType === 3 && t.data.includes('{{')) t.data = fill(t.data, vals);
      if (tag === 'textarea' && el.hasAttribute('value')) { el.value = el.getAttribute('value'); el.removeAttribute('value'); }
      if (tag === 'input' && el.hasAttribute('value')) el.value = el.getAttribute('value');
      if (el.hasAttribute('checked')) el.checked = true;
      expand(el, vals);
    }
  }
}
window.renderScreen = (props) => {
  const root = document.getElementById('root');
  root.replaceChildren(mount('App', props));
};
"""

MEASURE = r"""
() => {
  const W = innerWidth, H = innerHeight;
  const inScene = (el) => !!el.closest('[data-dc="Scene"]');
  const visible = (el) => { const r = el.getBoundingClientRect(); const cs = getComputedStyle(el);
    return r.width > 0 && r.height > 0 && cs.visibility !== 'hidden' && cs.display !== 'none'; };
  const ownText = (el) => Array.from(el.childNodes).filter(n => n.nodeType === 3).map(n => n.data).join('').trim();
  const txt = (el) => (el.innerText || el.value || '').replace(/\s+/g, ' ').trim().slice(0, 120);
  const box = (r) => [Math.round(r.left), Math.round(r.top), Math.round(r.right), Math.round(r.bottom)];
  const all = Array.from(document.querySelectorAll('#root *')).filter(el => !inScene(el) && visible(el));
  const clipped = [], outside = [], textarea_hidden = [], scrolls = [];
  for (const el of all) {
    const cs = getComputedStyle(el);
    const clips = cs.overflowX !== 'visible' || cs.textOverflow === 'ellipsis';
    if (clips && el.scrollWidth > el.clientWidth + 1 && ownText(el) && !el.classList.contains('sc'))
      clipped.push({ text: txt(el), ellipsis: cs.textOverflow === 'ellipsis', shown: el.clientWidth, needs: el.scrollWidth, box: box(el.getBoundingClientRect()) });
    else if (ownText(el)) {
      // 자기 상자는 맞는데 글자가 상자 밖으로 나가 바깥 칸에서 잘리는 경우(nowrap 버튼 등)
      const range = document.createRange(); range.selectNodeContents(el);
      const rs = Array.from(range.getClientRects()).filter(r => r.width > 0);
      const right = Math.max(...rs.map(r => r.right));
      let clip = el.parentElement;
      while (clip && getComputedStyle(clip).overflowX === 'visible') clip = clip.parentElement;
      const limit = clip ? clip.getBoundingClientRect().right - (clip.offsetWidth - clip.clientWidth - clip.clientLeft) : W;
      if (rs.length && right > Math.min(limit, W) + 1)
        clipped.push({ text: txt(el), ellipsis: false, shown: Math.round(Math.min(limit, W) - rs[0].left), needs: Math.round(right - rs[0].left), box: box(el.getBoundingClientRect()) });
    }
    if (el.tagName === 'TEXTAREA' && el.scrollHeight > el.clientHeight + 1)
      textarea_hidden.push({ id: el.id, text: el.value, rows: el.rows, shown: el.clientHeight, needs: el.scrollHeight });
    if (el.classList.contains('sc') && el.scrollHeight > el.clientHeight + 1)
      scrolls.push({ box: box(el.getBoundingClientRect()), shown: el.clientHeight, content: el.scrollHeight });
    const r = el.getBoundingClientRect();
    if (ownText(el) && (r.right > W + 0.5 || r.bottom > H + 0.5 || r.left < -0.5)) {
      // 스크롤 영역 안에서 아래로 넘친 것은 스크롤로 보인다 — 창 밖이 아니다
      const sc = el.closest('.sc');
      const scr = sc && sc.getBoundingClientRect();
      if (!(sc && r.right <= scr.right + 0.5 && r.left >= scr.left - 0.5)) outside.push({ text: txt(el), box: box(r) });
    }
  }
  // 겹침: 글자를 가진 잎 요소끼리. 위에 덮이는 층(대화상자·서랍·토스트·작업 패널)은 층별로 따로 본다
  const layerOf = (el) => { for (let e = el; e; e = e.parentElement) { const cs = getComputedStyle(e);
    if ((cs.position === 'absolute' || cs.position === 'fixed') && cs.zIndex !== 'auto') return e; } return document.body; };
  const leaves = all.filter(el => ownText(el) || ['INPUT', 'TEXTAREA', 'BUTTON'].includes(el.tagName));
  const overlaps = [];
  for (let i = 0; i < leaves.length; i++) for (let j = i + 1; j < leaves.length; j++) {
    const a = leaves[i], b = leaves[j];
    if (a.contains(b) || b.contains(a) || layerOf(a) !== layerOf(b)) continue;
    const ra = a.getBoundingClientRect(), rb = b.getBoundingClientRect();
    const ix = Math.min(ra.right, rb.right) - Math.max(ra.left, rb.left), iy = Math.min(ra.bottom, rb.bottom) - Math.max(ra.top, rb.top);
    if (ix > 1 && iy > 1) {
      // 스크롤 영역 밖으로 잘려 안 보이는 부분끼리의 겹침은 뺀다
      const sa = a.closest('.sc'), sb = b.closest('.sc');
      const cut = (el, s) => { if (!s) return false; const r = el.getBoundingClientRect(), q = s.getBoundingClientRect(); return r.bottom <= q.top || r.top >= q.bottom; };
      if (cut(a, sa) || cut(b, sb)) continue;
      overlaps.push({ a: txt(a), b: txt(b), boxA: box(ra), boxB: box(rb) });
    }
  }
  return { viewport: [W, H], clipped, outside, overlaps, textarea_hidden, scrolls };
}
"""


def font_faces() -> str:
    return "".join(
        f'@font-face{{font-family:"Pretendard";font-weight:{w};src:url("{p.as_uri()}") format("opentype")}}'
        for w, p in FONTS.items()
    )


def split(dc: str) -> tuple[str, str, str]:
    """시안 파일 → (helmet 스타일, x-dc 본문 마크업, 스크립트)."""
    helmet = re.search(r"<helmet>\s*<style>(.*?)</style>\s*</helmet>", dc, re.S).group(1)
    helmet = re.sub(r"@font-face\{[^}]*\}", "", helmet)
    body = re.search(r"</helmet>(.*)</x-dc>", dc, re.S).group(1)
    script = re.search(r"<script type=\"text/x-dc\"[^>]*>(.*?)</script>", dc, re.S).group(1)
    return helmet, body, script


def page_html() -> str:
    styles, templates, scripts = [], [], []
    for name in ("App", "Scene"):
        helmet, body, script = split((DESIGN / f"{name}.dc.html").read_text(encoding="utf-8"))
        styles.append(helmet)
        templates.append(f'<template id="tpl-{name}">{body}</template>')
        # 파일마다 같은 이름(cw, tw, Component)을 쓰므로 함수 범위로 가른다
        scripts.append(
            f"REGISTRY[{name!r}] = {{ tpl: document.getElementById('tpl-{name}').innerHTML,"
            f" cls: (function () {{ {script}\n return Component; }})() }};"
        )
    return (
        '<!doctype html><html lang="ko"><head><meta charset="utf-8"><style>'
        + font_faces() + "".join(styles) + "</style></head><body>"
        + "".join(templates) + '<div id="root"></div>'
        + f"<script>{ENGINE}\n" + "\n".join(scripts) + "</script></body></html>"
    )


def screens() -> dict[str, dict]:
    """화면 파일마다 App에 주는 속성과 창 크기."""
    out = {}
    for path in sorted(DESIGN.glob("S[0-9]*.dc.html")) + [DESIGN / "P-Prototype.dc.html"]:
        tag = re.search(r"<dc-import name=\"App\"([^>]*)>", path.read_text(encoding="utf-8")).group(1)
        props = {k: v for k, v in re.findall(r'([\w-]+)="([^"]*)"', tag) if k != "hint-size"}
        out[path.name.removesuffix(".dc.html")] = props
    return out


def main() -> int:
    out = HERE / "out"
    images = HERE / "images"
    out.mkdir(parents=True, exist_ok=True)
    report = {}
    with tempfile.TemporaryDirectory() as tmp, sync_playwright() as pw:
        html = Path(tmp) / "app.html"
        html.write_text(page_html(), encoding="utf-8")
        browser = pw.chromium.launch(args=CHROMIUM_ARGS)
        for name, props in screens().items():
            w, h = int(props.get("w", 1440)), int(props.get("h", 900))
            page = browser.new_page(viewport={"width": w, "height": h})
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(html.as_uri())
            page.evaluate("p => renderScreen(p)", props)
            page.evaluate("document.fonts.ready")
            # 애니메이션(스피너·스켈레톤)을 멈춰 같은 그림을 찍는다
            page.evaluate("() => { for (const a of document.getAnimations()) { a.pause(); a.currentTime = 0; } }")
            m = page.evaluate(MEASURE)
            m["props"] = props
            m["page_errors"] = errors
            report[name] = m
            page.screenshot(path=str(out / f"{name}.png"))
            page.close()
        browser.close()
    from PIL import Image

    images.mkdir(parents=True, exist_ok=True)
    for name in SELECTED:
        Image.open(out / f"{name}.png").convert("RGB").save(images / f"{name}.jpg", quality=82)
    (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    for name, m in report.items():
        counts = {k: len(m[k]) for k in ("clipped", "outside", "overlaps", "textarea_hidden", "scrolls")}
        print(name, counts, *m["page_errors"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
