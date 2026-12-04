"""쇼츠 타입 레지스트리 — 이름에서 콘텐츠 생성기·장면 템플릿·산출물 선언을 찾는다.

퀴즈 스펙 1장이 타입을 1급 개념으로 두고 **콘텐츠 생성기**와 **장면 템플릿** 두 축을
플러그인처럼 교체하도록 정한다. 이 모듈이 그 교체 지점이다.

**이 모듈은 특정 타입을 모른다.** 아는 것은 이름과 선언 모듈의 위치뿐이고, 생성기·템플릿·
산출물 선언은 타입 패키지가 소유한다(`SHORTS_TYPE`). 여기에 `quiz.json` 같은 타입 어휘가
들어오기 시작하면 두 번째 타입을 추가할 때 이 파일부터 고쳐야 하고, 공통 파이프라인이
타입 전용 산출물을 모르는 경계(퀴즈 스펙 1.1 / PRD 7.4.1)에도 구멍이 난다.

조회 시점에 선언 모듈을 import한다. `--type` 선택지와 `--help`는 이름만 있으면 되므로 타입
코드(LLM 클라이언트 등)를 import하지 않고, `schemas`가 이 모듈을 import하는 방향과도
충돌하지 않는다.

```python
shorts_type = get_type(args.shorts_type)      # 미등록이면 UnknownShortsTypeError
shorts_type.check_config(config)              # 타입이 요구하는 설정 조건 (run 디렉터리 전에)
content = shorts_type.generator(topic=topic, config=config)
authored = shorts_type.load_content(path, config=config, video_format="long")  # LLM 없음
split = shorts_type.split_content(path, config=config)  # 롱폼 1편 + 쇼츠 여러 편 (#154)
issues = shorts_type.review(content, config=config)   # 사람이 검수할 항목 (산출물 쓰기 전에)
scenes = shorts_type.scene_template(content, config=config)
if shorts_type.produces(SCRIPT_ARTIFACT):     # 퀴즈는 False — 없는 것이 정상이다
    ...
```
"""

from __future__ import annotations

import importlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    from .config import Config
    from .schemas.core import Schema

DEFAULT_TYPE = "quiz"

BUILTIN_TYPES: Mapping[str, str] = {
    "quiz": "shorts_maker.types.quiz",
}
"""타입 이름 → 선언 모듈 경로. 모듈은 `SHORTS_TYPE`으로 자기 `ShortsType`을 노출한다."""

DECLARATION_ATTR = "SHORTS_TYPE"

SCRIPT_ARTIFACT = "script.txt"
SUMMARY_ARTIFACT = "summary.json"
"""타입이 생성 여부를 결정하는 선택적 산출물 (PRD 6.2 표).

`source.json`은 여기 없다 — 입력 경로가 결정하던 산출물이고 그 경로는 #129에서 지웠다.
공통 산출물(`scenes.json` 등)도 없다 — 타입과 무관하게 항상 생성된다.
"""


class ShortsTypeError(Exception):
    """레지스트리 조회·등록 실패."""


class UnknownShortsTypeError(ShortsTypeError):
    """등록되지 않은 타입을 조회했다.

    CLI는 argparse `choices`가 먼저 막지만, 앱 백엔드나 테스트처럼 CLI를 거치지 않는
    호출 경로도 있다. 그 경로에서도 실행 초기에 같은 메시지로 멈춘다.
    """

    def __init__(self, name: str) -> None:
        self.name = name
        available = ", ".join(available_types())
        super().__init__(f"등록되지 않은 쇼츠 타입 {name!r}. 등록된 타입: {available}")


class ContentGenerator(Protocol):
    """입력 → 타입 전용 콘텐츠 산출물의 내용 (퀴즈는 `quiz.json`).

    파일로 쓰는 것은 파이프라인의 몫이다. 생성기는 해당 스키마를 통과하는 dict를 돌려준다.
    타입 내부에 단계가 더 있어도(퀴즈의 블라인드 재답변 검증 #10) 그 결과까지 반영한
    상태여야 한다 — 레지스트리가 아는 축은 생성기와 장면 템플릿 둘뿐이다.
    """

    def __call__(self, *, topic: str, config: Config) -> dict[str, Any]: ...


