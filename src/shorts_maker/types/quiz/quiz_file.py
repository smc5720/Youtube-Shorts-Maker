"""완성된 문제 YAML 파일 → `quiz.json`·`metadata.json` 내용 (퀴즈 스펙 3.3, 이슈 #144).

문제·정답·해설을 사람이(또는 사람이 시킨 Claude Code가) 이미 다 쓴 파일을 받는다. **LLM을
부르지 않는다** — 생성도, 블라인드 검증(#10)도, 메타데이터 생성도 없다. 형식은 2026-12-03
사용자가 확정했다.

네 가지가 이 모듈의 형태를 정한다.

- **스칼라를 원문 문자열로 읽는다** (`yaml.BaseLoader`). 기본 로더는 `answer: 1446`을 정수로,
  `answer: 010`을 8로, `answer: no`를 `False`로 바꾼다 — 화면에 나올 정답이 사람이 쓴 글자와
  달라진다. 정수가 필요한 칸(`countdown_sec`)만 여기서 바꾼다.
- **칸 이름은 산출물 스키마의 이름이다.** 파일 형식이 새 이름을 만들면 `quiz.json`과 계약이
  두 곳에 생긴다. 코드가 정하는 칸(`id`·`category`·`language`·`verify`·`source` 등)은 파일에
  적을 수 없다 — 적어도 쓰이지 않는 값을 받아 주면 사람은 그것이 반영됐다고 믿는다.
- **위반을 전부 모아 한 번에 말한다.** 각 줄은 "문제 N의 칸"을 가리킨다. 문제 번호는 1부터다
  — 파일을 쓰는 사람에게 `questions[0]`은 낯선 표기다. **위반은 문장이 아니라 구조다** (#203):
  자리·종류 코드·값(`ContentProblem`)이고 CLI 문장은 그 구조에서 만든다(`_describe`). 앱은 같은
  구조로 칸 옆에 오류를 그리고 자기 문장을 만든다(앱 스펙 9.4). 칸 하나의 판정(`check_field`)과
  편집 화면의 상한·범위(`form_limits`)도 여기서 낸다 — 판정이 파일 검사와 같은 함수를 지난다.
- **문제 수 범위는 형식이 정한다** (#153). 쇼츠 3~5, 롱폼 10~30이고 표는 `QUESTION_RANGES`
  하나다. 형식은 파일 칸이 아니라 CLI 인자(`--format`)다 — 같은 파일이 #154에서 롱폼과 쇼츠
  여러 편을 함께 만든다.
- **한 파일을 롱폼 1편과 쇼츠 여러 편으로 나누는 규칙도 여기 있다** (#154, `split`). 묶음 경계는
  문제 수로 정해지고 사람이 미리 적을 수 없으므로, 쇼츠 메타데이터는 묶음별 칸 없이 선택 칸
  `shorts_metadata` 하나를 모든 묶음이 같이 쓴다.
- **문제 순서는 파일 순서다.** LLM 경로는 난이도로 다시 정렬하지만(`quiz_generator`), 사람이
  정한 순서를 코드가 바꾸면 "왜 2번이 1번 자리에 있지"의 답이 파일에 없다.
"""

from __future__ import annotations

import hashlib
import math
import re
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any

import yaml

from ...schemas import SchemaError
from ...schemas.metadata import SCHEMA_VERSION as METADATA_SCHEMA_VERSION
from ...schemas.metadata import TITLE_COUNT, validate_metadata
from ...schemas.quiz import (
    AUTHORED,
    CHOICE_COUNT,
    DIFFICULTIES,
    SCHEMA_VERSION,
    TYPE,
    validate_quiz,
)
from ...schemas.scenes import DEFAULT_FORMAT, FORMATS
from ...shorts_types import (
    AuthoredContent,
    AuthoredPart,
    AuthoredSplit,
    ContentFile,
    ContentFileConflict,
    ContentFileError,
    ContentProblem,
    Location,
)
from ...run_context import commit_staged, stage_text
from ...text_fit import LineOverflow, fits, line_overflow
from .quiz_generator import (
    AUTHORED_ONLY_FIELDS,
    CAPPED_FIELDS,
    CATEGORY,
    LANGUAGE,
    LINE_ELEMENTS,
    MAX_QUESTIONS,
    MIN_QUESTIONS,
    describe_overflow,
    length_caps,
)

if TYPE_CHECKING:
    from ...config import Config

ROOT_FIELDS = ("hook", "cta", "questions", "metadata", "shorts_metadata")
SHORTS_METADATA = "shorts_metadata"
"""선택 칸 (#154). 한 파일을 나눈 쇼츠 모두가 쓰는 메타데이터이고 모양은 `metadata`와 같다.
없으면 나눈 쇼츠도 `metadata`를 쓴다. 롱폼과 `--format short|long` 한 편은 언제나 `metadata`다."""
QUESTION_REQUIRED = ("question", "answer", "explanation")
QUESTION_OPTIONAL = ("difficulty", "countdown_sec", "choices")
METADATA_FIELDS = ("titles", "description", "tags")

DEFAULT_DIFFICULTY = "medium"
"""`difficulty`를 적지 않은 문제의 값. 지금 이 값을 읽는 것은 LLM 경로의 정렬뿐이라 화면에는
영향이 없다 — 스키마가 필수로 두므로 가운데 값을 채운다."""

