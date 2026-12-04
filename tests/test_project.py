"""`project.json` 초기 상태 — 이슈 #19의 완료 조건 중 렌더러 입력 계약 쪽 (PRD 7.10)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from shorts_maker import project
from shorts_maker.config import Config, load_config
from shorts_maker.schemas import SchemaError, validate_project
from shorts_maker.timeline import VOICE_TRACK
from shorts_maker.video_renderer import CANVAS_HEIGHT, CANVAS_WIDTH, FPS, OUTPUT_NAME

FINAL_SCENES: dict[str, Any] = {
    "schema_version": 1,
    "type": "quiz",
    "scenes": [
        {"role": "hook", "text": "훅", "duration": 2.5},
        {"role": "countdown", "duration": 3.0, "seconds": 3},
    ],
}


def config_of(tmp_path: Path, **overrides: Any) -> Config:
    """설정 파일이 없는 상태의 기본 설정. `search_from`을 주지 않으면 저장소의 config.yaml을
    읽어 테스트가 실행 위치에 좌우된다."""
    return load_config(overrides=overrides, search_from=tmp_path)


def test_the_initial_state_passes_its_own_schema(tmp_path: Path) -> None:
    content = project.build(FINAL_SCENES, config=config_of(tmp_path), run_dir=tmp_path)

    validate_project(content)


def test_the_render_section_is_the_format_spec(tmp_path: Path) -> None:
    """PRD 6.3의 규격이 그대로 들어간다. 렌더러가 읽는 값이다."""
    content = project.build(FINAL_SCENES, config=config_of(tmp_path), run_dir=tmp_path)

    assert content["render"] == {
        "width": CANVAS_WIDTH,
        "height": CANVAS_HEIGHT,
        "fps": FPS,
        "output": OUTPUT_NAME,
        "theme": "aurora",
        "cta_punch": "구독 · 좋아요",
        "cta_tail": "",
        "caption_onset_sec": 0.90,
        # 사람이 얹은 장면 편집 (#82). 생성 직후에는 비어 있고, 렌더러가 읽는 값이라
        # `review`와 달리 이 섹션에 있다.
        "scene_overrides": [],
    }
    assert (content["render"]["width"], content["render"]["height"]) == (1080, 1920)
    assert content["render"]["fps"] == 30


@pytest.mark.parametrize(
    ("fmt", "size", "output"),
    [(None, (1080, 1920), "final_short.mp4"), ("short", (1080, 1920), "final_short.mp4"),
     ("long", (1920, 1080), "final_long.mp4")],
)
def test_the_canvas_and_output_follow_the_scenes_format(
    tmp_path: Path, fmt: str | None, size: tuple[int, int], output: str
) -> None:
    """#150 — 형식은 `scenes.json`이 들고, 캔버스와 파일명은 렌더러의 표에서 온다."""
    scenes = FINAL_SCENES if fmt is None else FINAL_SCENES | {"format": fmt}

    render = project.build(scenes, config=config_of(tmp_path), run_dir=tmp_path)["render"]

    assert (render["width"], render["height"]) == size
    assert render["output"] == output


def test_the_render_settings_ride_through_the_project(tmp_path: Path) -> None:
    """**렌더러가 config를 다시 열지 않는다** (#20). 테마·cta 문구가 여기 없으면 앱(#29)이 편집한
    프로젝트와 CLI 렌더가 갈린다 (PRD 7.10). `render.theme`이 렌더에 닿는 자리가 여기다 (#177) —
    페이지에 그 테마가 넘어가는 것은 `test_v2_scenes.py`가 본다."""
    content = project.build(
        FINAL_SCENES,
        config=config_of(
            tmp_path,
            **{
                "render.theme": "mint",
                "render.cta_punch": "구독하기",
                "render.cta_tail": "내일도 한 문제",
            },
        ),
        run_dir=tmp_path,
    )

    assert content["render"]["theme"] == "mint"
    assert content["render"]["cta_punch"] == "구독하기"
    assert content["render"]["cta_tail"] == "내일도 한 문제"
    validate_project(content)


