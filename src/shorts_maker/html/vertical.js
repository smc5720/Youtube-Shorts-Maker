// 영상 스펙 v2의 세로 장면 (#175). 가로(1920x1080)는 #176까지 검증용 최소 장면이 그린다.
//
// - **픽셀의 출처는 시안 `VScene.dc.html`이다**(영상 스펙 v2 1장). 아래 스타일 문자열과 `G` 표는
//   그 마크업을 그대로 옮긴 것이다 — 수치를 다듬지 말 것. 다른 곳의 값과 다르면 시안이 아니라
//   확정 스펙(`docs/design/v2/video-spec.md`)이 이긴다.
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

  // 시안 `VScene`의 배치 표(G). 텍스트 컬럼 x 160–920, 중심 540.
  const G = {
    W: 1080, H: 1920, qBottom: 820, qShift: 360, qInner: 672,
    qTiers: [[64, 84, 4], [56, 76, 4]],
    aTiers: [[144, 156, 1], [88, 104, 1], [68, 80, 3]],
    hookW: 760, hookTiers: [[76, 96, 3], [64, 84, 4]], ctaTiers: [[64, 84, 3]],
    chQBottom: 800, chTop: 832, chRowH: 92, chGap: 14, chLeft: 160, chW: 760, chAfter: 40,
    C: 1005.3, miniC: 452.4,
  };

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
    hidden(el("div", `position: absolute; left: -276px; top: 259px; width: 1632px; height: 1632px; border-radius: 50%; `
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
    const light = glow(content, t, -80, 360, 1240, 1040);
    const column = el("div", "position: absolute; left: 160px; top: 260px; width: 760px; height: 1240px; display: flex; "
      + "flex-direction: column; align-items: center; justify-content: center; gap: 40px", content);
    const kicker = scene.kicker ? `${scene.kicker} · ${questions}문제` : `${questions}문제`;
    const pill = el("p", `margin: 0; padding: 8px 26px; border-radius: 999px; border: 2px solid ${t.cardBorder}; `
      + `background: ${t.card1}; font-size: 32px; line-height: 40px; font-weight: 700; color: ${t.sub}; white-space: nowrap`,
      column, kicker);
    const text = scene.text || "";
    const tier = pick(G.hookTiers, text, G.hookW, -0.02);
    const hook = el("h1", "margin: 0; text-align: center; text-wrap: balance; font-weight: 800; letter-spacing: -0.02em; "
      + `word-break: keep-all; color: ${t.text}; font-size: ${tier[0]}px; line-height: ${tier[1]}px`, column, text);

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
    const light = glow(content, t, -80, 440, 1240, 1040);
    const column = el("div", "position: absolute; left: 160px; top: 260px; width: 760px; height: 1240px; display: flex; "
      + "flex-direction: column; align-items: center; justify-content: center; gap: 40px", content);
    const text = scene.text || "";
    const tier = pick(G.ctaTiers, text, G.hookW, -0.02);
    const cta = el("h1", "margin: 0; text-align: center; text-wrap: balance; font-weight: 800; letter-spacing: -0.02em; "
      + `word-break: keep-all; color: ${t.text}; font-size: ${tier[0]}px; line-height: ${tier[1]}px`, column, text);
    const pill = el("div", "display: flex; padding: 22px 56px; border-radius: 999px; border: 3px solid transparent; "
      + `background: linear-gradient(${t.aFill}, ${t.aFill}) padding-box, ${t.aBorder} border-box; `
      + `box-shadow: 0 30px 80px ${t.cardShadow}`, column);
    el("p", "margin: 0; font-size: 80px; line-height: 96px; font-weight: 800; letter-spacing: -0.02em; white-space: nowrap; "
      + `background: linear-gradient(180deg, ${t.aText0} 0%, ${t.aText1} 100%); -webkit-background-clip: text; `
      + "background-clip: text; color: transparent", pill, words.cta_punch);

    play(cta, total, { opacity: 0, transform: "translateY(40px)" },
      [[0, 0.6, { opacity: 1, transform: "translateY(0px)" }, EASE.out]]);
    play(pill, total, { opacity: 0, transform: "scale(0.8)" },
      [[0.25, 0.5, { opacity: 1, transform: "scale(1)" }, EASE.back]]);
    play(light, total, { opacity: 0 }, [[0.25, 0.8, { opacity: 0.8 }, EASE.out]]);
    if (words.cta_tail) {
      // 꼬리 줄은 타이밍 표에 없다 — 강조 줄과 함께 나타난다.
      const tail = el("p", `margin: 0; font-size: 34px; line-height: 44px; font-weight: 700; color: ${t.sub}`,
        column, words.cta_tail);
      play(tail, total, { opacity: 0 }, [[0.25, 0.5, { opacity: 1 }, EASE.out]]);
    }
    if (exit) exitAtEnd(content, total);
  }

  // --- 블록: question → countdown → answer ------------------------------------------------------

  function ring(parent, t, size, left, top, seconds, at, reveal, total) {
    // 큰 링(주관식, 400px)과 작은 링(보기형, 180px). 모양은 같고 치수만 다르다.
    const big = size === 400;
    const r = big ? 160 : 72;
    const stroke = big ? 18 : 12;
    const circle = big ? G.C : G.miniC;
    const discInset = big ? 20 : 9;
    const box = part(el("div", `position: absolute; left: ${left}px; top: ${top}px; width: ${size}px; height: ${size}px`, parent), "ring");
    const disc = hidden(el("div", `position: absolute; left: ${discInset}px; top: ${discInset}px; `
      + `width: ${size - 2 * discInset}px; height: ${size - 2 * discInset}px; border-radius: 50%; `
      + `background: radial-gradient(circle, ${t.disc} 0%, rgba(0,0,0,0) 72%)`, box));
    ringCount += 1;
    const id = `ring-${ringCount}`; // 그라디언트 id는 문서 안에서 유일해야 한다
    const half = size / 2;
    const svg = document.createElement("div");
    svg.innerHTML = `<svg width="${size}" height="${size}" viewBox="0 0 ${size} ${size}" aria-hidden="true" `
      + `style="position: absolute; left: 0; top: 0; transform: rotate(-90deg); filter: drop-shadow(0 0 20px ${t.ringGlow})">`
      + `<defs><linearGradient id="${id}" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="${t.ringA}"></stop>`
      + `<stop offset="1" stop-color="${t.ringB}"></stop></linearGradient></defs>`
      + `<circle cx="${half}" cy="${half}" r="${r}" fill="none" stroke="${t.ringTrack}" stroke-width="${stroke}"></circle>`
      + `<circle cx="${half}" cy="${half}" r="${r}" fill="none" stroke="url(#${id})" stroke-width="${stroke}" `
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
        + `font-size: ${big ? 200 : 80}px; line-height: 1; font-weight: 800; letter-spacing: -0.04em; `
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

  function drawBlock(layer, t, block, fps, total, words, exit, n, questions) {
    const content = part(el("div", `position: absolute; inset: 0; color: ${t.text}`, layer), "block");
    const question = block.question || block.countdown || block.answer;
    const at = block.question ? block.question.frames / fps : 0; // countdown 시작
    const reveal = at + (block.countdown ? block.countdown.frames / fps : 0); // answer 시작
    const choices = question.choices || (block.answer && block.answer.choices) || null;
    const isChoice = Array.isArray(choices) && choices.length >= 2;
    const seconds = block.countdown ? (block.countdown.seconds || Math.round(block.countdown.frames / fps)) : 0;
    const onset = words.caption_onset_sec;

    // 진행 표시. 세로는 칸 막대다(M ≤ 5, 스펙 2장). n은 영상 안의 순번이다.
    const progress = el("div", "position: absolute; left: 160px; top: 260px; width: 760px; display: flex; "
      + "flex-direction: column; align-items: center; gap: 16px", content);
    const label = el("p", "margin: 0; text-align: center; font-size: 34px; line-height: 44px; font-weight: 700; "
      + `color: ${t.sub}; font-variant-numeric: tabular-nums`, progress);
    label.append("문제 ");
    el("span", `color: ${t.text}; font-weight: 800`, label, String(n));
    label.append(` / 총 ${questions}`);
    const bar = el("div", "display: flex; gap: 8px; width: 760px", progress);
    for (let i = 0; i < questions; i += 1) {
      el("div", `flex: 1 1 0; height: 10px; border-radius: 5px; background: ${i < n ? t.prog : t.track}; `
        + `box-shadow: ${i === n - 1 ? `0 0 18px ${t.progGlow}` : "none"}`, bar);
    }
    play(progress, total, { opacity: 0, transform: "translateY(-16px)" },
      [[0, 0.45, { opacity: 1, transform: "translateY(0px)" }, EASE.out]]);

    const answer = block.answer;
    const correct = answer && Number.isInteger(answer.correct_choice) ? answer.correct_choice : -1;

    // 정답 글로우 — 질문 카드보다 아래(먼저) 그린다.
    if (answer && !isChoice) {
      const light = glow(content, t, -80, 590, 1240, 1040);
      play(light, total, { opacity: 0, transform: "scale(0.6)" }, [
        [reveal + 0.12, 0.48, { opacity: 1, transform: "scale(1)" }, EASE.out],
        [reveal + 0.6, 1.0, { opacity: 0.6 }, EASE.linear],
      ]);
    }
    if (answer && isChoice && correct >= 0 && correct < choices.length) {
      const colW = G.chW;
      const cx = G.chLeft + colW / 2;
      const cy = G.chTop + correct * (G.chRowH + G.chGap) + G.chRowH / 2;
      const w = Math.round(colW + 360);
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
    const card = el("div", "position: absolute; left: 160px; width: 760px; box-sizing: border-box; padding: 44px; "
      + `border-radius: 44px; background: linear-gradient(180deg, ${t.card0}, ${t.card1}); border: 2px solid ${t.cardBorder}; `
      + `box-shadow: 0 40px 100px ${t.cardShadow}, inset 0 1px 0 rgba(255,255,255,0.18); `
      + `bottom: ${G.H - (isChoice ? G.chQBottom : G.qBottom)}px`, content);
    el("h1", "margin: 0; text-align: center; text-wrap: balance; font-weight: 800; letter-spacing: -0.02em; "
      + `word-break: keep-all; overflow-wrap: break-word; color: ${t.text}; font-size: ${qt[0]}px; line-height: ${qt[1]}px`,
      card, heading);
    const wait = isChoice ? 0 : G.qShift; // 대기 위치: 주관식 +360, 보기형 0
    const cardSteps = [[0, 0.55, { opacity: 1, transform: shift(wait, 1) }, EASE.out]];
    if (block.countdown && !isChoice) cardSteps.push([at, 0.45, { transform: shift(0, 1) }, EASE.inOut]);
    if (answer) cardSteps.push([reveal, 0.4, { opacity: 0.7 }, EASE.out]);
    play(card, total, { opacity: 0, transform: shift(wait + 70, 0.94) }, cardSteps);

    // 카운트다운
    const listBottom = isChoice ? G.chTop + choices.length * G.chRowH + (choices.length - 1) * G.chGap : 0;
    const afterTop = listBottom + G.chAfter;
    if (block.countdown) {
      if (isChoice) ring(content, t, 180, 450, afterTop, seconds, at, reveal, total);
      else ring(content, t, 400, 340, 860, seconds, at, reveal, total);
    }

    // 보기 목록
    if (isChoice) {
      const list = el("div", `position: absolute; left: 160px; top: ${G.chTop}px; width: 760px; display: grid; `
        + "grid-template-columns: repeat(1, minmax(0, 1fr)); gap: 14px", content);
      choices.forEach((text, i) => {
        const good = answer && i === correct;
        const row = el("div", `position: relative; height: ${G.chRowH}px; box-sizing: border-box; padding: 0 24px; `
          + "border-radius: 28px; display: flex; align-items: center; gap: 20px; "
          + `border: 2px solid ${t.chBorder}; background: ${t.chFill}`, list);
        rowContent(row, t, LABELS[i], text, false);
        const steps = [[0.25 + 0.07 * i, 0.45, { opacity: 1, transform: "translateY(0px)" }, EASE.out]];
        if (answer && !good) steps.push([reveal + 0.12, 0.3, { opacity: 0.35 }, EASE.out]);
        play(row, total, { opacity: 0, transform: "translateY(24px)" }, steps);
        if (good) {
          // 정답 보기 강조층: 같은 줄을 금색으로 다시 그려 위에 얹고 나타나게 한다. 확대는 없다.
          const lit = hidden(el("div", "position: absolute; left: -2px; top: -2px; right: -2px; bottom: -2px; "
            + "box-sizing: border-box; padding: 0 24px; border-radius: 28px; display: flex; align-items: center; gap: 20px; "
            + `border: 2px solid transparent; background: linear-gradient(${t.chOkFill}, ${t.chOkFill}) padding-box, `
            + `${t.aBorder} border-box`, row));
          rowContent(lit, t, LABELS[i], text, true);
          part(lit, "answer");
          play(lit, total, { opacity: 0 }, [[reveal + 0.15, 0.3, { opacity: 1 }, EASE.out]]);
          const chip = el("span", `margin: 0; padding: 6px 20px; border-radius: 999px; background: ${t.chipBg}; `
            + `color: ${t.chipText}; font-size: 28px; line-height: 36px; font-weight: 800; white-space: nowrap; `
            + `position: absolute; right: 24px; top: -24px; box-shadow: 0 8px 24px ${t.cardShadow}`, row, "정답");
          play(chip, total, { opacity: 0, transform: "scale(0.6)" },
            [[reveal + 0.2, 0.35, { opacity: 1, transform: "scale(1)" }, EASE.back]]);
        }
      });
      if (answer && answer.caption) {
        const caption = el("p", "margin: 4px 0 0; text-align: center; text-wrap: balance; font-size: 36px; "
          + "line-height: 56px; font-weight: 500; letter-spacing: -0.01em; word-break: keep-all; "
          + `color: ${t.cap}; position: absolute; left: 160px; top: ${afterTop}px; width: 760px`, content, answer.caption);
        play(caption, total, { opacity: 0, transform: "translateY(24px)" },
          [[reveal + onset, 0.45, { opacity: 1, transform: "translateY(0px)" }, EASE.out]]);
      }
    } else if (answer) {
      const box = el("div", "position: absolute; left: 160px; top: 864px; width: 760px; box-sizing: border-box; "
        + "padding: 44px; border-radius: 48px; border: 3px solid transparent; "
        + `background: linear-gradient(${t.aFill}, ${t.aFill}) padding-box, ${t.aBorder} border-box; `
        + `box-shadow: 0 40px 100px ${t.cardShadow}; display: flex; flex-direction: column; align-items: center; gap: 18px`,
        content);
      part(box, "answer");
      const chip = el("p", `margin: 0; padding: 6px 20px; border-radius: 999px; background: ${t.chipBg}; `
        + `color: ${t.chipText}; font-size: 28px; line-height: 36px; font-weight: 800; white-space: nowrap`, box, "정답");
      const text = answer.text || "";
      const at3 = pick(G.aTiers, text, G.qInner, -0.03);
      const word = el("p", "margin: 0; text-align: center; text-wrap: balance; font-weight: 800; letter-spacing: -0.03em; "
        + `word-break: keep-all; background: linear-gradient(180deg, ${t.aText0} 0%, ${t.aText1} 100%); `
        + "-webkit-background-clip: text; background-clip: text; color: transparent; "
        + `font-size: ${at3[0]}px; line-height: ${at3[1]}px`, box, text);
      play(box, total, { opacity: 0, transform: shift(32, 0.9) },
        [[reveal + 0.12, 0.45, { opacity: 1, transform: shift(0, 1) }, EASE.back]]);
      play(chip, total, { opacity: 0, transform: "translateY(10px)" },
        [[reveal + 0.2, 0.3, { opacity: 1, transform: "translateY(0px)" }, EASE.out]]);
      play(word, total, { opacity: 0, transform: "scale(0.6)" },
        [[reveal + 0.15, 0.45, { opacity: 1, transform: "scale(1)" }, EASE.back]]);
      if (answer.caption) {
        const caption = el("p", "margin: 4px 0 0; text-align: center; text-wrap: balance; font-size: 36px; "
          + "line-height: 56px; font-weight: 500; letter-spacing: -0.01em; word-break: keep-all; "
          + `color: ${t.cap}`, box, answer.caption);
        play(caption, total, { opacity: 0, transform: "translateY(24px)" },
          [[reveal + onset, 0.45, { opacity: 1, transform: "translateY(0px)" }, EASE.out]]);
      }
    }
    if (exit) exitAtEnd(content, total);
  }

  function rowContent(row, t, label, text, good) {
    el("span", "flex: none; width: 52px; height: 52px; border-radius: 50%; display: flex; align-items: center; "
      + "justify-content: center; font-size: 27px; font-weight: 800; "
      + `background: ${good ? t.chipBg : t.chLabel}; color: ${good ? t.chipText : t.text}`, row, label);
    el("p", "flex: 1 1 auto; min-width: 0; margin: 0; text-align: left; font-size: 42px; line-height: 56px; "
      + "font-weight: 700; letter-spacing: -0.01em; white-space: nowrap; "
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

  function drawVertical(stage, payload) {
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
  }

  // 시험·도구가 같은 추정식을 부를 수 있게 내놓는다 (tests/test_v2_vertical.py).
  window.v2 = { G, cw, textW, lineCount, pick };

  const minimal = window.drawScenes;
  window.drawScenes = function (stage, payload) {
    // 가로는 #176까지 검증용 최소 장면이다.
    return payload.height > payload.width ? drawVertical(stage, payload) : minimal(stage, payload);
  };
})();
