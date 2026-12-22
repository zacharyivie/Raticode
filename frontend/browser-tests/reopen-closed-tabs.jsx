import React, { useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import CodeWorkspace from "../src/components/CodeWorkspace.jsx";
import SettingsPopover from "../src/components/SettingsPopover.jsx";
import { insertReopenedPath } from "../src/lib/closedEditorTabs.js";
import { DEFAULT_APP_SETTINGS } from "../src/lib/settings.js";
import "../src/styles/index.css";

// Each file has 80 numbered lines, so a cursor far down needs scrolling.
const text = name => Array.from({ length: 80 }, (_, index) => `// ${name} line ${index + 1}`).join("\n");
const deleted = new Set();
window.goferDesktop = {
  workspace: {
    getPathInfo: async path => ({ exists: !deleted.has(path), isFile: !deleted.has(path) }),
    gitFileBaseline: async () => ({ tracked: false, changed: false }),
  },
  textFiles: { write: async () => ({}), read: async path => deleted.has(path) ? { missing: true, content: null } : { content: text(path.split("/").pop()) } },
};
window.deleteFixtureFile = path => deleted.add(path);
window.monacoEditors = async () => (await import("../src/lib/monaco.js")).loadRattishMonaco().editor.getEditors();

function Fixture() {
  const [paths, setPaths] = useState(["/fixture/alpha.js", "/fixture/beta.js", "/fixture/gamma.js"]);
  const [active, setActive] = useState("/fixture/beta.js");
  const pathsRef = useRef(paths);
  pathsRef.current = paths;
  window.fixtureState = () => ({ paths: pathsRef.current, active });
  function close(targets) {
    setPaths(current => {
      const next = current.filter(path => !targets.includes(path));
      setActive(currentActive => targets.includes(currentActive) ? next[Math.min(current.indexOf(currentActive), next.length - 1)] ?? "" : currentActive);
      return next;
    });
  }
  return <div style={{ display: "flex", height: "100vh" }}>
    <CodeWorkspace active activePath={active} openPaths={paths} workflow={{ projectRoot: "/fixture" }} theme="light" settings={DEFAULT_APP_SETTINGS}
      onActivePathChange={setActive} onOpenPathsChange={setPaths} onClosePaths={close}
      onReopenClosedTab={({ path, index }) => { setPaths(current => insertReopenedPath(current, path, index)); setActive(path); return true; }} />
  </div>;
}

function Keybindings() {
  return <SettingsPopover open initialCategory="keybindings" settings={DEFAULT_APP_SETTINGS} onChange={() => {}} onClose={() => {}} onResetAll={() => {}} />;
}

createRoot(document.getElementById("root")).render(new URLSearchParams(location.search).get("view") === "keybindings" ? <Keybindings /> : <Fixture />);