class ConfigCheck(Protocol):
    """타입이 자기 설정 요구를 확인한다. 위반은 `ConfigError`로 던진다.

    **생성 축이 아니다.** 레지스트리가 교체 가능한 축으로 아는 것은 여전히 생성기와
    장면 템플릿 둘뿐이고(퀴즈 스펙 1장), 이것은 그 둘을 부르기 전에 도는 사전 점검이다.
    별도 축으로 두지 않는 이유는 `config.py`가 타입별 허용 범위를 알 수 없기 때문이다 —
    "문제 3~5개"는 퀴즈 타입의 규칙이지 설정 로더의 문법이 아니다.

    파이프라인은 이것을 **run 디렉터리를 만들기 전에** 부른다. 설정·타입·provider
    검증과 같은 자리다 — 값 하나가 범위를 벗어난 것 때문에 빈 run 디렉터리가 쌓이면
    검수할 산출물과 구분되지 않는다.
    """

    def __call__(self, config: Config) -> None: ...


@dataclass(frozen=True)
class ContentIssue:
    """사람이 검수해야 할 항목 하나. 타입이 만들고 파이프라인이 그대로 출력한다.

    **타입 어휘를 담지 않는다.** 퀴즈의 `confidence`·임계값·플래그 사유는 전부 `reason`
    문자열 안에서 타입이 조립한 것이고, 파이프라인은 세 칸을 읽어 경고로 옮길 뿐이다.
    여기에 `confidence: float` 같은 칸을 열면 두 번째 타입이 자기 축을 하나 더 요구하고,
    공통 파이프라인이 타입별 판정 기준을 알게 된다 (퀴즈 스펙 1.1).
    """

    subject: str
    """어느 부분인가. 퀴즈는 `"문제 2"`."""

    summary: str
    """그 부분이 무엇인가. 한 줄이어야 한다 — 퀴즈는 질문 문장."""

    reason: str
    """왜 검수가 필요한가. 판정 사유와 근거 값을 타입이 조립해 넣는다."""


class ContentReview(Protocol):
    """콘텐츠 → 검수가 필요한 항목 목록. 판정 결과를 콘텐츠에 되쓸 수 있다.

    **생성 축이 아니다.** `config_check`와 같은 성격의 훅이며, 레지스트리가 교체 가능한
    축으로 아는 것은 여전히 생성기와 장면 템플릿 둘뿐이다 (퀴즈 스펙 1장). 여기 있는
    이유는 판정 기준이 타입의 것이기 때문이다 — 퀴즈의 "confidence가 임계값 미만이면
    flagged"(퀴즈 스펙 5장)를 공통 파이프라인이 알면 `quiz.json`을 직접 열어야 한다.

    파이프라인은 **콘텐츠 산출물을 쓰기 전에** 부른다. 판정이 산출물에 남아야 앱과
    이후 단계가 같은 상태를 본다. 두 번 불러도 결과가 같아야 한다 (#30이 앱에서 다시
    부른다).

    돌려준 항목이 있어도 파이프라인은 계속 진행한다. 검수 주체가 사람이고 사람은
    산출물이 있어야 검수하므로, 멈추는 것은 `--fail-on-flagged`를 지정한 쪽의 선택이다
    (PRD 2장, 8장).
    """

    def __call__(self, content: dict[str, Any], *, config: Config) -> list[ContentIssue]: ...


Location = tuple[str | int, ...]
"""파일 안의 자리 — YAML 칸 이름과 **1부터 센 번호**의 나열 (#203).

`("questions", 2, "choices", 1)`은 둘째 문제의 첫째 보기, `("metadata", "titles", 3)`은 셋째 제목,
`()`은 파일 전체다. 번호가 1부터인 것은 사람이 파일을 세는 방식이고 CLI 문장(`문제 2`)과 같은
번호라서다 — 앱이 칸을 찾을 때 0부터 센 인덱스와 섞으면 한 칸씩 밀린다.
"""


