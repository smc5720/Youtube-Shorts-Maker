"""시안 세로 키프레임 보드의 글자 기하를 픽스처로 뽑는다 (#175).

`tests/test_v2_vertical.py`의 시안 대조가 이 픽스처와 비교한다 — 테스트가 시안 파일과 시안용
템플릿 엔진(`docs/design/v2/video/compare/`)을 런타임에 읽지 않게 하려는 것이다. 시안을 다시
받거나 재는 방법(`tests/fixtures/v2/measure.js`)을 바꿨을 때만 다시 돌린다.

    .venv/Scripts/python tools/v2_board_geometry.py

보드는 `aurora-step3`의 `VScene` 보드 전부(루프 `*-Flow` 제외)이고, 시안이 `<dc-import>`에 준 속성
그대로 렌더한다. 안내선은 끈다. 폰트는 세 웨이트를 미리 로드한다(영상 스펙 v2 5장).
"""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
COMPARE = ROOT / "docs" / "design" / "v2" / "video" / "compare"
DESIGN = COMPARE.parent / "claude-design" / "aurora-step3"
MEASURE = ROOT / "tests" / "fixtures" / "v2" / "measure.js"
OUT = ROOT / "tests" / "fixtures" / "v2" / "vertical-boards.json"

sys.path.insert(0, str(COMPARE))
from audit import PRELOAD, boards, component_page  # noqa: E402
from render import CHROMIUM_ARGS  # noqa: E402


def main() -> int:
    measure = MEASURE.read_text(encoding="utf-8")
    result: dict[str, dict] = {}
    with tempfile.TemporaryDirectory() as tmp, sync_playwright() as playwright:
        browser = playwright.chromium.launch(args=CHROMIUM_ARGS)
        html = Path(tmp) / "VScene.html"
        html.write_text(component_page(DESIGN / "VScene.dc.html"), encoding="utf-8")
        page = browser.new_page(viewport={"width": 1080, "height": 1920}, device_scale_factor=1)
        page.goto(html.as_uri())
        page.evaluate(PRELOAD)
        for board, component, props in boards(DESIGN):
            if component != "VScene":
                continue
            props = {key: value for key, value in props.items() if key != "guides"}
            page.evaluate("p => renderScene(p)", dict(props, guides="false"))
            page.evaluate("document.fonts.ready.then(() => true)")
            result[board] = {"props": props, "items": page.evaluate(measure, "#root")}
        browser.close()
    OUT.write_text(json.dumps(result, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"{len(result)}개 보드 → {OUT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
