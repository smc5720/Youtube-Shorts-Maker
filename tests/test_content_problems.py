"""완성된 문제 파일 검사의 구조화된 결과와 앱 입구 (#203, 앱 스펙 9.1·9.2·9.4·8.2·8.3).

지키는 것은 셋이다.

- **위반이 문장이 아니라 구조로 온다** — 종류마다 자리(`path`)·종류 코드·값이 있고, CLI 문장은 그
  구조에서 나온다. 문구 자체는 `test_quiz_file`·`test_choices`·`test_split`이 지킨다.
- **칸 판정이 파일 검사와 같은 답을 낸다** — 줄 수는 `text_fit` 하나로 세고 두 형식을 다 준다.
- **목록 입구는 판정하는 쪽의 값을 읽는다** — 상수를 복사하지 않는다.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from shorts_maker import assets, main, text_fit
from shorts_maker.config import Config, defaults
from shorts_maker.schemas import SchemaError
from shorts_maker.shorts_types import ContentFileError, ContentProblem, get_type
from shorts_maker.types.quiz import quiz_file
from shorts_maker.types.quiz.quiz_file import (
    PROBLEM_KINDS,
    QUESTION_RANGES,
    SPLIT_RANGE,
    check_field,
    form_limits,
    problem,
)

WRAPS = "대한민국최고봉인 한라산정상부의 백록담분화구는 언제쯤형성되었을까요? 정답은?"
"""글자 수 상한 안이지만 세로 질문 카드에서 5줄 (`test_quiz_file.WRAPS_PAST_THE_LIMIT`)."""

WIDE_CHOICE = "가" * 25
"""보기 칸(한글 17자 안팎)을 넘는 보기. 기본 상한 14자보다 길어 상한을 올린 설정에서만 쓴다."""

METADATA = "metadata:\n  titles: [가, 나, 다]\n  description: 설명\n  tags: [태그]\n"


def config(**overrides: Any) -> Config:
    data = defaults()
    for key, value in overrides.items():
        section, name = key.split("__")
        data[section][name] = value
    return Config(data, source=None)


def questions(count: int = 3, **extra: str) -> str:
    """문제 `count`개. `extra`는 첫 문제에 덧붙일 줄(`difficulty="x"` → `    difficulty: x`)."""
    items = []
    for n in range(1, count + 1):
        text = f"  - question: 질문 {n}번은?\n    answer: 정답 {n}\n    explanation: 해설 {n}\n"
        if n == 1:
            text += "".join(f"    {key}: {value}\n" for key, value in extra.items())
        items.append(text)
    return "questions:\n" + "".join(items)


VALID = "hook: 후킹\ncta: 마무리\n" + questions() + METADATA


def with_choices(*first: str, answer: str | None = None) -> str:
    """세 문제 모두 보기가 있는 파일. 첫 문제의 보기는 `first`."""
    items = []
    for n in range(1, 4):
        choices = list(first) if n == 1 else [f"보기 {n}-{k}" for k in range(1, 4)]
        ans = (answer if answer is not None else choices[0]) if n == 1 else choices[0]
        items.append(
            f"  - question: 질문 {n}번은?\n    answer: {ans}\n    explanation: 해설 {n}\n"
            "    choices:\n" + "".join(f"      - {c}\n" for c in choices)
        )
    return "hook: 후킹\ncta: 마무리\nquestions:\n" + "".join(items) + METADATA


def problems_of(
    tmp_path: Path, text: str | bytes | None, *, cfg: Config | None = None, fmt: str = "short"
) -> tuple[ContentProblem, ...]:
    path = tmp_path / "quiz.yaml"
    if isinstance(text, bytes):
        path.write_bytes(text)
    elif text is not None:
        path.write_text(text, encoding="utf-8")
    with pytest.raises(ContentFileError) as caught:
        if fmt == quiz_file.ALL:
            get_type("quiz").split_content(path, config=cfg or config())
        else:
            get_type("quiz").load_content(path, config=cfg or config(), video_format=fmt)
    return caught.value.problems


# (이름, 파일 내용, 설정, 형식, 종류, 자리, 값의 일부)
CASES: list[tuple[str, Any, Config | None, str, str, tuple, dict[str, Any]]] = [
    ("파일 없음", None, None, "short", "file_missing", (), {}),
    ("UTF-8 아님", "hook: 후킹".encode("cp949"), None, "short", "not_utf8", (), {}),
    ("YAML 문법", VALID.replace("answer: 정답 1", "answer: [정답 1"), None, "short",
     "yaml_syntax", (), {"line": 6}),
    ("최상위가 목록", "- 가\n- 나\n", None, "short", "root_not_mapping", (), {}),
    ("모르는 칸", VALID.replace("    answer: 정답 2\n", "    answer: 정답 2\n    anwser: 오타\n"),
     None, "short", "unknown_field", ("questions", 2, "anwser"), {}),
    ("필수 칸 없음", VALID.replace("    answer: 정답 3\n", ""), None, "short",
     "missing", ("questions", 3, "answer"), {}),
    ("메타데이터 없음", VALID.replace(METADATA, ""), None, "short", "missing", ("metadata",), {}),
    ("문제가 항목이 아님", VALID.replace("  - question: 질문 2번은?\n    answer: 정답 2\n"
                                  "    explanation: 해설 2\n", "  - 그냥 글\n"),
     None, "short", "not_mapping", ("questions", 2), {}),
    ("메타데이터가 항목이 아님", VALID.replace(METADATA, "metadata: 글\n"), None, "short",
     "not_mapping", ("metadata",), {"fields": ["titles", "description", "tags"]}),
    ("questions가 목록 아님", "hook: 후킹\ncta: 마무리\nquestions: 글\n" + METADATA, None, "short",
     "not_list", ("questions",), {}),
    ("태그가 목록 아님", VALID.replace("tags: [태그]", "tags: 태그"), None, "short",
     "not_list", ("metadata", "tags"), {}),
    ("글이 목록", VALID.replace("hook: 후킹", "hook: [가, 나]"), None, "short",
     "not_text", ("hook",), {}),
    ("제목 항목이 목록", VALID.replace("titles: [가, 나, 다]", "titles: [가, [나], 다]"), None,
     "short", "not_text", ("metadata", "titles", 2), {}),
    ("빈 칸", VALID.replace("cta: 마무리", "cta: ''"), None, "short", "empty", ("cta",), {}),
    ("빈 태그", VALID.replace("tags: [태그]", "tags: [태그, '']"), None, "short",
     "empty", ("metadata", "tags", 2), {}),
    ("글자 수", VALID.replace("질문 2번은?", "가" * 46), None, "short", "too_long",
     ("questions", 2, "question"),
     {"max_length": 45, "length": 46, "setting": "quiz.question_max_len"}),
    ("제목 글자 수", VALID.replace("titles: [가, 나, 다]", f"titles: [가, {'나' * 41}, 다]"),
     None, "short", "too_long", ("metadata", "titles", 2),
     {"max_length": 40, "setting": "metadata.title_max_len"}),
    ("줄 수", VALID.replace("질문 1번은?", WRAPS), None, "short", "too_many_lines",
     ("questions", 1, "question"), {"format": "short", "lines": 5, "max_lines": 4}),
    ("보기 칸 폭", with_choices(WIDE_CHOICE, "나", "다"), config(quiz__choice_max_len=30), "short",
     "choice_too_wide", ("questions", 1, "choices", 1), {"value": WIDE_CHOICE}),
    ("문제 수", VALID, None, "long", "question_count", ("questions",),
     {"format": "long", "low": 10, "high": 30, "count": 3}),
    ("전부의 문제 수", "hook: 후킹\ncta: 마무리\n" + questions(2) + METADATA, None, quiz_file.ALL,
     "question_count", ("questions",), {"format": "all", "low": 3, "high": 30, "count": 2}),
    ("보기 개수", with_choices("가"), None, "short", "item_count", ("questions", 1, "choices"),
     {"low": 2, "high": 4, "count": 1}),
    ("제목 개수", VALID.replace("titles: [가, 나, 다]", "titles: [가]"), None, "short",
     "item_count", ("metadata", "titles"), {"low": 3, "high": 3, "count": 1}),
    ("태그 개수", VALID.replace("tags: [태그]", "tags: [가, 나, 다]"),
     config(metadata__tag_max_count=2), "short", "item_count", ("metadata", "tags"),
     {"low": 1, "high": 2, "count": 3, "setting": "metadata.tag_max_count"}),
    ("난이도", "hook: 후킹\ncta: 마무리\n" + questions(difficulty="쉬움") + METADATA, None, "short",
     "not_allowed", ("questions", 1, "difficulty"), {"value": "쉬움"}),
    ("카운트다운", "hook: 후킹\ncta: 마무리\n" + questions(countdown_sec="0") + METADATA, None,
     "short", "not_positive_int", ("questions", 1, "countdown_sec"), {"value": "0"}),
    ("정답이 보기에 없음", with_choices("가", "나", answer="다"), None, "short",
     "answer_not_in_choices", ("questions", 1, "answer"), {"answer": "다", "choices": ["가", "나"]}),
    ("같은 보기", with_choices("가", "나", "가"), None, "short", "duplicate_choice",
     ("questions", 1, "choices", 3), {"value": "가"}),
    ("보기 섞임", with_choices("가", "나").replace(
        "    choices:\n      - 보기 3-1\n      - 보기 3-2\n      - 보기 3-3\n", ""
    ).replace("answer: 보기 3-1", "answer: 정답"), None, "short", "choices_mixed", ("questions",),
     {"missing": [3]}),
]


@pytest.mark.parametrize(
    ("text", "cfg", "fmt", "kind", "path", "values"),
    [case[1:] for case in CASES],
    ids=[case[0] for case in CASES],
)
def test_each_violation_names_its_place_kind_and_values(
    tmp_path: Path, text: Any, cfg: Config | None, fmt: str, kind: str, path: tuple,
    values: dict[str, Any],
) -> None:
    found = [p for p in problems_of(tmp_path, text, cfg=cfg, fmt=fmt) if p.kind == kind]

    assert found, f"{kind}가 나오지 않았다"
    assert found[0].path == path
    assert values.items() <= dict(found[0].values).items()


def test_unreadable_path_is_its_own_kind(tmp_path: Path) -> None:
    """디렉터리처럼 있지만 읽을 수 없는 경로 — 파일 없음과 다르게 고친다."""
    with pytest.raises(ContentFileError) as caught:
        get_type("quiz").load_content(tmp_path, config=config())

    assert [p.kind for p in caught.value.problems] == ["unreadable"]


def test_an_assembly_defect_is_reported_as_schema(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """칸을 다 본 뒤의 스키마 위반은 이 모듈의 결함이다 — 그래도 같은 구조로 온다."""
    def broken(content: Any) -> None:
        raise SchemaError(["quiz.json: 조립 결함"])

    monkeypatch.setattr(quiz_file, "validate_quiz", broken)
    problems = problems_of(tmp_path, VALID)

    assert [(p.kind, p.message) for p in problems] == [("schema", "quiz.json: 조립 결함")]


def test_every_kind_has_a_case() -> None:
    """종류 코드를 더하면 여기 사례도 더한다 — 앱이 문장을 만들 값이 테스트로 고정되어야 한다."""
    covered = {case[4] for case in CASES} | {"unreadable", "schema"}

    assert covered == set(PROBLEM_KINDS)


@pytest.mark.parametrize(
    ("text", "cfg", "fmt"), [case[1:4] for case in CASES], ids=[case[0] for case in CASES]
)
def test_the_cli_sentence_is_made_from_the_structure(
    tmp_path: Path, text: Any, cfg: Config | None, fmt: str
) -> None:
    """같은 종류·자리·값이면 같은 문장이다 — 문장에만 있는 정보가 없다."""
    for item in problems_of(tmp_path, text, cfg=cfg, fmt=fmt):
        assert problem(item.kind, item.path, **item.values).message == item.message


def test_error_text_is_the_problem_messages(tmp_path: Path) -> None:
    """CLI가 찍는 `str(error)`는 구조의 문장을 줄마다 옮긴 것이다 (main의 `입력 오류:`)."""
    path = tmp_path / "quiz.yaml"
    path.write_text(VALID.replace("cta: 마무리", "cta: ''").replace("hook: 후킹", "hook: ''"),
                    encoding="utf-8")
    with pytest.raises(ContentFileError) as caught:
        get_type("quiz").load_content(path, config=config())

    error = caught.value
    assert error.messages == ["hook: 비어 있다", "cta: 비어 있다"]
    assert str(error) == f"{path}:\nhook: 비어 있다\ncta: 비어 있다"


def test_problem_payload_is_json_shaped() -> None:
    item = problem("too_long", ("questions", 2, "question"), max_length=45, length=46,
                   setting="quiz.question_max_len", value="가" * 46)

    assert item.payload() == {
        "kind": "too_long",
        "path": ["questions", 2, "question"],
        "values": {"max_length": 45, "length": 46, "setting": "quiz.question_max_len",
                   "value": "가" * 46},
        "message": item.message,
    }


# --- 칸 판정 ---------------------------------------------------------------------------------

SAMPLES = [
    "태양계에서 가장 큰 행성은?",
    WRAPS,
    "가나다라마바사아자차카타파하 가나다라마바사아자차카타",
    "Which planet has the most moons in the Solar System?",
    "짧다",
]

FIELD_PATHS = {
    "hook": ("hook",),
    "cta": ("cta",),
    "question": ("questions", 1, "question"),
    "answer": ("questions", 1, "answer"),
    "explanation": ("questions", 1, "explanation"),
    "choices": ("questions", 1, "choices", 2),
}


@pytest.mark.parametrize("field", list(FIELD_PATHS))
@pytest.mark.parametrize("text", SAMPLES)
def test_field_check_counts_lines_for_both_formats_like_line_overflow(
    field: str, text: str
) -> None:
    """앱 스펙 8.2 — 두 형식을 다 주고, 넘침 판정은 입력 검사의 `line_overflow`와 같다."""
    element = quiz_file.LINE_ELEMENTS[field]
    result = check_field(FIELD_PATHS[field], text, config=config())

    assert set(result["lines"]) == set(text_fit.CANVAS_OF_FORMAT)
    for fmt, entry in result["lines"].items():
        expected = text_fit.fit(element, text, text_fit.CANVAS_OF_FORMAT[fmt])
        assert (entry["lines"], entry["max_lines"], entry["overflows"]) == (
            expected.lines, expected.max_lines, expected.overflows,
        )
    first = text_fit.line_overflow(element, text)
    overflowing = [fmt for fmt, entry in result["lines"].items() if entry["overflows"]]
    assert (overflowing[0] if overflowing else None) == (first.fmt if first else None)


@pytest.mark.parametrize("text", [WRAPS, "가" * 46, "태양계에서 가장 큰 행성은?", "  "])
def test_field_check_gives_the_same_problems_as_the_file_check(
    tmp_path: Path, text: str
) -> None:
    """칸 판정과 파일 검사가 갈리면 앱이 통과시킨 칸을 영상 만들기가 거부한다."""
    path = ("questions", 2, "question")
    from_field = check_field(path, text, config=config())["problems"]

    file = tmp_path / "quiz.yaml"
    file.write_text(VALID.replace("질문 2번은?", f"'{text}'"), encoding="utf-8")
    try:
        get_type("quiz").load_content(file, config=config())
        from_file = []
    except ContentFileError as error:
        from_file = [p.payload() for p in error.problems if p.path == path]
    assert from_field == from_file


def test_field_check_reports_length_cap_and_choice_width() -> None:
    result = check_field(("questions", 1, "choices", 1), WIDE_CHOICE,
                         config=config(quiz__choice_max_len=30))

    assert (result["length"], result["max_length"]) == (25, 30)
    assert [p["kind"] for p in result["problems"]] == ["choice_too_wide"]
    assert result["problems"][0]["path"] == ["questions", 1, "choices", 1]


def test_field_check_counts_no_lines_for_text_not_on_screen() -> None:
    result = check_field(("metadata", "titles", 1), "나" * 41, config=config())

    assert result["lines"] == {}
    assert [p["kind"] for p in result["problems"]] == ["too_long"]


@pytest.mark.parametrize("path", [("questions", 1, "countdown_sec"), ("questions", 1), ()])
def test_field_check_rejects_a_place_that_is_not_text(path: tuple) -> None:
    with pytest.raises(ValueError, match="글 칸이 아니다"):
        check_field(path, "3", config=config())


# --- 목록 ---------------------------------------------------------------------------------


def test_form_limits_read_the_deciding_values() -> None:
    """상한은 config에서, 범위는 `QUESTION_RANGES`·`SPLIT_RANGE`에서 — 바꾸면 따라 바뀐다."""
    cfg = config(quiz__question_max_len=30, quiz__countdown_sec=5, metadata__tag_max_count=4,
                 quiz__choice_max_len=12, metadata__title_max_len=33)

    limits = form_limits(cfg)

    assert limits["max_length"]["question"] == 30
    assert limits["max_length"]["choices"] == 12
    assert limits["max_length"]["titles"] == 33
    assert limits["countdown_sec"] == {"default": 5, "min": 1}
    assert limits["tag_count"] == [1, 4]
    assert limits["question_ranges"] == {
        **{fmt: list(bounds) for fmt, bounds in QUESTION_RANGES.items()},
        "all": list(SPLIT_RANGE),
    }
    assert set(limits["max_length"]) == set(quiz_file.LINE_ELEMENTS) | {"titles"}


def test_form_limits_have_no_countdown_ceiling() -> None:
    """앱 스펙 8.4 — 백엔드에 없는 상한 10초를 만들지 않는다."""
    assert "max" not in form_limits(config())["countdown_sec"]


def test_the_all_name_is_the_cli_value() -> None:
    assert quiz_file.ALL == main.ALL_FORMATS


def test_theme_labels_follow_the_theme_table() -> None:
    labels = assets.theme_labels()

    assert list(labels) == list(assets.theme_presets())
    assert labels["aurora"] == "오로라"
