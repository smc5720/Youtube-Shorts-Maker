"""보기 선택형 — 이슈 #166의 완료 조건.

- 거부 규칙(섞임·정답 불일치·중복·개수·길이·줄 수)마다 테스트가 하나씩 있다
- 장면 템플릿이 보기와 정답 위치를 `scenes.json`으로 옮긴다 — 렌더러는 `quiz.json`을 열지 않는다
- 보기는 낭독·자막에 들어가지 않는다
- 보기를 그리는 것(띠·정답 강조·작은 링)은 v2 장면이 맡고 `test_v2_scenes.py`가 본다 (#177에서
  D1 그리기 테스트를 지웠다)
- `--format all` 분할, `--resume`이 보기를 잃지 않는다
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from conftest import StubFFmpeg, StubTTS

from shorts_maker import text_fit
from shorts_maker.config import Config, defaults
from shorts_maker.main import EXIT_CONFIG_ERROR, EXIT_OK, main
from shorts_maker.schemas import SCENES_SCHEMA, SchemaError
from shorts_maker.schemas.quiz import validate_quiz
from shorts_maker.schemas.scenes import validate_scenes
from shorts_maker.shorts_types import ContentFileError, get_type
from shorts_maker.types.quiz import scene_template

pytestmark = pytest.mark.usefixtures("stub_llm", "stub_tts")

REPO_ROOT = Path(__file__).resolve().parent.parent
EXAMPLE = REPO_ROOT / "examples" / "quiz-choices.yaml"

METADATA = "metadata:\n  titles: [가, 나, 다]\n  description: 설명\n  tags: [퀴즈]\n"


def question(n: int, *, choices: list[str] | None = None, answer: str | None = None) -> str:
    choices = [f"보기 {n}-{k}" for k in range(1, 5)] if choices is None else choices
    answer = choices[0] if answer is None else answer
    text = f"  - question: 질문 {n}번은?\n    answer: {answer}\n    explanation: 해설 {n}\n"
    if choices:
        text += "    choices:\n" + "".join(f"      - {choice}\n" for choice in choices)
    return text


def quiz_text(*questions: str) -> str:
    return "hook: 후킹\ncta: 마무리\nquestions:\n" + "".join(questions) + METADATA


def config(**quiz: Any) -> Config:
    data = defaults()
    data["quiz"].update(quiz)
    return Config(data, source=None)


def load(tmp_path: Path, text: str, *, cfg: Config | None = None):
    path = tmp_path / "quiz.yaml"
    path.write_text(text, encoding="utf-8")
    return get_type("quiz").load_content(path, config=cfg or config())


def errors_for(tmp_path: Path, text: str, *, cfg: Config | None = None) -> str:
    with pytest.raises(ContentFileError) as caught:
        load(tmp_path, text, cfg=cfg)
    return str(caught.value)


# --- 문제 파일 ---------------------------------------------------------------


def test_the_example_file_in_the_repo_loads() -> None:
    authored = get_type("quiz").load_content(EXAMPLE, config=config())
    assert all("choices" in q for q in authored.content["questions"])


def test_choices_are_kept_as_written(tmp_path: Path) -> None:
    authored = load(tmp_path, quiz_text(
        question(1, choices=["1443년", "1446년", "010"], answer="1446년"),
        question(2, choices=["예", "no"], answer="no"),
        question(3),
    ))
    first, second, _ = authored.content["questions"]
    assert first["choices"] == ["1443년", "1446년", "010"]
    assert second["choices"] == ["예", "no"]
    assert second["answer"] == "no"


def test_a_file_without_choices_has_no_choices_field(tmp_path: Path) -> None:
    authored = load(tmp_path, quiz_text(*(question(n, choices=[], answer="정답") for n in (1, 2, 3))))
    assert all("choices" not in q for q in authored.content["questions"])


def test_mixing_choice_and_open_questions_is_rejected(tmp_path: Path) -> None:
    message = errors_for(tmp_path, quiz_text(
        question(1), question(2, choices=[], answer="정답"), question(3),
    ))
    assert "모든 문제에 있거나 모두 없어야 한다" in message
    assert "보기가 없는 문제: 2" in message


def test_an_answer_that_is_not_a_choice_is_rejected(tmp_path: Path) -> None:
    message = errors_for(tmp_path, quiz_text(
        question(1, choices=["목성", "토성"], answer="목성 "),  # 앞뒤 공백은 정리된다
        question(2, choices=["목성", "토성"], answer="화성"),
        question(3),
    ))
    assert "문제 2 answer: 보기(choices) 중 하나와 글자 그대로 같아야 한다" in message
    assert "문제 1 answer" not in message


def test_duplicate_choices_are_rejected(tmp_path: Path) -> None:
    message = errors_for(tmp_path, quiz_text(
        question(1, choices=["목성", "목성", "토성"]), question(2), question(3),
    ))
    assert "문제 1 choices: 같은 보기가 두 번 있다" in message


@pytest.mark.parametrize("count", [1, 5])
def test_choice_count_outside_two_to_four_is_rejected(tmp_path: Path, count: int) -> None:
    choices = [f"보기{k}" for k in range(count)]
    message = errors_for(tmp_path, quiz_text(
        question(1, choices=choices), question(2), question(3),
    ))
    assert f"문제 1 choices: 2~4개여야 한다. 받은 값: {count}개" in message


def test_a_choice_over_the_length_cap_is_rejected(tmp_path: Path) -> None:
    long_choice = "가" * 15
    message = errors_for(tmp_path, quiz_text(
        question(1, choices=[long_choice, "짧은 보기"]), question(2), question(3),
    ))
    assert "14자 이하여야 한다 (quiz.choice_max_len)" in message


def test_a_choice_that_takes_two_lines_is_rejected(tmp_path: Path) -> None:
    """상한을 올려도 화면 한 줄은 v2 추정식이 지킨다 (#158과 같은 검사, #177부터 `text_fit`)."""
    two_lines = "가" * 9 + " " + "가" * 9  # 세로 보기 칸(42px)에서 두 줄
    message = errors_for(
        tmp_path,
        quiz_text(question(1, choices=[two_lines, "짧은 보기"]), question(2), question(3)),
        cfg=config(choice_max_len=20),
    )
    assert "문제 1 choices 1번째: 세로 쇼츠 화면에서 2줄이 된다" in message


@pytest.mark.parametrize("choice", ["가" * 14, "W" * 14, "가나다 라마바 사아자 차카"])
def test_a_choice_at_the_cap_stays_on_one_line(choice: str) -> None:
    """`choice_max_len` 14는 v2 보기 칸에서 한 줄이다 — D1(라벨 포함 17자/줄)에서 이어 온 값이고
    v2 칸은 한글 17자까지 들어가 여유가 남는다. 폭이 넓은 라틴(`W`)도 넘치지 않는다 (#177)."""
    assert text_fit.line_overflow("choice", choice) is None


# --- quiz.json · scenes.json -------------------------------------------------


def quiz_with(choices: list[str] | None, answer: str = "목성") -> dict[str, Any]:
    entry: dict[str, Any] = {
        "id": 1, "question": "질문", "answer": answer, "explanation": "해설",
        "difficulty": "easy", "countdown_sec": 3, "verify": {"status": "authored"},
    }
    if choices is not None:
        entry["choices"] = choices
    return {"schema_version": 1, "type": "quiz", "category": "general_knowledge",
            "language": "ko", "hook": "후킹", "cta": "마무리", "questions": [entry]}


def test_the_quiz_schema_holds_the_answer_to_its_choices() -> None:
    validate_quiz(quiz_with(["토성", "목성"]))
    with pytest.raises(SchemaError, match="보기 중 하나와"):
        validate_quiz(quiz_with(["토성", "화성"]))


def test_the_template_carries_choices_and_the_answer_position() -> None:
    scenes = scene_template.build(quiz_with(["토성", "목성", "화성"]), config=config())
    block = [scene for scene in scenes["scenes"] if scene.get("question_id") == 1]
    assert [scene["role"] for scene in block] == ["question", "countdown", "answer"]
    assert all(scene["choices"] == ["토성", "목성", "화성"] for scene in block)
    assert [scene.get("correct_choice") for scene in block] == [None, None, 1]


def test_the_template_leaves_open_questions_unchanged() -> None:
    scenes = scene_template.build(quiz_with(None), config=config())
    assert not any("choices" in scene or "correct_choice" in scene for scene in scenes["scenes"])


def test_a_correct_choice_out_of_range_is_rejected() -> None:
    data = {"schema_version": 1, "type": "quiz", "scenes": [
        {"role": "answer", "text": "목성", "narrate": True, "target_duration": 3.0,
         "choices": ["목성", "토성"], "correct_choice": 2},
    ]}
    with pytest.raises(SchemaError, match="범위를 벗어났다"):
        validate_scenes(data)


def test_a_correct_choice_without_choices_is_rejected() -> None:
    data = {"schema_version": 1, "type": "quiz", "scenes": [
        {"role": "answer", "text": "목성", "narrate": True, "target_duration": 3.0,
         "correct_choice": 0},
    ]}
    with pytest.raises(SchemaError, match="choices가 있는 장면에만"):
        validate_scenes(data)


# --- 파이프라인 --------------------------------------------------------------


def write_file(tmp_path: Path, count: int) -> Path:
    path = tmp_path / "quiz.yaml"
    path.write_text(quiz_text(*(question(n) for n in range(1, count + 1))), encoding="utf-8")
    return path


def read(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def test_choices_are_neither_narrated_nor_captioned(
    tmp_path: Path, stub_tts: StubTTS, stub_ffmpeg: StubFFmpeg
) -> None:
    out = tmp_path / "out"
    assert main(["--quiz-file", str(write_file(tmp_path, 3)), "--out", str(out)]) == EXIT_OK
    (run_dir,) = list(out.iterdir())

    # 정답(`보기 n-1`)은 정답 장면이 원래대로 낭독한다. 나머지 보기는 어디에도 없다.
    others = [f"보기 {n}-{k}" for n in (1, 2, 3) for k in (2, 3, 4)]
    captions = (run_dir / "captions.srt").read_text(encoding="utf-8")
    assert not [text for text in stub_tts.calls if any(o in text for o in others)]
    assert not [o for o in others if o in captions]
    scenes = read(run_dir / SCENES_SCHEMA.name)["scenes"]
    assert sum("choices" in scene for scene in scenes) == 9


def test_split_parts_keep_their_choices(
    tmp_path: Path, stub_ffmpeg: StubFFmpeg
) -> None:
    out = tmp_path / "out"
    code = main(["--quiz-file", str(write_file(tmp_path, 10)), "--format", "all",
                 "--out", str(out)])
    assert code == EXIT_OK
    (parent,) = list(out.iterdir())
    for part in ("long", "short-01", "short-02"):
        quiz = read(parent / part / "quiz.json")
        for entry in quiz["questions"]:
            assert entry["choices"] == [f"보기 {entry['id']}-{k}" for k in range(1, 5)]


def test_resume_keeps_the_choices(
    tmp_path: Path, stub_ffmpeg: StubFFmpeg
) -> None:
    stub_ffmpeg.render_returncode = 1
    out = tmp_path / "out"
    assert main(["--quiz-file", str(write_file(tmp_path, 3)), "--out", str(out)]) != EXIT_OK
    stub_ffmpeg.render_returncode = 0
    (run_dir,) = list(out.iterdir())

    assert main(["--resume", str(run_dir)]) == EXIT_OK
    drawn = [scene.get("choices") for scene in stub_ffmpeg.payloads[-1]["scenes"]]
    assert ["보기 1-1", "보기 1-2", "보기 1-3", "보기 1-4"] in drawn


def test_a_mixed_file_is_refused_before_the_run_dir(tmp_path: Path) -> None:
    path = tmp_path / "quiz.yaml"
    path.write_text(quiz_text(question(1), question(2, choices=[], answer="정답"), question(3)),
                    encoding="utf-8")
    out = tmp_path / "out"
    assert main(["--quiz-file", str(path), "--out", str(out)]) == EXIT_CONFIG_ERROR
    assert not out.exists()
