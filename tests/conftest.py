"""테스트 공용 픽스처.

**어떤 테스트도 실제 LLM이나 TTS를 부르지 않는다.** LLM은 호출 1회에 수 초와 수 센트가
들고, TTS는 비공식 엔드포인트로 나간다 (스파이크 #2 5.1). 결과가 네트워크·인증 상태에
따라 흔들리면 회귀가 아니라 엔드포인트 상태를 측정하게 된다.

`test_llm.py`·`test_tts.py`는 subprocess와 스트림 경계를 가짜로 바꾸지만, 여기서는 그보다
한 단계 위인 **provider 레지스트리**를 바꾼다. 응답 봉투를 흉내 낼 필요 없이 파이프라인이
실제로 쓰는 값만 만들면 되기 때문이다. 재시도·캐시·로그는 `RetryingProvider`와
`SpeechSynthesizer`가 그대로 씌우므로 그 경로도 함께 돈다.
"""

from __future__ import annotations

import io
import struct
import subprocess
import zlib
from collections.abc import AsyncIterator, Iterator, Mapping, Sequence
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import pytest

from shorts_maker import html_renderer
from shorts_maker.config import SPEC, Setting
from shorts_maker.llm import registry
from shorts_maker.llm.provider import LLMResult
from shorts_maker.tts import registry as tts_registry
from shorts_maker.tts import speech as speech_module
from shorts_maker.tts.edge_tts import PROVIDER_NAME as TTS_PROVIDER_NAME

STUB_MODEL = "stub-model-1"
"""응답이 보고하는 실제 모델 ID. 요청한 별칭(`opus`)과 달라야 로그 검증이 의미가 있다."""


class StubLLM:
    """등록된 provider를 대신하는 가짜.

    기본 동작은 **요청받은 JSON Schema를 만족하는 값을 만드는 것**이다 — claude CLI가
    `--json-schema`로 하는 일과 같다 (스파이크 2.2). 덕분에 호출부 테스트가 문제 수 같은
    값을 매번 손으로 맞추지 않아도 되고, 넘긴 스키마가 실제로 쓸 수 있는 모양인지도
    함께 검증된다.

    특정 응답이 필요하면 `reply()`로 미리 넣는다. 넣은 것은 순서대로 소비되고, 바닥나면
    다시 스키마에서 만든 값을 돌려준다.
    """

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        """호출 1회당 `{"system", "prompt", "schema", "model", "role"}`."""

        self._replies: list[Any] = []

    def reply(self, *payloads: Any) -> None:
        """다음 호출들이 돌려줄 값. `LLMError`를 넣으면 그 호출이 실패한다."""
        self._replies.extend(payloads)

    @property
    def call_count(self) -> int:
        return len(self.calls)

    def factory(self, *, model: str, options: Mapping[str, Any], timeout_sec: int) -> StubLLM:
        """`ProviderFactory` 자리에 끼워지는 생성자. 인스턴스를 공유해 호출을 한곳에 모은다."""
        self.model = model
        self.options = options
        self.timeout_sec = timeout_sec
        return self

    # --- LLMProvider ------------------------------------------------------

    name = "stub"
    model = "stub"

    def complete_json(
        self, *, system: str, prompt: str, schema: Mapping[str, Any]
    ) -> LLMResult:
        self.calls.append(
            {"system": system, "prompt": prompt, "schema": schema, "model": self.model}
        )

        payload = self._replies.pop(0) if self._replies else from_schema(schema)
        if isinstance(payload, BaseException):
            raise payload

        return LLMResult(
            data=payload,
            raw="stub",
            model=STUB_MODEL,
            cost_usd=0.0,
            latency_ms=1,
        )


def from_schema(schema: Mapping[str, Any], name: str = "") -> Any:
    """JSON Schema를 만족하는 값 하나를 만든다. 필수 필드만 채운다."""
    kinds = schema.get("type")
    kind = kinds[0] if isinstance(kinds, list) else kinds

    if "enum" in schema:
        return schema["enum"][0]
    if kind == "object":
        properties = schema.get("properties", {})
        return {
            key: from_schema(properties[key], key) for key in schema.get("required", properties)
        }
    if kind == "array":
        item = schema.get("items", {})
        return [from_schema(item, name) for _ in range(max(schema.get("minItems", 1), 1))]
    if kind == "integer" or kind == "number":
        return int(schema.get("minimum", 1))
    if kind == "boolean":
        return True

    text = f"{name} 값".strip() if name else "값"
    limit = schema.get("maxLength")
    return text[:limit] if limit is not None else text


@pytest.fixture
def stub_llm(monkeypatch: pytest.MonkeyPatch) -> Iterator[StubLLM]:
    """등록된 provider를 **전부** `StubLLM`으로 바꾼다. 실제 provider를 부르지 않는다.

    기본 provider 이름 하나만 바꾸면 기본값이 바뀌거나 provider가 늘어나는 순간 테스트가
    실제 호출로 나간다 (#142).
    """
    stub = StubLLM()
    for name in tuple(registry.BUILTIN_PROVIDERS):
        monkeypatch.setitem(registry.BUILTIN_PROVIDERS, name, stub.factory)  # type: ignore[arg-type]
    yield stub


