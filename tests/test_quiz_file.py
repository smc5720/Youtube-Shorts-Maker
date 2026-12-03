"""완성된 문제 파일 입력 — 이슈 #144의 완료 조건.

**모든 CLI 테스트가 `stub_llm`을 쓰고, 그 호출 수가 0인지를 본다.** 이 경로의 약속이 "LLM을
부르지 않는다"이므로 픽스처는 실제 claude CLI로 나가는 것을 막는 방어선이면서 측정 도구다.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from conftest import StubLLM

from shorts_maker.config import Config, defaults
from shorts_maker.main import EXIT_CONFIG_ERROR, main
from shorts_maker.schemas import METADATA_SCHEMA, PROJECT_SCHEMA, SCENES_SCHEMA, load_metadata
from shorts_maker.shorts_types import (
    DEFAULT_TYPE,
    ContentFileError,
    ShortsType,
    get_type,
)
from shorts_maker.types.quiz.quiz_file import QUESTION_RANGES
from shorts_maker.video_renderer import CANVASES

REPO_ROOT = Path(__file__).resolve().parent.parent
EXAMPLE = REPO_ROOT / "examples" / "quiz.yaml"

pytestmark = pytest.mark.usefixtures("stub_llm", "stub_tts")

VALID = """\
hook: 상식 고수만 다 맞히는 퀴즈
cta: 몇 개 맞혔는지 댓글로!
questions:
  - question: 태양계에서 가장 큰 행성은?
    answer: 목성
    explanation: 지름이 지구의 약 11배다
  - question: 훈민정음을 반포한 해는?
    answer: 1446
    explanation: 세종 28년에 반포했다
  - question: 가장 작은 두 자리 수를 0으로 채워 쓰면?
    answer: 010
    explanation: 앞자리를 0으로 채웠다
metadata:
  titles: [제목 하나, 제목 둘, 제목 셋]
  description: 설명
  tags: [상식, 퀴즈]
