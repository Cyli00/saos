from __future__ import annotations

import json
import math
import os
import shutil
import subprocess
import sys
import time
import urllib.request
import webbrowser
from pathlib import Path
from typing import Any

from saos import client, config, jobs
from saos.protocol import ErrorCode, SaosError, write_json

START_TIMEOUT_S = 15.0
SEEN_WITHIN_S = 6.0
HIDDEN_SEEN_WITHIN_S = 90.0
CHROME_FLAGS = ("--disable-background-timer-throttling", "--disable-renderer-backgrounding", "--disable-backgrounding-occluded-windows")
FOREGROUND_WAIT_S = 15.0
OPENING_S = 20.0
RECONNECT_WAIT_S = 4.0
OPENED_FILE = "ui-opened.json"
WINDOW_SIZE = (1600, 900)
CHROME_SUBPATH = Path("Google") / "Chrome" / "Application" / "chrome.exe"


_DIRECT = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _responding(state: dict[str, Any]) -> bool:
    req = urllib.request.Request(f"http://127.0.0.1:{state['port']}/api/ping", headers={"X-Saos-Token": state["token"]})
    try:
        with _DIRECT.open(req, timeout=2) as resp:
            return json.loads(resp.read()).get("ok") is True
    except (OSError, ValueError):
        return False


def _shutdown_server(state: dict[str, Any]) -> None:
    req = urllib.request.Request(
        f"http://127.0.0.1:{state['port']}/api/shutdown",
        data=b"{}",
        method="POST",
        headers={"X-Saos-Token": state["token"], "Content-Type": "application/json"},
    )
    try:
        with _DIRECT.open(req, timeout=2):
            pass
    except OSError:
        pass
    pid = int(state.get("pid", 0))
    deadline = time.monotonic() + 3.0
    while pid > 0 and client.pid_alive(pid) and time.monotonic() < deadline:
        time.sleep(0.05)


def ensure_server() -> dict[str, Any]:
    from saos.ui import server

    current_sha = config.code_sha256()
    state = server.read_state()
    if state and client.pid_alive(int(state.get("pid", 0))) and _responding(state):
        if state.get("code_sha256") == current_sha:
            return {**state, "reused": True}
        _shutdown_server(state)
    server.state_file().unlink(missing_ok=True)
    config.daemon_dir().mkdir(parents=True, exist_ok=True)
    log_fh = (config.daemon_dir() / "ui.log").open("ab")
    try:
        kwargs = dict(stdin=subprocess.DEVNULL, stdout=log_fh, stderr=log_fh, cwd=str(config.saos_home()), close_fds=True,
                      env={**os.environ, "SAOS_HOME": str(config.saos_home())})
        cmd = [sys.executable, "-m", "saos", "ui", "serve"]
        if sys.platform != "win32":
            proc = subprocess.Popen(cmd, start_new_session=True, **kwargs)
        else:
            flags = client._CREATE_NO_WINDOW | client._CREATE_NEW_PROCESS_GROUP
            try:
                proc = subprocess.Popen(cmd, creationflags=flags | client._CREATE_BREAKAWAY_FROM_JOB, **kwargs)
            except OSError:
                proc = subprocess.Popen(cmd, creationflags=flags, **kwargs)
    finally:
        log_fh.close()
    deadline = time.monotonic() + START_TIMEOUT_S
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise SaosError(ErrorCode.INTERNAL_ERROR, f"saos ui exited with code {proc.returncode}; see {config.daemon_dir() / 'ui.log'}")
        state = server.read_state()
        if state and _responding(state):
            return {**state, "reused": False}
        time.sleep(0.2)
    raise SaosError(ErrorCode.DAEMON_TIMEOUT, f"saos ui did not start within {START_TIMEOUT_S:.0f} s")


