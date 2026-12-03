"""CLI 진입점.

이번 단계에서 하는 일은 입력을 검증하고, run 디렉터리를 만들고, **해석된 설정을 그 안에
기록하고**(#92 — 재생성이 cwd를 다시 보지 않게 하는 것이 목적이다), **타입의 콘텐츠 생성기를
불러 그 산출물을 쓰고, 검수가 필요한 항목을 경고한 뒤, 타입의 장면 템플릿으로 `scenes.json`
초안을 쓰고, 그 초안에서 `metadata.json`을 만들고, 낭독 장면의 세그먼트 오디오를 합성한 뒤
그 실측 길이로 타임라인을 확정해 `voice.mp3`와 `captions.srt`를 만들고, `project.json`을
남긴 다음 최종 mp4까지 렌더하는 것**이다. 화면에 그리는 오버레이는 #20~#23이
붙인다.

- 검수 경고는 "콘텐츠 검증이 끝나고 파이프라인이 계속 진행하는 지점"에 있다. 렌더가 뒤에
  붙어도 그 앞자리에 그대로 남는다. **기본 동작은 경고 후 진행이다** — MVP의 검수 주체는
  사람이고 사람은 산출물이 있어야 검수한다 (PRD 2장). 멈추는 것은 `--fail-on-flagged`를
  지정한 쪽(배치 실행, 이후의 앱 자동화)의 선택이다.
- 무엇이 검수 대상인지는 타입이 정한다. 파이프라인은 `ContentIssue` 세 칸을 읽어 옮길 뿐
  `confidence`도 임계값도 모른다 (퀴즈 스펙 1.1).

- **`--quiz-file`은 LLM을 부르지 않는 갈래다** (#144). 사람이 완성한 콘텐츠와 메타데이터를
  타입이 읽고(`ShortsType.load_content`), 생성기·메타데이터 생성기 자리를 그 내용이 대신한다.
  파일 형식은 타입이 소유하므로 여기는 플래그 이름 말고 칸 이름을 모른다.
- 입력 세 갈래는 **배타 그룹**이고 정확히 하나가 필수다. 무엇이 들어왔는지를 하나의 값으로
  합치는 것은 `source.py`이며, 파이프라인이 받는 것은 `SourceInput` 하나다 (#94, #95).
  가져오기·추출·거부도 그쪽에 있다 — 여기는 어느 갈래였는지만 본다.
- **`--resume`은 그 배타 그룹의 네 번째다** (#36). 새 run 디렉터리를 만들지 않고 기존 것을
  이어 돌리므로 위 검증도 `run()`도 지나지 않는다 — 그쪽의 진입점은 `_resume`이고 판단은
  전부 `resume.py`에 있다.
- **`--format long`은 `--quiz-file`과만 쓴다** (#153). LLM이 문제를 만드는 갈래는 문제 수가
  `quiz.question_count`(3~5)이고 롱폼은 10~30문제다. 형식은 `scenes.json`의 `format` 칸으로
  남기고(`with_format`), 그 뒤의 단계는 인자가 아니라 그 칸을 읽는다 — 이어 돌리기·재생성이
  같은 형식으로 다시 그리는 근거가 그것이다.
- **`--format all`은 한 파일에서 롱폼 1편과 쇼츠 여러 편을 만든다** (#154). 어떻게 나눌지는
  타입이 정하고(`ShortsType.split_content`), 여기는 상위 디렉터리 하나 아래에 편마다 온전한 run
  디렉터리(`long/`·`short-01/`…)를 만들어 같은 `run()`을 돌린다. **한 편이 실패해도 나머지를
  계속 만들고** 끝에 편마다 결과를 요약한다. 실패한 편은 그 하위 디렉터리에 `--resume`이다.
- 산출물 파일명은 타입 선언(`content_artifact`)에서 나온다. 여기 `quiz.json`을 적으면
  공통 파이프라인이 타입을 알게 되고 `tests/test_type_boundary.py`가 깨진다.
- 산출물 검증은 생성기가 한다. 파이프라인은 타입 전용 스키마를 열 수 없다 (퀴즈 스펙 1.1).
- 설정 키별 CLI 플래그(`--voice` 등)는 그 값을 실제로 쓰는 이슈가 추가한다. 여기서는
  `--config`와 우선순위 규칙만 제공한다.
"""

from __future__ import annotations

import argparse
import logging
import sys
from datetime import datetime
from pathlib import Path

from . import (
    __version__,
    captions,
    frames,
    metadata_generator,
    narration,
    project,
    resume,
    timeline,
    video_renderer,
)
from .captions import CaptionError
from .config import (
    DEFAULT_CONFIG_FILENAME,
    RUN_CONFIG_FILENAME,
    Config,
    ConfigError,
    load_config,
    serialize_config,
)
from .llm import LLMError, validate_providers
from .resume import FORCE_TARGETS, ResumeError
from .run_context import (
    LOG_FILENAME,
    RunContext,
    create_run_dir,
    run_logging,
    start_named_run,
    start_run,
    write_artifact,
    write_text_artifact,
)
from .schemas import (
    METADATA_SCHEMA,
    PROJECT_SCHEMA,
    SCENES_SCHEMA,
    SOURCE_SCHEMA,
    SchemaError,
    validate_scenes,
)
from .schemas.scenes import DEFAULT_FORMAT, FORMATS, with_format
from .shorts_types import (
    DEFAULT_TYPE,
    AuthoredContent,
    AuthoredSplit,
    ContentFileError,
    ContentIssue,
    ShortsType,
    ShortsTypeError,
    available_types,
    get_type,
)
from .source import SourceError, SourceInput, from_text_file, from_topic, from_url
from .timeline import TimelineError
from .tts import TTSError, create_synthesizer, validate_tts_provider
from .video_renderer import RenderError

