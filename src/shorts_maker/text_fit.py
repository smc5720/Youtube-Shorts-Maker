"""영상 스펙 v2의 글자 크기 단계 추정식 — 입력 단계 줄 수 검사가 쓰는 쪽 (#186).

**장면 스크립트(`html/scenes.js`)의 `cw`·`textW`·`lineCount`·`pick`과 같은 답을 내야 한다**
(영상 스펙 v2 3장). 렌더러는 그 추정식으로 글자 크기 단계를 고르고, 입력 검사는 이것으로 마지막
단계에서도 넘치는 문장을 거부한다 — 두 자리가 다른 답을 내면 검사를 통과한 문장이 화면에서
넘치거나 멀쩡한 문장이 거부된다. 두 구현의 일치는 `tests/test_text_fit.py`가 고정한다.

**표는 여기 적지 않는다.** 단계·폭·치수는 `html/layouts.json` 한 벌이고 장면 스크립트도 같은 파일을
`payload.tables`로 받는다(`html_renderer.payload`). 추정식의 상수(`cw`)는 두 구현에 한 벌씩 있다 —
식이라 JSON으로 옮길 수 없고, 대조 테스트가 둘을 묶는다.

요소별 검사 규칙 (스펙 3장·8.1·9장, 시안 tables 3장):

- 질문·정답·후킹·CTA는 단계가 있다. 최대 줄 수는 **마지막 단계의** 최대 줄 수다 — 앞 단계에서
  넘치면 렌더러가 다음 단계로 내려가므로 거부할 이유가 없다.
- 해설은 단계가 없고(`sizes.caption` = [크기, 줄 높이, 최대 줄 수]) **폭을 98%로 줄여 센다**(스펙
  8.1 — 추정이 Chromium보다 한 줄 적게 센 문장이 있었다). 폭은 주관식의 좁은 쪽(`qInner`)이다 —
  보기형 해설은 더 넓은 컬럼에 그려지므로 좁은 폭으로 센 검사가 그쪽에서도 안전하다.
- 보기는 높이 고정 한 줄이다(`white-space: nowrap`). 폭은 격자 칸에서 여백·테두리·라벨·간격을 뺀
  값이다. 라벨(A–D)은 글자 앞의 원이라 검사 문구에 붙이지 않는다(D1과 다르다).

**알려진 한계 (#187).** `cw`는 한글만 실측에 가깝고 라틴 글자·`?`를 실제보다 좁게 센다(`m` +60%,
`W` +39%, `?` +33%, 흔한 소문자 +10%). 스펙의 대조 표본이 한글 어절뿐이어서 드러나지 않았다. 고칠
때는 이 파일과 `scenes.js`를 함께 고친다 — 한쪽만 고치면 대조 테스트가 깨지는 것이 의도다.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any

TABLES_FILE = Path(__file__).with_name("html") / "layouts.json"
"""장면 스크립트와 함께 읽는 배치 표. 페이지 옆에 있어야 동결 배포에서도 같은 자리다."""

CANVAS_OF_FORMAT = {"short": "vertical", "long": "horizontal"}
"""`scenes.json`의 형식 → 표의 캔버스 이름. 장면 스크립트는 페이로드의 가로·세로로 고른다."""

CAPTION_CHECK_RATIO = 0.98
"""해설 줄 수를 셀 때 쓰는 폭의 비율 (스펙 8.1). 그리는 폭은 그대로다."""

ELEMENTS = ("question", "answer", "hook", "cta", "explanation", "choice")
"""검사할 수 있는 요소 이름."""

_TIERED = {
    # 요소 → (단계 키, 폭 키, 자간) — 스펙 3장 표
    "question": ("qTiers", "qInner", -0.02),
    "answer": ("aTiers", "qInner", -0.03),
    "hook": ("hookTiers", "hookW", -0.02),
    "cta": ("ctaTiers", "hookW", -0.02),
}
_CAPTION_SPACING = -0.01
_CHOICE_SPACING = -0.01

_HANGUL = re.compile(r"[가-힣ㄱ-ㆎ]")


@cache
def tables() -> dict[str, Any]:
    """`html/layouts.json` — `{"layouts": {캔버스: G}, "sizes": {캔버스: S}}`."""
    return json.loads(TABLES_FILE.read_text(encoding="utf-8"))


# --- 추정식 (scenes.js와 같은 식, 같은 연산 순서) ----------------------------------------------


def cw(char: str) -> float:
    """글자 하나의 폭(em) — Pretendard 실측 근사."""
    if _HANGUL.match(char):
        return 0.864
    if char == " ":
        return 0.23
    if "0" <= char <= "9":
        return 0.67
    if "A" <= char <= "Z":
        return 0.74
    if "a" <= char <= "z":
        return 0.56
    if char == "%":
        return 0.97
    return 0.42


def text_width(text: str, size: float, spacing: float) -> float:
    """`textW`. 합을 같은 순서로 더한다 — 부동소수 경계에서 JS와 갈리지 않게."""
    width = 0.0
    for char in text:
        width += cw(char)
    return (width + spacing * max(len(text) - 1, 0)) * size


def line_count(text: str, size: float, width: float, spacing: float) -> int:
    """`lineCount` — 어절(공백 하나) 단위 greedy 줄바꿈의 줄 수."""
    lines = 1
    current = ""
    for word in str(text).split(" "):
        candidate = f"{current} {word}" if current else word
        if text_width(candidate, size, spacing) <= width:
            current = candidate
        else:
            if current:
                lines += 1
            current = word
    return lines


def pick(tiers: Sequence[Sequence[float]], text: str, width: float, spacing: float) -> Sequence[float]:
    """`pick` — 줄 수가 단계의 최대 줄 수 안인 첫 단계, 없으면 마지막 단계."""
    for tier in tiers:
        if line_count(text, tier[0], width, spacing) <= tier[2]:
            return tier
    return tiers[-1]


# --- 검사 -----------------------------------------------------------------------------------


@dataclass(frozen=True)
class Fit:
    """요소 하나를 한 캔버스에 그렸을 때의 추정."""

    size: float
    lines: int
    max_lines: int

    @property
    def overflows(self) -> bool:
        return self.lines > self.max_lines


def choice_width(canvas: str) -> float:
    """보기 글자가 들어가는 폭 — 격자 칸 − 좌우 여백 − 테두리 − 라벨 원 − 간격."""
    g = tables()["layouts"][canvas]
    row = tables()["sizes"][canvas]["row"]
    cell = (g["chW"] - g["chGap"] * (g["chCols"] - 1)) / g["chCols"]
    return cell - 2 * row["pad"] - 2 * row["border"] - row["label"] - row["gap"]


def fit(name: str, text: str, canvas: str) -> Fit:
    """`text`를 요소 `name`으로 캔버스 `canvas`(`vertical`·`horizontal`)에 그렸을 때의 추정.

    Raises:
        KeyError: 모르는 요소·캔버스.
    """
    g = tables()["layouts"][canvas]
    s = tables()["sizes"][canvas]
    if name in _TIERED:
        tiers_key, width_key, spacing = _TIERED[name]
        tiers = g[tiers_key]
        tier = pick(tiers, text, g[width_key], spacing)
        return Fit(tier[0], line_count(text, tier[0], g[width_key], spacing), tiers[-1][2])
    if name == "explanation":
        size, _, max_lines = s["caption"]
        width = g["qInner"] * CAPTION_CHECK_RATIO
        return Fit(size, line_count(text, size, width, _CAPTION_SPACING), max_lines)
    if name == "choice":
        size = s["row"]["text"][0]
        fits = text_width(text, size, _CHOICE_SPACING) <= choice_width(canvas)
        return Fit(size, 1 if fits else 2, 1)
    raise KeyError(f"모르는 요소다: {name!r}. 있는 요소: {', '.join(ELEMENTS)}")


@dataclass(frozen=True)
class LineOverflow:
    """줄 수 상한을 넘은 형식 하나 (`overlay.LineOverflow`와 같은 칸)."""

    fmt: str
    lines: int
    max_lines: int
    size: float


def line_overflow(
    name: str, text: str, *, formats: Sequence[str] = tuple(CANVAS_OF_FORMAT)
) -> LineOverflow | None:
    """`text`를 요소 `name`으로 그렸을 때 최대 줄 수를 넘는 첫 형식. 넘지 않으면 `None`이다.

    한 파일이 두 형식을 만들 수 있어(#154) 기본은 모든 형식을 본다. 보기는 넘치면 `lines`가 2다
    (한 줄에 들어가지 않는다는 뜻이고 실제 줄 수가 아니다 — 보기 칸은 줄을 바꾸지 않는다).
    """
    for fmt in formats:
        result = fit(name, text, CANVAS_OF_FORMAT[fmt])
        if result.overflows:
            return LineOverflow(fmt, result.lines, result.max_lines, result.size)
    return None

