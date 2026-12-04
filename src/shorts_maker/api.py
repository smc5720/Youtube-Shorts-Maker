"""앱 백엔드 — stdin/stdout JSON Lines 디스패처 (PRD 11장·14.1, 이슈 #26).

**HTTP 서버가 아니다.** 앱(Electron main)이 이 모듈을 자식 프로세스로 띄우고 파이프로만
말한다 — 포트도, 로컬 인증도, 서버 수명 관리도 없다. 스파이크 #25가 세 전송(stdio / 로컬
HTTP / 파일 교환)을 재서 stdio를 골랐고, 결정적인 축은 지연이 아니라 **수명**이었다:
부모를 강제 종료했을 때 HTTP·파일 백엔드는 살아남았고 stdio 백엔드만 함께 죽었다
(스파이크 4.2). stdin이 닫히면 `serve()`의 for 루프가 끝난다.

프로토콜은 **한 줄 = JSON 하나**이고 종류는 셋이다.

    {"id": 3, "method": "open", "params": {...}}       요청  (앱 → 백엔드)
    {"id": 3, "result": {...}}                          응답  (백엔드 → 앱)
    {"id": 3, "error": {"code": "schema", ...}}         실패  (백엔드 → 앱)
    {"event": "ready", "pid": 1234, "protocol": 1}      알림  (백엔드 → 앱, 언제든)

- **오류는 문자열이 아니라 `code` + `message` + `details`다.** 앱이 "왜 안 되는지"를
  화면에 그릴 때 원인 종류에 따라 다른 것을 보여준다 — 스키마 위반은 필드별 목록을
  펼치고(D2 확정 스펙 4장의 `danger`), 파일 없음은 다른 디렉터리를 고르라고 한다.
  종류를 문자열 매칭으로 알아내게 하면 메시지를 다듬는 순간 앱이 깨진다.
- **UTF-8을 명시한다.** Windows에서 파이프 stdio의 기본 인코딩은 콘솔 코드페이지
  (한국어 Windows는 cp949)라, 한글이 든 응답이 cp949로 나가고 UTF-8로 읽는 Node 쪽에서
  **에러 없이 값만 깨진다** (스파이크 4.3). `serve()`가 첫 줄을 쓰기 전에 재설정한다.
- **이 모듈은 타입을 모른다.** 사람이 고치는 콘텐츠 산출물(`content` / `save_content`, #28)도
  지나지만 파일명과 검증은 **레지스트리에서 온다** — 여기에 `quiz.json`을 적거나 `load_quiz`를
  import하면 `tests/test_type_boundary.py`가 잡는다. 퀴즈 스펙 1.1의 경계가 앱 경로에서도
  그대로다.

- **오래 걸리는 메서드는 스레드로 나간다** (`BACKGROUND_METHODS`, #27). 프리뷰 한 번이 이
  머신에서 2~3초이고, 그동안 루프를 잡고 있으면 앱은 저장도 다른 장면 선택도 하지 못한다.
  응답은 `id`로 짝을 찾으므로 순서가 뒤바뀌어도 앱이 헷갈리지 않는다 (스파이크 7장).
- **최종 렌더는 응답 하나로 끝나지 않는다** (`render`, #30). 진행 상황이 요청과 짝이 없는
  알림으로 나가고, 그래서 메서드가 `notify`를 받는다 — 그 알림에도 요청 `id`를 실어 보내는
  것은 재시도한 뒤 이전 렌더의 늦은 알림이 화면을 거꾸로 돌리지 않게 하기 위함이다.
- **재생성도 같은 모양이다** (`regenerate`, #77). 다른 점은 취소가 있다는 것이고, 그 취소는
  **별도 요청 줄**로 들어온다 (`cancel_regenerate`) — 재생성이 백그라운드 스레드로 나가
  디스패치 루프가 비어 있기 때문에 성립한다.
"""

from __future__ import annotations

import atexit
import base64
import hashlib
import json
import os
import shutil
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Iterable, Iterator
from pathlib import Path
from typing import Any, TextIO

from . import assets, audio_mix, stills, video_renderer
from . import regenerate as regenerate_module
from .captions import CaptionError
from .config import Config, ConfigError, defaults, load_config
from .regenerate import RegenerateCancelled
from .run_context import commit_staged, serialize_artifact, stage_text, staging_path
from .schemas import SchemaError, load_project, validate_project
from .schemas.core import Schema
from .schemas.project import PREVIEW_BLIND_SECTIONS, PROJECT_SCHEMA
from .schemas.scenes import SCENES_SCHEMA, load_scenes
from .shorts_types import (
    ContentFileConflict,
    ContentFileError,
    ShortsType,
    ShortsTypeError,
    get_type,
)
from .timeline import TimelineError
from .tts import TTSError
from .video_renderer import RenderError

PROTOCOL_VERSION = 1
"""프로토콜 형식 버전. `ready` 이벤트에 실어 보낸다.

동결 배포(PyInstaller onedir, 스파이크 5.1)에서는 앱과 백엔드가 각각 갱신될 수 있어
**서로 다른 세대가 만날 수 있다.** 그때 "왜 응답이 이상한가"를 앱이 첫 줄에서 알 수 있게
한다.
"""

REQUIRED_TOOLS = ("ffmpeg", "ffprobe")
"""PATH에 있어야 하는 외부 실행 파일.

**동봉하지 않는다** (스파이크 5.2 — 전체 빌드 462MB에 빌드마다 다른 라이선스 조건).
CLI는 렌더 단계에서 없다는 사실을 말하며 멈추지만, 앱은 렌더에 도달하기 한참 전에
알려 줘야 한다. `env`가 그 자리다.
"""


Notifier = Callable[..., None]
"""요청과 짝이 없는 알림을 보내는 함수 — `notify("render_progress", frame=1, ...)` (#30).

`serve`가 만들어 넘기고, 그 구현이 `event` 이름과 요청 `id`를 함께 실어 한 줄로 내보낸다.
알림을 쓰지 않는 메서드는 이 인자를 받지 않는다 (`_plain`).
"""

Handler = Callable[[dict[str, Any], Notifier], Any]


def _plain(handler: Callable[[dict[str, Any]], Any]) -> Handler:
    """알림을 쓰지 않는 메서드를 공통 서명에 맞춘다.

    **대부분의 메서드에 쓰지 않는 인자를 달지 않기 위한 것이다.** 알림을 내는 것은 오래
    걸리는 둘(`render` #30, `regenerate` #77)뿐이고, 그 둘 때문에 나머지가 `notify`를 받아
    무시하면 "이 메서드도 알림을 낼 수 있다"로 읽힌다.
    """

    def wrapped(params: dict[str, Any], notify: Notifier) -> Any:
        return handler(params)

    return wrapped


