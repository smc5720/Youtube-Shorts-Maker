// 보이는 글자 요소마다 잉크 상자·줄 수·글자 크기를 잰다 (#175). 시안 보드(`tools/v2_board_geometry.py`)와
// v2 장면(`tests/test_v2_vertical.py`)을 **같은 함수로** 잰다 — 재는 방법이 다르면 대조가 무의미하다.
// 방법은 `docs/design/v2/video/compare/audit.py`의 MEASURE_ALL과 같다(줄 수 = 줄 상자의 서로 다른
// top 수, 잉크 = Range 상자의 합). DOM을 고치지 않는다 — 같은 페이지를 여러 시각에서 다시 잰다.
(root) => {
  const scope = document.querySelector(root);
  const own = (e) => Array.from(e.childNodes).some((n) => n.nodeType === 3 && n.data.trim());
  const opacity = (e) => {
    let o = 1;
    for (let x = e; x && x !== document.body; x = x.parentElement) {
      const s = getComputedStyle(x);
      if (s.display === "none" || s.visibility === "hidden") return 0;
      o *= parseFloat(s.opacity);
    }
    return o;
  };
  const out = [];
  for (const e of scope.querySelectorAll("*")) {
    if (e.closest('[aria-hidden="true"]') || !own(e)) continue;
    let nested = false;
    for (let x = e.parentElement; x && x !== scope; x = x.parentElement) if (own(x)) nested = true;
    if (nested || opacity(e) < 0.05) continue;
    const range = document.createRange();
    range.selectNodeContents(e);
    const rects = Array.from(range.getClientRects()).filter((r) => r.width > 0.5 && r.height > 0.5);
    if (!rects.length) continue;
    const tops = [];
    for (const r of rects) if (!tops.some((t) => Math.abs(t - r.top) < 4)) tops.push(r.top);
    const round = (v) => Math.round(v * 10) / 10;
    out.push({
      text: e.textContent.trim(),
      lines: tops.length,
      size: parseFloat(getComputedStyle(e).fontSize),
      ink: {
        x0: round(Math.min(...rects.map((r) => r.left))),
        y0: round(Math.min(...rects.map((r) => r.top))),
        x1: round(Math.max(...rects.map((r) => r.right))),
        y1: round(Math.max(...rects.map((r) => r.bottom))),
      },
    });
  }
  return out;
}