@dataclass(frozen=True)
class ContentProblem:
    """완성된 콘텐츠 파일의 위반 하나 (#203, 앱 스펙 9.4).

    **문장이 아니라 구조가 계약이다.** 앱은 `path`로 고칠 칸을 찾고 `kind`+`values`로 자기
    문장(해요체, 스펙 7장)을 만든다 — `message`를 화면에 옮기거나 문자열로 종류를 가리면 CLI
    문구를 다듬는 순간 앱이 깨진다. `message`는 타입이 같은 `kind`+`values`로 만든 CLI 문장이다.

    **타입 어휘를 담지 않는다** (`ContentIssue`와 같은 경계). 종류 코드·칸 이름·값의 키는 타입이
    정하고, 공통 코드는 네 칸을 옮길 뿐이다.
    """

    kind: str
    """종류 코드. 타입 패키지가 목록을 소유한다(퀴즈는 `quiz_file.PROBLEM_KINDS`)."""

    path: Location
    """고칠 자리 (`Location`)."""

    values: Mapping[str, Any]
    """문장을 만드는 값 (상한·받은 값·형식 …). JSON으로 옮길 수 있는 값만 둔다."""

    message: str
    """CLI 문장. `kind`+`values`로 타입이 만든다."""

    def payload(self) -> dict[str, Any]:
        """api 응답 모양 — 튜플을 목록으로."""
        return {
            "kind": self.kind,
            "path": list(self.path),
            "values": dict(self.values),
            "message": self.message,
        }


class ContentFileError(Exception):
    """사람이 완성한 콘텐츠 파일을 받을 수 없다 (#144).

    **위반을 전부 모아 한 번에 던진다.** 문제 다섯 개짜리 파일에서 첫 오류만 말하면 고칠 때마다
    한 번씩 다시 돌려야 한다. 각 줄이 어느 부분의 어느 칸인지를 말하는 것은 타입의 몫이다 —
    파이프라인은 줄을 옮겨 출력할 뿐 칸 이름을 모른다 (`ContentIssue`와 같은 경계).

    위반은 구조(`problems`, #203)로 들고 CLI 줄(`messages`)은 거기서 나온다.
    """

    def __init__(
        self, problems: Sequence[ContentProblem], *, source: Path | None = None
    ) -> None:
        self.problems = tuple(problems)
        self.source = source
        body = "\n".join(self.messages)
        super().__init__(f"{source}:\n{body}" if source is not None else body)

    @property
    def messages(self) -> list[str]:
        return [problem.message for problem in self.problems]


class ContentFileConflict(Exception):
    """저장하려는 파일이 연 뒤에 바뀌었다 (#204). 덮어쓰지 않았다.

    앱은 문제 파일을 편집하고 그 파일은 앱 밖 편집기(또는 Claude Code)도 고친다(앱 스펙 10.1). 연 뒤
    바깥에서 고친 내용을 앱이 조용히 덮으면 그 편집이 사라진다.
    """

    def __init__(self, path: Path, *, expected: str, actual: str | None) -> None:
        self.path = path
        self.expected = expected
        self.actual = actual
        state = "지워졌다" if actual is None else "바뀌었다"
        super().__init__(f"{path}: 연 뒤에 파일이 {state} — 저장하지 않았다")


@dataclass(frozen=True)
class ContentFile:
    """편집하려고 연 콘텐츠 파일 (#204). 검사하지 않은 트리 그대로다 — 불완전한 파일도 연다."""

    data: dict[str, Any]
    """파일을 읽은 트리(dict·list·문자열). 앱이 고쳐 `file_writer`에 그대로 돌려준다."""

    revision: str
    """파일 바이트의 해시. 저장의 `base_revision`으로 돌려주면 바깥 편집을 덮지 않는다."""

    comments_lost: bool
    """저장하면 사라지는 주석이 있다 (파일 맨 앞 주석 묶음은 남는다). 앱이 첫 저장 전에 알린다."""


