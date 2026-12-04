"""렌더 입구 — 이슈 #19의 완료 조건 중 렌더러와 무관하게 남은 계약 (#177).

그림은 장면 페이지가 그리고(`test_html_renderer.py`·`test_v2_scenes.py`), 여기는 그 앞뒤를 본다 —
프레임 정렬, 사람이 얹은 장면 편집, 인코딩 명령(오디오 입력·규격), 임시 파일 바꿔 끼우기, 진행
보고, 돌고 있는 ffmpeg의 표, 정지 프레임의 이름.

**브라우저를 띄우지 않는다.** 렌더·정지 프레임을 지나는 테스트는 `stub_ffmpeg`가 캡처를 빈 PNG로
바꾼다. 진짜 FFmpeg가 필요한 것은 인코딩 명령을 실제로 돌려 보는 층(오디오 위치·길이)뿐이고, 그
명령의 영상 입력은 캡처 대신 `lavfi` 단색이다 — 확인하는 것이 오디오와 인코더 설정이라 그림이
무엇이든 같다.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

from shorts_maker import audio_mix, timeline, video_renderer
from shorts_maker.audio_mix import AudioChain
from shorts_maker.schemas import SchemaError
from shorts_maker.schemas.scenes import validate_scenes_final
from shorts_maker.video_renderer import (
    CANVAS_HEIGHT,
    CANVAS_WIDTH,
    CANVASES,
    FPS,
    OUTPUT_NAME,
    RenderError,
    align,
    apply_scene_overrides,
    encode_command,
    render,
)

needs_ffmpeg = pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="FFmpeg가 없다 — 명령 생성 테스트만 돈다",
)

CAPTURED = ["-f", "image2pipe", "-framerate", str(FPS), "-c:v", "png", "-i", "-"]
"""`html_renderer.render`가 주는 영상 입력 — 캡처한 PNG가 stdin으로 흐른다."""


def scenes_with(*durations: float, narrated: tuple[int, ...] = ()) -> dict[str, Any]:
    """확정 검증을 통과하는 최소 장면 목록. 낭독 장면은 인덱스로 지정한다."""
    scenes: list[dict[str, Any]] = []
    for index, duration in enumerate(durations):
        scene: dict[str, Any] = {"role": "hook", "text": "문구", "duration": duration}
        if index in narrated:
            scene |= {
                "role": "question",
                "narrate": True,
                "target_duration": 3.0,
                "audio": f"audio/seg-{index:03d}.mp3",
                "audio_duration": min(duration, 0.2),
                "narration_offset": round(sum(durations[:index]) + 0.3, 3),
            }
        scenes.append(scene)
    return {"schema_version": 1, "type": "quiz", "scenes": scenes}


def project_with(**overrides: Any) -> dict[str, Any]:
    """`project.build`가 만드는 초기 상태와 같은 모양."""
    project = {
        "schema_version": 1,
        "type": "quiz",
        "language": "ko",
        "scenes": "scenes.json",
        "audio": {"voice": None, "music": None, "sfx_volume": 1.0},
        "render": {
            "width": CANVAS_WIDTH,
            "height": CANVAS_HEIGHT,
            "fps": FPS,
            "output": OUTPUT_NAME,
            # 장면 페이지가 읽는 값 (#175·#177). `project.build`가 config에서 옮겨 담는다.
            "theme": "aurora",
            "cta_punch": "구독 · 좋아요",
            "cta_tail": "",
            # 해설이 뜨는 시각 (#22). `timing.caption_onset_sec`에서 온다.
            "caption_onset_sec": 0.90,
        },
    }
    return project | overrides


def overriding(project: dict[str, Any], *overrides: dict[str, Any]) -> dict[str, Any]:
    """`render.scene_overrides`를 얹은 프로젝트. 원본은 그대로 둔다."""
    return project | {"render": project["render"] | {"scene_overrides": list(overrides)}}


def command_for(project: dict[str, Any], run_dir: Path, **kwargs: Any) -> list[str]:
    return encode_command(
        project, run_dir=run_dir, total_sec=5.0, video_input=CAPTURED, video_chain="setsar=1",
        **kwargs,
    )


# --- 화면 형식 (#150) ----------------------------------------------------------


def test_the_canvas_table_covers_every_format_the_schema_accepts() -> None:
    from shorts_maker.schemas.scenes import FORMATS

    assert set(CANVASES) == set(FORMATS)
    assert (CANVASES["long"].width, CANVASES["long"].height) == (1920, 1080)
    assert len({canvas.output for canvas in CANVASES.values()}) == len(CANVASES)


# --- 사람이 얹은 장면 편집 (#82, #83) -------------------------------------------


def test_an_override_replaces_the_duration_of_the_matching_scene() -> None:
    scenes = scenes_with(2.5, 3.0)
    scenes["scenes"][1]["role"] = "cta"

    applied = apply_scene_overrides(
        overriding(project_with(), {"role": "cta", "duration": 5.0}), scenes
    )

    assert [scene["duration"] for scene in applied["scenes"]] == [2.5, 5.0]


def test_the_original_scene_list_is_not_touched() -> None:
    """`scenes.json`의 `duration`은 그대로다 — 사람이 얹은 값은 `project.json`에 산다."""
    scenes = scenes_with(2.5)

    apply_scene_overrides(
        overriding(project_with(), {"role": "hook", "duration": 9.0}), scenes
    )

    assert scenes["scenes"][0]["duration"] == 2.5


def test_without_overrides_the_same_object_comes_back() -> None:
    """얹을 것이 없으면 장면 배열을 두 벌 만들지 않는다."""
    scenes = scenes_with(2.5)

    assert apply_scene_overrides(project_with(), scenes) is scenes
    assert apply_scene_overrides(overriding(project_with()), scenes) is scenes


def test_an_override_finds_its_scene_by_question_id_not_by_index() -> None:
    """앞 문제를 지워 인덱스가 밀려도 조정한 길이가 같은 문제에 남는다 (#28의 함정)."""
    scenes = scenes_with(4.0, 4.0, narrated=(0, 1))
    scenes["scenes"][0]["question_id"] = 1
    scenes["scenes"][1]["question_id"] = 2
    project = overriding(
        project_with(), {"role": "question", "question_id": 2, "duration": 6.0}
    )

    applied = apply_scene_overrides(project, scenes)
    assert [scene["duration"] for scene in applied["scenes"]] == [4.0, 6.0]

    del scenes["scenes"][0]
    applied = apply_scene_overrides(project, scenes)
    assert [scene["duration"] for scene in applied["scenes"]] == [6.0]


def test_an_override_with_no_scene_to_point_at_is_logged(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """문제를 지우면 그 오버라이드가 가리킬 장면이 없다. 조용히 버리지 않는다 (#77이 정리한다)."""
    with caplog.at_level("WARNING"):
        applied = apply_scene_overrides(
            overriding(
                project_with(), {"role": "answer", "question_id": 9, "duration": 4.0}
            ),
            scenes_with(2.5),
        )

    assert [scene["duration"] for scene in applied["scenes"]] == [2.5]
    assert "question_id=9" in caplog.text


def test_an_override_shorter_than_the_narration_is_applied() -> None:
    """확정 검증은 이 값을 거부한다 — 그래서 `scenes.json`이 아니라 여기에 산다 (PRD 14.1)."""
    scenes = scenes_with(4.0, narrated=(0,))
    scenes["scenes"][0]["question_id"] = 1
    scenes["scenes"][0]["audio_duration"] = 3.8

    applied = apply_scene_overrides(
        overriding(
            project_with(), {"role": "question", "question_id": 1, "duration": 1.0}
        ),
        scenes,
    )

    assert applied["scenes"][0]["duration"] == 1.0
    with pytest.raises(SchemaError):
        validate_scenes_final(applied)


def test_the_timeline_follows_the_override() -> None:
    """프레임 정렬은 여전히 `align()` 하나가 소유한다 — 얹은 값이 그 입력이 된다 (PRD 7.7)."""
    scenes = scenes_with(2.5, 3.0)
    scenes["scenes"][1]["role"] = "cta"
    project = overriding(project_with(), {"role": "cta", "duration": 1.0})

    aligned = align(apply_scene_overrides(project, scenes), fps=30)

    assert aligned.frames == (75, 30)
    assert aligned.total_sec == pytest.approx(3.5)


def test_an_override_replaces_the_text_of_the_matching_scene() -> None:
    """자막 문구 편집도 길이와 같은 자리를 지난다 (D2 확정 스펙 7.1-3)."""
    scenes = scenes_with(2.5)

    applied = apply_scene_overrides(
        overriding(project_with(), {"role": "hook", "text": "고친 문구"}), scenes
    )

    assert applied["scenes"][0]["text"] == "고친 문구"
    assert scenes["scenes"][0]["text"] == "문구"


def test_the_two_edits_ride_one_override_item() -> None:
    """길이·문구가 같은 장면을 가리키므로 항목 하나를 공유한다 (PRD 14.1)."""
    scenes = scenes_with(2.5)

    applied = apply_scene_overrides(
        overriding(project_with(), {"role": "hook", "duration": 1.5, "text": "고친 문구"}),
        scenes,
    )

    (scene,) = applied["scenes"]
    assert (scene["duration"], scene["text"]) == (1.5, "고친 문구")


def test_an_override_leaves_the_fields_it_does_not_carry() -> None:
    """길이만 고친 장면의 문구가 사라지면 안 된다 — 없는 키는 손대지 않는다."""
    scenes = scenes_with(2.5)

    applied = apply_scene_overrides(
        overriding(project_with(), {"role": "hook", "duration": 1.5}), scenes
    )

    assert applied["scenes"][0]["text"] == "문구"


# --- 프레임 경계 정렬 --------------------------------------------------------


def test_scene_starts_come_from_the_frame_counts_not_the_durations() -> None:
    """`duration`을 그대로 누적하면 시작 시각이 프레임 사이에 떨어진다."""
    aligned = align(scenes_with(2.5, 3.237, 3.0), fps=30)

    assert aligned.frames == (75, 97, 90)
    assert aligned.starts == (0.0, 2.5, pytest.approx(172 / 30))
    assert aligned.total_frames == 262
    assert aligned.total_sec == pytest.approx(262 / 30)


def test_every_scene_start_lands_on_a_frame_boundary() -> None:
    aligned = align(scenes_with(1.234, 2.567, 0.891, 3.456), fps=30)

    for start in (*aligned.starts, aligned.total_sec):
        assert (start * 30) == pytest.approx(round(start * 30))


def test_spans_are_contiguous() -> None:
    """장면 끝은 다음 장면 시작과 같다."""
    aligned = align(scenes_with(1.1, 2.2, 3.3), fps=30)

    spans = [aligned.span(index) for index in range(3)]
    assert [start for start, _ in spans[1:]] == [end for _, end in spans[:-1]]
    assert spans[-1][1] == pytest.approx(aligned.total_sec)


def test_a_scene_shorter_than_one_frame_is_kept_as_one_frame(
    caplog: pytest.LogCaptureFixture
) -> None:
    """0프레임이면 다음 장면과 시작 시각이 같아져 빈 구간이 된다."""
    aligned = align(scenes_with(1.0, 0.01), fps=30)

    assert aligned.frames == (30, 1)
    assert "한 프레임보다 짧다" in caplog.text


def test_align_rejects_a_draft_scene_list() -> None:
    draft = {"schema_version": 1, "type": "quiz", "scenes": [{"role": "hook"}]}

    with pytest.raises(RenderError, match="duration이 없다"):
        align(draft)


# --- 인코딩 명령 (FFmpeg 없이) -----------------------------------------------


def flags(command: list[str], name: str) -> list[str]:
    return [command[index + 1] for index, item in enumerate(command) if item == name]


def test_the_command_carries_the_spec_from_the_project(tmp_path: Path) -> None:
    """규격을 config에서 다시 읽지 않는다 — 앱이 편집한 값이 그대로 렌더된다 (PRD 7.10)."""
    project = project_with(
        render={"width": 720, "height": 1280, "fps": 24, "output": "custom.mp4"}
    )

    command = command_for(project, tmp_path)

    assert flags(command, "-r") == ["24"]
    assert command[-1] == str(tmp_path / "custom.mp4")


def test_the_command_encodes_h264_yuv420p_and_aac(tmp_path: Path) -> None:
    command = command_for(project_with(), tmp_path)

    assert flags(command, "-c:v")[-1] == "libx264"
    assert flags(command, "-pix_fmt") == ["yuv420p"]
    assert flags(command, "-c:a") == ["aac"]
    assert flags(command, "-t")[-1] == "5.000"


def test_the_command_draws_nothing_on_the_frames(tmp_path: Path) -> None:
    """**FFmpeg는 인코딩·오디오만 맡는다** (#177, #108 7.1). 그림은 캡처한 프레임 그대로다."""
    command = command_for(project_with(), tmp_path)
    graph = command[command.index("-filter_complex") + 1]

    assert graph.split(";")[0] == "[0:v]setsar=1[video]"
    for name in ("drawtext", "drawbox", "gradients", "zoompan"):
        assert name not in graph


def test_the_voice_track_is_the_audio_input_when_it_exists(tmp_path: Path) -> None:
    (tmp_path / "voice.mp3").write_bytes(b"audio")
    project = project_with(audio={"voice": "voice.mp3", "music": None, "sfx_volume": 1.0})

    command = command_for(project, tmp_path)

    assert str(tmp_path / "voice.mp3") in command
    assert "anullsrc" not in " ".join(command)


def test_without_a_voice_track_the_audio_input_is_silence(tmp_path: Path) -> None:
    """효과음을 얹을 때 오디오 스트림이 항상 하나 있다고 전제할 수 있어야 한다 (#23)."""
    command = command_for(project_with(), tmp_path)

    assert any(item.startswith("anullsrc=") for item in command)
    assert flags(command, "-map") == ["[video]", "[audio]"]


def test_the_audio_is_padded_so_a_short_track_does_not_cut_the_video(
    tmp_path: Path,
) -> None:
    """합성 트랙은 프레임 정렬 길이보다 반 프레임쯤 짧을 수 있다."""
    (tmp_path / "voice.mp3").write_bytes(b"audio")
    project = project_with(audio={"voice": "voice.mp3", "music": None, "sfx_volume": 1.0})

    command = command_for(project, tmp_path)

    assert "apad" in command[command.index("-filter_complex") + 1]


def test_the_sfx_inputs_come_after_the_voice_input(tmp_path: Path) -> None:
    """효과음 입력 인덱스는 `audio_mix`가 매긴다 (#23). 순서가 어긋나면 낭독이 지연된다."""
    (tmp_path / "voice.mp3").write_bytes(b"audio")
    project = project_with(audio={"voice": "voice.mp3", "music": None, "sfx_volume": 1.0})
    chain = AudioChain(steps=("[1:a]anull[audio]",), inputs=("-i", "beep.mp3"))

    command = command_for(project, tmp_path, audio=chain)

    # 입력 0은 캡처한 프레임이므로 뒤 두 개를 본다 — 낭독이 1, 효과음이 2다.
    assert flags(command, "-i")[-2:] == [str(tmp_path / "voice.mp3"), "beep.mp3"]
    assert "[1:a]anull[audio]" in command[command.index("-filter_complex") + 1]


def test_a_broken_render_section_is_rejected(tmp_path: Path) -> None:
    project = project_with(
        render={"width": 1080, "height": 1920, "fps": 0, "output": OUTPUT_NAME}
    )

    with pytest.raises(RenderError, match="render.fps"):
        command_for(project, tmp_path)


# --- 명령줄 상한 (#152) --------------------------------------------------------


def longest_long_form() -> dict[str, Any]:
    """가장 긴 오디오 체인 — 롱폼 최대 30문제, 문제마다 효과음 넷(비프 셋 + 정답)과 낭독 둘."""
    scenes: list[dict[str, Any]] = [
        {"role": "hook", "text": "후킹", "duration": 3.0, "narrate": True,
         "audio": "audio/seg-000.mp3", "audio_duration": 2.0, "narration_offset": 0.3,
         "target_duration": 3.0},
    ]
    elapsed = 3.0
    for number in range(1, 31):
        narrated = {"narrate": True, "audio": "audio/seg.mp3", "audio_duration": 3.0,
                    "target_duration": 3.0}
        scenes += [
            {"role": "question", "question_id": number, "heading": "질문", "text": "질문",
             "duration": 5.0, **narrated, "narration_offset": round(elapsed + 0.3, 3)},
            {"role": "countdown", "question_id": number, "heading": "질문", "seconds": 3,
             "duration": 3.0, "sfx": "beep"},
            {"role": "answer", "question_id": number, "heading": "질문", "text": "정답",
             "duration": 4.0, "sfx": "correct", **narrated,
             "narration_offset": round(elapsed + 8.3, 3)},
        ]
        elapsed += 12.0
    scenes.append({"role": "cta", "text": "구독", "duration": 3.0})
    return {"schema_version": 1, "type": "quiz", "format": "long", "scenes": scenes}


def test_the_longest_render_command_stays_under_the_windows_limit(tmp_path: Path) -> None:
    """**롱폼이 더는 FFmpeg 7.0을 요구하지 않는다** (#177). D1에서는 그리기 필터가 장면마다 붙어
    가로 10문제부터 상한을 넘었고(#152) 그래프를 `-/filter_complex` 파일로 넘겨야 했다. 남은
    그래프는 오디오 체인뿐이라 최대 구성(30문제 + 음악 + 낭독 게인)도 인라인으로 남는다."""
    (tmp_path / "voice.mp3").write_bytes(b"audio")
    (tmp_path / "music.mp3").write_bytes(b"audio")
    scenes = longest_long_form()
    project = project_with(
        audio={"voice": "voice.mp3", "music": "music.mp3", "sfx_volume": 1.0,
               "voice_volume": 1.2, "music_volume": 0.3, "music_duck": 0.35,
               "music_duck_fade_sec": 0.25},
        render=project_with()["render"] | {"width": 1920, "height": 1080,
                                          "output": CANVASES["long"].output},
    )
    aligned = align(scenes)
    chain = video_renderer.build_audio(project, scenes, timeline=aligned, run_dir=tmp_path)
    command = encode_command(
        project, run_dir=tmp_path, total_sec=aligned.total_sec, video_input=CAPTURED,
        video_chain="setsar=1", audio=chain,
    )

    assert len(subprocess.list2cmdline(command)) < video_renderer.COMMAND_LINE_LIMIT // 2
    spilled, graph = video_renderer._spill_filtergraph(command)
    assert graph is None and spilled == command


def test_a_command_over_the_limit_moves_its_filtergraph_to_a_file(tmp_path: Path) -> None:
    """안전망은 남는다 — 넘기면 `Popen`이 WinError 206을 내 "ffmpeg를 찾을 수 없다"로 보인다."""
    command = command_for(project_with(), tmp_path)
    position = command.index("-filter_complex") + 1
    command[position] += ";" + "anull" * (video_renderer.COMMAND_LINE_LIMIT // 5)
    inline = command[position]

    spilled, graph = video_renderer._spill_filtergraph(command)
    try:
        assert graph is not None
        assert "-filter_complex" not in spilled
        assert spilled[spilled.index("-/filter_complex") + 1] == str(graph)
        assert graph.read_text(encoding="utf-8") == inline
    finally:
        if graph is not None:
            graph.unlink()


# --- 렌더 과정 (브라우저 없이, `stub_ffmpeg`) ------------------------------------


def test_render_rejects_a_draft_scene_list(tmp_path: Path) -> None:
    """초안으로 렌더하면 영상 길이가 `voice.mp3`와 어긋난다."""
    draft = {"schema_version": 1, "type": "quiz", "scenes": [{"role": "hook"}]}

    with pytest.raises(SchemaError):
        render(project_with(), draft, run_dir=tmp_path)


def test_the_render_writes_to_a_staging_file_and_swaps_it_in(
    tmp_path: Path, stub_ffmpeg: Any
) -> None:
    """**제자리에 쓰지 않는다** (#36). 명령이 받는 목적지는 확장자가 같은 임시 파일이다 —
    FFmpeg는 출력 형식을 확장자로 정한다."""
    output = render(project_with(), scenes_with(1.0), run_dir=tmp_path)

    destination = Path(stub_ffmpeg.render_commands[0][-1])
    assert destination != output and destination.suffix == ".mp4"
    assert destination.parent == tmp_path  # `os.replace`는 볼륨을 넘지 못한다
    assert output.is_file() and list(tmp_path.glob("*.mp4")) == [output]


def test_a_failing_ffmpeg_carries_the_exit_code_and_stderr(
    tmp_path: Path, stub_ffmpeg: Any, caplog: pytest.LogCaptureFixture
) -> None:
    """**stderr는 메시지가 아니라 `raw`로 온다** (#30, D2 확정 스펙 3.3). 명령 전문과 stderr가
    run.log에 남아야 실패한 렌더를 손으로 재현할 수 있다."""
    stub_ffmpeg.render_returncode = 1

    with caplog.at_level("DEBUG"):
        with pytest.raises(RenderError, match="종료 코드 1") as failure:
            render(project_with(), scenes_with(1.0), run_dir=tmp_path)

    assert failure.value.raw == "가짜 FFmpeg 실패"
    assert OUTPUT_NAME in str(failure.value)
    assert "렌더 명령 ffmpeg" in caplog.text


def test_a_failed_render_leaves_the_previous_output_untouched(
    tmp_path: Path, stub_ffmpeg: Any
) -> None:
    """#36 완료 조건 — 잘린 mp4가 남지 않고, 이전 성공본은 그대로다."""
    previous = tmp_path / OUTPUT_NAME
    previous.write_bytes(b"previous-success")
    stub_ffmpeg.render_returncode = 1

    with pytest.raises(RenderError):
        render(project_with(), scenes_with(1.0), run_dir=tmp_path)

    assert previous.read_bytes() == b"previous-success"
    assert list(tmp_path.glob("*.mp4")) == [previous]


def test_a_missing_ffmpeg_says_what_to_install(
    tmp_path: Path, stub_ffmpeg: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    def missing(*args: Any, **kwargs: Any) -> None:
        raise FileNotFoundError(2, "그런 파일이 없다")

    monkeypatch.setattr(video_renderer.subprocess, "Popen", missing)

    with pytest.raises(RenderError, match="ffmpeg를 찾을 수 없다"):
        render(project_with(), scenes_with(1.0), run_dir=tmp_path)


def test_progress_reports_frames_and_the_scene_they_belong_to(
    tmp_path: Path, stub_ffmpeg: Any
) -> None:
    """`RenderProgress`는 넘긴 프레임 수와 그 장면이다 (#30). 마지막 보고가 총 프레임이다."""
    seen: list[video_renderer.RenderProgress] = []
    render(project_with(), scenes_with(1.0, 1.0), run_dir=tmp_path, on_progress=seen.append)

    assert seen[-1].frame == seen[-1].total_frames == 60
    assert seen[-1].scene_index == 1
    assert [item.frame for item in seen] == sorted(item.frame for item in seen)
    assert {item.scene_index for item in seen} == {0, 1}


def test_a_running_render_is_registered_so_it_can_be_killed(
    tmp_path: Path, stub_ffmpeg: Any
) -> None:
    """**앱 백엔드가 끝날 때 자식 ffmpeg를 죽이려면 그 프로세스를 들고 있어야 한다** (#30).
    끝난 뒤에는 표가 비어야 `kill_active()`의 개수가 거짓말을 하지 않는다."""
    seen: list[int] = []

    render(
        project_with(), scenes_with(1.0), run_dir=tmp_path,
        on_progress=lambda _progress: seen.append(len(video_renderer._ACTIVE)),
    )

    assert set(seen) == {1}
    assert len(video_renderer._ACTIVE) == 0


class Running:
    """`kill_active`가 보는 프로세스 대역."""

    def __init__(self, *, alive: bool) -> None:
        self.alive = alive
        self.killed = False

    def poll(self) -> int | None:
        return None if self.alive and not self.killed else 0

    def kill(self) -> None:
        self.killed = True

    def wait(self, timeout: float | None = None) -> int:
        return 0


def test_kill_active_kills_what_is_still_running(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """**임시 파일도 함께 치운다** (#36). 렌더 중에 앱을 닫는 것은 정상 사용이다."""
    running, finished = Running(alive=True), Running(alive=False)
    staged = {
        running: tmp_path / "final_short.tmp-1.mp4",
        finished: tmp_path / "final_short.tmp-2.mp4",
    }
    for path in staged.values():
        path.write_bytes(b"partial-mp4")
    monkeypatch.setattr(video_renderer, "_ACTIVE", staged)

    assert video_renderer.kill_active() == 2
    assert running.killed
    # 이미 끝난 프로세스에는 `kill`을 보내지 않는다 — 그 pid가 재사용됐을 수 있다.
    assert not finished.killed
    assert not list(tmp_path.glob("*.mp4"))


# --- 정지 프레임 (#27, #163) -----------------------------------------------------


def test_representative_frames_sit_in_the_middle_of_each_scene() -> None:
    """경계 프레임은 어느 장면을 고른 것인지 화면에서 구분되지 않는다."""
    aligned = align(scenes_with(2.5, 3.0, 1.0), fps=30)

    assert aligned.frame_spans == ((0, 75), (75, 165), (165, 195))
    assert video_renderer.representative_frames(aligned) == (37, 120, 180)


def test_preview_rejects_a_scene_index_out_of_range(tmp_path: Path) -> None:
    with pytest.raises(RenderError, match="범위를 벗어났다"):
        video_renderer.preview(
            project_with(), scenes_with(1.0, 1.0), run_dir=tmp_path,
            out_dir=tmp_path / "frames", indices=[5],
        )


def test_preview_rejects_a_draft_scene_list(tmp_path: Path) -> None:
    """확정 상태만 받는다 — 길이가 없는 초안으로 그린 그림은 렌더 결과와 다르다."""
    draft = {"schema_version": 1, "type": "quiz",
             "scenes": [{"role": "hook", "text": "문구"}]}

    with pytest.raises(SchemaError):
        video_renderer.preview(
            project_with(), draft, run_dir=tmp_path, out_dir=tmp_path / "frames"
        )


def test_preview_names_every_frame_by_its_scene_index_and_makes_no_video(
    tmp_path: Path, stub_ffmpeg: Any
) -> None:
    """**순번이 아니라 장면 인덱스다.** 일부만 요청해도 파일명이 장면을 가리킨다. 최종 렌더
    경로는 돌지 않는다 (#27 완료 조건)."""
    frames = video_renderer.preview(
        project_with(), scenes_with(1.0, 1.0, 1.0, 1.0), run_dir=tmp_path,
        out_dir=tmp_path / "frames", indices=[1, 3],
    )

    assert sorted(frames) == [1, 3]
    assert [frames[1].name, frames[3].name] == ["scene-001.png", "scene-003.png"]
    assert stub_ffmpeg.render_count == 0
    assert not list(tmp_path.glob("*.mp4"))


# --- 실제 인코딩 (FFmpeg 필요) --------------------------------------------------


def probe(path: Path, entries: str) -> Any:
    completed = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", entries, "-of", "json", str(path)],
        capture_output=True, text=True, check=True,
    )
    return json.loads(completed.stdout)


def voice_track(run_dir: Path, *, offset_sec: float, total_sec: float) -> Path:
    """오프셋 하나에 짧은 톤을 놓은 합성 트랙. **진짜 `timeline`이 만든다.**"""
    segment = run_dir / "audio" / "seg-001.mp3"
    segment.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-t", "0.3", "-i",
         "sine=frequency=880:sample_rate=44100", str(segment)],
        check=True, capture_output=True,
    )
    track = run_dir / "voice.mp3"
    timeline.mix_voice_track(
        [timeline.Placement(audio=segment, offset_sec=offset_sec)], track, total_sec
    )
    return track


def encode(project: dict[str, Any], scenes: dict[str, Any], run_dir: Path) -> Path:
    """`render`가 만드는 것과 같은 인코딩 명령을 돌린다 — 영상 입력만 캡처 대신 단색이다."""
    aligned = align(scenes)
    chain = video_renderer.build_audio(project, scenes, timeline=aligned, run_dir=run_dir)
    size = f"{project['render']['width']}x{project['render']['height']}"
    command = encode_command(
        project, run_dir=run_dir, total_sec=aligned.total_sec,
        video_input=["-f", "lavfi", "-i", f"color=c=black:s={size}:r={FPS}"],
        video_chain="setsar=1", audio=chain,
    )
    subprocess.run(command, check=True, capture_output=True, stdin=subprocess.DEVNULL)
    return run_dir / OUTPUT_NAME


@needs_ffmpeg
def test_the_narration_starts_at_its_recorded_offset(tmp_path: Path) -> None:
    """자막(#17)과 장면 페이지가 같은 오프셋을 쓰므로 영상 안에서도 맞아야 한다. 오디오 스트림은
    정확히 하나이고 길이는 프레임 정렬 총 길이다."""
    scenes = scenes_with(1.0, 1.5, 1.0, narrated=(1,))
    total = align(scenes).total_sec
    offset = scenes["scenes"][1]["narration_offset"]
    voice_track(tmp_path, offset_sec=offset, total_sec=total)
    project = project_with(audio={"voice": "voice.mp3", "music": None, "sfx_volume": 1.0})

    output = encode(project, scenes, tmp_path)

    detected = subprocess.run(
        ["ffmpeg", "-v", "info", "-i", str(output), "-af",
         "silencedetect=noise=-40dB:duration=0.1", "-f", "null", "-"],
        capture_output=True, text=True,
    ).stderr
    onset = float(
        next(line for line in detected.splitlines() if "silence_end" in line)
        .split("silence_end:")[1]
        .split("|")[0]
    )
    assert onset == pytest.approx(offset, abs=1 / FPS)
    streams = probe(output, "stream=codec_type,codec_name")["streams"]
    assert sorted(item["codec_type"] for item in streams) == ["audio", "video"]
    duration = float(probe(output, "format=duration")["format"]["duration"])
    assert duration == pytest.approx(total, abs=1 / FPS)


@needs_ffmpeg
def test_the_beeps_and_the_answer_sound_land_on_their_cue_frames(tmp_path: Path) -> None:
    """효과음이 `audio_mix.cues`의 프레임에서 울린다 — 그 프레임이 v2 장면의 숫자 전환·정답
    등장과 같은지는 `test_v2_scenes.py`가 페이지에서 잰다 (#177)."""
    scenes = {
        "schema_version": 1, "type": "quiz",
        "scenes": [
            {"role": "countdown", "question_id": 1, "heading": "질문", "seconds": 2,
             "duration": 2.0, "sfx": "beep"},
            {"role": "answer", "question_id": 1, "heading": "질문", "text": "정답",
             "duration": 1.5, "sfx": "correct"},
        ],
    }
    aligned = align(scenes)
    cue_sec = [cue.frame / FPS for cue in audio_mix.cues(scenes, aligned.frame_spans, fps=FPS)]
    assert cue_sec == pytest.approx([0.0, 1.0, 2.0 + 4 / FPS])

    output = encode(project_with(), scenes, tmp_path)

    detected = subprocess.run(
        ["ffmpeg", "-v", "info", "-i", str(output), "-af",
         "silencedetect=noise=-50dB:duration=0.02", "-f", "null", "-"],
        capture_output=True, text=True,
    ).stderr
    onsets = [0.0] + [
        float(line.split("silence_end:")[1].split("|")[0])
        for line in detected.splitlines() if "silence_end" in line
    ]
    for cue in cue_sec:
        assert any(abs(onset - cue) <= 1 / FPS for onset in onsets), (cue, onsets)
