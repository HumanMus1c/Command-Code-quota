/* Reproduce the host's file-watch cost in a process we own.

   The host blocks its main process for seconds when a chat starts (see
   docs/MODS-INJECTION.md section 13). This tool loads the *same* native module the host
   loads, calls it with the *same* arguments, against the *same* project roots, and times
   every step - so the freeze gets attributed to a step instead of asserted. It never
   touches the running host.

   Two fingerprints per step, because one is not evidence:
   - the step's own duration, and
   - the worst gap of a 50ms heartbeat inside this process. A duration proves work
     happened; a late heartbeat proves the JS thread was held - the same signature the
     carrier mod's LOOP_STALL reports from inside the host.

   Usage: node tools/measure_file_watch_cost.mjs [project root ...]
   Env:   CCQ_APP_DIR  host app dir (default: the installed Command Code)
*/

import { createRequire } from 'node:module';
import { spawnSync } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';

const APP_DIR = process.env.CCQ_APP_DIR || 'D:\\Program Files\\Command Code\\resources\\app';
const ENTRY = path.join(APP_DIR, 'out', 'main', 'index.js');
/* Verbatim from the host bundle: WATCH_IGNORED_DIRS (out/main/index.js:2637) and
 * GIT_DIR_IGNORED (out/main/index.js:20591). Same input, or the timing means nothing. */
const IGNORED = ['.git', 'node_modules', 'dist', 'out', 'build', '.next', '.turbo', '.cache', 'coverage', '.DS_Store'];
const GIT_DIR_IGNORED = ['objects', 'lfs', 'logs', 'worktrees', 'fsmonitor--daemon'];
/* What the host could have passed instead: a glob reaches every level, a bare name does not. */
const IGNORED_GLOBBED = ['**/.git/**', '**/node_modules/**', '**/dist/**', '**/out/**', '**/build/**'];

const require2 = createRequire(ENTRY);
const watcher = require2('@parcel/watcher');

const roots = process.argv.slice(2).filter((r) => fs.existsSync(r));
if (roots.length === 0) {
  console.error('no readable roots given; pass project roots on the command line');
  process.exit(2);
}

let last = Date.now();
let maxGap = 0;
const heart = setInterval(() => {
  const t = Date.now();
  maxGap = Math.max(maxGap, t - last);
  last = t;
}, 50);

const subscriptions = [];
let binary_dir = '';
try {
  binary_dir = path.dirname(require2.resolve('@parcel/watcher-win32-x64'));
} catch {
  binary_dir = '(watcher.node not resolvable as a package)';
}

const report = {
  app_dir: APP_DIR,
  parcel_watcher: require2('@parcel/watcher/package.json').version,
  native_binary_dir: binary_dir,
  roots: [],
};

const now = () => Date.now();
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const timed = async (label, fn) => {
  const gapBefore = maxGap;
  const t = now();
  let step = { label };
  try {
    const extra = (await fn()) || {};
    step.ms = now() - t;
    Object.assign(step, extra);
  } catch (error) {
    step.ms = now() - t;
    step.error = String(error?.message ?? error);
  }
  step.heartbeat_gap_ms = maxGap - gapBefore;
  return step;
};

/* Does the host's ignore list hold back nested node_modules? Query mode can differ from
 * subscribe mode, so this asks the subscription itself: build a tree with a top-level and
 * a nested node_modules, watch it with the exact list the host passes, then touch one file
 * in each and see which change reaches the callback. Everything is in %TEMP% and deleted. */
report.ignore_semantics = await (async () => {
  const fixture = path.join(os.tmpdir(), 'ccq-fw-fixture');
  const top = path.join(fixture, 'node_modules', 'top-pkg');
  const nested = path.join(fixture, 'packages', 'inner', 'node_modules', 'nested-pkg');
  const src = path.join(fixture, 'src');
  /* WATCH_IGNORED_DIRS does not contain ".commandcode", but INDEX_SKIP does - so the host
   * watches the directory it writes its own transcripts into while telling the index to
   * skip it. Whether that reaches the watcher callback is what this case answers. */
  const own = path.join(fixture, '.commandcode', 'projects', 'p1');
  fs.rmSync(fixture, { recursive: true, force: true });
  for (const dir of [top, nested, src, own]) fs.mkdirSync(dir, { recursive: true });
  fs.writeFileSync(path.join(src, 'plain.txt'), 'x');
  const seen = [];
  let sub = null;
  const out = {};
  try {
    sub = await watcher.subscribe(fixture, (error, events) => {
      if (error) { out.error = String(error.message ?? error); return; }
      for (const event of events || []) seen.push(event.type + ' ' + event.path);
    }, { ignore: IGNORED });
    await sleep(300);
    fs.writeFileSync(path.join(top, 'a.txt'), 'x');
    fs.writeFileSync(path.join(nested, 'b.txt'), 'x');
    fs.writeFileSync(path.join(src, 'c.txt'), 'x');
    fs.writeFileSync(path.join(own, 'd.jsonl'), 'x');
    await sleep(2500);
  } finally {
    if (sub) { try { await sub.unsubscribe(); } catch { /* released */ } }
    fs.rmSync(fixture, { recursive: true, force: true });
  }
  const reached = (fragment) => seen.filter((line) => line.includes(fragment)).length;
  out.events_total = seen.length;
  out.reached_src = reached('plain.txt') + reached('c.txt');
  out.reached_top_level_node_modules = reached(path.join('top-pkg', 'a.txt'));
  out.reached_nested_node_modules = reached(path.join('nested-pkg', 'b.txt'));
  out.reached_commandcode_data_dir = reached('d.jsonl');
  out.sample = seen.slice(0, 6);
  return out;
})();

