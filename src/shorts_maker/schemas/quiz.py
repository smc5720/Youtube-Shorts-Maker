"""`quiz.json` 스키마 — 퀴즈 타입의 콘텐츠 산출물 (퀴즈 스펙 3.1).

사람이 검수·수정하는 원본이다. `scenes.json`은 여기서 파생되며, 이 파일을 읽는 코드는
`quiz_generator` / `quiz_verifier` / 장면 템플릿뿐이다 — 공통 파이프라인은 열지 않는다
(PRD 7.4.1).
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from .core import Object, Scalar, Schema, integer, items, number, section, text

SCHEMA_VERSION = 1
KNOWN_VERSIONS = (1,)

TYPE = "quiz"
DIFFICULTIES = ("easy", "medium", "hard")
AUTHORED = "authored"
"""사람이 완성해 넣은 문제 (#144). **검증 결과가 아니라 "검증 대상이 아니다"이다.**

`--quiz-file` 경로가 초안에 적는 값이고, 블라인드 검증(#10)도 임계값 판정(#11)도 이 문제를
건드리지 않는다. 사람이 쓴 정답을 같은 모델에게 다시 물어 `verified`로 만들면 이름만 검증이고,
`verify`를 비워 두면 `quiz_review`가 "검증 미완료"로 flagged를 단다 — 둘 다 사실이 아니다.
"""

VERIFY_STATUSES = ("verified", "unverified", "flagged", AUTHORED)

CHOICE_COUNT = (2, 4)
"""보기 선택형 문제의 보기 수 (퀴즈 스펙 9.1, #111·#166). 문제마다 달라도 된다."""

_VERIFY_FIELDS = {
    "status": text(choices=VERIFY_STATUSES),
    # `authored`만 없다 — 검증하지 않은 문제에 확신도를 적으면 지어낸 숫자다.
    # 나머지 상태에서 필수인 것은 `_check_confidence`가 강제한다.
    "confidence": number(minimum=0.0, maximum=1.0, required=False),
    # 근거를 대지 못하는 검증도 있다. 필수로 만들면 모델이 출처를 지어내는 쪽으로
    # 압력을 받는다 — 사실 검증(퀴즈 스펙 5장)의 목적과 반대다.
    "source": text(required=False),
}

_QUESTION = Object(
    {
        "id": integer(minimum=1),
        "question": text(),
        "answer": text(),
        "explanation": text(),
        "difficulty": text(choices=DIFFICULTIES),
        # 정수 초만 받는다. 카운트다운 숫자 전환이 정수 초에 맞아야 한다 (PRD 7.5.1).
        "countdown_sec": integer(minimum=1),
        # **초안에는 없다.** `quiz_generator`(#9)가 만든 직후에는 비어 있고
        # `quiz_verifier`(#10)가 채운다. 필수로 두면 #9가 자기 산출물을 검증할 수 없다.
        "verify": section(_VERIFY_FIELDS, required=False),
        # 보기 선택형일 때만 있다 (#166, 퀴즈 스펙 9.1). 완성된 문제 파일에서만 오고 LLM 경로는
        # 만들지 않는다(`_MODEL_OMITS_QUESTION`). 정답 위치를 따로 적는 칸은 없다 — `answer`가
        # 보기 중 하나와 글자 그대로 같다(`_check_choices`). 두면 정답이 두 곳에 생긴다.
        "choices": items(
            Scalar("str"), min_items=CHOICE_COUNT[0], max_items=CHOICE_COUNT[1], required=False
        ),
    }
)

_ROOT = Object(
    {
        "schema_version": integer(minimum=1),
        "type": text(choices=(TYPE,)),
        "category": text(),
        "language": text(),
        "hook": text(),
        "cta": text(),
        "questions": items(_QUESTION, min_items=1),
    }
)


def _check_unique_ids(data: Any, errors: list[str]) -> None:
    """`id`는 문제를 가리키는 유일한 손잡이다.

    `scenes.json`의 `question_id`와 편집 앱의 문제 선택이 이 값을 참조한다. 중복되면
    "3번 문제 정답 수정"이 어느 장면에 반영될지 알 수 없다.
    """
    seen: dict[int, int] = {}
    for index, question in enumerate(data["questions"]):
        question_id = question["id"]
        if question_id in seen:
            errors.append(
                f"questions[{index}].id: 중복된 id {question_id} "
                f"(questions[{seen[question_id]}]와 같다)"
            )
        else:
            seen[question_id] = index


def _check_confidence(data: Any, errors: list[str]) -> None:
    """`confidence`는 검증을 거친 상태에서만 있고, 그때는 반드시 있다.

    상태에 따라 필수 여부가 갈리는 규칙이라 필드 선언으로 적을 수 없다. 검증기가 낸 상태에서
    값이 빠지면 임계값 판정(`quiz_review`)이 근거 없이 돈다.
    """
    for index, question in enumerate(data["questions"]):
        entry = question.get("verify")
        if entry is None:
            continue
        has_confidence = "confidence" in entry
        if entry["status"] == AUTHORED and has_confidence:
            errors.append(
                f"questions[{index}].verify.confidence: {AUTHORED} 문제에는 없어야 한다 "
                "(검증하지 않은 문제다)"
            )
        elif entry["status"] != AUTHORED and not has_confidence:
            errors.append(f"questions[{index}].verify.confidence: 필수 필드가 없다")


def _check_choices(data: Any, errors: list[str]) -> None:
    """보기는 파일 안에서 전부 있거나 전부 없고, 정답은 보기 중 하나다 (퀴즈 스펙 9.1).

    섞이면 영상 중간에 화면 형식이 바뀌고, `--format all`이 나눈 편마다 형식이 갈린다.
    """
    questions = data["questions"]
    with_choices = [index for index, question in enumerate(questions) if "choices" in question]
    if with_choices and len(with_choices) != len(questions):
        missing = [f"questions[{index}]" for index in range(len(questions))
                   if index not in with_choices]
        errors.append(
            f"choices: 모든 문제에 있거나 모두 없어야 한다 — 없는 문제: {', '.join(missing)}"
        )
    for index in with_choices:
        question = questions[index]
        choices = question["choices"]
        if len(set(choices)) != len(choices):
            errors.append(f"questions[{index}].choices: 같은 보기가 두 번 있다")
        if question["answer"] not in choices:
            errors.append(
                f"questions[{index}].answer: 보기 중 하나와 글자 그대로 같아야 한다. "
                f"받은 값: {question['answer']!r}"
            )


QUIZ_SCHEMA = Schema(
    name="quiz.json",
    versions=KNOWN_VERSIONS,
    root=_ROOT,
    checks=(_check_unique_ids, _check_confidence, _check_choices),
)


# --- 생성기가 LLM에 넘기는 부분 스키마 --------------------------------------

_MODEL_OMITS_ROOT = ("schema_version", "type", "category", "language")
"""모델에게 묻지 않는 최상위 필드 — 전부 코드가 정한다 (버전, 타입 이름, 고정 분류·언어)."""

_MODEL_OMITS_QUESTION = ("id", "countdown_sec", "verify", "choices")
"""모델에게 묻지 않는 문제 필드.

`id`는 난이도 정렬 뒤에 코드가 1부터 다시 매기고, `countdown_sec`은 config가 정하며,
`verify`는 `quiz_verifier`(#10)가 채운다. 물어봐야 버려지는 값에 토큰을 쓰지 않는다.
`choices`는 LLM 경로가 만들지 않는 칸이다(퀴즈 스펙 9.1) — 오답 보기의 품질을 검증할 방법이
정해질 때까지 그 경로는 주관식이다.
"""


def content_json_schema(
    *, question_count: int, caps: Mapping[str, int]
) -> dict[str, Any]:
    """`quiz_generator`가 `--json-schema`로 넘길 JSON Schema.

    **`QUIZ_SCHEMA`에서 파생한다.** 프롬프트 쪽에 필드 이름을 손으로 다시 적으면 계약이
    두 곳에 생기고, 한쪽만 고쳐졌을 때 모델이 낡은 모양을 만들어 낸다 (PRD 14.1).
    스파이크 2.2가 실측한 형태 — 3.1의 콘텐츠 구조에서 `verify`를 뺀 것 — 와 같다.

    길이·개수 상한은 스키마가 아니라 config가 정하므로 여기서 받아 얹는다. CLI가
    `--json-schema`를 강제하므로(스파이크 4.3) 상한 위반은 대개 모델 쪽에서 걸러진다.

    Args:
        caps: 필드 이름 → 글자 수 상한. 상한이 없는 필드는 빼도 된다. 어느 필드가
            상한을 갖는지는 config가 정하므로(`quiz.<필드>_max_len`) 여기 목록을 두지
            않는다 — 두면 키를 추가할 때 고칠 곳이 하나 늘어난다.
    """
    schema = _ROOT.without(*_MODEL_OMITS_ROOT).to_json_schema()

    questions = schema["properties"]["questions"]
    questions["items"] = _QUESTION.without(*_MODEL_OMITS_QUESTION).to_json_schema()
    # 문제 수는 정확히 config 값이다. 모델이 더 내거나 덜 내면 카운트다운·장면 수가
    # 사용자가 지정한 값과 달라진다.
    questions["minItems"] = question_count
    questions["maxItems"] = question_count

    applied = set()
    for properties in (schema["properties"], questions["items"]["properties"]):
        for field, limit in caps.items():
            if field in properties:
                properties[field]["maxLength"] = limit
                applied.add(field)

    # 얹을 자리가 없는 이름은 오타다. 조용히 넘기면 config에 값을 넣은 사람은 상한이
    # 걸렸다고 믿는데 모델은 그 제약을 받지 않는다.
    unknown = sorted(set(caps) - applied)
    if unknown:
        raise ValueError(
            f"모델에게 묻는 필드가 아니라 글자 수 상한을 얹을 수 없다: {', '.join(unknown)}"
        )
    return schema


def validate_quiz(data: Any, *, source: Path | None = None) -> None:
    """`quiz.json` 내용을 검증한다. 위반이 있으면 `SchemaError`."""
    QUIZ_SCHEMA.validate(data, source=source)


def load_quiz(path: Path) -> dict[str, Any]:
    """`quiz.json`을 읽고 검증해서 돌려준다."""
    return QUIZ_SCHEMA.load(path)