class FileReader(Protocol):
    """콘텐츠 파일 → 편집용 트리 (#204). 읽을 수 없거나 문법이 깨졌으면 `ContentFileError`다."""

    def __call__(self, path: Path) -> ContentFile: ...


class FileWriter(Protocol):
    """편집용 트리 → 콘텐츠 파일 (#204). 돌려주는 것은 새 `revision`이다.

    `base_revision`을 주면 디스크의 파일이 그 판이 아닐 때 `ContentFileConflict`다. 트리에 글·목록·
    칸 묶음이 아닌 값이 있으면 `ValueError`다. 검사는 하지 않는다 — 저장은 막지 않는다(앱 스펙 6장).
    """

    def __call__(self, path: Path, data: Any, *, base_revision: str | None = None) -> str: ...


class FileCheck(Protocol):
    """편집용 트리 → 위반 목록 (#204). 파일 검사(`ContentLoader`)와 같은 판정이고 던지지 않는다.

    형식이 받을 수 없는 값이면 `ValueError`다.
    """

    def __call__(
        self, data: Any, *, config: Config, video_format: str
    ) -> list[ContentProblem]: ...


@dataclass(frozen=True)
class AuthoredContent:
    """사람이 완성해 넣은 콘텐츠와 업로드 메타데이터 (#144).

    **메타데이터가 같이 온다.** 이 경로는 LLM을 부르지 않으므로 `metadata_generator`가 돌
    자리가 없고, 제목·설명·태그도 사람이 파일에 적는다 (2026-12-03 확정).
    """

    path: Path | None
    """읽은 파일. run.log에 남긴다. 편집 중인 트리에서 만들었으면(정지 프레임 #205) `None`이다."""

    content: dict[str, Any]
    """콘텐츠 스키마(`ShortsType.content_schema`)를 통과한 내용."""

    metadata: dict[str, Any]
    """`metadata.json` 스키마를 통과한 내용."""


class ContentLoader(Protocol):
    """완성된 콘텐츠 파일 → `AuthoredContent`. 위반은 `ContentFileError`로 던진다.

    **생성 축이 아니다.** `config_check`와 같은 성격의 선언이고, 파이프라인은 이것을 **run
    디렉터리를 만들기 전에** 부른다 — 칸 하나가 빠진 파일 때문에 빈 run 디렉터리가 쌓이면
    검수할 산출물과 구분되지 않는다. 파일 형식은 타입이 소유한다: 어느 칸이 필수인지는 퀴즈의
    규칙이지 파이프라인의 문법이 아니다.

    `video_format`은 화면 형식(`schemas/scenes.FORMATS`)이다 (#153). 형식마다 받을 수 있는
    콘텐츠 양(퀴즈의 문제 수 3~5 / 10~30)도 타입의 규칙이므로 여기서 본다. 형식을
    `scenes.json`에 남기는 것은 파이프라인이다 — 장면 구성은 형식과 무관하다.
    """

    def __call__(
        self, path: Path, *, config: Config, video_format: str
    ) -> AuthoredContent: ...


@dataclass(frozen=True)
class AuthoredPart:
    """한 파일을 나눈 영상 한 편 (#154). 형식과 그 편에 담을 콘텐츠·메타데이터."""

    video_format: str
    """화면 형식(`schemas/scenes.FORMATS`). 하위 run 디렉터리 이름은 파이프라인이 이 값에서 정한다."""

    authored: AuthoredContent


