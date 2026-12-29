# Dependency and release verification

The security refresh upgrades Electron to 45.1.0 (Chromium 156), React Router
to 7.18.3, Vite to 7.3.7 with its React plugin 5.2.0, pydantic-settings to
2.15.0, and setuptools to 84.2.1. The lockfiles also contain patched transitive packages.
React 18 and the studio's existing routes and appearance are unchanged.

The full npm audit includes Electron even though npm classifies it as a development
dependency. `scripts/audit-dependencies.py` audits every registry package version
in `uv.lock`, including other platforms and optional/build dependencies. It does
not resolve away platform-specific packages. The release publishes both audit
JSON documents and lock inventories with its artifacts.

When the lock contains multiple versions of one Python package, the audit splits
them into separate pip-audit invocations and combines their results. Every locked
version must appear in the report, with no skipped entries. Any advisory,
incomplete report, or failed invocation fails validation. Previous audit output
is removed before scanning so a failed scan cannot reuse clean evidence.

An advisory with no fixed release yet can be allowed in `python-audit-exceptions.json`.
Each exception names one advisory (its ID or an alias), one package and one exact
version, with a reason and an expiry date. A relock to another version, an expired
exception or any other advisory still fails, and the published audit JSON keeps the
allowed advisory. An exception stops covering its advisory as soon as pip-audit lists
a fixed version, so the release relocks to the fix; an exception with no reason, or one
listed twice, fails too. The script prints a note when an exception is no longer needed.

## Engine check

Advisory databases list browser engine fixes late or not at all, so
`scripts/audit-dependencies.py` also runs the engine check
(`scripts/engine_releases.py`, which also runs alone). It fails when GeckoView or
Electron misses a security release that shipped more than a day ago, and names
the pinned version and the newer one.

- **GeckoView**: the pin in `mobile/android/gradle/libs.versions.toml` is compared
  with every newer release in Mozilla's GeckoView Maven metadata
  (`https://maven.mozilla.org/maven2/org/mozilla/geckoview/geckoview/maven-metadata.xml`).
  A GeckoView version is `MAJOR.0.BUILDID` with no dot-release number, so a build
  counts as the first Firefox release of its major, at or above its version, dated on
  or after its build day. Mozilla's product details
  (`https://product-details.mozilla.org/1.0/firefox.json`, major and dot releases;
  ESR and beta entries left out) give that date. A build with no such release yet
  hasn't shipped. Every Firefox release carries security fixes, so any shipped
  release counts.
- **Electron**: the version locked in `frontend/package-lock.json` is compared with
  newer stable releases of the same major on the npm registry
  (`https://registry.npmjs.org/electron`), dated by their publish time. For each one
  out for more than a day, the check reads its GitHub release notes
  (`https://api.github.com/repos/electron/electron/releases/tags/vX.Y.Z`). A
  release whose notes name a CVE, say "Backported fixes from upstream" or say
  "Updated Chromium to" fails the check. Electron lists Chromium's security fixes
  that way and never by CVE: 45.6.1 (Chromium's 1 December update), 45.7.0 (84
  upstream backports), 45.8.0 (backports plus Chromium 156.0.8078.149) and 45.8.2
  (Chromium 156.0.8078.159, 17 security fixes) all name no CVE.

Dates are compared as UTC days: a release dated today or yesterday passes, and
one from two days ago fails. A feed that can't be read or parsed, or a pin that
can't be read, fails the check, as a failed pip-audit run does. The comparisons are
pure functions; `tests/unit/test_engine_releases.py` runs them offline against
fixture feeds. The `Validate source` workflow runs the check through
`scripts/audit-dependencies.py` in its audit step.

Release validation requires Ruff, mypy, the complete Python suite, frontend lint,
frontend unit/browser tests, and both advisory checks before packaging. Every
advisory severity fails the gate. There are currently no exceptions. A future
exception must name one advisory and its affected package/version, explain the
unreachable code path, identify an owner, and expire on a date. Do not add a
blanket severity downgrade or `continue-on-error` to the audit steps.

Validation and every platform build check out the stage event's immutable
`github.sha`. Publication accepts a tag at the attested candidate commit or at a
commit with the identical file tree, such as its squash merge into `main`. It
verifies provenance against the candidate commit and rechecks the remote tag
before making the draft public. Desktop packages exclude the
Electron test directory and test modules.

