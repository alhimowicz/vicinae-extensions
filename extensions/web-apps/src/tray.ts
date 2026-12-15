import { execFile } from "node:child_process";
import { existsSync } from "node:fs";
import { dirname, join } from "node:path";
import { promisify } from "node:util";
import { listApps, updateApp } from "./apps.ts";
import type { WebApp } from "./apps.ts";
import { configHome } from "./platform.ts";
import type { Runtime } from "./runtime.ts";

const run = promisify(execFile);

export async function syncTray(runtime: Runtime): Promise<void> {
  const enabled = listApps().some((app) => app.keepRunning);
  const autostart = join(configHome(), "autostart", "io.vicinae.WebAppTray.desktop");
  if (!enabled && !existsSync(autostart)) return;
  if (!runtime.python) throw new Error("Tray icons require Python 3 with PyGObject, GTK 3 and AppIndicator.");
  await run(runtime.python, [join(dirname(runtime.native), "webapp-tray.py"), enabled ? "--enable" : "--disable"], { timeout: 15000 });
}

export async function setTrayIcon(app: WebApp, enabled: boolean, runtime: Runtime): Promise<WebApp> {
  const updated = app.keepRunning === enabled ? app
    : updateApp(app, app.name, app.url, app.profile, { ...app, runtime, keepRunning: enabled });
  try {
    await syncTray(runtime);
    return updated;
  } catch (error) {
    if (updated !== app) updateApp(updated, app.name, app.url, app.profile, app);
    throw error;
  }
}