DEFAULT_OUTPUT_ROOT = Path("outputs")

ALL_FORMATS = "all"
"""`--format all` (#154). `scenes.json`의 형식(`FORMATS`)이 아니라 CLI 값이다 — 한 파일에서
롱폼 1편과 쇼츠 여러 편을 만들라는 뜻이고, 각 편의 `scenes.json`에는 `short`·`long`이 남는다."""

EXIT_OK = 0
EXIT_RUNTIME_ERROR = 1
# 인자 오류는 argparse가 종료 코드 2로 처리한다.
EXIT_CONFIG_ERROR = 3
EXIT_FLAGGED = 4
"""`--fail-on-flagged`로 멈췄다. **실패와 구분되는 코드다** — 산출물은 정상적으로 남아
있고 사람의 검수를 기다리는 상태다. 배치 스크립트가 이 둘을 같은 코드로 받으면 "생성이
깨졌다"와 "검수가 필요하다"에 같은 대응을 하게 된다."""


def _force_utf8_console() -> None:
    """콘솔 출력을 UTF-8로 고정한다.

    Windows에서 출력을 파이프나 파일로 리다이렉트하면 stdout/stderr이 로케일 인코딩
    (여기서는 cp949)을 쓴다. 로그 메시지가 한국어이므로 인코딩할 수 없는 문자가 섞이면
    `UnicodeEncodeError`가 나거나 `\\u2014` 같은 이스케이프가 그대로 출력된다.
    """
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue  # 리다이렉트된 스트림이 TextIOWrapper가 아닐 수 있다 (테스트 캡처 등)
        try:
            reconfigure(encoding="utf-8", errors="replace")
        except (ValueError, OSError):
            pass  # 인코딩을 못 바꿔도 실행 자체를 막지는 않는다


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="shorts-maker",
        description=(
            "주제 한 줄·원문 파일·링크 중 하나를 입력받아 세로형 쇼츠를 생성한다. "
            "문제를 다 쓴 파일은 --quiz-file로 넣으면 LLM 없이 그대로 만들고, "
            "--format long이면 가로 16:9 롱폼으로, --format all이면 롱폼과 쇼츠 여러 편을 "
            "한 번에 만든다. "
            "실패한 실행은 --resume으로 이어 돌리고, 만든 영상의 장면별 정지 프레임은 "
            "--frames로 뽑는다."
        ),
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    # 입력 세 갈래 (PRD 6.1). **정확히 하나가 필수다** — 둘을 함께 주면 어느 것이 콘텐츠의
    # 근거인지 말할 수 없고, 하나도 주지 않으면 만들 것이 없다. argparse가 종료 코드 2로
    # 막으므로 아래 검증 어디에도 "입력이 없다" 분기가 없다.
    #
    # 세 인자 모두 SUPPRESS를 쓴다. 하나만 값을 가지므로 나머지는 **속성 자체가 없고**,
    # 그것이 곧 "이 갈래가 아니다"의 표현이다 (`_resolve_input`). None을 기본값으로 두면
    # --help에 의미 없는 "(default: None)"이 세 줄 붙는다.
    inputs = parser.add_mutually_exclusive_group(required=True)
    inputs.add_argument(
        "--topic",
        metavar="주제",
        default=argparse.SUPPRESS,
        help="쇼츠로 만들 주제 한 줄",
    )
    inputs.add_argument(
        "--text-file",
        dest="text_file",
        type=Path,
        default=argparse.SUPPRESS,
        metavar="경로",
        help="원문 텍스트 파일. 첫 비어 있지 않은 줄이 제목이 된다",
    )
    inputs.add_argument(
        "--url",
        default=argparse.SUPPRESS,
        metavar="링크",
        help="본문을 추출할 링크. trafilatura가 필요하다 (pip install 'youtube-shorts-maker[source]')",
    )
    # 완성된 문제 파일 (#144). `--text-file`과 이름이 비슷하지만 그쪽은 LLM이 문제를 만들
    # 원문이고, 이쪽은 문제·정답·해설·업로드 메타데이터가 다 적힌 파일이다.
    inputs.add_argument(
        "--quiz-file",
        dest="content_file",
        type=Path,
        default=argparse.SUPPRESS,
        metavar="경로",
        help="문제·정답·해설·메타데이터를 다 쓴 YAML 파일. LLM을 부르지 않는다 (형식: docs/types/quiz.md)",
    )
    # **네 번째 입력이다** (#36). 앞의 셋과 배타인 이유는 이쪽이 만들 것을 이미 가진 run
    # 디렉터리를 가리키기 때문이다 — 함께 주면 새로 만들 것인지 이어 돌릴 것인지 말할 수 없다.
    inputs.add_argument(
        "--resume",
        dest="resume_dir",
        type=Path,
        default=argparse.SUPPRESS,
        metavar="경로",
        help="이어서 돌릴 기존 run 디렉터리. 없는 산출물만 만들고 모델은 부르지 않는다",
    )
    # **다섯 번째 입력이다** (#163). `--resume`처럼 기존 run 디렉터리를 가리키고 아무것도 새로
    # 만들지 않는다 — 장면별 정지 프레임 PNG만 그 안의 `frames/`에 쓴다.
    inputs.add_argument(
        "--frames",
        dest="frames_dir",
        type=Path,
        default=argparse.SUPPRESS,
        metavar="경로",
        help="기존 run 디렉터리의 장면별 정지 프레임을 그 안의 frames/에 PNG로 뽑는다. 렌더하지 않는다",
    )
    parser.add_argument(
        "--type",
        dest="shorts_type",
        # 선택지도 --help 출력도 레지스트리에서 나온다. 타입을 등록하면 따라온다.
        choices=available_types(),
        # 아래 넷은 **생성 전용 인자다.** SUPPRESS를 쓰는 이유가 기본값 표시가 아니라
        # `--resume`과 함께 왔는지 알아야 하기 때문이다 — 기본값을 여기 두면 "주지 않았다"와
        # "기본값을 줬다"가 갈리지 않아 조용히 무시하게 된다 (`_fill_generation_defaults`).
        default=argparse.SUPPRESS,
        help=f"쇼츠 타입 (기본 {DEFAULT_TYPE})",
    )
    parser.add_argument(
        "--out",
        dest="output_root",
        type=Path,
        default=argparse.SUPPRESS,
        metavar="경로",
        help=f"run 디렉터리를 만들 상위 경로 (기본 {DEFAULT_OUTPUT_ROOT})",
    )
    parser.add_argument(
        "--format",
        dest="video_format",
        choices=(*FORMATS, ALL_FORMATS),
        # `--type`과 같은 이유로 SUPPRESS다 — 생성 전용 인자다 (`GENERATION_ONLY`).
        default=argparse.SUPPRESS,
        help=(
            f"화면 형식. short는 세로 쇼츠(3~5문제), long은 가로 16:9 롱폼(10~30문제, "
            f"--quiz-file 전용), all은 한 파일(3~30문제)에서 롱폼 1편과 3~5문제 쇼츠 여러 편 "
            f"(--quiz-file 전용, 10문제 미만이면 쇼츠만) (기본 {DEFAULT_FORMAT})"
        ),
    )
    parser.add_argument(
        "--config",
        dest="config_path",
        type=Path,
        # --topic과 같은 이유로 SUPPRESS를 쓴다. 기본 동작은 아래 help 문구가 설명하므로
        # "(default: None)"이 붙으면 노이즈다.
        default=argparse.SUPPRESS,
        metavar="경로",
        help=f"설정 파일 경로 (미지정 시 실행 디렉터리의 {DEFAULT_CONFIG_FILENAME}, 없으면 기본값)",
    )
    parser.add_argument(
        "--fail-on-flagged",
        dest="fail_on_flagged",
        action="store_true",
        default=argparse.SUPPRESS,
        help="검수 필요 항목이 하나라도 있으면 0이 아닌 종료 코드로 멈춘다 (기본은 경고 후 진행)",
    )
    parser.add_argument(
        "--force",
        dest="force",
        action="append",
        choices=FORCE_TARGETS,
        default=argparse.SUPPRESS,
        help="`--resume`에서 산출물이 있어도 다시 실행할 단계 (여러 번 지정 가능)",
    )
    parser.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help="디버그 로그를 콘솔에도 출력 (run.log에는 항상 남는다)",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return parser


