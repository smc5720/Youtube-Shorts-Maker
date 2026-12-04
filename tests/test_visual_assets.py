"""번들된 폰트가 규격을 지키는지와 테마 설정 — 이슈 #38·#177의 완료 조건.

**바이너리가 산출물인 이슈라서 테스트가 스펙의 유일한 상주 검사다** (#18의
`test_sfx_assets.py`와 같은 이유). 폰트는 사람이 교체할 수 있는데, 어긋나면 렌더 결과나 라이선스
위반으로만 드러난다. 커밋된 파일을 여기서 직접 재면 교체 시점에 걸린다.

D1의 배경 프리셋·자막 스타일과 그 명도비 검사는 #177에서 지웠다 — v2 테마의 명도비는 영상 스펙
v2 6장(8.3)이 실측했고 테마 표는 `test_v2_scenes.py`가 렌더로 본다.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fontTools.ttLib import TTFont

from shorts_maker.assets import (
    DEFAULT_THEME,
    FONT_FILES,
    FONTS_DIR,
    AssetError,
    font_path,
    theme_names,
)
from shorts_maker.config import ConfigError, defaults, load_config

HANGUL_SYLLABLES = range(0xAC00, 0xD7A4)
"""완성형 한글 음절 11,172자. 자막이 어떤 단어를 담을지 미리 알 수 없으므로 전 범위를 본다."""

DESIGN_GLYPHS = "0123456789Q?·%"
"""확정 스펙이 한글 외에 요구하는 문자 — index `Q2 / 4`, 카운트다운 숫자, meta의 가운뎃점."""

# --- 폰트 ------------------------------------------------------------------


def font_files() -> list[tuple[int, Path]]:
    return [(weight, FONTS_DIR / name) for weight, name in sorted(FONT_FILES.items())]


def test_the_three_weights_the_spec_asks_for_are_bundled() -> None:
    """확정 스펙 9장이 지정한 웨이트다. 파일 1개 = 웨이트 1개이고 장면 페이지가 셋을 미리 로드하므로,
    하나만 빠져도 그 웨이트를 쓰는 요소가 대체 굵기로 렌더된다."""
    assert set(FONT_FILES) == {800, 700, 500}

    for weight, path in font_files():
        assert path.is_file(), f"웨이트 {weight} 폰트가 없다: {path}"


@pytest.mark.parametrize(("weight", "path"), font_files(), ids=lambda value: str(value))
def test_each_file_really_is_the_weight_it_is_filed_under(weight: int, path: Path) -> None:
    """파일명이 아니라 폰트 안의 `usWeightClass`를 본다 — 이름만 바꿔 넣은 교체를 잡는다."""
    font = TTFont(path, lazy=True)

    assert font["OS/2"].usWeightClass == weight
    # 타이포그래피 패밀리(16)를 먼저 본다. 이름 16이 없는 웨이트에서만 이름 1이 패밀리이고,
    # Medium·ExtraBold는 이름 1이 "Pretendard Medium"처럼 스타일까지 담는다.
    names = {record.nameID: record.toUnicode() for record in font["name"].names}
    assert names.get(16, names[1]) == "Pretendard"


@pytest.mark.parametrize(("weight", "path"), font_files(), ids=lambda value: str(value))
def test_each_font_permits_embedding(weight: int, path: Path) -> None:
    """`fsType` 0 = Installable Embedding. 영상에 글리프를 심는 것을 폰트가 막지 않는다는
    뜻이고, OFL 허용과 별개로 파일 자체가 담고 있는 신호다 (`assets/fonts/CREDITS.md`)."""
    assert TTFont(path, lazy=True)["OS/2"].fsType == 0


@pytest.mark.parametrize(("weight", "path"), font_files(), ids=lambda value: str(value))
def test_each_font_covers_korean(weight: int, path: Path) -> None:
    """한글 음절 전체 + 확정 스펙이 쓰는 숫자·기호. 라틴 전용 폰트로 교체되면 여기서 걸린다."""
    cmap = TTFont(path, lazy=True).getBestCmap()

    missing_hangul = [code for code in HANGUL_SYLLABLES if code not in cmap]
    assert not missing_hangul, f"{path.name}: 한글 음절 {len(missing_hangul)}자가 없다"

    missing_glyphs = [char for char in DESIGN_GLYPHS if ord(char) not in cmap]
    assert not missing_glyphs, f"{path.name}: {''.join(missing_glyphs)}가 없다"


def test_the_license_original_sits_next_to_the_fonts() -> None:
    """OFL 조항 2가 사본마다 저작권 표시와 라이선스를 함께 담을 것을 요구한다. 이 파일이
    빠진 채 폰트만 재배포되면 라이선스 위반이다."""
    ofl = (FONTS_DIR / "OFL.txt").read_text(encoding="utf-8")

    assert "SIL OPEN FONT LICENSE Version 1.1" in ofl
    assert "Reserved Font Name Pretendard" in ofl


def test_every_bundled_file_is_credited() -> None:
    """CREDITS.md에 없는 파일이 섞여 들어오면 출처 없는 바이너리가 배포된다 (PRD 8장)."""
    credits = (FONTS_DIR / "CREDITS.md").read_text(encoding="utf-8")

    for path in sorted(FONTS_DIR.iterdir()):
        if path.name == "CREDITS.md":
            continue
        assert path.name in credits, f"{path.name}이 CREDITS.md에 없다"


def test_an_unknown_weight_says_what_is_bundled() -> None:
    with pytest.raises(AssetError) as raised:
        font_path(400)

    assert "500, 700, 800" in str(raised.value)


# --- 설정과의 연결 ----------------------------------------------------------


def test_the_default_theme_is_bundled() -> None:
    """기본값이 번들에 없는 이름이면 아무 설정도 건드리지 않은 실행이 렌더에서 죽는다."""
    assert defaults()["render"]["theme"] == DEFAULT_THEME
    assert DEFAULT_THEME in theme_names()


def test_an_unknown_theme_is_a_config_error() -> None:
    """오타를 실행 시작 시점에 잡는다. 렌더까지 가서 죽으면 TTS 호출을 다 쓴 뒤다."""
    with pytest.raises(ConfigError) as raised:
        load_config(overrides={"render.theme": "없는_테마"})

    message = str(raised.value)
    assert "render.theme" in message
    assert "aurora" in message


@pytest.mark.parametrize(
    "key", ["render.background", "render.caption_style", "render.font_path", "render.motion.kind"]
)
def test_the_retired_d1_keys_are_unknown_in_a_user_config(key: str) -> None:
    """#177에서 지운 키는 사용자 `config.yaml`에서 모르는 키다 — 조용히 무시하면 사람은 설정이
    먹었다고 믿는다. 옛 run의 기록을 다시 읽을 때만 버린다 (`config.RETIRED_KEYS`)."""
    with pytest.raises(ConfigError):
        load_config(overrides={key: "x"})
