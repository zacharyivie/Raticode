require('./test-tmp.cjs');
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { execFileSync } = require('node:child_process');
const projectSearch = require('../project-search.cjs');

function project(t, files) {
  const root = fs.realpathSync(fs.mkdtempSync(path.join(os.tmpdir(), 'raticode-replace-selected-')));
  t.after(() => fs.rmSync(root, { recursive: true, force: true }));
  execFileSync('git', ['init', '-q', root], { stdio: 'pipe' });
  for (const [name, text] of Object.entries(files)) fs.writeFileSync(path.join(root, name), text);
  return root;
}
const read = (root, name) => fs.readFileSync(path.join(root, name), 'utf8');
const listing = (file, ...picked) => ({ path: file.path, hash: file.hash, matches: picked.map(index => ({ lineNumber: file.matches[index].lineNumber, column: file.matches[index].column })) });

test('replaceProject with listed matches replaces only the second of three on a line and Undo restores it', async t => {
  const text = 'a1 a22 a333\r\nkeep a4\r\n';
  const root = project(t, { 'a.txt': text });
  const options = { query: 'a(\\d+)', regex: true, replacement: '<$1>' };
  const found = await projectSearch.searchProject(root, options);
  const [file] = found.files;
  assert.deepEqual(file.matches.slice(0, 3).map(match => [match.lineNumber, match.column]), [[1, 1], [1, 4], [1, 8]]);
  const replaced = await projectSearch.replaceProject(root, { ...options, files: [listing(file, 1)] });
  assert.equal(replaced.count, 1);
  assert.equal(replaced.undoable, true);
  assert.equal(read(root, 'a.txt'), 'a1 <22> a333\r\nkeep a4\r\n');
  assert.deepEqual(await projectSearch.undoReplace(root), { restored: [file.path], skipped: [] });
  assert.equal(read(root, 'a.txt'), text);
});

test('listed matches are replaced right to left and keep lookarounds on the whole line', async t => {
  const root = project(t, { 'a.txt': 'x-a1 x-a22 x-a333\nx-a4\n' });
  const options = { query: '(?<=x-)a(\\d+)', regex: true, replacement: '$&$1$1' };
  const [file] = (await projectSearch.searchProject(root, options)).files;
  const replaced = await projectSearch.replaceProject(root, { ...options, files: [listing(file, 0, 2, 3)] });
  assert.equal(replaced.count, 3);
  assert.equal(read(root, 'a.txt'), 'x-a111 x-a22 x-a333333333\nx-a444\n');
});

test('a literal replace of listed matches leaves $1 as typed and other files whole', async t => {
  const root = project(t, { 'a.txt': 'hello hello hello\n', 'b.txt': 'hello\n' });
  const options = { query: 'hello', replacement: '$1' };
  const found = await projectSearch.searchProject(root, options);
  const [a, b] = found.files;
  const replaced = await projectSearch.replaceProject(root, { ...options, files: [listing(a, 0, 2), { path: b.path, hash: b.hash }] });
  assert.equal(replaced.count, 3);
  assert.equal(read(root, 'a.txt'), '$1 hello $1\n');
  assert.equal(read(root, 'b.txt'), '$1\n');
});

test('a listed match the fresh scan does not find is refused and nothing is written', async t => {
  const root = project(t, { 'a.txt': 'hello hello\n', 'b.txt': 'hello\n' });
  const options = { query: 'hello', replacement: 'bye' };
  const [a, b] = (await projectSearch.searchProject(root, options)).files;
  const missing = { path: a.path, hash: a.hash, matches: [{ lineNumber: 1, column: 1 }, { lineNumber: 1, column: 3 }] };
  await assert.rejects(projectSearch.replaceProject(root, { ...options, files: [{ path: b.path, hash: b.hash }, missing] }), /Files changed since the search/);
  assert.equal(read(root, 'a.txt'), 'hello hello\n');
  assert.equal(read(root, 'b.txt'), 'hello\n');
  await assert.rejects(projectSearch.undoReplace(root), /no replace to undo/);
});

test('a malformed match list is refused before any search', async t => {
  const root = project(t, { 'a.txt': 'hello\n' });
  const [file] = (await projectSearch.searchProject(root, { query: 'hello' })).files;
  for (const matches of [[], 'all', [{ lineNumber: 0, column: 1 }], [{ lineNumber: 1, column: 1.5 }], [null]]) {
    await assert.rejects(projectSearch.replaceProject(root, { query: 'hello', replacement: 'x', files: [{ path: file.path, hash: file.hash, matches }] }), /Search again before replacing/);
  }
  assert.equal(read(root, 'a.txt'), 'hello\n');
});
