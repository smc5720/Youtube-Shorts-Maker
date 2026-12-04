"""HTML 렌더러(#174)의 렌더 시간을 잰다 → PRD 14.1 "새 렌더러".

출하 경로(`html_renderer.render`)를 그대로 지난다 — 브라우저 기동, 캡처, PNG → FFmpeg stdin,
오디오 체인, 임시 파일 교체까지 전부. 오디오는 낭독 없음(무음 트랙)이다.

길이는 두 형식의 최대치다.

- `short` — 후킹 3 + 5문제 × (질문 4 + 카운트다운 3 + 정답 3) + CTA 3 = 56초
- `long` — 후킹 3 + 30문제 × 10 + CTA 3 = 306초 (영상 스펙 v2 7.1과 같은 길이)

장면은 둘 중 하나다.

- `minimal` — 엔진의 검증용 최소 장면(`html/minimal.js`). 엔진 자체의 비용이다.
- `h-flow` — v2 시안의 가로 블록 `H-Flow`(15초 루프)를 한 레이어로 얹는다. 영상 스펙 v2 7.1이
  Electron(b1)으로 잰 것과 같은 장면이라 두 캡처 경로를 비교할 수 있다. 가로 전용이다.

    .venv/Scripts/python.exe tools/measure_html_render.py long minimal --runs 2
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))

from shorts_maker import html_renderer  # noqa: E402
from shorts_maker.video_renderer import CANVASES, FPS, align  # noqa: E402

QUESTIONS = {"short": 5, "long": 30}
H_FLOW = REPO / "docs" / "design" / "v2" / "video" / "claude-design" / "aurora-step3" / "H-Flow.dc.html"


def scenes_for(format_: str) -> dict:
    roles = ["hook"]
    for _ in range(QUESTIONS[format_]):
        roles += ["question", "countdown", "answer"]
    roles.append("cta")
    seconds = {"hook": 3.0, "question": 4.0, "countdown": 3.0, "answer": 3.0, "cta": 3.0}
    # 확정 검증을 지나는 가장 작은 장면. 최소 장면은 `role` 글자만 그리므로 역할 이름은 그대로 싣되,
    # 역할별 필수 필드를 피하려고 스키마상 역할은 hook으로 둔다.
    scenes = [{"role": "hook", "text": role, "duration": seconds[role]} for role in roles]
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
            "cta_punch": "",
            "cta_tail": "",
            "caption_onset_sec": 0.9,
        },
    }


def h_flow_page(directory: Path) -> Path:
    """`H-Flow`를 한 레이어로 그리는 페이지. 엔진(`engine.js`)은 출하본을 그대로 싣는다."""
    source = H_FLOW.read_text(encoding="utf-8")
    helmet = re.search(r"<helmet>\s*<style>(.*?)</style>\s*</helmet>", source, re.S).group(1)
    helmet = re.sub(r"@font-face\{[^}]*\}", "", helmet)
    body = re.search(r"</helmet>(.*)</x-dc>", source, re.S).group(1)
    engine = (html_renderer.PAGE.parent / "engine.js").as_uri()
    page = directory / "h-flow.html"
    page.write_text(
        '<!doctype html><html lang="ko"><head><meta charset="utf-8"><style>'
        f"{helmet} html,body{{margin:0;overflow:hidden}} #stage{{position:relative;"
        'font-family:"Pretendard"}</style></head><body><div id="stage"></div>'
        f'<script src="{engine}"></script><script>'
        f"window.drawScenes = (stage, p) => {{ const d = document.createElement('div');"
        f" d.innerHTML = {json.dumps(body)}; stage.appendChild(d);"
        " const last = p.scenes[p.scenes.length - 1];"
        " return [{ node: d, from: 0, to: last.start + last.frames }]; };"
        "</script></body></html>",
        encoding="utf-8",
    )
    return page


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("format", choices=sorted(QUESTIONS))
    parser.add_argument("scene", choices=["minimal", "h-flow"])
    parser.add_argument("--runs", type=int, default=1)
    args = parser.parse_args()
    if args.scene == "h-flow" and args.format != "long":
        parser.error("h-flow는 가로 시안이다 — long과 함께 쓴다")

    scenes, project = scenes_for(args.format), project_for(args.format)
    timeline = align(scenes)
    with tempfile.TemporaryDirectory() as tmp:
        if args.scene == "h-flow":
            html_renderer.PAGE = h_flow_page(Path(tmp))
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
                        "scene": args.scene,
                        "frames": timeline.total_frames,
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
