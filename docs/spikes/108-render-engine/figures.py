"""문서에 싣는 비교 그림을 만든다 — run.py가 frames/에 남긴 후보별 샘플 프레임에서.

- frames/montage.png  : 후보(행) × 샘플 시점(열), 1/4 축소
- frames/text-crop.png: 질문 2줄과 정답 텍스트의 1:1 잘라내기 — 한글 렌더 품질 비교용

샘플 원본(후보 × 5장, 각 1080x1920 PNG)은 커밋하지 않도록 이 스크립트가 work/로 옮긴다.
"""

from __future__ import annotations

import shutil
import sys

from PIL import Image, ImageDraw, ImageFont

import common

ROWS = ["a", "b1", "b2", "c"]
COLS = list(common.SAMPLE_FRAMES)
FRAMES = common.SPIKE_DIR / "frames"


def _label_font(size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(common.FONTS / common.FONT_FILES[700]), size)


ARCHIVE = common.WORK / "frames"


def _src(row: str, col: str):
    """frames/에 새로 나온 것이 우선, 없으면 이전에 옮겨 둔 사본."""
    fresh = FRAMES / f"{row}-{col}.png"
    return fresh if fresh.exists() else ARCHIVE / f"{row}-{col}.png"


def main() -> None:
    rows = [r for r in ROWS if _src(r, COLS[0]).exists()]
    tw, th, gutter = 270, 480, 60
    montage = Image.new("RGB", (gutter + tw * len(COLS), 40 + th * len(rows)), "white")
    draw = ImageDraw.Draw(montage)
    font = _label_font(22)
    for c, col in enumerate(COLS):
        draw.text((gutter + c * tw + 8, 8), f"{col} (#{common.SAMPLE_FRAMES[col]})", fill="black", font=font)
    for r, row in enumerate(rows):
        draw.text((10, 40 + r * th + th // 2), row, fill="black", font=_label_font(28))
        for c, col in enumerate(COLS):
            image = Image.open(_src(row, col)).convert("RGB").resize((tw, th), Image.LANCZOS)
            montage.paste(image, (gutter + c * tw, 40 + r * th))
    montage.save(FRAMES / "montage.png", optimize=True)

    # 1:1 — 질문 줄(카드 안)과 정답(확대 끝).
    q_box = (200, 740, 880, 950)
    a_box = (300, 800, 780, 1000)
    w = (q_box[2] - q_box[0]) + (a_box[2] - a_box[0])
    h = max(q_box[3] - q_box[1], a_box[3] - a_box[1])
    crop = Image.new("RGB", (gutter + w, h * len(rows)), "white")
    draw = ImageDraw.Draw(crop)
    for r, row in enumerate(rows):
        draw.text((10, r * h + h // 2 - 14), row, fill="black", font=_label_font(28))
        q = Image.open(_src(row, "question")).convert("RGB").crop(q_box)
        a = Image.open(_src(row, "answer")).convert("RGB").crop(a_box)
        crop.paste(q, (gutter, r * h))
        crop.paste(a, (gutter + q.width, r * h))
    crop.save(FRAMES / "text-crop.png", optimize=True)

    ARCHIVE.mkdir(parents=True, exist_ok=True)
    for row in rows:
        for col in COLS:
            fresh = FRAMES / f"{row}-{col}.png"
            if fresh.exists():
                shutil.move(str(fresh), ARCHIVE / fresh.name)
    print("frames/montage.png, frames/text-crop.png")


if __name__ == "__main__":
    sys.path.insert(0, str(common.SPIKE_DIR))
    main()