QUESTION_RANGES: dict[str, tuple[int, int]] = {
    "short": (MIN_QUESTIONS, MAX_QUESTIONS),
    "long": (10, 30),
}
"""형식 → 한 영상에 담는 문제 수 범위 (PRD 14.1 "롱폼", 이슈 #153).

**퀴즈의 규칙이라 여기 있다** — `config.SPEC`이 아니다(`quiz_generator.MIN_QUESTIONS`와 같은
이유). 쇼츠 범위는 LLM 경로의 `quiz.question_count` 범위와 같은 값을 쓴다. 롱폼은 이 입력에만
있다: LLM이 문제를 만드는 경로는 롱폼을 받지 않는다(`main`).
"""

ALL = "all"
"""한 파일로 롱폼과 쇼츠를 함께 만드는 `--format` 값 (`main.ALL_FORMATS`와 같은 값, #154). 형식이 아니라
`scenes.json`에 남지 않는다 — 문제 수 범위(`SPLIT_RANGE`)의 이름으로만 쓴다."""

SPLIT_RANGE = (QUESTION_RANGES["short"][0], QUESTION_RANGES["long"][1])
"""`--format all`이 받는 문제 수 (#154). 쇼츠 한 편을 만들 수 있는 최소부터 롱폼 상한까지다.
상한을 넘는 파일은 롱폼을 건너뛰고 쇼츠만 만드는 대신 거부한다 — 롱폼을 기대한 사람에게 조용히
쇼츠만 주면 31번째 문제를 지우면 되는 것을 알 길이 없다."""

if set(QUESTION_RANGES) != set(FORMATS):  # pragma: no cover - 계약과 표가 갈렸을 때만 걸린다
    raise RuntimeError(
        f"QUESTION_RANGES의 키 {sorted(QUESTION_RANGES)}가 형식 {sorted(FORMATS)}와 다르다"
    )

_DIGITS = re.compile(r"[0-9]+")

RANGE_LABELS = {"short": "쇼츠(short)", "long": "롱폼(long)", ALL: "롱폼과 쇼츠를 함께 만들 때(all)"}
"""문제 수 범위의 이름 — `question_count` 위반의 `format` 값 → CLI 문장."""

PROBLEM_KINDS = (
    "file_missing",  # 파일이 없다
    "not_utf8",  # UTF-8로 읽을 수 없다
    "unreadable",  # 그 밖의 읽기 실패 {reason}
    "yaml_syntax",  # {line(없을 수 있다), problem}
    "root_not_mapping",  # 최상위가 칸 목록이 아니다 {fields}
    "unknown_field",  # 모르는 칸 — path의 끝이 그 칸 이름 {allowed}
    "missing",  # 필수 칸이 없다
    "not_mapping",  # 하위 칸을 가진 항목이어야 한다 {fields}
    "not_list",  # 목록이어야 한다
    "not_text",  # 한 줄 글이어야 한다
    "empty",  # 비어 있다
    "too_long",  # 글자 수 상한 초과 {max_length, length, setting, value}
    "too_many_lines",  # 화면 줄 수 초과 {format, lines, max_lines, size, value}
    "choice_too_wide",  # 보기가 보기 칸 한 줄을 넘는다 {format, size, value}
    "question_count",  # 형식의 문제 수 범위 밖 {format, low, high, count}
    "item_count",  # 목록 항목 수 범위 밖 {low, high, count, setting(없을 수 있다)}
    "not_allowed",  # 정해진 값 중 하나가 아니다 {allowed, value}
    "not_positive_int",  # 1 이상의 정수가 아니다 {value}
    "answer_not_in_choices",  # {answer, choices}
    "duplicate_choice",  # 같은 보기가 두 번 — path는 두 번째 자리 {value}
    "choices_mixed",  # 보기가 있는 문제와 없는 문제가 섞였다 {missing: 보기 없는 문제 번호}
    "schema",  # 조립한 산출물이 스키마를 어겼다 — 이 모듈의 결함 {}
)
"""완성된 문제 파일 위반의 종류 코드 (#203, 앱 스펙 9.4).

**앱이 이 코드와 `values`로 자기 문장을 만든다** — 코드 이름을 바꾸면 앱이 깨진다. CLI 문장은
`_describe`가 같은 값으로 만든다.
"""

TEXT_FIELDS = (*CAPPED_FIELDS, *AUTHORED_ONLY_FIELDS, "titles", "description", "tags")
"""칸 판정(`check_field`)이 받는 글 칸 — 경로의 마지막 칸 이름."""


class _Problems(list[ContentProblem]):
    """위반을 모은다. `add`가 종류 코드와 값으로 CLI 문장까지 만든다."""

    def add(self, kind: str, path: Location, **values: Any) -> None:
        self.append(problem(kind, path, **values))


def problem(kind: str, path: Location, **values: Any) -> ContentProblem:
    """위반 하나. 문장은 구조에서 만든다 (#203)."""
    if kind not in PROBLEM_KINDS:  # pragma: no cover - 이 모듈의 오타일 때만 걸린다
        raise ValueError(f"모르는 종류 코드다: {kind!r}")
    return ContentProblem(kind, tuple(path), values, _describe(kind, tuple(path), values))


def load(
    path: Path, *, config: Config, video_format: str = DEFAULT_FORMAT
) -> AuthoredContent:
    """파일을 읽어 검증하고 `quiz.json`·`metadata.json` 내용을 만든다.

    `video_format`은 문제 수 범위만 바꾼다(`QUESTION_RANGES`). 산출물 내용은 형식과 무관하다 —
    형식을 `scenes.json`에 남기는 것은 파이프라인이다.

    Raises:
        ContentFileError: 파일을 읽을 수 없거나 YAML 문법·형식을 어겼을 때. 위반 전부를 담는다.
    """
    return parts(_read(path), config=config, video_format=video_format, source=path).parts[0].authored