@dataclass(frozen=True)
class AuthoredSplit:
    """완성된 콘텐츠 파일 하나 → 영상 여러 편 (#154).

    **어떻게 나눌지는 타입이 정한다.** 퀴즈는 문제 수로 롱폼을 만들지와 쇼츠 묶음 경계를
    정하는데, 그것은 "문제"를 아는 쪽의 규칙이다 — 파이프라인이 나누면 `questions`를 알게 되고
    타입 경계(`tests/test_type_boundary.py`)가 깨진다. 파이프라인은 편마다 run 하나를 돌린다.
    """

    parts: tuple[AuthoredPart, ...]
    """만들 편. 순서가 실행 순서이고 하위 디렉터리 번호 순서다."""

    notes: tuple[str, ...] = ()
    """사람에게 알릴 경고 (롱폼을 건너뛴 이유 등). 실행을 멈추지 않는다."""


class ContentSplitter(Protocol):
    """완성된 콘텐츠 파일 → `AuthoredSplit`. 위반은 `ContentFileError`로 던진다 (#154).

    `ContentLoader`와 같은 자리에서(run 디렉터리를 만들기 전에) 불린다. 전체 콘텐츠 양이 어느
    형식으로도 만들 수 없는 범위면 여기서 거부한다.
    """

    def __call__(self, path: Path, *, config: Config) -> AuthoredSplit: ...


class FieldCheck(Protocol):
    """칸 하나의 값 → 글자 수·상한·형식별 줄 수·위반 (#203, 앱 스펙 9.1).

    **생성 축이 아니다.** `config_check`와 같은 성격의 훅이다. 앱이 입력이 멈출 때마다 부르고,
    판정은 파일 검사(`ContentLoader`)와 같은 함수가 낸다 — 앱이 세 번째 판정을 갖지 않게 한다.
    돌려주는 dict는 JSON으로 옮길 수 있어야 하고 `problems`는 `ContentProblem.payload()` 목록이다.
    글 칸이 아닌 자리면 `ValueError`다.
    """

    def __call__(self, path: Location, value: str, *, config: Config) -> dict[str, Any]: ...


class FormLimits(Protocol):
    """편집 화면이 쓰는 상한·범위·기본값 (#203, 앱 스펙 9.2). 앱은 이 값을 상수로 들지 않는다."""

    def __call__(self, config: Config) -> dict[str, Any]: ...


class FileParts(Protocol):
    """편집 중인 트리 → 만들 편 (#205). `ContentSplitter`·`ContentLoader`와 같은 판정이다.

    `preview`가 참이면 영상을 만들 수 있는지만 정하는 위반(문제 수 범위 등)을 넘긴다 — 쓰는 중인
    파일도 장면은 그릴 수 있다. 위반은 `ContentFileError`, 모르는 형식은 `ValueError`다.
    """

    def __call__(
        self, data: Any, *, config: Config, video_format: str, preview: bool = False
    ) -> AuthoredSplit: ...


def part_names(split: AuthoredSplit) -> list[str]:
    """편마다 이름 — 하위 run 디렉터리 이름이기도 하다. 롱폼은 `long`, 쇼츠는 `short-01`부터 (PRD 6.2).

    CLI(`--format all`)와 정지 프레임(#205)이 같은 이름을 쓴다 — 앱의 미리 보기 묶음과 결과 run이
    같은 이름으로 짝지어진다.
    """
    names = []
    shorts = 0
    for part in split.parts:
        if part.video_format == "long":
            names.append("long")
        else:
            shorts += 1
            names.append(f"short-{shorts:02d}")
    return names


class SceneTemplate(Protocol):
    """콘텐츠 → `scenes.json` 초안.

    돌려주는 dict의 `type`은 이 템플릿이 속한 타입 이름이다. 길이는 목표치
    (`target_duration`)까지만 채운다 — 확정은 실측 오디오 길이가 한다 (PRD 7.5.1).

    렌더에 필요한 타입 전용 정보를 `scenes.json` 필드로 옮겨 담는 것도 여기서 한다.
    이 경계를 넘는 순간 공통 파이프라인이 타입을 알게 된다 (퀴즈 스펙 1.1).
    """

    def __call__(self, content: Mapping[str, Any], *, config: Config) -> dict[str, Any]: ...


