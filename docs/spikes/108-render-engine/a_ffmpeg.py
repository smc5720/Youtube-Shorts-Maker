"""후보 (a) — 현행 방식. FFmpeg 필터 그래프 하나로 테스트 장면을 그린다.

출하 렌더러(`overlay.py`·`video_renderer.py`)는 이 테스트 장면의 표현(카드, 연속 진행 바,
easing 확대, 장면 전환)을 갖고 있지 않으므로, 같은 원시 요소(`drawtext`·`overlay`·`gradients`)로
새로 짰다. 필터가 그리지 못하는 것은 출하 렌더러와 같은 우회로를 쓴다:

- **라운드 카드와 그림자** — 필터에 라운드 사각형·블러 그림자가 없다. Pillow로 PNG를 미리
  만들어 overlay한다.
- **연속 진행 바** — `drawbox`는 폭을 시간으로 바꿀 수 없다(CLAUDE.md). 채움 PNG를 트랙 크기
  캔버스 위에서 왼쪽으로 밀어내 "줄어드는" 것처럼 보이게 한다(overlay가 캔버스 밖을 자른다).
  그래서 채움의 왼쪽 끝이 둥글지 않고 잘린 직각이다.
- **easing** — 표현식으로 적는다. CSS `cubic-bezier()`는 표현식에서 풀 수 없어(역함수가 필요)
  근사식(easeOutCubic, easeOutBack)을 쓴다.
- **색 전환** — `drawtext`의 색은 표현식을 받지 않아 같은 텍스트 두 인스턴스의 alpha를 교차한다.
- **불투명도 easing** — `fade`는 선형뿐이다. 카드 진입의 불투명도는 CSS와 달리 선형이다.
- **장면 전환** — 장면마다 따로 그린 구간을 `xfade`로 잇는다. 구간마다 전환 길이만큼 더 그려
  총 길이와 경계를 align()에 맞춘다.
"""

from __future__ import annotations

import subprocess
import time
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

import common

ASSETS = common.WORK / "a_assets"


def _rgba(hex_rgba: str) -> tuple[int, int, int, int]:
    v = hex_rgba.lstrip("#")
    return (int(v[0:2], 16), int(v[2:4], 16), int(v[4:6], 16), int(v[6:8], 16) if len(v) == 8 else 255)


def _ff_color(hex_rgba: str) -> str:
    v = hex_rgba.lstrip("#")
    return f"0x{v[:6]}" + (f"@{int(v[6:8], 16) / 255:.3f}" if len(v) == 8 else "")


def make_assets(spec: dict) -> dict:
    """필터가 못 그리는 것을 PNG로 — 카드(+그림자), 진행 바 트랙·채움."""
    ASSETS.mkdir(parents=True, exist_ok=True)
    card, shadow = spec["card"], spec["card"]["shadow"]
    pad = shadow["blur"] * 2
    w, h = card["w"] + 2 * pad, card["h"] + shadow["dy"] + 2 * pad
    layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    ImageDraw.Draw(layer).rounded_rectangle(
        (pad, pad + shadow["dy"], pad + card["w"], pad + shadow["dy"] + card["h"]),
        card["radius"], fill=_rgba(shadow["color"]))
    layer = layer.filter(ImageFilter.GaussianBlur(shadow["blur"] / 2))
    ImageDraw.Draw(layer).rounded_rectangle((pad, pad, pad + card["w"], pad + card["h"]), card["radius"],
                                            fill=_rgba(card["color"]))
    layer.save(ASSETS / "card.png")

    bar = spec["countdown"]["bar"]
    for name, color in (("track", bar["track"]), ("fill", bar["fill"])):
        img = Image.new("RGBA", (bar["w"], bar["h"]), (0, 0, 0, 0))
        ImageDraw.Draw(img).rounded_rectangle((0, 0, bar["w"] - 1, bar["h"] - 1), bar["radius"], fill=_rgba(color))
        img.save(ASSETS / f"{name}.png")
    return {"card_xy": (card["x"] - pad, card["y"] - pad)}


