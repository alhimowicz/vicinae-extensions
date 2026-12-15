#!/usr/bin/env python3
"""Tray icons and window controls for running Vicinae web apps on GNOME."""
import base64
import json
from pathlib import Path
import re
import subprocess
import sys
import time

import gi
from gi.repository import Gio, GLib


APPLICATION_ID = "io.vicinae.WebAppTray"
APPLICATION_PATH = "/io/vicinae/WebAppTray"
WINDOW_PATH = "/org/gnome/Shell/Extensions/Windows"
WINDOW_INTERFACE = "org.gnome.Shell.Extensions.Windows"
CLOSE_SHORTCUT_PATH = "/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/vicinae-web-app-close/"
APP_ID_PATTERN = re.compile(r"(?:vicinae-webapp-|io\.vicinae\.webapp\.a|(?:[A-Za-z0-9_-]+\.)+[A-Za-z0-9_-]+\.vicinae\.a)[a-f0-9]{24}")


def autostart_path():
    return Path(GLib.get_user_config_dir()) / "autostart" / (APPLICATION_ID + ".desktop")


def close_shortcut_state():
    return Path(GLib.get_user_config_dir()) / "vicinae" / "web-apps-close-shortcut.json"


def close_settings():
    return (
        Gio.Settings.new("org.gnome.desktop.wm.keybindings"),
        Gio.Settings.new("org.gnome.settings-daemon.plugins.media-keys"),
        Gio.Settings.new_with_path("org.gnome.settings-daemon.plugins.media-keys.custom-keybinding", CLOSE_SHORTCUT_PATH),
    )


def is_alt_f4(binding):
    return re.fullmatch(r"<(?:Alt|Mod1)>F4", binding, re.IGNORECASE) is not None


def configure_close_shortcut():
    windows, media, shortcut = close_settings()
    state = close_shortcut_state()
    command = " ".join(GLib.shell_quote(value) for value in [sys.executable, str(Path(__file__).resolve()), "--close"])
    if not state.exists():
        original = windows.get_strv("close")
        if not any(map(is_alt_f4, original)):
            raise RuntimeError("Alt+F4 is assigned to another action. Restore GNOME's Close Window shortcut before enabling background web apps.")
        if shortcut.get_string("command"):
            raise RuntimeError("The web app close shortcut is already assigned to another command.")
        if not windows.is_writable("close") or not media.is_writable("custom-keybindings"):
            raise RuntimeError("GNOME's window-close shortcut is locked by a system policy.")
        state.parent.mkdir(parents=True, exist_ok=True)
        with state.open("x") as output:
            json.dump({"close": original, "command": command}, output)
    saved = json.loads(state.read_text())
    if shortcut.get_string("command") not in ("", saved["command"]):
        raise RuntimeError("The web app close shortcut was changed. Restore it before enabling tray support.")
    windows.set_strv("close", [binding for binding in windows.get_strv("close") if not is_alt_f4(binding)])
    shortcut.set_string("name", "Close window or hide background web app")
    shortcut.set_string("command", command)
    shortcut.set_string("binding", "<Alt>F4")
    paths = media.get_strv("custom-keybindings")
    if CLOSE_SHORTCUT_PATH not in paths:
        media.set_strv("custom-keybindings", paths + [CLOSE_SHORTCUT_PATH])
    if saved["command"] != command:
        state.write_text(json.dumps({**saved, "command": command}))
    Gio.Settings.sync()


def restore_close_shortcut():
    state = close_shortcut_state()
    if not state.exists():
        return
    saved = json.loads(state.read_text())
    windows, media, shortcut = close_settings()
    if shortcut.get_string("command") not in ("", saved["command"]):
        raise RuntimeError("The web app close shortcut was changed; leaving your updated binding intact.")
    media.set_strv("custom-keybindings", [path for path in media.get_strv("custom-keybindings") if path != CLOSE_SHORTCUT_PATH])
    for key in ("name", "command", "binding"):
        shortcut.reset(key)
    current = windows.get_strv("close")
    remaining = [binding for binding in saved["close"] if not is_alt_f4(binding)]
    restored = saved["close"] if current == remaining else current + [binding for binding in saved["close"] if is_alt_f4(binding) and binding not in current]
    windows.set_strv("close", restored)
    Gio.Settings.sync()
    state.unlink()


def desktop_argument(value):
    return '"' + re.sub(r'([\\"`$])', r'\\\1', str(value)).replace("%", "%%") + '"'


def autostart_entry(python, script):
    entry = GLib.KeyFile()
    for key, value in {
        "Type": "Application", "Name": "Vicinae Web App Tray Icons",
        "Comment": "Show and hide running web apps from the tray",
        "Exec": " ".join(map(desktop_argument, [python, script])),
        "OnlyShowIn": "GNOME;", "X-GNOME-Autostart-enabled": "true",
    }.items():
        entry.set_string("Desktop Entry", key, value)
    return entry.to_data()[0]