@dataclass(frozen=True)
class ShortsType:
    """타입 하나의 선언. 타입 패키지가 소유하고 레지스트리가 조회한다."""

    name: str
    """`--type` 값이자 `scenes.json` / `project.json`의 `type` 값."""

    content_schema: Schema
    """타입 전용 콘텐츠 산출물의 계약 (퀴즈는 `QUIZ_SCHEMA`).

    **파일명과 검증이 한 값에서 나온다.** 앱 백엔드(`api.py`)는 `types/` 밖이라 `load_quiz`를
    import할 수도 `"quiz.json"`을 적을 수도 없는데(`tests/test_type_boundary.py`), 사람이 고친
    콘텐츠를 읽고 쓰려면 그 파일에 닿아야 한다. 그 경로가 여기를 지난다 (#28).

    **생성 축이 아니다.** `config_check`·`content_review`와 같은 성격의 선언이고, 레지스트리가
    교체 가능한 축으로 아는 것은 여전히 생성기와 장면 템플릿 둘뿐이다 (퀴즈 스펙 1장).
    """

    generator: ContentGenerator
    scene_template: SceneTemplate

    config_check: ConfigCheck | None = None
    """설정 사전 점검. 확인할 것이 없는 타입은 선언하지 않는다."""

    content_review: ContentReview | None = None
    """콘텐츠 검수 판정. 검수 기준이 없는 타입은 선언하지 않는다."""

    content_loader: ContentLoader | None = None
    """사람이 완성한 콘텐츠 파일을 읽는다 (#144). 그 입력을 받지 않는 타입은 선언하지 않는다."""

    content_splitter: ContentSplitter | None = None
    """완성된 콘텐츠 파일 하나를 영상 여러 편으로 나눈다 (#154, `--format all`). 나눌 규칙이 없는
    타입은 선언하지 않는다."""

    field_check: FieldCheck | None = None
    """칸 하나의 판정 (#203). 완성된 콘텐츠 파일을 받지 않는 타입은 선언하지 않는다."""

    form_limits: FormLimits | None = None
    """편집 화면의 상한·범위 (#203). 완성된 콘텐츠 파일을 받지 않는 타입은 선언하지 않는다."""

    file_reader: FileReader | None = None
    file_writer: FileWriter | None = None
    file_check: FileCheck | None = None
    file_parts: FileParts | None = None
    """편집 앱이 콘텐츠 파일을 열고·저장하고·검사하는 입구 (#204), 편집 중인 트리를 편으로 나누는 입구(#205). 함께 선언한다."""

    produces_script: bool = False
    """`script.txt`를 만드는가. 내레이션 대본을 쓰는 타입만 참이다."""

    produces_summary: bool = False
    """`summary.json`을 만드는가. 원문 요약(PRD 7.2)을 거치는 타입만 참이다.

    참이어도 입력 경로에 원문이 없으면 생성되지 않는다 — 타입은 "요약 단계를 쓰는가"만
    선언하고, 실제 생성 여부는 입력 경로와의 논리곱이다 (PRD 6.2 표).
    """

    @property
    def content_artifact(self) -> str:
        """타입 전용 콘텐츠 산출물 파일명 (퀴즈는 `quiz.json`).

        **스키마가 확정한다.** 이름을 따로 들면 계약이 두 곳에 생기고, 한쪽만 바뀌었을 때
        파이프라인이 쓴 파일을 앱이 찾지 못한다.
        """
        return self.content_schema.name

    def check_config(self, config: Config) -> None:
        """타입이 요구하는 설정 조건을 확인한다. 선언하지 않았으면 아무것도 하지 않는다.

        Raises:
            ConfigError: 타입의 요구를 만족하지 않는 값이 있을 때.
        """
        if self.config_check is not None:
            self.config_check(config)

    def review(self, content: dict[str, Any], *, config: Config) -> list[ContentIssue]:
        """검수가 필요한 항목을 돌려준다. 선언하지 않았으면 빈 목록이다.

        빈 목록이 "검수할 것이 없다"와 "검수 기준이 없다"를 함께 뜻한다. 두 경우 모두
        파이프라인이 할 일이 같으므로(경고 없이 진행) 구분하지 않는다.
        """
        if self.content_review is None:
            return []
        return self.content_review(content, config=config)

    def load_content(
        self, path: Path, *, config: Config, video_format: str = "short"
    ) -> AuthoredContent:
        """완성된 콘텐츠 파일을 읽는다. `video_format`은 `ContentLoader`를 본다.

        기본값 `"short"`는 `schemas/scenes.DEFAULT_FORMAT`과 같은 값이다. 거기서 가져오지 못하는
        것은 `schemas`가 이 모듈을 import하기 때문이다(`available_types`).

        Raises:
            ContentFileError: 파일을 읽을 수 없거나 형식을 어겼을 때, 또는 이 타입이 그 입력을
                받지 않을 때.
        """
        if self.content_loader is None:
            raise ContentFileError(
                [self._unsupported(f"{self.name} 타입은 완성된 콘텐츠 파일 입력을 받지 않는다")],
                source=path,
            )
        return self.content_loader(path, config=config, video_format=video_format)

    def split_content(self, path: Path, *, config: Config) -> AuthoredSplit:
        """완성된 콘텐츠 파일을 영상 여러 편으로 나눈다 (#154).

        Raises:
            ContentFileError: 파일이 형식을 어겼거나 나눌 수 없는 양일 때, 또는 이 타입이 나누기를
                선언하지 않았을 때.
        """
        if self.content_splitter is None:
            raise ContentFileError(
                [self._unsupported(f"{self.name} 타입은 한 파일을 여러 편으로 나누지 않는다")],
                source=path,
            )
        return self.content_splitter(path, config=config)

    def check_field(self, path: Location, value: str, *, config: Config) -> dict[str, Any]:
        """칸 하나를 판정한다 (`FieldCheck`).

        Raises:
            ShortsTypeError: 이 타입이 칸 판정을 선언하지 않았을 때.
            ValueError: 글 칸이 아닌 자리일 때.
        """
        if self.field_check is None:
            raise ShortsTypeError(f"{self.name} 타입은 칸 판정을 선언하지 않았다")
        return self.field_check(path, value, config=config)

    def limits(self, config: Config) -> dict[str, Any]:
        """편집 화면의 상한·범위 (`FormLimits`).

        Raises:
            ShortsTypeError: 이 타입이 선언하지 않았을 때.
        """
        if self.form_limits is None:
            raise ShortsTypeError(f"{self.name} 타입은 편집 화면 상한을 선언하지 않았다")
        return self.form_limits(config)

    def read_file(self, path: Path) -> ContentFile:
        """편집하려고 연다 (`FileReader`)."""
        return self._file_hook("file_reader")(path)

    def write_file(self, path: Path, data: Any, *, base_revision: str | None = None) -> str:
        """편집한 트리를 저장한다 (`FileWriter`)."""
        return self._file_hook("file_writer")(path, data, base_revision=base_revision)

    def check_file(
        self, data: Any, *, config: Config, video_format: str = "short"
    ) -> list[ContentProblem]:
        """편집 중인 트리를 검사한다 (`FileCheck`). 기본 형식은 `load_content`와 같다."""
        return self._file_hook("file_check")(data, config=config, video_format=video_format)

    def content_parts(
        self, data: Any, *, config: Config, video_format: str, preview: bool = False
    ) -> AuthoredSplit:
        """편집 중인 트리 → 만들 편 (`FileParts`)."""
        return self._file_hook("file_parts")(
            data, config=config, video_format=video_format, preview=preview
        )

    def _file_hook(self, name: str) -> Any:
        hook = getattr(self, name)
        if hook is None:
            raise ShortsTypeError(f"{self.name} 타입은 콘텐츠 파일 편집을 선언하지 않았다")
        return hook

    @staticmethod
    def _unsupported(message: str) -> ContentProblem:
        return ContentProblem("unsupported", (), {}, message)

    def artifacts(self) -> tuple[str, ...]:
        """이 타입이 만드는 타입 전용 산출물 전부."""
        names = [self.content_artifact]
        if self.produces_script:
            names.append(SCRIPT_ARTIFACT)
        if self.produces_summary:
            names.append(SUMMARY_ARTIFACT)
        return tuple(names)

    def produces(self, artifact: str) -> bool:
        """`artifact`를 이 타입이 만드는지.

        후속 단계는 파일 부재를 실패로 판정하기 전에 이 값을 본다 (PRD 14.1). 조건이
        호출부마다 다시 쓰이면 퀴즈 타입의 정상 동작이 "파일 없음" 오류가 된다.

        Raises:
            ValueError: 타입이 결정하지 않는 산출물을 물었을 때. 조용히 `False`를
                돌려주면 항상 생성되는 공통 산출물을 건너뛰게 된다.
        """
        if artifact == self.content_artifact:
            return True
        if artifact == SCRIPT_ARTIFACT:
            return self.produces_script
        if artifact == SUMMARY_ARTIFACT:
            return self.produces_summary
        raise ValueError(
            f"{artifact!r}은 타입이 생성 여부를 결정하는 산출물이 아니다. "
            f"공통 산출물이거나 입력 경로가 결정한다 (PRD 6.2 표). "
            f"{self.name} 타입이 결정하는 것: "
            f"{', '.join((self.content_artifact, SCRIPT_ARTIFACT, SUMMARY_ARTIFACT))}"
        )


