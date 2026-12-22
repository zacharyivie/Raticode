// Held controls go through the same refusals as a plain key or click: every key combination
// they could have down is checked on its own, and each key or button is checked against a
// fresh window list right before it goes down. Fake drivers only: nothing reaches a display.
const test = require("node:test");
const assert = require("node:assert/strict");
const { createComputerControl } = require("../computer-control.cjs");

const OWNER = "a".repeat(32);
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const windowAt = (list, x, y) => [...list].reverse().find((w) => x >= w.x && y >= w.y && x < w.x + w.width && y < w.y + w.height);

function fakeDriver(list, { capture } = {}) {
  const devices = { own: 0, closed: false, stop() {} };
  const input = [];
  const driver = {
    kind: "x11", point: { x: 160, y: 100 }, list, input,
    async windows() { return driver.list; },
    async screen() { return { width: 1280, height: 720 }; },
    async capture(rect = { width: 1280, height: 720 }) {
      return capture ? capture(rect) : { width: rect.width, height: rect.height, data: Buffer.alloc(rect.width * rect.height * 4, 0x80) };
    },
    async pointer() { return driver.point; },
    async move(x, y) { driver.point = { x, y }; },
    async moveBy(dx, dy, live) {
      if (live && !live()) return false;
      devices.own += 1;
      driver.point = { x: driver.point.x + dx, y: driver.point.y + dy };
      return true;
    },
    async button(button, down, live) {
      if (down && live && !live()) return false;
      devices.own += 1;
      const under = windowAt(driver.list, driver.point.x, driver.point.y);
      input.push({ button, down, window: under ? under.title : "desktop", at: Date.now() });
      return true;
    },
    async press(key, down, live) {
      if (down && live && !live()) return false;
      devices.own += 1;
      input.push({ key, down, at: Date.now() });
      return true;
    },
    async keys() { devices.own += 1; return true; },
    async type(text) { return text.length; },
    async allKeysUp() { return true; },
    async watchInput() { return devices; },
    clipboard: 0x500001,
    async clipboardOwner() { return driver.clipboard; },
  };
  return driver;
}

function control(driver, { auto = true, ownPid = 0 } = {}) {
  const asked = [];
  let made;
  const overlay = {
    state(view) {
      for (const item of view.approvals || []) {
        if (asked.some((seen) => seen.id === item.id)) continue;
        asked.push(item);
        queueMicrotask(() => made.answer(item.id, "allow"));
      }
    },
    mark() {},
    async hideMarks() {},
  };
  made = createComputerControl({
    driver, overlay, ownPid,
    encode: async () => ({ data: "eA==", mimeType: "image/jpeg" }),
    programNames: () => [], permissions: () => ({ auto, seen: true }), log: { write() {} },
  });
  return { control: made, asked };
}

const held = (made, fields) => made.handle({ action: "act", agent: OWNER, label: "Rem", screenshot: false,
  actions: [{ type: "held_controls", seconds: 1, returnAfter: 0.6, ...fields }] });

// Which key combinations were really down together at some moment.
function chords(input) {
  const down = new Set();
  const seen = new Set();
  for (const event of input) {
    if (event.key === undefined) continue;
    if (event.down) {
      down.add(event.key);
      seen.add([...down].sort().join("+"));
    } else down.delete(event.key);
  }
  return [...seen];
}

const FIREFOX = { id: 2, app: "firefox", appInstance: "Navigator", title: "A page", x: 0, y: 0, width: 320, height: 200, focused: true };
const DIALOG = { id: 5, app: "gedit", appInstance: "gedit", title: "Open File", dialog: true, x: 0, y: 0, width: 320, height: 200, focused: true };
// A watch rule that never fires: its key still counts as one the controls could press.
const dormant = (key) => ({ region: { x: 10, y: 10, width: 20, height: 20 }, when: "changes", by: 1, then: "continue", do: [{ type: "key", keys: key }] });

