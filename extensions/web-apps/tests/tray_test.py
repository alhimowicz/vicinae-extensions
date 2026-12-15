"""Run with python3 tests/tray_test.py; no display or running browser needed."""
import base64
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import MagicMock, patch

os.environ["GSETTINGS_BACKEND"] = "memory"


spec = importlib.util.spec_from_file_location("webapp_tray", Path(__file__).parents[1] / "assets/webapp-tray.py")
tray = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tray)


class TrayTests(unittest.TestCase):
    def test_tray_icons_require_background_mode_and_running_windows(self):
        gtk, indicator = MagicMock(), MagicMock()
        indicator.Indicator.new.side_effect = lambda *_args: MagicMock()
        application = tray.WebAppTray(gtk, indicator)
        apps = {
            "enabled": {"id": "enabled", "name": "Enabled", "icon": "web-browser", "wm_class": "chrome-enabled", "keepRunning": True},
            "ordinary": {"id": "ordinary", "name": "Ordinary", "icon": "web-browser", "wm_class": "chrome-ordinary", "keepRunning": False},
        }
        with patch.object(tray, "read_launchers", return_value=apps), \
             patch.object(application, "get_dbus_connection", return_value=None), patch.object(tray, "bus_call") as call:
            call.return_value = tray.GLib.Variant("(s)", ("[]",))
            application.refresh()
            self.assertEqual(application.apps, {})
            self.assertEqual(application.icons, {})
            windows = [{"wm_class": "chrome-enabled", "minimized": True}, {"wm_class": "chrome-ordinary"}]
            call.return_value = tray.GLib.Variant("(s)", (json.dumps(windows),))
            application.refresh()
            self.assertEqual(list(application.apps), ["enabled"])
            self.assertEqual(list(application.icons), ["enabled"])
            apps["enabled"]["keepRunning"] = False
            apps["ordinary"]["keepRunning"] = True
            application.refresh()
            self.assertEqual(list(application.apps), ["ordinary"])
            application.icons["enabled"].set_status.assert_called_with(indicator.IndicatorStatus.PASSIVE)
            application.icons["ordinary"].set_status.assert_called_with(indicator.IndicatorStatus.ACTIVE)
            call.return_value = tray.GLib.Variant("(s)", ("[]",))
            application.refresh()
            self.assertEqual(application.apps, {})
            application.icons["ordinary"].set_status.assert_called_with(indicator.IndicatorStatus.PASSIVE)
            call.return_value = tray.GLib.Variant("(s)", (json.dumps(windows),))
            application.refresh()
            self.assertEqual(list(application.apps), ["ordinary"])
            application.icons["ordinary"].set_status.assert_called_with(indicator.IndicatorStatus.ACTIVE)
            call.side_effect = tray.GLib.Error("Window service unavailable")
            application.refresh()
            self.assertEqual(application.apps, {})
            application.icons["ordinary"].set_status.assert_called_with(indicator.IndicatorStatus.PASSIVE)

    def test_launcher_validation_and_matching(self):
        with tempfile.TemporaryDirectory() as directory:
            app_id = "com.google.Chrome.vicinae.a" + "f" * 24
            path = Path(directory) / (app_id + ".desktop")
            metadata = base64.b64encode(json.dumps({"id": app_id, "name": "Gmail"}).encode()).decode()
            path.write_text("[Desktop Entry]\nType=Application\nName=Gmail\nExec=unused\nIcon=/tmp/gmail.png\n"
                            "StartupWMClass=chrome-mail.google.com__-Default\nX-Vicinae-WebApp=" + metadata + "\n")
            (Path(directory) / ("io.vicinae.webapp.a" + "e" * 24 + ".desktop")).write_text("incomplete")
            (Path(directory) / "unrelated.desktop").write_text(path.read_text())
            apps = tray.read_launchers(directory)
            self.assertEqual(list(apps), [app_id])
            app = apps[app_id]
            windows = [
                {"id": 1, "wm_class": "chrome-mail.google.com__-Default"},
                {"id": 2, "wm_class": "google-chrome"},
                {"id": 3, "wm_class_instance": app_id},
                {"id": 4, "wm_class": "chrome-mail.google.com__-Profile_1"},
            ]
            self.assertEqual([window["id"] for window in tray.matching_windows(app, windows)], [1, 3])
            prefixed = "com.google.Chrome.flextop.chrome-mail.google.com__-Default"
            path.write_text(path.read_text().replace("StartupWMClass=chrome-mail.google.com__-Default", "StartupWMClass=" + prefixed))
            app = tray.read_launchers(directory)[app_id]
            windows += [{"id": 5, "wm_class": prefixed},
                        {"id": 6, "wm_class": "com.google.Chrome.flextop.chrome-mail.google.com__-Profile_1"},
                        {"id": 7, "wm_class": "com.brave.Browser.flextop.chrome-mail.google.com__-Default"}]
            self.assertEqual([window["id"] for window in tray.matching_windows(app, windows)], [1, 3, 5])
            old_app = {**app, "wm_class": "chrome-mail.google.com__-Default"}
            self.assertEqual([window["id"] for window in tray.matching_windows(old_app, windows)], [1, 3, 5])
            path.write_text(path.read_text().replace(metadata, base64.b64encode(b'{"id":"other","name":"Fake"}').decode()))
            self.assertEqual(tray.read_launchers(directory), {})

    def test_prefix_compatibility_respects_native_and_borderless_identities(self):
        with tempfile.TemporaryDirectory() as directory:
            app_id = "io.vicinae.webapp.a" + "a" * 24
            path = Path(directory) / (app_id + ".desktop")
            config = {"id": app_id, "name": "Example", "browser": {"flatpakId": "com.brave.Browser"}}
            def load():
                metadata = base64.b64encode(json.dumps(config).encode()).decode()
                path.write_text("[Desktop Entry]\nIcon=web-browser\nStartupWMClass=chrome-example.com__-Default\nX-Vicinae-WebApp=" + metadata + "\n")
                return tray.read_launchers(directory)[app_id]
            windows = [{"id": 1, "wm_class": "chrome-example.com__-Default"},
                       {"id": 2, "wm_class": "com.brave.Browser.flextop.chrome-example.com__-Default"},
                       {"id": 3, "wm_class": "com.google.Chrome.flextop.chrome-example.com__-Default"}]
            self.assertEqual([w["id"] for w in tray.matching_windows(load(), windows)], [1, 2])
            config["browser"] = {"id": "custom"}
            self.assertEqual([w["id"] for w in tray.matching_windows(load(), windows)], [1])
            config["browser"] = {"flatpakId": "com.brave.Browser"}
            config["frameless"] = True
            self.assertEqual([w["id"] for w in tray.matching_windows(load(), windows)], [1])

    def test_shortcut_setup_is_reversible_and_preserves_unrelated_shortcuts(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(tray, "close_shortcut_state", return_value=Path(directory) / "shortcut.json"):
            windows, media, shortcut = tray.close_settings()
            windows.set_strv("close", ["<Alt>F4", "<Super>q"])
            media.set_strv("custom-keybindings", ["/example/other/"])
            tray.configure_close_shortcut()
            tray.configure_close_shortcut()
            self.assertEqual(windows.get_strv("close"), ["<Super>q"])
            self.assertEqual(media.get_strv("custom-keybindings"), ["/example/other/", tray.CLOSE_SHORTCUT_PATH])
            self.assertEqual(shortcut.get_string("binding"), "<Alt>F4")
            self.assertEqual(tray.GLib.shell_parse_argv(shortcut.get_string("command"))[1][-1], "--close")
            tray.restore_close_shortcut()
            self.assertEqual(windows.get_strv("close"), ["<Alt>F4", "<Super>q"])
            self.assertEqual(media.get_strv("custom-keybindings"), ["/example/other/"])
            self.assertEqual(shortcut.get_string("command"), "")
            self.assertFalse(tray.close_shortcut_state().exists())

    def test_shortcut_restore_preserves_new_user_bindings_and_rejects_conflicts(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(tray, "close_shortcut_state", return_value=Path(directory) / "shortcut.json"):
            windows, media, shortcut = tray.close_settings()
            windows.set_strv("close", ["<Alt>F4"])
            shortcut.reset("command")
            tray.configure_close_shortcut()
            windows.set_strv("close", ["<Super>w"])
            tray.restore_close_shortcut()
            self.assertEqual(windows.get_strv("close"), ["<Super>w", "<Alt>F4"])
            shortcut.set_string("command", "user-custom-command")
            with self.assertRaisesRegex(RuntimeError, "another command"):
                tray.configure_close_shortcut()
            self.assertFalse(tray.close_shortcut_state().exists())
            self.assertEqual(shortcut.get_string("command"), "user-custom-command")
            shortcut.reset("command")

    def test_close_only_hides_matching_enabled_normal_windows(self):
        apps = {"test": {"id": "test", "wm_class": "chrome-test-Default", "keepRunning": True}}
        focused = {"id": 42, "wm_class": "chrome-test-Default", "has_focus": True, "canminimize": True, "window_type": 0}
        with patch.object(tray, "read_launchers", return_value=apps), patch.object(tray, "bus_call") as call:
            def dispatch(window):
                call.reset_mock()
                call.return_value = tray.GLib.Variant("(s)", (json.dumps(window),))
                tray.close_or_hide(None)
                return call.call_args.args[4]
            self.assertEqual(dispatch(focused), "Minimize")
            self.assertEqual(dispatch({**focused, "wm_class": "ordinary-editor"}), "Close")
            self.assertEqual(dispatch({**focused, "window_type": 3}), "Close")
            self.assertEqual(dispatch({**focused, "canminimize": False}), "Close")
            apps["test"]["keepRunning"] = False
            self.assertEqual(dispatch(focused), "Close")

    def test_closing_vicinae_never_closes_its_previous_window(self):
        with patch.object(tray, "bus_call") as call, patch.object(tray.subprocess, "run") as run:
            call.return_value = tray.GLib.Variant("(s)", (json.dumps({"id": 42, "has_focus": False}),))
            tray.close_or_hide(None)
            self.assertEqual(call.call_count, 1)
            self.assertEqual(run.call_args.args[0], ["vicinae", "close"])
            call.return_value = tray.GLib.Variant("(s)", ("null",))
            run.reset_mock()
            tray.close_or_hide(None)
            run.assert_not_called()

    def test_missing_window_service_restores_native_alt_f4(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(tray, "close_shortcut_state", return_value=Path(directory) / "shortcut.json"):
            windows, media, shortcut = tray.close_settings()
            windows.set_strv("close", ["<Alt>F4"])
            shortcut.reset("command")
            tray.configure_close_shortcut()
            error = tray.GLib.Error("Window service unavailable")
            with patch.object(tray.sys, "argv", ["webapp-tray.py", "--close"]), \
                 patch.object(tray.Gio, "bus_get_sync", return_value=None), \
                 patch.object(tray, "close_or_hide", side_effect=error), patch.object(tray, "bus_call"):
                with self.assertRaises(tray.GLib.Error):
                    tray.main()
            self.assertEqual(windows.get_strv("close"), ["<Alt>F4"])
            self.assertNotIn(tray.CLOSE_SHORTCUT_PATH, media.get_strv("custom-keybindings"))

    def test_autostart_preserves_exec_arguments(self):
        python = '/tmp/Python "interpreter"/python3'
        script = '/tmp/apps $USER `literal` \\ 100%/tray.py'
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "webapp-tray.desktop"
            path.write_text(tray.autostart_entry(python, script))
            subprocess.run(["desktop-file-validate", str(path)], check=True, capture_output=True)
            entry = tray.GLib.KeyFile()
            entry.load_from_file(str(path), tray.GLib.KeyFileFlags.NONE)
            command = entry.get_string("Desktop Entry", "Exec").replace("%%", "%")
            self.assertEqual(tray.GLib.shell_parse_argv(command)[1], [python, script])


if __name__ == "__main__":
    unittest.main()
