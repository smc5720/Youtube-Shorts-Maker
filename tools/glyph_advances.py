"""번들 폰트의 글자 폭 표(`src/shorts_maker/html/glyphs.json`)를 만든다 (#187).

영상 스펙 v2 3장의 글자 폭 추정식 `cw`가 읽는 표다. 장면 스크립트(`html/scenes.js`)는 페이로드로,
입력 단계 줄 수 검사(`text_fit.py`)는 파일로 같은 표를 읽는다. 폰트(`assets/fonts/Pretendard-*.otf`)를
바꿨을 때만 다시 돌린다 — `tests/test_text_fit.py`가 파일이 폰트와 같은지 확인한다.

    .venv/Scripts/python tools/glyph_advances.py

값은 OTF `hmtx`의 advance ÷ unitsPerEm(2048)이다. 2의 거듭제곱으로 나눈 값이라 JSON의 십진 표기가
부동소수 하나로 정확히 돌아오고, Python과 JS가 같은 수를 더한다.

- **한글은 상수 하나다.** 음절(가–힣)과 호환 자모(ㄱ–ㆎ)는 세 웨이트 모두 같은 advance다 — 다르면
  이 도구가 멈춘다(추정식이 한글을 한 값으로 세기 때문이다). 판정 범위는 추정식의 정규식과 같다.
- 그 밖의 글자는 웨이트별로 `{폭: 그 폭인 글자들}`이다. 폭 하나에 글자가 여럿이라 글자 → 폭보다 작다.
- 폰트에 없는 글자는 `missing`(1.0em)으로 센다 — Chromium이 시스템 대체 폰트로 그리고 그 폭은 모른다.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from shorts_maker import text_fit  # noqa: E402
from shorts_maker.assets import FONT_FILES, font_path  # noqa: E402

MISSING = 1.0
"""폰트에 없는 글자의 폭(em)."""


def build() -> dict:
    from fontTools.ttLib import TTFont

    hangul: set[float] = set()
    weights: dict[str, dict[str, str]] = {}
    for weight in sorted(FONT_FILES):
        font = TTFont(font_path(weight))
        upm = font["head"].unitsPerEm
        metrics = font["hmtx"]
        groups: dict[float, list[str]] = {}
        for code, glyph in sorted(font.getBestCmap().items()):
            char = chr(code)
            width = metrics[glyph][0] / upm
            if text_fit.is_hangul(char):
                hangul.add(width)
            elif char.isprintable() or char == " ":
                groups.setdefault(width, []).append(char)
        weights[str(weight)] = {repr(width): "".join(chars) for width, chars in sorted(groups.items())}
    if len(hangul) != 1:
        raise SystemExit(f"한글 advance가 하나가 아니다: {sorted(hangul)}")
    return {"hangul": hangul.pop(), "missing": MISSING, "weights": weights}


def main() -> int:
    data = build()
    # 결합 문자·공백류가 편집기에서 정규화되거나 지워지지 않게 이스케이프한다
    text = json.dumps(data, ensure_ascii=True, indent=1) + "\n"
    text_fit.GLYPHS_FILE.write_text(text, encoding="utf-8")
    sizes = {weight: sum(len(chars) for chars in table.values()) for weight, table in data["weights"].items()}
    print(f"{text_fit.GLYPHS_FILE.relative_to(ROOT)}: 한글 {data['hangul']}em, 글자 수 {sizes}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
