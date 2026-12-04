// 새 렌더러(#135)의 페이지 쪽 엔진 — 장면과 무관한 것만 여기 있다 (#174).
//
// - 타임라인은 Python(`video_renderer.align()`)이 계산해 넘긴다. 여기서 프레임 수를 다시 셈하지
//   않는다 — 경계를 소유하는 자리가 둘이 되면 장면 경계가 갈린다 (#108 2.2).
// - 그리기는 장면 스크립트가 맡는다(`window.drawScenes`). 엔진이 아는 것은 그 스크립트가 돌려준
//   레이어 목록 — DOM 노드와 보이는 프레임 구간 — 뿐이다.
// - 시각 고정은 Web Animations API다. 레이어 안의 애니메이션은 **레이어 시작이 0초**인 시각으로
//   고정되므로 장면 스크립트는 `animation-delay`를 장면 시작 시각으로 맞추지 않아도 된다.
//
// 결정성 요건(영상 스펙 v2 5장) 중 Chromium 실행 인자·첫 캡처 버리기는 Python 쪽(`html_renderer`)
// 이고, 여기에 있는 것은 폰트 미리 로드와 "시킹 → rAF 두 번"이다.

(function () {
  "use strict";

  let fps = 30;
  let tracks = []; // { node, from, to }  — 보이는 구간(프레임, 끝 미포함)
  let clocks = []; // { animation, origin } — origin은 이 애니메이션의 0초가 되는 프레임

  function nextPaint() {
    return new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve)));
  }

  async function loadFonts(fonts) {
    // **처음 쓰일 때까지 기다리지 않고 지금 로드한다.** `@font-face`는 쓰일 때 로드되어
    // `document.fonts.ready`가 이미 끝난 상태로 첫 장면을 대체 폰트로 그린다 (영상 스펙 v2 5장).
    const faces = fonts.map(
      (font) => new FontFace(font.family, `url("${font.url}")`, { weight: String(font.weight) })
    );
    await Promise.all(faces.map((face) => face.load()));
    faces.forEach((face) => document.fonts.add(face));
    await document.fonts.ready;
    return faces.length;
  }

  function markerFor(index, bits) {
    // 검증용 마커(#174 경계 테스트). 장면 인덱스를 좌상단 셀 `bits`개에 이진수로 그린다 —
    // 회색 단계(#108)는 16장면을 넘으면 값이 넘쳐 롱폼(최대 92장면)을 담지 못한다. 흰색/검은색
    // 두 값이라 H.264를 지나도 읽힌다.
    const node = document.createElement("div");
    node.className = "engine-marker";
    for (let bit = 0; bit < bits; bit += 1) {
      const cell = document.createElement("div");
      cell.style.background = (index >> bit) & 1 ? "#FFFFFF" : "#000000";
      node.appendChild(cell);
    }
    return node;
  }

  window.engine = {
    async init(payload) {
      fps = payload.fps;
      const stage = document.getElementById("stage");
      stage.textContent = "";
      stage.style.width = `${payload.width}px`;
      stage.style.height = `${payload.height}px`;

      const fontCount = await loadFonts(payload.fonts);
      const layers = window.drawScenes(stage, payload);

      tracks = layers.map((layer) => ({ node: layer.node, from: layer.from, to: layer.to }));
      if (payload.marker) {
        for (const scene of payload.scenes) {
          const node = markerFor(scene.index, payload.marker);
          stage.appendChild(node);
          tracks.push({ node, from: scene.start, to: scene.start + scene.frames });
        }
      }

      // 레이어 밖의 애니메이션은 영상 0초 기준이다. 레이어 안은 그 레이어의 시작 기준이다.
      const origins = new Map();
      for (const animation of document.getAnimations()) origins.set(animation, 0);
      for (const layer of layers) {
        for (const animation of layer.node.getAnimations({ subtree: true })) {
          origins.set(animation, layer.from);
        }
      }
      clocks = Array.from(origins, ([animation, origin]) => ({ animation, origin }));
      clocks.forEach(({ animation }) => animation.pause());
      return { fonts: fontCount, layers: layers.length, animations: clocks.length };
    },

    // n번째 프레임 상태로 고정하고, 그 상태가 합성될 때까지(rAF 두 번) 기다린다.
    // rAF 없이 바로 찍으면 페이지를 여럿 돌릴 때 경계가 어긋났다 (#108 4장 `capture-direct`).
    async seek(n) {
      for (const track of tracks) {
        track.node.style.visibility = n >= track.from && n < track.to ? "visible" : "hidden";
      }
      for (const { animation, origin } of clocks) {
        animation.currentTime = ((n - origin) / fps) * 1000;
      }
      await nextPaint();
      return n;
    },
  };
})();