def _text_file(name: str, text: str) -> str:
    """텍스트는 파일로 넘긴다 — `%`·`:`·따옴표 이스케이프를 필터 문자열에서 피한다."""
    path = ASSETS / f"{name}.txt"
    path.write_text(text, encoding="utf-8")
    return path.relative_to(common.REPO).as_posix()


def _font(weight: int) -> str:
    # 저장소 루트를 cwd로 실행하므로 상대 경로 — Windows 드라이브 콜론 이스케이프가 필요 없다.
    return (common.FONTS / common.FONT_FILES[weight]).relative_to(common.REPO).as_posix()


def _drawtext(text_path: str, weight: int, size: str, cy: str, color: str, alpha: str = "1") -> str:
    # y는 잉크 높이(text_h)의 중심을 cy에 맞춘다. HTML/Skia는 글꼴 메트릭 상자의 중심이라
    # 몇 픽셀 다를 수 있다(문서 5장).
    return (f"drawtext=fontfile={_font(weight)}:textfile={text_path}:expansion=none:"
            f"fontsize='{size}':fontcolor={color}:alpha='{alpha}':"
            f"x=(w-text_w)/2:y='{cy}-text_h/2'")


def build_graph(spec: dict, marker: bool) -> tuple[list[str], str]:
    fps = spec["fps"]
    scenes = common.timeline(spec)
    transition = round(spec["transition"] * fps)
    assets = make_assets(spec)
    bg = spec["background"]
    inputs: list[str] = []
    chains: list[str] = []

    def add_input(path: Path, seconds: float) -> int:
        inputs.extend(["-loop", "1", "-framerate", str(fps), "-t", f"{seconds:.6f}", "-i", str(path)])
        return len(inputs) // 8 - 1

    for scene in scenes:
        i = scene["index"]
        frames = scene["frames"] + (transition if i + 1 < len(scenes) else 0)
        length = frames / fps
        quiz = spec["quiz"][scene["q"]]
        steps = [f"gradients=s={spec['width']}x{spec['height']}:c0={_ff_color(bg['top'])}:c1={_ff_color(bg['bottom'])}"
                 f":x0=0:y0=0:x1=0:y1={spec['height'] - 1}:nb_colors=2:speed=0:r={fps}:d={length:.6f}"]
        chain = f"{steps[0]}[bg{i}]"
        last = f"bg{i}"

        if scene["kind"] == "question":
            card = spec["card"]
            enter = card["enter"]["duration"]
            ease = f"(1-pow(1-min(t/{enter},1),3))"
            k = add_input(ASSETS / "card.png", length)
            x, y = assets["card_xy"]
            chain += (f";[{k}:v]format=rgba,fade=t=in:st=0:d={enter}:alpha=1[card{i}]"
                      f";[{last}][card{i}]overlay=x={x}:y='{y}+{card['enter']['dy']}*(1-{ease})':eval=frame:format=auto[c{i}]")
            last = f"c{i}"
            dy = f"{card['enter']['dy']}*(1-{ease})"
            label = spec["label"]
            texts = [_drawtext(_text_file(f"label{scene['q']}", f"Q{scene['q'] + 1}"), label["weight"],
                               str(label["size"]), f"({label['cy']}+{dy})", _ff_color(label["color"]), ease)]
            qs = spec["question"]
            for li, (line, cy) in enumerate(zip(quiz["lines"], qs["cy"])):
                texts.append(_drawtext(_text_file(f"q{scene['q']}_{li}", line), qs["weight"], str(qs["size"]),
                                       f"({cy}+{dy})", _ff_color(qs["color"]), ease))
            chain += f";[{last}]{','.join(texts)}[t{i}]"
            last = f"t{i}"

        elif scene["kind"] == "countdown":
            cd = spec["countdown"]
            bar = cd["bar"]
            kt = add_input(ASSETS / "track.png", length)
            kf = add_input(ASSETS / "fill.png", length)
            chain += (f";[{kt}:v]format=rgba[tr{i}];[{kf}:v]format=rgba[fi{i}]"
                      f";[tr{i}][fi{i}]overlay=x='-{bar['w']}*min(t/3,1)':y=0:eval=frame:format=auto[bar{i}]"
                      f";[{last}][bar{i}]overlay=x={bar['x']}:y={bar['y']}:format=auto[b{i}]")
            last = f"b{i}"
            numbers = []
            for k, n in enumerate((3, 2, 1)):
                enable = f"gte(t,{k})*lt(t,{k + 1})" if k < 2 else f"gte(t,{k})"
                numbers.append(_drawtext(_text_file(f"n{n}", str(n)), cd["weight"], str(cd["size"]), str(cd["cy"]),
                                         _ff_color(cd["color"])) + f":enable='{enable}'")
            chain += f";[{last}]{','.join(numbers)}[t{i}]"
            last = f"t{i}"

        else:
            ans = spec["answer"]
            label = ans["label"]
            p = f"min(t/{ans['duration']},1)"
            back = f"(1+2.70158*pow({p}-1,3)+1.70158*pow({p}-1,2))"
            size = f"{ans['size']}*({ans['scale_from']}+{1 - ans['scale_from']:.2f}*{back})"
            answer_file = _text_file(f"a{scene['q']}", quiz["answer"])
            texts = [
                _drawtext(_text_file("alabel", label["text"]), label["weight"], str(label["size"]), str(label["cy"]),
                          _ff_color(label["color"])),
                _drawtext(answer_file, ans["weight"], size, str(ans["cy"]), _ff_color(ans["from"]), f"1-{p}"),
                _drawtext(answer_file, ans["weight"], size, str(ans["cy"]), _ff_color(ans["to"]), p),
            ]
            chain += f";[{last}]{','.join(texts)}[t{i}]"
            last = f"t{i}"

        chain += f";[{last}]format=yuv420p,setsar=1[s{i}]"
        chains.append(chain)

    # 장면 구간을 xfade로 잇는다. offset은 직전까지 이어진 결과의 시간축(= 영상 전체) 기준이다.
    joined = "s0"
    for scene in scenes[1:]:
        i = scene["index"]
        chains.append(f"[{joined}][s{i}]xfade=transition=fade:duration={spec['transition']}"
                      f":offset={scene['start'] / fps:.6f}[x{i}]")
        joined = f"x{i}"

    tail = f"[{joined}]"
    if marker:
        size = spec["marker"]["size"]
        boxes = [f"drawbox=x=0:y=0:w={size}:h={size}:t=fill:"
                 f"color=0x{common.marker_level(s['index']):02x}{common.marker_level(s['index']):02x}{common.marker_level(s['index']):02x}:"
                 f"enable='gte(n,{s['start']})*lt(n,{s['start'] + s['frames']})'" for s in scenes]
        chains.append(f"{tail}{','.join(boxes)}[video]")
    else:
        chains.append(f"{tail}null[video]")
    return inputs, ";\n".join(chains)


def render(out: Path, marker: bool) -> dict:
    spec = common.load_spec()
    inputs, graph = build_graph(spec, marker)
    script = common.WORK / "a_graph.txt"
    script.write_text(graph, encoding="utf-8")
    audio_index = len(inputs) // 8
    tail = common.encode_args(spec, out)
    # encode_args는 영상 입력이 0번이라고 가정한다 — 필터 그래프 출력으로 바꿔 끼운다.
    tail = [arg for arg in tail]
    tail[tail.index("0:v")] = "[video]"
    tail[tail.index("1:a")] = f"{audio_index}:a"
    command = [common.ffmpeg_bin(), "-hide_banner", "-loglevel", "error", "-y", *inputs,
               *tail[:2],  # -i voice
               "-/filter_complex", str(script), *tail[2:]]
    t0 = time.perf_counter()
    proc = subprocess.run(command, cwd=common.REPO, capture_output=True, text=True, encoding="utf-8",
                          stdin=subprocess.DEVNULL)
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr[-3000:])
    return {"candidate": "a", "inputs": audio_index + 1, "graph_chars": len(graph),
            "total_sec": round(time.perf_counter() - t0, 2)}
