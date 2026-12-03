"""CLI 장면별 정지 프레임 (`--frames`) — 이슈 #163의 완료 조건.

run 디렉터리는 CLI가 대역(`stub_tts`·`stub_ffmpeg`)으로 만들고, **프레임은 진짜 FFmpeg로
뽑는다** — PNG의 크기가 그 형식의 캔버스인지가 완료 조건이라 대역으로는 확인할 수 없다.
대역을 걷어 내는 것은 `monkeypatch.undo()`다: 가짜 오디오는 프리뷰가 읽지 않는다(오디오
체인이 처음부터 없다, `build_preview_command`).
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

from conftest import StubFFmpeg

from shorts_maker import frames
from shorts_maker.frames import FRAMES_DIR, FramesError
from shorts_maker.main import EXIT_CONFIG_ERROR, EXIT_OK, main
from shorts_maker.schemas import PROJECT_SCHEMA, SCENES_SCHEMA
from shorts_maker.video_renderer import CANVASES

pytestmark = pytest.mark.usefixtures("stub_llm", "stub_tts")

needs_ffmpeg = pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="FFmpeg가 없다",
)

METADATA = "metadata:\n  titles: [가, 나, 다]\n  description: 설명\n  tags: [퀴즈]\n"


def quiz_file(tmp_path: Path, count: int) -> Path:
    items = "".join(
        f"  - question: 질문 {n}번은?\n    answer: 정답 {n}\n    explanation: 해설 {n}\n"
        for n in range(1, count + 1)
    )
    path = tmp_path / "quiz.yaml"
    path.write_text("hook: 후킹\ncta: 마무리\nquestions:\n" + items + METADATA, encoding="utf-8")
    return path


def make_run(tmp_path: Path, count: int, video_format: str) -> Path:
    out = tmp_path / "out"
    code = main(
        ["--quiz-file", str(quiz_file(tmp_path, count)), "--format", video_format,
         "--out", str(out)]
    )
    assert code == EXIT_OK
    (run_dir,) = [path for path in out.iterdir() if path.is_dir()]
    return run_dir


def scene_count(run_dir: Path) -> int:
    data = json.loads((run_dir / SCENES_SCHEMA.name).read_text(encoding="utf-8"))
    return len(data["scenes"])


def size_of(path: Path) -> tuple[int, int]:
    completed = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "stream=codec_name,width,height",
         "-of", "json", str(path)],
        capture_output=True, text=True, check=True,
    )
    stream: dict[str, Any] = json.loads(completed.stdout)["streams"][0]
    assert stream["codec_name"] == "png"
    return stream["width"], stream["height"]


@needs_ffmpeg
@pytest.mark.parametrize(("video_format", "count"), [("short", 3), ("long", 10)])
def test_every_scene_gets_a_png_at_the_canvas_of_its_format(
    tmp_path: Path,
    stub_ffmpeg: StubFFmpeg,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    video_format: str,
    count: int,
) -> None:
    run_dir = make_run(tmp_path, count, video_format)
    monkeypatch.undo()  # 여기부터 진짜 FFmpeg다.
    capsys.readouterr()

    assert main(["--frames", str(run_dir)]) == EXIT_OK

    pngs = sorted((run_dir / FRAMES_DIR).glob("*.png"))
    assert [path.name for path in pngs] == [
        f"scene-{index:03d}.png" for index in range(scene_count(run_dir))
    ]
    canvas = CANVASES[video_format]
    for path in pngs:
        assert size_of(path) == (canvas.width, canvas.height)
    # 콘솔이 경로를 말한다 — Claude Code가 그 경로를 읽는다.
    assert str(pngs[-1]) in capsys.readouterr().out


def test_one_ffmpeg_process_makes_every_frame(
    tmp_path: Path, stub_ffmpeg: StubFFmpeg, monkeypatch: pytest.MonkeyPatch
) -> None:
    """기존 프리뷰와 같은 비용 구조 — 장면 수와 무관하게 프로세스 하나다."""
    run_dir = make_run(tmp_path, 3, "short")
    calls: list[list[str]] = []

    def fake_run(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        calls.append(command)
        out_dir = Path(command[-1]).parent
        for position in range(1, int(command[command.index("-frames:v") + 1]) + 1):
            (out_dir / f"seq-{position:03d}.png").write_bytes(b"png")
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(subprocess, "run", fake_run)

    produced = frames.extract(run_dir)

    assert len(calls) == 1
    assert len(produced) == scene_count(run_dir)


def test_old_frames_of_removed_scenes_do_not_survive(
    tmp_path: Path, stub_ffmpeg: StubFFmpeg, monkeypatch: pytest.MonkeyPatch
) -> None:
    run_dir = make_run(tmp_path, 3, "short")
    stale = run_dir / FRAMES_DIR / "scene-099.png"
    stale.parent.mkdir()
    stale.write_bytes(b"old")

    def fake_run(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        out_dir = Path(command[-1]).parent
        for position in range(1, int(command[command.index("-frames:v") + 1]) + 1):
            (out_dir / f"seq-{position:03d}.png").write_bytes(b"png")
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(subprocess, "run", fake_run)
    frames.extract(run_dir)

    assert not stale.exists()


def test_a_failed_extraction_keeps_the_previous_frames(
    tmp_path: Path, stub_ffmpeg: StubFFmpeg, monkeypatch: pytest.MonkeyPatch
) -> None:
    run_dir = make_run(tmp_path, 3, "short")
    old = run_dir / FRAMES_DIR / "scene-000.png"
    old.parent.mkdir()
    old.write_bytes(b"old")
    monkeypatch.setattr(
        subprocess, "run",
        lambda command, **kwargs: subprocess.CompletedProcess(command, 1, "", "실패"),
    )

    assert main(["--frames", str(run_dir)]) != EXIT_OK

    assert old.read_bytes() == b"old"
    assert not (run_dir / f"{FRAMES_DIR}.tmp").exists()


def test_a_run_without_a_project_points_to_resume(tmp_path: Path) -> None:
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    (run_dir / SCENES_SCHEMA.name).write_text("{}", encoding="utf-8")

    with pytest.raises(FramesError, match=f"{PROJECT_SCHEMA.name}.*--resume"):
        frames.check(run_dir)


def test_the_parent_of_a_split_run_names_its_parts(tmp_path: Path) -> None:
    """`--format all`의 상위 디렉터리는 run이 아니다 — 편마다 하위 디렉터리를 가리킨다."""
    for name in ("long", "short-01"):
        (tmp_path / name).mkdir()
        (tmp_path / name / SCENES_SCHEMA.name).write_text("{}", encoding="utf-8")

    with pytest.raises(FramesError, match="long, short-01"):
        frames.check(tmp_path)


def test_a_rejected_directory_gets_nothing_written(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    run_dir = tmp_path / "run"
    run_dir.mkdir()

    assert main(["--frames", str(run_dir)]) == EXIT_CONFIG_ERROR

    assert list(run_dir.iterdir()) == []
    assert "프레임을 뽑을 수 없다" in capsys.readouterr().err


@pytest.mark.parametrize(
    "extra", [["--format", "long"], ["--config", "x.yaml"], ["--force", "render"]]
)
def test_generation_arguments_are_rejected_with_frames(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], extra: list[str]
) -> None:
    assert main(["--frames", str(tmp_path), *extra]) == EXIT_CONFIG_ERROR
    assert extra[0] in capsys.readouterr().err


def test_frames_is_exclusive_with_the_other_inputs(tmp_path: Path) -> None:
    with pytest.raises(SystemExit) as raised:
        main(["--frames", str(tmp_path), "--topic", "주제"])
    assert raised.value.code == 2
