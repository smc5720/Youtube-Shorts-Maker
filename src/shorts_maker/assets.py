"""번들 에셋 조회 — 폰트·효과음 파일과 테마 정의값 (PRD 8·11장, 이슈 #38·#175).

`assets/`에 커밋된 것을 이름으로 찾는 **단일 지점**이다. 렌더러와 설정 검사가 같은 이름으로 같은
값을 얻어야 하므로, 색과 파일명을 소비하는 쪽에 적지 않는다.

- **테마 이름은 여기가 확정한다.** config `render.theme`과 `project.json`의 같은 칸이 그 이름을
  쓴다 (#177). D1의 배경 프리셋·자막 스타일(`assets/backgrounds/`·`caption-styles/`)은 #177에서
  그리기 코드와 함께 지웠다.
- **색은 `assets/themes/presets.json`에 있고 이 모듈은 읽기만 한다.**
- **레이아웃 수치는 여기 없다.** 배치는 장면 스크립트의 표(`html/layouts.json`)다. 테마가 바꾸는
  것은 색뿐이고, 그래서 테마를 갈아도 레이아웃이 회귀하지 않는다.

`assets/`는 wheel에 들어가지 않는다 (`pyproject.toml`의 packages.find는 `src`만 본다).
저장소에서 실행하는 CLI는 문제가 없고, 앱 동봉 시점의 경로 해석은 배포를 정하는 #25 이후의
일이다 — `assets/sfx`(#18)도 같은 상태다. 파일이 없으면 `AssetError`가 어느 경로를 찾았는지
말한다.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

ASSETS_DIR = Path(__file__).resolve().parents[2] / "assets"
"""저장소의 `assets/` 디렉터리. `src/shorts_maker/assets.py`에서 두 단계 위다."""

FONTS_DIR = ASSETS_DIR / "fonts"
SFX_DIR = ASSETS_DIR / "sfx"
THEMES_FILE = ASSETS_DIR / "themes" / "presets.json"
DEFAULT_THEME = "aurora"
"""영상 스펙 v2의 기본 테마 (tables.md 4장)."""

SFX_SUFFIX = ".mp3"
"""번들 효과음의 확장자 (#18). 파일 stem이 `scenes.json`의 `sfx` 값이므로 확장자를 붙이는
것은 조회하는 쪽의 일이다 — 장면 템플릿이 내는 값에는 확장자가 없다."""

SCHEMA_VERSION = 1
"""프리셋 파일의 형식 버전. 소비하는 쪽이 늘어난 뒤 모양을 바꿀 때 쓴다."""

FONT_FILES: dict[int, str] = {
    800: "Pretendard-ExtraBold.otf",
    700: "Pretendard-Bold.otf",
    500: "Pretendard-Medium.otf",
}
"""웨이트 → 번들 파일명 (D1 확정 스펙 9장).

**파일 하나가 웨이트 하나다.** 장면 페이지는 세 웨이트를 `@font-face`로 미리 로드하고
(`html_renderer.payload`), 글자 폭 표(`html/glyphs.json`)도 웨이트마다 있다. 800은 질문·정답·후킹·
CTA·숫자, 700은 보기·라벨, 500은 해설이다(`scenes.js`).
"""

class AssetError(Exception):
    """번들 에셋을 찾거나 읽을 수 없다."""


def font_path(weight: int) -> Path:
    """번들 폰트 파일 경로. 웨이트는 `FONT_FILES`의 키다.

    Raises:
        AssetError: 모르는 웨이트이거나 파일이 없을 때.
    """
    try:
        filename = FONT_FILES[weight]
    except KeyError:
        known = ", ".join(str(value) for value in sorted(FONT_FILES))
        raise AssetError(f"번들에 없는 폰트 웨이트다: {weight}. 있는 웨이트: {known}") from None

    path = FONTS_DIR / filename
    if not path.is_file():
        raise AssetError(f"번들 폰트가 없다: {path}")
    return path


def sfx_path(name: str) -> Path:
    """번들 효과음 파일 경로. 이름은 `scenes.json`의 `sfx` 값이다 (#18, #23).

    **이름에서 경로를 만드는 유일한 지점이다.** 믹싱하는 쪽(`audio_mix`)이 디렉터리와 확장자를
    직접 조립하면 파일을 다른 이름 규칙으로 교체할 때 고칠 곳이 둘이 된다.

    Raises:
        AssetError: 번들에 없는 이름일 때. 쓸 수 있는 이름을 함께 말한다 — 장면 템플릿의
            오타나 사람이 고친 `scenes.json`이 여기 온다.
    """
    path = SFX_DIR / f"{name}{SFX_SUFFIX}"
    if not path.is_file():
        known = ", ".join(sfx_names()) or "(없음)"
        raise AssetError(f"번들에 없는 효과음이다: {name!r}. 있는 이름: {known}")
    return path


def sfx_names() -> tuple[str, ...]:
    """번들된 효과음 이름을 정렬해 돌려준다. 오류 메시지와 테스트가 읽는다."""
    return tuple(sorted(path.stem for path in SFX_DIR.glob(f"*{SFX_SUFFIX}")))


@lru_cache(maxsize=1)
def theme_presets() -> dict[str, dict[str, str]]:
    """영상 스펙 v2 테마의 색 토큰 표 — 이름 → {토큰 → CSS 값} (#175, tables.md 4장).

    값은 CSS에 그대로 들어가는 문자열이다(`rgba(...)`, `linear-gradient(...)`). **세 테마가 같은 토큰 이름을 가져야 한다** — 배치를 공유하므로
    장면 스크립트(`html/scenes.js`)는 테마를 가리지 않고 같은 이름을 읽는다. 하나라도 빠지면
    CSS에 `undefined`가 들어가 경고 없이 그 요소만 투명해진다.
    """
    themes: dict[str, dict[str, str]] = {}
    for name, entry in _read_presets(THEMES_FILE).items():
        where = f"{THEMES_FILE.parent.name}/{THEMES_FILE.name}의 {name}"
        _require(entry, "label", str, where)
        tokens = _require(entry, "tokens", dict, where)
        if not all(isinstance(value, str) and value for value in tokens.values()):
            raise AssetError(f"{where}: 토큰 값은 비어 있지 않은 문자열이다")
        themes[name] = dict(tokens)
    first = next(iter(themes.values()))
    for name, tokens in themes.items():
        if tokens.keys() != first.keys():
            differ = sorted(tokens.keys() ^ first.keys())
            raise AssetError(f"테마 {name}의 토큰 이름이 다른 테마와 다르다: {', '.join(differ)}")
    if DEFAULT_THEME not in themes:
        raise AssetError(f"기본 테마 {DEFAULT_THEME}가 {THEMES_FILE.name}에 없다")
    return themes


def theme_labels() -> dict[str, str]:
    """테마 이름 → 사람에게 보이는 이름(`label`, 예: 오로라) (#203). 순서는 `theme_presets`와 같다.

    앱이 테마 목록을 그릴 때 쓴다 — 이름·라벨·색을 앱에 적으면 렌더가 아는 목록과 갈린다(앱 스펙 9.2).
    """
    entries = _read_presets(THEMES_FILE)
    return {name: entries[name]["label"] for name in theme_presets()}


def theme_names() -> tuple[str, ...]:
    """v2 테마 이름. `render.theme` 설정이 허용하는 이름이다 (config가 호출한다)."""
    return tuple(theme_presets())


def _read_presets(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise AssetError(f"프리셋 파일이 없다: {path}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError as error:
        raise AssetError(f"프리셋 파일을 읽을 수 없다: {path} — {error}") from error
    except json.JSONDecodeError as error:
        raise AssetError(f"{path.name}: JSON 문법 오류 — {error}") from error

    version = data.get("schema_version") if isinstance(data, dict) else None
    if version != SCHEMA_VERSION:
        raise AssetError(f"{path.name}: schema_version이 {SCHEMA_VERSION}이어야 한다 (받은 값: {version!r})")

    presets = _require(data, "presets", dict, path.name)
    if not presets:
        raise AssetError(f"{path.name}: 프리셋이 하나도 없다")
    for name, entry in presets.items():
        if not isinstance(entry, dict):
            raise AssetError(f"{path.name}의 {name}: 키-값 매핑이어야 한다")
    return presets


def _require(node: dict[str, Any], key: str, kind: type, where: str) -> Any:
    if key not in node:
        raise AssetError(f"{where}: {key} 항목이 없다")
    value = node[key]
    # bool은 int의 하위 타입이라 정수 칸에 `true`가 통과하면 안 된다.
    if not isinstance(value, kind) or (kind is int and isinstance(value, bool)):
        raise AssetError(f"{where}: {key}의 형식이 맞지 않는다 (받은 값: {value!r})")
    return value

