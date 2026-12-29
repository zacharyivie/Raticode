require("./background-display.cjs").runInBackgroundDisplay();
const { app, BrowserWindow } = require("electron");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { setTimeout: pause } = require("node:timers/promises");
const { resolveProgram, reviewTaskCommand } = require("../task-command.cjs");

app.disableHardwareAcceleration();
app.commandLine.appendSwitch("no-sandbox");
app.setPath("userData", process.env.RATICODE_TEST_PROFILE);
const timeout = setTimeout(() => app.exit(1), 60000);

async function main() {
  await app.whenReady();
  const parent = new BrowserWindow({ show: false });
  const calls = [];
  const messageId = "task-question-2b519d78-1576-4ea5-aad0-effda08b96ff";
  const command = "echo " + "sample/".repeat(25);
  let page;
  const errors = [];
  app.on("browser-window-created", (_event, window) => {
    page = window.webContents;
    page.on("console-message", ({ level, message }) => { if (level === "error") errors.push(message); });
  });
  const requests = [];
  await reviewTaskCommand({ messageId, command }, {
    parent, BrowserWindow, computerActive: () => false,
    request: async (...args) => { requests.push(args); return { claimed: true }; },
    pty: { spawn(program, args, options) {
      calls.push([program, ...args]);
      return require("node-pty").spawn(program, args, options);
    } },
  });
  const evaluate = expression => page.executeJavaScript(expression);
  page.debugger.attach("1.3");
  const size = (width, height) => page.debugger.sendCommand("Emulation.setDeviceMetricsOverride", { width, height, deviceScaleFactor: 1, mobile: false });
  await size(660, 430);
  const click = async () => {
    const point = await evaluate("(() => { const r = document.querySelector('#run').getBoundingClientRect(); return { x:r.x+12, y:r.y+12 }; })()");
    for (const type of ["mousePressed", "mouseReleased"]) {
      await page.debugger.sendCommand("Input.dispatchMouseEvent", { ...point, type, button: "left", clickCount: 1 });
    }
    await pause(120);
  };
  const code = "document.querySelector('code')";
  const run = "document.querySelector('#run')";
  await pause(200);
  assert.equal(await evaluate(code + ".innerText"), command);
  assert.equal(await evaluate(run + ".disabled"), false, await evaluate("document.body.innerText"));
  await evaluate(run + ".click()");
  await evaluate(code + ".style.opacity='0'");
  await click();
  await evaluate(code + ".style.opacity='1';" + code + ".style.height='32px'");
  await click();
  await evaluate(code + ".style.height='auto';" + code + ".textContent='echo short'");
  await click();
  assert.deepEqual(requests, []);
  assert.deepEqual(calls, []);
  await evaluate(code + ".textContent=" + JSON.stringify(command));
  await pause(120);
  await click();
  for (let i = 0; i < 50 && requests.length < 2; i++) await pause(60);
  // The window names the exact file and starts that one, not a fresh PATH search.
  assert.equal(await evaluate("document.querySelector('#program span').textContent"), resolveProgram("echo").file);
  assert.deepEqual(calls, [[resolveProgram("echo").file, ...command.split(" ").slice(1)]], JSON.stringify({ errors, body: await evaluate("document.body.innerText") }));
  assert.deepEqual(requests[0], ["POST", "/api/rem/messages/" + messageId + "/claim-command", { command }]);
  assert.equal(requests[1][2].refers_to, messageId);
  assert.equal(requests[1][2].body, "Command exited with code 0.");
  await size(800, 600);
  await pause(200);
  assert.deepEqual(errors, []);
  assert.equal(await evaluate("!!document.querySelector('.xterm-screen')"), true);
  assert.equal(await evaluate(run + ".hidden"), true);
  // A script changed after the window opened never starts, and the command stays unclaimed.
  const script = path.join(process.env.RATICODE_TEST_PROFILE, "fix.sh");
  fs.writeFileSync(script, "#!/bin/sh\necho read\n", { mode: 0o755 });
  requests.length = 0;
  calls.length = 0;
  // Named from the home folder, where the command runs.
  process.env.HOME = path.dirname(script);
  await reviewTaskCommand({ messageId, command: "bash fix.sh" }, {
    parent, BrowserWindow, computerActive: () => false,
    request: async (...args) => { requests.push(args); return { claimed: true }; },
    pty: { spawn(...args) { calls.push(args); throw new Error("started"); } },
  });
  page.debugger.attach("1.3");
  await size(660, 430);
  await pause(200);
  fs.writeFileSync(script, "#!/bin/sh\necho changed\n");
  await click();
  assert.match(await evaluate("document.querySelector('#status').textContent"), /fix\.sh changed while this window was open, so nothing ran/);
  assert.deepEqual([requests, calls], [[], []]);
  if (process.env.RATICODE_TEST_SHOT) fs.writeFileSync(process.env.RATICODE_TEST_SHOT, (await page.capturePage()).toPNG());
  console.log("Command checks passed");
  clearTimeout(timeout);
  app.exit(0);
}

main().catch(error => { console.error(error); app.exit(1); });
