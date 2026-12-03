"""롱폼 최대 길이의 렌더 시간을 잰다 (#115 완료 조건 → 확정 스펙 7장).

#108이 채택한 렌더 경로(b1: Electron 오프스크린 → FFmpeg stdin)로, v2 시안의 가로 블록 `H-Flow`를
롱폼 최대 길이(30문제)만큼 시킹해 mp4로 인코딩한다. 인코더 설정은 출하 렌더러와 같다
(libx264 crf 20, yuv420p, aac 192k). 오디오는 #108처럼 같은 길이의 사인파 대역이다.

장면은 #135의 실제 타임라인이 아니라 시안의 15초 루프 블록이 반복되는 것이다. 프레임당 비용을 정하는
요소(DOM, 그라디언트, 링의 그림자 필터, 글로우)는 실제 장면과 같다. 길이는 실제 롱폼 최대에
맞춘다 — 후킹 + 30 × (질문 + 카운트다운 + 정답) + CTA.

Electron은 스파이크 #108 하네스의 것(`docs/spikes/108-render-engine/node_modules`)을 쓴다 —
먼저 그 디렉터리에서 `npm ci`를 한다.

    .venv/Scripts/python docs/design/v2/video/compare/longform.py [실행 횟수]
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from render import HERE, font_faces, split  # noqa: E402

REPO = HERE.parents[4]
ELECTRON = REPO / "docs" / "spikes" / "108-render-engine" / "node_modules" / "electron" / "dist" / "electron.exe"
sys.path.insert(0, str(REPO / "docs" / "spikes" / "108-render-engine"))
from common import ffmpeg_bin  # noqa: E402

FPS = 30
# 롱폼 최대: 30문제(quiz_file.QUESTION_RANGES). 한 문제는 질문 4.0 + 카운트다운 3.0 + 정답 3.0초
# (브리프 2장의 목표치), 후킹·CTA는 각 3.0초.
QUESTIONS = 30
SECONDS = 3.0 + QUESTIONS * (4.0 + 3.0 + 3.0) + 3.0
WORKERS = 4


def main() -> int:
    runs = int(sys.argv[1]) if len(sys.argv) > 1 else 1
    flow = HERE.parent / "claude-design" / "aurora-step3" / "H-Flow.dc.html"
    out = HERE / "out" / "longform"
    out.mkdir(parents=True, exist_ok=True)
    frames = round(SECONDS * FPS)
    results = []
    with tempfile.TemporaryDirectory() as tmp:
        helmet, body, _ = split(flow.read_text(encoding="utf-8"))
        page = Path(tmp) / "flow.html"
        page.write_text('<!doctype html><html lang="ko"><head><meta charset="utf-8"><style>'
                        + font_faces() + helmet + "html,body{margin:0;overflow:hidden}</style></head>"
                        + f"<body>{body}</body></html>", encoding="utf-8")
        voice = Path(tmp) / "voice.mp3"
        subprocess.run([ffmpeg_bin(), "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi",
                        "-i", f"sine=f=220:sample_rate=48000:duration={SECONDS}",
                        "-c:a", "libmp3lame", "-b:a", "128k", str(voice)], check=True, stdin=subprocess.DEVNULL)
        for i in range(runs):
            mp4 = out / f"longform-{i + 1}.mp4"
            command = [ffmpeg_bin(), "-hide_banner", "-loglevel", "error", "-y",
                       "-f", "rawvideo", "-pix_fmt", "bgra", "-s", "1920x1080", "-r", str(FPS), "-i", "-",
                       "-i", str(voice), "-map", "0:v", "-map", "1:a",
                       "-c:v", "libx264", "-crf", "20", "-pix_fmt", "yuv420p", "-r", str(FPS),
                       "-c:a", "aac", "-b:a", "192k", "-t", f"{frames / FPS:.6f}", "-movflags", "+faststart", str(mp4)]
            job = Path(tmp) / "job.json"
            job.write_text(json.dumps(dict(page=str(page), width=1920, height=1080, fps=FPS, frames=frames,
                                           command=command, workers=WORKERS)), encoding="utf-8")
            t0 = time.perf_counter()
            proc = subprocess.run([str(ELECTRON), str(HERE / "longform" / "main.js"), str(job)],
                                  capture_output=True, text=True, encoding="utf-8", stdin=subprocess.DEVNULL)
            wall = time.perf_counter() - t0
            if proc.returncode != 0:
                raise SystemExit(f"실패({proc.returncode}): {proc.stderr[-2000:]}")
            r = json.loads(proc.stdout.strip().splitlines()[-1])
            r.update(wall_s=round(wall, 1), video_s=SECONDS, realtime_ratio=round(SECONDS / wall, 2),
                     mp4_mb=round(mp4.stat().st_size / 2**20, 1))
            results.append(r)
            print(json.dumps(r, ensure_ascii=False), flush=True)
    (out / "results.json").write_text(json.dumps(dict(cpu=os.cpu_count(), runs=results), indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
