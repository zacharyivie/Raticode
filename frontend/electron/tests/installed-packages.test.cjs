// The check `npm run dev` runs before Vite (dev/installed-packages.cjs), and that every
// package the frontend's code and tests import is declared in package.json and
// package-lock.json, rather than reached only because another package brings it in.
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const { builtinModules } = require("node:module");
const os = require("node:os");
const path = require("node:path");
const { parse } = require("@babel/parser");
const { message, stalePackages } = require("../../dev/installed-packages.cjs");

const FRONTEND = path.join(__dirname, "..", "..");

function writeJson(file, value) {
  fs.mkdirSync(path.dirname(file), { recursive: true });
  fs.writeFileSync(file, JSON.stringify(value));
}

// A frontend folder with this lockfile's packages and these installed versions.
function fixture(t, packages, installed) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "installed-packages-"));
  t.after(() => fs.rmSync(dir, { recursive: true, force: true }));
  writeJson(path.join(dir, "package-lock.json"), { lockfileVersion: 3, packages: { "": { name: "app" }, ...packages } });
  for (const [name, version] of Object.entries(installed)) {
    writeJson(path.join(dir, "node_modules", name, "package.json"), { name, version });
  }
  return dir;
}

test("a package added to the lockfile after the last install is reported, with npm ci as the fix", (t) => {
  // The terminal's find bar added @xterm/addon-search; an install from before it lacks it.
  const dir = fixture(
    t,
    {
      "node_modules/@xterm/addon-fit": { version: "0.11.0" },
      "node_modules/@xterm/addon-search": { version: "0.16.0" },
    },
    { "@xterm/addon-fit": "0.11.0" },
  );
  const stale = stalePackages(dir);
  assert.deepEqual(stale, [{ name: "@xterm/addon-search", wanted: "0.16.0", installed: null }]);
  const text = message(stale, dir);
  assert.match(text, /@xterm\/addon-search@0\.16\.0 is not installed/);
  assert.match(text, new RegExp(`Run npm ci --include=dev in ${dir.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}, then start again\\.`));
});

test("an installed package at another version than the lockfile's is reported", (t) => {
  const dir = fixture(t, { "node_modules/electron": { version: "45.5.0", dev: true } }, { electron: "45.4.1" });
  assert.deepEqual(stalePackages(dir), [{ name: "electron", wanted: "45.5.0", installed: "45.4.1" }]);
  assert.match(message(stalePackages(dir), dir), /electron is 45\.4\.1, package-lock\.json wants 45\.5\.0/);
});

test("a matching install passes, and absent optional, peer-only and nested packages are not reported", (t) => {
  const dir = fixture(
    t,
    {
      "node_modules/react": { version: "19.2.0" },
      "node_modules/@esbuild/darwin-arm64": { version: "0.25.0", optional: true },
      "node_modules/@types/react": { version: "19.2.18", peer: true },
      "node_modules/react/node_modules/scheduler": { version: "0.27.0" },
      "node_modules/local-thing": { resolved: "../local-thing", link: true },
    },
    { react: "19.2.0" },
  );
  assert.deepEqual(stalePackages(dir), []);
});

test("a peer-only package that is installed at another version is still reported", (t) => {
  const dir = fixture(t, { "node_modules/csstype": { version: "3.2.3", peer: true } }, { csstype: "3.1.0" });
  assert.deepEqual(stalePackages(dir), [{ name: "csstype", wanted: "3.2.3", installed: "3.1.0" }]);
});

test("npm run dev, which npm run electron:dev starts, checks the install before Vite", () => {
  const scripts = JSON.parse(fs.readFileSync(path.join(FRONTEND, "package.json"), "utf8")).scripts;
  assert.equal(scripts.dev, "node dev/installed-packages.cjs && vite");
  assert.match(scripts["electron:dev"], /"npm run dev -- /);
});

function sourceFiles(dir) {
  return fs.readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
    const file = path.join(dir, entry.name);
    if (entry.isDirectory()) return sourceFiles(file);
    return /\.(?:[cm]?js|jsx)$/.test(entry.name) ? [file] : [];
  });
}

// "@xterm/xterm/css/xterm.css" -> "@xterm/xterm"; "react-dom/client" -> "react-dom".
function packageName(specifier) {
  const parts = specifier.split("/");
  return specifier.startsWith("@") ? parts.slice(0, 2).join("/") : parts[0];
}

function importedPackages(file) {
  const source = fs.readFileSync(file, "utf8");
  const ast = parse(source, { sourceType: "unambiguous", plugins: ["jsx"], errorRecovery: true });
  const specifiers = [];
  const visit = (node) => {
    if (!node || typeof node.type !== "string") return;
    if ((node.type === "ImportDeclaration" || node.type === "ExportAllDeclaration" || node.type === "ExportNamedDeclaration") && node.source) {
      specifiers.push(node.source.value);
    } else if (node.type === "ImportExpression" && node.source?.type === "StringLiteral") {
      specifiers.push(node.source.value);
    } else if (node.type === "CallExpression" && node.callee.type === "Identifier" && node.callee.name === "require" && node.arguments[0]?.type === "StringLiteral") {
      specifiers.push(node.arguments[0].value);
    }
    for (const value of Object.values(node)) {
      if (Array.isArray(value)) value.forEach(visit);
      else if (value && typeof value === "object" && value !== node.loc) visit(value);
    }
  };
  visit(ast.program);
  return specifiers
    .filter((specifier) => !/^(?:\.|\/|node:|virtual:)/.test(specifier) && !builtinModules.includes(specifier.split("/")[0]))
    .map((specifier) => packageName(specifier.split("?")[0]));
}

// Imports that are deliberately not declared. lodash comes in through the vendored
// lodash.isequal, and updater-compatibility.test.cjs checks that shim against it. The media
// bar tests use esbuild when it is installed and skip when it isn't.
const UNDECLARED = new Set(["lodash", "esbuild"]);

test("every package the frontend's code and tests import is declared in package.json and package-lock.json", () => {
  const manifest = JSON.parse(fs.readFileSync(path.join(FRONTEND, "package.json"), "utf8"));
  const lock = JSON.parse(fs.readFileSync(path.join(FRONTEND, "package-lock.json"), "utf8"));
  const declared = { ...manifest.dependencies, ...manifest.devDependencies };
  const locked = { ...lock.packages[""].dependencies, ...lock.packages[""].devDependencies };
  const problems = [];
  const seen = new Set();
  const files = [
    ...["src", "electron", "browser-tests", "dev"].flatMap((dir) => sourceFiles(path.join(FRONTEND, dir))),
    ...["vite.config.js", "eslint.config.js", "postcss.config.js", "tailwind.config.js"].map((name) => path.join(FRONTEND, name)),
  ];
  for (const file of files) {
    for (const name of importedPackages(file)) {
      seen.add(name);
      if (UNDECLARED.has(name)) continue;
      const where = path.relative(FRONTEND, file);
      if (!declared[name]) problems.push(`${where} imports ${name}, which package.json doesn't declare`);
      else if (locked[name] !== declared[name] || !lock.packages[`node_modules/${name}`]) {
        problems.push(`${where} imports ${name}, which package-lock.json doesn't match: run npm install in frontend/`);
      }
    }
  }
  assert.deepEqual(problems, []);
  // The walk really found the studio's imports, including the terminal's search addon.
  for (const name of ["react", "@xterm/xterm", "@xterm/addon-search", "monaco-editor"]) assert.ok(seen.has(name), name);
});
