"""한 파일 → 롱폼 1편 + 3~5문제 쇼츠 여러 편 (`--format all`) — 이슈 #154의 완료 조건.

TTS·FFmpeg는 대역이다(`stub_tts`·`stub_ffmpeg`). 진짜 FFmpeg로 이 경로를 밟는 것은
`tests/test_e2e_smoke.py`의 모듈 스코프 실행 하나다.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from conftest import StubFFmpeg, StubLLM

from shorts_maker.config import Config, defaults
from shorts_maker.main import EXIT_CONFIG_ERROR, EXIT_OK, EXIT_RUNTIME_ERROR, main
from shorts_maker.schemas import METADATA_SCHEMA, PROJECT_SCHEMA, SCENES_SCHEMA
from shorts_maker.shorts_types import ContentFileError, get_type
from shorts_maker.types.quiz.quiz_file import SPLIT_RANGE, chunk_sizes
from shorts_maker.video_renderer import CANVASES

pytestmark = pytest.mark.usefixtures("stub_llm", "stub_tts")

METADATA = "metadata:\n  titles: [롱 가, 롱 나, 롱 다]\n  description: 롱폼 설명\n  tags: [롱폼]\n"
SHORTS_METADATA = (
    "shorts_metadata:\n  titles: [쇼 가, 쇼 나, 쇼 다]\n  description: 쇼츠 설명\n"
    "  tags: [쇼츠]\n"
)


def quiz_file(tmp_path: Path, count: int, *, shorts_metadata: bool = False) -> Path:
    items = "".join(
        f"  - question: 질문 {n}번은?\n    answer: 정답 {n}\n    explanation: 해설 {n}\n"
        for n in range(1, count + 1)
    )
    text = "hook: 후킹\ncta: 마무리\nquestions:\n" + items + METADATA
    if shorts_metadata:
        text += SHORTS_METADATA
    path = tmp_path / "quiz.yaml"
    path.write_text(text, encoding="utf-8")
    return path


def config() -> Config:
    return Config(defaults(), source=None)


def run_all(tmp_path: Path, path: Path, *extra: str) -> tuple[int, Path]:
    out = tmp_path / "out"
    code = main(["--quiz-file", str(path), "--format", "all", "--out", str(out), *extra])
    return code, out


def parent_of(out: Path) -> Path:
    (parent,) = [p for p in out.iterdir() if p.is_dir()]
    return parent


def read(run_dir: Path, name: str) -> dict:
    return json.loads((run_dir / name).read_text(encoding="utf-8"))


def output_of(run_dir: Path) -> Path:
    """파일명은 문자열로 적지 않고 `render.output`을 읽는다 (CLAUDE.md)."""
    return run_dir / read(run_dir, PROJECT_SCHEMA.name)["render"]["output"]


def question_ids(run_dir: Path) -> list[int]:
    content = read(run_dir, get_type("quiz").content_artifact)
    return [question["id"] for question in content["questions"]]


# --- 분할 규칙 ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("count", "sizes"),
    [
        (3, [3]),
        (5, [5]),
        (6, [3, 3]),
        (7, [4, 3]),
        (10, [5, 5]),
        (11, [4, 4, 3]),
        (16, [4, 4, 4, 4]),
        (30, [5] * 6),
    ],
)
def test_chunk_sizes_follow_the_decided_rule(count: int, sizes: list[int]) -> None:
    assert chunk_sizes(count) == sizes


def test_every_chunk_is_a_valid_short_across_the_range() -> None:
    """N ≥ 3이면 모든 묶음이 3~5문제다 (이슈 본문)."""
    low, high = SPLIT_RANGE
    for count in range(low, high + 1):
        sizes = chunk_sizes(count)
        assert sum(sizes) == count
        assert all(3 <= size <= 5 for size in sizes), (count, sizes)
        assert sizes == sorted(sizes, reverse=True)


def test_split_keeps_the_file_order_and_ids(tmp_path: Path) -> None:
    split = get_type("quiz").split_content(quiz_file(tmp_path, 11), config=config())

    formats = [part.video_format for part in split.parts]
    assert formats == ["long", "short", "short", "short"]
    ids = [[q["id"] for q in part.authored.content["questions"]] for part in split.parts]
    assert ids == [list(range(1, 12)), [1, 2, 3, 4], [5, 6, 7, 8], [9, 10, 11]]
    assert split.notes == ()


# --- 메타데이터 ---------------------------------------------------------------


def test_split_shorts_use_shorts_metadata_when_present(tmp_path: Path) -> None:
    code, out = run_all(tmp_path, quiz_file(tmp_path, 11, shorts_metadata=True))

    assert code == EXIT_OK
    parent = parent_of(out)
    assert read(parent / "long", METADATA_SCHEMA.name)["titles"][0] == "롱 가"
    for name in ("short-01", "short-02", "short-03"):
        metadata = read(parent / name, METADATA_SCHEMA.name)
        assert metadata["titles"] == ["쇼 가", "쇼 나", "쇼 다"]
        assert metadata["description"] == "쇼츠 설명"


def test_split_shorts_fall_back_to_metadata(tmp_path: Path) -> None:
    code, out = run_all(tmp_path, quiz_file(tmp_path, 11))

    assert code == EXIT_OK
    parent = parent_of(out)
    for name in ("long", "short-01", "short-02", "short-03"):
        assert read(parent / name, METADATA_SCHEMA.name)["titles"][0] == "롱 가"


def test_a_broken_shorts_metadata_is_rejected_even_for_one_video(tmp_path: Path) -> None:
    """한 편만 만들 때 쓰이지 않는 칸이어도 검사한다 — `--format all`에서 처음 드러나지 않게."""
    path = quiz_file(tmp_path, 3, shorts_metadata=True)
    path.write_text(
        path.read_text(encoding="utf-8").replace("[쇼 가, 쇼 나, 쇼 다]", "[쇼 가]"),
        encoding="utf-8",
    )

    with pytest.raises(ContentFileError) as caught:
        get_type("quiz").load_content(path, config=config())

    assert "shorts_metadata titles: 정확히 3개여야 한다" in str(caught.value)


# --- CLI ---------------------------------------------------------------------


def test_eleven_questions_make_the_long_form_and_three_shorts(
    tmp_path: Path, stub_llm: StubLLM, capsys: pytest.CaptureFixture[str]
) -> None:
    code, out = run_all(tmp_path, quiz_file(tmp_path, 11))

    assert code == EXIT_OK
    assert stub_llm.call_count == 0
    parent = parent_of(out)
    assert sorted(p.name for p in parent.iterdir()) == [
        "long", "short-01", "short-02", "short-03",
    ]
    long_output = output_of(parent / "long")
    assert long_output.name == CANVASES["long"].output
    assert long_output.is_file()
    assert read(parent / "long", SCENES_SCHEMA.name)["format"] == "long"
    for name, ids in (
        ("short-01", [1, 2, 3, 4]),
        ("short-02", [5, 6, 7, 8]),
        ("short-03", [9, 10, 11]),
    ):
        run_dir = parent / name
        assert question_ids(run_dir) == ids
        assert read(run_dir, SCENES_SCHEMA.name)["format"] == "short"
        assert output_of(run_dir).name == CANVASES["short"].output
        assert output_of(run_dir).is_file()
    assert "4/4편 완성" in capsys.readouterr().out


def test_the_second_short_counts_its_questions_from_one(
    tmp_path: Path, stub_ffmpeg: StubFFmpeg
) -> None:
    """id 5~8인 묶음이 네 블록으로 페이지에 간다 — 진행 표시 `문제 n / 총 4`의 n은 페이지가 블록
    순서로 센다(`test_v2_scenes.py`의 `test_the_progress_counts_blocks_in_order_not_question_ids`).
    quiz.json의 id는 파일 번호 그대로다 (CLAUDE.md)."""
    code, out = run_all(tmp_path, quiz_file(tmp_path, 11))

    assert code == EXIT_OK
    second = parent_of(out) / "short-02"
    # 렌더마다 페이지 값 하나와 인코딩 명령 하나가 같은 순서로 남는다.
    (position,) = [
        index for index, command in enumerate(stub_ffmpeg.render_commands)
        if Path(command[-1]).parent == second
    ]
    scenes = stub_ffmpeg.payloads[position]["scenes"]
    questions = [scene["question_id"] for scene in scenes if scene["role"] == "question"]
    assert questions == [5, 6, 7, 8]


def test_seven_questions_make_two_shorts_and_warn(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, out = run_all(tmp_path, quiz_file(tmp_path, 7))

    assert code == EXIT_OK
    parent = parent_of(out)
    assert sorted(p.name for p in parent.iterdir()) == ["short-01", "short-02"]
    assert question_ids(parent / "short-01") == [1, 2, 3, 4]
    assert question_ids(parent / "short-02") == [5, 6, 7]
    assert "롱폼(10~30문제)을 만들지 않는다" in capsys.readouterr().err
    # 편마다 run.log에도 남는다 — 콘솔을 놓친 사람이 디렉터리만 보고 답한다.
    assert "롱폼(10~30문제)을 만들지 않는다" in (
        parent / "short-01" / "run.log"
    ).read_text(encoding="utf-8")


@pytest.mark.parametrize("count", [2, 31])
def test_out_of_range_files_are_rejected_before_any_directory(
    tmp_path: Path, count: int, capsys: pytest.CaptureFixture[str]
) -> None:
    code, out = run_all(tmp_path, quiz_file(tmp_path, count))

    assert code == EXIT_CONFIG_ERROR
    assert not out.exists() or list(out.iterdir()) == []
    assert f"3~30문제여야 한다. 받은 값: {count}문제" in capsys.readouterr().err


def test_one_failed_short_does_not_stop_the_others_and_resume_finishes_it(
    tmp_path: Path,
    stub_ffmpeg: StubFFmpeg,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """두 번째 렌더(short-01)만 실패시킨다. 최종 렌더만 `Popen`을 쓴다 (conftest)."""
    renders = 0
    real_popen = stub_ffmpeg.popen

    def flaky(command: list[str], **kwargs: object):
        nonlocal renders
        renders += 1
        stub_ffmpeg.render_returncode = 1 if renders == 2 else 0
        return real_popen(command, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", flaky)

    code, out = run_all(tmp_path, quiz_file(tmp_path, 11))

    assert code == EXIT_RUNTIME_ERROR
    parent = parent_of(out)
    failed = parent / "short-01"
    assert not output_of(failed).exists()
    for name in ("long", "short-02", "short-03"):
        assert output_of(parent / name).is_file()
    summary = capsys.readouterr().out
    assert "3/4편 완성" in summary
    assert f"--resume {failed}" in summary

    stub_ffmpeg.render_returncode = 0
    monkeypatch.setattr(subprocess, "Popen", real_popen)
    assert main(["--resume", str(failed)]) == EXIT_OK
    assert output_of(failed).is_file()


def test_format_all_is_refused_on_the_llm_paths(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "out"

    code = main(["--topic", "상식", "--format", "all", "--out", str(out)])

    assert code == EXIT_CONFIG_ERROR
    assert not out.exists()
    assert "--format all은 --quiz-file과 함께 쓴다" in capsys.readouterr().err


def test_format_all_is_refused_with_resume(tmp_path: Path) -> None:
    assert main(["--resume", str(tmp_path), "--format", "all"]) == EXIT_CONFIG_ERROR
