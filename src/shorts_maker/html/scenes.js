// 영상 스펙 v2의 장면 — 세로(#175)와 가로(#176)를 같은 스크립트가 그린다.
//
// - **픽셀의 출처는 시안 `VScene.dc.html`·`HScene.dc.html`이다**(영상 스펙 v2 1장). 두 시안은 같은
//   장면 로직에 배치 표(`G`)와 마크업 치수만 다르다 — 그래서 장면·타이밍·테마 코드는 한 벌이고
//   캔버스마다 `G`(시안의 표 그대로)와 `S`(시안 마크업의 치수)만 갈린다. 마크업 자체가 다른 곳은
//   셋이다: 진행 표시(세로 칸 막대 · 가로 연속 막대), 보기 목록(세로 1열 · 가로 2×2 격자), 링 치수.
//   수치를 다듬지 말 것. 다른 곳의 값과 다르면 시안이 아니라 확정 스펙
//   (`docs/design/v2/video-spec.md`)이 이긴다.
// - **움직임의 출처는 tables.md 2장(타이밍 표)이다.** 시안의 루프(`V-Flow` 등)는 그 표를 CSS
//   keyframes로 적은 것이고, 여기서는 Web Animations API로 같은 값을 적는다.
// - **블록(question → countdown → answer)은 레이어 하나다**(스펙 4장). 카운트다운 퇴장이 answer
//   장면 첫 0.12초에 걸치고 질문 카드가 세 장면 내내 같은 요소라, 장면마다 레이어를 나누면 퇴장이
//   잘리고 카드가 경계에서 튄다. 엔진은 레이어 안 애니메이션을 레이어 시작 기준으로 고정하므로
//   블록 안의 시각은 블록 시작 기준 초다.
// - 장면 경계는 `payload.scenes[i].start`·`frames`(Python `align()`)에서만 온다. 길이 필드로 다시
//   셈하지 않는다.
// - 색은 `payload.theme.tokens`(`assets/themes/presets.json`)에서만 온다.
// - **사용자 글자는 `textContent`로만 넣는다.** `innerHTML`은 테마 토큰과 숫자로 만든 SVG에만 쓴다.