def _callable_name(target: object) -> str:
    """로그에 남길 이름. 어느 구현이 물렸는지가 run.log만 보고 드러나야 한다."""
    qualname = getattr(target, "__qualname__", None) or type(target).__qualname__
    module = getattr(target, "__module__", None)
    return f"{module}.{qualname}" if module else qualname


def run(
    args: argparse.Namespace,
    config: Config,
    shorts_type: ShortsType,
    source: SourceInput | AuthoredContent,
    *,
    context: RunContext | None = None,
    video_format: str | None = None,
    part: str | None = None,
    notes: tuple[str, ...] = (),
) -> tuple[RunContext, list[ContentIssue], Path]:
    """run 디렉터리를 만들고 실행 정보를 로그에 남긴다. 검수 필요 항목과 최종 mp4를 돌려준다.

    `source`가 `AuthoredContent`면 콘텐츠와 메타데이터가 이미 완성돼 있다 (#144) — 생성기와
    메타데이터 생성기 자리를 그 내용이 대신하고, 나머지 단계는 같은 길을 지난다.

    `context`·`video_format`은 한 파일을 나눈 실행(#154)이 준다 — 편마다 하위 디렉터리와 형식이
    정해져 있다. 없으면 `--out` 아래 새 run 디렉터리와 `--format`이다. `part`는 이 run이 나눈
    실행의 몇 번째 편인지(INFO), `notes`는 그 실행 전체에 걸린 경고(WARNING)이고 편마다
    `run.log`에 남긴다.
    """
    authored = source if isinstance(source, AuthoredContent) else None
    video_format = video_format or args.video_format
    if context is None:
        context = start_run(args.output_root, datetime.now())

    with run_logging(context.log_path, verbose=args.verbose) as logger:
        logger.info("run 시작 %s", context.started_at.isoformat(timespec="seconds"))
        logger.info("run 디렉터리 %s", context.run_dir)
        logger.info("타입 %s", shorts_type.name)
        logger.info("화면 형식 %s", video_format)
        if part is not None:
            logger.info("%s", part)
        for note in notes:
            logger.warning("%s", note)
        if authored is not None:
            logger.info("완성된 콘텐츠 파일 %s — LLM을 부르지 않는다", authored.path)
            logger.info("콘텐츠 항목 수는 파일이 정한다 — 설정의 항목 수는 이 run에 쓰이지 않는다")
        else:
            logger.info("주제 %s", source.topic)
        logger.debug("콘텐츠 생성기 %s", _callable_name(shorts_type.generator))
        logger.debug("장면 템플릿 %s", _callable_name(shorts_type.scene_template))
        # 타입 전용 산출물 목록을 남긴다. 나중에 "왜 script.txt가 없지"를 run.log로 답한다.
        logger.debug("타입 전용 산출물 %s", ", ".join(shorts_type.artifacts()))
        if config.source is None:
            logger.info("설정 파일 없음 — 기본값 사용")
        else:
            logger.info("설정 파일 %s", config.source)
        # 해석된 설정 전체를 남긴다. 나중에 "왜 저 목소리로 나왔지"를 run.log만 보고
        # 답할 수 있어야 한다. 콘솔에는 --verbose일 때만 나온다.
        for key, value in config.flatten():
            logger.debug("설정 %s = %s", key, value)
        logger.debug("python %s", sys.version.split()[0])
        logger.debug("출력 상위 경로 %s", args.output_root.resolve())

        # 해석된 설정을 기계가 읽을 수 있는 모양으로도 남긴다 (#92). **산출물 중 가장
        # 먼저 쓴다** — 어느 단계에서 실패하든 그 run이 어떤 값으로 돌았는지가 남아야 하고,
        # 재생성(#77)·실패 재실행(#36)이 읽는 것이 이 파일이다. 위 DEBUG 줄과 같은 값이지만
        # 로그는 사람이 읽는 기록이라 되읽을 수 없다.
        recorded = write_text_artifact(
            context.run_dir, RUN_CONFIG_FILENAME, serialize_config(config)
        )
        logger.info("%s 생성 완료", recorded.name)

        # 입력 기록 (#94). **설정 기록 다음, 콘텐츠 생성보다 앞이다** — 어느 단계에서
        # 실패하든 "무엇을 입력으로 받았는지"가 남아야 한다. `--topic` 경로에는 기록이 없고
        # 없는 것이 실패가 아니다 (PRD 6.2 표).
        if authored is None and source.record is not None:
            written = write_artifact(context.run_dir, SOURCE_SCHEMA.name, source.record)
            logger.info(
                # 출처를 함께 낸다. 링크 경로에서 이 값은 **리다이렉트가 도착한 URL**이라
                # 사용자가 친 주소와 다를 수 있고, 통과한 페이지를 보는 것은 사람이다 (#95).
                "%s 생성 완료 — %s %s, 원문 %d자, 제목 %s",
                written.name,
                source.record["kind"],
                source.record["path"] or source.record["url"],
                source.record["char_count"],
                source.record["title"],
            )
            if not shorts_type.produces_summary:
                # 조용히 버리면 "기사를 줬는데 왜 이 문제가 나왔지"의 답이 없다 (#94).
                # 본문을 소비하는 것은 요약·대본(#32)이고 그 경로를 쓰는 타입이 아직 없다.
                logger.info(
                    "%s 타입은 원문을 콘텐츠 생성에 쓰지 않는다 — 생성기에 가는 것은 제목뿐이고 "
                    "본문은 %s에만 남는다",
                    shorts_type.name,
                    written.name,
                )

        if authored is not None:
            # 파일은 run 디렉터리를 만들기 전에 이미 검증했다 (`main`).
            content = authored.content
        else:
            logger.info("콘텐츠 생성 중 — 모델 호출은 수십 초가 걸린다")
            try:
                content = shorts_type.generator(topic=source.topic, config=config)
            except (LLMError, SchemaError) as error:
                # run.log에 원인을 남기고 넘긴다. 콘솔 메시지는 main이 낸다.
                logger.error("콘텐츠 생성 실패 — %s", error)
                raise

        # 판정을 산출물보다 먼저 확정한다. 경고만 하고 파일에는 남기지 않으면 콘솔을
        # 놓친 사람과 앱(#30)이 다른 상태를 보게 된다.
        issues = shorts_type.review(content, config=config)

        path = write_artifact(context.run_dir, shorts_type.content_artifact, content)
        logger.info("%s 생성 완료", path.name)

        # 게이트 자리. 렌더는 이 뒤에 있고, 경고가 그것을 막지 않는다 (#24가 확인한다).
        _warn_about(logger, issues, artifact=path.name)

        # 장면 분할. 여기부터 뒤는 타입을 모른다 — 공통 파이프라인이 읽는 것은
        # `scenes.json` 하나다 (퀴즈 스펙 1.1, PRD 7.4.1).
        try:
            # 형식은 템플릿이 아니라 여기서 얹는다 (`with_format`). 장면 구성은 형식과 무관하다.
            scenes = with_format(
                shorts_type.scene_template(content, config=config), video_format
            )
            validate_scenes(scenes)
        except SchemaError as error:
            # 초안이 계약을 어겼다는 뜻이므로 원인은 타입의 장면 템플릿에 있다.
            logger.error("장면 구성 실패 — %s", error)
            raise
        # 파일명은 스키마가 확정한다. `scenes.json`은 타입과 무관한 공통 산출물이다.
        scenes_path = write_artifact(context.run_dir, SCENES_SCHEMA.name, scenes)
        logger.info("%s 생성 완료 — 장면 %d개", scenes_path.name, len(scenes["scenes"]))

        # 퀴즈 스펙 4장의 파이프라인 그림은 메타데이터를 렌더 뒤에 두지만, 입력은 장면
        # 초안이고 오디오 길이·렌더 결과와 무관하다 (PRD 7.8). 렌더가 붙어도 여기서
        # 옮길 이유가 없다 — 렌더가 실패해도 남아야 하는 산출물이다 (PRD 6.2 표).
        if authored is not None:
            # 사람이 파일에 적은 제목·설명·태그다. 없으면 파일 단계에서 이미 멈췄다 —
            # 빠진 칸을 LLM으로 채우면 이 경로의 "LLM 호출 0회"가 깨진다 (#144).
            metadata = authored.metadata
        else:
            logger.info("메타데이터 생성 중")
            try:
                # 출처는 입력이 정한다 — 링크 경로만 값이 있고 `source.json`의 `url`과 같은
                # 값이다 (#100). 여기서 그 파일을 다시 읽지 않는다.
                metadata = metadata_generator.generate(
                    scenes, config=config, source=source.attribution
                )
            except (LLMError, SchemaError) as error:
                logger.error("메타데이터 생성 실패 — %s", error)
                raise
        metadata_path = write_artifact(context.run_dir, METADATA_SCHEMA.name, metadata)
        logger.info("%s 생성 완료", metadata_path.name)

        # 낭독 세그먼트. 여기서 채우는 것은 `audio`·`audio_duration`뿐이고, 그 실측값으로
        # `duration`과 `narration_offset`을 확정하는 것은 바로 아래 타임라인 단계다.
        # 메타데이터보다 뒤에 두는 이유는 위와 같다 — 합성이 실패해도 남아야 하는 산출물이
        # 앞에 있어야 한다.
        logger.info("낭독 세그먼트 합성 중 — 낭독 장면마다 오디오 파일 하나를 만든다")
        try:
            scenes = narration.synthesize_segments(
                scenes, run_dir=context.run_dir, synthesizer=create_synthesizer(config)
            )
        except (TTSError, SchemaError) as error:
            logger.error("세그먼트 합성 실패 — %s", error)
            raise

        durations = [
            scene["audio_duration"] for scene in scenes["scenes"] if scene.get("narrate")
        ]
        if durations:
            write_artifact(context.run_dir, SCENES_SCHEMA.name, scenes)
            logger.info(
                "세그먼트 %d개 생성 완료 — 총 낭독 %.2f초, %s 갱신",
                len(durations),
                sum(durations),
                scenes_path.name,
            )
        else:
            # 낭독 장면이 없으면 세그먼트도 없다 (PRD 6.2 표). 길이 확정은 그래도 해야
            # 하므로 아래 단계를 건너뛰지 않는다.
            logger.info("낭독 장면이 없어 세그먼트를 만들지 않았다")

        # 타임라인 확정. 여기서 `scenes.json`이 확정 상태가 되고, 이후 단계(자막·렌더)는
        # 확정 상태만 입력으로 받는다 (퀴즈 스펙 4장).
        logger.info("타임라인 확정 중 — 실측 길이로 duration과 낭독 오프셋을 정한다")
        try:
            scenes = timeline.finalize(scenes, run_dir=context.run_dir, config=config)
        except (TimelineError, SchemaError) as error:
            logger.error("타임라인 확정 실패 — %s", error)
            raise
        write_artifact(context.run_dir, SCENES_SCHEMA.name, scenes)
        logger.info(
            "%s 확정 완료 — 총 %.2f초",
            scenes_path.name,
            sum(scene["duration"] for scene in scenes["scenes"]),
        )

        # 자막. 여기부터는 확정 상태만 읽는다 — `captions.build`가 입구에서 확정 검증을
        # 다시 하므로, 확정을 거치지 않은 장면 목록이 타임코드로 새어 들어갈 길이 없다.
        try:
            cues = captions.build(scenes, config=config)
        except (CaptionError, SchemaError) as error:
            logger.error("자막 생성 실패 — %s", error)
            raise
        captions_path = write_text_artifact(
            context.run_dir, captions.CAPTIONS_NAME, captions.render(cues)
        )
        logger.info("%s 생성 완료 — 큐 %d개", captions_path.name, len(cues))

        # 렌더러의 입력 계약이다 (PRD 7.10). **렌더보다 먼저 쓴다** — `project.json`은 항상
        # 생성되고 최종 mp4는 렌더 성공 시에만 생성되므로(PRD 6.2 표), 렌더가
        # 실패한 run에도 값을 고쳐 다시 돌릴 파일이 남아야 한다.
        try:
            project_data = project.build(
                scenes, config=config, run_dir=context.run_dir
            )
        except SchemaError as error:
            logger.error("프로젝트 파일 생성 실패 — %s", error)
            raise
        project_path = write_artifact(context.run_dir, PROJECT_SCHEMA.name, project_data)
        logger.info(
            "%s 생성 완료 — 배경 %s",
            project_path.name,
            project_data["background"]["value"],
        )

        logger.info(
            "렌더 중 — %s 인코딩은 수십 초가 걸린다", video_renderer.describe(project_data)
        )
        try:
            output = video_renderer.render(
                project_data, scenes, run_dir=context.run_dir
            )
        except (RenderError, SchemaError) as error:
            logger.error("렌더 실패 — %s", error)
            raise
        logger.info("%s 생성 완료", output.name)

    return context, issues, output