def test_the_d1_sections_are_gone(tmp_path: Path) -> None:
    """#177 — 배경·모션·자막 스타일·폰트 경로는 D1 그리기 코드만 읽었다. 새 프로젝트에 쓰지 않고,
    쓰면 스키마가 모르는 키로 거부한다 (옛 파일을 여는 길은 `load_project`의 `drop_retired`)."""
    content = project.build(FINAL_SCENES, config=config_of(tmp_path), run_dir=tmp_path)

    assert "background" not in content
    assert not {"caption_style", "font_path"} & set(content["render"])
    with pytest.raises(SchemaError):
        validate_project(content | {"background": {"kind": "preset", "value": "deep_navy"}})


def test_without_a_voice_track_the_audio_is_null(tmp_path: Path) -> None:
    """낭독 장면이 없으면 `voice.mp3`가 생성되지 않는다 (PRD 6.2 표)."""
    content = project.build(FINAL_SCENES, config=config_of(tmp_path), run_dir=tmp_path)

    assert content["audio"] == {
        "voice": None,
        # 배경음악도 기본은 없음이다 (PRD 8장) — 번들 음악이 없으므로 config 기본값이 `null`이고
        # 값 셋은 경로가 생길 때를 위해 항상 적힌다 (#35).
        "music": None,
        "music_volume": 0.30,
        "music_duck": 0.35,
        "music_duck_fade_sec": 0.25,
        "sfx_volume": 1.0,
        "voice_volume": 1.0,
    }


def test_the_track_gains_come_from_the_config(tmp_path: Path) -> None:
    """값이 config → `project.json` → 렌더러 한 방향으로 흐른다 (#23, #81, PRD 7.10).

    렌더러가 두 게인을 config에서 다시 읽으면 앱이 편집한 프로젝트와 CLI 렌더가 갈린다 —
    그 방향을 지키는지는 여기와 `test_audio_mix.py`가 함께 본다.
    """
    content = project.build(
        FINAL_SCENES,
        config=config_of(tmp_path, **{"audio.sfx_volume": 0.0, "audio.voice_volume": 0.4}),
        run_dir=tmp_path,
    )

    assert content["audio"]["sfx_volume"] == 0.0
    assert content["audio"]["voice_volume"] == 0.4


def test_the_music_settings_come_from_the_config(tmp_path: Path) -> None:
    """음악도 같은 한 방향을 지난다 (#35, PRD 7.10).

    **`project.build`가 옮겨 담지 않으면 렌더에 도달하지 않는다** — 렌더러는 config를 다시
    열지 않으므로, 경로만 config에 적고 여기를 지나지 않으면 음악이 조용히 빠진다.
    """
    content = project.build(
        FINAL_SCENES,
        config=config_of(
            tmp_path,
            **{
                "audio.music": "bgm/bed.mp3",
                "audio.music_volume": 0.5,
                "audio.music_duck": 0.2,
                "audio.music_duck_fade_sec": 0.4,
            },
        ),
        run_dir=tmp_path,
    )

    assert content["audio"]["music"] == "bgm/bed.mp3"
    assert content["audio"]["music_volume"] == 0.5
    assert content["audio"]["music_duck"] == 0.2
    assert content["audio"]["music_duck_fade_sec"] == 0.4
    validate_project(content)


def test_a_new_project_always_writes_the_voice_gain(tmp_path: Path) -> None:
    """**스키마에서는 선택이지만 여기서는 항상 쓴다** (#81). 선택인 것은 이 필드가 생기기 전에
    만들어진 run 디렉터리 때문이고, 새 프로젝트가 비워 두면 앱이 보여 줄 값이 파일마다 갈린다."""
    content = project.build(FINAL_SCENES, config=config_of(tmp_path), run_dir=tmp_path)

    assert "voice_volume" in content["audio"]


def test_an_existing_voice_track_is_referenced(tmp_path: Path) -> None:
    (tmp_path / VOICE_TRACK).write_bytes(b"audio")

    content = project.build(FINAL_SCENES, config=config_of(tmp_path), run_dir=tmp_path)

    assert content["audio"]["voice"] == VOICE_TRACK


def test_the_type_comes_from_the_scenes(tmp_path: Path) -> None:
    """이 모듈은 타입 이름을 모른다 — 장면이 들고 있는 값을 옮길 뿐이다."""
    content = project.build(FINAL_SCENES, config=config_of(tmp_path), run_dir=tmp_path)

    assert content["type"] == FINAL_SCENES["type"]