(function () {
  "use strict";

  // 시안의 배치 표(G) — 두 시안 스크립트의 `const G`를 그대로 옮겼다.
  const LAYOUTS = {
    // `VScene`. 텍스트 컬럼 x 160–920, 중심 540.
    vertical: {
      W: 1080, H: 1920, cx: 540, qBottom: 820, qShift: 360, qInner: 672,
      qTiers: [[64, 84, 4], [56, 76, 4]],
      aTiers: [[144, 156, 1], [88, 104, 1], [68, 80, 3]],
      hookW: 760, hookTiers: [[76, 96, 3], [64, 84, 4]], ctaTiers: [[64, 84, 3]],
      chQBottom: 800, chTop: 832, chRowH: 92, chGap: 14, chCols: 1, chLeft: 160, chW: 760, chAfter: 40,
      miniBox: 180, C: 1005.3, miniC: 452.4, glowW: 1240, glowH: 1040, colW: 760, progBarW: 760,
    },
    // `HScene`. 카드 컬럼 x 360–1560, 보기 격자만 x 200–1720, 중심 960.
    horizontal: {
      W: 1920, H: 1080, cx: 960, qBottom: 480, qShift: 200, qInner: 1120,
      qTiers: [[56, 76, 3], [50, 68, 3]],
      aTiers: [[120, 132, 1], [72, 84, 2]],
      hookW: 1200, hookTiers: [[72, 92, 2]], ctaTiers: [[60, 76, 2]],
      chQBottom: 460, chTop: 500, chRowH: 88, chGap: 16, chCols: 2, chLeft: 200, chW: 1520, chAfter: 36,
      miniBox: 170, C: 917.3, miniC: 427.3, glowW: 1500, glowH: 760, colW: 1200, progBarW: 480,
    },
  };

  // 시안 마크업의 치수 중 `G`에 없는 것. [글자 크기, 줄 높이] 쌍은 시안 스타일 문자열 그대로다.
  const SIZES = {
    vertical: {
      colLeft: 160, colTop: 260, colH: 1240, bgGlowTop: 259, glowTop: { hook: 360, cta: 440, answer: 590 },
      pill: [32, 40], punch: [80, 96], tail: [34, 44],
      progress: { bar: "segments", gap: 16, label: [34, 44] },
      card: { pad: 44, radius: 44 },
      bigRing: { size: 400, top: 860, disc: 360, discAt: 20, r: 160, stroke: 18, num: 200 },
      miniRing: { size: 180, disc: 162, discAt: 9, r: 72, stroke: 12, num: 80 },
      row: { radius: 28, label: 52, labelFont: 27, text: [42, 56], chip: [28, 36], chipTop: -24 },
      caption: [36, 56],
      answer: { top: 864, pad: 44, radius: 48, gap: 18 },
    },
    horizontal: {
      colLeft: 360, colTop: 80, colH: 880, bgGlowTop: -212, glowTop: { hook: 140, cta: 220, answer: 340 },
      pill: [30, 37], punch: [76, 92], tail: [32, 42],
      progress: { bar: "continuous", gap: 12, label: [30, 36] },
      card: { pad: 40, radius: 40 },
      bigRing: { size: 360, top: 564, disc: 324, discAt: 18, r: 146, stroke: 16, num: 170 },
      miniRing: { size: 170, disc: 153, discAt: 8, r: 68, stroke: 12, num: 76 },
      row: { radius: 26, label: 48, labelFont: 24, text: [40, 52], chip: [26, 34], chipTop: -23 },
      caption: [34, 52],
      answer: { top: 524, pad: 36, radius: 44, gap: 12 },
    },
  };

  // 지금 그리는 캔버스의 표. `drawScenes`가 페이로드의 캔버스로 정한다.
  let G = LAYOUTS.vertical;
  let S = SIZES.vertical;

  // 글자 크기 단계 추정식 (스펙 3장). **입력 단계 줄 수 검사(#177)가 Python으로 같은 답을 내야
  // 한다** — 상수를 바꾸면 그쪽도 함께 바꾼다.
  const cw = (c) => (/[가-힣ㄱ-ㆎ]/.test(c) ? 0.864 : c === " " ? 0.23
    : /[0-9]/.test(c) ? 0.67 : /[A-Z]/.test(c) ? 0.74 : /[a-z]/.test(c) ? 0.56 : c === "%" ? 0.97 : 0.42);
  const textW = (s, size, ls) => {
    const chars = Array.from(s);
    let w = 0;
    for (const c of chars) w += cw(c);
    return (w + ls * Math.max(chars.length - 1, 0)) * size;
  };
  const lineCount = (s, size, width, ls) => {
    let n = 1;
    let cur = "";
    for (const word of String(s).split(" ")) {
      const next = cur ? `${cur} ${word}` : word;
      if (textW(next, size, ls) <= width) cur = next;
      else {
        if (cur) n += 1;
        cur = word;
      }
    }
    return n;
  };
  const pick = (tiers, s, width, ls) => {
    for (const tier of tiers) if (lineCount(s, tier[0], width, ls) <= tier[2]) return tier;
    return tiers[tiers.length - 1];
  };

  const EASE = {
    out: "cubic-bezier(0.16, 1, 0.3, 1)",
    inOut: "cubic-bezier(0.65, 0, 0.35, 1)",
    back: "cubic-bezier(0.34, 1.56, 0.64, 1)",
    in: "cubic-bezier(0.4, 0, 1, 1)",
    linear: "linear",
  };
  const EXIT_SEC = 0.3; // 블록 사이 전환: 앞 장면 끝 −0.30초 (tables 2장)
  const LABELS = ["A", "B", "C", "D"];
  let ringCount = 0;

  // 시험이 요소를 찾는 표시 (tests/test_v2_vertical.py). 그림에는 영향이 없다.
  function part(node, name) {
    node.dataset.part = name;
    return node;
  }

  function el(tag, style, parent, text) {
    const node = document.createElement(tag);
    if (style) node.style.cssText = style;
    if (text !== undefined) node.textContent = text;
    if (parent) parent.appendChild(node);
    return node;
  }

  function hidden(node) {
    node.setAttribute("aria-hidden", "true");
    return node;
  }

  // 한 요소의 움직임 전체를 애니메이션 하나로 적는다. 같은 속성에 애니메이션을 여럿 걸면
  // 아직 시작하지 않은 쪽의 `fill: backwards`가 앞의 결과를 덮는다 — 시안 루프가 요소마다
  // keyframes 하나인 것과 같은 이유다.
  //
  // steps: [시작(초), 길이(초), 바뀌는 값, easing]. 시작 순서대로. 길이 0은 즉시 바뀐다.
  function play(node, total, from, steps) {
    const frames = [{ offset: 0, ...from }];
    let state = { ...from };
    let last = 0;
    for (const [at, length, to, easing] of steps) {
      const start = Math.min(Math.max(at, last), total);
      const end = Math.min(Math.max(at + length, start), total);
      frames.push({ offset: start / total, ...state, easing: easing || EASE.linear });
      state = { ...state, ...to };
      frames.push({ offset: end / total, ...state });
      last = end;
    }
    frames.push({ offset: 1, ...state });
    node.animate(frames, { duration: total * 1000, fill: "both" });
  }

  const shift = (y, s) => `translateY(${y}px) scale(${s})`;

  // --- 배경 (영상 전체에 하나) -------------------------------------------------------------

  function background(stage, t) {
    const node = el("div", `position: absolute; left: 0; top: 0; width: ${G.W}px; height: ${G.H}px; overflow: hidden; `
      + `background: linear-gradient(180deg, ${t.bg0} 0%, ${t.bg1} 50%, ${t.bg2} 100%)`, stage);
    hidden(el("div", `position: absolute; left: ${G.cx - 816}px; top: ${S.bgGlowTop}px; width: 1632px; height: 1632px; border-radius: 50%; `
      + `background: radial-gradient(circle, ${t.bgGlow} 0%, rgba(0,0,0,0) 66%)`, node));
    hidden(el("div", `position: absolute; left: 0; top: 0; width: ${G.W}px; height: ${G.H}px; `
      + `background: radial-gradient(ellipse 120% 70% at 50% 45%, rgba(0,0,0,0) 55%, ${t.vignette} 100%)`, node));
    return node;
  }

  function layerNode(stage) {
    // 엔진이 보이는 구간을 `visibility`로 켜고 끈다.
    return el("div", `position: absolute; left: 0; top: 0; width: ${G.W}px; height: ${G.H}px; visibility: hidden; `
      + "font-family: Pretendard, sans-serif; -webkit-font-smoothing: antialiased", stage);
  }

  // 장면 전체 글로우(후킹·CTA·주관식 정답) — 가운데 정렬, 크기는 `G.glowW`×`G.glowH`.
  function wideGlow(parent, t, top) {
    return glow(parent, t, G.cx - G.glowW / 2, top, G.glowW, G.glowH);
  }

  function column(parent) {
    return el("div", `position: absolute; left: ${S.colLeft}px; top: ${S.colTop}px; width: ${G.colW}px; height: ${S.colH}px; `
      + "display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 40px", parent);
  }

  function glow(parent, t, left, top, width, height) {
    return hidden(el("div", `position: absolute; left: ${left}px; top: ${top}px; width: ${width}px; height: ${height}px; `
      + `border-radius: 50%; background: radial-gradient(closest-side, ${t.glow} 0%, ${t.glow2} 55%, rgba(0,0,0,0) 100%)`, parent));
  }

  function exitAtEnd(content, total) {
    play(content, total, { opacity: 1, transform: "translateY(0px)" },
      [[total - EXIT_SEC, EXIT_SEC, { opacity: 0, transform: "translateY(-16px)" }, EASE.in]]);
  }

  // --- hook ---------------------------------------------------------------------------------

  function drawHook(layer, t, scene, total, questions, exit) {
    const content = part(el("div", `position: absolute; inset: 0; color: ${t.text}`, layer), "hook");
    const light = wideGlow(content, t, S.glowTop.hook);
    const col = column(content);
    const kicker = scene.kicker ? `${scene.kicker} · ${questions}문제` : `${questions}문제`;
    const pill = el("p", `margin: 0; padding: 8px 26px; border-radius: 999px; border: 2px solid ${t.cardBorder}; `
      + `background: ${t.card1}; font-size: ${S.pill[0]}px; line-height: ${S.pill[1]}px; font-weight: 700; color: ${t.sub}; `
      + "white-space: nowrap", col, kicker);
    const text = scene.text || "";
    const tier = pick(G.hookTiers, text, G.hookW, -0.02);
    const hook = el("h1", "margin: 0; text-align: center; text-wrap: balance; font-weight: 800; letter-spacing: -0.02em; "
      + `word-break: keep-all; color: ${t.text}; font-size: ${tier[0]}px; line-height: ${tier[1]}px`, col, text);

    play(pill, total, { opacity: 0, transform: "translateY(-16px)" },
      [[0, 0.4, { opacity: 1, transform: "translateY(0px)" }, EASE.out]]);
    play(light, total, { opacity: 0 }, [[0, 0.8, { opacity: 0.55 }, EASE.out]]);
    play(hook, total, { opacity: 0, transform: shift(40, 0.97) },
      [[0.1, 0.6, { opacity: 1, transform: shift(0, 1) }, EASE.out]]);
    if (exit) exitAtEnd(content, total);
  }

  // --- cta ----------------------------------------------------------------------------------

  function drawCta(layer, t, scene, total, words, exit) {
    const content = part(el("div", `position: absolute; inset: 0; color: ${t.text}`, layer), "cta");
    const light = wideGlow(content, t, S.glowTop.cta);
    const col = column(content);
    const text = scene.text || "";
    const tier = pick(G.ctaTiers, text, G.hookW, -0.02);
    const cta = el("h1", "margin: 0; text-align: center; text-wrap: balance; font-weight: 800; letter-spacing: -0.02em; "
      + `word-break: keep-all; color: ${t.text}; font-size: ${tier[0]}px; line-height: ${tier[1]}px`, col, text);
    const pill = el("div", "display: flex; padding: 22px 56px; border-radius: 999px; border: 3px solid transparent; "
      + `background: linear-gradient(${t.aFill}, ${t.aFill}) padding-box, ${t.aBorder} border-box; `
      + `box-shadow: 0 30px 80px ${t.cardShadow}`, col);
    el("p", `margin: 0; font-size: ${S.punch[0]}px; line-height: ${S.punch[1]}px; font-weight: 800; `
      + "letter-spacing: -0.02em; white-space: nowrap; "
      + `background: linear-gradient(180deg, ${t.aText0} 0%, ${t.aText1} 100%); -webkit-background-clip: text; `
      + "background-clip: text; color: transparent", pill, words.cta_punch);

    play(cta, total, { opacity: 0, transform: "translateY(40px)" },
      [[0, 0.6, { opacity: 1, transform: "translateY(0px)" }, EASE.out]]);
    play(pill, total, { opacity: 0, transform: "scale(0.8)" },
      [[0.25, 0.5, { opacity: 1, transform: "scale(1)" }, EASE.back]]);
    play(light, total, { opacity: 0 }, [[0.25, 0.8, { opacity: 0.8 }, EASE.out]]);
    if (words.cta_tail) {
      // 꼬리 줄은 타이밍 표에 없다 — 강조 줄과 함께 나타난다.
      const tail = el("p", `margin: 0; font-size: ${S.tail[0]}px; line-height: ${S.tail[1]}px; font-weight: 700; `
        + `color: ${t.sub}`, col, words.cta_tail);
      play(tail, total, { opacity: 0 }, [[0.25, 0.5, { opacity: 1 }, EASE.out]]);
    }
    if (exit) exitAtEnd(content, total);
  }

  // --- 블록: question → countdown → answer ------------------------------------------------------

  function ring(parent, t, spec, circle, left, top, seconds, at, reveal, total) {
    // 큰 링(주관식)과 작은 링(보기형). 모양은 같고 치수(`S.bigRing`·`S.miniRing`)만 다르다.
    const size = spec.size;
    const box = part(el("div", `position: absolute; left: ${left}px; top: ${top}px; width: ${size}px; height: ${size}px`, parent), "ring");
    const disc = hidden(el("div", `position: absolute; left: ${spec.discAt}px; top: ${spec.discAt}px; `
      + `width: ${spec.disc}px; height: ${spec.disc}px; border-radius: 50%; `
      + `background: radial-gradient(circle, ${t.disc} 0%, rgba(0,0,0,0) 72%)`, box));
    ringCount += 1;
    const id = `ring-${ringCount}`; // 그라디언트 id는 문서 안에서 유일해야 한다
    const half = size / 2;
    const svg = document.createElement("div");
    svg.innerHTML = `<svg width="${size}" height="${size}" viewBox="0 0 ${size} ${size}" aria-hidden="true" `
      + `style="position: absolute; left: 0; top: 0; transform: rotate(-90deg); filter: drop-shadow(0 0 20px ${t.ringGlow})">`
      + `<defs><linearGradient id="${id}" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="${t.ringA}"></stop>`
      + `<stop offset="1" stop-color="${t.ringB}"></stop></linearGradient></defs>`
      + `<circle cx="${half}" cy="${half}" r="${spec.r}" fill="none" stroke="${t.ringTrack}" stroke-width="${spec.stroke}"></circle>`
      + `<circle cx="${half}" cy="${half}" r="${spec.r}" fill="none" stroke="url(#${id})" stroke-width="${spec.stroke}" `
      + `stroke-linecap="round" stroke-dasharray="${circle}" stroke-dashoffset="0"></circle></svg>`;
    const drawn = svg.firstChild;
    box.appendChild(drawn);
    const progress = drawn.querySelectorAll("circle")[1];

    // 링 묶음: 등장(카운트다운 +0) → 퇴장(answer +0 ~ +0.12)
    play(box, total, { opacity: 0, transform: "scale(0.6)" }, [
      [at, 0.45, { opacity: 1, transform: "scale(1)" }, EASE.back],
      [reveal, 0.12, { opacity: 0, transform: "scale(0.92)" }, EASE.in],
    ]);
    // 링 진행: 길이 = seconds, linear (스펙 2장 — 1초 계단이 아니다)
    play(progress, total, { strokeDashoffset: "0px" },
      [[at, seconds, { strokeDashoffset: `${circle}px` }, EASE.linear]]);

    const pulses = [];
    for (let k = 0; k < seconds; k += 1) {
      pulses.push([at + k, 0, { opacity: 1, transform: "scale(1.2)" }]);
      pulses.push([at + k, 0.5, { opacity: 0.6, transform: "scale(1)" }, EASE.out]);
    }
    play(disc, total, { opacity: 0.6, transform: "scale(1)" }, pulses);

    for (let k = 0; k < seconds; k += 1) {
      const number = el("p", `position: absolute; left: 0; top: 0; width: ${size}px; height: ${size}px; margin: 0; `
        + "display: flex; align-items: center; justify-content: center; "
        + `font-size: ${spec.num}px; line-height: 1; font-weight: 800; letter-spacing: -0.04em; `
        + `font-variant-numeric: tabular-nums; color: ${t.text}; text-shadow: 0 0 40px ${t.numGlow}`, box, String(seconds - k));
      const steps = [
        [at + k, 0, { opacity: 1 }],
        [at + k, 0.3, { transform: "scale(1)" }, EASE.back],
      ];
      // 마지막 숫자는 링 묶음과 함께 사라진다.
      if (k < seconds - 1) steps.push([at + k + 1, 0, { opacity: 0 }]);
      play(number, total, { opacity: 0, transform: "scale(1.4)" }, steps);
    }
  }

  // 진행 표시. n은 영상 안의 순번이다. 세로는 칸 막대(M ≤ 5), 가로는 폭 480 연속 막대(n/M, 스펙 2장).
  function progressBar(content, t, n, questions, total) {
    const box = el("div", `position: absolute; left: ${S.colLeft}px; top: ${S.colTop}px; width: ${G.colW}px; display: flex; `
      + `flex-direction: column; align-items: center; gap: ${S.progress.gap}px`, content);
    const label = el("p", `margin: 0; text-align: center; font-size: ${S.progress.label[0]}px; `
      + `line-height: ${S.progress.label[1]}px; font-weight: 700; color: ${t.sub}; font-variant-numeric: tabular-nums`, box);
    label.append("문제 ");
    el("span", `color: ${t.text}; font-weight: 800`, label, String(n));
    label.append(` / 총 ${questions}`);
    if (S.progress.bar === "segments") {
      const bar = el("div", `display: flex; gap: 8px; width: ${G.progBarW}px`, box);
      for (let i = 0; i < questions; i += 1) {
        el("div", `flex: 1 1 0; height: 10px; border-radius: 5px; background: ${i < n ? t.prog : t.track}; `
          + `box-shadow: ${i === n - 1 ? `0 0 18px ${t.progGlow}` : "none"}`, bar);
      }
    } else {
      const bar = el("div", `position: relative; width: ${G.progBarW}px; height: 8px; border-radius: 4px; `
        + `background: ${t.track}; overflow: hidden`, box);
      part(el("div", `height: 8px; border-radius: 4px; background: ${t.prog}; `
        + `width: ${((n / questions) * 100).toFixed(2)}%`, bar), "progress-fill");
    }
    play(box, total, { opacity: 0, transform: "translateY(-16px)" },
      [[0, 0.45, { opacity: 1, transform: "translateY(0px)" }, EASE.out]]);
  }

  function drawBlock(layer, t, block, fps, total, words, exit, n, questions) {
    const content = part(el("div", `position: absolute; inset: 0; color: ${t.text}`, layer), "block");
    const question = block.question || block.countdown || block.answer;
    const at = block.question ? block.question.frames / fps : 0; // countdown 시작
    const reveal = at + (block.countdown ? block.countdown.frames / fps : 0); // answer 시작
    const choices = question.choices || (block.answer && block.answer.choices) || null;
    const isChoice = Array.isArray(choices) && choices.length >= 2;
    const seconds = block.countdown ? (block.countdown.seconds || Math.round(block.countdown.frames / fps)) : 0;
    const onset = words.caption_onset_sec;

    progressBar(content, t, n, questions, total);

    const answer = block.answer;
    const correct = answer && Number.isInteger(answer.correct_choice) ? answer.correct_choice : -1;
    // 보기 칸의 폭과 줄 수. 세로는 1열, 가로는 2×2 격자다.
    const cellW = (G.chW - (G.chCols - 1) * G.chGap) / G.chCols;
    const rows = isChoice ? Math.ceil(choices.length / G.chCols) : 0;

    // 정답 글로우 — 질문 카드보다 아래(먼저) 그린다.
    if (answer && !isChoice) {
      const light = wideGlow(content, t, S.glowTop.answer);
      play(light, total, { opacity: 0, transform: "scale(0.6)" }, [
        [reveal + 0.12, 0.48, { opacity: 1, transform: "scale(1)" }, EASE.out],
        [reveal + 0.6, 1.0, { opacity: 0.6 }, EASE.linear],
      ]);
    }
    if (answer && isChoice && correct >= 0 && correct < choices.length) {
      const row = Math.floor(correct / G.chCols);
      const col = correct % G.chCols;
      const cx = G.chLeft + col * (cellW + G.chGap) + cellW / 2;
      const cy = G.chTop + row * (G.chRowH + G.chGap) + G.chRowH / 2;
      const w = Math.round(cellW + 360);
      const h = Math.round(G.chRowH * 4);
      const light = glow(content, t, Math.round(cx - w / 2), Math.round(cy - h / 2), w, h);
      play(light, total, { opacity: 0, transform: "scale(0.6)" }, [
        [reveal + 0.15, 0.48, { opacity: 1, transform: "scale(1)" }, EASE.out],
        [reveal + 0.63, 1.0, { opacity: 0.6 }, EASE.linear],
      ]);
    }

    // 질문 카드. 세 장면 내내 같은 요소다.
    const heading = question.heading || question.text || "";
    const qt = pick(G.qTiers, heading, G.qInner, -0.02);
    const card = el("div", `position: absolute; left: ${S.colLeft}px; width: ${G.colW}px; box-sizing: border-box; `
      + `padding: ${S.card.pad}px; border-radius: ${S.card.radius}px; `
      + `background: linear-gradient(180deg, ${t.card0}, ${t.card1}); border: 2px solid ${t.cardBorder}; `
      + `box-shadow: 0 40px 100px ${t.cardShadow}, inset 0 1px 0 rgba(255,255,255,0.18); `
      + `bottom: ${G.H - (isChoice ? G.chQBottom : G.qBottom)}px`, content);
    el("h1", "margin: 0; text-align: center; text-wrap: balance; font-weight: 800; letter-spacing: -0.02em; "
      + `word-break: keep-all; overflow-wrap: break-word; color: ${t.text}; font-size: ${qt[0]}px; line-height: ${qt[1]}px`,
      card, heading);
    const wait = isChoice ? 0 : G.qShift; // 대기 위치: 주관식 세로 +360 · 가로 +200, 보기형 0
    const cardSteps = [[0, 0.55, { opacity: 1, transform: shift(wait, 1) }, EASE.out]];
    if (block.countdown && !isChoice) cardSteps.push([at, 0.45, { transform: shift(0, 1) }, EASE.inOut]);
    if (answer) cardSteps.push([reveal, 0.4, { opacity: 0.7 }, EASE.out]);
    play(card, total, { opacity: 0, transform: shift(wait + 70, 0.94) }, cardSteps);

    // 카운트다운
    const listBottom = isChoice ? G.chTop + rows * G.chRowH + (rows - 1) * G.chGap : 0;
    const afterTop = listBottom + G.chAfter;
    if (block.countdown) {
      if (isChoice) {
        ring(content, t, S.miniRing, G.miniC, G.cx - S.miniRing.size / 2, afterTop, seconds, at, reveal, total);
      } else {
        ring(content, t, S.bigRing, G.C, G.cx - S.bigRing.size / 2, S.bigRing.top, seconds, at, reveal, total);
      }
    }

    const captionStyle = `margin: 4px 0 0; text-align: center; text-wrap: balance; font-size: ${S.caption[0]}px; `
      + `line-height: ${S.caption[1]}px; font-weight: 500; letter-spacing: -0.01em; word-break: keep-all; color: ${t.cap}`;
    const chip = (parent, tag, extra) => el(tag, `margin: 0; padding: 6px 20px; border-radius: 999px; background: ${t.chipBg}; `
      + `color: ${t.chipText}; font-size: ${S.row.chip[0]}px; line-height: ${S.row.chip[1]}px; font-weight: 800; `
      + `white-space: nowrap${extra}`, parent, "정답");

    // 보기 목록
    if (isChoice) {
      const list = el("div", `position: absolute; left: ${G.chLeft}px; top: ${G.chTop}px; width: ${G.chW}px; display: grid; `
        + `grid-template-columns: repeat(${G.chCols}, minmax(0, 1fr)); gap: ${G.chGap}px`, content);
      choices.forEach((text, i) => {
        const good = answer && i === correct;
        const row = el("div", `position: relative; height: ${G.chRowH}px; box-sizing: border-box; padding: 0 24px; `
          + `border-radius: ${S.row.radius}px; display: flex; align-items: center; gap: 20px; `
          + `border: 2px solid ${t.chBorder}; background: ${t.chFill}`, list);
        rowContent(row, t, LABELS[i], text, false);
        const steps = [[0.25 + 0.07 * i, 0.45, { opacity: 1, transform: "translateY(0px)" }, EASE.out]];
        if (answer && !good) steps.push([reveal + 0.12, 0.3, { opacity: 0.35 }, EASE.out]);
        play(row, total, { opacity: 0, transform: "translateY(24px)" }, steps);
        if (good) {
          // 정답 보기 강조층: 같은 줄을 금색으로 다시 그려 위에 얹고 나타나게 한다. 확대는 없다.
          const lit = hidden(el("div", "position: absolute; left: -2px; top: -2px; right: -2px; bottom: -2px; "
            + `box-sizing: border-box; padding: 0 24px; border-radius: ${S.row.radius}px; display: flex; `
            + "align-items: center; gap: 20px; "
            + `border: 2px solid transparent; background: linear-gradient(${t.chOkFill}, ${t.chOkFill}) padding-box, `
            + `${t.aBorder} border-box`, row));
          rowContent(lit, t, LABELS[i], text, true);
          part(lit, "answer");
          play(lit, total, { opacity: 0 }, [[reveal + 0.15, 0.3, { opacity: 1 }, EASE.out]]);
          const badge = chip(row, "span", `; position: absolute; right: 24px; top: ${S.row.chipTop}px; `
            + `box-shadow: 0 8px 24px ${t.cardShadow}`);
          play(badge, total, { opacity: 0, transform: "scale(0.6)" },
            [[reveal + 0.2, 0.35, { opacity: 1, transform: "scale(1)" }, EASE.back]]);
        }
      });
      if (answer && answer.caption) {
        const caption = el("p", `${captionStyle}; position: absolute; left: ${S.colLeft}px; top: ${afterTop}px; `
          + `width: ${G.colW}px`, content, answer.caption);
        play(caption, total, { opacity: 0, transform: "translateY(24px)" },
          [[reveal + onset, 0.45, { opacity: 1, transform: "translateY(0px)" }, EASE.out]]);
      }
    } else if (answer) {
      const box = el("div", `position: absolute; left: ${S.colLeft}px; top: ${S.answer.top}px; width: ${G.colW}px; `
        + `box-sizing: border-box; padding: ${S.answer.pad}px; border-radius: ${S.answer.radius}px; `
        + "border: 3px solid transparent; "
        + `background: linear-gradient(${t.aFill}, ${t.aFill}) padding-box, ${t.aBorder} border-box; `
        + `box-shadow: 0 40px 100px ${t.cardShadow}; display: flex; flex-direction: column; align-items: center; `
        + `gap: ${S.answer.gap}px`, content);
      part(box, "answer");
      const label = chip(box, "p", "");
      const text = answer.text || "";
      const at3 = pick(G.aTiers, text, G.qInner, -0.03);
      const word = el("p", "margin: 0; text-align: center; text-wrap: balance; font-weight: 800; letter-spacing: -0.03em; "
        + `word-break: keep-all; background: linear-gradient(180deg, ${t.aText0} 0%, ${t.aText1} 100%); `
        + "-webkit-background-clip: text; background-clip: text; color: transparent; "
        + `font-size: ${at3[0]}px; line-height: ${at3[1]}px`, box, text);
      play(box, total, { opacity: 0, transform: shift(32, 0.9) },
        [[reveal + 0.12, 0.45, { opacity: 1, transform: shift(0, 1) }, EASE.back]]);
      play(label, total, { opacity: 0, transform: "translateY(10px)" },
        [[reveal + 0.2, 0.3, { opacity: 1, transform: "translateY(0px)" }, EASE.out]]);
      play(word, total, { opacity: 0, transform: "scale(0.6)" },
        [[reveal + 0.15, 0.45, { opacity: 1, transform: "scale(1)" }, EASE.back]]);
      if (answer.caption) {
        const caption = el("p", captionStyle, box, answer.caption);
        play(caption, total, { opacity: 0, transform: "translateY(24px)" },
          [[reveal + onset, 0.45, { opacity: 1, transform: "translateY(0px)" }, EASE.out]]);
      }
    }
    if (exit) exitAtEnd(content, total);
  }

  function rowContent(row, t, label, text, good) {
    el("span", `flex: none; width: ${S.row.label}px; height: ${S.row.label}px; border-radius: 50%; display: flex; `
      + `align-items: center; justify-content: center; font-size: ${S.row.labelFont}px; font-weight: 800; `
      + `background: ${good ? t.chipBg : t.chLabel}; color: ${good ? t.chipText : t.text}`, row, label);
    el("p", `flex: 1 1 auto; min-width: 0; margin: 0; text-align: left; font-size: ${S.row.text[0]}px; `
      + `line-height: ${S.row.text[1]}px; font-weight: 700; letter-spacing: -0.01em; white-space: nowrap; `
      + (good
        ? `background: linear-gradient(180deg, ${t.aText0} 0%, ${t.aText1} 100%); -webkit-background-clip: text; `
          + "background-clip: text; color: transparent"
        : `color: ${t.text}`), row, text);
  }

  // --- 장면 → 레이어 ---------------------------------------------------------------------------

  // 장면 목록을 레이어 단위로 묶는다: hook·cta는 하나씩, question부터 다음 question·hook·cta 전까지가
  // 블록 하나.
  function group(scenes) {
    const units = [];
    let block = null;
    for (const scene of scenes) {
      const role = scene.role;
      if (role === "question" || ((role === "countdown" || role === "answer") && (!block || block[role]))) {
        block = { kind: "block", scenes: [], question: null, countdown: null, answer: null };
        units.push(block);
      }
      if (role === "question" || role === "countdown" || role === "answer") {
        block[role] = scene;
        block.scenes.push(scene);
      } else {
        block = null;
        units.push({ kind: role, scenes: [scene] });
      }
    }
    return units;
  }

  // 계약: `drawScenes(stage, payload)`가 레이어 목록 `[{ node, from, to }]`을 돌려준다(`engine.js`).
  // `from`·`to`는 프레임이고 Python `align()` 값(`payload.scenes[i].start`·`frames`)에서 그대로 온다.
  window.drawScenes = function (stage, payload) {
    const canvas = payload.height > payload.width ? "vertical" : "horizontal";
    G = LAYOUTS[canvas];
    S = SIZES[canvas];
    const t = payload.theme.tokens;
    const fps = payload.fps;
    const words = payload.text;
    const units = group(payload.scenes);
    const questions = units.filter((unit) => unit.kind === "block").length;
    const end = payload.scenes.reduce((acc, scene) => Math.max(acc, scene.start + scene.frames), 0);

    const layers = [{ node: background(stage, t), from: 0, to: end }];
    let order = 0;
    units.forEach((unit, position) => {
      const from = unit.scenes[0].start;
      const last = unit.scenes[unit.scenes.length - 1];
      const to = last.start + last.frames;
      const total = (to - from) / fps;
      const exit = position < units.length - 1; // 마지막 장면은 빠지지 않는다
      const node = layerNode(stage);
      if (unit.kind === "block") {
        order += 1;
        drawBlock(node, t, unit, fps, total, words, exit, order, questions);
      } else if (unit.kind === "cta") {
        drawCta(node, t, unit.scenes[0], total, words, exit);
      } else {
        drawHook(node, t, unit.scenes[0], total, questions, exit);
      }
      layers.push({ node, from, to });
    });
    return layers;
  };

  // 시험·도구가 같은 추정식을 부를 수 있게 내놓는다 (tests/test_v2_scenes.py).
  window.v2 = { layouts: LAYOUTS, cw, textW, lineCount, pick };
})();
