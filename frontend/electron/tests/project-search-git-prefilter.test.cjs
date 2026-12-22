require('./test-tmp.cjs');
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { execFileSync } = require('node:child_process');
const { Worker } = require('node:worker_threads');
const safeFiles = require('../safe-files.cjs');
const { scanProject, searchProject } = require('../project-search.cjs');

function makeRepository(t, prefix) {
  const root = fs.realpathSync(fs.mkdtempSync(path.join(os.tmpdir(), prefix)));
  t.after(() => fs.rmSync(root, { recursive: true, force: true }));
  const write = (relative, content) => {
    fs.mkdirSync(path.dirname(path.join(root, relative)), { recursive: true });
    fs.writeFileSync(path.join(root, relative), content);
  };
  const git = (...args) => execFileSync('git', ['-C', root, '-c', 'user.name=t', '-c', 'user.email=t@example.com', ...args], { stdio: 'ignore' });
  git('init', '-q');
  return { root, write, git };
}

// Runs the search with git's list and with every file read, and returns both results
// and the files each one read.
async function bothScans(t, root, options) {
  const reads = [];
  const readFile = safeFiles.readFile;
  const mock = t.mock.method(safeFiles, 'readFile', async (target, ...rest) => {
    reads.push(path.relative(root, target).replace(/\\/g, '/'));
    return readFile(target, ...rest);
  });
  try {
    const prefiltered = await scanProject(root, options);
    const prefilteredReads = reads.splice(0).sort();
    const full = await scanProject(root, { ...options, gitPrefilter: false });
    return { prefiltered, full, prefilteredReads, fullReads: reads.splice(0).sort() };
  } finally { mock.mock.restore(); }
}

test('a search in a 2,000-file repository reads only the files git lists and finds the same matches', async (t) => {
  const { root, write, git } = makeRepository(t, 'raticode-search-prefilter-');
  for (let index = 0; index < 2000; index++) write(`src/${String(index).padStart(4, '0')}.js`, `export const value${index} = ${index};\n`);
  write('src/1234.js', 'export const value1234 = 1234;\nconst marker = "needleInHaystack";\n');
  git('add', '-A');
  git('commit', '-qm', 'init');

  for (const options of [{ query: 'needleInHaystack', matchCase: true }, { query: 'NEEDLEINHAYSTACK', wholeWord: true, replacement: 'pin' }]) {
    const { prefiltered, full, prefilteredReads, fullReads } = await bothScans(t, root, options);
    assert.deepEqual(prefiltered, full, JSON.stringify(options));
    assert.equal(prefiltered.count, 1);
    assert.equal(prefiltered.files[0].relativePath, 'src/1234.js');
    assert.equal(prefiltered.files[0].matches[0].lineNumber, 2);
    assert.deepEqual(prefilteredReads, ['src/1234.js']);
    assert.equal(fullReads.length, 2000);
  }
});

test('a case-insensitive search finds long s, the Kelvin sign, untracked files and binary-marked text as the full scan does', async (t) => {
  const { root, write, git } = makeRepository(t, 'raticode-search-prefilter-case-');
  write('.gitignore', 'ignored.txt\n');
  write('.gitattributes', '*.dat binary\n');
  write('plain.js', 'const [a, b] = useState(0);\n');
  write('long-s.js', 'const [a, b] = uſeState(0);\n');
  write('upper.js', 'USESTATE\n');
  write('kelvin.txt', 'The Key is here\nkey and KEY\n');
  write('marked.dat', 'useState in a file marked binary\n');
  write('other.js', 'nothing to see\n');
  git('add', '-A');
  git('commit', '-qm', 'init');
  write('untracked.js', 'useState(untracked)\n');
  write('ignored.txt', 'useState and key, ignored\n');

  for (const options of [{ query: 'usestate' }, { query: 'key' }, { query: 'useState', wholeWord: true, replacement: 'useSignal' }, { query: 'ſ' }]) {
    const { prefiltered, full } = await bothScans(t, root, options);
    assert.deepEqual(prefiltered, full, JSON.stringify(options));
  }
  const { prefiltered: state, prefilteredReads } = await bothScans(t, root, { query: 'usestate' });
  assert.deepEqual(state.files.map((file) => file.relativePath), ['long-s.js', 'marked.dat', 'plain.js', 'untracked.js', 'upper.js']);
  // "usestate" has an s, so git looks for "tate" and the reads stay limited to files holding it.
  assert.equal(prefilteredReads.includes('other.js'), false);
  const { prefiltered: key } = await bothScans(t, root, { query: 'key' });
  assert.deepEqual(key.files.map((file) => [file.relativePath, file.matches.length]), [['kelvin.txt', 3]]);
});