def split(path: Path, *, config: Config) -> AuthoredSplit:
    """파일 하나 → 롱폼 1편(10문제 이상일 때) + 3~5문제 쇼츠 여러 편 (#154, `--format all`).

    쇼츠 묶음은 `chunk_sizes`가 정하고 파일 순서를 지킨다. **문제 `id`는 파일 번호 그대로다**
    — 두 번째 묶음의 id가 5~8이어도 화면의 인덱스는 영상 안의 순번이라(D1 5.2) `Q1 / 4`부터
    나온다. id를 다시 매기면 `quiz.json`의 문제가 파일의 몇 번째인지 사라진다.

    Raises:
        ContentFileError: 형식을 어겼거나 문제 수가 `SPLIT_RANGE` 밖일 때.
    """
    return parts(_read(path), config=config, video_format=ALL, source=path)


def parts(
    data: Any,
    *,
    config: Config,
    video_format: str,
    source: Path | None = None,
    preview: bool = False,
) -> AuthoredSplit:
    """트리 → 만들 편 (`load`·`split`과 정지 프레임 #205가 같은 길을 지난다).

    `short`·`long`은 한 편, `all`은 `split`의 나누기다. `preview`는 정지 프레임용이다 — **문제 수
    범위 위반만 넘긴다.** 범위는 영상을 만들 수 있는지의 규칙이고 문제가 하나라도 있으면 장면은
    그릴 수 있다(쓰는 중인 파일의 미리 보기, 앱 스펙 10.2). 빈 칸·글자 수 같은 그 밖의 위반은 장면이
    깨지므로 여전히 막는다.

    Raises:
        ContentFileError: 위반이 있을 때. 위반 전부를 담는다.
        ValueError: 모르는 형식.
    """
    if video_format != ALL and video_format not in QUESTION_RANGES:
        raise ValueError(
            f"모르는 형식이다: {video_format!r}. 쓸 수 있는 형식: {', '.join([*QUESTION_RANGES, ALL])}"
        )
    if not isinstance(data, dict):
        raise ContentFileError(
            [problem("root_not_mapping", (), fields=list(ROOT_FIELDS))], source=source
        )
    problems, content, metadata, shorts_metadata = _check_tree(
        data, config=config, range_format=video_format
    )
    if preview:
        problems = [
            item for item in problems
            if not (item.kind == "question_count" and item.values["count"] >= 1)
        ]
    if problems:
        raise ContentFileError(problems, source=source)
    if video_format != ALL:
        return AuthoredSplit(
            parts=(AuthoredPart(video_format, _authored(source, content, metadata)),)
        )
    if data.get(SHORTS_METADATA) is None:
        shorts_metadata = metadata

    questions = content["questions"]
    found: list[AuthoredPart] = []
    notes: list[str] = []
    long_low, _ = QUESTION_RANGES["long"]
    if len(questions) >= long_low:
        found.append(AuthoredPart("long", _authored(source, content, metadata)))
    else:
        notes.append(
            f"{len(questions)}문제라 롱폼({long_low}~{QUESTION_RANGES['long'][1]}문제)을 만들지 "
            "않는다 — 쇼츠만 만든다"
        )

    start = 0
    for size in chunk_sizes(len(questions)):
        chunk = {**content, "questions": questions[start : start + size]}
        start += size
        found.append(AuthoredPart("short", _authored(source, chunk, shorts_metadata)))
    return AuthoredSplit(parts=tuple(found), notes=tuple(notes))


def _check_tree(
    data: dict[str, Any], *, config: Config, range_format: str
) -> tuple[_Problems, dict[str, Any], dict[str, Any], dict[str, Any]]:
    """트리 하나의 위반 전부와 조립한 내용 — `load`·`split`·`check_file`이 같은 판정을 지난다."""
    problems = _Problems()
    content = _content(data, config=config, range_format=range_format, problems=problems)
    metadata = _metadata(data, config=config, problems=problems)
    # 한 편만 만들 때 쓰이지 않는 칸이지만 검사는 한다 — 같은 파일을 `--format all`로 다시
    # 돌렸을 때 처음 드러나면 고칠 기회를 한 번 잃는다.
    shorts_metadata = _metadata(
        data, config=config, problems=problems, field=SHORTS_METADATA, required=False
    )
    return problems, content, metadata, shorts_metadata


def chunk_sizes(count: int) -> list[int]:
    """문제 `count`개를 나눈 쇼츠 묶음 크기 (#154).

    `k = ceil(count / 5)`묶음으로 고르게 나누고 크기 차이가 나면 앞 묶음이 하나 더 크다.
    `count ≥ 3`이면 모든 묶음이 3~5문제다 — 10 → 5·5, 11 → 4·4·3, 30 → 5×6.
    """
    _, most = QUESTION_RANGES["short"]
    groups = math.ceil(count / most)
    base, extra = divmod(count, groups)
    return [base + 1] * extra + [base] * (groups - extra)


# --- 앱이 쓰는 입구 (#203, 앱 스펙 9.1·9.2) ---------------------------------------------------


