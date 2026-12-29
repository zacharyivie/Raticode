/* global window */
// The studio's fake desktop bridge plus a project folder and its Git status, sized by
// git-changes.cjs. Every name is made up.
require("../browser-tests/studio-preload-mock.cjs");
const { project } = require("./git-changes-fixture.cjs");

const argument = (name) => process.argv.find((value) => value.startsWith(`--perf-${name}=`))?.split("=")[1];
const fixture = project(Number(argument("changes") || 0));

window.localStorage.setItem("raticode.studioSession.v1", JSON.stringify({ projectRoot: fixture.root, view: "graph", workflowId: "notes" }));
Object.assign(window.goferDesktop.workspace, {
  trustProjectRoot: async () => true,
  listDirectory: async ({ currentPath }) => ({ entries: fixture.list(currentPath) }),
  // A new object every time, as IPC gives the window.
  gitStatus: async () => structuredClone(fixture.status()),
  // Git's own time, so a click is timed to the change the sidebar shows at once.
  gitFileAction: async (root, paths, action) => { await new Promise((resolve) => setTimeout(resolve, 300)); return fixture.stage(paths, action === "stage"); },
});
