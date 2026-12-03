"""이슈 #109 — 영상 1편 생성에 드는 LLM 호출 수와 토큰을 실측한다.

**하니스가 호출을 다시 구현하지 않는다.** 출하 코드(`quiz_generator.generate` → 그 안의
`quiz_verifier.verify` → `scene_template` → `metadata_generator.generate`)를 그대로 부르고,
`subprocess.run`을 감싸 claude CLI가 낸 응답 봉투(`modelUsage`·`total_cost_usd`)만 가로챈다.
그래서 여기서 센 호출 수가 곧 지금 파이프라인이 영상 1편에 부르는 수다.

토큰을 기록하는 이유: CLI의 `total_cost_usd`는 OAuth 인증에서 **청구액이 아니라 API 요율 환산
명목값**이고(스파이크 #1 3장) 그 요율은 CLI가 고른 모델의 것이다. API 키 경로에서 다른 모델을
기본값으로 둘 때의 비용은 토큰 × 공식 단가로 다시 계산해야 한다 (`results.json` → 문서 4장).

사용법:
    python measure.py [--topics 한국사 과학 지리] [--out results.json]
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO_ROOT / "src"))

from shorts_maker import metadata_generator  # noqa: E402
from shorts_maker.config import load_config  # noqa: E402
from shorts_maker.shorts_types import get_type  # noqa: E402

_real_run = subprocess.run
CALLS: list[dict] = []
_stage = {"name": "?"}


def _recording_run(command, *args, **kwargs):
    completed = _real_run(command, *args, **kwargs)
    if isinstance(command, list) and command and Path(str(command[0])).stem == "claude":
        try:
            envelope = json.loads(completed.stdout)
        except (TypeError, json.JSONDecodeError):
            envelope = {}
        CALLS.append(
            {
                "stage": _stage["name"],
                "system_chars": len(command[command.index("--system-prompt") + 1]),
                "prompt_chars": len(command[2]),
                "schema_chars": len(command[command.index("--json-schema") + 1]),
                "duration_api_ms": envelope.get("duration_api_ms") or envelope.get("duration_ms"),
                "cost_usd_reported": envelope.get("total_cost_usd"),
                "model_usage": envelope.get("modelUsage"),
                "usage": envelope.get("usage"),
            }
        )
    return completed


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--topics", nargs="+", default=["한국사", "과학 상식", "세계 지리"])
    parser.add_argument("--out", type=Path, default=Path(__file__).with_name("results.json"))
    args = parser.parse_args()

    subprocess.run = _recording_run  # claude_cli.run_command가 호출 시점에 이 이름을 찾는다
    config = load_config(REPO_ROOT / "config.example.yaml")
    quiz = get_type("quiz")

    runs = []
    for topic in args.topics:
        start = len(CALLS)
        started = time.monotonic()
        _stage["name"] = "content(generate+verify)"
        content = quiz.generator(topic=topic, config=config)
        scenes = quiz.scene_template(content, config=config)
        _stage["name"] = "metadata"
        metadata_generator.generate(scenes, config=config, source=None)
        calls = CALLS[start:]
        runs.append(
            {
                "topic": topic,
                "wall_sec": round(time.monotonic() - started, 1),
                "question_count": len(content["questions"]),
                "verify_status": [q.get("verify", {}).get("status") for q in content["questions"]],
                "calls": calls,
            }
        )
        print(f"{topic}: {len(calls)}회 호출, {runs[-1]['wall_sec']}s", flush=True)

    args.out.write_text(
        json.dumps({"measured_at": time.strftime("%Y-%m-%d"), "runs": runs}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
