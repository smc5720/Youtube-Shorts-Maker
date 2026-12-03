"""스파이크 #108 공통 — 테스트 장면 타임라인, 인코딩 명령, 결과 검증.

후보마다 다른 것은 "프레임을 어떻게 그리는가"뿐이다. 타임라인(장면 경계)·오디오·인코더 설정·
검증은 전부 여기 하나에 있어 후보 간 차이가 그리는 방식에서만 나오게 한다.

- 타임라인은 출하 코드의 `video_renderer.align()`을 그대로 부른다. 새 렌더러도 지켜야 하는
  계약이기 때문이다(#135).
- 인코더 설정은 `video_renderer.build_command`와 같은 값(libx264 crf 20, yuv420p, aac 192k)이다.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

SPIKE_DIR = Path(__file__).resolve().parent
REPO = SPIKE_DIR.parents[2]
FONTS = REPO / "assets" / "fonts"
WORK = SPIKE_DIR / "work"
"""렌더 결과·중간 파일. 커밋하지 않는다(.gitignore)."""

FONT_FILES = {500: "Pretendard-Medium.otf", 700: "Pretendard-Bold.otf", 800: "Pretendard-ExtraBold.otf"}

sys.path.insert(0, str(REPO / "src"))
from shorts_maker.video_renderer import CRF, align  # noqa: E402

AUDIO_BITRATE = "192k"


def ffmpeg_bin(name: str = "ffmpeg") -> str:
    """PATH → winget 설치 위치 순으로 찾는다. 새로 설치한 직후 셸에 PATH가 반영되지 않은 경우."""
    found = shutil.which(name)
    if found:
        return found
    packages = Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "WinGet" / "Packages"
    for candidate in packages.glob(f"Gyan.FFmpeg*/*/bin/{name}.exe"):
        return str(candidate)
    raise SystemExit(f"{name}를 찾지 못했다")


def load_spec() -> dict:
    return json.loads((SPIKE_DIR / "spec.json").read_text(encoding="utf-8"))


def timeline(spec: dict) -> list[dict]:
    """질문 → 카운트다운 → 정답 × 문제 수. 프레임 경계는 출하 코드의 align()이 정한다."""
    kinds = ("question", "countdown", "answer")
    scenes = [
        {"role": kind, "q": q, "duration": spec["durations"][kind]}
        for q in range(len(spec["quiz"]))
        for kind in kinds
    ]
    aligned = align({"scenes": scenes}, fps=spec["fps"])
    out, start = [], 0
    for index, (scene, frames) in enumerate(zip(scenes, aligned.frames)):
        out.append({"index": index, "kind": scene["role"], "q": scene["q"], "start": start, "frames": frames})
        start += frames
    return out


def total_frames(spec: dict) -> int:
    last = timeline(spec)[-1]
    return last["start"] + last["frames"]


def write_timeline_json() -> Path:
    """JS 후보(b1·b2·d)가 읽는 타임라인. Python이 align()으로 계산한 값을 그대로 넘긴다 —
    JS 쪽에서 같은 공식을 다시 구현하면 경계를 소유하는 자리가 둘이 된다."""
    spec = load_spec()
    WORK.mkdir(exist_ok=True)
    path = WORK / "timeline.json"
    path.write_text(json.dumps({"spec": spec, "scenes": timeline(spec), "total": total_frames(spec)},
                               ensure_ascii=False), encoding="utf-8")
    return path


def voice_path() -> Path:
    """낭독 대역. 50초 사인파 펄스 — 오디오 인코딩 비용을 후보 간에 같게 두는 것이 목적이다."""
    spec = load_spec()
    WORK.mkdir(exist_ok=True)
    path = WORK / "voice.mp3"
    if not path.exists():
        length = total_frames(spec) / spec["fps"]
        subprocess.run(
            [ffmpeg_bin(), "-hide_banner", "-loglevel", "error", "-y",
             "-f", "lavfi", "-i", f"sine=f=220:sample_rate=48000:duration={length}",
             "-af", "volume='0.3*gt(sin(2*PI*t*1.5),0)':eval=frame",
             "-c:a", "libmp3lame", "-b:a", "128k", str(path)],
            check=True, stdin=subprocess.DEVNULL,
        )
    return path


def encode_args(spec: dict, output: Path) -> list[str]:
    """영상 입력 뒤에 붙는 공통 꼬리 — 오디오 입력, 매핑, 출하 렌더러와 같은 인코더 설정."""
    length = f"{total_frames(spec) / spec['fps']:.6f}"
    return [
        "-i", str(voice_path()),
        "-map", "0:v", "-map", "1:a",
        "-c:v", "libx264", "-crf", str(CRF), "-pix_fmt", "yuv420p", "-r", str(spec["fps"]),
        "-c:a", "aac", "-b:a", AUDIO_BITRATE,
        "-t", length, "-movflags", "+faststart", str(output),
    ]


def rawpipe_command(spec: dict, output: Path, pix_fmt: str) -> list[str]:
    """프레임을 stdin으로 받는 인코더. 브라우저·Skia 후보가 쓴다."""
    return [
        ffmpeg_bin(), "-hide_banner", "-loglevel", "error", "-y",
        "-f", "rawvideo", "-pix_fmt", pix_fmt, "-s", f"{spec['width']}x{spec['height']}",
        "-r", str(spec["fps"]), "-i", "-",
        *encode_args(spec, output),
    ]


# --- 검증 ----------------------------------------------------------------------------------


def frame_hashes(mp4: Path) -> list[str]:
    """디코드한 영상 프레임별 MD5. 두 번 렌더한 결과의 결정성 비교에 쓴다."""
    out = subprocess.run(
        [ffmpeg_bin(), "-hide_banner", "-loglevel", "error", "-i", str(mp4), "-map", "0:v",
         "-f", "framemd5", "-"],
        check=True, capture_output=True, text=True, stdin=subprocess.DEVNULL,
    ).stdout
    return [line.rsplit(",", 1)[1].strip() for line in out.splitlines() if line and not line.startswith("#")]


def marker_level(index: int) -> int:
    """장면 인덱스 → 좌상단 마커의 회색 값. H.264 왜곡을 견디도록 16 간격으로 벌린다."""
    return 16 * index + 8


def check_boundaries(mp4: Path, spec: dict) -> dict:
    """마커 렌더 결과에서 장면 경계 프레임이 align()과 일치하는지 본다.

    경계마다 `start-1`(앞 장면)과 `start`(이 장면) 두 프레임의 마커를 읽는다. 마커는 전환
    효과 위에 그려지므로 크로스페이드 중에도 들어오는 장면의 인덱스를 낸다.
    """
    scenes = timeline(spec)
    probes: list[tuple[int, int]] = []  # (frame, expected_index)
    for scene in scenes[1:]:
        probes.append((scene["start"] - 1, scene["index"] - 1))
        probes.append((scene["start"], scene["index"]))
    select = "+".join(f"eq(n\\,{frame})" for frame, _ in probes)
    size = spec["marker"]["size"]
    raw = subprocess.run(
        [ffmpeg_bin(), "-hide_banner", "-loglevel", "error", "-i", str(mp4),
         "-vf", f"select='{select}',crop={size - 8}:{size - 8}:4:4,scale=1:1:flags=area,format=gray",
         "-fps_mode", "passthrough", "-f", "rawvideo", "-"],
        check=True, capture_output=True, stdin=subprocess.DEVNULL,
    ).stdout
    mismatches = []
    for (frame, expected), level in zip(probes, raw):
        got = round((level - 8) / 16)
        if got != expected:
            mismatches.append({"frame": frame, "expected": expected, "got": got, "level": level})
    return {"probes": len(probes), "read": len(raw), "mismatches": mismatches,
            "ok": len(raw) == len(probes) and not mismatches}


def probe_frames(mp4: Path) -> int:
    out = subprocess.run(
        [ffmpeg_bin("ffprobe"), "-v", "error", "-count_frames", "-select_streams", "v:0",
         "-show_entries", "stream=nb_read_frames", "-of", "csv=p=0", str(mp4)],
        check=True, capture_output=True, text=True, stdin=subprocess.DEVNULL,
    ).stdout
    return int(out.strip())


def sha1(data: bytes) -> str:
    return hashlib.sha1(data).hexdigest()


SAMPLE_FRAMES = {
    "question": 40,       # 카드 진입이 끝난 뒤 질문 2줄
    "transition": 125,    # 질문 → 카운트다운 크로스페이드 중간(경계 121 + 4)
    "countdown": 166,     # 카운트다운 1.5초 — 진행 바 절반
    "answer-mid": 218,    # 정답 확대 중(정답 장면 시작 211 + 7)
    "answer": 290,        # 정답 확대 끝
}
"""문서에 싣는 비교 프레임(1번 문제)."""


def export_samples(mp4: Path, name: str) -> list[str]:
    dest = SPIKE_DIR / "frames"
    dest.mkdir(exist_ok=True)
    written = []
    for label, frame in SAMPLE_FRAMES.items():
        path = dest / f"{name}-{label}.png"
        subprocess.run(
            [ffmpeg_bin(), "-hide_banner", "-loglevel", "error", "-y", "-i", str(mp4),
             "-vf", f"select='eq(n\\,{frame})'", "-fps_mode", "passthrough", "-frames:v", "1",
             str(path)],
            check=True, stdin=subprocess.DEVNULL,
        )
        written.append(path.name)
    return written