class ApiError(Exception):
    """앱에 그대로 전달되는 실패. `code`가 앱의 분기 기준이다."""

    def __init__(
        self,
        code: str,
        message: str,
        details: Iterable[str] = (),
        *,
        raw: str = "",
        problems: Iterable[dict[str, Any]] = (),
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = list(details)
        self.problems = list(problems)
        """콘텐츠 파일을 열 수 없는 이유의 구조 (#204, `ContentProblem.payload()`). 앱이 YAML 문법 오류의
        줄 번호 같은 값을 문자열에서 뽑지 않게 한다 — `details`는 같은 내용의 사람이 읽는 줄이다."""
        self.raw = raw
        """기계가 낸 원문 (#30). 앱이 `mono`로 그리고 사용자가 그대로 복사한다.

        **`details`와 다르다.** 그쪽은 사람이 읽는 줄의 목록(위반한 필드, 다음에 할 일)이고
        이쪽은 ffmpeg stderr처럼 손대지 않아야 하는 덩어리다 (D2 확정 스펙 3.3).
        """

    def payload(self) -> dict[str, Any]:
        body = {"code": self.code, "message": self.message, "details": self.details}
        if self.problems:
            body["problems"] = self.problems
        # **없으면 칸도 없다.** 빈 문자열을 실어 보내면 앱이 빈 `mono` 상자를 그린다.
        return body if not self.raw else {**body, "raw": self.raw}


# --- 저장 -----------------------------------------------------------------------


def write_atomically(path: Path, content: str) -> None:
    """같은 디렉터리의 임시 파일에 쓰고 교체한다.

    **이미 있는 파일을 고쳐 쓰는 유일한 경로다.** 앱이 저장하는 동안 디스크가 차거나
    프로세스가 죽으면, 열어 둔 파일을 그대로 쓰는 방식은 원본을 반쯤 쓰인 상태로 남긴다 —
    사용자가 편집한 프로젝트가 아니라 **아무도 열 수 없는 파일**이 된다.

    임시 파일의 자리와 `fsync`는 `run_context`가 소유한다 — 재생성(#77)이 산출물 넷을
    한꺼번에 바꿔 끼울 때 같은 규칙을 써야 하고, 두 곳에 적으면 한쪽만 고쳐진다.
    """
    try:
        commit_staged([(stage_text(path, content), path)])
    except OSError as error:
        staging_path(path).unlink(missing_ok=True)
        raise ApiError("io", f"저장하지 못했다: {path} — {error}") from error


# --- 메서드 ---------------------------------------------------------------------


def method_ping(params: dict[str, Any]) -> Any:
    """받은 것을 그대로 돌려준다. 앱이 백엔드 왕복을 확인하는 데 쓴다."""
    return params


def method_env(params: dict[str, Any]) -> Any:
    """실행 환경 — 외부 도구가 PATH에 있는지 (스파이크 5.2).

    앱은 첫 화면에서 이것을 묻고, 없으면 프로젝트를 열기 전에 안내한다. **여는 것 자체는
    막지 않는다** — `project.json`을 읽고 고치는 데 FFmpeg가 필요 없고, 실제로 필요한
    시점(프리뷰 #27, 렌더 #30)에 다시 걸린다.
    """
    return {
        "protocol": PROTOCOL_VERSION,
        "python": sys.version.split()[0],
        "frozen": bool(getattr(sys, "frozen", False)),
        "tools": {
            name: {"found": (found := shutil.which(name)) is not None, "path": found}
            for name in REQUIRED_TOOLS
        },
    }


def method_presets(params: dict[str, Any]) -> Any:
    """앱이 **고를 수 있는 것들** (#38, 이슈 #79·#80·#35).

    "앱이 적어 두면 안 되는 목록"이 여기를 지난다 — 동결 배포에서 `assets/`는 백엔드 실행 파일
    옆이라 앱이 직접 읽을 수 없고, 앱이 자기 목록을 들면 화면에 보이는 목록과 렌더가 아는 목록이
    갈린다 (PRD 14.1).

    **#177에서 배경 프리셋·자막 스타일·배경 파일 형식·텍스트 오버레이 항목을 지웠다** — 그 기능이
    D1 그리기 코드와 함께 사라졌다. 남은 것은 배경음악 형식이다. 테마 선택은 앱에 넣지 않는다
    (앱은 얼렸다, PRD 14.1 "편집 앱").
    """
    labels = assets.theme_labels()
    return {
        # 배경음악으로 받는 사용자 파일 (#35). 번들 음악이 없으므로(PRD 8장) 프리셋 목록도 없다.
        "music_files": list(audio_mix.MUSIC_FILE_EXTENSIONS),
        # 영상 테마 (#203, 앱 스펙 9.2). 색은 장면 페이지가 쓰는 토큰 그대로다 — 앱이 테마 타일
        # 둘레 같은 장식에 쓸 수는 있어도 장면을 다시 그리지 않는다(스펙 9.5, 썸네일은 정지 프레임).
        "themes": [
            {"name": name, "label": labels[name], "tokens": tokens}
            for name, tokens in assets.theme_presets().items()
        ],
        "default_theme": assets.DEFAULT_THEME,
    }


def method_limits(params: dict[str, Any]) -> Any:
    """편집 화면의 상한·범위·기본값 (#203, 앱 스펙 9.2) — `{type, config?}`.

    값의 모양은 타입이 정한다(`ShortsType.form_limits`). 이 모듈은 타입을 모른다.
    """
    shorts_type = _shorts_type(params)
    try:
        return shorts_type.limits(_config(params))
    except ShortsTypeError as error:
        raise ApiError("bad_request", str(error)) from error


def method_check_field(params: dict[str, Any]) -> Any:
    """칸 하나의 판정 (#203, 앱 스펙 9.1) — `{type, path, value, config?}`.

    앱은 입력이 멈출 때마다 이것을 부른다. 글자 수·줄 수를 앱이 세지 않는다 — 줄 수 식은 이미
    두 벌(장면 스크립트·`text_fit`)이고 세 번째 벌은 시안처럼 갈린다(스펙 5장).
    """
    shorts_type = _shorts_type(params)
    path = params.get("path")
    if not isinstance(path, list) or not all(
        isinstance(part, str) or (isinstance(part, int) and not isinstance(part, bool))
        for part in path
    ):
        raise ApiError("bad_request", "params.path는 칸 이름과 1부터 센 번호의 목록이어야 한다")
    value = params.get("value")
    if not isinstance(value, str):
        raise ApiError("bad_request", "params.value는 문자열이어야 한다")
    try:
        return shorts_type.check_field(tuple(path), value, config=_config(params))
    except (ShortsTypeError, ValueError) as error:
        raise ApiError("bad_request", str(error)) from error


def method_open_file(params: dict[str, Any]) -> Any:
    """문제 파일을 편집하려고 연다 (#204) — `{type, path, format?, config?}`.

    **불완전한 파일도 연다** — 쓰는 중인 파일은 빈 칸이 정상이다(앱 스펙 6장). 위반은 `problems`로
    함께 오고 여는 것을 막지 않는다. 막는 것은 편집할 트리가 없을 때(파일 없음·YAML 문법 오류·최상위가
    칸 묶음이 아님)뿐이고 그때는 `content_file` 오류에 같은 구조가 실린다.
    """
    shorts_type = _shorts_type(params)
    path = _file_path(params)
    config = _config(params)
    try:
        opened = shorts_type.read_file(path)
        problems = shorts_type.check_file(
            opened.data, config=config, video_format=_format(params)
        )
    except ContentFileError as error:
        raise ApiError(
            "content_file", f"{path.name}을 열 수 없다", error.messages,
            problems=[item.payload() for item in error.problems],
        ) from error
    except (ShortsTypeError, ValueError) as error:
        raise ApiError("bad_request", str(error)) from error
    return {
        "path": str(path),
        "data": opened.data,
        "revision": opened.revision,
        "comments_lost": opened.comments_lost,
        "problems": [item.payload() for item in problems],
    }


def method_save_file(params: dict[str, Any]) -> Any:
    """편집한 트리를 문제 파일로 저장한다 (#204) — `{type, path, data, base_revision?, format?, config?}`.

    **검사는 저장을 막지 않는다**(앱 스펙 6장) — 저장한 뒤의 위반을 함께 돌려준다. `base_revision`을
    주면 연 뒤 바깥에서 바뀐 파일을 덮지 않고 `conflict`로 거부한다.
    """
    shorts_type = _shorts_type(params)
    path = _file_path(params, must_exist=False)
    base = params.get("base_revision")
    if base is not None and not isinstance(base, str):
        raise ApiError("bad_request", "params.base_revision은 open_file이 준 문자열이어야 한다")
    config = _config(params)
    video_format = _format(params)
    data = params.get("data")
    try:
        revision = shorts_type.write_file(path, data, base_revision=base)
        problems = shorts_type.check_file(data, config=config, video_format=video_format)
    except ContentFileConflict as error:
        raise ApiError("conflict", str(error)) from error
    except (ShortsTypeError, ValueError) as error:
        raise ApiError("bad_request", str(error)) from error
    except OSError as error:
        raise ApiError("io", f"저장하지 못했다: {path} — {error}") from error
    return {"revision": revision, "problems": [item.payload() for item in problems]}


def method_check_content(params: dict[str, Any]) -> Any:
    """편집 중인 트리의 위반 전부 (#204) — `{type, data, format?, config?}`.

    파일 전체를 봐야 하는 판정(문제 수 범위·보기 섞임·제목 개수)이 여기다. 칸 하나는 `check_field`다.
    """
    shorts_type = _shorts_type(params)
    try:
        problems = shorts_type.check_file(
            params.get("data"), config=_config(params), video_format=_format(params)
        )
    except (ShortsTypeError, ValueError) as error:
        raise ApiError("bad_request", str(error)) from error
    return {"problems": [item.payload() for item in problems]}


def method_stills(params: dict[str, Any]) -> Any:
    """편집 중인 내용의 장면 정지 프레임 (#205, 앱 스펙 9.5·10.2) — `{type, data, format?, config?, theme?}`.

    run을 만들지 않는다. `themes: true`면 테마마다 대표 장면 한 장(테마 타일)이다. 같은 입력의 편은
    다시 찍지 않는다(`stills`). **문제 수 범위 위반은 막지 않는다** — 쓰는 중인 파일도 장면은 그린다.
    그 밖의 위반은 `content_file` 오류에 `problems`로 실린다.
    """
    shorts_type = _shorts_type(params)
    config = _config(params)
    theme = params.get("theme")
    if theme is not None and not isinstance(theme, str):
        raise ApiError("bad_request", "params.theme은 테마 이름이어야 한다")
    root = _stills_root()
    started = time.perf_counter()
    try:
        if params.get("themes") is True:
            result: dict[str, Any] = {
                "themes": stills.theme_stills(
                    shorts_type, params.get("data"), config=config,
                    video_format=_format(params), out_root=root,
                )
            }
        else:
            result = {
                "parts": stills.content_stills(
                    shorts_type, params.get("data"), config=config,
                    video_format=_format(params), out_root=root, theme=theme,
                )
            }
    except ContentFileError as error:
        raise ApiError(
            "content_file", "장면을 그릴 수 없는 칸이 있다", error.messages,
            problems=[item.payload() for item in error.problems],
        ) from error
    except (ShortsTypeError, ValueError) as error:
        raise ApiError("bad_request", str(error)) from error
    except RenderError as error:
        raise ApiError(
            "render", "정지 프레임을 만들지 못했다", [str(error)],
            raw=getattr(error, "raw", ""),
        ) from error
    return {**result, "elapsed_ms": round((time.perf_counter() - started) * 1000)}


_STILLS: dict[str, Path] = {}
_STILLS_LOCK = threading.Lock()


def _stills_root() -> Path:
    """백엔드 프로세스 하나의 정지 프레임 자리. 정상 종료에서 치운다(`_preview_cache`와 같다)."""
    with _STILLS_LOCK:
        if "root" not in _STILLS:
            _STILLS["root"] = Path(tempfile.mkdtemp(prefix="shorts-stills-"))
            atexit.register(shutil.rmtree, _STILLS["root"], ignore_errors=True)
        return _STILLS["root"]


def _file_path(params: dict[str, Any], *, must_exist: bool = True) -> Path:
    """`params.path` — 문제 파일. 절대 경로로 돌려준다(백엔드의 cwd는 앱이 정한다)."""
    value = params.get("path")
    if not isinstance(value, str) or not value.strip():
        raise ApiError("bad_request", "params.path에 문제 파일 경로가 필요하다")
    path = Path(value).expanduser().resolve()
    if not must_exist and not path.parent.is_dir():
        raise ApiError("not_found", f"디렉터리가 없다: {path.parent}")
    return path


def _format(params: dict[str, Any]) -> str:
    """`params.format` — 문제 수 범위를 고르는 형식. 없으면 CLI 기본과 같은 `short`."""
    value = params.get("format", "short")
    if not isinstance(value, str):
        raise ApiError("bad_request", "params.format은 문자열이어야 한다")
    return value


def _config(params: dict[str, Any]) -> Config:
    """`params.config`(config.yaml 경로)의 설정, 없으면 기본값 (#203).

    **cwd의 `config.yaml`을 찾지 않는다** — 백엔드의 cwd는 앱이 정한다(CLAUDE.md "run 디렉터리를 다시
    여는 코드"). 앱이 어느 설정 파일을 쓸지는 문제 파일 열기(#204)가 정한다.
    """
    value = params.get("config")
    if value is None:
        return Config(defaults(), source=None)
    if not isinstance(value, str) or not value.strip():
        raise ApiError("bad_request", "params.config는 config.yaml 경로여야 한다")
    try:
        return load_config(Path(value).expanduser())
    except ConfigError as error:
        raise ApiError("config", "설정 파일을 읽을 수 없다", error.messages) from error


def method_open(params: dict[str, Any]) -> Any:
    """run 디렉터리를 프로젝트로 연다 (PRD 7.10).

    **경로 해석을 백엔드가 한다.** 앱은 사용자가 고른 디렉터리를 그대로 넘기고,
    `project.json`이 어느 이름인지·어디 있는지는 스키마가 정한다. 이 규칙이 없으면
    `scenes.json`을 여는 #27이 같은 판단을 한 번 더 하게 된다.

    Raises:
        ApiError: 디렉터리나 `project.json`이 없을 때(`not_found`), 계약을 어겼을 때(`schema`).
    """
    run_dir = _run_dir(params)
    path = run_dir / PROJECT_SCHEMA.name
    if not path.is_file():
        raise ApiError(
            "not_found",
            f"이 디렉터리에는 {PROJECT_SCHEMA.name}이 없다: {run_dir}",
            ["쇼츠를 생성한 run 디렉터리를 고른다 (기본 위치: outputs/run-*)"],
        )

    return {
        "run_dir": str(run_dir),
        "project_path": str(path),
        "project": _load(path),
    }


def method_save(params: dict[str, Any]) -> Any:
    """편집한 프로젝트를 `project.json`에 쓴다.

    **검증이 쓰기보다 먼저다.** 계약을 어긴 상태를 파일에 남기면 그 run은 앱으로도 CLI로도
    열 수 없게 되고, 사용자가 잃는 것은 방금 한 편집이 아니라 프로젝트 전체다. 검증에
    걸리면 원본은 손대지 않은 채로 남는다.
    """
    run_dir = _run_dir(params)
    project = params.get("project")
    if not isinstance(project, dict):
        raise ApiError("bad_request", "params.project는 project.json 내용(매핑)이어야 한다")

    try:
        validate_project(project)
    except SchemaError as error:
        raise ApiError(
            "schema",
            f"{PROJECT_SCHEMA.name}의 계약을 어겨 저장하지 않았다. 원본은 그대로다.",
            error.messages,
        ) from error

    path = run_dir / PROJECT_SCHEMA.name
    write_atomically(path, serialize_artifact(project))
    return {"project_path": str(path), "bytes": path.stat().st_size}


def method_scenes(params: dict[str, Any]) -> Any:
    """확정 `scenes.json`을 읽어 그대로 넘긴다 (PRD 7.4.1, 이슈 #27).

    **`open`과 나눠 둔다.** 장면 목록을 읽지 못하는 것이 프로젝트를 열지 못할 이유는 아니다 —
    `project.json`의 값은 여전히 보이고 고칠 수 있어야 한다. 앱은 둘을 따로 부르고 실패도
    따로 그린다.

    확정 상태를 요구하는 이유는 이 목록이 곧 프리뷰와 렌더의 입력이기 때문이다. 길이가 없는
    초안을 목록에 그리면 총 길이도 장면 경계도 화면과 결과가 갈린다.
    """
    run_dir = _run_dir(params)
    path = run_dir / SCENES_SCHEMA.name
    if not path.is_file():
        raise ApiError(
            "not_found",
            f"이 디렉터리에는 {SCENES_SCHEMA.name}이 없다: {run_dir}",
            ["쇼츠를 생성한 run 디렉터리를 고른다 (기본 위치: outputs/run-*)"],
        )
    try:
        scenes = load_scenes(path, finalized=True)
    except SchemaError as error:
        raise ApiError("schema", f"{path.name}을 열 수 없다", error.messages) from error

    return {"scenes_path": str(path), "scenes": scenes}


def method_content(params: dict[str, Any]) -> Any:
    """타입 전용 콘텐츠 산출물을 읽어 그대로 넘긴다 (퀴즈는 `quiz.json`, 이슈 #28).

    **파일명도 검증도 레지스트리에서 온다.** 이 모듈은 `types/` 밖이라 타입 전용 스키마를
    import할 수도 파일명을 적을 수도 없다(`tests/test_type_boundary.py`). `params.type`은
    `project.json`이 들고 있던 값이고, 앱은 그것을 그대로 돌려보낸다.

    **`open`과 나눠 둔다.** 콘텐츠를 읽지 못하는 것이 프로젝트를 열지 못할 이유는 아니다 —
    장면 목록과 프리뷰는 `scenes.json`만 있으면 되고, 문제 편집만 닫히면 된다.
    """
    run_dir = _run_dir(params)
    schema = _content_schema(params)
    path = run_dir / schema.name
    if not path.is_file():
        raise ApiError(
            "not_found",
            f"이 디렉터리에는 {schema.name}이 없다: {run_dir}",
            ["쇼츠를 생성한 run 디렉터리를 고른다 (기본 위치: outputs/run-*)"],
        )
    try:
        content = schema.load(path)
    except SchemaError as error:
        raise ApiError("schema", f"{path.name}을 열 수 없다", error.messages) from error

    return {"content_path": str(path), "content": content}


def method_save_content(params: dict[str, Any]) -> Any:
    """사람이 고친 콘텐츠를 콘텐츠 산출물에 쓴다 (#28).

    `save`와 같은 규칙이다 — **검증이 쓰기보다 먼저이고**, 걸리면 원본은 손대지 않은 채로
    남는다. 이 파일은 사람이 검수하는 원본이라(퀴즈 스펙 3.1) 반쯤 쓰인 상태로 남는 것이
    편집 하나를 잃는 것보다 훨씬 나쁘다.

    **검증기가 채운 필드를 이 경로가 지우지 못하게 하는 장치는 없다.** 앱이 콘텐츠를 통째로
    받아 통째로 돌려주기 때문이고, 사람 확인 기록을 `project.json`으로 보낸 이유가 그것이다
    (D2 확정 스펙 1.4).
    """
    run_dir = _run_dir(params)
    schema = _content_schema(params)
    content = params.get("content")
    if not isinstance(content, dict):
        raise ApiError("bad_request", f"params.content는 {schema.name} 내용(매핑)이어야 한다")

    try:
        schema.validate(content)
    except SchemaError as error:
        raise ApiError(
            "schema",
            f"{schema.name}의 계약을 어겨 저장하지 않았다. 원본은 그대로다.",
            error.messages,
        ) from error

    path = run_dir / schema.name
    write_atomically(path, serialize_artifact(content))
    return {"content_path": str(path), "bytes": path.stat().st_size}


def _content_schema(params: dict[str, Any]) -> Schema:
    """`params.type`이 가리키는 타입의 콘텐츠 계약."""
    return _shorts_type(params).content_schema


def method_preview(params: dict[str, Any]) -> Any:
    """장면 하나의 대표 프레임을 PNG로 돌려준다 (PRD 7.9, 이슈 #27).

    **최종 렌더 경로를 지나지 않는다.** `video_renderer.preview`가 장면 페이지를 띄워 찍기만 하고
    인코더도 오디오도 출력 mp4도 없다. 렌더와 같은 그림인 것은 두 경로가 같은 장면 페이지와 같은
    페이지 값(`html_renderer.payload`)을 쓰기 때문이다 (#177).

    **프로젝트를 앱에서 받는다.** 파일을 다시 읽으면 저장하지 않은 편집이 프리뷰에 보이지
    않고, 그러면 프리뷰가 편집 도구가 되지 못한다. 대신 저장과 같은 검증을 지난다 — 계약을
    어긴 값으로 그린 그림은 렌더 결과와 다르다.

    요청한 장면 하나만 만들지 않고 **전부 만들어 캐시에 넣는다.** 뒤쪽 장면 하나를 만드는
    비용이 전부를 만드는 비용과 거의 같기 때문이다 (`docs/spikes/27-preview-frames.md`).
    """
    run_dir = _run_dir(params)
    project = params.get("project")
    if not isinstance(project, dict):
        raise ApiError("bad_request", "params.project는 project.json 내용(매핑)이어야 한다")

    index = params.get("scene_index")
    if not isinstance(index, int) or isinstance(index, bool) or index < 0:
        raise ApiError("bad_request", "params.scene_index는 0 이상의 정수여야 한다")

    try:
        validate_project(project)
    except SchemaError as error:
        raise ApiError(
            "schema",
            f"{PROJECT_SCHEMA.name}의 계약을 어겨 프리뷰를 만들지 않았다.",
            error.messages,
        ) from error

    scenes = method_scenes({"run_dir": str(run_dir)})["scenes"]
    signature = _signature(run_dir, project, scenes)
    frames, elapsed_ms = _preview_cache(run_dir, project, scenes, signature)

    path = frames.get(index)
    if path is None:
        raise ApiError(
            "bad_request",
            f"장면 인덱스가 범위를 벗어났다: {index} (장면 {len(scenes['scenes'])}개)",
        )

    return {
        "scene_index": index,
        "signature": signature,
        "scene_count": len(frames),
        # **이 호출이 프레임을 새로 찍었는가.** 앱이 대기를 어떻게 그릴지와는 무관하고, 실측
        # 지연을 화면에 그대로 띄우기 위한 값이다 (#27 완료 조건).
        "generated": elapsed_ms is not None,
        "elapsed_ms": elapsed_ms,
        # 바이너리는 base64를 지난다. 프리뷰 PNG는 40~60KB이고 1MB 왕복이 12ms이므로
        # 이 해상도에서는 여유가 있다 (스파이크 #25 5장).
        "png": base64.b64encode(path.read_bytes()).decode("ascii"),
    }


def method_render(params: dict[str, Any], notify: Notifier) -> Any:
    """최종 mp4(`render.output`)를 만든다 (PRD 7.9, 이슈 #30).

    **프리뷰와 같은 입력 규칙이다** — 프로젝트를 앱에서 받고(파일을 다시 읽으면 화면에서 본
    것과 결과가 갈린다) 저장과 같은 검증을 지난다. 그래서 **저장하지 않은 편집도 렌더에
    반영되고**, 그 사실을 경고 목록으로 말하는 것은 앱 쪽이다 (D2 확정 스펙 4장의 `warn`).

    **`flagged` 게이트는 여기 없다.** 사람이 확인했는지는 `project.json`의 `review`가 들고
    있고 그 판단은 앱이 한다 — 백엔드가 막으면 CLI 렌더(경고 후 진행, 종료 코드 0)와 규칙이
    갈린다 (퀴즈 스펙 5.2).

    **동시에 둘을 돌리지 않는다.** 같은 mp4를 두 ffmpeg가 쓰면 결과가 어느
    쪽인지 알 수 없고, 앱의 버튼 잠금은 창이 여럿이거나 스모크가 직접 부를 때 성립하지 않는다.

    진행 알림은 ffmpeg가 내는 주기(기본 0.5초)를 그대로 따른다 — 따로 조절하지 않는 이유는
    **실측 28초 영상 하나가 다섯 줄**이고(이 머신에서 3.4초 렌더) 앱이 마지막 값만 그리기
    때문이다.

    Raises:
        ApiError: 이미 렌더가 돌고 있을 때(`busy`), 프로젝트가 계약을 어겼을 때(`schema`),
            장면 목록을 읽지 못할 때(`not_found`/`schema`), 렌더가 실패했을 때(`render`).
    """
    run_dir = _run_dir(params)
    project = params.get("project")
    if not isinstance(project, dict):
        raise ApiError("bad_request", "params.project는 project.json 내용(매핑)이어야 한다")

    try:
        validate_project(project)
    except SchemaError as error:
        raise ApiError(
            "schema",
            f"{PROJECT_SCHEMA.name}의 계약을 어겨 렌더하지 않았다.",
            error.messages,
        ) from error

    if not _RENDER_LOCK.acquire(blocking=False):
        raise ApiError(
            "busy",
            "이미 렌더가 돌고 있다. 끝난 뒤에 다시 시작한다.",
            ["같은 출력 파일에 두 ffmpeg가 쓰면 결과가 어느 쪽인지 알 수 없다"],
        )
    try:
        scenes = method_scenes({"run_dir": str(run_dir)})["scenes"]
        started = time.perf_counter()

        def report(progress: video_renderer.RenderProgress) -> None:
            notify(
                "render_progress",
                frame=progress.frame,
                total_frames=progress.total_frames,
                scene_index=progress.scene_index,
                # **퍼센트와 남은 시간은 싣지 않는다.** 경과 시간과 프레임 수가 있으면 화면이
                # 계산할 수 있고, 그 표현은 시안이 정한다 (D2 확정 스펙 3.3).
                elapsed_ms=round((time.perf_counter() - started) * 1000),
            )

        try:
            output = video_renderer.render(
                project, scenes, run_dir=run_dir, on_progress=report
            )
        except RenderError as error:
            raise ApiError(
                "render",
                f"렌더에 실패했다 — {error}",
                [
                    "FFmpeg가 PATH에 있는지, Chromium이 설치됐는지"
                    " (python -m playwright install chromium --only-shell), 오디오 경로가 맞는지 확인한다",
                    "같은 명령과 stderr가 run.log에 남는다",
                ],
                # ffmpeg stderr는 사람이 읽는 문구와 갈라져 온다 (`RenderError.raw`).
                raw=error.raw,
            ) from error

        return {
            "output_path": str(output),
            "bytes": output.stat().st_size,
            "elapsed_ms": round((time.perf_counter() - started) * 1000),
        }
    finally:
        _RENDER_LOCK.release()


def method_regenerate(params: dict[str, Any], notify: Notifier) -> Any:
    """편집을 반영해 장면·오디오·자막을 다시 만든다 (이슈 #77).

    **입력이 파일이다 — 프리뷰·렌더와 갈리는 지점이 그것 하나다.** 그 둘은 앱이 든 프로젝트를
    받지만(저장하지 않은 편집도 화면과 결과가 같아야 한다) 이쪽은 `run_dir`과 `type`만 받는다.
    저장하지 않은 콘텐츠로 돌리면 콘텐츠 파일과 `scenes.json`이 서로 다른 문구를 들게 되고
    어느 쪽이 원본인지 알 수 없다 — 그래서 **앱이 재생성 전에 저장한다.**

    **동시에 둘을 돌리지 않는다.** 렌더와 같은 이유이고(`method_render`) 같은 자리다 — 앱의
    버튼 잠금은 창이 여럿이거나 스모크가 직접 부를 때 성립하지 않는다.

    **취소는 별도 요청 줄이다** (`method_cancel_regenerate`). 이 메서드가 백그라운드 스레드에서
    도는 동안 디스패치 루프는 비어 있다 (`serve`).

    Raises:
        ApiError: 이미 재생성이 돌고 있을 때(`busy`), 설정 기록이 없을 때(`config`), 산출물이
            계약을 어겼을 때(`schema`), 합성·타임라인·자막·쓰기가 실패했을 때(`regenerate`).
    """
    run_dir = _run_dir(params)
    shorts_type = _shorts_type(params)

    if not _REGENERATE_LOCK.acquire(blocking=False):
        raise ApiError(
            "busy",
            "이미 재생성이 돌고 있다. 끝난 뒤에 다시 시작한다.",
            ["같은 산출물을 두 실행이 쓰면 결과가 어느 쪽인지 알 수 없다"],
        )
    try:
        _CANCEL_REGENERATE.clear()
        started = time.perf_counter()

        def report(progress: regenerate_module.Progress) -> None:
            notify(
                "regenerate_progress",
                step=progress.step,
                done=progress.done,
                total=progress.total,
                elapsed_ms=round((time.perf_counter() - started) * 1000),
            )

        try:
            report_result = regenerate_module.regenerate(
                run_dir,
                shorts_type=shorts_type,
                on_progress=report,
                should_cancel=_CANCEL_REGENERATE.is_set,
            )
        except RegenerateCancelled:
            # **실패가 아니다.** 산출물은 이전 상태 그대로이고 앱은 그것을 실패 카드로
            # 그리지 않는다 — 오류로 실어 보내면 사용자가 스스로 누른 취소를 고장으로 읽는다.
            return {
                "cancelled": True,
                "elapsed_ms": round((time.perf_counter() - started) * 1000),
            }
        except ConfigError as error:
            raise ApiError(
                "config",
                "이 run 디렉터리의 설정 기록을 읽을 수 없다 — 재생성하지 않았다.",
                error.messages,
            ) from error
        except SchemaError as error:
            raise ApiError(
                "schema",
                "계약을 어긴 산출물이 있어 재생성하지 않았다. 이전 산출물은 그대로다.",
                error.messages,
            ) from error
        except (TTSError, TimelineError, CaptionError, OSError, ValueError) as error:
            raise ApiError(
                "regenerate",
                f"재생성에 실패했다 — {error}",
                ["이전 scenes.json·captions.srt·voice.mp3·project.json은 그대로다"],
            ) from error

        return {
            "cancelled": False,
            "scene_count": report_result.scene_count,
            "segment_count": report_result.segment_count,
            # **몇 개를 실제로 합성했는가.** "자막만 낡음"이 TTS 없이 끝나는지가 이 값으로
            # 드러난다 — 실행 경로를 나누지 않는 근거이기도 하다 (D2 확정 스펙 7.3).
            "synthesized": report_result.synthesized,
            "cue_count": report_result.cue_count,
            "total_sec": report_result.total_sec,
            "dropped_overrides": report_result.dropped_overrides,
            "elapsed_ms": round((time.perf_counter() - started) * 1000),
        }
    finally:
        _REGENERATE_LOCK.release()


def method_cancel_regenerate(params: dict[str, Any]) -> Any:
    """돌고 있는 재생성을 다음 단계 경계에서 멈춘다 (#77).

    **깃발 하나를 세울 뿐이다.** 실제로 멈추는 것은 재생성 쪽이고, 그래서 이 응답이 돌아온
    시점에 아직 한 단계가 더 돌 수 있다 — 교체 전에 멈추므로 잘린 산출물은 남지 않는다.

    돌고 있지 않아도 실패가 아니다. 사용자가 끝나는 순간에 누른 것과 구분할 방법이 없고,
    둘 다 "이 뒤로는 아무 일도 일어나지 않는다"로 끝난다.
    """
    running = _REGENERATE_LOCK.locked()
    if running:
        _CANCEL_REGENERATE.set()
    return {"running": running}


def _shorts_type(params: dict[str, Any]) -> ShortsType:
    """`params.type`이 가리키는 타입 선언.

    등록되지 않은 타입은 `bad_request`다 — 백엔드가 고장 난 것이 아니라 앱이 이 백엔드가
    모르는 타입의 프로젝트를 열었다는 뜻이고(동결 배포에서 세대가 갈릴 수 있다), 앱은 그때
    편집 폼을 닫고 나머지 화면을 그대로 둔다.
    """
    name = params.get("type")
    if not isinstance(name, str) or not name.strip():
        raise ApiError("bad_request", "params.type에 쇼츠 타입 이름이 필요하다")
    try:
        return get_type(name)
    except ShortsTypeError as error:
        raise ApiError("bad_request", str(error)) from error


METHODS: dict[str, Handler] = {
    "ping": _plain(method_ping),
    "env": _plain(method_env),
    "presets": _plain(method_presets),
    "limits": _plain(method_limits),
    "check_field": _plain(method_check_field),
    "open_file": _plain(method_open_file),
    "save_file": _plain(method_save_file),
    "check_content": _plain(method_check_content),
    "stills": _plain(method_stills),
    "open": _plain(method_open),
    "save": _plain(method_save),
    "scenes": _plain(method_scenes),
    "content": _plain(method_content),
    "save_content": _plain(method_save_content),
    "preview": _plain(method_preview),
    "render": method_render,
    "regenerate": method_regenerate,
    "cancel_regenerate": _plain(method_cancel_regenerate),
}

BACKGROUND_METHODS = frozenset({"preview", "render", "regenerate", "stills"})
"""디스패치 루프를 잡고 있으면 안 되는 메서드 (`serve`).

프리뷰 한 번이 2~3초이고 최종 렌더는 그보다 훨씬 길다. 그 사이 저장도 다른 요청도 받지
못하면 앱이 멈춘 것과 구분되지 않고, **렌더 중에도 다른 화면을 볼 수 있어야 한다**
(D2 확정 스펙 3.3). 여기 이름을 추가하는 조건은 "사람이 기다린다고 느낄 만큼 걸린다"이다.
"""

_RENDER_LOCK = threading.Lock()
"""렌더는 한 번에 하나다 (`method_render`). 프리뷰 락과 갈라 둔 이유는 둘이 서로를 막을 이유가
없기 때문이다 — 프리뷰는 캐시를 지키고 이쪽은 출력 파일을 지킨다."""

_REGENERATE_LOCK = threading.Lock()
"""재생성도 한 번에 하나다 (`method_regenerate`, #77).

**렌더 락과 갈라 둔다.** 둘이 쓰는 파일이 겹치지 않고(이쪽은 `scenes.json`·`voice.mp3`·
`captions.srt`·`project.json`, 그쪽은 최종 mp4), 서로를 막으면 렌더 중에 재생성을
시작하려던 사용자가 이유를 알 수 없는 거절을 받는다 — 잠기는 것은 편집이고 그 판정은 앱에 있다
(`App.patchProject`)."""

_CANCEL_REGENERATE = threading.Event()
"""취소 깃발 (`method_cancel_regenerate`). 재생성이 단계 경계에서만 본다."""


# --- 프리뷰 캐시 -----------------------------------------------------------------

_PREVIEW_LOCK = threading.Lock()
"""프리뷰는 스레드에서 돈다. 같은 서명에 두 요청이 겹치면 브라우저를 두 번 띄우게 된다."""

_PREVIEW: dict[str, Any] = {"root": None, "signature": None, "frames": {}}
"""**서명 하나 분량만 들고 있다.**

편집은 앞으로만 가므로 지난 서명의 프레임은 다시 요청되지 않는다. 전부 남기면 편집 한 번에
11장씩 쌓이고, 지우는 기준을 따로 정해야 한다.

run 디렉터리 **밖**이다 — TTS 캐시와 같은 이유가 아니라 반대 이유다. 이쪽은 파생물이고
수명이 앱 세션이라, run 디렉터리에 남기면 사용자가 만들지 않은 파일이 산출물 옆에 쌓인다.
"""


def _signature(run_dir: Path, project: dict[str, Any], scenes: dict[str, Any]) -> str:
    """프레임을 정하는 입력 전부의 지문.

    **프로젝트를 통째로 넣되 `PREVIEW_BLIND_SECTIONS`만 뺀다.** 프리뷰에 영향을 주는 필드를
    골라 적으면 렌더가 읽는 필드가 늘었을 때(#34의 모션) 화면이 옛 그림에 머문다 — 틀린 그림을
    캐시가 지켜 주는 쪽이 값을 하나 더 해싱하는 것보다 비싸다. 그래서 목록은 "프레임에 닿는
    것"이 아니라 **"프레임에 닿지 않는 것"** 쪽으로 뒀다. 빼는 근거는 스키마가 들고 있고
    (`schemas/project.py`), 새 섹션은 아무것도 하지 않아도 지문에 들어간다.

    빼지 않으면 확인 버튼 한 번(#28)이나 볼륨 슬라이더 한 칸(#81)이 프레임 11장을 다시 만들고
    (이 머신에서 2초대) 결과는 같은 그림이다.
    """
    payload = "\n".join(
        [
            str(run_dir),
            serialize_artifact(
                {k: v for k, v in project.items() if k not in PREVIEW_BLIND_SECTIONS}
            ),
            serialize_artifact(scenes),
        ]
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def _preview_cache(
    run_dir: Path, project: dict[str, Any], scenes: dict[str, Any], signature: str
) -> tuple[dict[int, Path], int | None]:
    """서명에 해당하는 프레임 전부. 없으면 만든다.

    Returns:
        (`{장면 인덱스: PNG 경로}`, 이번에 만드는 데 걸린 밀리초). 캐시에 있었으면 둘째가
        `None`이다.
    """
    with _PREVIEW_LOCK:
        if _PREVIEW["signature"] == signature:
            return dict(_PREVIEW["frames"]), None

        if _PREVIEW["root"] is None:
            _PREVIEW["root"] = Path(tempfile.mkdtemp(prefix="shorts-preview-"))
            # 정상 종료(stdin EOF)에서 치운다. 강제 종료로 남은 것은 OS의 임시 디렉터리
            # 정리에 맡긴다 — 그것까지 지키려고 수명 관리 코드를 두는 것은 과하다.
            atexit.register(shutil.rmtree, _PREVIEW["root"], ignore_errors=True)
        root = Path(_PREVIEW["root"])
        target = root / signature

        started = time.perf_counter()
        try:
            frames = video_renderer.preview(
                project, scenes, run_dir=run_dir, out_dir=target
            )
        except RenderError as error:
            shutil.rmtree(target, ignore_errors=True)
            raise ApiError(
                "render",
                f"프리뷰 프레임을 만들지 못했다 — {error}",
                ["Chromium이 설치됐는지 확인한다 (python -m playwright install chromium --only-shell)"],
            ) from error
        elapsed_ms = round((time.perf_counter() - started) * 1000)

        # 지난 서명은 여기서 버린다. 새 프레임이 자리에 앉은 뒤라 실패해도 잃는 것이 없다.
        for stale in root.iterdir():
            if stale != target:
                shutil.rmtree(stale, ignore_errors=True)

        _PREVIEW["signature"] = signature
        _PREVIEW["frames"] = frames
        return dict(frames), elapsed_ms


def _run_dir(params: dict[str, Any]) -> Path:
    value = params.get("run_dir")
    if not isinstance(value, str) or not value.strip():
        raise ApiError("bad_request", "params.run_dir에 run 디렉터리 경로가 필요하다")
    path = Path(value).expanduser()
    # 앱이 화면에 띄우고 다시 넘기는 값이므로 절대 경로로 통일한다. 상대 경로를 그대로
    # 돌려주면 백엔드의 작업 디렉터리(앱이 정한다)에 따라 다른 곳을 가리킨다.
    resolved = path.resolve()
    if not resolved.is_dir():
        raise ApiError("not_found", f"디렉터리가 없다: {resolved}")
    return resolved


def _load(path: Path) -> dict[str, Any]:
    """`project.json`을 읽고 검증한다. 실패는 앱이 그릴 수 있는 형태로 바꾼다."""
    try:
        return load_project(path)
    except SchemaError as error:
        # `messages`를 그대로 넘긴다 — 각 항목이 필드 경로로 시작하므로(`render.fps: ...`)
        # 앱이 목록으로 펼치면 사용자가 어느 줄을 고쳐야 하는지 바로 안다.
        raise ApiError("schema", f"{path.name}을 열 수 없다", error.messages) from error


# --- 디스패치 -------------------------------------------------------------------


def handle(
    request: Any, *, emit: Callable[[dict[str, Any]], None] | None = None
) -> dict[str, Any]:
    """요청 하나를 처리해 응답 하나를 만든다.

    **예외를 밖으로 내지 않는다.** 백엔드가 요청 하나 때문에 죽으면 앱은 열려 있고 저장은
    불가능한 상태가 된다 — 사용자에게는 그것이 가장 나쁜 실패다. 알 수 없는 예외도
    `internal`로 실어 보내고 루프는 계속 돈다.

    Args:
        emit: 줄 하나를 내보내는 함수. 주면 진행 알림이 여기로 나가고(#30), 주지 않으면
            알림은 버려진다 — 파일·목록으로 돌리는 경로가 그쪽이다.
    """
    if not isinstance(request, dict):
        return _failure(None, ApiError("bad_request", "요청은 JSON 객체 한 줄이어야 한다"))

    identifier = request.get("id")
    method = request.get("method")
    params = request.get("params") or {}
    if not isinstance(params, dict):
        return _failure(identifier, ApiError("bad_request", "params는 매핑이어야 한다"))

    handler = METHODS.get(method) if isinstance(method, str) else None
    if handler is None:
        return _failure(
            identifier,
            ApiError(
                "unknown_method",
                f"알 수 없는 method다: {method!r}",
                [f"쓸 수 있는 method: {', '.join(sorted(METHODS))}"],
            ),
        )

    def notify(event: str, **fields: Any) -> None:
        # **알림에도 요청 `id`를 싣는다.** 재시도한 뒤 이전 렌더의 늦은 알림이 오면 화면이
        # 거꾸로 갈 수 있고, 앱은 프리뷰에서 같은 함정을 티켓으로 막고 있다 (#30).
        if emit is not None:
            emit({"event": event, "id": identifier, **fields})

    try:
        return {"id": identifier, "result": handler(params, notify)}
    except ApiError as error:
        return _failure(identifier, error)
    except Exception as error:  # noqa: BLE001 - 무엇이든 앱에 전달하고 루프는 유지한다
        return _failure(identifier, ApiError("internal", f"{type(error).__name__}: {error}"))


def _failure(identifier: Any, error: ApiError) -> dict[str, Any]:
    return {"id": identifier, "error": error.payload()}


def serve(stdin: TextIO | None = None, stdout: TextIO | None = None) -> None:
    """stdin의 줄을 받아 stdout으로 답한다. stdin이 닫히면 끝난다.

    앱이 사라지면 파이프가 EOF가 되고 이 함수가 돌아온다 — **고아 프로세스를 막는 것이
    별도의 수명 관리 코드가 아니라 이 for 문이다** (스파이크 4.2).
    """
    if stdin is None or stdout is None:
        _use_utf8()
    stdin = stdin or sys.stdin
    stdout = stdout or sys.stdout

    # 스레드에서도 이 함수로 쓴다. 줄이 섞이면 앱 쪽 파서가 한 줄 = JSON 하나를 잃는다.
    guard = threading.Lock()

    def emit(payload: dict[str, Any]) -> None:
        with guard:
            _emit(stdout, payload)

    def background(request: dict[str, Any]) -> None:
        # **응답을 이 루프가 내지 않는다.** 끝나는 순서가 요청 순서와 다를 수 있고, 그래도
        # 되는 이유는 앱이 `id`로 짝을 찾기 때문이다 (`electron/main.js`의 `pending`).
        # daemon인 것은 stdin이 닫혔을 때 프리뷰가 종료를 붙잡지 않기 위해서다.
        threading.Thread(
            target=lambda: emit(handle(request, emit=emit)), daemon=True
        ).start()

    # **렌더 중에 백엔드가 끝나면 ffmpeg가 남는다** (#30). 렌더 스레드는 daemon이라 stdin EOF로
    # 이 함수가 돌아올 때 그냥 사라지지만, 자식 ffmpeg는 계속 돌아 사용자가 앱을 닫은 뒤에
    # 최종 mp4를 완성한다. `atexit`인 것은 정상 종료(EOF)에서 확실히 지나는 자리이기
    # 때문이고, 강제 종료로 남은 것까지 지키지는 못한다 (프리뷰 임시 디렉터리와 같은 선이다).
    atexit.register(video_renderer.kill_active)

    emit({"event": "ready", "pid": os.getpid(), "protocol": PROTOCOL_VERSION})
    for response in respond(stdin, background=background, emit=emit):
        emit(response)


def respond(
    lines: Iterable[str],
    *,
    background: Callable[[dict[str, Any]], None] | None = None,
    emit: Callable[[dict[str, Any]], None] | None = None,
) -> Iterator[dict[str, Any]]:
    """요청 줄들 → 응답들. 파일이나 목록으로도 돌릴 수 있게 stdio와 분리한다.

    Args:
        background: 주면 `BACKGROUND_METHODS`의 요청을 그쪽에 넘기고 여기서는 아무것도
            내지 않는다 — 그 응답은 넘겨받은 쪽이 직접 쓴다. 주지 않으면 전부 순서대로
            처리한다(테스트와 파일 입력이 그 경로다).
        emit: 진행 알림이 나가는 자리 (#30). `background`와 갈라 둔 이유는 알림이 응답과
            달리 **요청 하나에 여러 줄**이고, 여기서 `yield`로는 표현되지 않기 때문이다.
    """
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            request = json.loads(line)
        except json.JSONDecodeError as error:
            yield _failure(None, ApiError("bad_request", f"JSON 문법 오류 — {error}"))
            continue
        if (
            background is not None
            and isinstance(request, dict)
            and request.get("method") in BACKGROUND_METHODS
        ):
            background(request)
            continue
        yield handle(request, emit=emit)


def _use_utf8() -> None:
    """파이프 stdio를 UTF-8로 고정한다 (스파이크 4.3).

    **첫 줄을 쓰기 전에 불러야 한다.** 기본값은 콘솔 코드페이지라 한글이 든 응답이 조용히
    깨지고, 깨진 뒤에는 앱 쪽에서 원인이 드러나지 않는다.
    """
    sys.stdout.reconfigure(encoding="utf-8", newline="\n")
    sys.stdin.reconfigure(encoding="utf-8")


def _emit(stream: TextIO, payload: dict[str, Any]) -> None:
    stream.write(json.dumps(payload, ensure_ascii=False) + "\n")
    stream.flush()


def main() -> None:
    serve()


if __name__ == "__main__":
    main()
