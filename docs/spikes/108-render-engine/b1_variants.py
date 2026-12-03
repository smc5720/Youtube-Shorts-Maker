"""후보 (b1)의 캡처 방식 변형 비교 — 어느 조합이 결정적이고 경계가 맞는가.

    .venv\\Scripts\\python.exe docs\\spikes\\108-render-engine\\b1_variants.py

변형마다 세 번 렌더한다: 마커 없이 두 번(캡처한 **원본 비트맵**의 SHA-1을 프레임별로 비교 —
mp4로 비교하면 H.264 참조 프레임을 타고 차이 하나가 뒤 프레임 전부로 번진다), 마커로 한 번
(장면 경계). 결과는 b1-variants.json.
"""

from __future__ import annotations

import json
import subprocess
import sys
import time

import common
import run

VARIANTS = [
    # (이름, mode, deterministic 스위치, 창 수)
    ("paint", "paint", False, 1),
    ("paint-raf", "paint-raf", False, 1),
    ("capture", "capture", False, 1),
    ("paint-raf+det", "paint-raf", True, 1),
    ("capture+det", "capture", True, 1),
    ("capture+det x4", "capture", True, 4),
    ("capture-direct+det", "capture-direct", True, 1),
    ("capture-direct+det x4", "capture-direct", True, 4),
]


def electron(job: dict, name: str) -> tuple[dict, float]:
    path = common.WORK / f"variant-{name}.json"
    path.write_text(json.dumps(job), encoding="utf-8")
    t0 = time.perf_counter()
    proc = subprocess.run([str(run.ELECTRON), str(common.SPIKE_DIR / "b1_electron" / "main.js"), str(path)],
                          capture_output=True, text=True, encoding="utf-8", stdin=subprocess.DEVNULL)
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr[-2000:])
    return json.loads(proc.stdout.strip().splitlines()[-1]), time.perf_counter() - t0


def main() -> None:
    spec = common.load_spec()
    timeline = str(common.write_timeline_json())
    results = []
    for name, mode, deterministic, workers in VARIANTS:
        slug = name.replace(" ", "").replace("+", "_")
        base = {"timeline": timeline, "mode": mode, "frameRate": 240, "deterministic": deterministic,
                "workers": workers, "hashes": True}
        hashes, walls = [], []
        for k in (1, 2):
            out = common.WORK / f"variant-{slug}-{k}.mp4"
            detail, wall = electron({**base, "marker": False,
                                     "command": common.rawpipe_command(spec, out, "bgra")}, f"{slug}-{k}")
            hashes.append(detail["hashes"])
            walls.append(round(wall, 2))
        marked = common.WORK / f"variant-{slug}-marker.mp4"
        electron({**base, "marker": True, "hashes": False,
                  "command": common.rawpipe_command(spec, marked, "bgra")}, f"{slug}-m")
        differing = [i for i, (x, y) in enumerate(zip(*hashes)) if x != y]
        boundaries = common.check_boundaries(marked, spec)
        row = {"variant": name, "mode": mode, "deterministic_switches": deterministic, "windows": workers,
               "wall_sec": walls, "raw_differing_frames": len(differing), "first_differing": differing[:10],
               "boundary_mismatches": len(boundaries["mismatches"]), "boundaries_ok": boundaries["ok"]}
        results.append(row)
        print(json.dumps(row, ensure_ascii=False), flush=True)
        (common.SPIKE_DIR / "b1-variants.json").write_text(
            json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    sys.path.insert(0, str(common.SPIKE_DIR))
    main()
