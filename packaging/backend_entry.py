"""동결 배포(PyInstaller onedir)의 백엔드 진입점 (이슈 #106, PRD 14.1).

**`shorts_maker/api.py`를 PyInstaller 진입 스크립트로 직접 주지 않는 이유가 이 파일의
존재 이유다.** 진입 스크립트는 `__main__`으로 실행되므로, 패키지 모듈을 그대로 주면 같은
코드가 `__main__`과 `shorts_maker.api` 두 이름으로 각각 import된다 — 모듈 수준 상태
(`PROTOCOL_VERSION`·핸들러 표)가 두 벌이 되고, 그 상태에서 갈리는 버그는 동결본에서만
드러난다. 여기서 한 번 import해서 부르면 이름이 하나다.

개발 중에는 앱이 `python -m shorts_maker.api`를 띄우므로 이 파일을 지나지 않는다
(`app/electron/main.js`의 `backendCommand()`). 두 경로가 같은 `main()`에 도달한다.
"""

import os
import sys
from pathlib import Path


def browsers_path() -> Path:
    """Playwright가 브라우저를 받아 두는 사용자 캐시 (`python -m playwright install`의 기본 자리).

    **동결본에서 Playwright는 이 자리를 보지 않는다** — `transport.py`가 `frozen`이면
    `PLAYWRIGHT_BROWSERS_PATH=0`(패키지 안 `.local-browsers`)을 기본으로 놓는다. 그 자리에 브라우저를
    넣으면 배포본이 288MB 커지고, 비워 두면 CLI로 받아 둔 브라우저가 있어도 "Executable doesn't
    exist"로 멈춘다. 그래서 CLI와 같은 캐시를 가리킨다 (#177).
    """
    if sys.platform == "win32":
        return Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / "ms-playwright"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Caches" / "ms-playwright"
    return Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "ms-playwright"


# 사용자가 직접 정한 값은 그대로 둔다 — Playwright의 `setdefault`보다 먼저 놓는다.
os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(browsers_path()))

from shorts_maker.api import main  # noqa: E402

if __name__ == "__main__":
    main()