STUB_SEGMENT_SEC = 2.5
"""가짜 ffprobe가 보고할 세그먼트 길이. 실측 경계에서 온 값임을 알아볼 수 있는 값이다."""


class StubTTS:
    """등록된 TTS provider를 대신하는 가짜. 네트워크로 나가지 않는다.

    실제 오디오가 아닌 바이트를 쓰므로 길이 측정(`ffprobe`)도 함께 가짜로 바꿔야 한다 —
    두 경계는 `SpeechSynthesizer` 안에서 붙어 있다.
    """

    name = TTS_PROVIDER_NAME
    supports_word_timings = False

    def __init__(self) -> None:
        self.calls: list[str] = []
        """합성한 문장. 재실행이 무엇을 다시 합성했는지 이 목록이 답한다."""

        self.voice = "stub-voice"
        self.error: BaseException | None = None
        """지정하면 모든 합성이 이것으로 실패한다."""

    def synthesize(self, text: str, destination: Path) -> None:
        self.calls.append(text)
        if self.error is not None:
            raise self.error
        destination.write_bytes(b"stub-audio")
        return None

    def factory(self, *, voice: str, options: Mapping[str, Any], timeout_sec: int) -> StubTTS:
        self.voice = voice
        return self

    @property
    def call_count(self) -> int:
        return len(self.calls)


@pytest.fixture
def stub_tts(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path_factory: pytest.TempPathFactory,
    stub_ffmpeg: StubFFmpeg,
) -> Iterator[StubTTS]:
    """등록된 TTS provider를 가짜로 바꾼다. 길이 측정은 `stub_ffmpeg`가 맡는다.

    캐시 경로도 함께 옮긴다. 기본값 `.cache/tts`는 **실행 디렉터리 기준 상대 경로**라
    (PRD 7.5.2) 그대로 두면 테스트가 저장소에 가짜 오디오를 쌓는다. `tmp_path` 밑에
    두지 않는 이유는 그 디렉터리가 테스트에서 `--out`으로 쓰이기 때문이다 — 캐시가
    run 디렉터리 옆에 생기면 run 개수를 세는 쪽이 그것까지 센다.
    """
    stub = StubTTS()
    monkeypatch.setitem(tts_registry.BUILTIN_PROVIDERS, TTS_PROVIDER_NAME, stub.factory)  # type: ignore[arg-type]
    monkeypatch.setitem(
        SPEC["tts"],
        "cache_dir",
        Setting(str(tmp_path_factory.mktemp("tts-cache")), "str", nullable=True),
    )
    yield stub


class StubFFmpeg:
    """FFmpeg 도구 호출 대역 — 길이 측정(`ffprobe`), 합성 트랙과 최종 렌더(`ffmpeg`)를 받는다.

    **하나로 묶여 있는 이유는 `subprocess.run` 하나를 바꾸기 때문이다.** `tts/speech.py`와
    `timeline.py`, `video_renderer.py`는 같은 `subprocess` 모듈을 부르므로 모듈 속성을 갈라
    끼울 수 없고, 대신 명령 이름과 목적지 확장자로 분기한다.

    가짜 오디오 바이트를 진짜 FFmpeg에 넘길 수 없다는 것이 두 대역의 공통 이유다 —
    `StubTTS`가 쓰는 것은 오디오가 아니다. 실제 인코딩을 확인하는 것은 진짜 FFmpeg를 쓰는
    `tests/test_video_renderer.py`의 렌더 테스트다.
    """

    def __init__(self) -> None:
        self.mix_commands: list[list[str]] = []
        """`voice.mp3`를 만든 명령. 어떤 오프셋으로 불렸는지 이 목록이 답한다."""

        self.render_commands: list[list[str]] = []
        """`final_short.mp4`를 만든 명령."""

        self.payloads: list[dict[str, Any]] = []
        """장면 페이지에 넘겼을 값 (`html_renderer.payload`). 렌더·정지 프레임마다 하나다 —
        #177부터 명령에 글자가 없어서, 무엇을 그리려 했는지는 여기서 본다."""

        self.mix_returncode = 0
        """0이 아니면 합성 트랙 생성이 실패한다."""

        self.render_returncode = 0
        """0이 아니면 최종 렌더가 실패한다."""

    def __call__(
        self, command: list[str], **kwargs: Any
    ) -> subprocess.CompletedProcess[str]:
        tool = Path(command[0]).stem
        if tool == "ffprobe":
            return subprocess.CompletedProcess(command, 0, f"{STUB_SEGMENT_SEC}\n", "")
        if tool == "ffmpeg":
            # 목적지는 FFmpeg 명령의 마지막 인자다 (`timeline.mix_voice_track`,
            # `video_renderer.encode_command`). 확장자가 어느 단계인지 말해 준다.
            destination = Path(command[-1])
            rendering = destination.suffix == ".mp4"
            commands = self.render_commands if rendering else self.mix_commands
            commands.append(command)
            returncode = self.render_returncode if rendering else self.mix_returncode
            if returncode != 0:
                return subprocess.CompletedProcess(
                    command, returncode, "", "가짜 FFmpeg 실패"
                )
            destination.write_bytes(b"stub-video" if rendering else b"stub-voice")
            return subprocess.CompletedProcess(command, 0, "", "")
        raise AssertionError(f"대역이 모르는 외부 명령이다: {command[0]}")

    def popen(self, command: list[str], **kwargs: Any) -> StubProcess:
        """`Popen`으로 부르는 자리는 최종 렌더의 인코더뿐이다 (#30, `html_renderer._Encoder`).

        **`run` 대역과 같은 판단을 지난다** — 명령을 기록하고 목적지 파일을 쓰고 종료 코드를
        정하는 것이 한 곳에 있어야 `render_returncode`로 실패를 만드는 테스트가 두 경로에서
        갈리지 않는다. 달라지는 것은 결과를 어떤 객체로 돌려주는지뿐이다.
        """
        completed = self(command, **kwargs)
        errors = kwargs.get("stderr")
        if completed.stderr and hasattr(errors, "write"):
            # 인코더의 stderr는 바이너리 임시 파일이다.
            binary = "b" in getattr(errors, "mode", "")
            errors.write(completed.stderr.encode("utf-8") if binary else completed.stderr)
        return StubProcess(completed.returncode)

    @property
    def mix_count(self) -> int:
        return len(self.mix_commands)

    @property
    def render_count(self) -> int:
        return len(self.render_commands)


