from __future__ import annotations

import importlib.util
import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

PROJECT_ROOT = Path(__file__).resolve().parents[3]
COMMON_PY = PROJECT_ROOT / "common" / "python"
WINDOWS_PY = PROJECT_ROOT / "windows" / "python"
if str(COMMON_PY) not in sys.path:
    sys.path.insert(0, str(COMMON_PY))


def _load_windows_app_inventory():
    path = WINDOWS_PY / "app_inventory.py"
    spec = importlib.util.spec_from_file_location("win_app_inventory", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


win_app_inventory = _load_windows_app_inventory()


class WindowsAppInventoryTests(unittest.TestCase):
    def setUp(self) -> None:
        win_app_inventory.clear_cache()

    def test_start_apps_parses_bom_json_and_filters_help_files(self) -> None:
        stdout = "\ufeff" + json.dumps([
            {"Name": "Spotify", "AppID": "SpotifyAB.SpotifyMusic!Spotify"},
            {"Name": "7-Zip Help", "AppID": r"C:\Program Files\7-Zip\7-zip.chm"},
            {"Name": "Notepad", "AppID": r"C:\Windows\System32\notepad.exe"},
        ])
        completed = Mock(returncode=0, stdout=stdout)
        with (
            patch.object(win_app_inventory.os, "name", "nt"),
            patch.object(win_app_inventory.subprocess, "run", return_value=completed),
        ):
            apps = win_app_inventory._start_apps()

        names = [a["name"] for a in apps]
        self.assertEqual(names, ["Spotify", "Notepad"])
        self.assertEqual(apps[1]["startup_wm_class"], "notepad.exe")

    def test_list_installed_apps_merges_sources_and_running_status(self) -> None:
        start_entries = [
            {
                "name": "Visual Studio Code",
                "app_id": "VSCode",
                "desktop_id": "VSCode",
                "exec": "",
                "startup_wm_class": "code.exe",
                "source": "start_apps",
                "running": False,
            },
            {
                "name": "Calculator",
                "app_id": "Microsoft.WindowsCalculator!App",
                "desktop_id": "Microsoft.WindowsCalculator!App",
                "exec": "",
                "startup_wm_class": "",
                "source": "start_apps",
                "running": False,
            },
        ]
        registry_entries = [
            {
                "name": "Visual Studio Code",
                "app_id": r"C:\Users\me\Code.exe",
                "desktop_id": "code.exe",
                "exec": r"C:\Users\me\Code.exe",
                "startup_wm_class": "code.exe",
                "source": "registry",
                "running": False,
            },
            {
                "name": "7-Zip",
                "app_id": r"C:\Program Files\7-Zip\7zFM.exe",
                "desktop_id": "7zfm.exe",
                "exec": r"C:\Program Files\7-Zip\7zFM.exe",
                "startup_wm_class": "7zfm.exe",
                "source": "registry",
                "running": False,
            },
        ]
        running_entries = [
            {
                "name": "Code",
                "app_id": "Code.exe",
                "desktop_id": "code.exe",
                "exec": "",
                "startup_wm_class": "code.exe",
                "source": "running",
                "running": True,
                "pid": 4321,
            },
            {
                "name": "CustomTool",
                "app_id": "CustomTool.exe",
                "desktop_id": "customtool.exe",
                "exec": "",
                "startup_wm_class": "customtool.exe",
                "source": "running",
                "running": True,
                "pid": 9999,
            },
        ]

        with (
            patch.object(win_app_inventory, "_start_apps", return_value=start_entries),
            patch.object(win_app_inventory, "_registry_app_paths", return_value=registry_entries),
            patch.object(win_app_inventory, "_running_window_apps", return_value=running_entries),
        ):
            apps = win_app_inventory.list_installed_apps(include_running=True, refresh=True)

        by_name = {a["name"]: a for a in apps}
        self.assertIn("7-Zip", by_name)
        self.assertIn("Calculator", by_name)
        self.assertIn("Visual Studio Code", by_name)
        self.assertIn("CustomTool", by_name)
        self.assertEqual(by_name["Visual Studio Code"]["exec"], r"C:\Users\me\Code.exe")
        self.assertTrue(by_name["Visual Studio Code"]["running"])
        self.assertEqual(by_name["Visual Studio Code"]["pid"], 4321)
        self.assertFalse(by_name["Calculator"]["running"])

    def test_start_menu_fallback_runs_only_when_start_apps_empty(self) -> None:
        fallback = [
            {
                "name": "Git Bash",
                "app_id": r"C:\ProgramData\...\Git Bash.lnk",
                "desktop_id": "git bash",
                "exec": r"C:\ProgramData\...\Git Bash.lnk",
                "startup_wm_class": "",
                "source": "start_menu",
                "running": False,
            }
        ]
        with (
            patch.object(win_app_inventory, "_start_apps", return_value=[]),
            patch.object(win_app_inventory, "_registry_app_paths", return_value=[]),
            patch.object(win_app_inventory, "_start_menu_shortcuts", return_value=fallback),
            patch.object(win_app_inventory, "_running_window_apps", return_value=[]),
        ):
            apps = win_app_inventory.list_installed_apps(include_running=False, refresh=True)

        self.assertEqual(len(apps), 1)
        self.assertEqual(apps[0]["name"], "Git Bash")

    def test_get_app_inventory_truncates_to_50(self) -> None:
        many = [{"name": f"App {i:02d}"} for i in range(65)]
        with patch.object(win_app_inventory, "list_installed_apps", return_value=many):
            names = win_app_inventory.get_app_inventory()
        self.assertEqual(len(names), 50)


class ActuatorAndToolTests(unittest.TestCase):
    def test_actuator_list_apps_uses_windows_native_when_cua_absent(self) -> None:
        from computer_use import actuator

        expected = [{"name": "Notepad", "app_id": "notepad.exe", "source": "start_apps"}]
        with (
            patch.object(actuator, "_cua_backend", return_value=None),
            patch.object(actuator, "_linux_module", return_value=None),
            patch.object(actuator, "IS_WINDOWS", True),
            patch.object(actuator, "_windows_list_apps", return_value=expected) as win_mock,
        ):
            apps = actuator.list_apps()

        self.assertEqual(apps, expected)
        win_mock.assert_called_once_with(include_running=True, refresh=False)

    def test_actuator_list_apps_falls_back_when_cua_fails(self) -> None:
        from computer_use import actuator

        bad_backend = Mock()
        bad_backend.list_apps.side_effect = RuntimeError("cua down")
        expected = [{"name": "Calculator", "app_id": "calc", "source": "start_apps"}]
        with (
            patch.object(actuator, "_cua_backend", return_value=bad_backend),
            patch.object(actuator, "_linux_module", return_value=None),
            patch.object(actuator, "IS_WINDOWS", True),
            patch.object(actuator, "_windows_list_apps", return_value=expected),
        ):
            apps = actuator.list_apps()

        self.assertEqual(apps, expected)

    def test_list_apps_tool_works_even_in_native_mode_and_filters(self) -> None:
        from computer_use import backends
        from computer_use.tools import list_apps_tool

        sample_apps = [
            {"name": "Google Chrome", "desktop_id": "chrome", "startup_wm_class": "chrome.exe", "running": True},
            {"name": "Notepad", "desktop_id": "notepad", "startup_wm_class": "notepad.exe", "running": False},
        ]
        with (
            patch.dict("os.environ", {"BLINKY_COMPUTER_USE_BACKEND": "native"}),
            patch("computer_use.actuator.list_apps", return_value=sample_apps),
            patch("computer_use.actuator.backend_name", return_value="native"),
        ):
            backends.reset_backend()
            all_res = list_apps_tool()
            filtered_res = list_apps_tool(query="chrome")
            running_res = list_apps_tool(running_only=True)

        self.assertTrue(all_res.success)
        self.assertEqual(all_res.tool, "list_apps")
        self.assertEqual(all_res.details["count"], 2)
        self.assertIn("Google Chrome (running)", all_res.message)
        self.assertIn("Notepad", all_res.message)

        self.assertTrue(filtered_res.success)
        self.assertEqual(filtered_res.details["count"], 1)
        self.assertEqual(filtered_res.details["apps"][0]["name"], "Google Chrome")

        self.assertTrue(running_res.success)
        self.assertEqual(running_res.details["count"], 1)
        self.assertEqual(running_res.details["apps"][0]["name"], "Google Chrome")

    def test_list_apps_tool_running_only_cross_references_windows_when_flag_absent(self) -> None:
        from computer_use.tools import list_apps_tool

        linux_style_apps = [
            {"name": "Firefox", "desktop_id": "firefox", "startup_wm_class": "firefox"},
            {"name": "GIMP", "desktop_id": "gimp", "startup_wm_class": "gimp"},
        ]
        open_windows = [{"title": "Mozilla Firefox", "process": "firefox"}]
        with (
            patch("computer_use.actuator.list_apps", return_value=linux_style_apps),
            patch("computer_use.actuator.list_windows", return_value=open_windows),
            patch("computer_use.actuator.backend_name", return_value="hyprland"),
        ):
            res = list_apps_tool(running_only=True)

        self.assertTrue(res.success)
        self.assertEqual(res.details["count"], 1)
        self.assertEqual(res.details["apps"][0]["name"], "Firefox")


class RoutingAndLoopTests(unittest.TestCase):
    def test_positive_app_list_queries_route_to_list_apps_tool(self) -> None:
        from computer_use.agent import try_run_agent_action
        from computer_use.dedicated_routes import resolve_dedicated_request
        from computer_use.tools import ToolResult
        from computer_use.vercel_engine import should_route

        prompts = [
            "list apps",
            "list all apps",
            "read all apps currently on device",
            "read all apps on windows",
            "show installed apps on desktop",
            "what apps are currently on this device?",
            "what apps are installed on my PC?",
            "get all applications on my computer",
        ]
        for q in prompts:
            route = resolve_dedicated_request(q)
            self.assertIsNotNone(route, f"Expected dedicated route for: {q}")
            self.assertEqual(route["kind"], "legacy", f"Wrong route kind for: {q}")
            self.assertFalse(should_route(q), f"vercel_engine should yield for: {q}")
            with patch("computer_use.agent.list_apps_tool", return_value=ToolResult(True, "list_apps", "Found 1 app(s)", {"apps": [], "count": 1})) as m:
                res = try_run_agent_action(q)
            self.assertIsNotNone(res, f"Expected try_run_agent_action result for: {q}")
            m.assert_called_once_with(running_only=False)

    def test_running_apps_queries_pass_running_only_true(self) -> None:
        from computer_use.agent import try_run_agent_action
        from computer_use.dedicated_routes import resolve_dedicated_request
        from computer_use.tools import ToolResult

        for q in ("list running apps", "what apps are currently running?", "show active applications"):
            route = resolve_dedicated_request(q)
            self.assertEqual(route, {"kind": "legacy", "query": q.rstrip("?")})
            with patch("computer_use.agent.list_apps_tool", return_value=ToolResult(True, "list_apps", "Found 1 running app(s)", {"apps": [], "count": 1})) as m:
                res = try_run_agent_action(q)
            self.assertIsNotNone(res)
            m.assert_called_once_with(running_only=True)

    def test_list_windows_still_routes_to_list_windows_tool(self) -> None:
        from computer_use.agent import try_run_agent_action
        from computer_use.dedicated_routes import resolve_dedicated_request
        from computer_use.tools import ToolResult

        for q in ("list windows", "show open windows", "what windows are open?"):
            route = resolve_dedicated_request(q)
            self.assertIsNotNone(route)
            self.assertEqual(route["kind"], "legacy")
            with patch("computer_use.agent.list_windows_tool", return_value=ToolResult(True, "list_windows", "Found 2 windows.", {"windows": [], "count": 2})) as m:
                res = try_run_agent_action(q)
            self.assertIsNotNone(res)
            m.assert_called_once_with()

    def test_negative_queries_do_not_match_list_apps(self) -> None:
        from computer_use.agent import LIST_APPS_RE

        non_matches = [
            "what apps are best for video editing",
            "how do I install apps on windows",
            "open Spotify",
            "click apps button",
            "inspect vscode app",
        ]
        for q in non_matches:
            self.assertIsNone(LIST_APPS_RE.match(q), f"Should not match LIST_APPS_RE: {q}")

    def test_execute_dedicated_request_runs_list_apps(self) -> None:
        from computer_use.dedicated_routes import execute_dedicated_request, resolve_dedicated_request
        from computer_use.tools import ToolResult

        route = resolve_dedicated_request("read all apps currently on device")
        self.assertEqual(route, {"kind": "legacy", "query": "read all apps currently on device"})
        fake_result = ToolResult(
            True,
            "list_apps",
            "Found 2 app(s) on this device:\n- Calculator\n- Notepad",
            {"apps": [{"name": "Calculator"}, {"name": "Notepad"}], "count": 2},
        )
        with patch("computer_use.agent.list_apps_tool", return_value=fake_result):
            res = execute_dedicated_request(route)

        self.assertIsNotNone(res)
        self.assertTrue(res.success)
        self.assertEqual(res.tool, "list_apps")
        self.assertEqual(res.details["count"], 2)

    def test_main_run_executes_list_apps_without_screen_capture(self) -> None:
        import types
        from computer_use.tools import ToolResult

        fake_modules = {}
        for mod_name in (
            "requests",
            "ollama",
            "groq",
            "google",
            "google.genai",
            "psutil",
            "PIL",
            "PIL.Image",
            "mss",
            "pytesseract",
            "rapidocr_onnxruntime",
        ):
            if mod_name not in sys.modules:
                try:
                    __import__(mod_name)
                except ImportError:
                    fake_modules[mod_name] = types.ModuleType(mod_name)
        if "PIL" in fake_modules and "PIL.Image" in fake_modules:
            fake_modules["PIL"].Image = fake_modules["PIL.Image"]

        fake_result = ToolResult(
            True,
            "list_apps",
            "Found 2 app(s) on this device:\n- Calculator\n- Notepad",
            {"apps": [{"name": "Calculator"}, {"name": "Notepad"}], "count": 2},
        )
        with patch.dict(sys.modules, fake_modules):
            import main

            with (
                patch("computer_use.agent.list_apps_tool", return_value=fake_result),
                patch("main.get_active_window", return_value={"title": "", "process": "", "supported": False}),
                patch("main.get_app_context", return_value=""),
                patch("main.capture_screen", side_effect=AssertionError("screen capture should not run")),
                patch("main.ask_text_model", side_effect=AssertionError("LLM should not run")),
            ):
                res = main.run("what apps are currently on this device?")

        self.assertIn("Calculator", res["summary"])
        self.assertEqual(res["agent_action"]["tool"], "list_apps")
        self.assertEqual(res["agent_action"]["details"]["count"], 2)

    def test_loop_registers_and_dispatches_list_apps(self) -> None:
        from computer_use import loop
        from computer_use.tools import ToolResult

        self.assertIn("list_apps", loop.TOOL_MAP)
        schema_names = {s["name"] for s in loop._essential_tool_schemas()}
        self.assertIn("list_apps", schema_names)

        mock_fn = Mock(return_value=ToolResult(True, "list_apps", "ok", {"apps": [], "count": 0}))
        res = loop._call_tool("list_apps", mock_fn, {"query": "code", "running_only": True})
        self.assertTrue(res.success)
        mock_fn.assert_called_once_with(query="code", running_only=True)


if __name__ == "__main__":
    unittest.main()
