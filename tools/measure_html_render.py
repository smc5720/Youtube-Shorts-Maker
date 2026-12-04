"""HTML 렌더러의 렌더 시간을 잰다 → PRD 14.1 "새 렌더러" (#174, 실제 타임라인 #176).

출하 경로(`html_renderer.render`)를 그대로 지난다 — 브라우저 기동, 캡처, PNG → FFmpeg stdin,
오디오 체인, 임시 파일 교체까지 전부. 오디오는 낭독 없음(무음 트랙)이다.

장면은 **실제 타임라인**이다: hook → [question → countdown → answer] × N → cta를 장면 템플릿이
만드는 필드(`heading`·`choices`·`correct_choice`·`caption`, `types/quiz/scene_template.py`) 그대로
v2 장면 스크립트(`html/scenes.js`)가 그린다. 세 블록마다 하나가 보기 넷인 보기형이다. 길이는 두
형식의 최대치다.

- `short` — 후킹 3 + 5문제 × (질문 4 + 카운트다운 3 + 정답 3) + CTA 3 = 56초 (세로)
- `long` — 후킹 3 + 30문제 × 10 + CTA 3 = 306초 (가로, 영상 스펙 v2 7.1과 같은 길이)

    .venv/Scripts/python.exe tools/measure_html_render.py long --runs 2
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))

from shorts_maker import html_renderer  # noqa: E402
from shorts_maker.video_renderer import CANVASES, FPS, align  # noqa: E402

QUESTIONS = {"short": 5, "long": 30}
SECONDS = {"hook": 3.0, "question": 4.0, "countdown": 3, "answer": 3.0, "cta": 3.0}

SUBJECTIVE = [
    ("대한민국에서 가장 높은 산으로 제주도 한가운데에 솟아 있는 산의 이름은?", "한라산",
     "해발 1947미터로 남한에서 가장 높고 정상에는 백록담이라는 화구호가 있습니다"),
    ("빛이 진공에서 1초 동안 나아가는 거리는 대략 몇 킬로미터일까요?", "약 30만 킬로미터",
     "정확히는 초속 299792킬로미터입니다"),
]
CHOICE = ("태양계에서 가장 큰 행성은?", "목성", "지름이 지구의 약 11배다", ["수성", "목성", "토성", "해왕성"])


def block(number: int) -> list[dict]:
    if number % 3 == 2:
        question, answer, caption, choices = CHOICE
    else:
        (question, answer, caption), choices = SUBJECTIVE[number % 3], None
    shared: dict = {"question_id": number + 1, "heading": question}
    if choices:
        shared["choices"] = choices
    final = {"role": "answer", **shared, "text": answer, "caption": caption, "duration": SECONDS["answer"]}
    if choices:
        final["correct_choice"] = choices.index(answer)
    return [
        {"role": "question", **shared, "text": question, "duration": SECONDS["question"]},
        {"role": "countdown", **shared, "seconds": SECONDS["countdown"],
         "duration": float(SECONDS["countdown"])},
        final,
    ]


def scenes_for(format_: str) -> dict:
    scenes = [{"role": "hook", "kicker": "상식 퀴즈", "text": "상식 고수만 다 맞히는 퀴즈",
               "duration": SECONDS["hook"]}]
    for number in range(QUESTIONS[format_]):
        scenes += block(number)
    scenes.append({"role": "cta", "text": "몇 개 맞혔는지 댓글로 남겨 주세요!", "duration": SECONDS["cta"]})
    return {"schema_version": 1, "type": "quiz", "format": format_, "scenes": scenes}


def project_for(format_: str) -> dict:
    canvas = CANVASES[format_]
    return {
        "schema_version": 1,
        "type": "quiz",
        "language": "ko",
        "scenes": "scenes.json",
        "background": {"kind": "preset", "value": "deep_navy"},
        "audio": {"voice": None, "music": None, "sfx_volume": 1.0},
        "render": {
            "width": canvas.width,
            "height": canvas.height,
            "fps": FPS,
            "output": canvas.output,
            "caption_style": "impact_yellow",
            "font_path": None,
            "theme": "aurora",
            "cta_punch": "구독 · 좋아요",
            "cta_tail": "",
            "caption_onset_sec": 0.9,
        },
    }


def mp4_frames(path: Path) -> int:
    """mp4에 실제로 든 영상 프레임 수 — `align()` 총 프레임과 같아야 한다(#176 완료 조건)."""
    completed = subprocess.run(
        ["ffprobe", "-v", "error", "-count_frames", "-select_streams", "v:0",
         "-show_entries", "stream=nb_read_frames", "-of", "csv=p=0", str(path)],
        capture_output=True, text=True, check=True,
    )
    return int(completed.stdout.strip())


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("format", choices=sorted(QUESTIONS))
    parser.add_argument("--runs", type=int, default=1)
    args = parser.parse_args()

    scenes, project = scenes_for(args.format), project_for(args.format)
    timeline = align(scenes)
    with tempfile.TemporaryDirectory() as tmp:
        for run in range(args.runs):
            run_dir = Path(tmp) / f"run-{run + 1}"
            run_dir.mkdir()
            started = time.perf_counter()
            output = html_renderer.render(project, scenes, run_dir=run_dir)
            wall = time.perf_counter() - started
            print(
                json.dumps(
                    {
                        "format": args.format,
                        "frames": timeline.total_frames,
                        "mp4_frames": mp4_frames(output),
                        "video_sec": round(timeline.total_sec, 1),
                        "wall_sec": round(wall, 1),
                        "realtime_ratio": round(timeline.total_sec / wall, 2),
                        "mp4_mb": round(output.stat().st_size / 2**20, 1),
                        "layout": html_renderer.RENDER_LAYOUT,
                        "cpu": os.cpu_count(),
                    },
                    ensure_ascii=False,
                ),
                flush=True,
            )
    return 0


if __name__ == "__main__":
    sys.exit(main())
