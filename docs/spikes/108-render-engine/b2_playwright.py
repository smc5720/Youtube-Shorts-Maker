"""후보 (b2) — Python에서 Playwright 헤드리스 Chromium으로 scene/index.html을 시킹·캡처한다.

b1과 같은 HTML·CSS·scene.js를 쓴다. 다른 것은 브라우저 출처(Electron 대신 Playwright가 받는
Chromium)와 캡처 경로(스크린샷 API → PNG)다. CLI가 앱 없이 렌더할 수 있는지가 이 후보의 요점이다.

    workers > 1이면 프레임 구간을 나눠 페이지 여러 개가 병렬로 PNG를 만들고, 인코더 하나가
    순서대로 받는다(Remotion이 쓰는 방식과 같은 구조).
"""

from __future__ import annotations

import asyncio
import json
import subprocess
import time
from pathlib import Path

import common

SCENE = common.SPIKE_DIR / "scene" / "index.html"


def _command(spec: dict, out: Path, image: str) -> list[str]:
    return [
        common.ffmpeg_bin(), "-hide_banner", "-loglevel", "error", "-y",
        "-f", "image2pipe", "-c:v", "png" if image == "png" else "mjpeg", "-r", str(spec["fps"]), "-i", "-",
        *common.encode_args(spec, out),
    ]


def render(out: Path, marker: bool, workers: int = 4, image: str = "png") -> dict:
    """기본값은 이 머신에서 가장 빨랐던 조합(페이지 4개, PNG). JPEG는 손실이라 비교용이다."""
    return asyncio.run(_render(out, marker, workers, image))


async def _render(out: Path, marker: bool, workers: int, image: str) -> dict:
    from playwright.async_api import async_playwright

    spec = common.load_spec()
    timeline = json.loads(common.write_timeline_json().read_text(encoding="utf-8"))
    total = timeline["total"]
    t0 = time.perf_counter()
    encoder = subprocess.Popen(_command(spec, out, image), stdin=subprocess.PIPE)

    async with async_playwright() as p:
        browser = await p.chromium.launch()
        pages = []
        for _ in range(workers):
            page = await browser.new_page(viewport={"width": spec["width"], "height": spec["height"]},
                                          device_scale_factor=1)
            await page.goto(SCENE.as_uri())
            await page.evaluate("([t, o]) => initScene(t, o)", [timeline, {"marker": marker}])
            pages.append(page)
        ready = time.perf_counter()

        async def shoot(page, n: int) -> bytes:
            await page.evaluate("n => seekFrame(n, false)", n)
            if image == "png":
                return await page.screenshot(type="png")
            return await page.screenshot(type="jpeg", quality=100)

        capture = 0.0
        # 창 크기만큼 앞서 찍고 순서대로 인코더에 넘긴다.
        for base in range(0, total, workers):
            c0 = time.perf_counter()
            batch = range(base, min(base + workers, total))
            images = await asyncio.gather(*(shoot(pages[k], n) for k, n in enumerate(batch)))
            capture += time.perf_counter() - c0
            for frame in images:
                encoder.stdin.write(frame)
        await browser.close()
        version = browser.version

    encoder.stdin.close()
    code = encoder.wait()
    if code != 0:
        raise RuntimeError(f"ffmpeg 종료 코드 {code}")
    return {"candidate": "b2", "workers": workers, "image": image, "chromium": version,
            "load_sec": round(ready - t0, 2), "capture_sec": round(capture, 2),
            "total_sec": round(time.perf_counter() - t0, 2)}
