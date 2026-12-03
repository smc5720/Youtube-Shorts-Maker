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
  — 파일을 쓰는 사람에게 `questions[0]`은 낯선 표기다.
- **문제 수 범위는 형식이 정한다** (#153). 쇼츠 3~5, 롱폼 10~30이고 표는 `QUESTION_RANGES`
  하나다. 형식은 파일 칸이 아니라 CLI 인자(`--format`)다 — 같은 파일이 #154에서 롱폼과 쇼츠
  여러 편을 함께 만든다.
- **문제 순서는 파일 순서다.** LLM 경로는 난이도로 다시 정렬하지만(`quiz_generator`), 사람이
  정한 순서를 코드가 바꾸면 "왜 2번이 1번 자리에 있지"의 답이 파일에 없다.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import TYPE_CHECKING, Any

import yaml

from ...schemas import SchemaError
from ...schemas.metadata import SCHEMA_VERSION as METADATA_SCHEMA_VERSION
from ...schemas.metadata import TITLE_COUNT, validate_metadata
from ...schemas.quiz import AUTHORED, DIFFICULTIES, SCHEMA_VERSION, TYPE, validate_quiz
from ...schemas.scenes import DEFAULT_FORMAT, FORMATS
from ...shorts_types import AuthoredContent, ContentFileError
from .quiz_generator import (
    CATEGORY,
    LANGUAGE,
    MAX_QUESTIONS,
    MIN_QUESTIONS,
    length_caps,
)

if TYPE_CHECKING:
    from ...config import Config

ROOT_FIELDS = ("hook", "cta", "questions", "metadata")
QUESTION_REQUIRED = ("question", "answer", "explanation")
QUESTION_OPTIONAL = ("difficulty", "countdown_sec")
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

_LABELS = {"short": "쇼츠", "long": "롱폼"}

if set(QUESTION_RANGES) != set(FORMATS):  # pragma: no cover - 계약과 표가 갈렸을 때만 걸린다
    raise RuntimeError(
        f"QUESTION_RANGES의 키 {sorted(QUESTION_RANGES)}가 형식 {sorted(FORMATS)}와 다르다"
    )

_DIGITS = re.compile(r"[0-9]+")


def load(
    path: Path, *, config: Config, video_format: str = DEFAULT_FORMAT
) -> AuthoredContent:
    """파일을 읽어 검증하고 `quiz.json`·`metadata.json` 내용을 만든다.

    `video_format`은 문제 수 범위만 바꾼다(`QUESTION_RANGES`). 산출물 내용은 형식과 무관하다 —
    형식을 `scenes.json`에 남기는 것은 파이프라인이다.

    Raises:
        ContentFileError: 파일을 읽을 수 없거나 YAML 문법·형식을 어겼을 때. 위반 전부를 담는다.
    """
    data = _read(path)
    errors: list[str] = []
    content = _content(data, config=config, video_format=video_format, errors=errors)
    metadata = _metadata(data, config=config, errors=errors)
    if errors:
        raise ContentFileError(errors, source=path)

    # 위에서 칸을 전부 봤으므로 여기서 걸리는 것은 이 모듈의 조립 결함이다. 그래도 산출물을
    # 쓰기 전에 계약을 확인한다 — 스키마가 바뀌었는데 여기만 낡으면 깨진 파일이 run에 남는다.
    try:
        validate_quiz(content)
        validate_metadata(metadata)
    except SchemaError as error:
        raise ContentFileError(error.messages, source=path) from error
    return AuthoredContent(path=path, content=content, metadata=metadata)


def _read(path: Path) -> dict[str, Any]:
    try:
        text = path.read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        raise ContentFileError(["파일이 없다"], source=path) from None
    except UnicodeDecodeError:
        raise ContentFileError(["UTF-8로 읽을 수 없다"], source=path) from None
    except OSError as error:
        raise ContentFileError([f"읽을 수 없다 — {error}"], source=path) from error

    try:
        data = yaml.load(text, Loader=yaml.BaseLoader)
    except yaml.YAMLError as error:
        mark = getattr(error, "problem_mark", None)
        where = f"{mark.line + 1}번째 줄: " if mark is not None else ""
        problem = getattr(error, "problem", None) or str(error)
        raise ContentFileError([f"{where}YAML 문법 오류 — {problem}"], source=path) from None

    if not isinstance(data, dict):
        raise ContentFileError(
            [f"최상위가 칸 목록이어야 한다 ({', '.join(ROOT_FIELDS)})"], source=path
        )
    return data


def _content(
    data: dict[str, Any], *, config: Config, video_format: str, errors: list[str]
) -> dict[str, Any]:
    caps = length_caps(config)
    _unknown(data, ROOT_FIELDS, where="최상위", errors=errors)

    hook = _text(data, "hook", label="hook", cap=caps["hook"], errors=errors)
    cta = _text(data, "cta", label="cta", cap=caps["cta"], errors=errors)

    raw = data.get("questions")
    questions: list[dict[str, Any]] = []
    if raw is None:
        errors.append("questions: 필수 칸이 없다")
    elif not isinstance(raw, list):
        errors.append("questions: 문제 목록이어야 한다 (각 문제를 '- '로 시작한다)")
    else:
        low, high = QUESTION_RANGES[video_format]
        if not low <= len(raw) <= high:
            errors.append(
                f"questions: {_LABELS[video_format]}({video_format})는 {low}~{high}문제여야 "
                f"한다. 받은 값: {len(raw)}문제"
            )
        for number, item in enumerate(raw, start=1):
            question = _question(item, number=number, config=config, caps=caps, errors=errors)
            if question is not None:
                questions.append(question)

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
    errors: list[str],
) -> dict[str, Any] | None:
    where = f"문제 {number}"
    if not isinstance(item, dict):
        errors.append(f"{where}: question·answer·explanation 칸을 가진 항목이어야 한다")
        return None
    _unknown(item, QUESTION_REQUIRED + QUESTION_OPTIONAL, where=where, errors=errors)

    question: dict[str, Any] = {"id": number}
    for field in QUESTION_REQUIRED:
        question[field] = _text(
            item, field, label=f"{where} {field}", cap=caps[field], errors=errors
        )

    difficulty = item.get("difficulty", DEFAULT_DIFFICULTY)
    if difficulty not in DIFFICULTIES:
        errors.append(
            f"{where} difficulty: {' / '.join(DIFFICULTIES)} 중 하나여야 한다. "
            f"받은 값: {difficulty!r}"
        )
    question["difficulty"] = difficulty

    countdown = item.get("countdown_sec")
    if countdown is None:
        question["countdown_sec"] = config.get("quiz.countdown_sec")
    elif isinstance(countdown, str) and _DIGITS.fullmatch(countdown) and int(countdown) >= 1:
        question["countdown_sec"] = int(countdown)
    else:
        # 정수 초만 받는다. 카운트다운 숫자 전환이 정수 초에 맞아야 한다 (PRD 7.5.1).
        errors.append(
            f"{where} countdown_sec: 1 이상의 정수(초)여야 한다. 받은 값: {countdown!r}"
        )

    question["verify"] = {"status": AUTHORED}
    return question


