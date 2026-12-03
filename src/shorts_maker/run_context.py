"""run 출력 디렉터리 생성과 실행 로그 설정.

한 번의 실행은 `outputs/run-{timestamp}/` 하나를 소유한다. **기존 run을 덮어쓰지 않는 것이
불변식이다** — 같은 초에 두 번 실행되면 `-2`, `-3` 접미사를 붙인다. 산출물 검수와 재실행
비교(PRD 2장, 13장)가 이전 run이 남아 있는 것에 의존하기 때문이다.
"""

from __future__ import annotations

import json
import logging
import os
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from . import PACKAGE_LOGGER

RUN_DIR_PREFIX = "run-"
TIMESTAMP_FORMAT = "%Y%m%d-%H%M%S"
LOG_FILENAME = "run.log"

# 같은 초에 이만큼 실행되는 것은 정상 사용이 아니다. 무한 루프를 막는 상한.
MAX_SAME_SECOND_RUNS = 1000


@dataclass(frozen=True)
class RunContext:
    """이번 실행이 산출물을 쓰는 위치."""

    run_dir: Path
    log_path: Path
    started_at: datetime


def create_run_dir(output_root: Path, started_at: datetime) -> Path:
    """`output_root` 아래에 이번 run 전용 디렉터리를 새로 만든다.

    이미 있는 디렉터리를 반환하지 않는다. `mkdir(exist_ok=False)`로 만들기 때문에
    두 프로세스가 같은 초에 시작해도 서로의 run을 침범하지 않는다.
    """
    output_root.mkdir(parents=True, exist_ok=True)
    base = f"{RUN_DIR_PREFIX}{started_at.strftime(TIMESTAMP_FORMAT)}"

    for attempt in range(1, MAX_SAME_SECOND_RUNS + 1):
        name = base if attempt == 1 else f"{base}-{attempt}"
        candidate = output_root / name
        try:
            candidate.mkdir()
        except FileExistsError:
            continue
        return candidate

    raise RuntimeError(
        f"{output_root}에 {base}로 시작하는 run 디렉터리가 "
        f"{MAX_SAME_SECOND_RUNS}개 있다. 오래된 run을 정리한 뒤 다시 실행한다."
    )


def start_run(output_root: Path, started_at: datetime | None = None) -> RunContext:
    """run 디렉터리를 만들고 컨텍스트를 돌려준다."""
    started_at = started_at or datetime.now()
    run_dir = create_run_dir(output_root, started_at)
    return RunContext(
        run_dir=run_dir,
        log_path=run_dir / LOG_FILENAME,
        started_at=started_at,
    )


def start_named_run(
    parent: Path, name: str, started_at: datetime | None = None
) -> RunContext:
    """`parent/name`을 run 디렉터리로 만든다 (#154).

    한 파일을 여러 편으로 나눈 실행은 상위 디렉터리(`create_run_dir`가 만든 `run-{timestamp}`)
    하나 아래에 `long/`·`short-01/`…을 둔다. **각각이 온전한 run 디렉터리다** — 이어 돌리기·
    재생성·앱이 하나씩 그대로 연다. 이름은 호출자가 정하고, 이미 있으면 덮어쓰지 않고 실패한다.
    """
    started_at = started_at or datetime.now()
    run_dir = parent / name
    run_dir.mkdir(exist_ok=False)
    return RunContext(run_dir=run_dir, log_path=run_dir / LOG_FILENAME, started_at=started_at)


def serialize_artifact(data: Any) -> str:
    """산출물 JSON의 파일 표현.

    **사람이 읽고 고치는 파일이다** (퀴즈 스펙 3.1: `quiz.json`이 검수 원본). 그래서
    들여쓰기를 넣고 한글을 이스케이프하지 않는다. 쓰는 경로가 파이프라인 하나가 아니므로
    (앱이 `project.json`을 다시 쓴다, #26) 형식은 여기 한 곳에 둔다 — 두 경로가 다른 모양을
    내면 사람이 앱으로 저장한 것만으로 diff가 생긴다.
    """
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"


def write_artifact(run_dir: Path, name: str, data: Any) -> Path:
    """산출물 JSON을 run 디렉터리에 쓴다.

    파일명은 호출자가 준다 — 타입 전용 산출물의 이름을 이 모듈이 알면 공통 파이프라인이
    타입을 알게 된다 (퀴즈 스펙 1.1).

    **덮어쓰기를 전제하지 않는다.** 파이프라인은 매번 새 run 디렉터리에 쓰므로 손상시킬
    원본이 없다. 이미 있는 파일을 고쳐 쓰는 쪽(앱의 저장)은 `api.write_atomically`다.
    """
    path = run_dir / name
    path.write_text(serialize_artifact(data), encoding="utf-8")
    return path