def test_the_scene_array_is_referenced_not_copied(tmp_path: Path) -> None:
    """같은 장면이 두 곳에 있으면 어느 쪽이 원본인지 모호해진다 (PRD 7.4.1)."""
    content = project.build(FINAL_SCENES, config=config_of(tmp_path), run_dir=tmp_path)

    assert content["scenes"] == "scenes.json"


def test_the_only_edit_state_section_is_review(tmp_path: Path) -> None:
    """앱이 소유하는 섹션은 `review` 하나다 (#28).

    테마·cta 문구는 편집 상태가 아니라 렌더러가 읽는 초기 상태라 `render` 안에
    있고(#20), 트랙별 볼륨도 같은 이유로 `audio`에 있다(#81). 여기 이름이 늘어나면 렌더러가
    읽지 않는 값이 하나 더 생겼다는 뜻이다 — 프리뷰 지문에서 빠지는 조건은 그것과 다르므로
    (`PREVIEW_BLIND_SECTIONS`는 "프레임에 닿지 않는 것"이다) 두 목록을 같이 움직이지 않는다.
    """
    content = project.build(FINAL_SCENES, config=config_of(tmp_path), run_dir=tmp_path)

    assert set(content) == {
        "schema_version",
        "type",
        "language",
        "scenes",
        "audio",
        "render",
        "review",
    }


def test_a_new_project_has_nothing_acknowledged_or_stale(tmp_path: Path) -> None:
    """생성 직후에는 사람이 확인한 것도 낡은 것도 없다."""
    content = project.build(FINAL_SCENES, config=config_of(tmp_path), run_dir=tmp_path)

    assert content["review"] == {"acknowledged": [], "stale": []}


def test_a_new_project_has_no_scene_overrides(tmp_path: Path) -> None:
    """생성 직후에는 사람이 얹은 편집이 없다 (#82)."""
    content = project.build(FINAL_SCENES, config=config_of(tmp_path), run_dir=tmp_path)

    assert content["render"]["scene_overrides"] == []


# --- 사람이 얹은 장면 편집 (#82) ---------------------------------------------


def with_overrides(tmp_path: Path, *overrides: dict[str, Any]) -> dict[str, Any]:
    content = project.build(FINAL_SCENES, config=config_of(tmp_path), run_dir=tmp_path)
    content["render"]["scene_overrides"] = list(overrides)
    return content


def test_a_scene_override_is_keyed_by_role_and_question_id(tmp_path: Path) -> None:
    """장면 인덱스로 잡으면 문제를 추가·삭제할 때 밀린다 (PRD 14.1)."""
    validate_project(with_overrides(tmp_path, {"role": "hook", "duration": 2.0}))
    validate_project(
        with_overrides(tmp_path, {"role": "answer", "question_id": 2, "duration": 4.0})
    )


def test_a_grouped_role_without_a_question_id_is_rejected(tmp_path: Path) -> None:
    """`question`·`countdown`·`answer`는 번호 없이 특정되지 않는다."""
    with pytest.raises(SchemaError) as failure:
        validate_project(with_overrides(tmp_path, {"role": "answer", "duration": 4.0}))

    assert "문제 번호" in str(failure.value)


def test_a_lone_role_with_a_question_id_is_rejected(tmp_path: Path) -> None:
    """`hook`·`cta`는 영상에 하나뿐이라 번호를 받지 않는다."""
    with pytest.raises(SchemaError):
        validate_project(
            with_overrides(tmp_path, {"role": "hook", "question_id": 1, "duration": 2.0})
        )


def test_a_countdown_duration_override_is_rejected(tmp_path: Path) -> None:
    """`duration`이 `seconds`와 같아야 하고 그 값은 콘텐츠가 소유한다 (확정 스펙 7.1).

    **UI에서 빼는 것만으로는 부족하다** — 손으로 고친 `project.json`도 열린다.
    """
    with pytest.raises(SchemaError) as failure:
        validate_project(
            with_overrides(
                tmp_path, {"role": "countdown", "question_id": 1, "duration": 2.0}
            )
        )

    assert "고칠 수 없다" in str(failure.value)


def test_an_override_that_lays_nothing_on_is_rejected(tmp_path: Path) -> None:
    """얹는 값이 없는 항목은 뜻이 없다. 조용히 통과시키면 앱의 버그가 파일에 남는다."""
    with pytest.raises(SchemaError):
        validate_project(with_overrides(tmp_path, {"role": "hook"}))


