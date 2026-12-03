// 롱폼 최대 길이 렌더 시간 실측 (#115 완료 조건). 스파이크 #108의 채택 구성(b1)을 그대로 쓴다:
// Electron 오프스크린 창 4개, 결정성 스위치, rAF 두 번 뒤 capturePage, BGRA → FFmpeg stdin, 첫 캡처 버림.
// 다른 점은 장면이다 — #108의 측정용 장면 대신 v2 시안의 가로 블록(H-Flow)을 롱폼 길이만큼 시킹한다.
//
// 실행: electron main.js <job.json>
//   job = { page, width, height, fps, frames, command: [ffmpeg 인자...], workers }
// 결과: stdout 마지막 줄에 JSON 한 줄.

const { app, BrowserWindow } = require("electron");
const { spawn } = require("node:child_process");
const fs = require("node:fs");

app.commandLine.appendSwitch("force-device-scale-factor", "1");
for (const name of ["run-all-compositor-stages-before-draw", "disable-threaded-animation",
  "disable-threaded-scrolling", "disable-checker-imaging", "disable-new-content-rendering-timeout"]) {
  app.commandLine.appendSwitch(name);
}
app.disableHardwareAcceleration();

const job = JSON.parse(fs.readFileSync(process.argv[process.argv.length - 1], "utf8"));

const SEEK = `(ms) => { for (const a of document.getAnimations()) { a.pause(); a.currentTime = ms; }
  return new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r))); }`;
const PRELOAD = `Promise.all(['500', '700', '800'].map((w) => document.fonts.load(w + ' 40px Pretendard')))
  .then(() => document.fonts.ready).then(() => true)`;

async function open() {
  const win = new BrowserWindow({
    show: false, width: job.width, height: job.height, useContentSize: true, enableLargerThanScreen: true,
    webPreferences: { offscreen: true, backgroundThrottling: false },
  });
  win.webContents.setFrameRate(240);
  win.setContentSize(job.width, job.height);
  await win.loadFile(job.page);
  await win.webContents.executeJavaScript(PRELOAD);
  return win;
}

async function grab(win, n) {
  await win.webContents.executeJavaScript(`(${SEEK})(${(n * 1000) / job.fps})`);
  return win.webContents.capturePage();
}

function write(stream, buffer) {
  return new Promise((resolve) => (stream.write(buffer) ? resolve() : stream.once("drain", resolve)));
}

async function main() {
  const t0 = Date.now();
  const wins = await Promise.all(Array.from({ length: job.workers }, open));
  await Promise.all(wins.map((w) => grab(w, 0)));
  const tReady = Date.now();
  const ffmpeg = spawn(job.command[0], job.command.slice(1), { stdio: ["pipe", "inherit", "inherit"] });
  const done = new Promise((resolve) => ffmpeg.on("close", resolve));
  let sizeError = null;
  for (let base = 0; base < job.frames && !sizeError; base += wins.length) {
    const batch = [];
    for (let k = 0; k < wins.length && base + k < job.frames; k++) batch.push(grab(wins[k], base + k));
    for (const image of await Promise.all(batch)) {
      const { width, height } = image.getSize();
      if (width !== job.width || height !== job.height) { sizeError = { width, height }; break; }
      await write(ffmpeg.stdin, image.toBitmap());
    }
  }
  ffmpeg.stdin.end();
  const code = await done;
  process.stdout.write(JSON.stringify({
    frames: job.frames, workers: wins.length, load_ms: tReady - t0, total_ms: Date.now() - t0,
    ffmpeg_exit: code, size_error: sizeError, electron: process.versions.electron, chrome: process.versions.chrome,
  }) + "\n");
  app.exit(code === 0 && !sizeError ? 0 : 1);
}

app.whenReady().then(main).catch((error) => {
  process.stderr.write(String((error && error.stack) || error) + "\n");
  app.exit(2);
});