def _chrome() -> str | None:
    found = shutil.which("chrome")
    if found:
        return found
    roots = [os.environ.get(k) for k in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA")]
    return next((str(Path(r) / CHROME_SUBPATH) for r in roots if r and (Path(r) / CHROME_SUBPATH).is_file()), None)


def _seen(state: dict[str, Any]) -> tuple[dict[str, float], set[str]] | None:
    req = urllib.request.Request(f"http://127.0.0.1:{state['port']}/api/ping", headers={"X-Saos-Token": state["token"]})
    try:
        with _DIRECT.open(req, timeout=2) as resp:
            result = json.loads(resp.read())["result"]
            return result.get("seen_s") or {}, set(result.get("hidden") or ())
    except (OSError, ValueError, KeyError):
        return None


def ensure_window(job_id: str, *, gate: bool = False) -> dict[str, Any] | None:
    from saos.ui import server

    if os.environ.get("SAOS_UI") == "0":
        return None
    if not gate and job_id in server.closed_jobs():
        return None
    if jobs.mode_of(config.jobs_dir() / job_id) == "autonomous":
        return None
    state = server.read_state()
    polled = _seen(state) if state and client.pid_alive(int(state.get("pid", 0))) else None
    if polled is not None:
        seen, hidden = polled
        if seen.get(job_id, math.inf) <= (HIDDEN_SEEN_WITHIN_S if job_id in hidden else SEEN_WITHIN_S):
            return {"window": "raised" if _raise_window(job_id) else "open"} if gate else None
    elif job_id in _opened() and job_id not in server.closed_jobs():
        state = ensure_server()
        deadline = time.monotonic() + RECONNECT_WAIT_S
        while time.monotonic() < deadline:
            again = _seen(state)
            if again is not None and job_id in again[0]:
                return None
            time.sleep(0.3)
    if job_id not in server.closed_jobs() and time.time() - float(_opened().get(job_id, 0)) < OPENING_S:
        return None
    return open_window(job_id, activate=False)


def window_open(job_id: str) -> bool:
    from saos.ui import server

    if os.environ.get("SAOS_UI") == "0":
        return False
    state = server.read_state()
    polled = _seen(state) if state and client.pid_alive(int(state.get("pid", 0))) else None
    if polled is not None:
        seen, hidden = polled
        if seen.get(job_id, math.inf) <= (HIDDEN_SEEN_WITHIN_S if job_id in hidden else SEEN_WITHIN_S):
            return True
    return job_id not in server.closed_jobs() and time.time() - float(_opened().get(job_id, 0)) < OPENING_S


def _raise_window(job_id: str) -> bool:
    if sys.platform != "win32":
        return False
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    title = f"saos · {job_id}"
    found: list[int] = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def visit(hwnd, _):
        length = user32.GetWindowTextLengthW(hwnd)
        if length and user32.IsWindowVisible(hwnd):
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buf, length + 1)
            if buf.value == title or buf.value.startswith(title + " "):
                found.append(hwnd)
        return True

    user32.EnumWindows(visit, 0)
    flags = 0x0001 | 0x0002 | 0x0010
    for hwnd in found:
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, 4)
        user32.SetWindowPos(hwnd, -1, 0, 0, 0, 0, flags)
        user32.SetWindowPos(hwnd, -2, 0, 0, 0, 0, flags)
    return bool(found)


def notify(job_id: str, message: str) -> dict[str, Any]:
    job = jobs.get_job(job_id)
    if not message.strip():
        raise SaosError(ErrorCode.BAD_ARGS, "--message must say what the user should look at or answer")
    state = ensure_server()
    body = json.dumps({"job": job.id, "message": message}).encode("utf-8")
    req = urllib.request.Request(f"http://127.0.0.1:{state['port']}/api/notice?job={job.id}", data=body, method="POST",
                                 headers={"X-Saos-Token": state["token"], "Content-Type": "application/json"})
    with _DIRECT.open(req, timeout=5) as resp:
        notice = json.loads(resp.read())["result"]["notice"]
    window = None if os.environ.get("SAOS_UI") == "0" else ensure_window(job.id, gate=True)
    return {"job": job.id, "notice": notice, "window": window}


