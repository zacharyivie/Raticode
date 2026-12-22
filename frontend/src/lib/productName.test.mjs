import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { parse } from "@babel/parser";

// The product is Raticode (GLOSSARY.md); Gofer is an old name that only code may still use.
// Text people read in the app never says Gofer. Identifiers such as goferDesktop, X-Gofer-*
// headers and gofer: IPC channels are code, so they don't count.
const COMPONENTS = new URL("../components/", import.meta.url);

// JSX text is always shown, so any case of the word counts there.
const SHOWN_WORD = /(?<![\w-])gofer(?![\w-])/i;
// A quoted string may be a key, header or channel name, so only the capitalized word as a
// whole word counts: "Gofer folder" does, "X-Gofer-Token", "gofer:open" and "gofer.ui" don't.
const QUOTED_WORD = /(?<![\w.:-])Gofer(?![\w.:-])/;

function goferTextIn(source, file = "component.jsx") {
  const found = [];
  const program = parse(source, { sourceType: "module", plugins: ["jsx"], errorRecovery: true }).program;
  const visit = (node) => {
    if (!node || typeof node.type !== "string") return;
    const report = (text) => found.push(`${file}:${node.loc.start.line}: ${JSON.stringify(text.trim())}`);
    if (node.type === "JSXText" && SHOWN_WORD.test(node.value)) report(node.value);
    if (node.type === "StringLiteral" && QUOTED_WORD.test(node.value)) report(node.value);
    if (node.type === "TemplateElement" && QUOTED_WORD.test(node.value.cooked ?? node.value.raw)) report(node.value.raw);
    for (const [key, value] of Object.entries(node)) {
      if (key === "loc" || key === "leadingComments" || key === "trailingComments" || key === "innerComments") continue;
      if (Array.isArray(value)) value.forEach(visit);
      else if (value && typeof value === "object") visit(value);
    }
  };
  visit(program);
  return found;
}

function componentFiles(directory) {
  return fs.readdirSync(directory, { withFileTypes: true }).flatMap((entry) => {
    const full = path.join(directory, entry.name);
    if (entry.isDirectory()) return componentFiles(full);
    return entry.name.endsWith(".jsx") ? [full] : [];
  });
}

test("the name check finds Gofer in shown text and labels but not in code names", () => {
  // The path picker's old button label, built from parts so a search of the source for it
  // finds nothing.
  const oldLabel = ["Gofer", "data"].join(" ");
  const fixture = `
    export function Picker({ load }) {
      const headers = { "X-Gofer-Token": "t" };
      window.goferDesktop.invoke("gofer:open-data", "gofer.ui.rems");
      return (
        <div title="Open the Gofer folder" aria-label={\`Gofer \${load}\`}>
          <button onClick={() => load(window.goferDesktop.getDataDir())}>${oldLabel}</button>
          <span>{"Gofer"}</span>
          <p>Saved by gofer.</p>
        </div>
      );
    }
  `;
  assert.deepEqual(goferTextIn(fixture, "Fixture.jsx"), [
    'Fixture.jsx:6: "Open the Gofer folder"',
    'Fixture.jsx:6: "Gofer"',
    `Fixture.jsx:7: "${oldLabel}"`,
    'Fixture.jsx:8: "Gofer"',
    'Fixture.jsx:9: "Saved by gofer."',
  ]);
  assert.deepEqual(goferTextIn(`export const A = () => <button>Data folder</button>;`), []);
});

test("no component shows the old Gofer name", () => {
  const root = fileURLToPath(COMPONENTS);
  const files = componentFiles(root);
  assert.ok(files.length > 50, `expected the app's components under ${root}`);
  const found = files.flatMap((file) => goferTextIn(fs.readFileSync(file, "utf8"), path.relative(root, file)));
  assert.deepEqual(found, [], "Say Raticode, or a plain description, where these say Gofer");
});
