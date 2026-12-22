const fs = require("node:fs/promises");
const path = require("node:path");
const { execFile } = require("node:child_process");
const { promisify } = require("node:util");
const { createHash } = require("node:crypto");
const { Worker, isMainThread, parentPort, workerData } = require("node:worker_threads");
const run = promisify(execFile);
const digest = (buffer) => createHash("sha256").update(buffer).digest("hex");
const safeFiles = require("./safe-files.cjs");
const { runGit } = require("./git-status.cjs");
// The earlier brand's variable name still works for existing benchmark setups.
const LEGACY_READ_CONCURRENCY_ENV = `${require("./brand-compat.json").brand.toUpperCase()}_SEARCH_READ_CONCURRENCY`;
const FILE_LIMIT = 2 * 1024 * 1024;
const excluded = new Set([".git", "node_modules", ".venv", "venv", "__pycache__", "dist", "build", ".next"]);

function compileRegex(source, flags, field) {
  try { return new RegExp(source, flags); }
  catch (error) { throw new Error(`${field}: ${error.message}`, { cause: error }); }
}

function compileGlobs(value) {
  return value.split(",").map((value) => value.trim().replace(/\\/g, "/").replace(/\/$/, "")).filter(Boolean).map((glob) => {
    const source = glob.split(/(\*\*\/|\*\*|\*|\?)/).map((part) => part === "**/" ? "(?:.*/)?" : part === "**" ? ".*" : part === "*" ? "[^/]*" : part === "?" ? "[^/]" : part.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("");
    return new RegExp(`${glob.includes("/") ? "^" : "(?:^|/)"}${source}(?:/|$)`);
  });
}

// Ignoring case, the search matches "ſ" (long s) for s and the Kelvin sign for k,
// which git's -i doesn't, and git folds letters past ASCII by its own rules. Git then
// looks only for the query's longest stretch of other ASCII characters; the full query
// is matched here.
function gitSearchText(query, matchCase) {
  if (matchCase) return query;
  return query.split(/[\u0080-\uffff]|[ks]/i).reduce((longest, part) => part.length > longest.length ? part : longest, "");
}

// The files git finds the text in, read with Source Control's settings: no filesystem
// monitor, no optional locks and the repository's own commands turned off. Tracked and
// untracked files it doesn't ignore are the same set ls-files lists. No -I: a
// .gitattributes `binary` marks text files git would skip. Null means search every file.
async function filesHoldingText(root, query, matchCase) {
  const text = gitSearchText(query, matchCase);
  if (!text) return null;
  const args = ["-C", root, "grep", "-l", "-z", "--untracked", "--no-textconv", "--no-recurse-submodules", "--no-full-name", "--no-color", "-F", ...(matchCase ? [] : ["-i"]), "-e", text, "--", "."];
  let output;
  try { output = await runGit(args, { timeout: 3000, withStderr: true }); }
  catch (error) {
    // Exit code 1 means no file holds the text.
    if (error.code !== 1) return null;
    output = error;
  }
  // A file git couldn't read is reported here; the full scan counts it as skipped.
  if (output.stderr) return null;
  return new Set(String(output.stdout).split("\0").filter(Boolean));
}

async function scanProject(root, options = {}) {
  const query = options.query;
  if (typeof query !== "string" || !query.length) return { files: [], count: 0, truncated: false };
  if (query.length > 1000 || /[\r\n]/.test(query)) throw new Error("Search must be a single line of at most 1,000 characters.");
  const needle = options.regex ? query : query.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const pattern = compileRegex(options.wholeWord ? `(?<![\\p{L}\\p{N}_])(?:${needle})(?![\\p{L}\\p{N}_])` : needle, options.matchCase ? "gu" : "giu", "Search expression");
  const exclusion = String(options.exclude || "");
  const ignores = options.excludeRegex
    ? (exclusion ? [compileRegex(exclusion, "u", "Files to exclude expression")] : [])
    : compileGlobs(exclusion);
  const includes = compileGlobs(String(options.include || ""));
  const result = { files: [], count: 0, truncated: false, skipped: 0 };
  const replacing = typeof options.replacement === "string";
  // The text one match becomes, worked out by the same native replace that
  // writes the file: a sticky copy of the pattern replaces only the match at
  // its index, so $1, $& and lookarounds see the whole line.
  const single = new RegExp(pattern.source, `${pattern.flags.replace("g", "")}y`);
  function replacementFor(line, match) {
    if (!options.regex) return options.replacement;
    single.lastIndex = match.index;
    const replaced = line.replace(single, options.replacement);
    return replaced.slice(match.index, replaced.length - (line.length - match.index - match[0].length));
  }
  // For a replace, the matches each file lists by line and column; a file without a
  // list has every match replaced.
  const selections = new Map();
  if (replacing && options.includeContent && Array.isArray(options.files)) {
    for (const file of options.files) if (Array.isArray(file.matches)) selections.set(file.path, new Set(file.matches.map(({ lineNumber, column }) => `${lineNumber}:${column}`)));
  }
  const deadline = Date.now() + 10000;
  let candidates;
  // Files git found the text in, or null to read every candidate.
  let listed = null;
  try {
    const { stdout } = await run("git", ["-c", "core.fsmonitor=false", "-C", root, "ls-files", "--cached", "--others", "--exclude-standard", "-z", "--", "."], { timeout: 3000, maxBuffer: 8 * 1024 * 1024 });
    candidates = [...new Set(stdout.split("\0").filter(Boolean))].sort();
    if (!options.regex && options.gitPrefilter !== false) listed = await filesHoldingText(root, query, Boolean(options.matchCase));
  } catch {
    candidates = [];
    async function walk(directory) {
      for (const entry of await fs.readdir(directory, { withFileTypes: true })) {
        if (Date.now() > deadline || candidates.length >= 20000) { result.truncated = true; return; }
        if (entry.name === ".git" || (!includes.length && excluded.has(entry.name)) || entry.isSymbolicLink()) continue;
        const target = path.join(directory, entry.name);
        if (entry.isDirectory()) await walk(target);
        else if (entry.isFile()) candidates.push(path.relative(root, target));
      }
    }
    await walk(root);
    candidates.sort();
  }
  // Opt in for native filesystem benchmarks; default remains serial until measured.
  const requestedConcurrency = Number(options.readConcurrency ?? process.env.RATICODE_SEARCH_READ_CONCURRENCY ?? process.env[LEGACY_READ_CONCURRENCY_ENV] ?? 1);
  const concurrency = Number.isInteger(requestedConcurrency) ? Math.max(1, Math.min(4, requestedConcurrency)) : 1;
  async function loadCandidate(relativePath) {
    if (Date.now() > deadline) return {};
    if (relativePath.split(/[\\/]/).some((part) => part === ".git" || (!includes.length && excluded.has(part)))) return {};
    if (includes.length && !includes.some((pattern) => pattern.test(relativePath.replace(/\\/g, "/")))) return {};
    if (ignores.some((pattern) => pattern.test(relativePath.replace(/\\/g, "/")))) return {};
    const target = path.resolve(root, relativePath);
    const relative = path.relative(root, target);
    if (relative.startsWith(`..${path.sep}`) || relative === ".." || path.isAbsolute(relative)) return {};
    try {
      // Do not follow symlinks, including links in parent directories.
      if (await fs.realpath(target) !== target) return {};
      if (listed && !listed.has(relativePath)) {
        // Git read it and found no match. What the read below would skip is still counted.
        const entry = await fs.lstat(target);
        return !entry.isFile() || entry.size > FILE_LIMIT ? { skipped: true } : {};
      }
      const buffer = await safeFiles.readFile(target, { maxBytes: FILE_LIMIT });
      if (buffer.includes(0) || !Buffer.from(buffer.toString("utf8")).equals(buffer)) return {};
      if (buffer.length > FILE_LIMIT) return { skipped: true };
      return { buffer, target };
    } catch { return { skipped: true }; }
  }
  async function* readCandidates() {
    for (let offset = 0; offset < Math.min(candidates.length, 20000); offset += concurrency) {
      if (Date.now() > deadline) return;
      const batch = candidates.slice(offset, Math.min(offset + concurrency, 20000));
      const loaded = await Promise.all(batch.map(loadCandidate));
      for (let index = 0; index < batch.length; index++) yield { ...loaded[index], relativePath: batch[index] };
    }
  }
  let visited = 0;
  for await (const { relativePath, buffer, target, skipped } of readCandidates()) {
    if (result.count >= 1000 || Date.now() > deadline) { result.truncated = true; break; }
    visited++;
    if (skipped) result.skipped++;
    if (!buffer) continue;
    try {
      const matches = [];
      const selected = selections.get(target);
      // Line index to the selected matches on it: where each starts, how long it is
      // and what it becomes.
      const chosen = new Map();
      const lines = buffer.toString("utf8").split(/\r?\n/);
      for (let index = 0; index < lines.length; index++) {
        pattern.lastIndex = 0;
        for (const match of lines[index].matchAll(pattern)) {
          if (result.count >= 1000) { result.truncated = true; break; }
          const start = Math.max(0, match.index - 12);
          const entry = { lineNumber: index + 1, column: match.index + 1, text: lines[index].slice(start, match.index + match[0].length + 120), offset: match.index - start, length: match[0].length };
          if (replacing) entry.replacement = replacementFor(lines[index], match);
          if (selected?.has(`${entry.lineNumber}:${entry.column}`)) {
            if (!chosen.has(index)) chosen.set(index, []);
            chosen.get(index).push({ start: match.index, length: match[0].length, text: entry.replacement });
          }
          matches.push(entry);
          result.count++;
        }
        if (result.count >= 1000) { result.truncated = true; break; }
      }
      if (matches.length) {
        const file = { path: target, relativePath, matches, hash: digest(buffer) };
        if (replacing && options.includeContent) {
          file.previous = buffer.toString("utf8");
          if (selected) {
            const found = [...chosen.values()].reduce((total, list) => total + list.length, 0);
            // A listed match the scan didn't find means the file changed.
            file.unmatched = found < selected.size;
            file.replaced = found;
            // Right to left on each line, so the earlier matches' columns still hold.
            file.content = file.previous.split(/(\r?\n)/).map((line, index) => index % 2 ? line : (chosen.get(index / 2) || []).reduceRight((text, { start, length, text: replaced }) => text.slice(0, start) + replaced + text.slice(start + length), line)).join("");
          } else {
            file.replaced = matches.length;
            file.content = file.previous.split(/(\r?\n)/).map((line, index) => index % 2 ? line : line.replace(pattern, options.regex ? options.replacement : () => options.replacement)).join("");
          }
        }
        result.files.push(file);
      }
    } catch { result.skipped++; }
  }
  if (visited < candidates.length) result.truncated = true;
  return result;
}
// File names for quick open: what git tracks plus untracked files it doesn't
// ignore, or a capped walk outside git. Names only; nothing is read.
const LIST_LIMIT = 20000;
async function listProjectFiles(root) {
  let candidates;
  let truncated = false;
  try {
    const { stdout } = await run("git", ["-c", "core.fsmonitor=false", "-C", root, "ls-files", "--cached", "--others", "--exclude-standard", "-z", "--", "."], { timeout: 4000, maxBuffer: 16 * 1024 * 1024 });
    candidates = [...new Set(stdout.split("\0").filter(Boolean))];
  } catch {
    candidates = [];
    const deadline = Date.now() + 3000;
    async function walk(directory) {
      let entries;
      try { entries = await fs.readdir(directory, { withFileTypes: true }); } catch { return; }
      for (const entry of entries) {
        if (Date.now() > deadline || candidates.length >= LIST_LIMIT) { truncated = true; return; }
        if (excluded.has(entry.name) || entry.isSymbolicLink()) continue;
        const target = path.join(directory, entry.name);
        if (entry.isDirectory()) await walk(target);
        else if (entry.isFile()) candidates.push(path.relative(root, target));
      }
    }
    await walk(root);
  }
  const files = candidates
    .map((relativePath) => relativePath.replace(/\\/g, "/"))
    .filter((relativePath) => !relativePath.split("/").some((part) => part === ".git" || excluded.has(part)))
    .sort();
  if (files.length > LIST_LIMIT) truncated = true;
  return {
    files: files.slice(0, LIST_LIMIT).map((relativePath) => ({ path: path.join(root, relativePath), relativePath })),
    truncated,
  };
}
// Regex runs off the Electron main thread so pathological expressions can be stopped.
function startSearchWorker(root, options) {
  let cancel;
  const promise = new Promise((resolve, reject) => {
    const worker = new Worker(__filename, { workerData: { root, options } });
    const timer = setTimeout(() => { void worker.terminate(); reject(new Error("Search timed out. Simplify the expression or exclude more files.")); }, 12000);
    cancel = () => { clearTimeout(timer); void worker.terminate(); resolve({ cancelled: true }); };
    worker.once("message", (message) => { clearTimeout(timer); if (message.error) reject(new Error(message.error)); else resolve(message.result); });
    worker.once("error", (error) => { clearTimeout(timer); reject(error); });
    worker.once("exit", (code) => { clearTimeout(timer); if (code) reject(new Error("Search worker stopped.")); });
  });
  return { promise, cancel };
}
function runSearchWorker(root, options) {
  return startSearchWorker(root, options).promise;
}
// One search per window: a new one stops the worker of the one before it, whose call
// resolves as { cancelled: true }.
const windowSearches = new Map();
// Results carry each match's replacement text, never whole files.
function searchProject(root, options = {}, { windowId } = {}) {
  if (windowId !== undefined) windowSearches.get(windowId)?.cancel();
  const search = startSearchWorker(root, { ...options, includeContent: false });
  if (windowId === undefined) return search.promise;
  windowSearches.set(windowId, search);
  const settled = () => { if (windowSearches.get(windowId) === search) windowSearches.delete(windowId); };
  search.promise.then(settled, settled);
  return search.promise;
}

const UNDO_LIMIT = 20 * 1024 * 1024;
// The latest replace only, in memory: each changed file's earlier text and the
// hash of what the replace wrote. The next replace or a restart drops it.
let lastReplace = null;
function insideRoot(root) {
  return (target) => {
    const relative = path.relative(root, target);
    if (relative === ".." || relative.startsWith(`..${path.sep}`) || path.isAbsolute(relative)) throw new Error("File is outside the project.");
  };
}

const position = (value) => Number.isSafeInteger(value) && value >= 1;
// Each file is { path, hash } with an optional matches: [{ lineNumber, column }] that
// limits the replace to those matches.
function replaceTargets(files) {
  if (!Array.isArray(files) || !files.length) throw new Error("Search again before replacing.");
  return files.map(({ path: filePath, hash, matches }) => {
    if (matches === undefined) return { path: filePath, hash };
    if (!Array.isArray(matches) || !matches.length || !matches.every((match) => position(match?.lineNumber) && position(match?.column))) throw new Error("Search again before replacing.");
    return { path: filePath, hash, matches: matches.map(({ lineNumber, column }) => ({ lineNumber, column })) };
  });
}

async function replaceProject(root, options = {}) {
  if (typeof options.replacement !== "string") throw new Error("Search again before replacing.");
  const targets = replaceTargets(options.files);
  lastReplace = null;
  const result = await runSearchWorker(root, { ...options, files: targets, includeContent: true });
  if (result.truncated) throw new Error("Narrow your search before replacing. Results are incomplete.");
  const files = targets.map((expected) => {
    const file = result.files.find((entry) => entry.path === expected.path);
    if (!file || file.hash !== expected.hash || file.unmatched) throw new Error("Files changed since the search. Refresh the results before replacing.");
    return file;
  });
  let count = 0;
  const changed = [];
  const undo = { root, files: [], bytes: 0 };
  const finish = (extra = {}) => {
    const undoable = undo.files.length > 0 && undo.bytes <= UNDO_LIMIT;
    if (undoable) lastReplace = undo;
    return { count, changed, undoable, ...extra };
  };
  for (const file of files) {
    try {
      if (await fs.realpath(file.path) !== file.path) throw new Error("File path changed.");
      // The search read only valid UTF-8, so this is byte for byte what the hash covers.
      const previous = Buffer.from(file.previous, "utf8");
      const written = Buffer.from(file.content, "utf8");
      await safeFiles.writeFile(file.path, written, { expectedHash: file.hash, digest, maxBytes: FILE_LIMIT, authorize: insideRoot(root) });
      count += file.replaced;
      changed.push(file.path);
      undo.bytes += previous.length + written.length;
      if (undo.bytes <= UNDO_LIMIT) undo.files.push({ path: file.path, relativePath: file.relativePath, previous, hash: digest(written), size: written.length });
    } catch (error) { return finish({ error: `${file.relativePath}: ${error.message}` }); }
  }
  return finish();
}

// Puts back the files the latest replace changed. A file whose text changed
// after the replace is left alone and named.
async function undoReplace(root) {
  const record = lastReplace;
  if (!record || record.root !== root) throw new Error("There is no replace to undo.");
  lastReplace = null;
  const restored = [];
  const skipped = [];
  for (const file of record.files) {
    try {
      if (await fs.realpath(file.path) !== file.path) throw new Error("File path changed.");
      await safeFiles.writeFile(file.path, file.previous, { expectedHash: file.hash, digest, maxBytes: file.size, authorize: insideRoot(root) });
      restored.push(file.path);
    } catch (error) {
      const changed = error.code === "ERR_FILE_CHANGED" || error.code === "ERR_FILE_TOO_LARGE" || error.code === "ENOENT";
      skipped.push({ path: file.path, relativePath: file.relativePath, changed, ...(changed ? {} : { error: error.message }) });
    }
  }
  return { restored, skipped };
}
if (!isMainThread) scanProject(workerData.root, workerData.options).then((result) => parentPort.postMessage({ result }), (error) => parentPort.postMessage({ error: error.message }));
module.exports = { listProjectFiles, searchProject, replaceProject, scanProject, undoReplace };