def read_launchers(directory):
    apps = {}
    for path in sorted(Path(directory).glob("*.desktop")):
        if not APP_ID_PATTERN.fullmatch(path.stem):
            continue
        try:
            entry = GLib.KeyFile()
            entry.load_from_file(str(path), GLib.KeyFileFlags.NONE)
            app = json.loads(base64.b64decode(entry.get_string("Desktop Entry", "X-Vicinae-WebApp"), validate=True))
            if app.get("id") != path.stem or not isinstance(app.get("name"), str) or not app["name"].strip():
                continue
            browser = app.get("browser")
            flatpak_id = browser.get("flatpakId") if browser else "com.google.Chrome"
            apps[path.stem] = {
                "id": path.stem, "name": app["name"], "path": str(path),
                "icon": entry.get_string("Desktop Entry", "Icon"),
                "wm_class": entry.get_string("Desktop Entry", "StartupWMClass"),
                "flatpak_id": None if app.get("frameless") else flatpak_id,
                "keepRunning": app.get("keepRunning") is True,
            }
        except (OSError, ValueError, TypeError, AttributeError, GLib.Error):
            # An incomplete or malformed launcher must not hide the other apps.
            continue
    return apps


def matching_windows(app, windows):
    identities = {app["id"], app["wm_class"]} - {""}
    flatpak_id = app.get("flatpak_id")
    if isinstance(flatpak_id, str):
        # Match either side of a Flatpak prefix change, keeping browser and profile distinct.
        prefix = flatpak_id + ".flextop."
        window_class = app["wm_class"].removeprefix(prefix)
        identities.update([window_class, prefix + window_class])
    return [window for window in windows
            if window.get("wm_class") in identities or window.get("wm_class_instance") in identities]


def indicator_modules():
    gi.require_version("Gtk", "3.0")
    from gi.repository import Gtk
    try:
        gi.require_version("AyatanaAppIndicator3", "0.1")
        from gi.repository import AyatanaAppIndicator3 as AppIndicator
    except ValueError:
        gi.require_version("AppIndicator3", "0.1")
        from gi.repository import AppIndicator3 as AppIndicator
    if not Gtk.init_check()[0]:
        raise RuntimeError("Tray icons need an active desktop session.")
    return Gtk, AppIndicator


def bus_call(bus, name, path, interface, method, parameters=None):
    return bus.call_sync(name, path, interface, method, parameters, None, Gio.DBusCallFlags.NONE, 3000, None)


def check_environment(bus):
    bus_call(bus, "org.gnome.Shell", WINDOW_PATH, WINDOW_INTERFACE, "List")
    registered = bus_call(bus, "org.kde.StatusNotifierWatcher", "/StatusNotifierWatcher",
                          "org.freedesktop.DBus.Properties", "Get",
                          GLib.Variant("(ss)", ("org.kde.StatusNotifierWatcher", "IsStatusNotifierHostRegistered")))
    if not registered.unpack()[0]:
        raise RuntimeError("Enable a GNOME tray extension before turning on web app tray icons.")


