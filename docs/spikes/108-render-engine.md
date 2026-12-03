# 스파이크 #108 — 영상 렌더 방식

- 이슈: [#108](https://github.com/smc5720/Youtube-Shorts-Maker/issues/108)
- 일자: 2026-12-03
- 재현 (저장소 루트에서, `.venv`에 `pip install -e ".[dev]" playwright skia-python pillow` +
  `python -m playwright install chromium`, 하네스 폴더에서 `npm install`):
  - 후보 비교: `.venv\Scripts\python.exe docs\spikes\108-render-engine\run.py a b1 b1-paint b2 c`
    → 원자료 `docs/spikes/108-render-engine/results.json`
  - b1 캡처 방식 변형: `.venv\Scripts\python.exe docs\spikes\108-render-engine\b1_variants.py`
    → 원자료 `docs/spikes/108-render-engine/b1-variants.json`
  - 비교 그림: `.venv\Scripts\python.exe docs\spikes\108-render-engine\figures.py`
    → `frames/montage.png`, `frames/text-crop.png`
- 실측 환경: Windows 11 (10.0.26300), Intel i7-12700F (12코어 20스레드), 메모리 32GB,
  Python 3.13.17, Node 26.13.0, Electron 43.8.13 (Chromium 150.0.7871.250),
  Playwright 1.65.3 (chromium headless shell 159.0.8154.6), skia-python 144.1,
  FFmpeg 9.1 full build (gyan.dev)

---

## 1. 결론

**영상 프레임은 HTML/CSS로 그리고, 앱이 이미 싣고 있는 Electron의 Chromium으로 오프스크린
캡처한 뒤, FFmpeg는 인코딩과 오디오만 맡는다** (후보 b1).

근거 다섯이 동시에 성립한다.

1. **Claude Design 산출물을 그대로 쓴다.** 테스트 장면의 애니메이션 다섯 개는 전부 CSS
   `@keyframes`와 `cubic-bezier()`로 적었다. 렌더러는 이것을 번역하지 않고, Web Animations
   API로 시각만 고정한다(`scene/scene.js`의 `seekFrame`). 같은 장면을 FFmpeg(a)는 PNG 사전
   렌더·`xfade` 구간 패딩·easing 근사식으로, Skia(c)는 기준선 계산·`cubic-bezier` 풀이·클리핑을
   손으로 옮겨 다시 짰다(3장).
2. **배포본 크기가 늘지 않는다.** 렌더에 쓰는 Chromium은 이미 배포본에 있는 Electron
   런타임(361MB)이다. 다른 HTML 경로(b2)는 Playwright 패키지 116MB와 headless shell 288MB,
   합계 약 404MB를 더한다(6장).
3. **결정적이고 프레임 경계가 `align()`과 일치한다.** 조건은 4장의 채택 구성이다. 같은 입력을
   두 번 렌더한 mp4가 1500프레임 모두 같고, 장면 경계 28개 지점이 전부 맞았다. 같은 HTML을
   Playwright Chromium 159로 그린 b2와도 **1500프레임이 전부 같다**. 그래서 b2는 같은 코드로
   언제든 옮겨 갈 수 있는 대체 경로다.
4. **미리보기가 같은 코드를 쓴다.** 앱 렌더러가 같은 DOM·CSS를 시킹 없이 재생하면 그것이
   움직이는 미리보기다(`playPreview`). FFmpeg 프로세스 기동(1.1~1.3초, #25)이 미리보기 경로에서
   사라진다.
5. **렌더 시간이 실시간보다 짧다.** 50초 영상이 38.4~39.5초다. 현행 방식(a)의 12초보다
   **약 3.2배 느리다**. 이것이 이 결론의 대가다(8장 재개 조건).

### 이 결론이 규정하지 않는 것

- **새 렌더러의 모양.** 장면 구조, 테마, 진행 이벤트, 이어 돌리기와의 결합은 #135가 정한다.
  하네스의 `scene.js`는 측정용 최소 구현이다.
- **CLI가 앱 없이 렌더하는 방법.** 렌더에 Electron 프로세스가 필요하다. CLI는 그 프로세스를
  자식으로 띄워야 한다(7.2). 띄울 실행 파일은 개발 환경에서는 `node_modules`의 electron이고,
  배포본에서는 앱 exe다.
- **FFmpeg 동봉 여부.** 이 결론에서 FFmpeg에 남는 일은 5장에 적었다. 동봉 조건은 #110이 정한다.
- **GPU 가속 캡처.** 결정성 비교를 위해 하드웨어 가속을 끄고 쟀다. GPU 경로의 속도와 결정성은
  재지 않았다.
- **저사양 PC의 렌더 시간.** 측정 머신은 12코어 데스크톱이다. 실시간 대비 여유가 1.3배라,
  사양이 낮은 머신에서는 실시간을 넘을 수 있다.
- **Remotion을 렌더해 보지 않았다.** 공식 문서의 조건에서 탈락했다(3.4).

---

## 2. 실험 방법

### 2.1 테스트 장면

`spec.json` 하나를 모든 후보가 읽는다. 질문(4.03초) → 카운트다운(3.0초) → 정답(2.97초)을
5문제 반복해 **1080x1920·30fps·1500프레임(50초)**을 만든다. 장면 길이를 정수 초가 아닌 값으로
둔 것은 `align()`의 반올림이 경계에 걸리게 하기 위해서다(121/90/89프레임).

| 표현 | 내용 |
| --- | --- |
| 카드 진입 | 라운드 카드(48px) + 블러 그림자, 0.4초 동안 80px 위로 올라오며 나타남, `cubic-bezier(0.33,1,0.68,1)` |
| 연속 진행 바 | 3초 동안 폭이 연속으로 줄어듦, 양끝 라운드 |
| easing 확대 | 정답 0.6배 → 1배, `cubic-bezier(0.34,1.56,0.64,1)`(오버슈트) |
| 색 전환 | 정답 흰색 → 노란색 0.5초 |
| 장면 전환 | 매 장면 경계에서 0.3초 크로스페이드 |

문제 3·5에는 `%`와 `‘’`를 넣었다. `drawtext`가 `%` 하나로 요소 전체를 잃는 함정(CLAUDE.md)을
후보 모두가 지나가게 하기 위해서다.

### 2.2 모든 후보가 공유하는 것 (`common.py`)

후보 간 차이는 **프레임을 어떻게 그리는가**에서만 나오게 했다.

- **타임라인**은 출하 코드의 `video_renderer.align()`을 그대로 부른다. JS 후보에는 Python이
  계산한 값을 JSON으로 넘긴다. JS에서 같은 공식을 다시 구현하면 경계를 소유하는 자리가 둘이 된다.
- **인코더 설정**은 출하 렌더러와 같다. libx264 crf 20, yuv420p, aac 192k다. 오디오는 50초
  사인파 펄스로 된 낭독 대역이며, 오디오 인코딩 비용을 후보 간에 같게 두는 것이 목적이다.
- **렌더 시간**은 후보 프로세스를 시작해 mp4가 완성될 때까지의 벽시계 시간이다(인코딩 포함).

### 2.3 검증

후보마다 세 번 렌더한다.

1. **시간 측정 두 번.** 두 결과의 디코드 프레임 MD5를 비교해 결정성을 본다.
2. **마커 렌더 한 번.** 좌상단 32x32 블록에 장면 인덱스를 회색 값으로 그린다. 경계 14곳마다
   `start-1`과 `start` 두 프레임을 디코드해 마커를 읽고, 그 값이 `align()`이 정한 장면과
   같은지 본다. 마커는 전환 효과 위에 그린다. 장면 레이어 안에 두면 크로스페이드 첫
   프레임(불투명도 0)에서 함께 사라져, 경계가 한 프레임 늦은 것처럼 읽힌다. 하네스를 만들 때
   실제로 밟은 함정이다.

---

## 3. 후보 비교

### 3.1 실측 표

| 후보 | 50초 렌더 (2회) | 결정성 | 장면 경계 (28지점) | 배포본 증가 | Windows 추가 설치 | 라이선스 |
| --- | --- | --- | --- | --- | --- | --- |
| (a) FFmpeg 필터 그래프 | **12.6 / 12.0초** | 일치 | 일치 | 0 | 없음 (FFmpeg는 현행 전제) | FFmpeg LGPL/GPL (현행과 같음) |
| **(b1) Electron Chromium 오프스크린** | **39.5 / 38.4초** | 일치 | 일치 | **0** | 없음 | Electron MIT + Chromium(BSD 및 제3자) — 이미 배포 중 |
| (b2) Playwright headless Chromium | 62.4 / 72.7초 | 일치 | 일치 | +약 404MB | 브라우저 다운로드 | Playwright Apache-2.0 + Chromium |
| (c) skia-python | 53.7 / 51.7초 | 일치 | 일치 | +약 50MB | 없음 | skia-python BSD-3 + Skia BSD-3 |
| (d) Remotion | 렌더하지 않음 | — | — | — | 첫 렌더에 브라우저 다운로드 | 자체 라이선스 (3.4) |

원자료: `results.json`. b1은 4장의 채택 구성(창 4개, 결정성 스위치)이다. b2는 페이지 4개 PNG다.
페이지 1개는 77.7초, 8개는 56.2초였고, JPEG(q100)로 바꾸면 44.7초까지 줄지만 손실 압축이라
기각했다. 같은 후보 안에서도 실행마다 10초 남짓 흔들렸다(b2 62.4→72.7). 표의 값은 이 머신의
2회 측정이지 상한이 아니다.

| 후보 | 그림 품질 기준 비교 | Claude Design HTML/CSS 이식 | 앱 미리보기와 코드 공유 | 진입점 |
| --- | --- | --- | --- | --- |
| (a) | 같은 수준 (5장) | **번역** — 속성마다 필터 우회 | 불가 (프레임마다 FFmpeg 기동) | CLI·앱 모두 Python에서 |
| (b1) | 같은 수준 | **그대로** | **같은 DOM** | Electron 프로세스 필요 (7.2) |
| (b2) | b1과 픽셀 동일 | **그대로** | 같은 DOM (재생은 앱 Chromium) | Python에서 |
| (c) | 같은 수준 | **번역** — Canvas API로 재작성 | 불가 (Python 래스터) | Python에서 |

### 3.2 세 표현이 가능한가

| 표현 | (a) FFmpeg | (b1)·(b2) HTML/CSS | (c) Skia |
| --- | --- | --- | --- |
| 연속 진행 바 | **우회로 가능.** `drawbox`는 폭을 시간으로 못 바꾼다. 채움 PNG를 트랙 크기 캔버스 위에서 왼쪽으로 밀어내고 `overlay`가 캔버스 밖을 자르게 한다. 그래서 채움의 왼쪽 끝이 직각이다 | `@keyframes drain { width: 100% → 0 }` + `overflow: hidden` | `clipRRect` + 폭 계산 (손으로) |
| easing 확대 | **근사로 가능.** `fontsize` 시간 표현식. `cubic-bezier()`는 표현식으로 풀 수 없어(역함수 필요) easeOutBack 공식으로 대체했다 | `transform: scale` + `cubic-bezier()` 그대로 | 이분법 `cubic-bezier` 풀이 + `canvas.scale` (손으로) |
| 장면 전환 | **가능.** 장면마다 구간을 따로 그리고 `xfade`로 잇는다. 구간마다 전환 길이(9프레임)를 더 그려야 총 길이와 경계가 `align()`에 맞는다 | `@keyframes xfade { opacity }` | 이전 장면을 그린 뒤 `saveLayerAlpha`로 다음 장면을 얹음 |

세 표현은 **모든 후보가 그려 냈다**(`frames/montage.png`). 차이는 가능 여부가 아니라 이식
비용이다. 이 장면에 딸린 부수 표현에서 (a)의 한계가 더 드러난다.

- **색 전환** — `drawtext`의 색은 표현식을 받지 않아, 같은 텍스트 두 인스턴스의 alpha를
  교차시켰다.
- **불투명도 easing** — `fade`는 선형뿐이다. 카드 진입의 불투명도가 CSS와 달리 선형이다.
- **라운드 카드·블러 그림자** — 필터가 없어 Pillow로 PNG를 만들어 overlay했다.
- **필터 그래프 크기** — 50초짜리 장면 하나에 입력 16개, 그래프 문자열 16,183자다.

![후보별 샘플 프레임](108-render-engine/frames/montage.png)

### 3.3 구현 분량

| 후보 | 장면을 그리는 코드 | 성격 |
| --- | --- | --- |
| (a) | `a_ffmpeg.py` 205줄 | 장면 전부가 필터 문자열 조립과 우회 |
| (b1)·(b2) | `scene/index.html` CSS 약 45줄 + `scene.js` 134줄 | CSS가 그림의 전부다. `scene.js`의 대부분은 타임라인 배치와 시킹이라 장면이 늘어도 같다 |
| (c) | `c_skia.py` 223줄 | 장면 전부를 Canvas API로 재작성 + 성능용 수동 캐시 |

(c)에는 그리기와 별개인 비용이 하나 더 있었다. **이 skia-python 휠은 알파 블렌딩이 느리다.**
불투명 복사는 1080x1920 전면에 약 1ms인데, 반투명 합성은 약 128ms, 그라디언트 채우기는 약
94ms였다. 처음 구현은 50초 영상에 246초가 걸렸다. 그래서 배경을 불투명 이미지로 한 번 그려
두고, 그림자는 미리 흐린 뒤 카드 주변만 잘라 붙이고, 진입이 끝난 카드에는 레이어를 열지
않도록 고쳐서 52초가 됐다. 브라우저가 레이어 캐시와 손상 영역으로 알아서 하는 일을 손으로
한 것이다. 디자인이 바뀔 때마다 같은 일을 다시 해야 한다.

### 3.4 (d) Remotion — 렌더 없이 탈락

이슈가 허용한 "명백한 탈락은 근거 한 줄"에 해당한다. 아래 출처는 모두 2026-12-03에 조회했다.

- **CSS 애니메이션을 지원하지 않는다.** "using `transition`, `@keyframes`, or JavaScript-based
  timers like `setTimeout` to drive animations is also wrong", "Drive all animations using
  useCurrentFrame()" (<https://www.remotion.dev/docs/troubleshooting/css-animations>).
  Claude Design의 CSS를 `interpolate()` 호출로 번역해야 하므로, 이 스파이크가 HTML을 보는
  이유가 사라진다.
- **라이선스.** 무료 대상은 개인과 직원 3명 이하 영리 조직이다
  (<https://github.com/remotion-dev/remotion/blob/main/LICENSE.md>). 그 밖에는 Company License가
  필요하고, 자동화 렌더는 "Remotion for Automators", 즉 렌더당 $0.01·월 최소 $100이다
  (<https://www.remotion.dev/docs/license/pricing>). 앱 코드에서 `renderMedia()`를 부르는 것은
  자동화로 본다(<https://www.remotion.dev/docs/license/faq>). 네이티브 앱 배포에는 별도 조항이
  있다. 렌더 보고 의무, 마지막 버전 후 1년간 라이선스 유지, 끌 수 없는 클라이언트 렌더
  텔레메트리가 그것이다(<https://www.remotion.dev/docs/terms>).
- **구조는 b2와 같다.** Chrome Headless Shell을 첫 렌더 때 내려받고 탭 여러 개로 스크린샷을
  찍는다(<https://www.remotion.dev/docs/miscellaneous/chrome-headless-shell>). 속도와 크기
  특성이 b2를 넘을 근거가 없다.

---

## 4. 결정성 — b1의 캡처 방식

**b1은 처음 구성에서 결정적이지 않았다.** 첫 정식 측정에서 같은 입력을 두 번 렌더한 mp4가
1500프레임 전부 달랐고, 경계 2곳이 한 프레임 늦었다. 이 장은 원인과 채택 구성을 적는다.
원자료는 `b1-variants.json`이다. 비교 대상은 mp4가 아니라 **캡처한 원본 비트맵의 SHA-1**이다.
mp4로 비교하면 원본 프레임 하나의 차이가 H.264 참조 프레임을 타고 뒤 프레임 전부로 번진다.
"1500프레임 전부 다름"이 실제로는 원본 213프레임이었다.

| 변형 | 결정성 스위치 | 창 | 렌더 (2회) | 원본이 다른 프레임 | 경계 불일치 |
| --- | --- | --- | --- | --- | --- |
| `paint` — 시킹 직후 `invalidate` → `paint` 이벤트 | 끔 | 1 | 16.9 / 16.7초 | 161 | **14 (전부 한 프레임 늦음)** |
| `paint-raf` — rAF 두 번 뒤 `paint` | 끔 | 1 | 23.9 / 23.8초 | 174 | 0 |
| `capture` — rAF 두 번 뒤 `capturePage` | 끔 | 1 | 48.5 / 49.0초 | 1 | 0 |
| `paint-raf` | 켬 | 1 | 26.2 / 26.2초 | 22 | 0 |
| **`capture`** | **켬** | **1** | 58.6 / 47.0초 | **0** | **0** |
| **`capture` (채택)** | **켬** | **4** | **35.8 / 41.5초** | **0** | **0** |
| `capture-direct` — rAF 없이 `capturePage` | 켬 | 1 | 42.5 / 39.6초 | 20 | 0 |
| `capture-direct` | 켬 | 4 | 35.2 / 34.7초 | 270 | 5 |

읽는 법:

- **`paint` 이벤트는 시킹을 반영하지 않은 그림을 준다.** `invalidate()` 직후의 첫 `paint`는
  직전 상태다. 그래서 경계가 체계적으로 한 프레임 늦다. 빠르다는 이유로 이 경로를 고르면
  #122의 "미리보기와 mp4 차이 1프레임 이내"가 렌더 쪽에서부터 깨진다.
- **흔들림의 원인은 컴포지터 스레드다.** opacity·transform 애니메이션은 Chromium 컴포지터가
  메인 스레드와 따로 진행한다. 메인 스레드에서 `currentTime`을 고정해도 그 값이 합성에
  반영되는 시점이 실행마다 다르다. 흔들린 프레임이 크로스페이드(122~130)와 카드 진입·정답
  확대 구간에 몰린 것이 그 근거다. 정지 구간(예: 290)은 원본이 늘 같았다.
- **채택 구성은 셋의 조합이다.** (1) 결정성 스위치는 `run-all-compositor-stages-before-draw`,
  `disable-threaded-animation`, `disable-threaded-scrolling`, `disable-checker-imaging`,
  `disable-new-content-rendering-timeout`이다. (2) rAF 두 번 뒤 `capturePage`. (3) 창을 연 뒤
  첫 캡처를 버린다. 스위치만 켜고 첫 캡처를 쓰면 프레임 0 하나가 실행마다 달랐다
  (최대 채널 차 14). 셋 중 하나라도 빼면 위 표의 아래쪽 행이 된다.
- **창을 늘려 빨라지는 것은 rAF 대기를 겹치기 때문이다.** rAF를 빼는 지름길(`capture-direct`)은
  창 4개에서 경계까지 어긋났다.
- **결정성 스위치와 `disableHardwareAcceleration()`은 앱 전역이다.** 앱 UI 프로세스에서 켤 수
  없으므로, 렌더는 **별도 Electron 프로세스**로 띄운다. 하네스가 이미 그렇게 돈다(7.2).

**증거의 범위.** 채택 구성은 정식 측정 2회에 더해, 변형 실험과 조사 중의 실행을 합쳐 창 1개와
4개에서 각각 2회 이상 원본이 일치했다. 확률적인 흔들림을 "일어나지 않는다"로 증명한 것은
아니다. 그래서 #135는 이 검증, 즉 두 번 렌더 비교와 마커 경계를 테스트로 가져가야 한다.

---

## 5. 한글 폰트 렌더 품질

![질문 2줄과 정답의 1:1 잘라내기](108-render-engine/frames/text-crop.png)

번들 Pretendard(500/700/800)를 네 후보가 모두 그대로 쓴다. 획 두께, 안티에일리어싱, 자간에서
눈에 띄는 차이가 없다. 차이는 **세로 위치 몇 픽셀**이다. (a)는 `drawtext`의 `text_h`(잉크
높이) 기준으로 가운데를 잡고, HTML과 Skia는 폰트 메트릭 상자(CSS `line-height: 1`) 기준이다.
이것은 품질 문제가 아니라 기준의 문제이고, CSS가 기준이 되면 사라지는 종류의 차이다. D1 확정
스펙 2장의 "같은 숫자가 같은 그림을 만들지 않는 지점"이 이 종류였다.

`%`와 `‘’`가 든 문제는 네 후보 모두 정상으로 나왔다. (a)는 `textfile` + `expansion=none`으로
막았고, HTML과 Skia에는 원래 이스케이프할 것이 없다.

---

## 6. 크기와 라이선스

| 후보 | 더해지는 것 | 실측 크기 (설치 후) | 라이선스 | 출처 |
| --- | --- | --- | --- | --- |
| (a) | 없음 | 0 | FFmpeg (빌드에 따라 LGPL/GPL) — 현행 전제 그대로 | #25, #110 |
| (b1) | 장면 HTML/CSS/JS (KB 단위) | **0** — Electron 런타임 361MB(`dist/`)는 이미 배포본에 있다 | Electron MIT, Chromium BSD-3 + 제3자 고지 — 이미 배포 중 | <https://www.electronjs.org/docs/latest/tutorial/offscreen-rendering> |
| (b2) | Playwright Python 패키지(Node 드라이버 포함) + chromium headless shell | 116MB + 288MB = **약 404MB** (`--only-shell` 기준. 일반 Chromium 453MB는 불필요) | Playwright Apache-2.0, Chromium BSD-3 + 제3자 | <https://playwright.dev/python/docs/browsers> |
| (c) | skia-python 확장 모듈 + 의존 numpy | 16MB + 34MB = **약 50MB** | BSD-3 (skia-python, Skia) | <https://github.com/kyamagu/skia-python/blob/main/LICENSE> |
| (d) | Remotion 패키지 + Chrome Headless Shell (첫 렌더 때 다운로드) | 재지 않음 | Remotion 자체 라이선스 (3.4) | 3.4 |

크기는 이 머신에 설치된 폴더를 잰 값이다(`du -sm`). b2의 headless shell은 Windows 기본 위치
`%LOCALAPPDATA%\ms-playwright`에 설치된다. 배포본에 넣으려면 `PLAYWRIGHT_BROWSERS_PATH`로 위치를
옮겨 함께 묶어야 한다.

---

## 7. 채택안에서 각 자리가 맡는 일

### 7.1 FFmpeg에 남는 역할 (#110의 입력)

b1에서 FFmpeg는 **그림을 그리지 않는다.** 하네스의 렌더 명령이 실제로 쓴 것과, 현행 오디오
체인(`audio_mix.py`·`tts/`)이 쓰는 것을 합친 목록이다.

| 범주 | 필요 | 쓰는 곳 |
| --- | --- | --- |
| 영상 입력 | `rawvideo` 디먹서(stdin, `bgra`) | Electron 캡처 → 인코더 |
| 영상 인코더 | **`libx264`**, 픽셀 형식 변환(`bgra` → `yuv420p`) | 최종 mp4 |
| 오디오 디코더 | `mp3` (낭독 세그먼트·효과음·배경음악), `m4a`·`wav` (배경음악) | `audio_mix.MUSIC_FILE_EXTENSIONS` |
| 오디오 필터 | `adelay` · `amix` · `anullsrc` · `apad` · `asplit` · `aformat` · `volume`(표현식, `eval=frame`) · `alimiter` | 낭독 배치·효과음·ducking·리미터 (#16, #23, #35) |
| 오디오 인코더 | `aac`, 그리고 `voice.mp3`를 쓰는 `libmp3lame` | 최종 mp4, 중간 산출물 |
| 먹서 | `mp4`(`+faststart`), `mp3` | |
| 측정 | `ffprobe` | 세그먼트 길이 실측 (#14) |

**더는 필요 없는 영상 필터:** `drawtext`, `drawbox`, `gradients`, `zoompan`, `overlay`, `xfade`,
`fade`, `color`, `crop`, `scale`(프리뷰 축소). 텍스트를 그리지 않으므로 **libfreetype과
fontconfig도 필요 없다.**

#110이 볼 점은 하나다. **`libx264`는 GPL이다.** LGPL 빌드로 가려면 H.264 인코더를 바꿔야
한다. Windows의 `h264_mf`(Media Foundation)가 그 후보이고, 이 스파이크는 재지 않았다.

### 7.2 진입점 — 렌더는 별도 Electron 프로세스

- 하네스는 `electron b1_electron/main.js <job.json>`이다. 잡 파일에는 타임라인, 인코더 명령,
  옵션이 들어 있다. 창을 열고 장면을 읽는 데 0.15~0.3초(창 1~4개)가 걸리고, 결과는 stdout JSON 한 줄이다.
  Python이 FFmpeg를 자식으로 띄우던 것과 같은 모양이고, 그 자리에 Electron이 하나 더 끼어
  FFmpeg를 띄운다.
- **앱 UI 프로세스에서 렌더하지 않는다.** 결정성 스위치와 하드웨어 가속 끄기가 프로세스
  전역이라서다(4장). 배포본에서는 같은 앱 exe를 렌더 모드 인자로 다시 띄우는 형태가 된다.
- **CLI는 Electron 없이 렌더할 수 없다.** 개발 환경에서는 `node_modules`의 electron을 띄우면
  된다. Python만 있는 환경이 요구되면 b2가 같은 HTML로 픽셀 동일 결과를 내므로, 장면 코드를
  버리지 않고 옮겨 갈 수 있다(8장).
- 유지할 계약은 #135의 목록 그대로다. `scenes.json`만 읽는 경계, `align()`, 임시 파일 렌더 후
  교체, 진행 이벤트다. 하네스는 앞의 둘을 이미 지킨다. 타임라인은 Python의 `align()` 값을
  받는다.

### 7.3 미리보기 (#122의 입력)

같은 `scene/index.html`을 앱 렌더러에서 시킹 없이 재생하면 실시간 미리보기가 된다
(`playPreview`). document timeline이 실제 시간을 따른다. 이 스파이크는 그 경로를 띄워 보기만
했고, 낭독 동기화와 "1프레임 이내" 측정은 #122가 한다. 이 스파이크가 넘기는 사실은 두 가지다.
**렌더 쪽 프레임은 결정적이고 경계가 `align()`과 일치한다**는 것과, **`paint` 이벤트 경로는 한
프레임 늦다**는 것이다(4장).

---

## 8. 다시 여는 조건

- **렌더 시간이 영상 길이를 넘는다.** 이 머신의 여유는 약 1.3배다. 사용자 환경 보고나 저사양
  측정에서 실시간을 넘으면 다음 순서로 본다. GPU 가속 캡처(결정성 재검증 필요) → 창 수 조정 →
  변하지 않는 레이어의 캐시. 그래도 넘으면 (a)와의 혼합(정적 요소만 HTML)을 검토한다.
- **Electron 업그레이드 뒤 결정성 검증이 깨진다.** #135가 테스트로 가져갈 두 번 렌더 비교와
  마커 경계가 그 신호다. 스위치 이름은 Chromium 내부 플래그라 예고 없이 바뀔 수 있다.
- **Electron 없이 렌더해야 하는 요구가 생긴다.** 서버 렌더나 Python만 있는 CLI 같은 경우다.
  b2로 옮긴다. 장면 코드는 그대로이고 결과는 픽셀 동일하며(1장), 비용은 약 404MB다.
- **앱 프레임워크가 Electron에서 바뀐다.** 스파이크 #25 8장의 Tauri 전환이 그 예다. 시스템
  WebView에는 오프스크린 캡처와 결정성 스위치가 없으므로 b2를 다시 본다.

---

## 9. 하네스 구성

| 파일 | 역할 |
| --- | --- |
| `spec.json` | 테스트 장면 정의 (모든 후보 공통) |
| `common.py` | 타임라인(`align()`), 인코더 명령, 낭독 대역, 결정성·경계 검증, 샘플 추출 |
| `run.py` | 후보 실행·측정 진입점 → `results.json` |
| `a_ffmpeg.py` | (a) 필터 그래프 생성 + Pillow 사전 렌더 |
| `scene/index.html`, `scene/scene.js` | (b1)·(b2) 공통 장면. CSS `@keyframes` + 시킹 |
| `b1_electron/main.js` | (b1) 오프스크린 창 N개 → 캡처 → FFmpeg stdin |
| `b1_variants.py` | (b1) 캡처 방식 8가지 비교 → `b1-variants.json` |
| `b2_playwright.py` | (b2) Playwright 페이지 N개 → PNG → FFmpeg |
| `c_skia.py` | (c) skia-python 래스터 → FFmpeg stdin |
| `figures.py` | `frames/montage.png`, `frames/text-crop.png` |
| `package.json` | 하네스 전용 Electron. 앱(`app/`)의 의존성과 분리한다 |

렌더 결과와 중간 파일은 `work/`에 남고 커밋하지 않는다.