def check_field(path: Location, value: str, *, config: Config) -> dict[str, Any]:
    """칸 하나의 값 → 글자 수·상한·형식별 줄 수·위반 (앱 스펙 9.1·8.2·8.3).

    `path`는 `ContentProblem.path`와 같은 자리이고 칸 종류는 그 안의 마지막 칸 이름이다
    (`("questions", 2, "choices", 1)` → 보기). **위반은 파일 검사(`load`)와 같은 함수가 낸다**
    — 칸 판정과 파일 검사가 갈리면 앱이 통과시킨 칸을 영상 만들기가 거부한다. 줄 수는 화면에
    그려지는 칸만, 만들 수 있는 형식 전부로 센다(파일 하나가 두 형식을 만든다, 스펙 8.2).

    Raises:
        ValueError: 글 칸이 아닌 자리이거나 `value`가 문자열이 아닐 때.
    """
    field = _field_of(path)
    if field not in TEXT_FIELDS:
        raise ValueError(f"글 칸이 아니다: {list(path)}. 받는 칸: {', '.join(TEXT_FIELDS)}")
    if not isinstance(value, str):
        raise ValueError(f"값은 문자열이어야 한다. 받은 값: {value!r}")
    text = value.strip()
    cap, setting = _cap_of(field, config)
    problems = _Problems()
    if not text:
        problems.add("empty", path)
    else:
        _value_problems(field, text, tuple(path), cap=cap, setting=setting, problems=problems)
    element = LINE_ELEMENTS.get(field)
    lines = {}
    if element is not None and text:
        lines = {
            fmt: {
                "lines": result.lines,
                "max_lines": result.max_lines,
                "size": result.size,
                "overflows": result.overflows,
            }
            for fmt, result in fits(element, text).items()
        }
    return {
        "path": list(path),
        "length": len(text),
        "max_length": cap,
        "lines": lines,
        "problems": [item.payload() for item in problems],
    }


def form_limits(config: Config) -> dict[str, Any]:
    """앱 편집 화면이 쓰는 상한·범위·기본값 (앱 스펙 9.2). 앱은 이 값을 상수로 들지 않는다.

    전부 판정하는 쪽의 값을 그대로 읽는다 — 글자 수 상한은 `config`, 범위는 `QUESTION_RANGES`·
    `SPLIT_RANGE`, 개수는 스키마. 카운트다운은 하한만 있다(파일 값은 1 이상의 정수, 스펙 8.4).
    """
    return {
        "max_length": {field: _cap_of(field, config)[0] for field in (*LINE_ELEMENTS, "titles")},
        "title_count": TITLE_COUNT,
        "tag_count": [1, config.get("metadata.tag_max_count")],
        "choice_count": list(CHOICE_COUNT),
        "question_ranges": {
            **{fmt: list(bounds) for fmt, bounds in QUESTION_RANGES.items()},
            ALL: list(SPLIT_RANGE),
        },
        "countdown_sec": {"default": config.get("quiz.countdown_sec"), "min": 1},
        "difficulties": list(DIFFICULTIES),
        "default_difficulty": DEFAULT_DIFFICULTY,
    }


def check_file(data: Any, *, config: Config, video_format: str = DEFAULT_FORMAT) -> list[ContentProblem]:
    """편집 중인 트리의 위반 전부 (#204). `load`(`video_format`) 또는 `split`(`all`)과 같은 판정이다.

    파일 전체를 봐야 하는 것(문제 수 범위·보기 섞임·제목 개수)은 칸 판정(`check_field`)으로 못 한다.
    조립 결함(`schema`)은 여기 나오지 않는다 — 칸을 다 통과한 뒤에야 생긴다.

    Raises:
        ValueError: 모르는 형식.
    """
    if video_format != ALL and video_format not in QUESTION_RANGES:
        raise ValueError(
            f"모르는 형식이다: {video_format!r}. 쓸 수 있는 형식: {', '.join([*QUESTION_RANGES, ALL])}"
        )
    if not isinstance(data, dict):
        return [problem("root_not_mapping", (), fields=list(ROOT_FIELDS))]
    problems, *_ = _check_tree(data, config=config, range_format=video_format)
    return list(problems)


# --- 편집 앱의 열기·저장 (#204) ------------------------------------------------------------


class _TextDumper(yaml.SafeDumper):
    """형 추론을 끈 쓰기. `BaseLoader`로 읽은 글자가 따옴표 없이 같은 글자로 돌아간다.

    기본 리졸버는 `010`·`no`·`1446`을 정수·불로 볼 수 있는 글로 보고 따옴표를 씌운다. 읽는 쪽이
    `BaseLoader`라 따옴표가 없어도 같은 글자이므로, 사람이 쓴 모양(`answer: 1446`)을 저장 한 번에
    `answer: '1446'`로 바꾸지 않는다. 따옴표는 YAML 문법이 요구할 때만(`: `, `#`, 앞뒤 공백 …) 붙는다.
    """

    yaml_implicit_resolvers: dict[Any, Any] = {}

    def increase_indent(self, flow: bool = False, indentless: bool = False) -> None:
        # 목록을 부모 칸보다 들여 쓴다(`questions:` 아래 `  - question:`) — 예시 파일과 사람이 쓰는 모양이다.
        super().increase_indent(flow, False)


_WIDTH = 2**31 - 1
"""긴 글을 여러 줄로 접지 않는다 — 접힌 글은 같은 값이지만 사람이 고칠 때 한 문장이 줄로 갈린다."""


def read_file(path: Path) -> ContentFile:
    """편집하려고 연다 (#204). **검사하지 않는다** — 빈 칸·모르는 칸이 있는 파일도 연다.

    빈 파일은 빈 트리다(새 파일). 최상위가 칸 묶음이 아닌 파일은 편집할 트리가 없어 거부한다.

    Raises:
        ContentFileError: 파일이 없거나, UTF-8이 아니거나, YAML 문법이 깨졌거나, 최상위가 칸 묶음이 아닐 때.
    """
    raw = _read_bytes(path)
    data = _parse(raw.decode("utf-8-sig"), path=path, allow_empty=True)
    return ContentFile(data=data, revision=_revision(raw), comments_lost=_has_body_comments(raw))


