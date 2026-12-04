"""시안 키프레임 보드의 글자 기하를 픽스처로 뽑는다 (세로 #175, 가로 #176).

`tests/test_v2_scenes.py`의 시안 대조가 이 픽스처와 비교한다 — 테스트가 시안 파일과 시안용
템플릿 엔진(`docs/design/v2/video/compare/`)을 런타임에 읽지 않게 하려는 것이다. 시안을 다시
받거나 재는 방법(`tests/fixtures/v2/measure.js`)을 바꿨을 때만 다시 돌린다.

    .venv/Scripts/python tools/v2_board_geometry.py

보드는 `aurora-step3`의 `VScene`·`HScene` 보드 전부(루프 `*-Flow` 제외)이고, 시안이 `<dc-import>`에 준 속성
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
OUT = ROOT / "tests" / "fixtures" / "v2"

CANVASES = {
    # 컴포넌트 → (뷰포트, 픽스처 파일)
    "VScene": ((1080, 1920), "vertical-boards.json"),
    "HScene": ((1920, 1080), "horizontal-boards.json"),
}

sys.path.insert(0, str(COMPARE))
from audit import PRELOAD, boards, component_page  # noqa: E402
from render import CHROMIUM_ARGS  # noqa: E402


def main() -> int:
    measure = MEASURE.read_text(encoding="utf-8")
    with tempfile.TemporaryDirectory() as tmp, sync_playwright() as playwright:
        browser = playwright.chromium.launch(args=CHROMIUM_ARGS)
        for name, ((width, height), filename) in CANVASES.items():
            result: dict[str, dict] = {}
            html = Path(tmp) / f"{name}.html"
            html.write_text(component_page(DESIGN / f"{name}.dc.html"), encoding="utf-8")
            page = browser.new_page(viewport={"width": width, "height": height}, device_scale_factor=1)
            page.goto(html.as_uri())
            page.evaluate(PRELOAD)
            for board, component, props in boards(DESIGN):
                if component != name:
                    continue
                props = {key: value for key, value in props.items() if key != "guides"}
                page.evaluate("p => renderScene(p)", dict(props, guides="false"))
                page.evaluate("document.fonts.ready.then(() => true)")
                result[board] = {"props": props, "items": page.evaluate(measure, "#root")}
            page.close()
            out = OUT / filename
            out.write_text(json.dumps(result, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
            print(f"{len(result)}개 보드 → {out.relative_to(ROOT)}")
        browser.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