Actions use commit hashes. Dependabot proposes weekly action and dependency
updates for review. Python installation and backend builds use `--locked` with
uv 0.11.21. A manifest change without its updated lock therefore fails the build.

## Packaging deprecations

### 0.4.0 dependency repairs

The full audit failed on the Second Brain dependency closure and on aging locks.
fastembed 0.8.1 capped Pillow below 13, so the lock moves to fastembed 0.9.1 and
Pillow 13.0.0. The `TextEmbedding` constructor and `embed`/`query_embed` calls
Raticode uses are unchanged. pypdf moves to 6.21.3, filelock to 4.2.4, msgpack to
1.2.4, certifi to 2026.10.23 and setuptools to 84.2.1. In the frontend lock,
undici (both copies), Vite 7.3.7, source-map-js, follow-redirects, shell-quote,
fast-uri and joi move to patched releases within their existing ranges. No
advisory exception or severity downgrade was added.

node-abi moves to 4.40.0 so `@electron/rebuild` recognizes Electron 45.1.0 when
electron-builder rebuilds node-pty. Older node-abi releases stop packaging with
"Could not detect abi for version 45.1.0".

The license collector now reviews the Second Brain runtime closure, including
onnxruntime, numpy, tokenizers and huggingface-hub. See
`packaging/licenses/README.md` for the supplied loguru, flatbuffers and tokenizers
notices and the onnxruntime third-party notices.

The toolchain moves from Node.js 22.12.0 to 22.23.4 for the October 21, 2026
Node.js security release (CVE-2026-111497 Brotli out-of-bounds write and the TLS,
DNS and HTTP fixes). `.nvmrc`, both workflow `node-version` pins, `engines` and
`packageManager` agree. Electron 45.1.0 already embeds Node.js 24.22.1, a patched
release, so the shipped runtime needed no change.

eslint-plugin-react-hooks 7 adds React Compiler rules to its recommended set.
The studio does not use the compiler, so `eslint.config.js` keeps the two classic
hook rules from 5.x. ESLint itself stays on 9.x because eslint-plugin-react
7.37.5 declares no ESLint 10 support; do not force it with `--legacy-peer-deps`.

### 0.3.9 dependency repairs

The 0.3.9 lock upgrades urllib3 to 2.8.0 for GHSA-vxq7-64xx-v4gw,
GHSA-gh4c-6fx4-qh6g and GHSA-8988-9cw3-xx77. Its upstream license remains MIT;
the reviewed license inventory records the patched version.

GHSA-vfj7-8cjw-p6xm affects all published braces versions through 3.0.3 and
has no patched release. The CSS build therefore uses Tailwind 4.3.3 with
`@tailwindcss/postcss`, removing braces, micromatch, fast-glob and chokidar from
the lock. No advisory exception or severity downgrade was added. The studio's
palette and compatibility defaults are explicit, and authored styles share the
utility layer to preserve selector precedence. Browser fixtures use the same
PostCSS configuration as the app.

Release browser validation includes the file/media fixture and installs FFmpeg
to generate its test media. The fixture uses a temporary Electron profile so
saved clipboard entries cannot contaminate repeat runs or user settings.