test('a regular expression search and a failing git read every file', async (t) => {
  const { root, write, git } = makeRepository(t, 'raticode-search-prefilter-fallback-');
  write('a.txt', 'alpha 42\n');
  write('b.txt', 'beta\n');
  git('add', '-A');
  git('commit', '-qm', 'init');

  const regex = await bothScans(t, root, { query: 'a\\s\\d+', regex: true });
  assert.deepEqual(regex.prefiltered, regex.full);
  assert.equal(regex.prefiltered.count, 1);
  assert.deepEqual(regex.prefilteredReads, ['a.txt', 'b.txt']);

  // ls-files still works, but git grep stops on this setting.
  git('config', 'grep.threads', 'not-a-number');
  const broken = await bothScans(t, root, { query: 'alpha' });
  assert.deepEqual(broken.prefiltered, broken.full);
  assert.equal(broken.prefiltered.count, 1);
  assert.deepEqual(broken.prefilteredReads, ['a.txt', 'b.txt']);
});

test('files the search skips are counted the same with git listing the files', { skip: process.platform === 'win32' }, async (t) => {
  const { root, write, git } = makeRepository(t, 'raticode-search-prefilter-skipped-');
  write('small.txt', 'needle\n');
  write('large.txt', 'x'.repeat(2 * 1024 * 1024 + 10));
  write('gone.txt', 'deleted after commit\n');
  git('add', '-A');
  git('commit', '-qm', 'init');
  fs.rmSync(path.join(root, 'gone.txt'));
  const large = await bothScans(t, root, { query: 'needle' });
  assert.deepEqual(large.prefiltered, large.full);
  assert.equal(large.prefiltered.skipped, 2);
  assert.deepEqual(large.prefilteredReads, ['small.txt']);

  if (typeof process.getuid === 'function' && process.getuid() === 0) return;
  write('locked.txt', 'cannot be read\n');
  fs.chmodSync(path.join(root, 'locked.txt'), 0o000);
  const locked = await bothScans(t, root, { query: 'needle' });
  assert.deepEqual(locked.prefiltered, locked.full);
  assert.equal(locked.prefiltered.skipped, 3);
});

test('a new search from a window stops the one before it', async (t) => {
  const { root, write } = makeRepository(t, 'raticode-search-window-');
  write('a.txt', 'hello\n');
  const terminate = t.mock.method(Worker.prototype, 'terminate');
  const order = [];
  const first = searchProject(root, { query: 'hello' }, { windowId: 7 }).then((result) => { order.push('first'); return result; });
  const second = searchProject(root, { query: 'hello' }, { windowId: 7 }).then((result) => { order.push('second'); return result; });
  // Another window's search runs on.
  const other = searchProject(root, { query: 'hello' }, { windowId: 8 });
  assert.deepEqual(await first, { cancelled: true });
  assert.equal(terminate.mock.callCount(), 1);
  const result = await second;
  assert.deepEqual(order, ['first', 'second']);
  assert.equal(result.count, 1);
  assert.equal((await other).count, 1);
  assert.equal(terminate.mock.callCount(), 1);
});
