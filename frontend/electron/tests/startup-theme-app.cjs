// One Electron run for startup-theme.test.cjs. It opens the built index.html named by
// RATICODE_STARTUP_PAGE in an in-memory session and, per case, sets the
// system theme and the saved gofer-ui-theme, reloads, and prints what the startup
// screen shows as `STARTUP_THEME {json}`. The app's bundle (assets/*.js) is blocked,
// so what shows is the head's startup-theme.js and CSS alone: the app would set the
// same html.dark class once it ran.
// startup-theme.test.cjs already starts this on a hidden display; run directly, it moves there.
require("./background-display.cjs").runInBackgroundDisplay();
const { app, BrowserWindow, nativeTheme, session } = require("electron");

const page = process.env.RATICODE_STARTUP_PAGE;
if (!page) throw new Error("RATICODE_STARTUP_PAGE names the built index.html.");
app.disableHardwareAcceleration();
app.commandLine.appendSwitch("no-sandbox");
app.commandLine.appendSwitch("disable-dev-shm-usage");
const timer = setTimeout(() => { console.error("The startup theme test timed out"); app.exit(1); }, 60000);

// [system theme, saved theme or "" for none]
const CASES = [["dark", "light"], ["light", "dark"], ["light", ""], ["dark", ""]];

const READ = `(() => {
  const shell = document.querySelector(".startup-shell");
  const style = getComputedStyle(shell);
  return {
    dark: document.documentElement.classList.contains("dark"),
    background: style.backgroundColor,
    color: style.color,
    body: getComputedStyle(document.body).backgroundColor,
    stored: localStorage.getItem("gofer-ui-theme"),
    appRan: Boolean(document.getElementById("root").firstChild),
  };
})()`;

// One window for every case: the saved theme is set or removed before each reload.
async function show(window, [system, saved]) {
  nativeTheme.themeSource = system;
  const set = saved ? `localStorage.setItem("gofer-ui-theme", ${JSON.stringify(saved)})` : `localStorage.removeItem("gofer-ui-theme")`;
  await window.webContents.executeJavaScript(set);
  await window.webContents.loadFile(page);
  return { system, saved, ...(await window.webContents.executeJavaScript(READ)) };
}

app.whenReady().then(async () => {
  const partition = "startup-theme";
  session.fromPartition(partition).webRequest.onBeforeRequest({ urls: ["file://*/*"] }, (details, callback) => {
    callback({ cancel: /\/assets\/[^/]+\.js$/.test(details.url) });
  });
  const window = new BrowserWindow({
    show: false,
    width: 800,
    height: 600,
    webPreferences: { partition, contextIsolation: true, nodeIntegration: false, sandbox: true },
  });
  await window.loadFile(page);
  const results = [];
  for (const entry of CASES) results.push(await show(window, entry));
  clearTimeout(timer);
  console.log(`STARTUP_THEME ${JSON.stringify(results)}`);
  app.exit(0);
}).catch((error) => { console.error(error); app.exit(1); });