_REGISTRY: dict[str, ShortsType | str] = dict(BUILTIN_TYPES)
"""등록된 타입. 값은 선언 모듈 경로(미해석) 또는 해석된 `ShortsType`이다."""


def available_types() -> tuple[str, ...]:
    """등록된 타입 이름. `--type` 선택지와 스키마의 `type` 후보가 여기서 나온다."""
    return tuple(_REGISTRY)


def get_type(name: str) -> ShortsType:
    """타입 선언을 돌려준다. 처음 조회할 때 선언 모듈을 import한다."""
    try:
        entry = _REGISTRY[name]
    except KeyError:
        raise UnknownShortsTypeError(name) from None

    if isinstance(entry, str):
        entry = _load_declaration(name, entry)
        _REGISTRY[name] = entry  # import는 한 번이면 된다
    return entry


def register(shorts_type: ShortsType) -> None:
    """타입을 등록한다. 저장소 밖의 타입과 테스트용 타입이 쓰는 입구다."""
    if not shorts_type.name.strip():
        raise ShortsTypeError("쇼츠 타입 이름이 비어 있다")
    if shorts_type.name in _REGISTRY:
        raise ShortsTypeError(f"이미 등록된 쇼츠 타입 {shorts_type.name!r}이다")
    _REGISTRY[shorts_type.name] = shorts_type


def unregister(name: str) -> None:
    """등록을 해제한다. 내장 타입은 해제할 수 없다."""
    if name in BUILTIN_TYPES:
        raise ShortsTypeError(f"내장 타입 {name!r}은 해제할 수 없다")
    if _REGISTRY.pop(name, None) is None:
        raise UnknownShortsTypeError(name)


def _load_declaration(name: str, module_path: str) -> ShortsType:
    try:
        module = importlib.import_module(module_path)
    except ImportError as error:
        raise ShortsTypeError(
            f"쇼츠 타입 {name!r}의 선언 모듈 {module_path}을 import할 수 없다 — {error}"
        ) from error

    declared = getattr(module, DECLARATION_ATTR, None)
    if not isinstance(declared, ShortsType):
        raise ShortsTypeError(
            f"{module_path}에 {DECLARATION_ATTR}: ShortsType이 없다. "
            f"타입 선언은 그 타입의 패키지가 소유한다"
        )
    if declared.name != name:
        raise ShortsTypeError(
            f"{module_path}의 {DECLARATION_ATTR}.name이 {declared.name!r}이다. "
            f"레지스트리에 등록된 이름 {name!r}과 같아야 한다"
        )
    return declared