def write_file(path: Path, data: Any, *, base_revision: str | None = None) -> str:
    """편집한 트리를 저장하고 새 `revision`을 돌려준다 (#204). 검사하지 않는다(앱 스펙 6장).

    칸 순서는 트리 순서 그대로이고(읽은 파일의 순서, 새 칸은 끝) 모르는 칸도 그대로 쓴다 — 저장은
    데이터를 버리지 않는다. 디스크 파일의 맨 앞 주석 묶음은 지키고, 그 밖의 주석은 사라진다
    (`ContentFile.comments_lost`가 미리 알린다). 임시 파일에 쓰고 바꿔 끼운다.

    Raises:
        ContentFileConflict: `base_revision`을 줬는데 디스크 파일이 그 판이 아닐 때(지워졌을 때 포함).
        ValueError: 트리에 글·목록·칸 묶음이 아닌 값이 있을 때.
        OSError: 쓰지 못했을 때.
    """
    if not isinstance(data, dict):
        raise ValueError("최상위는 칸 묶음이어야 한다")
    _check_writable(data, ())
    current = path.read_bytes() if path.is_file() else None
    if base_revision is not None:
        actual = _revision(current) if current is not None else None
        if actual != base_revision:
            raise ContentFileConflict(path, expected=base_revision, actual=actual)

    body = yaml.dump(
        data, Dumper=_TextDumper, allow_unicode=True, sort_keys=False,
        default_flow_style=False, width=_WIDTH,
    ) if data else ""
    header = _header(current.decode("utf-8-sig", errors="replace")) if current is not None else ""
    text = header + body
    commit_staged([(stage_text(path, text), path)])
    return _revision(path.read_bytes())


def _check_writable(node: Any, where: Location) -> None:
    """글·목록·칸 묶음만 쓴다. 숫자·`null`을 받으면 다시 읽을 때 글자가 달라진다(`1.0` → `"1.0"`)."""
    if isinstance(node, str):
        return
    if isinstance(node, list):
        for number, item in enumerate(node, start=1):
            _check_writable(item, (*where, number))
        return
    if isinstance(node, dict):
        for key, value in node.items():
            if not isinstance(key, str):
                raise ValueError(f"칸 이름은 글이어야 한다: {list(where)} {key!r}")
            _check_writable(value, (*where, key))
        return
    raise ValueError(f"글·목록·칸 묶음만 쓸 수 있다: {list(where)} — 받은 값 {node!r}")


