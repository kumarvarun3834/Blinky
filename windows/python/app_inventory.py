"""Windows application discovery and inventory.

Discovers applications installed on Windows via:
1. Windows Start Apps (`Get-StartApps` — Win32 Start Menu + UWP / Microsoft Store apps)
2. Windows Registry `App Paths` (`HKCU` / `HKLM`, 64-bit & 32-bit views)
3. Start Menu `.lnk` shortcuts as a zero-PowerShell fallback when needed
4. Active desktop windows (`computer_use.actuator.list_windows`) to flag running apps
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

from utils.logging import get_logger

LOGGER = get_logger("blinky.windows.app_inventory")

_CACHE_TTL_SEC = 30.0
_CACHE_LOCK = threading.RLock()
_CACHED_APPS: list[dict[str, Any]] | None = None
_CACHED_AT: float = 0.0

_IGNORED_EXTENSIONS = {".chm", ".hlp", ".url", ".txt", ".pdf", ".htm", ".html"}


def _normalize_key(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", name.lower())


def _is_ignored_target(target: str) -> bool:
    lower = target.strip().lower()
    if not lower:
        return False
    return Path(lower).suffix in _IGNORED_EXTENSIONS


def _start_apps() -> list[dict[str, Any]]:
    """Query installed Start Menu & UWP apps via PowerShell Get-StartApps."""
    if os.name != "nt":
        return []
    script = "Get-StartApps | Select-Object Name,AppID | ConvertTo-Json -Compress"
    try:
        completed = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=12,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if completed.returncode != 0 or not completed.stdout.strip():
            return []
        payload = json.loads(completed.stdout.lstrip("\ufeff"))
    except Exception as exc:
        LOGGER.debug("Get-StartApps discovery failed: %s", exc)
        return []

    rows = payload if isinstance(payload, list) else ([payload] if isinstance(payload, dict) else [])
    apps: list[dict[str, Any]] = []
    for item in rows:
        if not isinstance(item, dict):
            continue
        name = str(item.get("Name") or "").strip()
        app_id = str(item.get("AppID") or "").strip()
        if not name or not app_id or _is_ignored_target(app_id):
            continue
        is_exe = app_id.lower().endswith(".exe")
        exec_path = app_id if is_exe and Path(app_id).is_file() else ""
        wm_class = Path(app_id).name.lower() if is_exe else ""
        apps.append(
            {
                "name": name,
                "app_id": app_id,
                "desktop_id": app_id,
                "exec": exec_path,
                "startup_wm_class": wm_class,
                "source": "start_apps",
                "running": False,
            }
        )
    return apps


def _registry_app_paths() -> list[dict[str, Any]]:
    """Read classic Win32 applications registered under Windows App Paths."""
    if os.name != "nt":
        return []
    try:
        import winreg
    except ImportError:
        return []

    apps: list[dict[str, Any]] = []
    subkey_root = r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths"
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
            try:
                root_key = winreg.OpenKey(hive, subkey_root, 0, winreg.KEY_READ | view)
            except OSError:
                continue
            with root_key:
                idx = 0
                while True:
                    try:
                        sub_name = winreg.EnumKey(root_key, idx)
                        idx += 1
                    except OSError:
                        break
                    try:
                        with winreg.OpenKey(root_key, sub_name, 0, winreg.KEY_READ | view) as app_key:
                            raw_val, _ = winreg.QueryValueEx(app_key, "")
                    except OSError:
                        continue
                    exe_path = os.path.expandvars(str(raw_val or "")).strip().strip('"')
                    if not exe_path or not Path(exe_path).is_file():
                        continue
                    exe_name = Path(exe_path).name
                    display = Path(sub_name).stem or Path(exe_name).stem
                    apps.append(
                        {
                            "name": display,
                            "app_id": exe_path,
                            "desktop_id": exe_name.lower(),
                            "exec": exe_path,
                            "startup_wm_class": exe_name.lower(),
                            "source": "registry",
                            "running": False,
                        }
                    )
    return apps


def _start_menu_shortcuts() -> list[dict[str, Any]]:
    """Scan Windows Start Menu shortcut folders as a lightweight fallback."""
    if os.name != "nt":
        return []
    dirs = [
        Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs",
        Path(os.environ.get("ProgramData", r"C:\ProgramData")) / "Microsoft" / "Windows" / "Start Menu" / "Programs",
    ]
    apps: list[dict[str, Any]] = []
    for base in dirs:
        if not base.is_dir():
            continue
        try:
            for lnk in base.rglob("*.lnk"):
                stem = lnk.stem.strip()
                if not stem or "uninstall" in stem.lower():
                    continue
                apps.append(
                    {
                        "name": stem,
                        "app_id": str(lnk),
                        "desktop_id": stem.lower(),
                        "exec": str(lnk),
                        "startup_wm_class": "",
                        "source": "start_menu",
                        "running": False,
                    }
                )
        except OSError as exc:
            LOGGER.debug("Start Menu scan failed for %s: %s", base, exc)
    return apps


def _running_window_apps() -> list[dict[str, Any]]:
    """Return currently open window descriptors via the active actuator."""
    try:
        from computer_use.actuator import list_windows

        windows = list_windows()
    except Exception as exc:
        LOGGER.debug("Running window lookup failed: %s", exc)
        return []

    running: list[dict[str, Any]] = []
    for w in windows:
        if not isinstance(w, dict):
            continue
        proc = str(w.get("process") or w.get("app_id") or "").strip()
        title = str(w.get("title") or "").strip()
        if not proc and not title:
            continue
        name = proc.removesuffix(".exe").removesuffix(".EXE") if proc else title
        running.append(
            {
                "name": name,
                "app_id": proc or title,
                "desktop_id": proc.lower() if proc else title.lower(),
                "exec": "",
                "startup_wm_class": proc.lower(),
                "source": "running",
                "running": True,
                "pid": w.get("pid"),
            }
        )
    return running


def _collect_installed_catalog() -> list[dict[str, Any]]:
    """Collect and deduplicate installed Windows apps across discovery sources."""
    by_key: dict[str, dict[str, Any]] = {}

    # Priority order: start_apps > registry > start_menu (only if start_apps was empty)
    start_entries = _start_apps()
    for entry in start_entries:
        key = _normalize_key(entry["name"]) or entry["app_id"].lower()
        if key and key not in by_key:
            by_key[key] = entry

    for entry in _registry_app_paths():
        key = _normalize_key(entry["name"]) or entry["desktop_id"]
        if not key:
            continue
        existing = by_key.get(key)
        if existing is None:
            by_key[key] = entry
        else:
            # Enrich Start Apps entries with concrete executable path/process when missing
            if not existing.get("exec") and entry.get("exec"):
                existing["exec"] = entry["exec"]
            if not existing.get("startup_wm_class") and entry.get("startup_wm_class"):
                existing["startup_wm_class"] = entry["startup_wm_class"]

    if not start_entries:
        for entry in _start_menu_shortcuts():
            key = _normalize_key(entry["name"])
            if key and key not in by_key:
                by_key[key] = entry

    return sorted(by_key.values(), key=lambda item: item["name"].lower())


def list_installed_apps(*, include_running: bool = True, refresh: bool = False) -> list[dict[str, Any]]:
    """Return all apps currently installed (and optionally running) on Windows."""
    global _CACHED_APPS, _CACHED_AT

    now = time.monotonic()
    with _CACHE_LOCK:
        if not refresh and _CACHED_APPS is not None and (now - _CACHED_AT) < _CACHE_TTL_SEC:
            catalog = [dict(item) for item in _CACHED_APPS]
        else:
            catalog = _collect_installed_catalog()
            _CACHED_APPS = [dict(item) for item in catalog]
            _CACHED_AT = now

    if not include_running:
        return catalog

    running_entries = _running_window_apps()
    if not running_entries:
        return catalog

    by_proc: dict[str, dict[str, Any]] = {}
    by_key: dict[str, dict[str, Any]] = {}
    for app in catalog:
        wm = str(app.get("startup_wm_class") or "").lower()
        if wm:
            by_proc[wm] = app
        key = _normalize_key(str(app.get("name") or ""))
        if key:
            by_key[key] = app

    for run_app in running_entries:
        wm = str(run_app.get("startup_wm_class") or "").lower()
        key = _normalize_key(str(run_app.get("name") or ""))
        matched = (wm and by_proc.get(wm)) or (key and by_key.get(key))
        if matched is not None:
            matched["running"] = True
            if run_app.get("pid") is not None:
                matched["pid"] = run_app["pid"]
        elif key:
            catalog.append(run_app)
            by_key[key] = run_app
            if wm:
                by_proc[wm] = run_app

    return sorted(catalog, key=lambda item: item["name"].lower())


def get_app_inventory(limit: int | None = 50) -> list[str]:
    """Return a sorted list of installed/running Windows app names for LLM context."""
    apps = list_installed_apps(include_running=True)
    names: list[str] = []
    seen: set[str] = set()
    for app in apps:
        name = str(app.get("name") or "").strip()
        if not name:
            continue
        norm = name.lower()
        if norm not in seen:
            seen.add(norm)
            names.append(name)
    if limit is not None and len(names) > limit:
        names = names[:limit]
    if names:
        LOGGER.info("Windows app inventory: %d apps discovered", len(names))
    else:
        LOGGER.debug("Windows app inventory: empty")
    return names


def clear_cache() -> None:
    """Clear the cached Windows app inventory (mainly for tests)."""
    global _CACHED_APPS, _CACHED_AT
    with _CACHE_LOCK:
        _CACHED_APPS = None
        _CACHED_AT = 0.0
