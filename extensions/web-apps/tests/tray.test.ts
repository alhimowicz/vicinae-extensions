import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { chmodSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";
import { browser, runtime } from "./fixtures.ts";

test("per-app tray choices preserve other apps and manage helper startup, shutdown and rollback", () => {
  const directory = mkdtempSync(join(tmpdir(), "vicinae tray choices "));
  try {
    const recorder = join(directory, "python recorder");
    writeFileSync(recorder, `#!${runtime.python}
import os,sys
from pathlib import Path
root=Path(os.environ['TRAY_TEST_DIRECTORY'])
if (root/'fail').exists():
    print('Tray support unavailable',file=sys.stderr)
    sys.exit(1)
with (root/'calls').open('a') as output:
    output.write(sys.argv[-1]+'\\n')
autostart=Path(os.environ['XDG_CONFIG_HOME'])/'autostart/io.vicinae.WebAppTray.desktop'
if sys.argv[-1]=='--enable':
    autostart.parent.mkdir(parents=True,exist_ok=True)
    autostart.write_text('test helper')
else:
    autostart.unlink(missing_ok=True)
`);
    chmodSync(recorder, 0o755);
    const script = `
import assert from 'node:assert/strict';
import { existsSync, readFileSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { createApp, listApps } from ${JSON.stringify(new URL("../src/apps.ts", import.meta.url).href)};
import { setTrayIcon, syncTray } from ${JSON.stringify(new URL("../src/tray.ts", import.meta.url).href)};
const runtime = ${JSON.stringify({ ...runtime, python: recorder })};
const options = { browser: ${JSON.stringify(browser)}, runtime };
const directory = join(process.env.XDG_DATA_HOME, 'applications');
const autostart = join(process.env.XDG_CONFIG_HOME, 'autostart/io.vicinae.WebAppTray.desktop');
const calls = join(process.env.TRAY_TEST_DIRECTORY, 'calls');
let first = createApp('First', 'https://example.com/first', 'Default', directory, options);
let second = createApp('Second', 'https://example.com/second', 'Default', directory, options);
await syncTray({ ...runtime, python: undefined });
assert.equal(existsSync(calls), false);
first = await setTrayIcon(first, true, runtime);
assert.equal(first.keepRunning, true);
assert.equal(listApps().find(app => app.id === second.id).keepRunning, false);
second = await setTrayIcon(second, true, runtime);
first = await setTrayIcon(first, false, runtime);
assert.equal(listApps().find(app => app.id === second.id).keepRunning, true);
assert.equal(existsSync(autostart), true);
second = await setTrayIcon(second, false, runtime);
assert.equal(existsSync(autostart), false);
assert.deepEqual(readFileSync(calls, 'utf8').trim().split('\\n'), ['--enable', '--enable', '--enable', '--disable']);
await assert.rejects(setTrayIcon(first, true, { ...runtime, python: undefined }), /Python 3/);
assert.deepEqual(listApps().find(app => app.id === first.id), first);
second = await setTrayIcon(second, true, runtime);
writeFileSync(join(process.env.TRAY_TEST_DIRECTORY, 'fail'), 'fail helper setup');
await assert.rejects(setTrayIcon(first, true, runtime), /Tray support unavailable/);
assert.equal(listApps().find(app => app.id === first.id).keepRunning, false);
assert.equal(listApps().find(app => app.id === second.id).keepRunning, true);
await assert.rejects(setTrayIcon(second, false, runtime), /Tray support unavailable/);
assert.equal(listApps().find(app => app.id === second.id).keepRunning, true);
assert.equal(existsSync(autostart), true);
`;
    execFileSync(process.execPath, ["--input-type=module", "-e", script], {
      env: { ...process.env, XDG_DATA_HOME: join(directory, "data"), XDG_CONFIG_HOME: join(directory, "config"), TRAY_TEST_DIRECTORY: directory },
      encoding: "utf8",
      stdio: ["ignore", "pipe", "pipe"],
    });
  } finally {
    rmSync(directory, { recursive: true, force: true });
  }
});