class StubProcess:
    """`subprocess.Popen` 대역. 프레임을 받아 버리고, 이미 끝난 프로세스처럼 답한다."""

    def __init__(self, returncode: int) -> None:
        self.returncode = returncode
        self.stdin = io.BytesIO()
        self.stdout = None

    def wait(self, timeout: float | None = None) -> int:
        return self.returncode

    def poll(self) -> int:
        return self.returncode

    def kill(self) -> None:  # pragma: no cover - 끝난 프로세스는 죽이지 않는다
        pass


def _blank_png() -> bytes:
    """1x1 검은 PNG. 캡처 대역이 돌려주는 프레임이다 — 정지 프레임을 PNG로 여는 테스트가 있다."""

    def chunk(kind: bytes, data: bytes) -> bytes:
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    header = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
    return (
        bytes([0x89]) + b"PNG" + bytes([13, 10, 26, 10])
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(bytes(4)))
        + chunk(b"IEND", b"")
    )


STUB_FRAME = _blank_png()


@pytest.fixture
def stub_ffmpeg(monkeypatch: pytest.MonkeyPatch) -> Iterator[StubFFmpeg]:
    """`ffprobe`·`ffmpeg` 호출과 장면 캡처(Chromium)를 가짜로 바꾼다.

    **`run`과 `Popen` 둘을 바꾼다** (#30). 최종 렌더의 인코더만 `Popen`을 쓰는데(프레임을 stdin으로
    흘린다) 하나만 바꿔 두면 **가짜 오디오를 진짜 FFmpeg가 받아** 그 경로의 테스트가 전부 실패한다.

    **브라우저도 띄우지 않는다** (#177). 렌더가 장면 페이지를 캡처하게 된 뒤로, 파이프라인을 끝까지
    도는 테스트마다 Chromium을 띄우면 그 기동(페이지당 0.7~1.9초)이 테스트 수만큼 붙는다. 페이지에
    넘길 값(`html_renderer.payload` — 테마·CTA 상한 검사)은 그대로 만들어 보고, 찍는 것만 빈 PNG다.
    실제 캡처는 `test_html_renderer.py`·`test_v2_scenes.py`·전 구간 스모크가 지킨다.
    """
    stub = StubFFmpeg()
    # `speech_module.subprocess`와 `timeline_module.subprocess`, `html_renderer.subprocess`는 같은
    # 모듈 객체다.
    monkeypatch.setattr(speech_module.subprocess, "run", stub)
    monkeypatch.setattr(speech_module.subprocess, "Popen", stub.popen)

    @asynccontextmanager
    async def session(
        project: Any, scenes: Any, *, timeline: Any, marker: bool, layout: Any
    ) -> AsyncIterator[Any]:
        stub.payloads.append(html_renderer.payload(project, scenes, timeline=timeline, marker=marker))

        async def shoot(frames: Sequence[int]) -> list[bytes]:
            return [STUB_FRAME] * len(frames)

        yield shoot

    monkeypatch.setattr(html_renderer, "_session", session)
    yield stub
