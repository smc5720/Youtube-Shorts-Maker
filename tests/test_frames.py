"""CLI 장면별 정지 프레임 (`--frames`) — 이슈 #163의 완료 조건.

run 디렉터리는 CLI가 대역(`stub_tts`·`stub_ffmpeg`)으로 만들고, **프레임은 진짜 장면 페이지로
찍는다** — PNG의 크기가 그 형식의 캔버스인지가 완료 조건이라 대역으로는 확인할 수 없다. 대역을
걷어 내는 것은 `monkeypatch.undo()`다: 가짜 오디오는 정지 프레임이 읽지 않는다(오디오를 인코딩하지
않는다, #177부터 `html_renderer.preview`).
"""

from __future__ import annotations

import json
import subprocess
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import pytest

from conftest import StubFFmpeg
from test_html_renderer import needs_engine

from shorts_maker import frames, html_renderer
from shorts_maker.frames import FRAMES_DIR, FramesError
from shorts_maker.main import EXIT_CONFIG_ERROR, EXIT_OK, main
from shorts_maker.schemas import PROJECT_SCHEMA, SCENES_SCHEMA
from shorts_maker.video_renderer import CANVASES

pytestmark = pytest.mark.usefixtures("stub_llm", "stub_tts")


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


@needs_engine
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
    monkeypatch.undo()  # 여기부터 진짜 브라우저다.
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


def test_one_page_session_makes_every_frame(tmp_path: Path, stub_ffmpeg: StubFFmpeg) -> None:
    """장면 수와 무관하게 브라우저 세션 하나다 — 페이지를 여는 데 0.7~1.9초가 들어서다 (#174)."""
    run_dir = make_run(tmp_path, 3, "short")
    stub_ffmpeg.payloads.clear()

    produced = frames.extract(run_dir)

    assert len(stub_ffmpeg.payloads) == 1
    assert len(produced) == scene_count(run_dir)
    # 정지 프레임은 인코딩하지 않는다 — ffmpeg를 부르지 않는다.
    assert stub_ffmpeg.render_count == 1  # make_run의 생성 렌더 하나뿐


def test_old_frames_of_removed_scenes_do_not_survive(
    tmp_path: Path, stub_ffmpeg: StubFFmpeg, monkeypatch: pytest.MonkeyPatch
) -> None:
    run_dir = make_run(tmp_path, 3, "short")
    stale = run_dir / FRAMES_DIR / "scene-099.png"
    stale.parent.mkdir()
    stale.write_bytes(b"old")

    frames.extract(run_dir)

    assert not stale.exists()


def test_a_failed_extraction_keeps_the_previous_frames(
    tmp_path: Path, stub_ffmpeg: StubFFmpeg, monkeypatch: pytest.MonkeyPatch
) -> None:
    run_dir = make_run(tmp_path, 3, "short")
    old = run_dir / FRAMES_DIR / "scene-000.png"
    old.parent.mkdir()
    old.write_bytes(b"old")


    @asynccontextmanager
    async def failing(*args: Any, **kwargs: Any) -> Any:
        raise html_renderer.RenderError("브라우저를 띄우지 못했다", raw="실패")
        yield

    monkeypatch.setattr(html_renderer, "_session", failing)

    assert main(["--frames", str(run_dir)]) != EXIT_OK

    assert old.read_bytes() == b"old"
    assert not (run_dir / f"{FRAMES_DIR}.tmp").exists()


# --- 옛 프레임을 누가 잡고 있을 때 (#192) ------------------------------------------------------
# 그림은 이 테스트들의 관심이 아니라 `video_renderer.preview`를 대역으로 바꾼다 — 교체만 본다.
# 잠금은 진짜 파일 핸들이다: Python의 `open`은 Windows에서 `FILE_SHARE_DELETE` 없이 열어, 뷰어·백신
# 검사가 파일을 잡은 것과 같이 그 파일과 그것을 담은 디렉터리의 삭제·이름 바꾸기를 막는다.

windows_only = pytest.mark.skipif(
    sys.platform != "win32", reason="열린 파일이 삭제·이름 바꾸기를 막는 것은 Windows의 동작이다"
)


def old_frames(run_dir: Path, count: int = 3) -> list[Path]:
    target = run_dir / FRAMES_DIR
    target.mkdir()
    paths = [target / f"scene-{index:03d}.png" for index in range(count)]
    for path in paths:
        path.write_bytes(b"old")
    return paths


@pytest.fixture
def drawn(monkeypatch: pytest.MonkeyPatch) -> None:
    def preview(project: Any, scenes: Any, *, run_dir: Path, out_dir: Path) -> dict[int, Path]:
        out_dir.mkdir()
        produced = {}
        for index in range(len(scenes["scenes"])):
            path = out_dir / f"scene-{index:03d}.png"
            path.write_bytes(b"new")
            produced[index] = path
        return produced

    monkeypatch.setattr(frames.video_renderer, "preview", preview)