def _warn_about(
    logger: logging.Logger, issues: list[ContentIssue], *, artifact: str
) -> None:
    """검수 필요 항목을 경고로 남긴다.

    **`WARNING`이라 `--verbose` 여부와 무관하게 콘솔과 `run.log` 양쪽에 남는다.**
    run.log는 사후 검수 기록이므로(`run_context.py`) 그때 `--verbose`를 붙였는지에 따라
    경고가 사라지면 안 된다.
    """
    if not issues:
        return

    logger.warning("검수 필요 %d건 — %s의 verify를 확인한 뒤 사용한다", len(issues), artifact)
    for issue in issues:
        logger.warning("  %s: %s — %s", issue.subject, issue.summary, issue.reason)


def _resolve_input(
    args: argparse.Namespace, config: Config, shorts_type: ShortsType
) -> SourceInput | AuthoredContent | AuthoredSplit:
    """CLI 인자를 파이프라인이 받는 입력 하나로 바꾼다 (#94).

    **"입력이 없다" 갈래가 없다.** argparse의 배타 그룹이 정확히 하나를 보장하므로(종료 코드
    2) 여기서 볼 것은 어느 갈래였는지뿐이고, 값이 없는 갈래는 속성 자체가 없다.

    Raises:
        SourceError: 원문을 읽을 수 없거나, 링크에서 본문을 얻지 못했을 때.
        ContentFileError: 완성된 콘텐츠 파일이 타입의 형식을 어겼을 때 (#144).
    """
    if (content_file := getattr(args, "content_file", None)) is not None:
        if args.video_format == ALL_FORMATS:
            return shorts_type.split_content(content_file, config=config)
        return shorts_type.load_content(
            content_file, config=config, video_format=args.video_format
        )
    if (topic := getattr(args, "topic", None)) is not None:
        return from_topic(topic)
    # 수집 시각은 여기서 잰다. run 시작 시각과 같은 값이 아니다 — run 디렉터리는 이
    # 검증을 통과한 뒤에 만들어지고, 기록이 말하는 것은 원문을 읽은 시각이다.
    if (text_file := getattr(args, "text_file", None)) is not None:
        return from_text_file(text_file, config=config, now=datetime.now())
    return from_url(args.url, config=config, now=datetime.now())


