"""Run with python3 tests/tray_integration_test.py after enabling tray icons."""
import base64
import importlib.util
import json
from pathlib import Path
import secrets
import time
import traceback

import gi
gi.require_version("Gtk", "3.0")
from gi.repository import Gio, GLib, Gtk


spec = importlib.util.spec_from_file_location("webapp_tray", Path(__file__).parents[1] / "assets/webapp-tray.py")
tray = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tray)
app_id = "io.vicinae.webapp.a" + secrets.token_hex(12)
GLib.set_prgname(app_id)
launcher = Path(GLib.get_user_data_dir()) / "applications" / (app_id + ".desktop")
bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
call = lambda name, path, interface, method, parameters=None: tray.bus_call(bus, name, path, interface, method, parameters).unpack()
metadata = base64.b64encode(json.dumps({"id": app_id, "name": "Tray Integration Test", "keepRunning": True}).encode()).decode()
launcher.write_text(f"[Desktop Entry]\nType=Application\nName=Tray Integration Test\nExec=/usr/bin/false\n"
                    f"Icon=applications-internet\nNoDisplay=true\nStartupWMClass={app_id}\nX-Vicinae-WebApp={metadata}\n")
application = Gtk.Application(application_id=app_id)
events = []
errors = []
finished = []
state = {}
keyboard_path = call("org.gnome.Mutter.RemoteDesktop", "/org/gnome/Mutter/RemoteDesktop", "org.gnome.Mutter.RemoteDesktop", "CreateSession")[0]
call("org.gnome.Mutter.RemoteDesktop", keyboard_path, "org.gnome.Mutter.RemoteDesktop.Session", "Start")


def changed(_bus, _sender, _path, _interface, _signal, parameters):
    events.append(parameters.unpack())


subscription = bus.signal_subscribe("org.gnome.Shell", tray.WINDOW_INTERFACE, "statewindow", tray.WINDOW_PATH,
                                     None, Gio.DBusSignalFlags.NONE, changed)


def refresh():
    call(tray.APPLICATION_ID, tray.APPLICATION_PATH, "org.freedesktop.Application", "Activate", GLib.Variant("(a{sv})", ({},)))


def guard(callback):
    def invoke():
        try:
            callback()
        except Exception as error:
            traceback.print_exc()
            errors.append(error)
            application.quit()
        return GLib.SOURCE_REMOVE
    return invoke


def click(label):
    call(state["bus"], state["menu"], "com.canonical.dbusmenu", "Event",
         GLib.Variant("(isvu)", (state[label], "clicked", GLib.Variant("s", ""), 0)))


def tray_status():
    return call(state["bus"], state["icon"], "org.freedesktop.DBus.Properties", "Get",
                GLib.Variant("(ss)", ("org.kde.StatusNotifierItem", "Status")))[0]


def alt_f4():
    focused = json.loads(call("org.gnome.Shell", tray.WINDOW_PATH, tray.WINDOW_INTERFACE, "GetFocusedWindowSync")[0])
    assert focused and focused["id"] == state["window"] and focused["has_focus"], "Test window lost focus; refusing to send Alt+F4"
    for key, pressed in [(65513, True), (65473, True), (65473, False), (65513, False)]:
        call("org.gnome.Mutter.RemoteDesktop", keyboard_path, "org.gnome.Mutter.RemoteDesktop.Session", "NotifyKeyboardKeysym",
             GLib.Variant("(ub)", (key, pressed)))


def hide():
    windows = json.loads(call("org.gnome.Shell", tray.WINDOW_PATH, tray.WINDOW_INTERFACE, "List")[0])
    matching = tray.matching_windows({"id": app_id, "wm_class": app_id}, windows)
    assert len(matching) == 1, "Test window did not acquire its app identity"
    state["window"] = matching[0]["id"]
    registered = call("org.kde.StatusNotifierWatcher", "/StatusNotifierWatcher", "org.freedesktop.DBus.Properties", "Get",
                      GLib.Variant("(ss)", ("org.kde.StatusNotifierWatcher", "RegisteredStatusNotifierItems")))[0]
    for address in registered:
        # Better Tray Icons separates the bus and object path with @.
        name, separator, path = address.partition("@")
        if not separator:
            name, _, tail = address.partition("/")
            path = "/" + tail
        props = call(name, path, "org.freedesktop.DBus.Properties", "GetAll", GLib.Variant("(s)", ("org.kde.StatusNotifierItem",)))[0]
        if props.get("Id") != app_id:
            continue
        assert props["Status"] == "Active"
        state.update(bus=name, menu=props["Menu"], icon=path)
        layout = call(name, props["Menu"], "com.canonical.dbusmenu", "GetLayout", GLib.Variant("(iias)", (0, -1, [])))
        state.update({item[1]["label"]: item[0] for item in layout[1][2]})
        break
    assert "menu" in state, "Tray icon did not register"
    click("Hide")
    GLib.timeout_add(800, guard(show))