@windows_only
def test_a_locked_frame_is_named_and_the_previous_frames_survive(
    tmp_path: Path, drawn: None, monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    run_dir = make_run(tmp_path, 3, "short")
    paths = old_frames(run_dir)
    monkeypatch.setattr(frames, "RETRY_DELAYS", ())

    with paths[1].open("rb"):
        assert main(["--frames", str(run_dir)]) == EXIT_CONFIG_ERROR

    error = capsys.readouterr().err
    assert "scene-001.png" in error
    assert "scene-000.png" not in error
    assert [path.read_bytes() for path in paths] == [b"old"] * 3
    assert sorted(child.name for child in run_dir.iterdir() if child.name.startswith(FRAMES_DIR)) \
        == [FRAMES_DIR]


@windows_only
def test_a_lock_released_while_retrying_lets_the_new_frames_in(
    tmp_path: Path, drawn: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    run_dir = make_run(tmp_path, 3, "short")
    paths = old_frames(run_dir)
    handle = paths[0].open("rb")
    waits: list[float] = []

    def release(seconds: float) -> None:
        waits.append(seconds)
        handle.close()

    monkeypatch.setattr(frames.time, "sleep", release)
    try:
        produced = frames.extract(run_dir)
    finally:
        handle.close()

    assert len(waits) == 1
    assert {path.read_bytes() for path in produced.values()} == {b"new"}
    assert not (run_dir / f"{FRAMES_DIR}.old").exists()


def test_old_frames_left_aside_by_an_earlier_run_are_cleared(tmp_path: Path, drawn: None) -> None:
    run_dir = make_run(tmp_path, 3, "short")
    old_frames(run_dir)
    aside = run_dir / f"{FRAMES_DIR}.old"
    aside.mkdir()
    (aside / "scene-000.png").write_bytes(b"older")

    frames.extract(run_dir)

    assert not aside.exists()
    assert (run_dir / FRAMES_DIR / "scene-000.png").read_bytes() == b"new"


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


def make_pre_177(run_dir: Path) -> None:
    """#177 전의 run으로 되돌린다 — D1 그리기 코드만 읽던 칸을 기록 두 파일에 다시 넣는다."""
    record = run_dir / "config.used.yaml"
    body = record.read_text(encoding="utf-8")
    start = body.index("render:\n")
    record.write_text(
        body[:start]
        + "render:\n  font_path: null\n  background: deep_navy\n  caption_style: impact_yellow\n"
        + '  cta_punch: "구독 · 좋아요"\n  cta_tail: "매일 새 상식 퀴즈"\n'
        + "  motion:\n    kind: none\n    strength: 0.08\n",
        encoding="utf-8",
    )
    path = run_dir / PROJECT_SCHEMA.name
    project = json.loads(path.read_text(encoding="utf-8"))
    project["background"] = {"kind": "preset", "value": "deep_navy",
                             "motion": {"kind": "none", "strength": 0.08}}
    del project["render"]["theme"]
    project["render"] |= {
        "caption_style": "impact_yellow", "font_path": None, "cta_tail": "매일 새 상식 퀴즈",
        "scene_overrides": [{"role": "hook", "overlays": [
            {"id": "o1", "text": "여기", "pos": "bottom-center", "offset": {"x": 0, "y": 40},
             "color": "preset", "size": 40, "weight": 700, "timing": "scene"},
        ]}],
    }
    path.write_text(json.dumps(project, ensure_ascii=False, indent=2), encoding="utf-8")


def test_a_run_made_before_177_opens_with_frames_and_resume(
    tmp_path: Path, stub_ffmpeg: StubFFmpeg
) -> None:
    """#177 완료 조건 — 지운 칸이 남은 옛 run도 `--frames`·`--resume`으로 열린다. 그 칸은 버리고
    (기본 테마), 남은 값(CTA 꼬리 줄)은 기록 그대로 그린다. 파일은 고치지 않는다."""
    run_dir = make_run(tmp_path, 3, "short")
    make_pre_177(run_dir)
    before = (run_dir / PROJECT_SCHEMA.name).read_text(encoding="utf-8")
    (run_dir / "final_short.mp4").unlink()
    stub_ffmpeg.payloads.clear()

    assert main(["--frames", str(run_dir)]) == EXIT_OK
    assert main(["--resume", str(run_dir)]) == EXIT_OK

    assert (run_dir / "final_short.mp4").is_file()
    for payload in stub_ffmpeg.payloads:
        assert payload["theme"]["name"] == "aurora"
        assert payload["text"]["cta_tail"] == "매일 새 상식 퀴즈"
    assert len(stub_ffmpeg.payloads) == 2
    assert (run_dir / PROJECT_SCHEMA.name).read_text(encoding="utf-8") == before
