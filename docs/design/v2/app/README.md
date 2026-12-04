# 앱 디자인 v2 — Claude Design 산출물

- 이슈: [#197](https://github.com/smc5720/Youtube-Shorts-Maker/issues/197) · 브리프 [`../app-brief.md`](../app-brief.md)
- 상태: **받아서 커밋만 했다 (2026-12-04).** 대조와 확정 스펙 `../app-spec.md`는 아직 없다.

**시안이 아니라 확정 스펙이 구현 기준이다.** 이 폴더는 받은 그대로의 기록이다.

## 받은 것

Claude Design 캔버스 "Quizcast 앱 디자인 v2"(2026-12-04)의 `project/` 파일 33개를 그대로 옮겼다
(`claude-design/step1/`). 배치와 제목은 `canvas.json`에 있다.

| 파일 | 내용 |
| --- | --- |
| `App.dc.html` | 앱 컴포넌트 하나. 모든 화면이 `screen`·`data`·`sel` 속성으로 이것을 그린다 |
| `Scene.dc.html` | 미리 보기의 영상 장면 썸네일 컴포넌트 |
| `S01`~`S25-*.dc.html` | 흐름별 화면과 데이터 양 끝(브리프 7장 1·2) — 위 컴포넌트에 속성만 준 파일 |
| `P-Prototype.dc.html` | 클릭할 수 있는 프로토타입(7장 5) |
| `T-Tokens.dc.html` | 디자인 토큰(7장 3) |
| `T-Components.dc.html` | 컴포넌트와 상태(7장 4) |
| `T-Checklist.dc.html` | 원칙 점검표(7장 6) |
| `Main.dc.html` | 화면 구조안 |
| `canvas.json` | 캔버스 배치 |

- 폰트는 번들 Pretendard 500/700/800만 쓴다. `@font-face`의 `/_blob/…` URL은 Claude Design에 올린 그
  세 파일이고 sha256이 `assets/fonts/`와 같다.

| blob | 파일 |
| --- | --- |
| `8078c56cbe8b3efb74a040919e48c081` | `Pretendard-Medium.otf` (500) |
| `733586e25aad8c8f79a15979ab55ff6b` | `Pretendard-Bold.otf` (700) |
| `8699cd8c3b10118dc80c04e99960f046` | `Pretendard-ExtraBold.otf` (800) |
