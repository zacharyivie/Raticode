// Same controller as the hidden host, with a simulated clock, screen and input.
const assert = require("node:assert/strict");
const { createComputerTimings } = require("../../../benchmarks/computer-timings.cjs");

async function run() {
  let now = 0;
  const timings = createComputerTimings(() => now);
  const control = timings.createControl({
    driver: {
      kind: "x11",
      screen: () => ({ width: 64, height: 48 }),
      windows: () => [{ id: 1, title: "private-title", app: "Notes", focused: true, x: 0, y: 0, width: 64, height: 48 }],
      pointer: () => ({ x: 2, y: 2 }),
      capture() {
        now += 5;
        return { width: 64, height: 48, data: Buffer.alloc(64 * 48 * 4) };
      },
      type(text) { now += 5; return text.length; },
    },
    encode: () => ({ data: Buffer.from("private-image").toString("base64"), mimeType: "image/jpeg" }),
    overlay: {
      state(view) {
        const approval = view.approvals?.[0];
        if (approval) queueMicrotask(() => {
          now += 125;
          control.answer(approval.id, "allow");
        });
      },
      hideMarks() {},
    },
    setWatch() {},
    clearWatch() {},
  });
  const call = (request) => control.handle({ agent: "private-owner", ...request });
  await call({ action: "observe" });
  now += 10;
  await call({ action: "observe", imageOnChange: true });
  now += 7;
  await call({ action: "act", screenshot: false, actions: [{ type: "type", text: "private-text", intent: "fill in" }] });
  now += 4;
  await assert.rejects(call({ action: "private-token" }), /Unknown computer action/);
  console.log(JSON.stringify(timings.snapshot()));
}

run();