References: [urllib3 streaming advisory](https://github.com/urllib3/urllib3/security/advisories/GHSA-vxq7-64xx-v4gw),
[braces advisory](https://github.com/advisories/GHSA-vfj7-8cjw-p6xm),
[Tailwind migration guide](https://tailwindcss.com/docs/upgrade-guide).

`@electron/asar` 4.3.0 removes the old glob/inflight path from active ASAR packaging;
`@electron/get` 5.1.0 removes global-agent/boolean from the builder download path.
These explicit overrides require the pinned Node 22.23.4 toolchain. Linux unpacked
packaging and native node-pty rebuilds exercise the actual consumer APIs.

The frontend `.npmrc` omits peer-only packages. This excludes the unused Squirrel
packager and its electron-winstaller/temp/rimraf/glob/inflight chain from clean
installs. NSIS remains in app-builder-lib and DMG remains a direct builder
dependency. The omitted peer packages stay resolved in the lockfile; the release
audit uses `npm audit --include=peer` to inspect them as well. Do not use
`--legacy-peer-deps`, which would discard peer constraint checking.

The updater's deprecated standalone lodash.isequal package is replaced by a local
adapter at `frontend/vendor/lodash.isequal`. It delegates to the maintained
`lodash/isEqual` implementation, preserving Lodash semantics for signed zero,
boxed numbers, sparse arrays and metadata objects. The adapter's npm override
references the direct file dependency; `install-links=true` copies it into the
installed tree and desktop archive. No third-party sources are rewritten after
installation. Remove this adapter when a compatible upstream updater stops
requiring the standalone package.

Clean `npm ci` completes without deprecation warnings. The updater compatibility
tests exercise its real cached-download helper, accepting equal metadata and
rejecting changed versions, changed hashes and missing files. Linux unpacked
packaging verifies the adapter, Lodash and native node-pty load from the generated
ASAR. The release matrix repeats those checks on each native platform.

## Legacy recent-folder migration

On the first launch after this update, isolated preload reads the existing
`gofer.recentProjects` localStorage list before page scripts run. Main imports
absolute paths into `trusted-projects.json` and records
`legacyRecentProjectsMigrated: true` in the same atomic replacement. This
one-time acceptance of legacy renderer history is an explicit compatibility
decision. Later changes to that list cannot replay migration.

Desktop navigation accepts any OS-accessible folder, including sibling worktrees.
Selecting a project persists its root and registers backend access for project
services. Ordinary file browsing and terminal navigation do not require that
registration. These desktop operations remain restricted to the trusted Studio
sender and frame; embedded remote pages cannot invoke them. Backend and agent
filesystem operations retain their own authenticated path grants.

The launch capability stays inside preload. Main checks the sender and frame,
consumes the capability once, and never exposes migration on `goferDesktop`.
Old array-shaped trusted registries remain readable. Existing native selections
remain in the new record, and offline folders can renew when they become
available without restarting. Normal renewal still registers the grant with
the backend and reports registration failures.

Registry writes sync their temporary file before replacement and sync the parent
directory on POSIX. An unreadable or corrupt registry disables migration and
restores no authority from that file; startup continues and logs the error.
Unavailable localStorage or failed publication can retry on the next launch.
Malformed or empty history completes migration with no additional grants.

The unit suite covers persistence, replay, foreign senders, publication failure,
offline renewal and preload ordering. The real Electron regression is:

```sh
source /home/doonk/.nvm/nvm.sh
nvm use
env -u ELECTRON_RUN_AS_NODE xvfb-run -a frontend/node_modules/.bin/electron \
  frontend/electron/tests/legacy-project-migration.browser.cjs
```

The Linux test uses an isolated session and temporary folders. Its BrowserWindow
keeps context isolation and renderer sandboxing enabled; like the existing
Electron policy fixture, the test disables the operating-system sandbox to run
under the test host. Windows/macOS verification remains separate.

## Release signing setup

Mac and Windows signing are separate policies. Every stage candidate of
`zacharyivie/Raticode` signs its Mac packages with Developer ID, notarizes them and
staples the tickets; there is no variable that turns this off. A fork has no Apple
secrets, so it builds an explicitly unsigned candidate that publication refuses.
Windows signing stays optional behind the repository variable
`WINDOWS_RELEASE_SIGNING=true`. See [the release guide](../releasing.md) for every
setting, its purpose, how to obtain and rotate it, and the Windows hardware/cloud
signing limitation. The credential check and the build job of a platform that signs
select the `release-signing` environment; Linux and an unsigned Windows build use
`release-unsigned`. Restrict the signing environment to the `stage` branch.

Stage builds the candidate and verifies it before uploading a draft. Its manifest
(schema 2) records `macos_signed` and `windows_signed`, and release notes disclose
each. Tag pushes only publish a matching successful candidate whose Mac packages are
signed. Pull requests run source validation only, which reads no secrets.

Only the "Prepare macOS signing keychain" step receives the Apple secrets. It checks
that the certificate is a Developer ID Application identity with its private key,
re-encodes it under a random password (so the export password never reaches a
command line), imports it into a temporary keychain with Apple's intermediate
certificates, and stores notarytool's credentials in that keychain, which also checks
them with Apple. Later steps get only the identity's SHA-1 hash, team ID, keychain
path and profile name. Electron Builder never sees the Apple ID or password.

When Windows signing is enabled, the Windows backend is timestamped and signed before
it enters the installer. Electron Builder signs the application and NSIS installer
with signing required. Verification rejects an invalid or untimestamped installer or
standalone CLI.

For Mac releases, PyInstaller signs the backend and standalone CLI with the identity,
the hardened runtime, a secure timestamp and the app's entitlements. Electron Builder
then signs every Mach-O file in the app bundle, including the backend copy and the
speech helper, with the hardened runtime and `entitlementsInherit`, and notarizes and
staples the app. `scripts/macos-release-signing.py verify` checks the app, backend and
speech helper for this team's Developer ID, a timestamp and the hardened runtime, the
app's entitlements (audio input, no `get-task-allow`), `codesign --verify --deep
--strict`, the stapled ticket and `spctl --assess`. It signs the DMG with a timestamp,
notarizes and staples it, then rebuilds the DMG's blockmap and its `latest-mac.yml`
entry, because stapling changes the DMG's bytes. The standalone CLI gets its own
notarization; a bare executable can't hold a stapled ticket, so Gatekeeper checks it
online. Accepted notarization receipts are release artifacts. The temporary keychain
is deleted even when the build fails.

The package check then repeats the signature, staple and Gatekeeper checks on the app
extracted from the ZIP (which the updater installs) and from the DMG, checks that the
app's updater label says `signed`, checks that both copies' `app-update.yml` point at
the GitHub feed in `frontend/package.json`, and records the signing mode, team and
update feed in `package-tests-macos.json`. The manifest step refuses Mac evidence that
doesn't match the policy. The final updater check compares every `latest-*.yml` hash
and every blockmap with the final files, and requires `latest-mac.yml` to name the
ZIP, with its blockmap, as the update (Squirrel.Mac can't install a DMG). The manifest
step repeats that comparison on the uploaded artifacts: each `latest-*.yml` must name
its platform's updater file and match every file it lists, so the attested manifest
only covers update feeds that installed copies can use.

An unsigned Mac build (forks only) is ad-hoc signed so it runs, labelled unsigned in
the workflow log and in its updater metadata, and checked as ad-hoc. It has no
notarization receipts. Tests, dependency audits, checksums and provenance remain
mandatory in either mode.

The staging job attests every candidate artifact, including Linux and standalone
CLI binaries, checksum files and dependency evidence, using GitHub's OIDC build
provenance, plus a manifest binding the source SHA, run/attempt, artifact IDs and
file hashes. Publication verifies that manifest, the successful stage run and every
remote asset before changing draft visibility. Verification of a downloaded artifact is:

```sh
gh attestation verify ./ARTIFACT --repo zacharyivie/Raticode
```

Repository administrators must restrict `v*` tag creation and protect release
workflow/lockfile changes with review. Those GitHub settings are external to this checkout and require authenticated
repository administration to change. Platform signatures and notarization still need
the first credentialed Windows/macOS CI run; Linux checks and fake-tool tests do not
prove them.

## Second Brain indexing

Queries share an index coordinator for each canonical knowledge root. Native
watchdog notifications coalesce repeated changes by note path, and a successful
`save_note` invalidates that path immediately. Unchanged queries use SQLite FTS
without walking or statting the knowledge tree. External changes appear after
the operating system delivers its event; a recovery scan every 60 seconds catches
missed events. Where native watches cannot start, reconciliation falls back to a
one-second interval. Watchers are bounded to eight cached roots and stopped/joined
on eviction and process exit.

A coordinator worker reconciles native events and periodic recovery between
queries. Each `reconcile()` call shares a 16 MiB read budget and a 100 ms
cooperative deadline across directory enumeration and note ingestion. It retains
its iterator for the next pass, releases its SQLite transaction and coordinator
lock, and resumes after yielding. A single filesystem or SQLite operation can
finish after the deadline. Existing 2 MiB note, 10,000-note, 100,000-directory-entry
and 10-second enumeration-work limits remain in force.

Search waits for pending passes to finish before reading results. This avoids
presenting partial or stale reconciliation output as complete, and preserves the
existing API. A cold search still waits for its initial index. Background recovery
usually begins before the next query, but a query that races an ongoing recovery
waits for completion. This bounds individual work intervals, not the total cold
query latency. Splitting commits has measurable overhead on a cold rebuild.

Tests cover external additions, edits, renames, deletions, concurrent searches,
complete results between passes, background recovery without a query, byte/time
budgets, database recreation, failures/retries and worker shutdown. Unchanged
queries perform no additional tree walk or note reads.

`save_note` now uses exclusive atomic publication through pinned directories.
A concurrent creator or an existing plain file, hard link, or dangling symlink
causes failure while preserving the existing directory entry. Partially written
notes are never published, and swapped parent links cannot redirect a save.

Watchdog's native recursive API cannot exclude directories during watch setup.
Before enabling it, a separate preflight includes ignored subtrees and stops at
512 directories, 10,000 entries, or 100 ms between filesystem operations. Larger
or slower native watch scopes use the filtered one-second fallback scan. Ordinary
index scans still exclude hidden directories, `node_modules`, and `__pycache__`.
Small ignored subtrees may have native watches, but their events are discarded.
A full reconciliation rechecks the native scope and stops its observer if the
scope has grown beyond the budget. The preflight bounds a filesystem snapshot;
OS watch registration itself cannot be interrupted if the tree changes during
registration. Kernel watch exhaustion also falls back to filtered scans.

## Incremental chat persistence and previews

Chat snapshot watchers start before the baseline capture. Warm previews consume
changed file/subtree paths and update only affected diffs. A 30-second recovery
scan and an authoritative final capture catch missed events and preserve undo.
Native-watch setup has directory, entry and elapsed-time caps. If watching fails
or the tree exceeds those caps, previews retain the full-scan fallback. Snapshot
file states own their backing storage directly so successive incremental captures
do not retain obsolete chains of spool directories.

The renderer caches each immutable message object's serialized JSON and joins
those fragments into the existing single-key localStorage array. Updating one
message no longer serializes every unchanged message. The final full-sized
string allocation and localStorage write remain. Keeping that atomic single-key
replacement preserves existing quota capacity, multi-message edits, failed-write
recovery and older-version compatibility. A split-record design would need
transient staging space and could reject edits that previously fit the quota.

No storage migration, debounce or asynchronous loss window was added. Tests cover
navigation/reload, edits, truncation, deletion, unchanged-message reuse and quota
failures, including single and multi-message replacements. The browser fixture
measures actual Chromium localStorage costs. Byte-volume reductions reported for
the earlier experimental split-record implementation do not describe the final
compatibility-preserving code.

## Native verification and measurement

After building the native unpacked desktop package, run from `frontend/`:

```sh
source /home/doonk/.nvm/nvm.sh
nvm use
npm run test:platform
```

The runner checks node-pty and updater loading from the packaged ASAR, then runs
browser permission/partition, legacy-folder migration and conversation-persistence
fixtures. Linux needs Xvfb. These fixtures disable the test process OS sandbox;
renderer sandboxing and context isolation stay enabled. Production flags are not
changed. `.github/workflows/release-build.yml` runs the fixtures after packaging on
Linux, Windows and macOS. Native filesystem tests include Windows junctions and
adversarial ancestor replacement during reads, enumeration and writes.

Reproducible component benchmarks write JSON under the ignored `audit-evidence/`
folder. Run from the repository root with its development Python environment and
Node version selected through nvm:

```sh
mkdir -p audit-evidence
.venv/bin/python scripts/benchmark-chat-previews.py > audit-evidence/chat-preview-benchmark.json
.venv/bin/python scripts/benchmark-second-brain.py --output audit-evidence/second-brain-benchmark.json
node scripts/benchmark-chat-history.mjs
node scripts/benchmark-idle.mjs
```

Generated fixtures and actual checkout Git/file-tree work are identified in each
result. Python/Node process RSS and CPU are not full-desktop peak RSS or aggregate
CPU. Slow-fsync injection measures event-loop isolation, not physical disk speed.
Native Windows/macOS execution, credentialed signatures/notarization and published
artifact provenance still require their runners and repository credentials.
The public repository API reported an empty ruleset list on 2026-09-10; requests
for branch protection and signing-secret metadata required authentication. The
existing v0.2.5 release predates these hardening commits and cannot verify them.