GENERATION_ONLY = {
    "shorts_type": "--type",
    "video_format": "--format",
    "output_root": "--out",
    "config_path": "--config",
    "fail_on_flagged": "--fail-on-flagged",
}
"""생성 실행에서만 뜻이 있는 인자 (dest → 플래그 이름).

`--resume`과 함께 오면 **거부한다.** 조용히 무시하면 사용자가 일어나지 않은 일을 일어났다고
믿는다 — 특히 `--config`가 그렇다: 이어 돌리기는 설정을 `config.used.yaml`에서 읽으므로
(#92) 다른 설정 파일을 준 사람은 그 값으로 돌았다고 생각하게 된다.
"""


def _fill_generation_defaults(args: argparse.Namespace) -> None:
    """SUPPRESS로 비워 둔 생성 전용 인자의 기본값을 채운다.

    기본값이 파서에 있으면 `--resume`과 함께 왔는지 알 수 없다 (`GENERATION_ONLY`). 그래서
    **기본값의 자리가 여기 하나다** — 값을 읽는 쪽마다 `getattr` 기본값을 적으면 같은 기본값이
    여러 곳에 생긴다.
    """
    args.shorts_type = getattr(args, "shorts_type", DEFAULT_TYPE)
    args.video_format = getattr(args, "video_format", DEFAULT_FORMAT)
    args.output_root = getattr(args, "output_root", DEFAULT_OUTPUT_ROOT)
    args.fail_on_flagged = getattr(args, "fail_on_flagged", False)


