// 후보 (b1) — Electron 오프스크린 BrowserWindow로 scene/index.html을 프레임 단위로 시킹·캡처하고
// BGRA 비트맵을 FFmpeg stdin으로 흘린다.
//
// 실행: electron b1_electron/main.js <job.json>
//   job = { timeline: <timeline.json 경로>, command: [ffmpeg 인자...], marker: bool,
//           mode: "capture" | "paint", workers: 1 }
// 결과: stdout 마지막 줄에 JSON 한 줄.

const { app, BrowserWindow } = require("electron");
const { spawn } = require("node:child_process");
const fs = require("node:fs");
const path = require("node:path");
const crypto = require("node:crypto");

app.commandLine.appendSwitch("force-device-scale-factor", "1");
// 결정성 스위치(job.deterministic). 컴포지터 스레드가 opacity·transform 애니메이션을 따로
// 돌리면 메인 스레드의 시킹과 어긋난 프레임이 나온다(5장). 헤드리스 렌더 도구들이 쓰는 조합이다.
const DETERMINISTIC_SWITCHES = ["run-all-compositor-stages-before-draw", "disable-threaded-animation",
  "disable-threaded-scrolling", "disable-checker-imaging", "disable-new-content-rendering-timeout"];
app.disableHardwareAcceleration(); // 결정성 비교를 GPU 드라이버와 떼어 놓는다(4장).

const job = JSON.parse(fs.readFileSync(process.argv[process.argv.length - 1], "utf8"));
if (job.deterministic) for (const name of DETERMINISTIC_SWITCHES) app.commandLine.appendSwitch(name);
const timeline = JSON.parse(fs.readFileSync(job.timeline, "utf8"));
const W = timeline.spec.width;
const H = timeline.spec.height;

function write(stream, buffer) {
  return new Promise((resolve) => {
    if (stream.write(buffer)) resolve();
    else stream.once("drain", resolve);
  });
}

async function openScene() {
  const win = new BrowserWindow({
    show: false,
    width: W,
    height: H,
    useContentSize: true,
    // 1080x1920은 대부분의 모니터보다 크다. 이것이 없으면 오프스크린 창도 작업 영역 높이로
    // 잘린다(이 머신에서 1392px).
    enableLargerThanScreen: true,
    webPreferences: { offscreen: true, backgroundThrottling: false },
  });
  // 오프스크린 창은 페인트가 없으면 프레임을 내지 않는다. 시킹 뒤 invalidate로 한 장을 받는다.
  win.webContents.setFrameRate(job.frameRate || 60);
  win.setContentSize(W, H);
  await win.loadFile(path.join(__dirname, "..", "scene", "index.html"));
  const animations = await win.webContents.executeJavaScript(
    `initScene(${JSON.stringify(timeline)}, ${JSON.stringify({ marker: !!job.marker })})`
  );
  return { win, animations };
}

function nextPaint(win) {
  return new Promise((resolve) => {
    win.webContents.once("paint", (_event, _dirty, image) => resolve(image));
    win.webContents.invalidate();
  });
}

async function grab(win, n) {
  // paint: 시킹 직후 invalidate → 다음 paint. 한 프레임 늦은 그림이 온다(경계 검증에서 드러남).
  // paint-raf: 시킹 뒤 rAF 두 번으로 합성을 기다린 다음 paint를 받는다.
  // capture: rAF 두 번 뒤 capturePage.
  // capture-direct: rAF 없이 시킹 직후 capturePage.
  const waitPaint = job.mode === "paint-raf" || job.mode === "capture";
  await win.webContents.executeJavaScript(`seekFrame(${n}, ${waitPaint})`);
  return job.mode.startsWith("capture") ? win.webContents.capturePage() : nextPaint(win);
}

async function main() {
  const t0 = Date.now();
  const workers = job.workers || 1;
  const opened = await Promise.all(Array.from({ length: workers }, () => openScene()));
  const wins = opened.map((o) => o.win);
  const animations = opened[0].animations;
  // 첫 캡처는 버린다 — 창을 연 직후 첫 그림만 실행마다 달랐다(5장).
  if (job.warmup !== false) await Promise.all(wins.map((win) => grab(win, 0)));
  const tReady = Date.now();

  const ffmpeg = spawn(job.command[0], job.command.slice(1), { stdio: ["pipe", "inherit", "inherit"] });
  const done = new Promise((resolve) => ffmpeg.on("close", resolve));

  let captureMs = 0;
  const hashes = [];
  let sizeError = null;
  // 창마다 한 프레임씩 동시에 찍고, 순서대로 인코더에 넘긴다(b2와 같은 구조).
  for (let base = 0; base < timeline.total && !sizeError; base += workers) {
    const c0 = Date.now();
    const batch = [];
    for (let k = 0; k < workers && base + k < timeline.total; k++) batch.push(grab(wins[k], base + k));
    const images = await Promise.all(batch);
    captureMs += Date.now() - c0;
    for (let k = 0; k < images.length; k++) {
      const n = base + k;
      const size = images[k].getSize();
      if (size.width !== W || size.height !== H) {
        sizeError = size;
        break;
      }
      const bitmap = images[k].toBitmap();
      if (job.hashes) hashes.push(crypto.createHash("sha1").update(bitmap).digest("hex"));
      if (job.dump && job.dump.includes(n)) fs.writeFileSync(`${job.dumpPrefix}-${n}.bgra`, bitmap);
      await write(ffmpeg.stdin, bitmap);
    }
  }
  ffmpeg.stdin.end();
  const code = await done;
  const result = {
    candidate: "b1",
    mode: job.mode,
    frame_rate: job.frameRate || 60,
    deterministic: !!job.deterministic,
    workers: job.workers || 1,
    animations,
    frames: timeline.total,
    load_ms: tReady - t0,
    capture_ms: captureMs,
    total_ms: Date.now() - t0,
    ffmpeg_exit: code,
    size_error: sizeError,
    hashes: job.hashes ? hashes : undefined,
    electron: process.versions.electron,
    chrome: process.versions.chrome,
  };
  process.stdout.write(JSON.stringify(result) + "\n");
  app.exit(code === 0 && !sizeError ? 0 : 1);
}

app.whenReady().then(main).catch((error) => {
  process.stderr.write(String(error && error.stack || error) + "\n");
  app.exit(2);
});
