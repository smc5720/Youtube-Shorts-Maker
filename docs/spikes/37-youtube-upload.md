# YouTube 업로드 자동화 — API·정책 전제와 결론 (#37)

> PRD 8장("업로드 자동화는 YouTube Data API v3 정책과 OAuth 설정을 별도 검토한 뒤 구현한다")과
> 12장(구현 순서의 마지막 항목)이 요구한 검토다. 결론은 **지금 구현하지 않는다**이고, 다시 여는
> 조건을 9장에 둔다.

- 이슈: [#37](https://github.com/smc5720/Youtube-Shorts-Maker/issues/37)
- 일자: 2026-12-03
- **실측이 아닌 유일한 스파이크다.** #1·#2·#25·#31과 달리 하네스가 없다 — 확인하려면 자격증명과
  실제 채널이 필요하고, 성공하면 공개 플랫폼에 영상이 남는다. API 호출·계정 생성·업로드를 하지
  않았다. 근거는 **공식 문서 인용이고 조회 일자는 전부 2026-12-03이다.**
- **아래 수치는 바뀌는 값이다.** 이 문서를 쓰는 동안에도 두 개가 최근에 바뀐 것으로 확인됐다
  (4장의 private 제약 해제가 2026-11-02, 3장의 업로드 쿼터 분리가 2026-06-01). 구현을 다시 열 때는
  표의 출처를 다시 조회한다.

---

## 0. 조사 전제가 하나 뒤집혔다

이슈를 쓸 때의 전제는 "심사받지 않은 API 프로젝트로 올린 영상은 private에 묶인다(2020-07-28
이후 생성 프로젝트)"였고, 그래서 자동화가 할 수 있는 일이 "private 업로드"뿐이라 수동 업로드보다
아끼는 것이 적다는 논리가 서 있었다. **이 제약은 2026-11-02에 해제됐다** (4장). 결론(구현하지
않는다)은 그대로지만 근거가 바뀌었다 — 막는 것은 플랫폼의 private 제약이 아니라 **OAuth 설정
비용, 사람 승인 신호의 부재, 메타데이터의 빈칸**이다 (9장).

---

## 1. OAuth

### 1.1 스코프 — `youtube.upload`가 최소다

| 스코프 | 설명(공식 문구) | `videos.insert` | `thumbnails.set` | `playlistItems.insert` |
| --- | --- | :---: | :---: | :---: |
| `…/auth/youtube.upload` | "Manage your YouTube videos" | O | O | **X** |
| `…/auth/youtube.force-ssl` | "See, edit, and permanently delete your YouTube videos, ratings, comments and captions" | O | O | O |
| `…/auth/youtube` | "Manage your YouTube account" | O | O | O |

