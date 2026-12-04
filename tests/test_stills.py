"""run 없는 장면 정지 프레임 (#205, 앱 스펙 9.5·10.2).

진짜 장면 페이지로 찍는 테스트(`needs_engine`)는 셋이다 — 캔버스 크기, `--frames`와의 픽셀 일치,
테마 타일. 나머지(편 이름·문제 번호·캐시·오류)는 캡처를 대역으로 바꿔 본다.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from conftest import StubFFmpeg
from test_frames import make_run, quiz_file, size_of
from test_html_renderer import needs_engine

from shorts_maker import api, assets, frames, html_renderer, stills
from shorts_maker.config import Config, defaults
from shorts_maker.frames import FRAMES_DIR
from shorts_maker.schemas import PROJECT_SCHEMA, SCENES_SCHEMA
from shorts_maker.schemas.scenes import AUDIO_FIELDS
from shorts_maker.shorts_types import ContentFileError, get_type
from shorts_maker.video_renderer import CANVASES

quiz = get_type("quiz")


def config() -> Config:
    return Config(defaults(), source=None)


def tree(tmp_path: Path, count: int) -> dict[str, Any]:
    return quiz.read_file(quiz_file(tmp_path, count)).data


class FakeCapture:
    """`html_renderer.stills` 대역 — 장면마다 작은 파일을 쓰고 부른 횟수를 센다."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def __call__(self, project: Any, scenes: Any, *, out_dir: Path, indices: Any = None) -> dict:
        self.calls.append({"project": project, "scenes": scenes, "indices": indices})
        out_dir.mkdir(parents=True, exist_ok=True)
        wanted = range(len(scenes["scenes"])) if indices is None else indices
        produced = {}
        for index in wanted:
            path = out_dir / f"scene-{index:03d}.png"
            path.write_bytes(b"png")
            produced[index] = path
        return produced


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> FakeCapture:
    capture = FakeCapture()
    monkeypatch.setattr(html_renderer, "stills", capture)
    return capture


# --- 진짜 장면 페이지 ---------------------------------------------------------------------


@needs_engine
@pytest.mark.parametrize(("video_format", "count"), [("short", 3), ("long", 10)])
def test_stills_come_out_at_the_canvas_without_a_run(
    tmp_path: Path, video_format: str, count: int
) -> None:
    data = tree(tmp_path, count)
    out_root = tmp_path / "stills"

    [part] = stills.content_stills(
        quiz, data, config=config(), video_format=video_format, out_root=out_root
    )

    assert part["format"] == video_format
    assert len(part["scenes"]) == count * 3 + 2
    for scene in part["scenes"]:
        assert size_of(Path(scene["path"])) == (
            CANVASES[video_format].width, CANVASES[video_format].height,
        )
    # run 디렉터리가 생기지 않았다 — 산출물 파일이 없다.
    assert not list(tmp_path.rglob(SCENES_SCHEMA.name))
    assert not list(tmp_path.rglob(PROJECT_SCHEMA.name))