def test_two_overrides_for_the_same_scene_are_rejected(tmp_path: Path) -> None:
    """어느 값이 이기는지 모호해진다."""
    with pytest.raises(SchemaError) as failure:
        validate_project(
            with_overrides(
                tmp_path,
                {"role": "hook", "duration": 2.0},
                {"role": "hook", "duration": 3.0},
            )
        )

    assert "두 번" in str(failure.value)


def test_a_zero_duration_override_is_rejected(tmp_path: Path) -> None:
    """0프레임 장면은 다음 장면과 시작 시각이 같아져 오버레이 구간이 빈다."""
    with pytest.raises(SchemaError):
        validate_project(with_overrides(tmp_path, {"role": "hook", "duration": 0.0}))


# --- 자막 텍스트 (#83) --------------------------------------------------------


def test_a_scene_override_can_carry_a_caption_text(tmp_path: Path) -> None:
    """장면의 `text` 한 칸을 덮는다 — `scenes.json`은 건드리지 않는다 (확정 스펙 7.3)."""
    validate_project(with_overrides(tmp_path, {"role": "hook", "text": "고친 문구"}))


def test_an_empty_caption_text_is_rejected(tmp_path: Path) -> None:
    """빈 문구를 얹는 것은 뜻이 없다 — 앱은 그때 키를 지워 원래 문구로 돌아간다."""
    with pytest.raises(SchemaError):
        validate_project(with_overrides(tmp_path, {"role": "hook", "text": "  "}))


def test_the_two_edits_share_one_override_item(tmp_path: Path) -> None:
    """길이·문구가 같은 장면을 가리키므로 키가 두 벌 생기지 않는다 (PRD 14.1)."""
    validate_project(
        with_overrides(tmp_path, {"role": "hook", "duration": 2.0, "text": "고친 문구"})
    )


def test_an_overlay_is_no_longer_an_edit(tmp_path: Path) -> None:
    """#177에서 텍스트 오버레이를 지웠다 — 새로 쓰는 프로젝트에 얹으면 모르는 키다."""
    with pytest.raises(SchemaError):
        validate_project(
            with_overrides(tmp_path, {"role": "hook", "overlays": [{"id": "o1", "text": "x"}]})
        )


def test_the_captions_stale_list_is_optional(tmp_path: Path) -> None:
    """자막만 낡은 항목 (#83). 이 필드가 생기기 전의 run 디렉터리가 열려야 한다."""
    content = project.build(FINAL_SCENES, config=config_of(tmp_path), run_dir=tmp_path)
    assert "captions_stale" not in content["review"]
    validate_project(content)

    content["review"]["captions_stale"] = [1, 2]
    validate_project(content)

    content["review"]["captions_stale"] = [1, 1]
    with pytest.raises(SchemaError) as failure:
        validate_project(content)
    assert "중복된 번호" in str(failure.value)


def test_the_two_stale_lists_can_overlap(tmp_path: Path) -> None:
    """겹치면 강한 쪽(음성까지)이 화면에 서고, 지우는 것은 재생성(#77)이다."""
    content = project.build(FINAL_SCENES, config=config_of(tmp_path), run_dir=tmp_path)
    content["review"]["stale"] = [1]
    content["review"]["captions_stale"] = [1]

    validate_project(content)


def test_a_project_without_the_overrides_field_still_opens(tmp_path: Path) -> None:
    """이 필드가 생기기 전에 만들어진 run 디렉터리가 열려야 한다."""
    content = project.build(FINAL_SCENES, config=config_of(tmp_path), run_dir=tmp_path)
    del content["render"]["scene_overrides"]

    validate_project(content)


def test_the_timeline_stale_flag_is_optional(tmp_path: Path) -> None:
    """길이를 고친 적 없는 프로젝트에는 이 값이 없다 (#82)."""
    content = project.build(FINAL_SCENES, config=config_of(tmp_path), run_dir=tmp_path)
    validate_project(content)

    content["review"]["timeline_stale"] = True
    validate_project(content)


def test_a_draft_scene_list_is_rejected(tmp_path: Path) -> None:
    """초안을 가리키는 `project.json`은 열 수 없는 프로젝트다."""
    draft = {"schema_version": 1, "type": "quiz", "scenes": [{"role": "hook"}]}

    with pytest.raises(SchemaError):
        project.build(draft, config=config_of(tmp_path), run_dir=tmp_path)
