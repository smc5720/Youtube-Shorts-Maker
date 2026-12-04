"""run 없이 편집 중인 콘텐츠의 장면 정지 프레임을 찍는다 (#205, 앱 스펙 9.5·10.2).

새 앱은 장면을 그리지 않는다 — 미리 보기·테마 타일·결과 썸네일은 백엔드가 장면 페이지로 찍은 그림이다.
`--frames`(#163)는 이미 만든 run을 가리키므로 저장하지 않은 편집을 찍지 못한다. 이 모듈이 그 길이다.

- **타입을 모른다.** 트리 → 편 나누기는 `ShortsType.content_parts`, 장면은 `scene_template`이 만든다.
  형식은 파이프라인처럼 `with_format`으로 얹는다.
- **낭독 길이를 모른다.** 프레임 한 장에 오디오가 필요 없으므로 장면 길이는 목표치(`target_duration`,
  고정 장면은 `duration`)다. 대표 프레임은 장면 한가운데라(`representative_frames`) **만든 영상의
  `--frames`와 시각이 조금 다를 수 있다** — 같은 장면·같은 길이면 픽셀이 같다는 것을 테스트가 지킨다.
- **같은 입력이면 다시 찍지 않는다.** 페이지 하나를 여는 데 0.7~1.9초(#174)라, 편마다 장면·설정의
  지문으로 디렉터리를 정하고 다 찍힌 디렉터리는 그대로 돌려준다. 앱이 한 글자를 고치면 그 편만
  다시 찍힌다. 지우는 것은 출력 자리를 소유한 쪽(`api`)의 몫이다.
"""

from __future__ import annotations

import hashlib
import json
import shutil
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

from . import assets, html_renderer
from .project import render_settings
from .schemas.scenes import validate_scenes, with_format
from .shorts_types import ShortsType, part_names
from .video_renderer import PREVIEW_NAME, canvas_for

if TYPE_CHECKING:
    from .config import Config

DONE = ".done"
"""다 찍힌 디렉터리의 표시. 중간에 끊긴 디렉터리를 다 찍힌 것으로 돌려주지 않는다."""

THEME_TILE_ROLE = "answer"
"""테마 타일로 찍는 장면 — 첫 정답 장면. 카드·정답 박스·글로우가 한 장에 다 나와 테마 색이 가장 잘 보인다."""


def content_stills(
    shorts_type: ShortsType,
    data: Any,
    *,
    config: Config,
    video_format: str,
    out_root: Path,
    theme: str | None = None,
) -> list[dict[str, Any]]:
    """편집 중인 트리 → 편마다 장면 PNG.

    Returns:
        편 목록. 편마다 `name`(`long`·`short-01`…, CLI의 하위 run 이름과 같다), `format`, `scenes`
        (`index`·`role`·`question_id`(있으면)·`path`). 묶음 제목에 쓰는 문제 번호는 `question_id`이고
        **파일 번호다**(앱 스펙 8.6) — 영상 안의 순번은 앱이 편 안의 순서로 센다.

    Raises:
        ContentFileError: 장면을 그릴 수 없는 위반이 있을 때(문제 수 범위는 넘긴다).
        ValueError: 모르는 형식·테마.
        RenderError: 장면 페이지가 실패했을 때.
    """
    split = shorts_type.content_parts(data, config=config, video_format=video_format, preview=True)
    result = []
    for name, part in zip(part_names(split), split.parts):
        scenes = _scenes(shorts_type, part.authored.content, part.video_format, config=config)
        project = _project(scenes, config=config, theme=theme)
        directory = _shoot(project, scenes, out_root=out_root)
        result.append(
            {
                "name": name,
                "format": part.video_format,
                "scenes": [
                    {
                        "index": index,
                        "role": scene["role"],
                        **({"question_id": scene["question_id"]} if "question_id" in scene else {}),
                        "path": str(directory / PREVIEW_NAME.format(index=index)),
                    }
                    for index, scene in enumerate(scenes["scenes"])
                ],
            }
        )
    return result


def theme_stills(
    shorts_type: ShortsType,
    data: Any,
    *,
    config: Config,
    video_format: str,
    out_root: Path,
) -> list[dict[str, Any]]:
    """테마마다 대표 장면 한 장 (앱 스펙 9.5 — 테마 타일). 첫 편의 첫 정답 장면이다(`THEME_TILE_ROLE`).

    Returns:
        `assets.theme_presets` 순서의 `{theme, label, path}` 목록.
    """
    split = shorts_type.content_parts(data, config=config, video_format=video_format, preview=True)
    part = split.parts[0]
    scenes = _scenes(shorts_type, part.authored.content, part.video_format, config=config)
    roles = [scene["role"] for scene in scenes["scenes"]]
    index = roles.index(THEME_TILE_ROLE) if THEME_TILE_ROLE in roles else 0
    labels = assets.theme_labels()
    tiles = []
    for theme in labels:
        project = _project(scenes, config=config, theme=theme)
        directory = _shoot(project, scenes, out_root=out_root, indices=(index,))
        tiles.append(
            {
                "theme": theme,
                "label": labels[theme],
                "path": str(directory / PREVIEW_NAME.format(index=index)),
            }
        )
    return tiles


def settled(scenes: Mapping[str, Any]) -> dict[str, Any]:
    """초안 장면에 목표 길이를 `duration`으로 얹은 사본 — 정지 프레임이 쓰는 길이다.

    Raises:
        ValueError: 길이도 목표 길이도 없는 장면이 있을 때(장면 템플릿의 결함).
    """
    filled = []
    for index, scene in enumerate(scenes["scenes"]):
        duration = scene.get("duration", scene.get("target_duration"))
        if duration is None:
            raise ValueError(f"scenes[{index}]: duration도 target_duration도 없다")
        filled.append({**scene, "duration": float(duration)})
    return {**scenes, "scenes": filled}


def _scenes(
    shorts_type: ShortsType, content: Mapping[str, Any], video_format: str, *, config: Config
) -> dict[str, Any]:
    draft = with_format(shorts_type.scene_template(content, config=config), video_format)
    validate_scenes(draft)
    return settled(draft)


def _project(scenes: Mapping[str, Any], *, config: Config, theme: str | None) -> dict[str, Any]:
    render = render_settings(config, canvas_for(scenes))
    if theme is not None:
        if theme not in assets.theme_names():
            raise ValueError(
                f"모르는 테마다: {theme!r}. 쓸 수 있는 테마: {', '.join(assets.theme_names())}"
            )
        render["theme"] = theme
    return {"render": render}


def _shoot(
    project: Mapping[str, Any],
    scenes: Mapping[str, Any],
    *,
    out_root: Path,
    indices: Sequence[int] | None = None,
) -> Path:
    """지문 디렉터리에 찍는다. 이미 다 찍혀 있으면 찍지 않는다."""
    signature = hashlib.sha256(
        json.dumps(
            {"project": project, "scenes": scenes, "indices": indices},
            sort_keys=True, ensure_ascii=False,
        ).encode("utf-8")
    ).hexdigest()[:20]
    directory = out_root / signature
    if (directory / DONE).is_file():
        return directory
    shutil.rmtree(directory, ignore_errors=True)
    html_renderer.stills(project, scenes, out_dir=directory, indices=indices)
    (directory / DONE).write_text("", encoding="utf-8")
    return directory