def show():
    assert (str(state["window"]), "minimized") in events, "Hide did not minimize the test window"
    assert tray_status() == "Active", "Minimizing removed the running app's tray icon"
    events.clear()
    click("Show")
    GLib.timeout_add(800, guard(verify))


def verify():
    assert any(window == str(state["window"]) and status != "minimized" for window, status in events), "Show did not restore the test window"
    windows = json.loads(call("org.gnome.Shell", tray.WINDOW_PATH, tray.WINDOW_INTERFACE, "List")[0])
    assert any(window["id"] == state["window"] for window in windows), "The original window was replaced"
    events.clear()
    alt_f4()
    GLib.timeout_add(800, guard(verify_background_close))


def verify_background_close():
    assert (str(state["window"]), "minimized") in events, "Alt+F4 did not hide the enabled app"
    windows = json.loads(call("org.gnome.Shell", tray.WINDOW_PATH, tray.WINDOW_INTERFACE, "List")[0])
    assert any(window["id"] == state["window"] for window in windows), "Alt+F4 destroyed the background app"
    assert tray_status() == "Active", "Alt+F4 removed the background app's tray icon"
    click("Show")
    GLib.timeout_add(800, guard(close_normal))


def close_normal():
    entry = tray.GLib.KeyFile()
    entry.load_from_file(str(launcher), tray.GLib.KeyFileFlags.NONE)
    config = json.loads(base64.b64decode(entry.get_string("Desktop Entry", "X-Vicinae-WebApp")))
    config["keepRunning"] = False
    entry.set_string("Desktop Entry", "X-Vicinae-WebApp", base64.b64encode(json.dumps(config).encode()).decode())
    launcher.write_text(entry.to_data()[0])
    state["test_window"].connect("delete-event", lambda *_args: finished.append(True) or False)
    alt_f4()


def activate(app):
    window = Gtk.ApplicationWindow(application=app, title="Web App Tray Test", default_width=350, default_height=150)
    window.add(Gtk.Label(label="Testing tray Hide and Show. This window closes automatically."))
    window.show_all()
    state["test_window"] = window
    refresh()
    GLib.timeout_add(1500, guard(hide))


application.connect("activate", activate)
GLib.timeout_add_seconds(15, lambda: application.quit() or GLib.SOURCE_REMOVE)
try:
    application.run(["tray-integration-test"])
    if not errors and finished:
        entry = tray.GLib.KeyFile()
        entry.load_from_file(str(launcher), tray.GLib.KeyFileFlags.NONE)
        config = json.loads(base64.b64decode(entry.get_string("Desktop Entry", "X-Vicinae-WebApp")))
        config["keepRunning"] = True
        entry.set_string("Desktop Entry", "X-Vicinae-WebApp", base64.b64encode(json.dumps(config).encode()).decode())
        launcher.write_text(entry.to_data()[0])
        for _attempt in range(30):
            refresh()
            if tray_status() == "Passive":
                break
            time.sleep(0.1)
        else:
            raise AssertionError("A background-enabled app still has a visible icon after its last window closed")
finally:
    call("org.gnome.Mutter.RemoteDesktop", keyboard_path, "org.gnome.Mutter.RemoteDesktop.Session", "Stop")
    launcher.unlink(missing_ok=True)
    refresh()
    bus.signal_unsubscribe(subscription)
assert not errors, errors
assert finished, "Tray integration test timed out"
print("PASS: tray Hide/Show and Alt+F4 keep running apps visible; the icon disappears after the last window closes")
