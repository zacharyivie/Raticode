require("./test-tmp.cjs");
// The reason Raticode gives when Chrome, Edge or Firefox stops before it is ready.
const test = require("node:test");
const assert = require("node:assert/strict");
const { PassThrough } = require("node:stream");
const { exitBeforeReady, lastProblem, streamDrained } = require("../browser-exit.cjs");

test("the last FATAL line wins, without Chrome's log prefix", () => {
  assert.equal(lastProblem([
    "[1:1:1202/1.1:ERROR:gpu_init.cc:9] GPU process isn't usable.",
    "[1:1:1202/1.2:FATAL:zygote_host_impl_linux.cc:128] No usable sandbox!",
    "[0100/000000.5:ERROR:file_io_posix.cc:145] open /sys/x: No such file or directory (2)",
    "#0 0x55d0c3a1b2c3 (/opt/google/chrome/chrome+0xb1b2c3)",
  ].join("\n")), "No usable sandbox!");
});

test("without a FATAL line, the last ERROR line that isn't from the crash reporter wins", () => {
  assert.equal(lastProblem([
    "[1:1:1202/1.1:ERROR:gpu_init.cc:9] GPU process isn't usable.",
    "[0100/000000.5:ERROR:third_party/crashpad/crashpad/util/linux/ptracer.cc:567] ptrace: Operation not permitted (1)",
    "chrome_crashpad_handler: ERROR: --database is required",
    "Trace/breakpoint trap",
  ].join("\r\n")), "GPU process isn't usable.");
});

test("otherwise the last line, and nothing for no output", () => {
  assert.equal(lastProblem("starting\nerror: lowercase is not a marker\n\n"), "error: lowercase is not a marker");
  assert.equal(lastProblem(""), "");
  assert.equal(lastProblem(undefined), "");
});

test("a long line is cut with an ellipsis", () => {
  const problem = lastProblem(`FATAL ${"x".repeat(900)}`);
  assert.equal(problem.length, 500);
  assert.ok(problem.endsWith("…"));
});

test("the exit names the code or the signal", () => {
  assert.equal(exitBeforeReady("Edge", null, "SIGABRT", "FATAL: gone\n#0 0x1"), "Edge exited before it was ready (SIGABRT). FATAL: gone");
  assert.equal(exitBeforeReady("Firefox", 0, null, ""), "Firefox exited before it was ready (0).");
  assert.equal(exitBeforeReady("Chrome", null, null, ""), "Chrome exited before it was ready (unknown).");
});

test("stderr is read to its end, or given up on after the wait", async () => {
  const ended = new PassThrough();
  setTimeout(() => ended.end(), 20);
  ended.resume();
  await streamDrained(ended, 5000);
  assert.equal(ended.readableEnded, true);
  const started = Date.now();
  await streamDrained(new PassThrough(), 50);
  assert.ok(Date.now() - started >= 40);
  await streamDrained(null);
});