"""


def quiz_type() -> ShortsType:
    return get_type(DEFAULT_TYPE)


def config() -> Config:
    return Config(defaults(), source=None)


def write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "quiz.yaml"
    path.write_text(text, encoding="utf-8")
    return path


def load(tmp_path: Path, text: str):
    return quiz_type().load_content(write(tmp_path, text), config=config())


def errors_for(tmp_path: Path, text: str) -> str:
    with pytest.raises(ContentFileError) as caught:
        load(tmp_path, text)
    return str(caught.value)


def with_questions(count: int) -> str:
    """문제 `count`개짜리 파일. 질문은 서로 다르게 적는다 — 같은 문장이면 TTS 캐시가 한
    세그먼트를 돌려 써서 실제 실행과 모양이 달라진다."""
    items = "".join(
        f"  - question: 질문 {n}번은?\n    answer: 정답 {n}\n    explanation: 해설 {n}\n"
        for n in range(1, count + 1)
    )
    return (
        "hook: 후킹\ncta: 마무리\nquestions:\n"
        + items
        + "metadata:\n  titles: [가, 나, 다]\n  description: 설명\n  tags: [태그]\n"
    )


def output_of(run_dir: Path) -> Path:
    """최종 mp4. 파일명은 문자열로 적지 않고 `render.output`을 읽는다 (CLAUDE.md)."""
    project = json.loads((run_dir / PROJECT_SCHEMA.name).read_text(encoding="utf-8"))
    return run_dir / project["render"]["output"]


def scenes_of(run_dir: Path) -> dict:
    return json.loads((run_dir / SCENES_SCHEMA.name).read_text(encoding="utf-8"))


def run_dirs(output_root: Path) -> list[Path]:
    if not output_root.exists():
        return []
    return sorted(p for p in output_root.iterdir() if p.is_dir())


# --- 형식 ---------------------------------------------------------------


def test_the_example_file_in_the_repo_loads() -> None:
    authored = quiz_type().load_content(EXAMPLE, config=config())

    assert len(authored.content["questions"]) == 3
    assert authored.metadata["source"] is None


def test_values_are_kept_as_written(tmp_path: Path) -> None:
    """기본 YAML 로더는 `1446`을 정수로, `010`을 8로 바꾼다 — 화면의 정답이 달라진다."""
    questions = load(tmp_path, VALID).content["questions"]

    assert questions[1]["answer"] == "1446"
    assert questions[2]["answer"] == "010"


def test_code_owned_fields_are_filled(tmp_path: Path) -> None:
    content = load(tmp_path, VALID).content

    assert [q["id"] for q in content["questions"]] == [1, 2, 3]
    assert all(q["verify"] == {"status": "authored"} for q in content["questions"])
    assert all(q["difficulty"] == "medium" for q in content["questions"])
    assert all(
        q["countdown_sec"] == defaults()["quiz"]["countdown_sec"]
        for q in content["questions"]
    )


def test_order_is_the_file_order_not_difficulty(tmp_path: Path) -> None:
    text = VALID.replace(
        "    explanation: 지름이 지구의 약 11배다\n",
        "    explanation: 지름이 지구의 약 11배다\n    difficulty: hard\n",
    ).replace(
        "    explanation: 앞자리를 0으로 채웠다\n",
        "    explanation: 앞자리를 0으로 채웠다\n    difficulty: easy\n",
    )

    questions = load(tmp_path, text).content["questions"]

    assert [q["difficulty"] for q in questions] == ["hard", "medium", "easy"]
    assert questions[0]["question"] == "태양계에서 가장 큰 행성은?"


def test_optional_countdown_is_read_as_an_integer(tmp_path: Path) -> None:
    text = VALID.replace(
        "    explanation: 세종 28년에 반포했다\n",
        "    explanation: 세종 28년에 반포했다\n    countdown_sec: 4\n",
    )

    assert load(tmp_path, text).content["questions"][1]["countdown_sec"] == 4


def test_metadata_passes_the_metadata_schema(tmp_path: Path) -> None:
    metadata = load(tmp_path, VALID).metadata

    METADATA_SCHEMA.validate(metadata)
    assert metadata["titles"] == ["제목 하나", "제목 둘", "제목 셋"]


# --- 거부: 위치를 말한다 --------------------------------------------------


@pytest.mark.parametrize(
    ("old", "new", "expected"),
    [
        ("    answer: 목성\n", "", "문제 1 answer: 필수 칸이 없다"),
        ("    answer: 목성\n", "    anwser: 목성\n", "문제 1: 알 수 없는 칸 'anwser'"),
        ("    answer: 목성\n", "    answer: 목성\n    difficulty: 쉬움\n", "문제 1 difficulty"),
        ("    answer: 목성\n", "    answer: 목성\n    countdown_sec: 2.5\n", "문제 1 countdown_sec"),
        ("    answer: 목성\n", "    answer: 목성\n    countdown_sec: 0\n", "문제 1 countdown_sec"),
        ("    answer: 목성\n", "    answer: ''\n", "문제 1 answer: 비어 있다"),
        ("    answer: 목성\n", "    answer:\n      - 목성\n", "문제 1 answer: 한 줄 글"),
        ("    answer: 목성\n", "    answer: " + "가" * 21 + "\n", "quiz.answer_max_len"),
        ("    answer: 목성\n", "    answer: 목성\n    verify: verified\n", "알 수 없는 칸 'verify'"),
        ("hook: 상식 고수만 다 맞히는 퀴즈\n", "", "hook: 필수 칸이 없다"),
        ("  titles: [제목 하나, 제목 둘, 제목 셋]\n", "  titles: [제목 하나, 제목 둘]\n", "정확히 3개"),
        ("  tags: [상식, 퀴즈]\n", "  tags: []\n", "metadata tags: 1~10개"),
        ("  description: 설명\n", "", "metadata description: 필수 칸이 없다"),
    ],
)
def test_violations_name_the_question_and_field(
    tmp_path: Path, old: str, new: str, expected: str
) -> None:
    assert old in VALID
    assert expected in errors_for(tmp_path, VALID.replace(old, new))



WRAPS_TO_FOUR_LINES = "다음 중 대한민국에서 가장 높은 산으로 해발 1,947미터인 산의 이름은?"
"""41자 — 글자 수 상한(45) 안이지만 어절 단위 줄바꿈으로 질문 T2(15자/줄)에서 4줄이 된다 (#158)."""


@pytest.mark.parametrize("video_format", ["short", "long"])
def test_question_that_wraps_past_the_line_limit_is_rejected(
    tmp_path: Path, video_format: str
) -> None:
    """글자 수 상한 안이어도 세로 화면에서 줄 수를 넘으면 거부한다 (#158). 롱폼 하나만 만들 때도
    세로를 본다 — 같은 파일이 `--format all`에서 쇼츠를 만든다."""
    text = VALID.replace("태양계에서 가장 큰 행성은?", WRAPS_TO_FOUR_LINES)
    if video_format == "long":
        text = with_questions(10).replace("질문 1번은?", WRAPS_TO_FOUR_LINES, 1)
        assert WRAPS_TO_FOUR_LINES in text

    with pytest.raises(ContentFileError) as caught:
        quiz_type().load_content(
            write(tmp_path, text), config=config(), video_format=video_format
        )

    message = str(caught.value)
    assert "문제 1 question: 세로 쇼츠 화면에서 4줄이 된다" in message
    assert "3줄까지" in message


def test_line_check_skips_a_field_that_already_broke_the_length_cap(tmp_path: Path) -> None:
    """한 칸에 원인을 하나만 말한다 — 글자 수를 줄이면 줄 수도 다시 맞춰 볼 일이다."""
    too_long = " ".join(["가나다라마바사아"] * 6)  # 53자, 어절 8자
    message = errors_for(tmp_path, VALID.replace("태양계에서 가장 큰 행성은?", too_long))

    assert "quiz.question_max_len" in message
    assert "화면에서" not in message

def test_missing_metadata_is_rejected(tmp_path: Path) -> None:
    """빠진 메타데이터를 LLM으로 채우지 않는다 — 그러면 이 경로의 "LLM 0회"가 깨진다."""
    text = VALID[: VALID.index("metadata:")]

    assert "metadata: 필수 칸이 없다" in errors_for(tmp_path, text)


@pytest.mark.parametrize("count", [2, 6])
def test_question_count_outside_the_shorts_range_is_rejected(
    tmp_path: Path, count: int
) -> None:
    item = "  - question: 질문\n    answer: 정답\n    explanation: 해설\n"
    text = (
        "hook: 후킹\ncta: 마무리\nquestions:\n"
        + item * count
        + "metadata:\n  titles: [가, 나, 다]\n  description: 설명\n  tags: [태그]\n"
    )

    assert f"받은 값: {count}문제" in errors_for(tmp_path, text)


def test_question_ranges_are_the_decided_values() -> None:
    """2026-12-03 결정 (#145): 쇼츠 3~5, 롱폼 10~30."""
    assert QUESTION_RANGES == {"short": (3, 5), "long": (10, 30)}


@pytest.mark.parametrize("count", [9, 31])
def test_question_count_outside_the_long_range_is_rejected(
    tmp_path: Path, count: int
) -> None:
    path = write(tmp_path, with_questions(count))

    with pytest.raises(ContentFileError) as caught:
        quiz_type().load_content(path, config=config(), video_format="long")

    assert f"롱폼(long)는 10~30문제여야 한다. 받은 값: {count}문제" in str(caught.value)


@pytest.mark.parametrize("count", [10, 30])
def test_question_count_inside_the_long_range_loads(tmp_path: Path, count: int) -> None:
    path = write(tmp_path, with_questions(count))

    authored = quiz_type().load_content(path, config=config(), video_format="long")

    assert [q["id"] for q in authored.content["questions"]] == list(range(1, count + 1))


def test_a_long_file_is_not_a_short(tmp_path: Path) -> None:
    """형식을 주지 않으면 쇼츠 범위다 — 10문제 파일을 받아 주면 세로 화면에 10문제가 들어간다."""
    assert "받은 값: 10문제" in errors_for(tmp_path, with_questions(10))


def test_all_violations_are_reported_at_once(tmp_path: Path) -> None:
    text = VALID.replace("    answer: 목성\n", "").replace("  description: 설명\n", "")

    message = errors_for(tmp_path, text)

    assert "문제 1 answer" in message
    assert "metadata description" in message


def test_yaml_syntax_error_names_the_line(tmp_path: Path) -> None:
    text = VALID.replace("    answer: 목성\n", "    answer: [목성\n")

    assert "번째 줄" in errors_for(tmp_path, text)


def test_missing_file_is_a_content_file_error(tmp_path: Path) -> None:
    with pytest.raises(ContentFileError, match="파일이 없다"):
        quiz_type().load_content(tmp_path / "none.yaml", config=config())


# --- CLI ---------------------------------------------------------------


def test_cli_makes_the_short_without_calling_the_llm(
    tmp_path: Path, stub_llm: StubLLM
) -> None:
    out = tmp_path / "out"

    exit_code = main(["--quiz-file", str(EXAMPLE), "--out", str(out)])

    assert exit_code == 0
    assert stub_llm.call_count == 0
    (run_dir,) = run_dirs(out)
    assert output_of(run_dir).is_file()
    content = json.loads(
        (run_dir / quiz_type().content_artifact).read_text(encoding="utf-8")
    )
    assert content["questions"][1]["answer"] == "1446년"
    metadata = load_metadata(run_dir / METADATA_SCHEMA.name)
    assert metadata["titles"][1] == "이거 다 알면 상식왕"
    # 원문 입력이 아니다. `source.json`은 원문을 기록하는 파일이다.
    assert not (run_dir / "source.json").exists()


def test_cli_rejects_a_broken_file_before_the_run_dir(
    tmp_path: Path, stub_llm: StubLLM, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "out"
    path = write(tmp_path, VALID.replace("    answer: 목성\n", ""))

    exit_code = main(["--quiz-file", str(path), "--out", str(out)])

    assert exit_code == EXIT_CONFIG_ERROR
    assert run_dirs(out) == []
    assert "문제 1 answer: 필수 칸이 없다" in capsys.readouterr().err
    assert stub_llm.call_count == 0


def test_authored_questions_do_not_trip_fail_on_flagged(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """사람이 쓴 문제는 검증되지 않았다는 이유로 flagged가 되지 않는다."""
    out = tmp_path / "out"

    exit_code = main(["--quiz-file", str(EXAMPLE), "--out", str(out), "--fail-on-flagged"])

    assert exit_code == 0
    assert "검수 필요" not in capsys.readouterr().err
    (run_dir,) = run_dirs(out)
    content = json.loads(
        (run_dir / quiz_type().content_artifact).read_text(encoding="utf-8")
    )
    assert {q["verify"]["status"] for q in content["questions"]} == {"authored"}


def test_cli_without_format_makes_the_vertical_short(tmp_path: Path) -> None:
    out = tmp_path / "out"

    assert main(["--quiz-file", str(EXAMPLE), "--out", str(out)]) == 0

    (run_dir,) = run_dirs(out)
    assert scenes_of(run_dir)["format"] == "short"
    assert output_of(run_dir).name == CANVASES["short"].output


@pytest.mark.parametrize("count", [10, 30])
def test_cli_format_long_makes_the_long_form(
    tmp_path: Path, stub_llm: StubLLM, count: int
) -> None:
    out = tmp_path / "out"
    path = write(tmp_path, with_questions(count))

    exit_code = main(["--quiz-file", str(path), "--format", "long", "--out", str(out)])

    assert exit_code == 0
    assert stub_llm.call_count == 0
    (run_dir,) = run_dirs(out)
    scenes = scenes_of(run_dir)
    assert scenes["format"] == "long"
    # hook → (question · countdown · answer)×N → cta. 쇼츠와 같은 구성이다.
    assert len(scenes["scenes"]) == 3 * count + 2
    output = output_of(run_dir)
    assert output.name == CANVASES["long"].output
    assert output.is_file()


@pytest.mark.parametrize("count", [9, 31])
def test_cli_format_long_rejects_the_count_before_the_run_dir(
    tmp_path: Path, count: int, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "out"
    path = write(tmp_path, with_questions(count))

    exit_code = main(["--quiz-file", str(path), "--format", "long", "--out", str(out)])

    assert exit_code == EXIT_CONFIG_ERROR
    assert run_dirs(out) == []
    assert f"받은 값: {count}문제" in capsys.readouterr().err


@pytest.mark.parametrize("count", [2, 6])
def test_cli_short_range_is_unchanged(
    tmp_path: Path, count: int, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "out"
    path = write(tmp_path, with_questions(count))

    assert main(["--quiz-file", str(path), "--out", str(out)]) == EXIT_CONFIG_ERROR
    assert run_dirs(out) == []
    assert "쇼츠(short)는 3~5문제" in capsys.readouterr().err


@pytest.mark.parametrize(
    "source",
    [["--topic", "주제"], ["--text-file", "원문.txt"], ["--url", "https://example.com"]],
)
def test_cli_format_long_is_refused_on_the_llm_paths(
    tmp_path: Path, stub_llm: StubLLM, source: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "out"

    exit_code = main([*source, "--format", "long", "--out", str(out)])

    assert exit_code == EXIT_CONFIG_ERROR
    assert run_dirs(out) == []
    assert stub_llm.call_count == 0
    assert "--quiz-file과 함께 쓴다" in capsys.readouterr().err


def test_cli_format_is_refused_with_resume(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """형식은 그 run의 `scenes.json`이 든다. 이어 돌리기에서 바꾼다고 믿게 하지 않는다."""
    exit_code = main(["--resume", str(tmp_path), "--format", "long"])

    assert exit_code == EXIT_CONFIG_ERROR
    assert "--format" in capsys.readouterr().err


def test_quiz_file_is_exclusive_with_other_inputs(tmp_path: Path) -> None:
    with pytest.raises(SystemExit) as caught:
        main(["--quiz-file", str(EXAMPLE), "--topic", "주제", "--out", str(tmp_path)])

    assert caught.value.code == 2


def test_a_type_without_a_loader_refuses_the_file(tmp_path: Path) -> None:
    bare = ShortsType(
        name="bare",
        content_schema=quiz_type().content_schema,
        generator=quiz_type().generator,
        scene_template=quiz_type().scene_template,
    )

    with pytest.raises(ContentFileError, match="받지 않는다"):
        bare.load_content(EXAMPLE, config=config())
