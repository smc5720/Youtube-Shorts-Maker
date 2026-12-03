// 스파이크 #108 테스트 장면 — DOM 조립과 프레임 시킹.
//
// 애니메이션은 전부 index.html의 CSS @keyframes다. 이 파일은 (1) 타임라인대로 장면 레이어를
// 만들고 각 요소의 animation-delay를 장면 시작 시각으로 맞추고, (2) 렌더러가 부르는
// `seekFrame(n)`에서 문서의 모든 애니메이션을 멈춘 뒤 currentTime을 n/fps로 고정한다.
// 그래서 같은 n은 머신 부하와 무관하게 같은 그림이다 — 실시간 녹화가 아니다.
//
// 앱 미리보기는 같은 DOM을 시킹 없이 그대로 재생하면 된다(document timeline이 실제 시간을 따른다).

(function () {
  "use strict";

  let FPS = 30;
  let layers = [];
  let markers = [];

  function el(tag, cls, parent, text) {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined) node.textContent = text;
    parent.appendChild(node);
    return node;
  }

  function delay(node, seconds) {
    // 여러 애니메이션이 걸린 요소(.answer)는 그 수만큼 지연 값을 준다.
    const count = getComputedStyle(node).animationName.split(",").length;
    node.style.animationDelay = Array(count).fill(`${seconds}s`).join(", ");
  }

  function build(timeline, options) {
    const { spec, scenes } = timeline;
    FPS = spec.fps;
    const stage = document.getElementById("stage");
    stage.textContent = "";
    layers = [];
    markers = [];
    const transitionFrames = Math.round(spec.transition * FPS);

    scenes.forEach((scene, i) => {
      const start = scene.start / FPS;
      const layer = el("div", "layer", stage);
      layer.style.zIndex = String(i + 1);
      if (i > 0) {
        layer.classList.add("enter");
        delay(layer, start);
      }
      const quiz = spec.quiz[scene.q];

      if (scene.kind === "question") {
        const group = el("div", "q-group", layer);
        el("div", "label q-label", group, `Q${scene.q + 1}`);
        el("div", "card", group);
        quiz.lines.forEach((line, k) => {
          const node = el("div", "q-line", group, line);
          node.style.top = `${spec.question.cy[k] - spec.question.size / 2}px`;
        });
        delay(group, start);
      } else if (scene.kind === "countdown") {
        [3, 2, 1].forEach((n, k) => {
          const node = el("div", "count", layer, String(n));
          node.style.animation = `show 1s linear ${k === 2 ? "forwards" : "none"}`;
          node.style.animationDelay = `${start + k}s`;
        });
        const track = el("div", "track", layer);
        delay(el("div", "fill", track), start);
      } else {
        el("div", "label a-label", layer, spec.answer.label.text);
        delay(el("div", "answer", layer, quiz.answer), start);
      }

      if (options && options.marker) {
        // 검증용 마커는 레이어 밖(무대 최상단)에 둔다. 레이어 안에 두면 크로스페이드 첫
        // 프레임(불투명도 0)에 함께 사라져 경계가 한 프레임 늦은 것처럼 읽힌다.
        const level = 16 * i + 8;
        const marker = el("div", "marker", stage);
        marker.style.background = `rgb(${level},${level},${level})`;
        markers.push({ node: marker, from: scene.start, to: scene.start + scene.frames });
      }

      // 다음 장면의 크로스페이드가 끝날 때까지는 아래에 남아 있어야 한다.
      const end = scene.start + scene.frames + (i + 1 < scenes.length ? transitionFrames : 0);
      layers.push({ node: layer, from: scene.start, to: end });
    });
  }

  function nextPaint() {
    return new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve)));
  }

  window.initScene = async function (timeline, options) {
    build(timeline, options);
    await Promise.all([
      document.fonts.load('500 44px "Pretendard"'),
      document.fonts.load('700 76px "Pretendard"'),
      document.fonts.load('800 150px "Pretendard"'),
    ]);
    await document.fonts.ready;
    return document.getAnimations().length;
  };

  // n번째 프레임 상태로 고정한다. `paint`가 참이면 합성된 프레임이 나올 때까지 기다린다 —
  // 스크린샷 API가 스스로 합성을 기다리는 환경(Playwright)에서는 거짓으로 부른다.
  window.seekFrame = async function (n, paint) {
    const ms = (n / FPS) * 1000;
    for (const layer of layers.concat(markers)) {
      layer.node.style.visibility = n >= layer.from && n < layer.to ? "visible" : "hidden";
    }
    for (const animation of document.getAnimations()) {
      animation.pause();
      animation.currentTime = ms;
    }
    if (paint) await nextPaint();
    return n;
  };

  // 미리보기 — 시킹 없이 실제 시간으로 재생한다(같은 DOM, 같은 CSS).
  window.playPreview = function () {
    const started = performance.now();
    const total = layers.length ? layers[layers.length - 1].to : 0;
    function tick() {
      const n = Math.floor(((performance.now() - started) / 1000) * FPS);
      for (const layer of layers) {
        layer.node.style.visibility = n >= layer.from && n < layer.to ? "visible" : "hidden";
      }
      if (n < total) requestAnimationFrame(tick);
    }
    for (const animation of document.getAnimations()) {
      animation.currentTime = 0;
      animation.play();
    }
    requestAnimationFrame(tick);
  };
})();
