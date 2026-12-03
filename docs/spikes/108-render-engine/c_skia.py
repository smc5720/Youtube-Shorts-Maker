"""후보 (c) — skia-python으로 프레임을 직접 그려 FFmpeg stdin으로 흘린다.

HTML 후보와 같은 그림을 Canvas API로 다시 적었다. **이 파일의 길이와 손으로 옮긴 계산들
(CSS line-height 1의 기준선 위치, cubic-bezier 풀이, overflow:hidden 클리핑, 크로스페이드
합성)이 "Claude Design 산출물을 얼마나 그대로 옮길 수 있는가"의 답이다** — HTML/CSS 시안의
모든 속성을 이런 식으로 번역해야 한다.
"""

from __future__ import annotations

import subprocess
import time
from pathlib import Path

import skia

import common


def _color(hex_rgba: str) -> int:
    value = hex_rgba.lstrip("#")
    r, g, b = int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16)
    a = int(value[6:8], 16) if len(value) == 8 else 255
    return skia.ColorSetARGB(a, r, g, b)


def _lerp_color(a: str, b: str, p: float) -> int:
    ca, cb = _color(a), _color(b)
    channels = []
    for getter in (skia.ColorGetR, skia.ColorGetG, skia.ColorGetB):
        channels.append(round(getter(ca) + (getter(cb) - getter(ca)) * p))
    return skia.ColorSetARGB(255, *channels)


def _cubic_bezier(x1: float, y1: float, x2: float, y2: float):
    """CSS cubic-bezier() — x에서 t를 이분법으로 풀고 y를 낸다."""

    def bez(t: float, a: float, b: float) -> float:
        return 3 * a * t * (1 - t) ** 2 + 3 * b * t * t * (1 - t) + t**3

    def ease(x: float) -> float:
        if x <= 0:
            return 0.0
        if x >= 1:
            return 1.0
        lo, hi = 0.0, 1.0
        for _ in range(40):
            mid = (lo + hi) / 2
            if bez(mid, x1, x2) < x:
                lo = mid
            else:
                hi = mid
        return bez((lo + hi) / 2, y1, y2)

    return ease


EASE_OUT_CUBIC = _cubic_bezier(0.33, 1, 0.68, 1)
EASE_OUT_BACK = _cubic_bezier(0.34, 1.56, 0.64, 1)