def _opened() -> dict[str, float]:
    try:
        return json.loads((config.daemon_dir() / OPENED_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _foreground() -> int:
    if sys.platform != "win32":
        return 0
    import ctypes

    return int(ctypes.windll.user32.GetForegroundWindow() or 0)


def _keep_focus(before: int, wait: float = FOREGROUND_WAIT_S) -> bool:
    if sys.platform != "win32" or not before:
        return False
    import ctypes

    user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline:
        now = user32.GetForegroundWindow()
        if now and now != before:
            thread = user32.GetWindowThreadProcessId(now, None)
            me = kernel32.GetCurrentThreadId()
            user32.AttachThreadInput(me, thread, True)
            try:
                user32.SetForegroundWindow(before)
            finally:
                user32.AttachThreadInput(me, thread, False)
            if int(user32.GetForegroundWindow() or 0) != before:
                user32.ShowWindow(now, 6)
                time.sleep(0.3)
                user32.ShowWindow(now, 4)
            return int(user32.GetForegroundWindow() or 0) == before
        time.sleep(0.05)
    return False


def _guard_focus(before: int) -> None:
    flags = client._CREATE_NO_WINDOW | client._CREATE_NEW_PROCESS_GROUP
    cmd = [sys.executable, "-c", f"from saos.ui import _keep_focus; _keep_focus({int(before)})"]
    try:
        subprocess.Popen(cmd, creationflags=flags | client._CREATE_BREAKAWAY_FROM_JOB, stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True)
    except OSError:
        subprocess.Popen(cmd, creationflags=flags, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True)


TABS = ("layout", "spot", "fan", "field", "mtf", "detectors", "metrics", "rounds", "starts")


def _ids(value: str | None, label: str) -> list[str] | None:
    if value is None:
        return None
    items = [v.strip() for v in value.split(",") if v.strip()]
    if not items or len(set(items)) != len(items):
        raise SaosError(ErrorCode.BAD_ARGS, f"{label} must be a comma-separated list without repeats")
    return items


def configure(job: jobs.Job, *, tabs: str | None = None, metrics: str | None = None, reset: bool = False) -> dict[str, Any] | None:
    current = None if reset else job.read_state().get("ui")
    chosen_tabs, chosen_metrics = _ids(tabs, "--tabs"), _ids(metrics, "--metrics")
    if chosen_tabs is None and chosen_metrics is None:
        if reset:
            job.update_state(ui=None)
        return current
    if chosen_tabs is not None:
        unknown = [t for t in chosen_tabs if t not in TABS]
        if unknown:
            raise SaosError(ErrorCode.BAD_ARGS, f"unknown tab(s) {unknown}; choose from {list(TABS)}")
    if chosen_metrics is not None:
        from saos import demand

        try:
            d = demand.load_job(job.root)
        except SaosError:
            d = None
        if d is not None:
            known = {e["id"] for s in demand.SECTIONS for e in d.get(s) or []}
            missing = [m for m in chosen_metrics if m not in known]
            if missing:
                raise SaosError(ErrorCode.BAD_ARGS, f"--metrics names items not in the demand: {missing}", {"known": sorted(known)})
    ui = dict(current or {})
    if chosen_tabs is not None:
        ui["tabs"] = chosen_tabs
    if chosen_metrics is not None:
        ui["metrics"] = chosen_metrics
        tabs_now = ui.get("tabs")
        if tabs_now is not None and "metrics" not in tabs_now:
            at = tabs_now.index("rounds") if "rounds" in tabs_now else len(tabs_now)
            ui["tabs"] = [*tabs_now[:at], "metrics", *tabs_now[at:]]
    job.update_state(ui=ui)
    return ui


def open_window(job_id: str, *, window: bool = True, activate: bool = True, tab: str | None = None) -> dict[str, Any]:
    job = jobs.get_job(job_id)
    if tab is not None and tab not in TABS:
        raise SaosError(ErrorCode.BAD_ARGS, f"--tab must be one of {list(TABS)}")
    state = ensure_server()
    url = f"http://127.0.0.1:{state['port']}/?job={job.id}&t={state['token']}" + (f"&tab={tab}" if tab else "")
    opened, guarded = None, False
    if window:
        chrome = _chrome()
        if chrome:
            profile = config.daemon_dir() / "ui-chrome"
            before = 0 if activate else _foreground()
            subprocess.Popen([chrome, f"--app={url}", f"--window-size={WINDOW_SIZE[0]},{WINDOW_SIZE[1]}", f"--user-data-dir={profile}",
                              "--no-first-run", "--no-default-browser-check", *CHROME_FLAGS], close_fds=True)
            opened = "chrome-app"
            if before:
                _guard_focus(before)
                guarded = True
        elif webbrowser.open(url):
            opened = "browser"
        if opened:
            write_json(config.daemon_dir() / OPENED_FILE, {**_opened(), job.id: time.time()})
    out = {"job": job.id, "url": url, "pid": state["pid"], "server_reused": state["reused"], "window": opened}
    if guarded:
        out["focus_guard"] = True
    return out