- 출처: [OAuth 2.0 Scopes — YouTube Data API v3](https://developers.google.com/identity/protocols/oauth2/scopes),
  [videos.insert](https://developers.google.com/youtube/v3/docs/videos/insert),
  [thumbnails.set](https://developers.google.com/youtube/v3/docs/thumbnails/set),
  [playlistItems.insert](https://developers.google.com/youtube/v3/docs/playlistItems/insert) (조회 2026-12-03)
- **업로드와 썸네일까지는 `youtube.upload` 하나로 된다. 재생목록에 넣는 순간 스코프가 넓어진다** —
  `playlistItems.insert`는 `youtube.upload`를 받지 않고, 받는 셋 중 가장 좁은 것이 "영구 삭제"까지
  포함하는 `youtube.force-ssl`이다. 재생목록 추가를 넣지 않는 이유가 여기 있다 (5장·8장).
- 업로드 가이드의 샘플도 `youtube.upload`만 요청하고 resumable upload를 쓴다
  ([Upload a Video](https://developers.google.com/youtube/v3/guides/uploading_a_video), 조회 2026-12-03).

### 1.2 데스크톱 흐름 — loopback redirect + PKCE

[OAuth 2.0 for Mobile & Desktop Apps](https://developers.google.com/identity/protocols/oauth2/native-app)
(조회 2026-12-03)의 절차:

1. PKCE code verifier·challenge를 만든다(S256 권장). 문서는 "Always use PKCE"라고 적는다.
2. 루프백 주소(`127.0.0.1` 또는 `[::1]`)의 **임의 빈 포트**에 HTTP 리스너를 띄운다.
3. 브라우저를 `accounts.google.com/o/oauth2/v2/auth`로 보낸다(`redirect_uri=http://127.0.0.1:<port>`,
   `scope`, `code_challenge`, `state`).
4. 동의가 끝나면 리스너가 code를 받고 "브라우저를 닫고 앱으로 돌아가라"는 페이지를 돌려준다.
5. `oauth2.googleapis.com/token`에서 code를 토큰으로 바꾼다(`code_verifier` 포함).

이 저장소에 닿는 사실 셋.

- **데스크톱 앱은 public client다** — "Desktop apps are public clients and cannot keep secrets
  confidential." 즉 저장소나 배포본에 client secret을 넣어도 비밀이 아니다. 클라이언트를 하나
  만들어 모두가 쓰게 하면 그 클라이언트의 사용자 상한·심사가 전부 우리 몫이 된다(1.3).
- **OOB(코드 복사·붙여넣기)와 커스텀 URI 스킴은 더 이상 지원하지 않는다.** 남은 데스크톱 경로는
  루프백 하나이고, **브라우저가 열려 있는 대화형 세션이 필요하다.** Claude Code 세션이 CLI를
  부르는 형태에서도 사람이 브라우저에서 한 번 동의해야 한다.
- **설치된 앱에는 refresh token이 항상 발급된다.** 이것을 잃으면 동의를 처음부터 다시 한다 — 그래서
  저장 위치가 결론이 필요한 질문이 된다(2장).

### 1.3 앱 심사(verification)

| 조건 | 출처 문구 | 출처 |
| --- | --- | --- |
| sensitive·restricted 스코프 | "must complete Google's OAuth app verification before being granted access" | [support.google.com/cloud/answer/13463073](https://support.google.com/cloud/answer/13463073) |
| 심사가 필요 없는 경우 | Personal mode("restricted exclusively to the creator's Google Account, do not require verification"), 100명 미만의 한정 사용자("can continue using the app without going through verification"), 개발·테스트 단계, 조직 내부 전용 | [support.google.com/cloud/answer/13464323](https://support.google.com/cloud/answer/13464323) |
| 미심사 앱의 상한 | Testing 상태 테스트 사용자 최대 100명, sensitive 스코프 미승인 앱은 **프로젝트 수명 전체에서 신규 사용자 100명** | [support.google.com/cloud/answer/15549945](https://support.google.com/cloud/answer/15549945), 13464323 |
| 미심사 앱의 화면 | 한정 사용자는 "unverified app" 경고 화면을 클릭해 넘어간다 | 13464323 |

(조회 2026-12-03)

- **`youtube.upload`가 sensitive로 분류되는지는 조회한 페이지에서 확인하지 못했다.** 스코프 표에
  sensitive 열이 없고, 문서는 "Cloud Console의 OAuth 동의 화면 설정에 sensitive 표시가 뜬다"고만
  한다. 구현을 다시 열 때 콘솔에서 확인할 항목이다.
- **이 용도에는 심사가 필요 없다 — 사용자마다 자기 프로젝트를 쓰는 한.** 쓰는 사람이 Claude Code
  사용자(PRD 14.1 "제품 방향")이고 자기 채널에 자기가 올리므로, 각자 Google Cloud 프로젝트와
  OAuth 클라이언트를 만들고 Personal mode 또는 Testing(자기 계정 하나를 테스트 사용자로) 상태로
  쓰면 된다. **반대로 저장소가 클라이언트 하나를 들고 배포하면** 100명 상한과 심사가 걸리고 그
  프로젝트의 소유·운영이 생긴다 — 이 제품이 지려는 비용이 아니다.
- **Personal mode는 조회한 페이지에 "일회성 선택"이라는 것과 생성자 계정 전용이라는 것만 있다.**
  허용 스코프, 개인 Gmail 계정에서 쓸 수 있는지, 아래 7일 만료가 적용되는지는 적혀 있지 않다.

### 1.4 refresh token이 만료되는 조건

[Using OAuth 2.0 — Refresh token expiration](https://developers.google.com/identity/protocols/oauth2#expiration)
(조회 2026-12-03):

- 사용자가 앱의 접근을 취소했다
- **6개월 동안 쓰이지 않았다**
- 사용자가 비밀번호를 바꿨고 토큰에 Gmail 스코프가 있다 (이 용도에는 해당 없음)
- 계정이 발급된 refresh token 수의 상한을 넘었다 — **Google 계정 하나 × OAuth 클라이언트 하나당
  100개**, 넘으면 가장 오래된 것이 조용히 무효가 된다
- 시간 제한 접근을 허락했고 그 기간이 끝났다
- 관리자가 해당 서비스를 Restricted로 두었거나 세션 길이를 넘었다 (Workspace)
- **게시 상태가 "Testing"인 프로젝트는 refresh token이 7일 뒤 만료된다** (이름·이메일·프로필
  스코프만 요청한 경우는 예외 — 업로드는 해당하지 않는다). 15549945는 "Authorizations by a test
  user will expire seven days from the time of consent"라고 같은 내용을 적는다.

**이것이 이 제품에 주는 결론**: 사용자가 자기 프로젝트를 Testing으로 두면 **매주 브라우저 동의를
다시 해야 한다.** In production으로 올리면 미심사 sensitive 스코프 경고가 뜨고, Personal mode가
7일 만료를 피하는지는 문서로 확인되지 않았다. 즉 "한 번 설정하면 계속 된다"를 지금 문서로 보장할
수 없다.

---

## 2. 토큰을 어디에 두는가

**결론: 사용자별 설정 디렉터리 — Windows에서 `%APPDATA%\<앱 이름>\` 아래 파일 하나. run
디렉터리도, 저장소 작업 트리(`.cache/`)도, 실행 파일 옆도, `config.yaml`도 아니다.** (구현하지
않으므로 파일 이름·형식·권한 설정은 정하지 않는다. 다시 열 때의 출발점이다.)

후보별로 버린 이유:

| 후보 | 버린 이유 |
| --- | --- |
| run 디렉터리 | run마다 새로 생기므로 매 실행이 브라우저 동의를 다시 요구한다. **더 큰 이유는 산출물을 사람이 주고받는다는 것** — run 디렉터리를 통째로 넘기면 채널 업로드 권한이 같이 넘어간다. `--format all`은 상위 디렉터리 아래 하위 run이 여럿이라(`long/`·`short-01/`…) 토큰이 편마다 복제된다 |
| `config.yaml` / `config.used.yaml` | **해석된 설정 전체가 `config.used.yaml`로 모든 run 디렉터리에 복사된다** (PRD 14.1 "run 실행 설정 기록"). 비밀 값을 config 키로 두면 위 run 디렉터리 문제가 그대로 생긴다. config에 둘 수 있는 것은 많아야 토큰 파일의 **경로**다 |
| `.cache/` (TTS 캐시 자리) | run 밖이라는 점은 맞지만 두 가지가 다르다. 첫째, `tts.cache_dir`의 기본값 `.cache/tts`는 **cwd 기준 상대 경로**라 저장소 작업 트리 안에 생긴다 — `.gitignore`가 막고 있어도 비밀 값이 커밋 가능한 트리 안에 산다. 둘째, 캐시는 **지워도 되는 것**이라는 계약이다(`--force`·수동 삭제). 토큰을 지우면 동의를 다시 해야 하므로 성격이 다르다 |
| 실행 파일 옆 | 동결 배포(PyInstaller onedir)는 설치 위치가 쓰기 불가일 수 있고, 배포본을 갱신하면 사라진다. 게다가 앱은 얼렸다(PRD 14.1 "편집 앱") — 업로드가 생긴다면 CLI의 일이다 |
| OS 자격증명 저장소(Windows Credential Manager 등) | 위 표 중 가장 안전하지만 의존성(`keyring` 등)이 필요하다. 다시 열 때 사용자별 디렉터리와 비교할 후보로 남긴다 |

사용자별 설정 디렉터리를 고른 이유: run·저장소와 수명이 분리되고(여러 run과 여러 작업 트리가
같은 토큰을 쓴다), 사용자 계정 단위로 OS가 접근을 나누며, 채널 권한이 사용자 계정에 속한다는
사실과 자리가 맞는다. **같은 자리에 OAuth 클라이언트 파일(client id/secret JSON)도 둔다** — public
client라 비밀은 아니지만 사용자가 만든 프로젝트의 것이므로 저장소에 들어갈 이유가 없다.
경로를 정하는 방법(`platformdirs` 같은 의존성 vs 환경 변수 직접 조회)은 이번에 정하지 않는다.

덧붙여 **`run.log`에 토큰·code·client secret을 쓰지 않는다**는 것이 이 저장소의 첫 비밀 값
규칙이 된다 — run.log도 산출물과 함께 넘어간다.

---

## 3. 쿼터

| 항목 | 값 | 출처 (조회 2026-12-03) |
| --- | --- | --- |
| 기본 일일 할당 | **`search.list` 100회, `videos.insert` 100회, 그 밖의 전 엔드포인트 합계 10,000 units** | [Quota and Compliance Audits](https://developers.google.com/youtube/v3/guides/quota_and_compliance_audits), [Quota cost](https://developers.google.com/youtube/v3/determine_quota_cost) |
| `videos.insert` 단가 | 호출당 1, **전용 버킷(Video Uploads)** — 일 100회 | [videos.insert](https://developers.google.com/youtube/v3/docs/videos/insert), [Quota cost](https://developers.google.com/youtube/v3/determine_quota_cost) |
| `thumbnails.set` | 50 units (10,000 풀) | [Quota cost](https://developers.google.com/youtube/v3/determine_quota_cost) |
| `playlistItems.insert` | 50 units (10,000 풀) | 같은 곳 |
| `videos.list` 등 대부분의 조회 | 1 unit | 같은 곳 |
| 초기화 시각 | 태평양 시간 자정 | 같은 곳 |
| 증설 | 감사(API Compliance Audit)를 먼저 통과해야 한다 | [Quota and Compliance Audits](https://developers.google.com/youtube/v3/guides/quota_and_compliance_audits) |

**변화의 이력** ([Revision history](https://developers.google.com/youtube/v3/revision_history), 조회 2026-12-03):
2025-12-04에 업로드 단가가 "approximately 1600 units"에서 "approximately 100 units"로 내려갔고,
2026-06-01에 `videos.insert`·`search.list`가 각자의 쿼터 버킷으로 분리되기 시작했다. **이슈를 쓸
때 알려져 있던 "10,000 units ÷ 1,600 = 하루 약 6편"은 더 이상 맞지 않는다.**

**하루 몇 편인가**: 업로드만이면 **하루 100편**이고, 편마다 썸네일을 붙이면 썸네일 쪽이 먼저
닿아 10,000 ÷ 50 = **하루 200장**이므로 여전히 100편이 상한이다. 이 제품의 한 번 실행이 만드는
가장 많은 편수는 `--format all`에 30문제를 넣었을 때 롱폼 1 + 쇼츠 `ceil(30/5)` = 6, 합 **7편**이다.
**쿼터는 개인 사용에서 제약이 아니다** — 결론에 영향을 주지 않는다.

---

## 4. 심사 전 프로젝트의 제약 — 해제됐다

| 일자 | 내용 | 출처 (조회 2026-12-03) |
| --- | --- | --- |
| 2020-07-28 | "All videos uploaded using the videos.insert endpoint from unverified API projects created after 28 July 2020 will be restricted to private viewing mode." | [Revision history](https://developers.google.com/youtube/v3/revision_history) |
| **2026-11-02** | "Videos uploaded through the videos.insert method from unverified API projects are **no longer restricted** to private viewing mode." 기본 공개 상태는 `public`이고, 크리에이터 계정 설정에 따라 일부는 private이 기본일 수 있다 | 같은 곳 |

현재 문서도 같은 말을 한다 — `videos` 리소스의 `status.privacyStatus` 설명: "Videos uploaded from
unverified API projects are not restricted to private viewing mode."
([videos](https://developers.google.com/youtube/v3/docs/videos)), 감사 가이드: 감사 없이 기본 쿼터
안에서 `public`·`unlisted`를 올릴 수 있다
([Quota and Compliance Audits](https://developers.google.com/youtube/v3/guides/quota_and_compliance_audits)).

**"private 업로드로 시작한다"(PRD 12)와의 관계가 뒤집혔다.** 전에는 private이 플랫폼이 강제하는
유일한 결과였고, 이제는 **우리가 골라야 하는 값**이다. 두 가지가 따라 나온다.

- **`privacyStatus`를 생략하면 `public`이다** ([videos.insert](https://developers.google.com/youtube/v3/docs/videos/insert),
  [videos](https://developers.google.com/youtube/v3/docs/videos)). 업로드를 구현한다면 이 값을 항상
  명시해야 하고, 생략하는 코드 경로가 하나라도 있으면 검수 전 영상이 공개된다.
- **private(또는 unlisted)로 올리고 공개 전환은 사람이 YouTube Studio에서 하는 흐름은 여전히
  맞는 기본값이다** — 다만 이제 그 이유는 플랫폼 제약이 아니라 PRD 8장의 "업로드 전 사람 검수"다.
  이 흐름에서 자동화가 아끼는 것은 **파일 선택과 제목·설명·태그 입력**이고, 공개 판단은 여전히
  Studio에서 사람이 한다.

---

## 5. `metadata.json`에 없는 것

`metadata.json`(`src/shorts_maker/schemas/metadata.py`)은 `titles`(정확히 3) · `description` ·
`tags` · `source` · `type` · `language`를 든다. `--quiz-file` 경로에서는 파일의 `metadata`(롱폼·단일
쇼츠)와 `shorts_metadata`(`--format all`의 분할 쇼츠, 없으면 `metadata`)를 그대로 옮기고 `source`는
`null`이다(`types/quiz/quiz_file.py`). **필드를 추가하지 않는다 — 목록만 낸다.**

업로드 요청(`videos.insert`의 `snippet`·`status`, 그리고 곁의 호출)과의 대응
([videos](https://developers.google.com/youtube/v3/docs/videos),
[videos.insert](https://developers.google.com/youtube/v3/docs/videos/insert), 조회 2026-12-03):

### 5.1 대응되는 것 (그러나 그대로는 아니다)

| 요청 칸 | `metadata.json` | 차이 |
| --- | --- | --- |
| `snippet.title` (최대 100자, `<` `>` 불가) | `titles` (후보 3개) | **요청은 하나다. 셋 중 무엇을 골랐는지 기록하는 칸이 없다.** 상한은 config 40자라 100자는 넘지 않지만 `<` `>` 금지는 검사하지 않는다 |
| `snippet.description` (최대 5,000자, `<` `>` 불가) | `description` | 길이 상한·`<` `>` 검사가 없다 |
| `snippet.tags` (합계 500자, 공백 포함·여러 단어 태그는 따옴표 2자 추가. 100자 초과·한 글자 ASCII·중복은 **오류 없이 버려진다**) | `tags` (1~`metadata.tag_max_count`개) | 개수만 제한하고 합계 글자 수는 재지 않는다. 버려져도 오류가 없으므로 업로드 결과에서 드러나지 않는다 |
| `snippet.defaultLanguage` / `defaultAudioLanguage` | `language` (`ko`) | 코드로 옮길 수 있다 |
| (설명문 안의 출처) | `source` | 값을 채우던 링크 입력(`--url`)은 #129에서 지워졌다. 지금 만드는 run은 전부 `null`이다 |

### 5.2 없는 것

| 요청 칸 | 무엇 | 비고 |
| --- | --- | --- |
| `snippet.categoryId` | 카테고리 번호 | 지역마다 목록이 다르다(`videoCategories.list`). 업로드 가이드 샘플의 기본값은 `22`(People & Blogs) |
| `status.privacyStatus` | `public` / `unlisted` / `private` | **생략하면 `public`** (4장) |
| `status.selfDeclaredMadeForKids` | 아동용 자기 신고 | 채널 운영자의 판단이라 생성기가 정할 값이 아니다 |
| `status.containsSyntheticMedia` | 사실적으로 변형·합성된 콘텐츠 공개 | 2024-10-30 추가. 낭독이 TTS라 해당 여부를 사람이 판단해야 한다 |
| `status.publishAt` | 예약 공개 | 8장에서 두지 않는 것으로 정한다 |
| `status.license` / `embeddable` / `publicStatsViewable` | 라이선스·퍼가기·통계 공개 | 기본값으로 충분한 칸 |
| `notifySubscribers` (쿼리 파라미터) | 구독자 알림, 기본 `true` | private 업로드라면 의미가 없다 |
| 썸네일 (`thumbnails.set`) | 이미지 파일 | 산출물에 썸네일이 없다. 사용자 지정 썸네일은 **인증된 계정만** 올릴 수 있고 ([support.google.com/youtube/answer/72431](https://support.google.com/youtube/answer/72431)), Shorts 썸네일은 **2026-11-03부터** API로 올릴 수 있다 ([Revision history](https://developers.google.com/youtube/v3/revision_history)) |
| 재생목록 (`playlistItems.insert`) | 재생목록 id | `youtube.upload`로는 부를 수 없다 (1.1) |
| 편 사이의 구분 | 분할 쇼츠 여러 편의 제목 | **`--format all`의 분할 쇼츠는 `shorts_metadata` 하나를 모든 묶음이 공유한다**(PRD 14.1 "롱폼") — 그대로 올리면 같은 제목·설명의 영상이 여러 편 생긴다. 편 번호를 붙이는 규칙이 없다 |

(조회 2026-12-03)

---

## 6. 업로드 게이트

PRD 8장의 "생성된 대본과 메타데이터는 업로드 전 사람이 검수할 수 있어야 한다"를 자동화 경로에서
무엇으로 판정하는가.

### 6.1 `verify.status`·`confidence`를 쓰지 않는다

그 두 값은 검증기(#10)와 검수 게이트(`quiz_review.py`, #11)가 소유하는 **판정 입력**이다. 사람의
"올려도 된다"를 같은 칸에 쓰면 다음 실행의 임계값 판정이 조용히 통과한다 (PRD 14.1 "사람의 검수
기록"). 게다가 `--quiz-file`의 문제는 `verify.status = "authored"`이고 `confidence`가 없다 —
**`authored`는 "검증 대상이 아니다"이지 판정이 아니므로**, 이 칸을 게이트로 읽으면 지금 주 경로의
모든 문제가 "판정 없음"으로 나온다. 읽을 것이 없다.

### 6.2 지금 있는 신호 — `project.json`의 `review`

후보는 `review`(`acknowledged` · `stale` · `captions_stale` · `timeline_stale`)다. 판정은 이렇게 갈린다.

| 신호 | 게이트로 쓸 수 있는가 |
| --- | --- |
| `stale` · `captions_stale` 비어 있지 않음 / `timeline_stale = true` | **막는 신호로 쓸 수 있다.** 음성·자막·타임라인이 편집보다 낡았다는 뜻이고, 최종 mp4가 사람이 고친 내용과 다르다 |
| `flagged`·`unverified` 문제가 `acknowledged`에 없음 | **막는 신호로 쓸 수 있다** — LLM이 문제를 만드는 경로(`--topic`, 그리고 그 경로로 만든 옛 run)에 한해서. `authored`에는 해당 항목이 없다 |
| `acknowledged` | **통과 신호가 되지 못한다.** "flagged를 보고 넘어갔다"이지 "영상을 보고 올려도 된다고 했다"가 아니다 |

**문제는 이 섹션을 쓰는 것이 얼린 앱이라는 것이다.** 앱을 쓰지 않는 지금의 흐름(YAML → CLI →
`--frames`로 확인 → 렌더)에서 `review`는 `project.build`가 만든 빈 상태(`acknowledged: []`,
`stale: []`)로 남는다. 그것을 게이트로 읽으면 **항상 통과한다** — 막는 신호가 아무것도 말하지 않는
것과 사람이 확인한 것이 구분되지 않는다.

### 6.3 없는 것

**"사람이 이 최종 영상을 보고 업로드를 승인했다"는 신호가 없다.** 필요한 성질은 셋이다.

1. **파일에 묶인다** — 승인 뒤에 다시 렌더하면(`--resume`, 재생성) 승인이 따라가면 안 된다. 최종
   mp4의 내용(해시 등)을 가리켜야 한다.
2. **`verify`·`review`가 아닌 자리에 있다** — `verify`는 6.1의 이유로, `review`는 얼린 앱이 소유하는
   편집 상태라서다. 앱이 쓰지 않는 칸을 CLI가 쓰기 시작하면 소유자가 둘이 된다.
3. **메타데이터 선택을 함께 든다** — 5.1의 "제목 셋 중 무엇"이 승인과 같은 순간의 결정이다.

다른 선택지로, PRD 8장의 배경음악 규칙("경로를 손으로 적는 것이 사용자의 확인이다")처럼 **run
디렉터리 하나를 지정해 업로드 명령을 부르는 행위 자체를 승인으로 보는** 설계가 있다. 그 경우에도
위 표의 막는 신호(낡음·미확인 flagged)는 읽고, 공개 여부는 private 기본 + Studio에서 사람이
정한다. 어느 쪽인지는 구현을 다시 열 때 정한다 — 이번 결론은 **지금 신호로는 부족하다는 것**이다.

---

## 7. Shorts로 인식되는 조건

**API에 "쇼츠로 올린다"는 칸이 없다.** `videos.insert`의 `part` 후보와 `snippet`·`status` 어디에도
형식 칸이 없다 ([videos.insert](https://developers.google.com/youtube/v3/docs/videos/insert),
[videos](https://developers.google.com/youtube/v3/docs/videos)). 정하는 것은 파일 자체다.

| 조건 | 값 | 출처 (조회 2026-12-03) |
| --- | --- | --- |
| 화면비 | **정사각형 또는 세로** | [support.google.com/youtube/answer/15424877](https://support.google.com/youtube/answer/15424877), [answer/12779649](https://support.google.com/youtube/answer/12779649) |
| 길이 | **최대 3분** — 2024-10-15 이후 업로드분(일반 채널). 그 전 업로드는 롱폼으로 남는다 | 15424877 |
| 1분 초과 + 저작권 주장 | 활성 Content ID 주장이 있는 1분 초과 Shorts는 전 세계에서 차단된다 | 15424877 |
| `#shorts` 해시태그 | **조회한 두 공식 페이지 어디에도 판정 조건으로 나오지 않는다** | 15424877, 12779649 |

이 제품의 출력에 대입하면:

- **쇼츠(`final_short.mp4`, 1080×1920 30fps, 3문제 38초대 ~ 목표 45~60초)는 세로이고 3분 아래라
  Shorts가 된다.** 1분 아래이므로 Content ID 차단 조건에도 닿지 않는다 — 사용자가 배경음악을 넣는
  경우(#35)에도 길이 쪽에서 막힌다.
- **롱폼(`final_long.mp4`, 1920×1080)은 길이와 무관하게 Shorts가 아니다** — 가로다. 목표 5~15분도
  3분을 넘는다. 업로드 대상으로는 일반 영상이고, Shorts 전용 처리(9:16 썸네일 권장 등)가 적용되지
  않는다.
- **태그에 `#shorts`를 자동으로 넣을 근거가 없다.** 파일의 `metadata`가 사람이 쓴 칸이므로 넣고
  싶으면 사람이 적는다.

---

## 8. 대량 업로드를 기본 제공하지 않는다는 방침이 주는 제약

방침은 PRD 3장·8장에 이미 있다. 그 방침 때문에 **두지 않을 것**:

- **배치 큐·디렉터리 일괄 업로드.** 입력은 run 디렉터리 **하나**다. 특히 **`--format all`의 상위
  디렉터리를 받지 않는다** — 그것은 run이 아니고(CLAUDE.md), 받으면 한 번에 롱폼 1 + 쇼츠 최대 6편이
  올라가는 대량 업로드가 된다. 7편을 올리려면 일곱 번 부른다.
- **예약 공개(`status.publishAt`)·업로드 시각 예약.** 운영 일정 자동화는 PRD 3장의 "채널 운영
  자동화"이고, publishAt은 private 영상에만 걸리는 칸이라 공개 판단을 코드로 옮기는 장치다.
- **생성 파이프라인 안의 업로드 단계(`--upload` 같은 생성 플래그).** 생성은 사람이 검수할 산출물을
  만드는 일이고(PRD 1장), 같은 실행 안에서 올리면 검수할 틈이 없다. 업로드가 생긴다면 `--resume`·
  `--frames`처럼 **기존 run을 가리키는 별도 입력**이다.
- **`public` 기본값.** API의 기본이 `public`이어도(4장) 우리 기본은 private이고, 공개 전환은 Studio에서
  사람이 한다.
- **쿼터 초과 시 다음 날 이어 올리는 재시도·대기.** 하루 100편 상한(3장)에 닿는 사용은 대량 업로드다.
- **재생목록 자동 추가.** 스코프를 `youtube.force-ssl`로 넓혀야 하고(1.1), 재생목록 정리는 채널 운영이다.
- **앱 안의 업로드 버튼·OAuth 화면.** 앱은 얼렸다(PRD 14.1 "편집 앱").

---

## 9. 결론 — 지금 구현하지 않는다

**구현하지 않는다. 다시 여는 조건을 아래에 둔다.** 이슈가 예고한 대로 #33처럼 "할 일이 남지
않는다"로 끝나는 정상 종료다.

이유 넷. (0장에서 말했듯 이슈의 원래 논거였던 "미심사 프로젝트는 private에만 올릴 수 있다"는
2026-11-02에 해제되어 근거에서 뺐다.)

1. **MVP 비목표이고 지금 방향에서도 그렇다.** PRD 3장이 자동 업로드를 비목표로 두었고, 2026-12-03
   방향(PRD 14.1 "제품 방향")의 산출물은 영상 파일이다. 업로드는 Studio에서 파일 하나를 고르고
   `metadata.json`을 붙여넣는 한 번의 일이다.
2. **설정 비용이 사용자마다 들고, 지속성이 문서로 보장되지 않는다.** 데스크톱 클라이언트는 public
   client라 저장소가 클라이언트를 들고 다닐 수 없고(1.2), 하나를 공유하면 심사·100명 상한이 우리
   몫이 된다(1.3). 사용자마다 자기 Cloud 프로젝트를 만들면 Testing 상태의 refresh token이 **7일**에
   만료되어 매주 브라우저 동의를 다시 해야 하고(1.4), Personal mode가 그것을 피하는지는 확인되지
   않았다.
3. **업로드 게이트가 읽을 사람 승인 신호가 없다.** `verify`는 쓸 수 없고, `review`는 얼린 앱이 쓰는
   칸이라 지금 흐름에서 늘 비어 있어 항상 통과한다(6장). 게이트 없이 올리는 경로는 PRD 8장을 어긴다.
4. **메타데이터에 사람이 정할 빈칸이 남는다.** 제목 셋 중 하나, `privacyStatus`(생략하면 공개),
   아동용 신고, 합성 콘텐츠 공개, 분할 쇼츠 편마다 같은 제목(5장). 이 칸들을 CLI 인자로 받으면
   Studio 폼을 CLI로 옮긴 것에 그친다.

쿼터(하루 100편, 3장)와 Shorts 인식(파일이 정한다, 7장)은 막는 이유가 아니다.

### 다시 여는 조건

아래 중 하나가 생기면 **새 이슈**로 연다(이 이슈를 다시 열지 않는다).

- **수동 업로드가 잰 병목이 된다.** 예: `--format all`로 한 파일에서 나오는 7편을 올리는 일이 반복되고,
  그 시간이 생성·검수 시간과 비교해 측정으로 드러난다. 추정이 아니라 사용자가 겪은 수치여야 한다.
- **refresh token 지속성이 공식 문서로 확인된다.** 사용자 자기 프로젝트(Personal mode 등)에서
  `youtube.upload` 토큰이 7일 만료를 받지 않는다는 문구가 생기거나, 사용자가 매주 재동의를 받아들인다고
  정한다.
- **사람 승인 신호의 자리가 정해진다.** 6.3의 세 성질(파일에 묶임 · `verify`/`review` 밖 · 제목 선택
  포함)을 만족하는 기록이 다른 이유로 먼저 생기면, 게이트가 읽을 것이 생긴다.
- **분할 쇼츠의 편별 메타데이터 규칙이 생긴다.** 같은 제목 여러 편 문제(5.2)가 업로드 없이도
  해결되면 빈칸 하나가 준다.

다시 열 때의 출발점: 스코프 `youtube.upload` 하나, 루프백 + PKCE, 사용자 자기 프로젝트, 토큰은
사용자별 설정 디렉터리(2장), `privacyStatus` 항상 명시·기본 private, run 디렉터리 하나만 받는 별도
입력, 이 문서의 모든 수치 재조회.

---

## PRD 14.1에 옮길 결정

> #### 업로드 자동화: 구현하지 않는다 (이슈 #37)
>
> 2026-12-03 검토 결과 YouTube 업로드 자동화를 구현하지 않는다. 근거와 출처는
> `docs/spikes/37-youtube-upload.md`. 막는 것은 플랫폼 제약이 아니다 — 미심사 프로젝트의 private
> 제약은 2026-11-02에 해제됐고 업로드 쿼터는 하루 100편이다. 막는 것은 셋이다. **설정 비용**:
> 데스크톱 OAuth 클라이언트는 비밀을 지킬 수 없어 사용자마다 자기 Cloud 프로젝트가 필요하고, Testing
> 상태의 refresh token은 7일에 만료된다. **승인 신호의 부재**: `verify.status`·`confidence`는 판정
> 입력이라 쓸 수 없고(`authored`는 판정이 아니다), `project.json`의 `review`는 얼린 앱이 쓰는 칸이라
> CLI 흐름에서 늘 비어 항상 통과한다. **메타데이터의 빈칸**: 제목 셋 중 선택, `privacyStatus`(생략하면
> 공개), 아동용 신고, 합성 콘텐츠 공개, 분할 쇼츠의 같은 제목. 다시 열 때의 전제는 스코프
> `youtube.upload` 하나, 토큰은 run 디렉터리·`config.yaml`·저장소 밖의 사용자별 설정 디렉터리
> (`config.used.yaml`이 설정 전체를 run마다 복사하므로), 기본 private, run 디렉터리 하나만 받는 별도
> 입력(배치·예약 공개·생성 중 업로드 없음)이다. **다시 여는 조건**은 수동 업로드가 잰 병목이 되거나,
> 토큰 지속성이 공식 문서로 확인되거나, 최종 mp4에 묶인 사람 승인 기록의 자리가 정해지는 것이고,
> 그때는 새 이슈다.