class Painter:
    def __init__(self, spec: dict, marker: bool):
        self.spec = spec
        self.marker = marker
        self.fonts: dict[tuple[int, int], skia.Font] = {}
        self.typefaces = {w: skia.Typeface.MakeFromFile(str(common.FONTS / f)) for w, f in common.FONT_FILES.items()}
        bg = spec["background"]
        self.bg_paint = skia.Paint(Shader=skia.GradientShader.MakeLinear(
            [skia.Point(0, 0), skia.Point(0, spec["height"])], [_color(bg["top"]), _color(bg["bottom"])]))
        # 이 skia-python 휠에서 전면 그라디언트 한 번이 ~94ms, 전면 반투명 합성 한 번이 ~128ms,
        # 카드 그림자 블러가 ~24ms였다(불투명 복사는 ~1ms). 그래서 (1) 배경은 불투명 이미지로
        # 한 번 그려 복사하고 (2) 그림자는 미리 흐린 뒤 카드 주변만 잘라 붙인다 — 브라우저가
        # 레이어 캐시·손상 영역으로 알아서 하는 일을 여기서는 손으로 한다.
        self.bg_image = self._prerender(lambda c: c.drawRect(skia.Rect.MakeWH(spec["width"], spec["height"]),
                                                             self.bg_paint), opaque=True)
        card = spec["card"]
        shadow = card["shadow"]
        self.shadow_image = self._prerender(lambda c: c.drawRRect(
            skia.RRect.MakeRectXY(skia.Rect.MakeXYWH(card["x"], card["y"] + shadow["dy"], card["w"], card["h"]),
                                  card["radius"], card["radius"]),
            skia.Paint(Color=_color(shadow["color"]), AntiAlias=True,
                       # CSS box-shadow의 blur 값은 표준편차의 2배다.
                       MaskFilter=skia.MaskFilter.MakeBlur(skia.kNormal_BlurStyle, shadow["blur"] / 2))))
        pad = shadow["blur"] * 2
        self.shadow_rect = skia.IRect.MakeXYWH(card["x"] - pad, card["y"] - pad,
                                               card["w"] + 2 * pad, card["h"] + shadow["dy"] + 2 * pad)
        self.shadow_image = self.shadow_image.makeSubset(self.shadow_rect)

    def _prerender(self, paint_fn, opaque: bool = False) -> skia.Image:
        surface = skia.Surface.MakeRaster(skia.ImageInfo.Make(
            self.spec["width"], self.spec["height"], skia.kRGBA_8888_ColorType,
            skia.kOpaque_AlphaType if opaque else skia.kPremul_AlphaType))
        paint_fn(surface.getCanvas())
        return surface.makeImageSnapshot()

    def font(self, weight: int, size: float) -> skia.Font:
        key = (weight, round(size * 100))
        if key not in self.fonts:
            font = skia.Font(self.typefaces[weight], size)
            font.setEdging(skia.Font.Edging.kAntiAlias)
            font.setSubpixel(True)
            self.fonts[key] = font
        return self.fonts[key]

    def text(self, canvas, text: str, weight: int, size: float, cx: float, cy: float, color: int) -> None:
        """CSS `line-height: 1` 상자의 세로 중심이 cy가 되게 기준선을 잡는다 — 브라우저가 하는 계산."""
        font = self.font(weight, size)
        metrics = font.getMetrics()
        ascent, descent = -metrics.fAscent, metrics.fDescent
        baseline = cy - (ascent + descent) / 2 + ascent
        width = font.measureText(text)
        canvas.drawString(text, cx - width / 2, baseline, font, skia.Paint(Color=color, AntiAlias=True))

    # --- 장면 ---------------------------------------------------------------------------

    def scene(self, canvas, scene: dict, t: float) -> None:
        spec = self.spec
        canvas.drawImage(self.bg_image, 0, 0)
        quiz = spec["quiz"][scene["q"]]
        if scene["kind"] == "question":
            self.question(canvas, quiz, scene["q"], t)
        elif scene["kind"] == "countdown":
            self.countdown(canvas, t)
        else:
            self.answer(canvas, quiz, t)

    def question(self, canvas, quiz: dict, q: int, t: float) -> None:
        spec, card = self.spec, self.spec["card"]
        p = EASE_OUT_CUBIC(min(t / card["enter"]["duration"], 1.0))
        canvas.save()
        canvas.translate(0, card["enter"]["dy"] * (1 - p))
        # 진입이 끝난 뒤(p=1)에는 레이어를 열지 않고, 진입 중에도 카드 주변으로 범위를 좁힌다.
        # 전면 레이어 하나가 이 빌드에서 ~120ms다.
        fading = p < 1
        if fading:
            canvas.saveLayerAlpha(skia.Rect.MakeLTRB(0, 480, spec["width"], 1180), round(255 * p))
        label = spec["label"]
        self.text(canvas, f"Q{q + 1}", label["weight"], label["size"], 540, label["cy"], _color(label["color"]))
        rect = skia.RRect.MakeRectXY(skia.Rect.MakeXYWH(card["x"], card["y"], card["w"], card["h"]),
                                     card["radius"], card["radius"])
        canvas.drawImage(self.shadow_image, self.shadow_rect.x(), self.shadow_rect.y())
        canvas.drawRRect(rect, skia.Paint(Color=_color(card["color"]), AntiAlias=True))
        qs = spec["question"]
        for line, cy in zip(quiz["lines"], qs["cy"]):
            self.text(canvas, line, qs["weight"], qs["size"], 540, cy, _color(qs["color"]))
        if fading:
            canvas.restore()
        canvas.restore()

    def countdown(self, canvas, t: float) -> None:
        cd = self.spec["countdown"]
        number = 3 - min(int(t), 2)
        self.text(canvas, str(number), cd["weight"], cd["size"], 540, cd["cy"], _color(cd["color"]))
        bar = cd["bar"]
        track = skia.RRect.MakeRectXY(skia.Rect.MakeXYWH(bar["x"], bar["y"], bar["w"], bar["h"]),
                                      bar["radius"], bar["radius"])
        canvas.drawRRect(track, skia.Paint(Color=_color(bar["track"]), AntiAlias=True))
        remaining = max(0.0, 1 - t / 3)
        if remaining > 0:
            canvas.save()
            canvas.clipRRect(track, doAntiAlias=True)  # overflow: hidden
            fill = skia.RRect.MakeRectXY(skia.Rect.MakeXYWH(bar["x"], bar["y"], bar["w"] * remaining, bar["h"]),
                                         bar["radius"], bar["radius"])
            canvas.drawRRect(fill, skia.Paint(Color=_color(bar["fill"]), AntiAlias=True))
            canvas.restore()

    def answer(self, canvas, quiz: dict, t: float) -> None:
        ans = self.spec["answer"]
        label = ans["label"]
        self.text(canvas, label["text"], label["weight"], label["size"], 540, label["cy"], _color(label["color"]))
        p = min(t / ans["duration"], 1.0)
        scale = ans["scale_from"] + (1 - ans["scale_from"]) * EASE_OUT_BACK(p)
        canvas.save()
        canvas.translate(540, ans["cy"])
        canvas.scale(scale, scale)
        self.text(canvas, quiz["answer"], ans["weight"], ans["size"], 0, 0, _lerp_color(ans["from"], ans["to"], p))
        canvas.restore()

    # --- 프레임 -------------------------------------------------------------------------

    def frame(self, canvas, n: int, scenes: list[dict]) -> None:
        fps = self.spec["fps"]
        transition = round(self.spec["transition"] * fps)
        current = [s for s in scenes if s["start"] <= n][-1]
        previous = scenes[current["index"] - 1] if current["index"] > 0 else None
        local = (n - current["start"]) / fps
        if previous is not None and n - current["start"] < transition:
            self.scene(canvas, previous, (n - previous["start"]) / fps)
            canvas.saveLayerAlpha(None, round(255 * local / self.spec["transition"]))
            self.scene(canvas, current, local)
            canvas.restore()
        else:
            self.scene(canvas, current, local)
        if self.marker:
            level = common.marker_level(current["index"])
            size = self.spec["marker"]["size"]
            canvas.drawRect(skia.Rect.MakeWH(size, size), skia.Paint(Color=skia.ColorSetARGB(255, level, level, level)))


def render(out: Path, marker: bool) -> dict:
    spec = common.load_spec()
    scenes = common.timeline(spec)
    total = common.total_frames(spec)
    info = skia.ImageInfo.Make(spec["width"], spec["height"], skia.kRGBA_8888_ColorType, skia.kPremul_AlphaType)
    surface = skia.Surface.MakeRaster(info)
    painter = Painter(spec, marker)
    t0 = time.perf_counter()
    encoder = subprocess.Popen(common.rawpipe_command(spec, out, "rgba"), stdin=subprocess.PIPE)
    draw = 0.0
    for n in range(total):
        d0 = time.perf_counter()
        canvas = surface.getCanvas()
        canvas.clear(skia.ColorBLACK)
        painter.frame(canvas, n, scenes)
        pixels = surface.makeImageSnapshot().tobytes()
        draw += time.perf_counter() - d0
        encoder.stdin.write(pixels)
    encoder.stdin.close()
    if encoder.wait() != 0:
        raise RuntimeError("ffmpeg 실패")
    return {"candidate": "c", "skia": skia.__version__, "draw_sec": round(draw, 2),
            "total_sec": round(time.perf_counter() - t0, 2)}