def write_text_artifact(run_dir: Path, name: str, content: str) -> Path:
    """텍스트 산출물을 run 디렉터리에 쓴다 (`captions.srt`, `config.used.yaml`).

    JSON이 아닌 산출물이라 직렬화가 없을 뿐, 위와 같은 자리다. **줄 끝은 손대지 않는다** —
    호출자가 만든 문자열이 그대로 파일이 되어야 SRT 블록 구분(빈 줄)이 흔들리지 않는다.

    직렬화는 호출자가 소유한다 — 설정 기록(#92)의 형식은 `config.serialize_config`가 정하고,
    그 계약이 `config.SPEC`이라 여기 JSON 산출물과 같은 표현을 쓸 수 없다.
    """
    path = run_dir / name
    path.write_text(content, encoding="utf-8", newline="\n")
    return path


# --- 이미 있는 파일을 바꿔 끼우는 자리 ---------------------------------------------


def staging_path(path: Path) -> Path:
    """`path`를 바꿔 끼우기 전에 쓰는 임시 경로.

    **확장자를 유지한다.** FFmpeg는 출력 형식을 확장자로 정하므로 `voice.mp3.tmp-123`처럼
    뒤에 붙이면 "Unable to find a suitable output format"으로 실패한다 — 재생성(#77)이
    합성 트랙을 임시 파일에 만드는 경로가 그것이다.

    **같은 디렉터리다.** `os.replace`는 볼륨을 넘지 못하고, run 디렉터리는 다른 드라이브일
    수 있다.
    """
    return path.with_name(f"{path.stem}.tmp-{os.getpid()}{path.suffix}")


def stage_text(path: Path, content: str) -> Path:
    """`path`의 임시 파일에 내용을 쓰고 그 경로를 돌려준다. 교체는 `commit_staged`가 한다.

    교체 전 `fsync`는 내용이 디스크에 닿기 전에 디렉터리 엔트리만 바뀌는 것을 막는다.
    """
    temporary = staging_path(path)
    with temporary.open("w", encoding="utf-8", newline="\n") as stream:
        stream.write(content)
        stream.flush()
        os.fsync(stream.fileno())
    return temporary


def commit_staged(staged: Iterable[tuple[Path, Path]]) -> None:
    """`(임시, 최종)` 쌍을 차례로 바꿔 끼운다.

    **전부 만든 뒤에 부르는 자리다** (#77). 여러 산출물이 한 실행의 결과일 때, 만드는 도중에
    실패하면 이전 파일들이 그대로 남아야 한다 — 하나씩 제자리에 쓰면 반쯤 갱신된 run
    디렉터리가 남고 그 상태는 어느 파일이 낡았는지 말해 주지 않는다.
    """
    for temporary, destination in staged:
        os.replace(temporary, destination)


def discard_staged(staged: Iterable[tuple[Path, Path]]) -> None:
    """만들다 만 임시 파일을 치운다. 없어도 실패하지 않는다."""
    for temporary, _ in staged:
        temporary.unlink(missing_ok=True)


@contextmanager
def run_logging(log_path: Path, *, verbose: bool = False) -> Iterator[logging.Logger]:
    """실행 로그를 콘솔과 `run.log`에 동시에 남긴다.

    **`run.log`는 항상 DEBUG까지 남기고, `verbose`는 콘솔에만 영향을 준다.** run.log는
    사후 검수·재현용 기록이므로(PRD 2장, 13장) 사용자가 그때 `--verbose`를 붙였는지에
    따라 내용이 달라지면 안 된다. 해석된 설정 전체처럼 양이 많아 콘솔에는 부담스럽지만
    기록으로는 반드시 필요한 항목이 여기 해당한다.

    핸들러를 종료 시 반드시 떼어낸다. 한 프로세스에서 여러 run을 돌리면(테스트, 이후의
    앱 백엔드) 핸들러가 누적되어 로그가 이전 run의 파일로도 새어 나간다.
    """
    logger = logging.getLogger(PACKAGE_LOGGER)
    logger.setLevel(logging.DEBUG)
    logger.propagate = False

    formatter = logging.Formatter(
        fmt="%(asctime)s %(levelname)-7s %(message)s",
        datefmt="%H:%M:%S",
    )
    file_handler = logging.FileHandler(log_path, encoding="utf-8")
    file_handler.setFormatter(formatter)
    file_handler.setLevel(logging.DEBUG)
    console_handler = logging.StreamHandler()
    console_handler.setFormatter(formatter)
    console_handler.setLevel(logging.DEBUG if verbose else logging.INFO)

    handlers: list[logging.Handler] = [file_handler, console_handler]
    for handler in handlers:
        logger.addHandler(handler)
    try:
        yield logger
    finally:
        for handler in handlers:
            logger.removeHandler(handler)
            handler.close()
