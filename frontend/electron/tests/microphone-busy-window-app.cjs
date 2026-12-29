// One Electron run for microphone-busy-window.test.cjs. It opens the page in
// RATICODE_MICROPHONE_PAGE from a file, as the packaged app does, and has the app's own
// microphone code (lib/warmMicrophone.js) listen while the window keeps getting busy.
// Prints what reached the window as `MICROPHONE {json}`.
// microphone-busy-window.test.cjs already starts this on a hidden display; run directly, it moves there.
require("./background-display.cjs").runInBackgroundDisplay();
const { app, BrowserWindow } = require("electron");

const page = process.env.RATICODE_MICROPHONE_PAGE;
if (!page) throw new Error("RATICODE_MICROPHONE_PAGE names the test page.");
app.disableHardwareAcceleration();
app.commandLine.appendSwitch("no-sandbox");
app.commandLine.appendSwitch("disable-dev-shm-usage");
app.commandLine.appendSwitch("autoplay-policy", "no-user-gesture-required");
const timer = setTimeout(() => { console.error("The microphone test timed out"); app.exit(1); }, 60000);

app.whenReady().then(async () => {
  const window = new BrowserWindow({ show: false, webPreferences: { contextIsolation: true, nodeIntegration: false, sandbox: true, backgroundThrottling: false } });
  window.webContents.on("console-message", ({ message }) => console.error(message));
  await window.loadFile(page);
  const heard = await window.webContents.executeJavaScript(`new Promise((resolve, reject) => {
    const wait = () => (window.listenWhileBusy ? window.listenWhileBusy().then(resolve, reject) : setTimeout(wait, 20));
    wait();
  })`);
  clearTimeout(timer);
  console.log(`MICROPHONE ${JSON.stringify(heard)}`);
  app.exit(0);
}).catch((error) => { console.error(error); app.exit(1); });
