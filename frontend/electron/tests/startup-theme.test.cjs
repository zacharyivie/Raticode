require("./test-tmp.cjs");
// The startup screen follows the theme, so a light theme doesn't open on a near-black
// screen. This builds the frontend into a temporary folder (vite build, a few seconds)
// and startup-theme-app.cjs opens the built index.html in real Electron with Chromium's
// headless platform, with the saved gofer-ui-theme and the system theme set per case.
// window-theme.test.cjs covers the window's own background colour behind the page.
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { spawnSync } = require("node:child_process");
const { backgroundLaunch } = require("./background-display.cjs");
const { tempFolder } = require("./temp-folder.cjs");

const FRONTEND = path.join(__dirname, "..", "..");
const SCRIPT = path.join(__dirname, "startup-theme-app.cjs");
const VITE = path.join(FRONTEND, "node_modules", "vite", "bin", "vite.js");
const LIGHT = "rgb(228, 223, 213)";
const DARK = "rgb(31, 31, 31)";

function electronBinary() {
  try {
    const binary = require("electron");
    return typeof binary === "string" && fs.existsSync(binary) ? binary : "";
  } catch {
    return "";
  }
}

const electron = electronBinary();

function quiet(output) {
  return output.split("\n").filter((line) => !/^\[\d+:|dconf|^\s*$|^\(process/.test(line)).slice(-40).join("\n");
}

test("the built startup screen shows the saved theme, else the system's", { skip: electron && fs.existsSync(VITE) ? false : "Electron or Vite isn't installed (run npm ci in frontend/)", timeout: 180000 }, () => {
  const out = tempFolder("raticode-startup-theme-");
  // The runner config loader keeps Vite from writing beside a read-only node_modules.
  const build = spawnSync(process.execPath, [VITE, "build", "--configLoader", "runner", "--outDir", out, "--emptyOutDir", "--logLevel", "error"], { cwd: FRONTEND, encoding: "utf8", timeout: 120000 });
  assert.equal(build.status, 0, quiet(`${build.stdout ?? ""}${build.stderr ?? ""}`));
  const page = path.join(out, "index.html");
  assert.match(fs.readFileSync(page, "utf8"), /<script src="\.\/startup-theme\.js"><\/script>/, "the built head loads startup-theme.js");

  const env = { ...process.env, ELECTRON_DISABLE_SANDBOX: "1", RATICODE_STARTUP_PAGE: page };
  delete env.ELECTRON_RUN_AS_NODE;
  const launch = backgroundLaunch(electron, ["--ozone-platform=headless", SCRIPT], env);
  const result = spawnSync(launch.command, launch.args, { cwd: FRONTEND, encoding: "utf8", env: launch.env, timeout: 90000 });
  const output = `${result.stdout ?? ""}${result.stderr ?? ""}`;
  assert.equal(result.status, 0, quiet(output));
  const line = (result.stdout || "").split("\n").find((entry) => entry.startsWith("STARTUP_THEME "));
  assert.ok(line, quiet(output));
  const cases = JSON.parse(line.slice("STARTUP_THEME ".length));
  const shown = (system, saved) => cases.find((entry) => entry.system === system && entry.saved === saved);

  for (const entry of cases) assert.equal(entry.appRan, false, "only the page's head ran");

  // A saved theme wins over the system's.
  const light = shown("dark", "light");
  assert.deepEqual({ dark: light.dark, background: light.background, body: light.body, color: light.color }, { dark: false, background: LIGHT, body: LIGHT, color: "rgb(48, 52, 59)" });
  const dark = shown("light", "dark");
  assert.deepEqual({ dark: dark.dark, background: dark.background, body: dark.body }, { dark: true, background: DARK, body: DARK });

  // Nothing saved yet: prefers-color-scheme decides.
  assert.deepEqual([shown("light", "").dark, shown("light", "").background], [false, LIGHT]);
  assert.deepEqual([shown("dark", "").dark, shown("dark", "").background], [true, DARK]);
});
