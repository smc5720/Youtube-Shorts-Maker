# Youtube-Shorts-Maker

완성된 퀴즈 문제 파일 하나로 **세로 쇼츠(1080×1920)와 가로 롱폼(1920×1080)** 을 만드는 CLI.

문제·정답·해설·업로드 메타데이터를 YAML 파일에 적어 넣으면, LLM을 부르지 않고 음성(TTS) →
타임라인 → 자막 → 렌더를 거쳐 MP4가 나옵니다. 파일은 사람이 써도 되고 Claude Code에게 시켜도
됩니다. 쓰는 사람은 **Claude Code 사용자**를 전제로 합니다(PRD 14.1 "제품 방향").

## 바로 써 보기

문제 파일을 하나 씁니다. 형식은 [퀴즈 스펙 3.4](docs/types/quiz.md), 전체 예시는
[`examples/quiz.yaml`](examples/quiz.yaml)입니다.

```yaml
hook: 상식 고수만 다 맞히는 퀴즈
cta: 몇 개 맞혔는지 댓글로!
questions:                    # 쇼츠 3~5문제 / 롱폼 10~30문제
  - question: 태양계에서 가장 큰 행성은?
    answer: 목성
    explanation: 지름이 지구의 약 11배다
  # …
metadata:                     # 업로드할 때 붙여넣을 값. 전부 필수
  titles: [상식 퀴즈 3문제, 이거 다 알면 상식왕, 3초 안에 맞혀 보세요]
  description: 행성, 한글, 물의 끓는점까지 상식 퀴즈 세 문제.
  tags: [상식, 퀴즈]
```

그다음 명령 한 줄입니다.

```bash
shorts-maker --quiz-file examples/quiz.yaml                 # 쇼츠 → final_short.mp4
shorts-maker --quiz-file 문제30개.yaml --format long        # 롱폼 → final_long.mp4
shorts-maker --quiz-file 문제11개.yaml --format all         # 롱폼 1편 + 쇼츠 여러 편
shorts-maker --frames outputs/run-20261203-101500           # 장면별 정지 프레임 PNG로 확인
```

결과는 `outputs/run-{timestamp}/`에 남습니다. 고칠 것이 있으면 **YAML 파일을 고쳐 다시
실행합니다** — 새 run 디렉터리가 생기고 이전 결과는 그대로 남습니다. Claude Code에게
"`examples/quiz.yaml` 형식으로 ○○ 퀴즈 4문제를 써 줘"라고 시켜 파일을 만들고, `--frames`의
PNG를 읽혀 글자가 넘치지 않는지 확인하게 할 수 있습니다.

## 파이프라인

```
문제 파일(YAML) ─┐
주제 한 줄 ──────┴→ (주제일 때만) LLM 생성 → 블라인드 검증
  → 장면 구성 → 메타데이터 → 음성 합성(TTS) → 실측 길이로 타임라인 확정 → 자막
  → 렌더 → final_short.mp4 / final_long.mp4
```

LLM은 **로컬 `claude` CLI만** 씁니다(API 키 경로는 없습니다). 문제 파일 입력은 LLM을 부르지
않으므로 `claude` CLI가 없어도 됩니다. 업로드는 사람이 합니다 — 자동화는 구현하지 않기로
했습니다(PRD 14.1 "업로드 자동화").

## 준비물

