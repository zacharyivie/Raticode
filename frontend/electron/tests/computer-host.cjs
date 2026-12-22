// Starts RT Computer Use's desktop service in a bare Electron process on a hidden
// display, for the live provider check (benchmarks/computer_use_live.py). It writes the
// service's address and admin token to the file named by RATICODE_TEST_COMPUTER_HOST_FILE
// (mode 0600), then reads one JSON command per line from standard input:
//   {"target": ["python3", "computer-target.py", OUT, CODE]}  start a window to use
//   {"timings": true}                                         calls since target
//   {"shot": "/path/screen.png"}                               save the whole screen
// and quits when standard input closes.
const { runInBackgroundDisplay } = require("./background-display.cjs");

runInBackgroundDisplay();

const fs = require("node:fs");
const path = require("node:path");
const readline = require("node:readline");
const { spawn } = require("node:child_process");
const { app, BrowserWindow, globalShortcut, ipcMain, nativeImage, screen } = require("electron");
const { startComputerUse } = require("../computer-desktop.cjs");
const { createX11Driver } = require("../computer-x11.cjs");
const { createComputerTimings } = require("../../benchmarks/computer-timings.cjs");

const file = process.env.RATICODE_TEST_COMPUTER_HOST_FILE;
if (!file) {
  console.error("Set RATICODE_TEST_COMPUTER_HOST_FILE.");
  process.exit(2);
}
app.on("window-all-closed", () => {});
app.whenReady().then(async () => {
  const timings = createComputerTimings();
  const computer = await startComputerUse({
    BrowserWindow, globalShortcut, ipcMain, nativeImage, screen, userData: path.dirname(file), ozone: "x11",
    createControl: timings.createControl,
  });
  const children = new Set();
  const lines = readline.createInterface({ input: process.stdin });
  lines.on("line", async (line) => {
    try {
      const command = JSON.parse(line);
      if (Array.isArray(command.target)) {
        timings.reset();
        for (const child of children) child.kill();
        const child = spawn(command.target[0], command.target.slice(1), { stdio: "ignore" });
        children.add(child);
        child.once("exit", () => children.delete(child));
      } else if (command.timings) {
        console.log(JSON.stringify({ calls: timings.snapshot() }));
        return;
      } else if (typeof command.shot === "string") {
        const driver = createX11Driver();
        const image = await driver.capture().finally(() => driver.close());
        for (let index = 3; index < image.data.length; index += 4) image.data[index] = 255;
        fs.writeFileSync(command.shot, nativeImage.createFromBitmap(image.data, { width: image.width, height: image.height }).toPNG());
      }
      console.log(JSON.stringify({ done: true }));
    } catch (error) {
      console.log(JSON.stringify({ error: error.message }));
    }
  });
  lines.on("close", () => {
    for (const child of children) child.kill();
    computer.close();
    app.exit(0);
  });
  fs.writeFileSync(file, JSON.stringify({ url: computer.service.url, adminToken: computer.service.adminToken, support: computer.support }), { mode: 0o600 });
}).catch((error) => {
  console.error(error.stack || String(error));
  app.exit(1);
});