def _metadata(data: dict[str, Any], *, config: Config, errors: list[str]) -> dict[str, Any]:
    raw = data.get("metadata")
    titles: list[str] = []
    description = ""
    tags: list[str] = []

    if raw is None:
        errors.append(
            "metadata: 필수 칸이 없다 — 업로드용 제목 "
            f"{TITLE_COUNT}개(titles)·설명(description)·태그(tags)를 적는다"
        )
    elif not isinstance(raw, dict):
        errors.append("metadata: titles·description·tags 칸을 가진 항목이어야 한다")
    else:
        _unknown(raw, METADATA_FIELDS, where="metadata", errors=errors)
        title_max_len = config.get("metadata.title_max_len")
        titles = _texts(
            raw, "titles", label="metadata titles", cap=title_max_len,
            cap_key="metadata.title_max_len", errors=errors,
        )
        if raw.get("titles") is not None and len(titles) != TITLE_COUNT:
            errors.append(
                f"metadata titles: 정확히 {TITLE_COUNT}개여야 한다. 받은 값: {len(titles)}개"
            )
        description = _text(raw, "description", label="metadata description", errors=errors)

        tag_max_count = config.get("metadata.tag_max_count")
        tags = _texts(raw, "tags", label="metadata tags", errors=errors)
        if raw.get("tags") is not None and not 1 <= len(tags) <= tag_max_count:
            errors.append(
                f"metadata tags: 1~{tag_max_count}개여야 한다 (metadata.tag_max_count). "
                f"받은 값: {len(tags)}개"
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
    label: str,
    cap: int | None = None,
    errors: list[str],
) -> str:
    """비어 있지 않은 문자열 칸 하나. 상한은 config의 `quiz.<칸>_max_len`이다."""
    value = node.get(field)
    if value is None:
        errors.append(f"{label}: 필수 칸이 없다")
        return ""
    if not isinstance(value, str):
        errors.append(f"{label}: 한 줄 글이어야 한다 (목록이나 하위 칸을 둘 수 없다)")
        return ""
    value = value.strip()
    if not value:
        errors.append(f"{label}: 비어 있다")
    elif cap is not None and len(value) > cap:
        # 렌더에서 자르지 않는다 — 잘린 문장은 화면에서 말이 안 된다 (`quiz_generator`와 같다).
        key = f"quiz.{field}_max_len"
        errors.append(
            f"{label}: {cap}자 이하여야 한다 ({key}). 받은 값: {len(value)}자 — {value!r}"
        )
    return value


def _texts(
    node: dict[str, Any],
    field: str,
    *,
    label: str,
    cap: int | None = None,
    cap_key: str = "",
    errors: list[str],
) -> list[str]:
    """비어 있지 않은 문자열의 목록."""
    value = node.get(field)
    if value is None:
        errors.append(f"{label}: 필수 칸이 없다")
        return []
    if not isinstance(value, list):
        errors.append(f"{label}: 목록이어야 한다 (각 항목을 '- '로 시작하거나 [a, b]로 쓴다)")
        return []

    texts = []
    for number, item in enumerate(value, start=1):
        if not isinstance(item, str) or not item.strip():
            errors.append(f"{label} {number}번째: 비어 있지 않은 글이어야 한다")
            continue
        item = item.strip()
        if cap is not None and len(item) > cap:
            errors.append(
                f"{label} {number}번째: {cap}자 이하여야 한다 ({cap_key}). "
                f"받은 값: {len(item)}자 — {item!r}"
            )
        texts.append(item)
    return texts


def _unknown(node: dict[str, Any], known: tuple[str, ...], *, where: str, errors: list[str]) -> None:
    """모르는 칸은 오류다 — 오타(`anwser`)를 버리면 필수 칸 누락과 함께 원인이 둘로 갈린다."""
    for key in node:
        if key not in known:
            errors.append(f"{where}: 알 수 없는 칸 {key!r}. 쓸 수 있는 칸: {', '.join(known)}")