@needs_engine
def test_same_scenes_and_lengths_give_the_frames_pixels(
    tmp_path: Path, stub_llm: Any, stub_tts: Any, stub_ffmpeg: StubFFmpeg,
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    """트리에서 만든 장면이 run의 장면과 같고(오디오 칸·길이 빼고), 같은 길이로 찍으면 `--frames`와
    픽셀이 같다. 길이까지 같게 만들 수는 없다 — 정지 프레임은 낭독을 합성하지 않는다(목표 길이)."""
    run_dir = make_run(tmp_path, 3, "short")
    monkeypatch.undo()  # 여기부터 진짜 브라우저다.
    frames.extract(run_dir)
    run_scenes = json.loads((run_dir / SCENES_SCHEMA.name).read_text(encoding="utf-8"))
    run_project = json.loads((run_dir / PROJECT_SCHEMA.name).read_text(encoding="utf-8"))

    data = quiz.read_file(tmp_path / "quiz.yaml").data
    [part] = quiz.content_parts(data, config=config(), video_format="short").parts
    ours = stills._scenes(quiz, part.authored.content, "short", config=config())
    ignored = {*AUDIO_FIELDS, "duration", "target_duration"}

    def strip(scene: dict[str, Any]) -> dict[str, Any]:
        return {k: v for k, v in scene.items() if k not in ignored}

    assert [strip(s) for s in ours["scenes"]] == [strip(s) for s in run_scenes["scenes"]]
    project = stills._project(ours, config=config(), theme=None)
    assert project["render"] == run_project["render"]

    with_run_lengths = {
        **ours,
        "scenes": [
            {**scene, "duration": run["duration"]}
            for scene, run in zip(ours["scenes"], run_scenes["scenes"])
        ],
    }
    out = tmp_path / "ours"
    html_renderer.stills(project, with_run_lengths, out_dir=out)

    for png in sorted((run_dir / FRAMES_DIR).glob("*.png")):
        assert (out / png.name).read_bytes() == png.read_bytes(), png.name


@needs_engine
def test_every_theme_gets_a_tile(tmp_path: Path) -> None:
    tiles = stills.theme_stills(
        quiz, tree(tmp_path, 3), config=config(), video_format="short",
        out_root=tmp_path / "stills",
    )

    assert [tile["theme"] for tile in tiles] == list(assets.theme_presets())
    assert [tile["label"] for tile in tiles] == list(assets.theme_labels().values())
    images = [Path(tile["path"]).read_bytes() for tile in tiles]
    assert len(set(images)) == len(images)  # 테마마다 색이 다르다


# --- 대역 캡처 -----------------------------------------------------------------------------


def test_all_names_parts_like_the_cli_and_numbers_by_file(tmp_path: Path, fake: FakeCapture) -> None:
    """앱 스펙 8.6 — "전부"의 묶음 번호는 파일 번호다. 편 이름은 CLI의 하위 run 이름과 같다."""
    parts = stills.content_stills(
        quiz, tree(tmp_path, 11), config=config(), video_format="all",
        out_root=tmp_path / "stills",
    )

    assert [(p["name"], p["format"]) for p in parts] == [
        ("long", "long"), ("short-01", "short"), ("short-02", "short"), ("short-03", "short"),
    ]
    second = parts[2]
    ids = sorted({s["question_id"] for s in second["scenes"] if "question_id" in s})
    assert ids == [5, 6, 7, 8]
    assert all(Path(s["path"]).is_file() for p in parts for s in p["scenes"])


def test_the_same_part_is_not_shot_twice(tmp_path: Path, fake: FakeCapture) -> None:
    data = tree(tmp_path, 11)
    root = tmp_path / "stills"
    stills.content_stills(quiz, data, config=config(), video_format="all", out_root=root)
    assert len(fake.calls) == 4

    stills.content_stills(quiz, data, config=config(), video_format="all", out_root=root)
    assert len(fake.calls) == 4

    data["questions"][10]["answer"] = "고친 정답"  # 셋째 쇼츠와 롱폼에만 든다
    stills.content_stills(quiz, data, config=config(), video_format="all", out_root=root)
    assert len(fake.calls) == 6


def test_an_interrupted_shot_is_taken_again(tmp_path: Path, fake: FakeCapture) -> None:
    data = tree(tmp_path, 3)
    root = tmp_path / "stills"
    [part] = stills.content_stills(quiz, data, config=config(), video_format="short", out_root=root)
    (Path(part["scenes"][0]["path"]).parent / stills.DONE).unlink()

    stills.content_stills(quiz, data, config=config(), video_format="short", out_root=root)

    assert len(fake.calls) == 2


def test_a_file_being_written_still_previews(tmp_path: Path, fake: FakeCapture) -> None:
    """문제 수 범위는 영상을 만들 수 있는지의 규칙이다 — 한 문제만 쓴 파일도 장면은 그린다."""
    data = tree(tmp_path, 3)
    data["questions"] = data["questions"][:1]

    [part] = stills.content_stills(
        quiz, data, config=config(), video_format="long", out_root=tmp_path / "stills"
    )
    assert len(part["scenes"]) == 5


def test_a_broken_scene_does_not_preview(tmp_path: Path, fake: FakeCapture) -> None:
    data = tree(tmp_path, 3)
    data["questions"][1]["answer"] = ""

    with pytest.raises(ContentFileError) as caught:
        stills.content_stills(
            quiz, data, config=config(), video_format="short", out_root=tmp_path / "stills"
        )
    assert [p.kind for p in caught.value.problems] == ["empty"]
    assert not fake.calls


def test_no_questions_does_not_preview(tmp_path: Path, fake: FakeCapture) -> None:
    data = tree(tmp_path, 3)
    data["questions"] = []

    with pytest.raises(ContentFileError):
        stills.content_stills(
            quiz, data, config=config(), video_format="all", out_root=tmp_path / "stills"
        )


def test_theme_is_applied_and_checked(tmp_path: Path, fake: FakeCapture) -> None:
    stills.content_stills(
        quiz, tree(tmp_path, 3), config=config(), video_format="short",
        out_root=tmp_path / "stills", theme="mint",
    )
    assert fake.calls[0]["project"]["render"]["theme"] == "mint"

    with pytest.raises(ValueError, match="모르는 테마"):
        stills.content_stills(
            quiz, tree(tmp_path, 3), config=config(), video_format="short",
            out_root=tmp_path / "stills", theme="neon",
        )


def test_theme_tiles_shoot_the_first_answer_scene(tmp_path: Path, fake: FakeCapture) -> None:
    tiles = stills.theme_stills(
        quiz, tree(tmp_path, 3), config=config(), video_format="short",
        out_root=tmp_path / "stills",
    )

    assert len(tiles) == len(assets.theme_presets())
    assert all(call["indices"] == (3,) for call in fake.calls)  # hook, question, countdown, answer
    assert all(Path(tile["path"]).name == "scene-003.png" for tile in tiles)


def test_lengths_are_the_targets() -> None:
    scenes = {"scenes": [{"role": "hook", "target_duration": 2.5}, {"role": "countdown", "duration": 3}]}

    assert [s["duration"] for s in stills.settled(scenes)["scenes"]] == [2.5, 3.0]


# --- api ---------------------------------------------------------------------------------


def call(**params: Any) -> dict[str, Any]:
    return api.handle({"id": 1, "method": "stills", "params": {"type": "quiz", **params}})


def test_api_stills(tmp_path: Path, fake: FakeCapture) -> None:
    result = call(data=tree(tmp_path, 3))["result"]

    [part] = result["parts"]
    assert part["name"] == "short-01"
    assert Path(part["scenes"][0]["path"]).is_file()
    assert "elapsed_ms" in result


def test_api_theme_tiles(tmp_path: Path, fake: FakeCapture) -> None:
    result = call(data=tree(tmp_path, 3), themes=True)["result"]

    assert [t["theme"] for t in result["themes"]] == list(assets.theme_presets())


def test_api_stills_problems(tmp_path: Path, fake: FakeCapture) -> None:
    data = tree(tmp_path, 3)
    data["hook"] = ""

    error = call(data=data)["error"]

    assert error["code"] == "content_file"
    assert error["problems"][0]["path"] == ["hook"]


def test_api_stills_runs_in_the_background() -> None:
    assert "stills" in api.BACKGROUND_METHODS