def _resume(args: argparse.Namespace) -> int:
    """기존 run 디렉터리를 이어서 돌린다 (#36).

    **로그는 그 run의 `run.log`에 이어 붙인다.** 이어 돌리기는 같은 run의 계속이므로 어느
    단계를 건너뛰고 무엇을 다시 만들었는지가 원래 실패 기록 바로 아래에 있어야 한다.

    **거부는 로그를 열기 전에 한다** (`resume.check`). run 디렉터리가 아닌 곳을 가리킨
    사람에게 남는 것이 로그 파일 하나여서는 안 되고, `FileHandler`는 없는 디렉터리에서
    실패한다.
    """
    run_dir = args.resume_dir
    try:
        resume.check(run_dir)
    except ResumeError as error:
        print(f"이어 돌릴 수 없다:\n{error}", file=sys.stderr)
        return EXIT_CONFIG_ERROR

    force = getattr(args, "force", [])
    with run_logging(run_dir / LOG_FILENAME, verbose=args.verbose) as logger:
        logger.info("이어 돌리기 시작 %s", datetime.now().isoformat(timespec="seconds"))
        logger.info("run 디렉터리 %s", run_dir)
        if force:
            logger.info("강제 재실행 %s", ", ".join(force))
        try:
            report = resume.resume(run_dir, force=force)
        except (ResumeError, ConfigError) as error:
            # 여기 오는 `ResumeError`는 강제 재실행 대상 오류뿐이다 — 산출물 확인은 위에서
            # 이미 지났다. `ConfigError`는 설정 기록이 계약을 어긴 경우다.
            logger.error("이어 돌리기 실패 — %s", error)
            print(f"이어 돌릴 수 없다:\n{error}", file=sys.stderr)
            return EXIT_CONFIG_ERROR
        except OSError as error:
            logger.error("이어 돌리기 실패 — %s", error)
            print(f"run 디렉터리에 쓸 수 없다: {error}", file=sys.stderr)
            return EXIT_RUNTIME_ERROR
        except (
            LLMError,
            SchemaError,
            TTSError,
            TimelineError,
            CaptionError,
            RenderError,
        ) as error:
            # 생성 실행과 같은 예외 집합이다 — 이어 돌리기가 부르는 단계가 그쪽의 부분집합
            # 이므로, 여기서 좁히면 새 단계가 붙을 때 스택트레이스가 새어 나간다.
            logger.error("이어 돌리기 실패 — %s", error)
            print(f"이어 돌리기 실패:\n{error}", file=sys.stderr)
            if raw := getattr(error, "raw", ""):
                print(raw, file=sys.stderr)
            return EXIT_RUNTIME_ERROR

        logger.info(
            "이어 돌리기 완료 — 다시 만든 것 %s / 그대로 쓴 것 %s (세그먼트 합성 %d개)",
            ", ".join(report.remade) or "없음",
            ", ".join(report.reused) or "없음",
            report.synthesized,
        )
    return EXIT_OK


def _frames(args: argparse.Namespace) -> int:
    """기존 run 디렉터리의 장면별 정지 프레임을 뽑는다 (#163).

    **`run.log`에 쓰지 않는다.** 산출물을 바꾸지 않는 확인 동작이고, 거부할 때 그 디렉터리에
    아무것도 쓰지 않아야 한다(`resume.check`와 같은 이유) — 결과는 콘솔에 경로로 말한다.
    """
    try:
        produced = frames.extract(args.frames_dir)
    except frames.FramesError as error:
        print(f"프레임을 뽑을 수 없다:\n{error}", file=sys.stderr)
        return EXIT_CONFIG_ERROR
    except SchemaError as error:
        print(f"프레임을 뽑을 수 없다 — 산출물이 계약을 어겼다:\n{error}", file=sys.stderr)
        return EXIT_CONFIG_ERROR
    except RenderError as error:
        print(f"프레임을 만들지 못했다:\n{error}", file=sys.stderr)
        if raw := getattr(error, "raw", ""):
            print(raw, file=sys.stderr)
        return EXIT_RUNTIME_ERROR

    for index, path in sorted(produced.items()):
        print(f"장면 {index:>3}  {path}")
    return EXIT_OK