// watchman is looked for by the native backend before it picks one; time that lookup
// the way the host pays for it: a cmd.exe child that fails when watchman is absent.
report.watchman_probe = await timed('cmd /c watchman get-sockname', () => {
  const res = spawnSync('cmd', ['/c', 'watchman', '--output', 'json', 'get-sockname'], {
    encoding: 'utf8',
    windowsHide: true,
  });
  return { status: res.status, error: res.error ? String(res.error.message ?? res.error) : null };
});

for (const root of roots) {
  const entry = { root, steps: [] };
  report.roots.push(entry);

  entry.steps.push(await timed('realpath_native', () => {
    const resolved = fs.realpathSync.native(root);
    return { same_as_given: resolved === root };
  }));

  let eventsSeen = 0;
  entry.steps.push(await timed('subscribe_root', async () => {
    const sub = await watcher.subscribe(root, (_error, events) => { eventsSeen += (events || []).length; }, { ignore: IGNORED });
    subscriptions.push(sub);
    return { ok: true };
  }));

  const gitDir = path.join(root, '.git');
  if (fs.existsSync(gitDir)) {
    entry.steps.push(await timed('subscribe_dot_git', async () => {
      const sub = await watcher.subscribe(gitDir, () => {}, { ignore: GIT_DIR_IGNORED });
      subscriptions.push(sub);
      return { ok: true };
    }));
  }

  /* Subscribing fast only proves the call returned. The initial enumeration runs on the
   * watcher's own thread and can still land on this one afterwards, so sit on the heartbeat
   * for four seconds and see whether anything arrives - that is the burst a real session gets. */
  entry.steps.push(await timed('observe_after_subscribe', () => sleep(4000)));
  entry.events_seen_after_subscribe = eventsSeen;

  /* writeSnapshot runs the same native recursive walk and writes down what it saw, so the
   * tree size comes from the watcher's own output instead of a guess. Measured result:
   * query mode does NOT apply the ignore option at all - the three variants returned
   * identical record counts - so these steps are "how big is the tree and how long does a
   * cold enumeration take", and the ignore question is answered by the subscription test
   * above, which is the one that can observe what actually reaches the callback. */
  const snapshot = path.join(os.tmpdir(), `ccq-snapshot-${path.basename(root)}.txt`);
  /* The app never calls writeSnapshot, so for roots big enough to take minutes the query-mode
   * walk is skipped - CCQ_SKIP_SNAPSHOT=1 keeps a run on a huge tree bounded. */
  const variants = process.env.CCQ_SKIP_SNAPSHOT === '1' ? [] :
    [['walk_no_ignore', []], ['walk_as_host', IGNORED], ['walk_globby', IGNORED_GLOBBED]];
  for (const [label, ignore] of variants) {
    entry.steps.push(await timed(label, () => {
      fs.rmSync(snapshot, { force: true });
      return watcher.writeSnapshot(root, snapshot, { ignore }).then(() => {
        const text = fs.readFileSync(snapshot, 'utf8');
        fs.rmSync(snapshot, { force: true });
        const paths = parseSnapshotLines(text);
        const nested = paths.filter((p) => nodeModulesDepth(root, p) >= 1).length;
        const top = paths.filter((p) => nodeModulesDepth(root, p) === 0).length;
        return {
          header_records: Number(/^\d+/.exec(text)?.[0] ?? -1),
          parsed: paths.length,
          in_top_level_node_modules: top,
          in_nested_node_modules: nested,
          sample: paths.slice(0, 2),
          bytes: text.length,
        };
      });
    }));
  }

  entry.max_heartbeat_gap_ms = maxGap;
}

for (const sub of subscriptions) {
  try { await sub.unsubscribe(); } catch { /* already released */ }
}
clearInterval(heart);
console.log(JSON.stringify(report, null, 2));
process.exit(0);

/* Snapshot format, read off the host's own binary: a header line holding the record
 * count, then one record per line as "<pathLength><path><mtimeNs> <type>". */
function parseSnapshotLines(text) {
  const lines = text.split(/\r?\n/);
  const paths = [];
  for (const line of lines.slice(1)) {
    if (!line) continue;
    const head = /^(\d+)/.exec(line);
    if (!head) continue;
    const length = Number(head[1]);
    const candidate = line.slice(head[1].length, head[1].length + length);
    paths.push(candidate);
  }
  return paths;
}

/* -1 outside node_modules, 0 directly under <root>/node_modules, >=1 under a nested one. */
function nodeModulesDepth(root, full) {
  const rel = path.relative(root, full);
  if (rel.startsWith('..')) return -1;
  const parts = rel.split(/[\\/]+/);
  return parts.includes('node_modules') ? parts.indexOf('node_modules') : -1;
}