def _revision(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _header(text: str) -> str:
    """파일 맨 앞의 주석 묶음(주석·빈 줄)과 그 뒤 빈 줄 하나. 주석이 없으면 빈 글."""
    lines: list[str] = []
    for line in text.splitlines():
        if line.strip() and not line.lstrip().startswith("#"):
            break
        lines.append(line)
    while lines and not lines[-1].strip():
        lines.pop()
    return "\n".join(lines) + "\n\n" if lines else ""


_INLINE_COMMENT = re.compile(r"(^|\s)#")


def _has_body_comments(raw: bytes) -> bool:
    """맨 앞 묶음 밖에 주석으로 보이는 줄이 있는가.

    YAML 스캐너는 주석을 토큰으로 내지 않아 줄 모양으로 본다 — 따옴표 안의 ` #`도 주석으로 세므로
    **많게 셀 수는 있어도 놓치지 않는다.** 이 값은 "저장하면 주석이 사라질 수 있다"는 알림이다.
    """
    text = raw.decode("utf-8-sig", errors="replace")
    body = text.splitlines()[len(_header(text).splitlines()):]
    return any(_INLINE_COMMENT.search(line) for line in body)


def _field_of(path: Location) -> str:
    names = [part for part in path if isinstance(part, str)]
    return names[-1] if names else ""


def _cap_of(field: str, config: Config) -> tuple[int | None, str]:
    """글 칸 → (글자 수 상한, 그 config 키). 상한이 없는 칸은 `(None, "")`."""
    if field in CAPPED_FIELDS:
        key = f"quiz.{field}_max_len"
    elif field == "choices":
        key = "quiz.choice_max_len"
    elif field == "titles":
        key = "metadata.title_max_len"
    else:
        return None, ""
    return config.get(key), key


# --- 읽기와 검사 -----------------------------------------------------------------------------


def _authored(
    path: Path | None, content: dict[str, Any], metadata: dict[str, Any]
) -> AuthoredContent:
    # 위에서 칸을 전부 봤으므로 여기서 걸리는 것은 이 모듈의 조립 결함이다. 그래도 산출물을
    # 쓰기 전에 계약을 확인한다 — 스키마가 바뀌었는데 여기만 낡으면 깨진 파일이 run에 남는다.
    try:
        validate_quiz(content)
        validate_metadata(metadata)
    except SchemaError as error:
        raise ContentFileError(
            [problem("schema", (), text=message) for message in error.messages], source=path
        ) from error
    return AuthoredContent(path=path, content=content, metadata=metadata)


def _read(path: Path) -> dict[str, Any]:
    return _parse(_read_bytes(path).decode("utf-8-sig"), path=path, allow_empty=False)


def _read_bytes(path: Path) -> bytes:
    def fail(kind: str, **values: Any) -> ContentFileError:
        return ContentFileError([problem(kind, (), **values)], source=path)

    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        raise fail("file_missing") from None
    except OSError as error:
        raise fail("unreadable", reason=str(error)) from error
    try:
        raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise fail("not_utf8") from None
    return raw


def _parse(text: str, *, path: Path, allow_empty: bool) -> dict[str, Any]:
    def fail(kind: str, **values: Any) -> ContentFileError:
        return ContentFileError([problem(kind, (), **values)], source=path)

    try:
        data = yaml.load(text, Loader=yaml.BaseLoader)
    except yaml.YAMLError as error:
        mark = getattr(error, "problem_mark", None)
        line = mark.line + 1 if mark is not None else None
        detail = getattr(error, "problem", None) or str(error)
        raise fail("yaml_syntax", line=line, problem=detail) from None

    if data is None and allow_empty:
        # 빈 파일(주석만 있는 파일 포함)은 새 파일이다 — 편집기는 빈 트리에서 시작한다.
        return {}
    if not isinstance(data, dict):
        raise fail("root_not_mapping", fields=list(ROOT_FIELDS))
    return data


def _content(
    data: dict[str, Any],
    *,
    config: Config,
    range_format: str,
    problems: _Problems,
) -> dict[str, Any]:
    caps = length_caps(config)
    _unknown(data, ROOT_FIELDS, path=(), problems=problems)

    hook = _text(data, "hook", path=("hook",), cap=caps["hook"], problems=problems)
    cta = _text(data, "cta", path=("cta",), cap=caps["cta"], problems=problems)

    raw = data.get("questions")
    questions: list[dict[str, Any]] = []
    if raw is None:
        problems.add("missing", ("questions",))
    elif not isinstance(raw, list):
        problems.add("not_list", ("questions",))
    else:
        low, high = SPLIT_RANGE if range_format == ALL else QUESTION_RANGES[range_format]
        if not low <= len(raw) <= high:
            problems.add(
                "question_count", ("questions",),
                format=range_format, low=low, high=high, count=len(raw),
            )
        for number, item in enumerate(raw, start=1):
            question = _question(item, number=number, config=config, caps=caps, problems=problems)
            if question is not None:
                questions.append(question)
        _check_choices_everywhere(raw, problems=problems)

    return {
        "schema_version": SCHEMA_VERSION,
        "type": TYPE,
        "category": CATEGORY,
        "language": LANGUAGE,
        "hook": hook,
        "cta": cta,
        "questions": questions,
    }


def _question(
    item: Any,
    *,
    number: int,
    config: Config,
    caps: dict[str, int],
    problems: _Problems,
) -> dict[str, Any] | None:
    where: Location = ("questions", number)
    if not isinstance(item, dict):
        problems.add("not_mapping", where, fields=list(QUESTION_REQUIRED))
        return None
    _unknown(item, QUESTION_REQUIRED + QUESTION_OPTIONAL, path=where, problems=problems)

    question: dict[str, Any] = {"id": number}
    for field in QUESTION_REQUIRED:
        question[field] = _text(
            item, field, path=(*where, field), cap=caps[field], problems=problems
        )

    difficulty = item.get("difficulty", DEFAULT_DIFFICULTY)
    if difficulty not in DIFFICULTIES:
        problems.add(
            "not_allowed", (*where, "difficulty"), allowed=list(DIFFICULTIES), value=difficulty
        )
    question["difficulty"] = difficulty

    countdown = item.get("countdown_sec")
    if countdown is None:
        question["countdown_sec"] = config.get("quiz.countdown_sec")
    elif isinstance(countdown, str) and _DIGITS.fullmatch(countdown) and int(countdown) >= 1:
        question["countdown_sec"] = int(countdown)
    else:
        # 정수 초만 받는다. 카운트다운 숫자 전환이 정수 초에 맞아야 한다 (PRD 7.5.1).
        problems.add("not_positive_int", (*where, "countdown_sec"), value=countdown)

    if "choices" in item:
        choices = _choices(item, where=where, config=config, problems=problems)
        if choices:
            question["choices"] = choices
            answer = question["answer"]
            if answer and answer not in choices:
                problems.add(
                    "answer_not_in_choices", (*where, "answer"), answer=answer, choices=choices
                )

    question["verify"] = {"status": AUTHORED}
    return question


def _choices(
    item: dict[str, Any], *, where: Location, config: Config, problems: _Problems
) -> list[str]:
    """보기 2~4개 (#166, 퀴즈 스펙 9.1). 글자 수·중복·화면 한 줄을 본다."""
    path: Location = (*where, "choices")
    low, high = CHOICE_COUNT
    cap, setting = _cap_of("choices", config)
    choices = _texts(item, "choices", path=path, cap=cap, setting=setting, problems=problems)
    raw = item.get("choices")
    if isinstance(raw, list) and not low <= len(raw) <= high:
        problems.add("item_count", path, low=low, high=high, count=len(raw))
    seen: set[str] = set()
    for position, (number, choice) in enumerate(choices):
        if choice in seen:
            problems.add("duplicate_choice", (*path, number), value=choice)
        seen.add(choice)
        if position < high and len(choice) <= cap:
            # 보기 칸 한 줄에 들어가는가 (#158과 같은 검사, 영상 스펙 v2 추정식).
            _overflow("choices", choice, (*path, number), problems=problems)
    return [choice for _, choice in choices]


def _check_choices_everywhere(raw: list[Any], *, problems: _Problems) -> None:
    """보기는 파일 안에서 전부 있거나 전부 없다 (퀴즈 스펙 9.1).

    섞이면 영상 중간에 화면 형식이 바뀌고 `--format all`이 나눈 편마다 형식이 갈린다.
    """
    items = [item for item in raw if isinstance(item, dict)]
    having = [number for number, item in enumerate(raw, start=1)
              if isinstance(item, dict) and "choices" in item]
    if having and len(having) != len(items):
        missing = [number for number, item in enumerate(raw, start=1)
                   if isinstance(item, dict) and "choices" not in item]
        problems.add("choices_mixed", ("questions",), missing=missing)


def _metadata(
    data: dict[str, Any],
    *,
    config: Config,
    problems: _Problems,
    field: str = "metadata",
    required: bool = True,
) -> dict[str, Any]:
    """`metadata` 또는 같은 모양의 `shorts_metadata` 칸 (#154)."""
    raw = data.get(field)
    titles: list[str] = []
    description = ""
    tags: list[str] = []
    where: Location = (field,)

    if raw is None:
        if required:
            problems.add("missing", where)
    elif not isinstance(raw, dict):
        problems.add("not_mapping", where, fields=list(METADATA_FIELDS))
    else:
        _unknown(raw, METADATA_FIELDS, path=where, problems=problems)
        cap, setting = _cap_of("titles", config)
        titles = [
            title for _, title in _texts(
                raw, "titles", path=(*where, "titles"), cap=cap, setting=setting,
                problems=problems,
            )
        ]
        if raw.get("titles") is not None and len(titles) != TITLE_COUNT:
            problems.add(
                "item_count", (*where, "titles"),
                low=TITLE_COUNT, high=TITLE_COUNT, count=len(titles),
            )
        description = _text(raw, "description", path=(*where, "description"), problems=problems)

        tag_max_count = config.get("metadata.tag_max_count")
        tags = [tag for _, tag in _texts(raw, "tags", path=(*where, "tags"), problems=problems)]
        if raw.get("tags") is not None and not 1 <= len(tags) <= tag_max_count:
            problems.add(
                "item_count", (*where, "tags"),
                low=1, high=tag_max_count, count=len(tags), setting="metadata.tag_max_count",
            )

    return {
        "schema_version": METADATA_SCHEMA_VERSION,
        "type": TYPE,
        "language": LANGUAGE,
        "titles": titles,
        "description": description,
        "tags": tags,
        # 출처가 없는 입력이다. 로컬 파일 경로는 업로드 설명에 붙일 출처가 아니다 (PRD 14.1).
        "source": None,
    }


def _text(
    node: dict[str, Any],
    field: str,
    *,
    path: Location,
    cap: int | None = None,
    problems: _Problems,
) -> str:
    """비어 있지 않은 문자열 칸 하나. 상한은 config의 `quiz.<칸>_max_len`이다.

    상한이 있는 칸은 화면 줄 수도 본다(#158) — 상한이 있는 칸이 곧 화면에 그려지는 칸이다.
    """
    value = node.get(field)
    if value is None:
        problems.add("missing", path)
        return ""
    if not isinstance(value, str):
        problems.add("not_text", path)
        return ""
    value = value.strip()
    if not value:
        problems.add("empty", path)
    else:
        setting = f"quiz.{field}_max_len" if cap is not None else ""
        _value_problems(field, value, path, cap=cap, setting=setting, problems=problems)
    return value


def _texts(
    node: dict[str, Any],
    field: str,
    *,
    path: Location,
    cap: int | None = None,
    setting: str = "",
    problems: _Problems,
) -> list[tuple[int, str]]:
    """비어 있지 않은 문자열의 목록 — (파일 안 번호, 글). 번호는 위반의 자리에 쓴다."""
    value = node.get(field)
    if value is None:
        problems.add("missing", path)
        return []
    if not isinstance(value, list):
        problems.add("not_list", path)
        return []

    texts = []
    for number, item in enumerate(value, start=1):
        if not isinstance(item, str):
            problems.add("not_text", (*path, number))
            continue
        if not item.strip():
            problems.add("empty", (*path, number))
            continue
        item = item.strip()
        if cap is not None and len(item) > cap:
            problems.add(
                "too_long", (*path, number),
                max_length=cap, length=len(item), setting=setting, value=item,
            )
        texts.append((number, item))
    return texts


def _value_problems(
    field: str,
    value: str,
    path: Location,
    *,
    cap: int | None,
    setting: str,
    problems: _Problems,
) -> None:
    """비어 있지 않은 글 하나의 글자 수·줄 수 (`_text`·`_texts`·`check_field`가 같이 쓴다).

    **한 칸에 원인을 하나만 말한다** — 글자 수가 넘친 칸은 줄 수를 보지 않는다. 글자 수를 줄이면
    줄 수도 다시 맞춰 볼 일이다. 렌더에서 자르지 않는다 — 잘린 문장은 화면에서 말이 안 된다.
    """
    if cap is not None and len(value) > cap:
        problems.add(
            "too_long", path, max_length=cap, length=len(value), setting=setting, value=value
        )
    elif cap is not None and field in LINE_ELEMENTS:
        # 글자 수 안이어도 어절 줄바꿈 때문에 줄 수를 넘을 수 있다 (#158). 한 파일이 롱폼과
        # 쇼츠를 함께 만들 수 있으므로(#154) `--format`과 무관하게 모든 형식을 본다 — 같은
        # 파일을 `--format all`로 다시 돌렸을 때 처음 드러나면 고칠 기회를 한 번 잃는다.
        _overflow(field, value, path, problems=problems)


def _overflow(field: str, value: str, path: Location, *, problems: _Problems) -> None:
    overflow = line_overflow(LINE_ELEMENTS[field], value)
    if overflow is None:
        return
    if field == "choices":
        # 보기 칸은 줄을 바꾸지 않는다 — 줄 수가 아니라 "한 줄에 안 들어간다"다 (앱 스펙 8.3).
        problems.add(
            "choice_too_wide", path, format=overflow.fmt, size=overflow.size, value=value,
            lines=overflow.lines, max_lines=overflow.max_lines,
        )
    else:
        problems.add(
            "too_many_lines", path, format=overflow.fmt, lines=overflow.lines,
            max_lines=overflow.max_lines, size=overflow.size, value=value,
        )


def _unknown(
    node: dict[str, Any], known: tuple[str, ...], *, path: Location, problems: _Problems
) -> None:
    """모르는 칸은 오류다 — 오타(`anwser`)를 버리면 필수 칸 누락과 함께 원인이 둘로 갈린다."""
    for key in node:
        if key not in known:
            problems.add("unknown_field", (*path, key), allowed=list(known))


# --- CLI 문장 (구조 → 문장) -------------------------------------------------------------------


def _label(path: Location) -> str:
    """자리 → CLI의 칸 표기. `문제 2 choices 1번째`, `metadata titles`, 파일 전체는 `최상위`."""
    if not path:
        return "최상위"
    words: list[str] = []
    parts = list(path)
    if parts[:1] == ["questions"] and len(parts) > 1:
        words.append(f"문제 {parts[1]}")
        parts = parts[2:]
    for part in parts:
        words.append(f"{part}번째" if isinstance(part, int) else part)
    return " ".join(words)


def _describe(kind: str, path: Location, values: Mapping[str, Any]) -> str:
    """종류 코드 + 값 → CLI 문장. #203 전의 문구 그대로다 — 문구 테스트가 그것을 지킨다."""
    label = _label(path)
    item = bool(path) and isinstance(path[-1], int)
    match kind:
        case "file_missing":
            return "파일이 없다"
        case "not_utf8":
            return "UTF-8로 읽을 수 없다"
        case "unreadable":
            return f"읽을 수 없다 — {values['reason']}"
        case "yaml_syntax":
            where = f"{values['line']}번째 줄: " if values.get("line") is not None else ""
            return f"{where}YAML 문법 오류 — {values['problem']}"
        case "root_not_mapping":
            return f"최상위가 칸 목록이어야 한다 ({', '.join(values['fields'])})"
        case "unknown_field":
            return (
                f"{_label(path[:-1])}: 알 수 없는 칸 {path[-1]!r}. "
                f"쓸 수 있는 칸: {', '.join(values['allowed'])}"
            )
        case "missing" if path[-1:] in (("metadata",), (SHORTS_METADATA,)):
            return (
                f"{label}: 필수 칸이 없다 — 업로드용 제목 "
                f"{TITLE_COUNT}개(titles)·설명(description)·태그(tags)를 적는다"
            )
        case "missing":
            return f"{label}: 필수 칸이 없다"
        case "not_mapping":
            return f"{label}: {'·'.join(values['fields'])} 칸을 가진 항목이어야 한다"
        case "not_list" if path == ("questions",):
            return "questions: 문제 목록이어야 한다 (각 문제를 '- '로 시작한다)"
        case "not_list":
            return f"{label}: 목록이어야 한다 (각 항목을 '- '로 시작하거나 [a, b]로 쓴다)"
        case "not_text" | "empty" if item:
            return f"{label}: 비어 있지 않은 글이어야 한다"
        case "not_text":
            return f"{label}: 한 줄 글이어야 한다 (목록이나 하위 칸을 둘 수 없다)"
        case "empty":
            return f"{label}: 비어 있다"
        case "too_long":
            return (
                f"{label}: {values['max_length']}자 이하여야 한다 ({values['setting']}). "
                f"받은 값: {values['length']}자 — {values['value']!r}"
            )
        case "too_many_lines" | "choice_too_wide":
            overflow = LineOverflow(
                values["format"], values["lines"], values["max_lines"], values["size"]
            )
            return f"{label}: {describe_overflow(overflow, values['value'])}"
        case "question_count":
            return (
                f"questions: {RANGE_LABELS[values['format']]}는 "
                f"{values['low']}~{values['high']}문제여야 한다. 받은 값: {values['count']}문제"
            )
        case "item_count" if values["low"] == values["high"]:
            return f"{label}: 정확히 {values['low']}개여야 한다. 받은 값: {values['count']}개"
        case "item_count":
            setting = f" ({values['setting']})" if values.get("setting") else ""
            return (
                f"{label}: {values['low']}~{values['high']}개여야 한다{setting}. "
                f"받은 값: {values['count']}개"
            )
        case "not_allowed":
            return (
                f"{label}: {' / '.join(values['allowed'])} 중 하나여야 한다. "
                f"받은 값: {values['value']!r}"
            )
        case "not_positive_int":
            return f"{label}: 1 이상의 정수(초)여야 한다. 받은 값: {values['value']!r}"
        case "answer_not_in_choices":
            return (
                f"{label}: 보기(choices) 중 하나와 글자 그대로 같아야 한다. "
                f"받은 값: {values['answer']!r} — 보기: "
                f"{', '.join(repr(c) for c in values['choices'])}"
            )
        case "duplicate_choice":
            return f"{_label(path[:-1])}: 같은 보기가 두 번 있다 — {values['value']!r}"
        case "choices_mixed":
            return (
                "choices: 모든 문제에 있거나 모두 없어야 한다 — "
                f"보기가 없는 문제: {', '.join(str(n) for n in values['missing'])}"
            )
        case "schema":
            return values["text"]
    raise ValueError(f"모르는 종류 코드다: {kind!r}")  # pragma: no cover