def close_or_hide(bus):
    focused = json.loads(bus_call(bus, "org.gnome.Shell", WINDOW_PATH, WINDOW_INTERFACE, "GetFocusedWindowSync").unpack()[0])
    if focused is None:
        return
    if not focused.get("has_focus"):
        # Vicinae's service returns the previous window while its launcher is focused.
        subprocess.run(["vicinae", "close"], check=True, timeout=3, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return
    apps = read_launchers(Path(GLib.get_user_data_dir()) / "applications")
    background = focused.get("window_type") == 0 and focused.get("canminimize") and any(
        app["keepRunning"] and matching_windows(app, [focused]) for app in apps.values())
    bus_call(bus, "org.gnome.Shell", WINDOW_PATH, WINDOW_INTERFACE, "Minimize" if background else "Close",
             GLib.Variant("(u)", (focused["id"],)))


class WebAppTray(Gio.Application):
    def __init__(self, gtk, indicator):
        super().__init__(application_id=APPLICATION_ID)
        self.gtk = gtk
        self.indicator = indicator
        self.icons = {}
        self.apps = {}
        self.timer = 0
        self.pending = False

    def do_startup(self):
        Gio.Application.do_startup(self)
        action = Gio.SimpleAction.new("quit", None)
        action.connect("activate", lambda *_args: self.quit())
        self.add_action(action)

    def do_activate(self):
        if not self.timer:
            self.hold()
            self.timer = GLib.timeout_add_seconds(1, self.refresh)
        self.refresh()

    def do_shutdown(self):
        if self.timer:
            GLib.source_remove(self.timer)
        for icon in self.icons.values():
            icon.set_status(self.indicator.IndicatorStatus.PASSIVE)
        restore_close_shortcut()
        Gio.Application.do_shutdown(self)

    def refresh(self):
        try:
            windows = json.loads(bus_call(self.get_dbus_connection(), "org.gnome.Shell", WINDOW_PATH, WINDOW_INTERFACE, "List").unpack()[0])
        except (ValueError, GLib.Error):
            windows = []
        self.apps = {app_id: app for app_id, app in read_launchers(Path(GLib.get_user_data_dir()) / "applications").items()
                     if app["keepRunning"] and matching_windows(app, windows)}
        for app_id, icon in self.icons.items():
            if app_id not in self.apps:
                icon.set_status(self.indicator.IndicatorStatus.PASSIVE)
        for app_id, app in self.apps.items():
            if app_id not in self.icons:
                icon = self.indicator.Indicator.new(app_id, app["icon"], self.indicator.IndicatorCategory.APPLICATION_STATUS)
                menu = self.gtk.Menu()
                for label, operation in [("Show", "show"), ("Hide", "hide"), ("Close App", "close")]:
                    item = self.gtk.MenuItem(label=label)
                    item.connect("activate", lambda _item, target=app_id, command=operation: self.control(target, command))
                    menu.append(item)
                menu.show_all()
                icon.set_menu(menu)
                self.icons[app_id] = icon
            icon = self.icons[app_id]
            icon.set_title(app["name"])
            icon.set_icon_full(app["icon"], app["name"])
            icon.set_status(self.indicator.IndicatorStatus.ACTIVE)
        return GLib.SOURCE_CONTINUE

    def control(self, app_id, operation):
        app = self.apps.get(app_id)
        if not app or self.pending:
            return
        self.pending = True

        def listed(bus, result):
            self.pending = False
            try:
                windows = matching_windows(app, json.loads(bus.call_finish(result).unpack()[0]))
                for window in windows:
                    methods = {"hide": ["Minimize"], "close": ["Close"], "show": ["Unminimize", "Activate"]}[operation]
                    for method in methods:
                        bus.call("org.gnome.Shell", WINDOW_PATH, WINDOW_INTERFACE, method,
                                 GLib.Variant("(u)", (window["id"],)), None,
                                 Gio.DBusCallFlags.NONE, 3000, None, self.control_finished)
            except (ValueError, KeyError, TypeError, RuntimeError, GLib.Error) as error:
                self.report_error(app["name"], error)

        self.get_dbus_connection().call("org.gnome.Shell", WINDOW_PATH, WINDOW_INTERFACE, "List", None,
                                        None, Gio.DBusCallFlags.NONE, 3000, None, listed)

    def control_finished(self, bus, result):
        try:
            bus.call_finish(result)
        except GLib.Error as error:
            self.report_error("Web app", error)

    def report_error(self, name, error):
        print(f"{name}: {error}", file=sys.stderr, flush=True)
        notification = Gio.Notification.new(f"Could not control {name}")
        notification.set_body(str(error))
        self.send_notification("window-error", notification)


def is_running(bus):
    return bus_call(bus, "org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus",
                    "NameHasOwner", GLib.Variant("(s)", (APPLICATION_ID,))).unpack()[0]


def main():
    mode = sys.argv[1:]
    if mode not in ([], ["--enable"], ["--disable"], ["--check"], ["--close"]):
        raise ValueError("Usage: webapp-tray.py [--enable|--disable|--check|--close]")
    bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
    if mode == ["--close"]:
        try:
            close_or_hide(bus)
        except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError, GLib.Error):
            restore_close_shortcut()
            # Restore native Alt+F4 if Vicinae's window service becomes unavailable.
            try:
                bus_call(bus, "org.freedesktop.Notifications", "/org/freedesktop/Notifications",
                         "org.freedesktop.Notifications", "Notify", GLib.Variant("(susssasa{sv}i)", (
                             "Web Apps", 0, "", "Window-close shortcut restored",
                             "Vicinae's window controls are unavailable. Press Alt+F4 again to close the window.", [], {}, 5000)))
            except GLib.Error:
                pass
            raise
        return 0
    if mode == ["--disable"]:
        restore_close_shortcut()
        autostart_path().unlink(missing_ok=True)
        if is_running(bus):
            bus_call(bus, APPLICATION_ID, APPLICATION_PATH, "org.gtk.Actions", "Activate",
                     GLib.Variant("(sava{sv})", ("quit", [], {})))
            for _attempt in range(20):
                if not is_running(bus):
                    break
                time.sleep(0.1)
            else:
                raise RuntimeError("The tray helper did not stop.")
        return 0
    gtk, indicator = indicator_modules()
    if mode:
        check_environment(bus)
    if mode == ["--check"]:
        return 0
    configure_close_shortcut()
    if mode == ["--enable"]:
        target = autostart_path()
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(autostart_entry(sys.executable, str(Path(__file__).resolve())))
        if not is_running(bus):
            log = Path(GLib.get_user_cache_dir()) / "vicinae" / "web-apps-tray.log"
            log.parent.mkdir(parents=True, exist_ok=True)
            with log.open("a") as output:
                subprocess.Popen([sys.executable, str(Path(__file__).resolve())], stdin=subprocess.DEVNULL,
                                 stdout=output, stderr=output, start_new_session=True)
            for _attempt in range(20):
                if is_running(bus):
                    return 0
                time.sleep(0.1)
            target.unlink(missing_ok=True)
            restore_close_shortcut()
            raise RuntimeError(f"The tray helper did not start. See {log}.")
        return 0
    return WebAppTray(gtk, indicator).run([sys.argv[0]])


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, RuntimeError, GLib.Error) as error:
        print("Web app tray icons:", error, file=sys.stderr)
        raise SystemExit(1)
