// 검증용 최소 장면 (#174). v2 장면은 #175(세로)·#176(가로)가 이 자리를 갈아 끼운다.
//
// 그림은 최소지만 **결정성이 깨지던 요소는 일부러 넣었다** — 큰 `radial-gradient`(정답 글로우가
// 흔들린 원인, 영상 스펙 v2 5장), transform·opacity 진입 애니메이션(컴포지터 스레드가 흔든 구간,
// #108 4장), 번들 폰트 세 웨이트. 평평한 배경만 그리면 결정성 테스트가 아무것도 지키지 않는다.
//
// 계약: `drawScenes(stage, payload)`가 레이어 목록 `[{ node, from, to }]`을 돌려준다. `from`·`to`는
// 프레임이고 Python의 `align()` 값(`payload.scenes[i].start`·`frames`)에서 그대로 온다.

(function () {
  "use strict";

  function el(tag, className, parent, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    parent.appendChild(node);
    return node;
  }

  window.drawScenes = function (stage, payload) {
    return payload.scenes.map((scene) => {
      const layer = el("div", "layer", stage);
      el("div", "glow", layer);
      const card = el("div", "card", layer);
      el("div", "role", card, scene.role);
      el("div", "index", card, String(scene.index + 1).padStart(2, "0"));
      el("div", "detail", card, scene.question_id == null ? "—" : `문제 ${scene.question_id}`);
      return { node: layer, from: scene.start, to: scene.start + scene.frames };
    });
  };
})();