test("an extra key never hides a key combination the plain key path refuses or asks about", async () => {
  const cases = [
    { window: FIREFOX, auto: true, fields: { hold: ["ctrl", "shift"], pulse: [{ keys: "i", every: 0.3 }] }, refused: "ctrl+i+shift", says: /developer tools/ },
    { window: FIREFOX, auto: true, fields: { hold: ["ctrl"], pulse: [{ keys: "u", every: 0.3 }] }, refused: "ctrl+u", says: /developer tools/ },
    { window: FIREFOX, auto: false, fields: { hold: ["ctrl"], pulse: [{ keys: "v", every: 0.3 }] }, refused: "ctrl+v", says: /pastes/ },
    { window: FIREFOX, auto: false, fields: { hold: ["ctrl"], pulse: [{ keys: "m", every: 0.3 }] }, refused: "ctrl+m", says: /Enter/ },
    { window: DIALOG, auto: true, fields: { hold: ["ctrl"], pulse: [{ keys: "h", every: 0.3 }] }, refused: "ctrl+h", says: /Save or Open dialog/ },
  ];
  for (const { window, auto, fields, refused, says } of cases) {
    const driver = fakeDriver([window]);
    const { control: made, asked } = control(driver, { auto });
    const result = await held(made, { ...fields, watch: [dormant("x")] });
    await sleep(80);
    made.stop();
    await sleep(30);
    assert.equal(result.result.done, 0, refused);
    assert.match(result.result.stopped, says, refused);
    assert.ok(!chords(driver.input).includes(refused), `${refused} went down`);
    // Refused before the gate: no paste or Enter question was raised for input that can't go out.
    assert.deepEqual(asked.filter((item) => !/^Let Rem use/.test(item.text)).map((item) => item.text), [], refused);
  }
});

test("a key held controls press never goes down after focus moved to a refused app", async () => {
  const GAME = { id: 7, app: "ArenaGame", appInstance: "arena", title: "Arena", x: 0, y: 0, width: 320, height: 200, focused: true };
  const TERMINAL = { id: 9, app: "Konsole", appInstance: "konsole", title: "~", x: 0, y: 0, width: 320, height: 200, focused: true };
  for (let trial = 0; trial < 5; trial += 1) {
    const driver = fakeDriver([GAME], {
      capture: (rect) => ({ width: rect.width, height: rect.height, data: Buffer.alloc(rect.width * rect.height * 4, (Date.now() / 5) & 0xff) }),
    });
    const { control: made } = control(driver);
    await held(made, { hold: ["w"], pulse: [{ keys: "j", every: 0.1, holdSeconds: 0.03 }], seconds: 3, returnAfter: 0 });
    await sleep(200 + trial * 13);
    // Everything the driver gets after this line came after focus moved.
    driver.list = [{ ...GAME, focused: false }, TERMINAL];
    const switched = driver.input.length;
    await sleep(400);
    made.stop();
    await sleep(20);
    const late = driver.input.slice(switched).filter((event) => event.down);
    assert.deepEqual(late, [], `trial ${trial}: a key went down in the terminal`);
  }
});

test("a click held controls aim with a look never lands on Raticode's own window", async () => {
  const NOTES = { id: 7, app: "Notes", appInstance: "notes", title: "Notes", x: 0, y: 0, width: 320, height: 200, focused: true };
  const RATICODE = { id: 3, app: "electron", appInstance: "raticode", title: "Raticode", pid: 4242, x: 330, y: 0, width: 400, height: 200 };
  let presses = 0;
  for (let trial = 0; trial < 6; trial += 1) {
    let frame = 0;
    const changeAt = 2 + trial;
    const driver = fakeDriver([NOTES, RATICODE], {
      capture: (rect) => {
        frame += 1;
        return { width: rect.width, height: rect.height, data: Buffer.alloc(rect.width * rect.height * 4, frame >= changeAt ? 0xf0 : 0x10) };
      },
    });
    const { control: made } = control(driver, { ownPid: 4242 });
    await held(made, {
      seconds: 1, returnAfter: 0.8, intent: "Keep the bar up",
      watch: [{ region: { x: 10, y: 10, width: 40, height: 40 }, when: "changes", by: 0.5, then: "continue",
        do: [{ type: "look", dx: 250, dy: 0, seconds: 0.04 }, { type: "button", button: "left", seconds: 0.02 }, { type: "look", dx: -250, dy: 0, seconds: 0.04 }] }],
    });
    await sleep(200);
    made.stop();
    await sleep(50);
    presses += driver.input.filter((event) => event.down && event.button !== undefined && event.window === "Raticode").length;
  }
  assert.equal(presses, 0);
});
