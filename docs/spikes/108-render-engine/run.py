"""스파이크 #108 하네스 진입점.

    .venv\\Scripts\\python.exe docs\\spikes\\108-render-engine\\run.py [후보...] [--runs 2]

후보마다 세 번 렌더한다.
1. 시간 측정 렌더 두 번 — 벽시계 시간, 그리고 두 결과의 디코드 프레임 MD5 비교(결정성)
2. 마커 렌더 한 번 — 좌상단 마커로 장면 경계 프레임이 align()과 일치하는지

결과는 results.json에 후보 단위로 덮어쓰고, 비교 프레임은 frames/에 PNG로 남긴다.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import subprocess
import sys
import time
from pathlib import Path

import common

RESULTS = common.SPIKE_DIR / "results.json"
ELECTRON = common.SPIKE_DIR / "node_modules" / "electron" / "dist" / "electron.exe"


def run_b1(out: Path, marker: bool, mode: str = "capture", frame_rate: int = 240,
           deterministic: bool = True, workers: int = 4) -> dict:
    """채택 구성 — rAF 두 번 뒤 capturePage + 결정성 스위치 + 창 4개 + 첫 캡처 버림.

    다른 조합이 왜 탈락했는지는 b1_variants.py(→ b1-variants.json)가 재현한다.
    """
    spec = common.load_spec()
    job = {
        "timeline": str(common.write_timeline_json()),
        "command": common.rawpipe_command(spec, out, "bgra"),
        "marker": marker,
        "mode": mode,
        "frameRate": frame_rate,
        "deterministic": deterministic,
        "workers": workers,
    }
    job_path = common.WORK / f"b1-job-{out.stem}.json"
    job_path.write_text(json.dumps(job), encoding="utf-8")
    proc = subprocess.run(
        [str(ELECTRON), str(common.SPIKE_DIR / "b1_electron" / "main.js"), str(job_path)],
        capture_output=True, text=True, encoding="utf-8", stdin=subprocess.DEVNULL,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"b1 실패({proc.returncode}): {proc.stderr[-2000:]}")
    return json.loads(proc.stdout.strip().splitlines()[-1])


def run_b1_paint(out: Path, marker: bool) -> dict:
    """반례 — 시킹 직후 paint 이벤트, 결정성 스위치 없음. 빠르지만 늦은 그림이 섞인다."""
    return run_b1(out, marker, mode="paint", deterministic=False, workers=1)


def _module(name: str):
    import importlib

    return importlib.import_module(name)


CANDIDATES = {
    "a": lambda out, marker: _module("a_ffmpeg").render(out, marker),
    "b1": run_b1,
    "b1-paint": run_b1_paint,
    "b2": lambda out, marker: _module("b2_playwright").render(out, marker),
    "c": lambda out, marker: _module("c_skia").render(out, marker),
    "d": lambda out, marker: _module("d_remotion").render(out, marker),
}


def measure(name: str, runs: int) -> dict:
    spec = common.load_spec()
    common.WORK.mkdir(exist_ok=True)
    common.voice_path()
    expected = common.total_frames(spec)
    record: dict = {"candidate": name, "expected_frames": expected, "runs": []}

    hashes = []
    for k in range(runs):
        out = common.WORK / f"{name}-run{k + 1}.mp4"
        out.unlink(missing_ok=True)
        t0 = time.perf_counter()
        detail = CANDIDATES[name](out, False)
        wall = time.perf_counter() - t0
        frames = common.probe_frames(out)
        hashes.append(common.frame_hashes(out))
        record["runs"].append({"wall_sec": round(wall, 2), "frames": frames,
                               "bytes": out.stat().st_size, "detail": detail})
        print(f"[{name}] run{k + 1}: {wall:.2f}s, {frames} frames", flush=True)

    if len(hashes) >= 2:
        differing = [i for i, (x, y) in enumerate(zip(hashes[0], hashes[1])) if x != y]
        record["determinism"] = {
            "identical": not differing and len(hashes[0]) == len(hashes[1]),
            "differing_frames": len(differing),
            "first_differing": differing[:10],
        }

    marked = common.WORK / f"{name}-marker.mp4"
    marked.unlink(missing_ok=True)
    CANDIDATES[name](marked, True)
    record["boundaries"] = common.check_boundaries(marked, spec)
    record["samples"] = common.export_samples(common.WORK / f"{name}-run1.mp4", name)
    print(f"[{name}] determinism={record.get('determinism')} boundaries_ok={record['boundaries']['ok']}",
          flush=True)
    return record


def environment() -> dict:
    ffmpeg_version = subprocess.run([common.ffmpeg_bin(), "-version"], capture_output=True, text=True,
                                    stdin=subprocess.DEVNULL).stdout.splitlines()[0]
    return {
        "os": platform.platform(),
        "cpu": platform.processor(),
        "logical_cpus": os.cpu_count(),
        "python": sys.version.split()[0],
        "ffmpeg": ffmpeg_version,
        "measured_at": time.strftime("%Y-%m-%d"),
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("candidates", nargs="*", default=["a", "b1", "b2", "c"])
    parser.add_argument("--runs", type=int, default=2)
    args = parser.parse_args()

    results = json.loads(RESULTS.read_text(encoding="utf-8")) if RESULTS.exists() else {"candidates": {}}
    results["environment"] = environment()
    for name in args.candidates:
        results["candidates"][name] = measure(name, args.runs)
        RESULTS.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    sys.path.insert(0, str(common.SPIKE_DIR))
    main()
