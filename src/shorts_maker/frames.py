"""run 디렉터리의 장면별 정지 프레임을 PNG로 남긴다 (#163).

편집 앱을 얼리면서(PRD 14.1 "편집 앱") 앱이 주던 것 중 남긴 하나가 **렌더한 화면을 장면마다
눈으로 확인하는 것**이다. Claude Code 사용자는 이미지를 직접 읽으므로 파일로 남기면 넘침·
겹침을 인코딩 없이 확인할 수 있다.

- **프리뷰 경로를 새로 만들지 않는다.** 그림은 `video_renderer.preview`가 만들고, 그것은 최종
  렌더와 배경·오버레이를 `_video_stage` 하나에서 함께 받는다 — 여기서 그린 것이 mp4에 나오는
  것이다. FFmpeg 프로세스도 요청당 하나다 (`docs/spikes/27-preview-frames.md`).
- **타입을 모른다.** 이어 돌리기(#36)와 같이 `scenes.json`·`project.json`만 읽는다. 형식(쇼츠·
  롱폼)도 `scenes.json`의 `format` 칸이 정하므로 인자가 없다.
- **이전 프레임은 새 프레임이 다 만들어진 뒤에 바꿔 끼운다.** 장면 수가 줄어든 run에서 옛
  `scene-010.png`가 남으면 지금 영상에 없는 장면을 확인하게 되고, 실패한 호출이 옛 프레임을
  먼저 지우면 확인할 것이 없어진다.
"""

from __future__ import annotations

import logging
import shutil
from pathlib import Path

from . import PACKAGE_LOGGER, video_renderer
from .schemas.project import PROJECT_SCHEMA, load_project
from .schemas.scenes import SCENES_SCHEMA, load_scenes

LOGGER = logging.getLogger(f"{PACKAGE_LOGGER}.frames")

FRAMES_DIR = "frames"
"""run 디렉터리 안의 출력 자리. 파일명은 `video_renderer.PREVIEW_NAME`(`scene-000.png`)이다."""

REQUIRED = (SCENES_SCHEMA.name, PROJECT_SCHEMA.name)
"""프레임을 그리는 데 필요한 산출물. 장면 길이는 확정 `scenes.json`에서, 배경·자막 스타일·
fps는 `project.json`에서 온다 — 사람이 얹은 `render.scene_overrides`도 그쪽에 산다."""


class FramesError(Exception):
    """프레임을 뽑을 수 없는 디렉터리다. run 디렉터리가 아니거나 필요한 산출물이 없다."""


def check(run_dir: Path) -> None:
    """뽑을 수 있는 디렉터리인지 본다. **없는 것을 전부 모아서 말한다** (`resume.check`와 같다).

    `--format all`의 상위 디렉터리는 run이 아니다 — 편마다 하위 디렉터리를 가리키라고 말한다.
    """
    if not run_dir.is_dir():
        raise FramesError(f"{run_dir}는 디렉터리가 아니다 — run 디렉터리를 지정한다")

    missing = [name for name in REQUIRED if not (run_dir / name).is_file()]
    if not missing:
        return

    parts = sorted(
        child.name
        for child in run_dir.iterdir()
        if child.is_dir() and (child / SCENES_SCHEMA.name).is_file()
    )
    if parts:
        raise FramesError(
            f"{run_dir}는 나눈 실행(--format all)의 상위 디렉터리다 — 편마다 하위 디렉터리를 "
            f"지정한다: {', '.join(parts)}"
        )
    raise FramesError(
        f"{run_dir}에 {', '.join(missing)}이 없다 — 실패한 run이면 --resume으로 먼저 이어 돌린다"
    )


def extract(run_dir: Path) -> dict[int, Path]:
    """장면마다 대표 프레임(장면 한가운데) PNG를 `run_dir/frames/`에 쓴다.

    Returns:
        `{장면 인덱스: PNG 경로}`. 장면 전부다.

    Raises:
        FramesError: run 디렉터리가 아니거나 필요한 산출물이 없을 때.
        SchemaError: `scenes.json`이 확정 상태가 아니거나 `project.json`이 계약을 어겼을 때.
        RenderError: FFmpeg가 없거나 실패했을 때.
    """
    check(run_dir)
    scenes = load_scenes(run_dir / SCENES_SCHEMA.name)
    project = load_project(run_dir / PROJECT_SCHEMA.name)

    target = run_dir / FRAMES_DIR
    staging = run_dir / f"{FRAMES_DIR}.tmp"
    shutil.rmtree(staging, ignore_errors=True)
    try:
        produced = video_renderer.preview(
            project, scenes, run_dir=run_dir, out_dir=staging
        )
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise

    shutil.rmtree(target, ignore_errors=True)
    staging.replace(target)
    frames = {index: target / path.name for index, path in produced.items()}
    LOGGER.info("정지 프레임 %d장 — %s", len(frames), target)
    return frames
