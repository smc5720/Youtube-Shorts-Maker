"""문제 파일 열기·저장 — 새 앱의 편집 입구 (#204, 앱 스펙 6장·10.1).

지키는 것:

- **글자 그대로 왕복한다** — `BaseLoader`가 읽은 글자가 저장 뒤에도 같은 글자다(`010`·`no`·`1446`).
- **저장은 데이터를 버리지 않는다** — 빈 칸·모르는 칸·칸 순서가 남는다. 맨 앞 주석 묶음도 남는다.
- **바깥 편집을 덮지 않는다** — 연 뒤 바뀐 파일은 `conflict`다.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

from shorts_maker import api
from shorts_maker.config import Config, defaults
from shorts_maker.shorts_types import ContentFileConflict, ContentFileError, get_type
from shorts_maker.types.quiz import quiz_file

REPO_ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = REPO_ROOT / "examples" / "quiz.yaml"

TRICKY = [
    "1446", "010", "0x1F", "no", "yes", "Yes", "off", "null", "~", "true", "1e3", ".5", "3.0",
    "2026-12-04", "12:30", "a: b", "a #b", "#해시", "- 대시", "[괄호]", "{중괄호}", "'작은'", '"큰"',
    " 앞 공백", "뒤 공백 ", "*별", "&앰퍼", "!느낌", "%퍼센트", "@골뱅이", "`백틱", "|", ">",
    "줄\n바꿈", "탭\t문자", "", "가" * 300,
]
"""형 추론·YAML 문법이 글자를 바꿀 수 있는 값들. 쓰는 쪽이 필요한 곳에만 따옴표를 붙여야 한다."""


def config() -> Config:
    return Config(defaults(), source=None)


quiz = get_type("quiz")


def test_tricky_values_round_trip_as_written(tmp_path: Path) -> None:
    path = tmp_path / "quiz.yaml"
    data = {
        "hook": "후킹",
        "questions": [
            {"question": f"질문 {n}", "answer": value, "explanation": value}
            for n, value in enumerate(TRICKY, start=1)
        ],
        "metadata": {"titles": TRICKY[:3], "tags": TRICKY},
    }

    quiz.write_file(path, data)

    assert quiz.read_file(path).data == data


def test_plain_values_stay_unquoted(tmp_path: Path) -> None:
    """사람이 쓴 `answer: 1446`을 저장 한 번에 `'1446'`로 바꾸지 않는다 — 읽는 쪽이 BaseLoader라 같은 글자다."""
    path = tmp_path / "quiz.yaml"
    quiz.write_file(path, {"questions": [{"answer": "1446"}, {"answer": "010"}, {"answer": "no"}]})

    text = path.read_text(encoding="utf-8")

    assert "answer: 1446\n" in text
    assert "answer: 010\n" in text
    assert "answer: no\n" in text


def test_long_text_is_not_folded(tmp_path: Path) -> None:
    path = tmp_path / "quiz.yaml"
    sentence = "아주 긴 해설 문장 " * 40
    quiz.write_file(path, {"cta": sentence.strip()})

    assert len(path.read_text(encoding="utf-8").splitlines()) == 1


def test_example_file_round_trips_to_the_same_content(tmp_path: Path) -> None:
    """저장한 파일을 `--quiz-file`로 넣으면 원본과 같은 `quiz.json`·`metadata.json` 내용이 나온다."""
    saved = tmp_path / "quiz.yaml"
    opened = quiz.read_file(EXAMPLE)

    quiz.write_file(saved, opened.data)

    for fmt in ("short",):
        original = quiz.load_content(EXAMPLE, config=config(), video_format=fmt)
        again = quiz.load_content(saved, config=config(), video_format=fmt)
        assert again.content == original.content
        assert again.metadata == original.metadata


def test_an_incomplete_file_opens_and_saves_with_its_unknown_fields(tmp_path: Path) -> None:
    """쓰는 중인 파일은 불완전한 것이 정상이다(브리프 3.1) — 열고 저장하는 것을 막지 않는다."""
    path = tmp_path / "quiz.yaml"
    path.write_text(
        "hook:\nquestions:\n  - question: 질문\n    anwser: 오타\n    answer: ''\n",
        encoding="utf-8",
    )

    opened = quiz.read_file(path)
    quiz.write_file(path, opened.data, base_revision=opened.revision)

    again = quiz.read_file(path).data
    assert again == {"hook": "", "questions": [{"question": "질문", "anwser": "오타", "answer": ""}]}
    kinds = {p.kind for p in quiz.check_file(again, config=config())}
    assert {"empty", "unknown_field", "missing", "question_count"} <= kinds


def test_an_empty_file_is_an_empty_tree(tmp_path: Path) -> None:
    path = tmp_path / "quiz.yaml"
    path.write_text("# 새 파일\n", encoding="utf-8")

    assert quiz.read_file(path).data == {}


def test_field_order_is_the_file_order(tmp_path: Path) -> None:
    path = tmp_path / "quiz.yaml"
    path.write_text("metadata:\n  tags: [가]\n  titles: [나]\ncta: 끝\nhook: 처음\n", encoding="utf-8")

    data = quiz.read_file(path).data
    data["questions"] = []
    quiz.write_file(path, data)

    keys = [line.split(":")[0] for line in path.read_text(encoding="utf-8").splitlines()
            if line and not line.startswith(" ")]
    assert keys == ["metadata", "cta", "hook", "questions"]
    assert list(yaml.load(path.read_text(encoding="utf-8"), Loader=yaml.BaseLoader)["metadata"]) == [
        "tags", "titles",
    ]


def test_the_leading_comment_block_is_kept_and_other_comments_are_reported(tmp_path: Path) -> None:
    path = tmp_path / "quiz.yaml"
    path.write_text("# 머리 주석\n#\n# 둘째 줄\n\nhook: 후킹  # 줄 끝 주석\ncta: 끝\n", encoding="utf-8")

    opened = quiz.read_file(path)
    assert opened.comments_lost
    quiz.write_file(path, opened.data)

    text = path.read_text(encoding="utf-8")
    assert text.startswith("# 머리 주석\n#\n# 둘째 줄\n\nhook: 후킹\n")
    assert "줄 끝 주석" not in text
    assert not quiz.read_file(path).comments_lost


def test_example_file_keeps_its_header(tmp_path: Path) -> None:
    saved = tmp_path / "quiz.yaml"
    saved.write_bytes(EXAMPLE.read_bytes())
    opened = quiz.read_file(saved)

    quiz.write_file(saved, opened.data)

    assert saved.read_text(encoding="utf-8").startswith(
        EXAMPLE.read_text(encoding="utf-8").split("\n\n")[0] + "\n\n"
    )


def test_a_file_changed_after_opening_is_not_overwritten(tmp_path: Path) -> None:
    path = tmp_path / "quiz.yaml"
    path.write_text("hook: 처음\n", encoding="utf-8")
    opened = quiz.read_file(path)
    path.write_text("hook: 바깥에서 고침\n", encoding="utf-8")

    with pytest.raises(ContentFileConflict):
        quiz.write_file(path, {"hook": "앱에서 고침"}, base_revision=opened.revision)

    assert path.read_text(encoding="utf-8") == "hook: 바깥에서 고침\n"


def test_a_deleted_file_is_a_conflict(tmp_path: Path) -> None:
    path = tmp_path / "quiz.yaml"
    path.write_text("hook: 처음\n", encoding="utf-8")
    opened = quiz.read_file(path)
    path.unlink()

    with pytest.raises(ContentFileConflict, match="지워졌다"):
        quiz.write_file(path, {"hook": "앱"}, base_revision=opened.revision)
    assert not path.exists()


def test_saving_returns_the_revision_the_next_open_sees(tmp_path: Path) -> None:
    path = tmp_path / "quiz.yaml"

    revision = quiz.write_file(path, {"hook": "후킹"})

    assert quiz.read_file(path).revision == revision
    quiz.write_file(path, {"hook": "다시"}, base_revision=revision)


@pytest.mark.parametrize("data", [{"hook": 3}, {"hook": None}, {"questions": [1.5]}, {1: "가"}, ["가"]])
def test_values_that_would_not_read_back_are_refused(tmp_path: Path, data: Any) -> None:
    """숫자·null은 다시 읽으면 다른 글자가 된다 — 앱은 글로 보낸다."""
    path = tmp_path / "quiz.yaml"

    with pytest.raises(ValueError):
        quiz.write_file(path, data)
    assert not path.exists()


@pytest.mark.parametrize(
    ("text", "kind"),
    [("hook: [닫히지 않음\n", "yaml_syntax"), ("- 목록\n", "root_not_mapping")],
)
def test_a_file_without_an_editable_tree_does_not_open(tmp_path: Path, text: str, kind: str) -> None:
    path = tmp_path / "quiz.yaml"
    path.write_text(text, encoding="utf-8")

    with pytest.raises(ContentFileError) as caught:
        quiz.read_file(path)
    assert [p.kind for p in caught.value.problems] == [kind]


def test_check_file_is_the_load_check(tmp_path: Path) -> None:
    """같은 파일에 `load_content`가 던지는 위반과 `check_file`의 위반이 같다."""
    path = tmp_path / "quiz.yaml"
    path.write_text("hook: ''\ncta: 끝\nquestions:\n  - question: 질문\n", encoding="utf-8")

    with pytest.raises(ContentFileError) as caught:
        quiz.load_content(path, config=config(), video_format="long")
    checked = quiz.check_file(quiz.read_file(path).data, config=config(), video_format="long")

    assert checked == list(caught.value.problems)


def test_check_file_rejects_an_unknown_format() -> None:
    with pytest.raises(ValueError, match="모르는 형식"):
        quiz.check_file({}, config=config(), video_format="wide")


def test_check_file_for_all_uses_the_split_range() -> None:
    problems = quiz.check_file({"questions": []}, config=config(), video_format=quiz_file.ALL)

    [count] = [p for p in problems if p.kind == "question_count"]
    assert count.values["format"] == "all"


# --- api -------------------------------------------------------------------------------------


def call(method: str, **params: Any) -> dict[str, Any]:
    return api.handle({"id": 1, "method": method, "params": {"type": "quiz", **params}})


def test_api_open_edit_save_round_trip(tmp_path: Path) -> None:
    path = tmp_path / "quiz.yaml"
    path.write_bytes(EXAMPLE.read_bytes())

    opened = call("open_file", path=str(path))["result"]
    assert opened["problems"] == []
    assert opened["comments_lost"] is True  # 예시 파일에는 줄 끝 주석이 있다
    data = opened["data"]
    data["questions"][0]["answer"] = "010"

    saved = call("save_file", path=str(path), data=data, base_revision=opened["revision"])["result"]
    assert saved["problems"] == []

    again = call("open_file", path=str(path))["result"]
    assert again["data"]["questions"][0]["answer"] == "010"
    assert again["revision"] == saved["revision"]


def test_api_save_reports_problems_but_saves(tmp_path: Path) -> None:
    path = tmp_path / "new.yaml"

    result = call("save_file", path=str(path), data={"hook": ""})["result"]

    assert path.exists()
    assert {p["kind"] for p in result["problems"]} >= {"empty", "missing"}


def test_api_save_conflict(tmp_path: Path) -> None:
    path = tmp_path / "quiz.yaml"
    path.write_text("hook: 처음\n", encoding="utf-8")
    opened = call("open_file", path=str(path))["result"]
    path.write_text("hook: 바깥\n", encoding="utf-8")

    error = call("save_file", path=str(path), data={"hook": "앱"}, base_revision=opened["revision"])

    assert error["error"]["code"] == "conflict"
    assert path.read_text(encoding="utf-8") == "hook: 바깥\n"


def test_api_open_failure_carries_the_structure(tmp_path: Path) -> None:
    path = tmp_path / "quiz.yaml"
    path.write_text("hook: 가\nquestions: [닫히지 않음\n", encoding="utf-8")

    error = call("open_file", path=str(path))["error"]

    assert error["code"] == "content_file"
    [item] = error["problems"]
    assert item["kind"] == "yaml_syntax"
    assert item["values"]["line"] is not None


def test_api_open_missing_file(tmp_path: Path) -> None:
    error = call("open_file", path=str(tmp_path / "none.yaml"))["error"]

    assert error["code"] == "content_file"
    assert error["problems"][0]["kind"] == "file_missing"


def test_api_check_content_uses_the_format() -> None:
    data = quiz.read_file(EXAMPLE).data

    assert call("check_content", data=data)["result"]["problems"] == []
    long = call("check_content", data=data, format="long")["result"]["problems"]
    assert [p["kind"] for p in long] == ["question_count"]


@pytest.mark.parametrize(
    ("method", "params"),
    [
        ("save_file", {"data": {"hook": 3}}),
        ("save_file", {"data": {}, "base_revision": 3}),
        ("check_content", {"data": {}, "format": "wide"}),
        ("open_file", {}),
    ],
)
def test_api_bad_requests(tmp_path: Path, method: str, params: dict[str, Any]) -> None:
    params = {"path": str(tmp_path / "quiz.yaml"), **params} if method != "open_file" else params
    assert call(method, **params)["error"]["code"] == "bad_request"


def test_lists_are_indented_like_the_example(tmp_path: Path) -> None:
    path = tmp_path / "quiz.yaml"
    quiz.write_file(path, {"questions": [{"question": "질문", "answer": "정답"}]})

    assert path.read_text(encoding="utf-8") == "questions:\n  - question: 질문\n    answer: 정답\n"