def main(argv: list[str] | None = None) -> int:
    _force_utf8_console()
    parser = build_parser()
    args = parser.parse_args(argv)

    if hasattr(args, "frames_dir"):
        rejected = [flag for dest, flag in GENERATION_ONLY.items() if hasattr(args, dest)]
        if hasattr(args, "force"):
            rejected.append("--force")
        if rejected:
            print(
                f"--frames와 함께 쓸 수 없는 인자다: {', '.join(rejected)}\n"
                "정지 프레임은 그 run의 scenes.json·project.json으로 그린다.",
                file=sys.stderr,
            )
            return EXIT_CONFIG_ERROR
        return _frames(args)

    if hasattr(args, "resume_dir"):
        if rejected := [
            flag for dest, flag in GENERATION_ONLY.items() if hasattr(args, dest)
        ]:
            print(
                f"--resume과 함께 쓸 수 없는 인자다: {', '.join(rejected)}\n"
                "이어 돌리기는 그 run의 설정 기록(config.used.yaml)과 산출물로 돈다.",
                file=sys.stderr,
            )
            return EXIT_CONFIG_ERROR
        return _resume(args)

    if hasattr(args, "force"):
        print("--force는 --resume과 함께 쓴다.", file=sys.stderr)
        return EXIT_CONFIG_ERROR

    _fill_generation_defaults(args)

    # 롱폼은 완성된 문제 파일에서만 만든다 (#153). LLM 갈래는 문제 수가 설정의 3~5이고, 그대로
    # 진행하면 세로 문제 수로 가로 영상이 나온다 — 조용히 쇼츠로 바꾸는 것도 같은 이유로 하지
    # 않는다. 설정을 읽기 전에 본다: 인자 조합만으로 정해지는 거부다.
    if args.video_format != DEFAULT_FORMAT and not hasattr(args, "content_file"):
        print(
            f"--format {args.video_format}은 --quiz-file과 함께 쓴다. "
            "--topic·--text-file·--url은 LLM이 3~5문제 쇼츠를 만드는 경로다.",
            file=sys.stderr,
        )
        return EXIT_CONFIG_ERROR

    # 설정 검증을 run 디렉터리 생성보다 먼저 한다. 오타 하나 때문에 빈 run 디렉터리가
    # 쌓이면 검수할 산출물과 구분되지 않는다.
    try:
        config = load_config(getattr(args, "config_path", None))
    except ConfigError as error:
        print(f"설정 오류:\n{error}", file=sys.stderr)
        return EXIT_CONFIG_ERROR

    # 설정과 같은 이유로 run 디렉터리보다 먼저 검증한다. 등록되지 않은 타입이나 깨진
    # 타입 선언은 산출물을 하나도 만들 수 없으므로 빈 run 디렉터리를 남기지 않는다.
    try:
        shorts_type = get_type(args.shorts_type)
    except ShortsTypeError as error:
        print(f"쇼츠 타입 오류:\n{error}", file=sys.stderr)
        return EXIT_CONFIG_ERROR

    # 타입만 아는 설정 조건(퀴즈의 문제 수 3~5 등)도 여기서 본다. 값 하나가 범위를
    # 벗어난 것 때문에 빈 run 디렉터리가 쌓이면 검수할 산출물과 구분되지 않는다.
    try:
        shorts_type.check_config(config)
    except ConfigError as error:
        print(f"설정 오류:\n{error}", file=sys.stderr)
        return EXIT_CONFIG_ERROR

    # 같은 이유로 여기서 본다. 등록되지 않은 provider 이름은 설정 오타이고, 첫 LLM 호출까지
    # 가서야 드러나면 그 전에 만든 run 디렉터리가 남는다.
    try:
        validate_providers(config)
    except LLMError as error:
        print(f"LLM provider 오류:\n{error}", file=sys.stderr)
        return EXIT_CONFIG_ERROR

    # 같은 이유로 이름 검증이 여기 있다. 합성은 콘텐츠 생성·메타데이터가 끝난 뒤에야
    # 시작하므로, provider 오타를 그때 발견하면 LLM 호출 비용을 다 쓰고 버리게 된다.
    try:
        validate_tts_provider(config)
    except TTSError as error:
        print(f"TTS provider 오류:\n{error}", file=sys.stderr)
        return EXIT_CONFIG_ERROR

    # 입력도 같은 자리에서 본다 (#94). 없는 파일·빈 파일·상한 초과는 산출물을 하나도 만들
    # 수 없으므로 빈 run 디렉터리를 남기지 않는다. `SchemaError`가 여기 있는 것은 방어선이다
    # — 만든 기록이 계약을 어겼다면 `source.py`의 결함이고, 스택트레이스보다 원인 문구가 낫다.
    try:
        source = _resolve_input(args, config, shorts_type)
    except (SourceError, ContentFileError, SchemaError) as error:
        print(f"입력 오류:\n{error}", file=sys.stderr)
        return EXIT_CONFIG_ERROR

    if isinstance(source, AuthoredSplit):
        return _run_split(args, config, shorts_type, source)

    code, context, issues, _ = _execute(args, config, shorts_type, source)
    if code != EXIT_OK:
        return code

    if issues and args.fail_on_flagged:
        # 산출물은 이미 다 썼다. 멈추는 것은 이후 단계이지 이번 실행의 결과물이 아니다.
        print(
            f"검수 필요 항목이 {len(issues)}건이다 (--fail-on-flagged). "
            f"산출물은 {context.run_dir}에 남아 있다.",
            file=sys.stderr,
        )
        return EXIT_FLAGGED

    return EXIT_OK