| 필요한 것 | 왜 |
| --- | --- |
| Python 3.11 이상 | 개발 환경은 3.13에서 확인 |
| **FFmpeg / ffprobe** (PATH) | 음성 길이 실측, 오디오 믹싱과 영상 인코딩. 파이썬 래퍼 없이 명령을 직접 부릅니다 |
| **Chromium (Playwright headless shell)** | 장면을 그립니다. 설치 뒤 한 번 받습니다 — 아래 [설치](#설치) |
| 네트워크 | 기본 TTS(Edge TTS)가 외부로 나갑니다 |
| `claude` CLI (로그인 상태) | `--topic` 경로만. `llm.providers.claude_cli.binary`로 바꿉니다 |
| Node.js | 얼린 편집 앱을 띄울 때만 ([편집 앱](#편집-앱-얼림)) |

## 설치

```bash
python -m venv .venv
.venv/Scripts/activate        # Windows. macOS·Linux는 source .venv/bin/activate
pip install -e ".[dev]"
python -m playwright install chromium --only-shell   # 장면을 그리는 브라우저 (약 290MB, 한 번만)
```

실행만 할 것이라면 `pip install -e .`입니다. 브라우저 설치는 어느 쪽이든 필요합니다 — 없으면
렌더·정지 프레임이 이 명령을 알려 주며 멈춥니다. 받는 자리는 사용자 캐시(Windows는
`%LOCALAPPDATA%\ms-playwright`)라 저장소를 다시 받아도 그대로 씁니다.

## CLI

`shorts-maker` 또는 `python -m shorts_maker`로 부릅니다. 실행마다
`outputs/run-{timestamp}/` 디렉터리가 새로 생기고 이전 결과는 그대로 보존됩니다. 실행 로그는
`run.log`, 그 실행이 실제로 쓴 설정 전체는 `config.used.yaml`로 남습니다.

`config.used.yaml`은 기록이지 입력이 아닙니다 — 고쳐도 그 run이 다시 돌지 않습니다. 대신
그대로 복사해 `--config`로 넘기면 같은 설정으로 새 run을 만들 수 있습니다.

### 입력 네 갈래 — 정확히 하나가 필수

**완성된 문제 파일** — 문제·정답·해설·업로드 제목/설명/태그를 다 쓴 YAML 파일을 넣으면
**LLM을 부르지 않고** 그대로 영상을 만듭니다. 적은 글자가 그대로 화면·낭독·`metadata.json`이
됩니다. 형식은 [퀴즈 스펙 3.4](docs/types/quiz.md), 예시는 [`examples/quiz.yaml`](examples/quiz.yaml)입니다.

```bash
shorts-maker --quiz-file examples/quiz.yaml
shorts-maker --quiz-file 문제30개.yaml --format long   # 가로 16:9 롱폼 → final_long.mp4
shorts-maker --quiz-file 문제11개.yaml --format all    # 롱폼 1편 + 쇼츠 3편(4·4·3문제)
```

`--format long`이면 같은 형식의 파일에서 **가로 1920×1080 롱폼**을 만듭니다. 문제 수는 쇼츠
3~5, 롱폼 10~30이고, 롱폼은 이 입력에서만 만들 수 있습니다.

`--format all`이면 한 파일(3~30문제)에서 **롱폼 1편과 3~5문제 쇼츠 여러 편**을 한 번에 만듭니다.
`outputs/run-…/` 아래에 `long/`·`short-01/`…이 생기고 각각이 보통의 run 디렉터리입니다. 10문제
미만이면 롱폼 없이 쇼츠만 만듭니다. 쇼츠의 업로드 제목·설명·태그를 따로 쓰려면 파일에
`shorts_metadata`를 적습니다(모든 쇼츠가 같이 씁니다). 한 편이 실패하면 나머지는 그대로 만들고,
요약에 나온 대로 그 하위 디렉터리에 `--resume`을 하면 됩니다.

문제마다 `choices`(보기 2~4개)를 적으면 **보기 선택형**이 됩니다 — 질문 아래 A·B·C·D 보기가
뜨고 정답 장면에서 정답 보기가 강조됩니다. 모든 문제에 적거나 모두 빼야 하고, `answer`는 보기 중
하나와 글자가 같아야 합니다. 예시는 [`examples/quiz-choices.yaml`](examples/quiz-choices.yaml)입니다.

칸이 빠졌거나 글자 수 상한을 넘었거나 문제 수가 형식의 범위를 벗어나면, run 디렉터리를 만들기 전에
"문제 2 answer: 필수 칸이 없다"처럼 위치를 말하며 멈춥니다(종료 코드 3). 사람이 쓴 문제는
검증 대상이 아니므로 `--fail-on-flagged`에도 걸리지 않습니다. Claude Code에게 "이 형식으로
○○ 퀴즈 4문제를 써 줘"라고 시켜 파일을 만들 수 있습니다.

**주제 한 줄** — LLM이 문제를 만들고 검증합니다.

```bash
shorts-maker --topic "세계 지리 상식 퀴즈"
```

**이어 돌리기** — 실행이 도중에 실패했다면 그 run 디렉터리를 이어서 돌립니다. 없는 산출물만
만들고 있는 것은 그대로 쓰므로, 렌더만 실패했다면 LLM 호출도 음성 합성도 다시 하지 않습니다.
설정은 그 run의 `config.used.yaml`에서 오고, 이미 있는 `project.json`은 다시 만들지
않습니다.

```bash
shorts-maker --resume outputs/run-20260820-101500
shorts-maker --resume outputs/run-20260820-101500 --force render   # 영상이 있어도 다시 인코딩
```

**모델은 부르지 않습니다.** 그래서 `config.used.yaml`·`scenes.json`·`metadata.json` 중
하나라도 없는 run(콘텐츠 생성이나 메타데이터 단계에서 멈춘 run)은 이어 돌릴 수 없고, 무엇이
없는지 알려주며 멈춥니다 — 그때는 새로 실행합니다. 콘텐츠를 **고쳐서** 반영하려는 것이라면
이어 돌리기가 아니라 YAML 파일을 고쳐 새로 실행하는 것입니다.

**정지 프레임** — 만든 run 디렉터리의 장면마다 한가운데 프레임을 PNG로 뽑습니다. 렌더하지
않고 브라우저 하나로 장면 전부를 찍으며(수 초), 최종 영상과 같은 장면 페이지로 그립니다.
Claude Code에게 이 PNG를 읽혀 글자가 넘치거나 겹치지 않는지 확인하는 용도입니다.

```bash
shorts-maker --frames outputs/run-20260820-101500           # → frames/scene-000.png …
shorts-maker --frames outputs/run-20260820-101500/short-01  # --format all은 편마다
```

`scenes.json`과 `project.json`이 있는 run이면 됩니다 — 렌더만 실패한 run도 됩니다. 다시 뽑으면
`frames/`를 통째로 바꿉니다. 쇼츠는 1080×1920, 롱폼은 1920×1080입니다.

### 인자

| 인자 | 기본값 | 설명 |
| --- | --- | --- |
| `--quiz-file` | (넷 중 하나 필수) | 문제·정답·해설·메타데이터를 다 쓴 YAML 파일. LLM을 부르지 않음 |
| `--topic` | (넷 중 하나 필수) | 쇼츠로 만들 주제 한 줄 |
| `--resume` | (넷 중 하나 필수) | 이어서 돌릴 기존 run 디렉터리 |
| `--frames` | (넷 중 하나 필수) | 기존 run 디렉터리의 장면별 정지 프레임을 `frames/`에 PNG로 뽑음 |
| `--type` | `quiz` | 쇼츠 타입 |
| `--format` | `short` | 화면 형식. `short` 세로 쇼츠(3~5문제) / `long` 가로 16:9 롱폼(10~30문제, `--quiz-file` 전용) / `all` 한 파일에서 롱폼 + 쇼츠 여러 편(3~30문제, `--quiz-file` 전용) |
| `--out` | `outputs` | run 디렉터리를 만들 상위 경로 |
| `--config` | `./config.yaml` | 설정 파일 경로. 없으면 기본값으로 동작 |
| `--fail-on-flagged` | off | 검수 필요 항목이 있으면 종료 코드 4로 멈춤 (산출물은 그대로 남음) |
| `--force` | (없음) | `--resume`에서 산출물이 있어도 다시 만들 단계: `segments` / `render`. 여러 번 지정 가능 |
| `-v`, `--verbose` | off | 디버그 로그를 콘솔에도 출력 (`run.log`에는 항상 남음) |
| `--version` | | 버전을 출력하고 종료 |

위 표의 `--type`·`--out`·`--config`·`--fail-on-flagged`는 **생성 실행에서만 뜻이 있습니다** —
`--resume`·`--frames`와 함께 주면 거부합니다. 이어 돌리기는 그 run의 설정 기록과 산출물로 돌기 때문에,
받아 놓고 무시하면 반영됐다고 오해하게 됩니다.

### 종료 코드

| 코드 | 뜻 |
| --- | --- |
| 0 | 성공. **검수 필요(flagged) 항목이 있어도 영상이 나오면 0입니다** |
| 1 | 실행 중 오류 (LLM·TTS·렌더 실패 등). 그 지점까지의 산출물은 남습니다 |
| 2 | 인자가 잘못됨 (argparse) |
| 3 | 설정 오류. run 디렉터리를 만들기 **전에** 걸립니다 |
| 4 | `--fail-on-flagged`를 준 실행에서 검수 필요 항목이 있음 |

### 산출물

| 파일 | 내용 |
| --- | --- |
| `run.log` | 그 실행의 전체 로그. 무엇이 왜 없는지도 여기서 답합니다 |
| `config.used.yaml` | 실제로 쓴 설정 전체. **유일하게 JSON이 아닌 산출물** |
| `quiz.json` | 문제 세트와 블라인드 검증 결과(`verify.status` · `confidence`) — 퀴즈 타입 |
| `scenes.json` | 장면 목록과 확정된 길이·타임라인. **공통 파이프라인이 읽는 유일한 콘텐츠 계약** |
| `metadata.json` | 업로드용 제목·설명·태그 후보 |
| `audio/seg-*.mp3` | 낭독 장면별 세그먼트 오디오 |
| `audio/segments.json` | 같은 run 안에서 사람이 교체한 세그먼트를 지키는 재사용 기록 |
| `voice.mp3` | 세그먼트를 타임라인 위에 배치한 낭독 트랙 |
| `captions.srt` | 외부 재생기용 자막 트랙 (화면 번인과는 다른 층) |
| `project.json` | 렌더 설정과, 얼린 편집 앱이 얹는 편집(`render.scene_overrides` · `review`)이 사는 자리 |
| `final_short.mp4` | 쇼츠. 1080×1920 · h264 · yuv420p · 30fps, 오디오 aac 한 스트림 |
| `final_long.mp4` | 롱폼(`--format long`). 1920×1080, 나머지 규격은 쇼츠와 같음 |
| `frames/scene-*.png` | 장면별 정지 프레임. **`--frames`를 실행했을 때만** |

`script.txt`·`summary.json`은 **타입에 따라 생기지 않으며, 없는 것이 실패가 아닙니다** — 퀴즈
타입은 만들지 않습니다.

화면에는 후킹 → 질문 → 카운트다운(숫자와 진행 바) → 정답 공개(주관식은 정답 확대·색 전환,
보기 선택형은 정답 보기 강조) → 해설 자막 → CTA가 번인되고, 카운트다운 비프와 정답 효과음이 함께 믹스됩니다.

## 설정

설정 파일은 선택입니다. 없으면 전부 기본값으로 동작합니다. 값을 바꾸려면
[`config.example.yaml`](config.example.yaml)을 `config.yaml`로 복사한 뒤 바꿀 키만 남기면
됩니다 — 나머지 키는 기본값을 씁니다.

```bash
cp config.example.yaml config.yaml
```

우선순위는 **CLI 오버라이드 > `config.yaml` > 기본값**입니다. 알 수 없는 키나 타입이 맞지
않는 값은 run 디렉터리를 만들기 **전에** 오류로 걸러지고, 발견된 문제를 한 번에 모아서
보여줍니다. 해석된 설정 전체는 `run.log`와 그 run의 `config.used.yaml`에 남습니다.

자주 손대는 키만 추려 두면 이렇습니다. 각 키의 뜻과 제약은 `config.example.yaml`의 주석에
있습니다.

| 하려는 것 | 키 |
| --- | --- |
| 문제 수·카운트다운 길이 바꾸기 | `quiz.question_count`(3~5) · `quiz.countdown_sec` |
| 색 테마 바꾸기 | `render.theme` (`aurora` · `paper` · `mint`) |
| CTA 두 줄 바꾸기 | `render.cta_punch` · `render.cta_tail` (꼬리 줄은 기본이 비어 있고, 비면 그리지 않습니다) |
| 음성 바꾸기 | `tts.voice` |
| 생성·검증 모델 갈라 쓰기 | `llm.generator.model` · `llm.verifier.model` (같으면 블라인드 검증력이 약해집니다) |
| 검수 임계값 조정 | `llm.verifier.confidence_threshold` · `llm.verifier.runs` |
| 배경음악 깔기 | `audio.music`(경로) · `audio.music_volume` · `audio.music_duck` |

**배경음악은 기본이 꺼짐입니다.** 기본 제공하지 않으므로 경로를 직접 적어야 하며 그 경로와 라이선스 확인
책임이 `run.log`에 남습니다. 예전 렌더러의 배경 프리셋·배경 파일·배경 모션·자막 색 프리셋 키는
지웠습니다 — 그 키가 든 `config.yaml`은 모르는 키로 거부되고, 그 전에 만든 run은 그대로
`--resume`·`--frames`로 열립니다.

## 편집 앱 (얼림)

`app/`에 Electron + React 편집 앱이 있지만 **2026-12-03에 얼렸습니다**(PRD 14.1 "편집 앱").
코드는 남아 있고 테스트·스모크가 깨질 때만 고칩니다 — **새 기능은 넣지 않으며 롱폼 run을
여는 것도 범위 밖입니다.** 고치는 자리는 YAML 파일이고, 렌더 전 화면 확인은 `--frames`입니다.

띄우는 방법(저장소 루트에 `.venv`가 있어야 백엔드가 뜹니다):

```bash
cd app
npm install
npm start          # 빌드하고 앱을 띄운다
npm run dist       # Windows zip 배포본 (pip install -e ".[dist]" 필요, FFmpeg·Chromium은 동봉하지 않음)
```

`Ctrl+O`로 쇼츠 run 디렉터리를 열어 장면 길이·자막 문구·문제를 고치고 재생성 →
렌더하면 같은 run의 `final_short.mp4`가 갱신됩니다. 사람이 얹은 편집은 `project.json`에
들어갑니다. 앱이 빈 화면에서 멈췄다면 `SHORTS_APP_LOG`(기본 `userData/app.log`)를 봅니다 —
Windows에서 Electron의 stdout은 부모 셸에 붙지 않습니다. 배치·경계·배포본 구조는
[`app/README.md`](app/README.md)에 있습니다.

## 테스트

venv의 인터프리터로 돌립니다.

```bash
.venv/Scripts/python.exe -m pytest                          # 전체
.venv/Scripts/python.exe -m pytest tests/test_e2e_smoke.py  # 전 구간만 (약 6분, 렌더 3회)
cd app && npm run smoke && npm run typecheck                # 얼린 앱
```

전 구간 스모크(`tests/test_e2e_smoke.py`)는 주제 한 줄·문제 파일·`--format all`로
`final_short.mp4`·`final_long.mp4`까지 지납니다. LLM과 TTS만 픽스처로 바꾸고 FFmpeg·`ffprobe`·Chromium은 진짜를 쓰므로 네트워크 없이 돌고, 그 셋 중 하나가 없는
환경에서는 그 파일만 건너뜁니다. 앱 스모크의 프리뷰·렌더 시나리오도 FFmpeg와 Chromium을 요구합니다.

### 로컬 실전 모드

픽스처 모드가 지나지 않는 것 — **모델이 낸 문제의 품질, 실제 음성, 화면에 그려진 결과** — 은
사람이 봅니다. 실제 provider로 한 번 돌립니다(네트워크 필요, `--topic`은 `claude` CLI 로그인도).

```bash
shorts-maker --quiz-file examples/quiz.yaml --verbose
shorts-maker --topic "세계 지리 상식" --verbose
```

| 대상 | 확인할 것 |
| --- | --- |
| 산출물 | 위 산출물 표의 파일이 모두 있는가(`frames/`·`final_long.mp4` 제외). `script.txt`·`summary.json`은 이 경로에서 **생기지 않아야** 합니다 |
| 규격 | `ffprobe -v error -show_entries stream=codec_name,width,height,r_frame_rate,pix_fmt -of default=nw=1 outputs/run-*/final_short.mp4` → 1080×1920 / `h264` / `yuv420p` / `30/1`, 오디오는 `aac` 한 스트림 |
| 화면 | 후킹 → 질문(`Q1/N`) → 카운트다운 숫자와 진행 바 → 정답 확대·색 전환 → 해설 자막 → CTA 두 줄이 순서대로 나오는가. 글자가 안전 영역을 벗어나거나 줄바꿈이 어색하지 않은가 |
| 소리 | 낭독이 후킹·질문·정답·CTA 장면 시작과 맞는가, 카운트다운 비프가 초마다 들리는가, 정답 효과음이 정답 장면 앞머리에 오는가, 음량이 튀지 않는가 |
| 자막 | `captions.srt`를 재생기에 얹었을 때 타임코드가 화면과 맞는가 |
| 검수 | (`--topic`만) 콘솔의 `검수 필요` 경고와 `quiz.json`의 `verify.status`·`source`. 문제 파일은 `authored`로 검수 대상이 아닙니다. **flagged가 있어도 영상은 나오고 종료 코드는 0입니다** — 멈추려면 `--fail-on-flagged`(종료 코드 4)를 붙입니다 |

내용이 마음에 들지 않으면 파일을 고쳐(또는 같은 주제로) 다시 실행합니다. 새 run 디렉터리가 생기고 이전
결과는 그대로 남습니다.

## 문제가 생겼을 때

| 증상 | 볼 곳 |
| --- | --- |
| 실행이 시작도 못 하고 멈춘다 (종료 코드 3) | 설정 오류입니다. 콘솔이 문제 키를 모아서 보여줍니다 |
| `ffmpeg`/`ffprobe`를 찾을 수 없다고 한다 | FFmpeg가 PATH에 있는지 확인합니다 |
| 렌더만 실패했다 | `--resume`으로 이어 돌립니다. LLM·TTS를 다시 부르지 않습니다 |
| 문제 파일이 거부된다 (종료 코드 3) | 콘솔이 "문제 2 answer: …"처럼 위치를 말합니다. 글자 수·줄 수 상한은 퀴즈 스펙 3.4 |
| 렌더가 `playwright install chromium --only-shell`을 알려 주며 멈춘다 | 장면을 그리는 브라우저가 없습니다. 그 명령을 한 번 실행합니다 |
| playwright를 올린 뒤 "Executable doesn't exist"로 멈춘다 | 브라우저 리비전이 패키지 버전에 묶여 있습니다. 같은 설치 명령을 다시 실행합니다 |
| 무엇이 왜 없는지 모르겠다 | 그 run의 `run.log`가 답합니다 |

## 문서

- [PRD](docs/PRD.md) — 기획과 확정 결정 (14장이 결정 목록)
- [기여 가이드](CONTRIBUTING.md) — 이슈 기반 작업 방식, 라벨 체계, 이슈 리파인먼트 절차
- [퀴즈 타입 스펙](docs/types/quiz.md) — 상식/지식 퀴즈 (문제 파일 형식 3.4, 주관식·보기 선택형)
- [D1 영상 디자인 스펙](docs/design/d1-video-design-spec.md) — 화면 좌표·크기·색·타이밍
- [영상 디자인 v2 브리프](docs/design/v2/video-brief.md) — 다음 디자인의 요구사항 (시안·스펙이 아니다)
- [D2 앱 UI 스펙](docs/design/d2-app-design-spec.md) — 얼린 앱의 토큰·레이아웃·상태 표기
- [`app/README.md`](app/README.md) — 앱의 배치와 경계
- `docs/spikes/` — 결정의 근거가 된 실측 기록

## 개발 워크플로

작업은 **GitHub 이슈 단위**로 진행합니다. 새 이슈는 `status: needs-refinement`로
시작해 [리파인먼트](CONTRIBUTING.md#3-이슈-리파인먼트)를 거쳐 `status: ready`가 된 뒤
착수합니다. 자세한 규칙은 [CONTRIBUTING.md](CONTRIBUTING.md)를 참고하세요.