def _execute(
    args: argparse.Namespace,
    config: Config,
    shorts_type: ShortsType,
    source: SourceInput | AuthoredContent,
    *,
    context: RunContext | None = None,
    video_format: str | None = None,
    part: str | None = None,
    notes: tuple[str, ...] = (),
) -> tuple[int, RunContext | None, list[ContentIssue], Path | None]:
    """`run()` 한 번과 그 실패의 콘솔 문구. (종료 코드, run, 검수 항목, 최종 mp4)를 돌려준다.

    실패해도 run 디렉터리는 남는다 — 나눈 실행(#154)이 실패한 편의 하위 디렉터리를 `--resume`
    대상으로 안내하려면 그 경로가 필요하다(`context`).
    """
    try:
        context, issues, output = run(
            args,
            config,
            shorts_type,
            source,
            context=context,
            video_format=video_format,
            part=part,
            notes=notes,
        )
    except OSError as error:
        # 쓰기 권한이 없거나 경로가 파일인 경우. 스택트레이스 대신 원인을 남긴다.
        print(f"run 디렉터리에 쓸 수 없다: {error}", file=sys.stderr)
        return EXIT_RUNTIME_ERROR, context, [], None
    except (
        LLMError,
        SchemaError,
        TTSError,
        TimelineError,
        CaptionError,
        RenderError,
    ) as error:
        # run 디렉터리는 남긴다 — run.log에 어느 단계에서 무슨 이유로 멈췄는지와 그때의
        # 설정이 들어 있다. 콘솔 문구가 단계를 특정하지 않는 이유가 그것이다 — 콘텐츠
        # 생성과 장면 구성이 같은 예외를 던지고, 구분은 run.log에 이미 있다.
        print(f"생성 실패:\n{error}", file=sys.stderr)
        # **원문을 함께 낸다** (#30). `RenderError`가 ffmpeg stderr를 사람이 읽는 문구와
        # 갈라 들고 있으므로(앱의 실패 카드가 둘을 다르게 그린다), 여기서 붙이지 않으면
        # 콘솔만 보는 CLI 사용자가 원인을 잃는다 — run.log에는 여전히 남는다.
        if raw := getattr(error, "raw", ""):
            print(raw, file=sys.stderr)
        return EXIT_RUNTIME_ERROR, context, [], None
    return EXIT_OK, context, issues, output


def _part_names(split: AuthoredSplit) -> list[str]:
    """편마다 하위 run 디렉터리 이름. 롱폼은 `long`, 쇼츠는 `short-01`부터 (PRD 6.2)."""
    names = []
    shorts = 0
    for part in split.parts:
        if part.video_format == "long":
            names.append("long")
        else:
            shorts += 1
            names.append(f"short-{shorts:02d}")
    return names


def _run_split(
    args: argparse.Namespace,
    config: Config,
    shorts_type: ShortsType,
    split: AuthoredSplit,
) -> int:
    """한 파일을 나눈 편마다 run 하나를 돌린다 (#154, `--format all`).

    **한 편이 실패해도 나머지를 계속 만든다.** 쇼츠 한 편의 렌더 실패 때문에 이미 쓴 문제로 만들
    수 있는 나머지 영상을 버리면, 사람은 고칠 것이 없는 편까지 다시 돌려야 한다. 종료 코드는 처음
    실패한 편의 코드이고, 실패가 없을 때만 `--fail-on-flagged`의 코드가 뜻을 가진다.

    **상위 디렉터리는 run 디렉터리가 아니다** — `run.log`도 산출물도 없고, 이어 돌리기는 실패한
    하위 디렉터리에 한다. 각 하위가 온전한 run이라 이어 돌리기에 새 규칙이 필요 없다.
    """
    for note in split.notes:
        print(f"경고: {note}", file=sys.stderr)

    started_at = datetime.now()
    try:
        parent = create_run_dir(args.output_root, started_at)
    except OSError as error:
        print(f"run 디렉터리에 쓸 수 없다: {error}", file=sys.stderr)
        return EXIT_RUNTIME_ERROR

    names = _part_names(split)
    results: list[tuple[str, int, list[ContentIssue], Path | None]] = []
    for position, (name, part) in enumerate(zip(names, split.parts, strict=True), start=1):
        print(f"[{position}/{len(names)}] {name} 시작", file=sys.stderr)
        try:
            context = start_named_run(parent, name, datetime.now())
        except OSError as error:
            print(f"run 디렉터리에 쓸 수 없다: {error}", file=sys.stderr)
            results.append((name, EXIT_RUNTIME_ERROR, [], None))
            continue
        code, _, issues, output = _execute(
            args,
            config,
            shorts_type,
            part.authored,
            context=context,
            video_format=part.video_format,
            part=f"나눈 실행 {parent}의 {position}/{len(names)}번째 편 ({name})",
            notes=split.notes,
        )
        results.append((name, code, issues, output))

    failures = [code for _, code, _, _ in results if code != EXIT_OK]
    flagged = sum(len(issues) for _, _, issues, _ in results)
    # 요약은 stdout이다 — 진행 로그(stderr)와 섞이지 않고, 스크립트가 받아 쓸 수 있는 결과다.
    print(f"{parent} — {len(results) - len(failures)}/{len(results)}편 완성")
    for name, code, issues, output in results:
        if code == EXIT_OK:
            remark = f" (검수 필요 {len(issues)}건)" if issues else ""
            print(f"  {name}  완성  {output}{remark}")
        else:
            print(f"  {name}  실패  이어 돌리기: shorts-maker --resume {parent / name}")

    if failures:
        return failures[0]
    if flagged and args.fail_on_flagged:
        print(
            f"검수 필요 항목이 {flagged}건이다 (--fail-on-flagged). 산출물은 {parent}에 남아 있다.",
            file=sys.stderr,
        )
        return EXIT_FLAGGED
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
