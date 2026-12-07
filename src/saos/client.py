from __future__ import annotations

import ctypes
import json
import logging
import os
import secrets
import signal
import subprocess
import sys
import time
from contextlib import contextmanager
from multiprocessing.connection import Client
from pathlib import Path
from typing import Any

from saos import config
from saos.protocol import ErrorCode, SaosError, decode, encode

DEFAULT_REQUEST_TIMEOUT_S = 600.0
DETACHED_TIMEOUT_S = 7 * 24 * 3600.0
DEFAULT_START_TIMEOUT_S = 120.0
STOP_WAIT_S = 60.0
KILL_TIMEOUT_S = 30.0

log = logging.getLogger("saos.client")

_CREATE_NO_WINDOW = 0x08000000
_CREATE_NEW_PROCESS_GROUP = 0x00000200
_CREATE_BREAKAWAY_FROM_JOB = 0x01000000


if os.name == "nt":
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _kernel32.OpenProcess.restype = ctypes.c_void_p
    _kernel32.OpenProcess.argtypes = (ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong)
    _kernel32.GetExitCodeProcess.argtypes = (ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong))
    _kernel32.CloseHandle.argtypes = (ctypes.c_void_p,)

    class _ProcessEntry(ctypes.Structure):
        _fields_ = [
            ("dwSize", ctypes.c_ulong),
            ("cntUsage", ctypes.c_ulong),
            ("th32ProcessID", ctypes.c_ulong),
            ("th32DefaultHeapID", ctypes.c_void_p),
            ("th32ModuleID", ctypes.c_ulong),
            ("cntThreads", ctypes.c_ulong),
            ("th32ParentProcessID", ctypes.c_ulong),
            ("pcPriClassBase", ctypes.c_long),
            ("dwFlags", ctypes.c_ulong),
            ("szExeFile", ctypes.c_wchar * 260),
        ]

    _kernel32.CreateToolhelp32Snapshot.restype = ctypes.c_void_p
    _kernel32.CreateToolhelp32Snapshot.argtypes = (ctypes.c_ulong, ctypes.c_ulong)
    _kernel32.Process32FirstW.argtypes = (ctypes.c_void_p, ctypes.POINTER(_ProcessEntry))
    _kernel32.Process32NextW.argtypes = (ctypes.c_void_p, ctypes.POINTER(_ProcessEntry))
else:
    _kernel32 = None


def pid_alive(pid: int) -> bool:
    if not 0 < pid < 2**32:
        return False
    if os.name != "nt":
        try:
            os.kill(pid, 0)
            return True
        except ProcessLookupError:
            return False
        except PermissionError:
            return True
        except OSError:
            return False
    handle = _kernel32.OpenProcess(0x1000, False, pid)
    if not handle:
        return ctypes.get_last_error() == 5
    try:
        code = ctypes.c_ulong()
        if not _kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
            return False
        return code.value == 259
    finally:
        _kernel32.CloseHandle(handle)


def process_pids(image: str, parent: int | None = None) -> list[int]:
    if os.name != "nt":
        run = subprocess.run(["ps", "-eo", "pid=,ppid=,comm="], capture_output=True, text=True, check=False)
        found = []
        target = image.lower()
        for line in run.stdout.splitlines():
            parts = line.split(None, 2)
            if len(parts) < 3:
                continue
            try:
                p_id, pp_id = int(parts[0]), int(parts[1])
            except ValueError:
                continue
            comm = Path(parts[2].strip()).name.lower()
            if (parent is None or pp_id == parent) and comm == target:
                found.append(p_id)
        return found
    snapshot = _kernel32.CreateToolhelp32Snapshot(0x2, 0)
    if not snapshot or snapshot == ctypes.c_void_p(-1).value:
        return []
    try:
        entry = _ProcessEntry()
        entry.dwSize = ctypes.sizeof(_ProcessEntry)
        found = []
        ok_ = _kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
        while ok_:
            if (parent is None or entry.th32ParentProcessID == parent) and entry.szExeFile.lower() == image.lower():
                found.append(int(entry.th32ProcessID))
            ok_ = _kernel32.Process32NextW(snapshot, ctypes.byref(entry))
        return found
    finally:
        _kernel32.CloseHandle(snapshot)


def child_pids(parent: int, image: str) -> list[int]:
    return process_pids(image, parent)


def read_state() -> dict[str, Any] | None:
    try:
        return json.loads(config.daemon_state_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _clear_stale_state() -> None:
    config.daemon_state_file().unlink(missing_ok=True)
    config.daemon_authkey_file().unlink(missing_ok=True)


def running_ops(pid: int, home=None) -> list[dict[str, Any]]:
    found = []
    for progress_file in sorted(((home or config.saos_home()) / "jobs").glob("*/progress.json")):
        try:
            progress = json.loads(progress_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if progress.get("status") == "running" and progress.get("daemon_pid") == pid:
            found.append({k: progress.get(k) for k in ("op", "detail", "started", "stage", "updated")} | {"job": progress_file.parent.name})
    return found


QUEUE_WHEN_BUSY = frozenset({"ping", "shutdown"})


def request(op: str, args: dict[str, Any] | None = None, timeout: float = DEFAULT_REQUEST_TIMEOUT_S, *, queue: bool = False) -> Any:
    state = read_state()
    if state is None or not pid_alive(int(state.get("pid", 0))):
        raise SaosError(ErrorCode.DAEMON_NOT_RUNNING, "the daemon is not running; run saos daemon start first")
    if op not in QUEUE_WHEN_BUSY and not queue:
        busy = running_ops(int(state["pid"]))
        if busy:
            raise SaosError(ErrorCode.BUSY, f"the daemon is still running {busy[0]['op']} for job {busy[0]['job']}; it keeps computing. "
                                            "Follow it with saos job show <job> (or saos job cancel <job>) and send this request when it is done",
                            {"running": busy, "op": op})
    try:
        authkey = config.daemon_authkey_file().read_bytes()
        conn = Client(state["address"], family=config.pipe_family(), authkey=authkey)
    except (OSError, KeyError) as exc:
        raise SaosError(ErrorCode.DAEMON_NOT_RUNNING, f"cannot connect to the daemon: {exc}") from exc
    try:
        conn.send_bytes(encode({"op": op, "args": args or {}}))
        if not conn.poll(timeout):
            job = (args or {}).get("job")
            raise SaosError(ErrorCode.DAEMON_TIMEOUT,
                            f"no response within {timeout:.0f} s. This only stops waiting: the daemon keeps computing {op} until it "
                            "finishes or is cancelled, so do not send it again. Follow it with saos job show"
                            + (f" {job}" if job else " <job>") + "; next time pass --detach to get the result in the job's runs/ instead",
                            {"op": op, "still_running": True, "running": running_ops(int(state["pid"]))})
        response = decode(conn.recv_bytes())
    except (EOFError, OSError) as exc:
        raise SaosError(ErrorCode.DAEMON_NOT_RUNNING, f"connection to the daemon broke: {exc}") from exc
    finally:
        conn.close()
    if response.get("ok"):
        return response.get("result")
    err = response.get("error") or {}
    raise SaosError(err.get("code", ErrorCode.PROTOCOL_ERROR), err.get("message", "unknown error"), err.get("details"))


def _log_tail(lines: int = 20) -> list[str]:
    try:
        text = config.daemon_log_file().read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    return text.splitlines()[-lines:]


def kill_tree(pid: int) -> None:
    if os.name != "nt":
        try:
            os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        return
    try:
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, check=False, timeout=KILL_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        log.warning("taskkill did not finish within %s s for pid %s", KILL_TIMEOUT_S, pid)


def _spawn(token: str, backend: str | None = None) -> subprocess.Popen:
    config.daemon_dir().mkdir(parents=True, exist_ok=True)
    cmd = [sys.executable, "-m", "saos", "daemon", "run", "--token", token, *(["--backend", backend] if backend else [])]
    log_fh = config.daemon_log_file().open("ab")
    kwargs = dict(stdin=subprocess.DEVNULL, stdout=log_fh, stderr=log_fh, cwd=str(config.saos_home()), close_fds=True, env={**os.environ, "SAOS_HOME": str(config.saos_home())})
    try:
        if os.name != "nt":
            return subprocess.Popen(cmd, start_new_session=True, **kwargs)
        base_flags = _CREATE_NO_WINDOW | _CREATE_NEW_PROCESS_GROUP
        try:
            return subprocess.Popen(cmd, creationflags=base_flags | _CREATE_BREAKAWAY_FROM_JOB, **kwargs)
        except OSError:
            return subprocess.Popen(cmd, creationflags=base_flags, **kwargs)
    finally:
        log_fh.close()


def status() -> dict[str, Any]:
    state = read_state()
    if state is None:
        return {"running": False}
    if not pid_alive(int(state.get("pid", 0))):
        _clear_stale_state()
        return {"running": False, "stale_state_removed": True}
    try:
        return {"running": True, **request("ping", timeout=10)}
    except SaosError as exc:
        return {"running": True, "responding": False, "pid": state.get("pid"), "error": exc.to_dict()}


def instance_daemons() -> list[dict[str, Any]]:
    found = []
    if not config.WORK_ROOT.is_dir():
        return found
    current = config.saos_home()
    for home in sorted(p for p in config.WORK_ROOT.iterdir() if p.is_dir()):
        try:
            state = json.loads((home / "daemon" / "state.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        pid = int(state.get("pid", 0))
        item = {"instance": home.name, "current": home.resolve() == current, "pid": pid, "alive": pid_alive(pid),
                "started_at": state.get("started_at"),
                "running_jobs": [{k: r[k] for k in ("op", "detail", "started", "stage", "job")} for r in running_ops(pid, home)]}
        found.append(item)
    return found


def all_daemons() -> list[dict[str, Any]]:
    found = instance_daemons()
    for item in found:
        item["home"] = str((config.WORK_ROOT / item["instance"]).resolve())
    known = {item["home"].lower() for item in found}
    current = str(config.saos_home()).lower()
    registry = config.daemon_registry_dir()
    by_pid = lambda p: (0, int(p.stem), "") if p.stem.isdigit() else (1, 0, p.stem)
    for entry in sorted(registry.glob("*.json"), key=by_pid) if registry.is_dir() else []:
        try:
            data = json.loads(entry.read_text(encoding="utf-8"))
            home, pid = str(data["home"]), int(data["pid"])
        except (OSError, ValueError, KeyError, TypeError):
            continue
        if home.lower() in known:
            continue
        known.add(home.lower())
        try:
            same = int(json.loads((Path(home) / "daemon" / "state.json").read_text(encoding="utf-8")).get("pid", 0)) == pid
        except (OSError, ValueError, TypeError):
            same = False
        found.append({"instance": None, "home": home, "current": home.lower() == current, "pid": pid, "alive": same and pid_alive(pid),
                      "started_at": data.get("started_at"),
                      "running_jobs": [{k: r[k] for k in ("op", "detail", "started", "stage", "job")} for r in running_ops(pid, Path(home))]})
    return found


@contextmanager
def _at_home(home: str):
    before = os.environ.get("SAOS_HOME")
    os.environ["SAOS_HOME"] = home
    try:
        yield
    finally:
        if before is None:
            os.environ.pop("SAOS_HOME", None)
        else:
            os.environ["SAOS_HOME"] = before


def _clear_registry(pid: int) -> None:
    (config.daemon_registry_dir() / f"{pid}.json").unlink(missing_ok=True)


def stop_all(discard: bool = False, force: bool = False) -> dict[str, Any]:
    stopped, stale, failed = [], [], []
    for item in all_daemons():
        label = {"instance": item["instance"], "home": item["home"], "pid": item["pid"]}
        with _at_home(item["home"]):
            if not item["alive"]:
                _clear_stale_state()
                _clear_registry(item["pid"])
                stale.append(label)
                continue
            try:
                result = stop(discard=discard, force=False)
            except SaosError as exc:
                if exc.code == ErrorCode.DAEMON_NOT_RUNNING:
                    _clear_stale_state()
                    _clear_registry(item["pid"])
                    stale.append(label)
                    continue
                if not force:
                    failed.append({**label, "error": exc.to_dict()})
                    continue
                try:
                    result = stop(discard=discard, force=True)
                except SaosError as again:
                    failed.append({**label, "error": again.to_dict()})
                    continue
        _clear_registry(item["pid"])
        stopped.append({**label, "forced": result.get("forced", False)})
    summary = {"stopped": stopped, "stale_removed": stale, "failed": failed}
    if failed:
        first = failed[0]["error"]
        raise SaosError(first["code"], f"{len(failed)} of {len(failed) + len(stopped)} running daemons did not stop: {first['message']}", summary)
    return summary


RUNS_DIR = "runs"


def detach(op: str, args: dict[str, Any], job_root) -> dict[str, Any]:
    from saos import jobs
    from saos.protocol import write_json

    state = read_state()
    if state is None or not pid_alive(int(state.get("pid", 0))):
        raise SaosError(ErrorCode.DAEMON_NOT_RUNNING, "the daemon is not running; run saos daemon start first")
    busy = running_ops(int(state["pid"]))
    if busy:
        raise SaosError(ErrorCode.BUSY, f"the daemon is still running {busy[0]['op']} for job {busy[0]['job']}; follow it with saos job show",
                        {"running": busy, "op": op})
    folder = job_root / RUNS_DIR
    folder.mkdir(exist_ok=True)
    stem = f"{jobs.next_archive_number(folder):03d}-{op.replace('.', '-')}"
    request_file = folder / f"{stem}.request.json"
    write_json(request_file, {"op": op, "args": args, "created": jobs.now_iso()})
    cmd = [sys.executable, "-c", "import sys; from saos.client import run_detached; sys.exit(run_detached(sys.argv[1]))", str(request_file)]
    kwargs = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, cwd=str(config.saos_home()),
                  close_fds=True, env={**os.environ, "SAOS_HOME": str(config.saos_home())})
    if os.name != "nt":
        proc = subprocess.Popen(cmd, start_new_session=True, **kwargs)
    else:
        base_flags = _CREATE_NO_WINDOW | _CREATE_NEW_PROCESS_GROUP
        try:
            proc = subprocess.Popen(cmd, creationflags=base_flags | _CREATE_BREAKAWAY_FROM_JOB, **kwargs)
        except OSError:
            proc = subprocess.Popen(cmd, creationflags=base_flags, **kwargs)
    rel = f"{RUNS_DIR}/{stem}.json"
    return {"detached": True, "op": op, "run": rel, "launcher_pid": proc.pid,
            "follow": f"saos job show {job_root.name} (progress and this run's status); the result lands in {rel}"}


def run_detached(request_path: str) -> int:
    from pathlib import Path

    from saos import jobs
    from saos.protocol import jsonable, write_json

    path = Path(request_path)
    out = path.with_name(path.name.replace(".request.json", ".json"))
    spec = json.loads(path.read_text(encoding="utf-8"))
    record: dict[str, Any] = {"op": spec["op"], "status": "running", "pid": os.getpid(), "started": jobs.now_iso()}
    write_json(out, record)
    try:
        record.update(status="done", ok=True, result=jsonable(request(spec["op"], spec.get("args") or {}, timeout=DETACHED_TIMEOUT_S)))
    except SaosError as exc:
        record.update(status="failed", ok=False, error=exc.to_dict())
    except Exception as exc:  # noqa: BLE001 - 结果文件必须写出来
        record.update(status="failed", ok=False, error={"code": ErrorCode.INTERNAL_ERROR, "message": f"{type(exc).__name__}: {exc}"})
    record["finished"] = jobs.now_iso()
    write_json(out, record)
    return 0 if record["ok"] else 1


def detached_runs(job_root, last: int = 5) -> list[dict[str, Any]]:
    folder = job_root / RUNS_DIR
    if not folder.is_dir():
        return []
    out = []
    for request_file in sorted(folder.glob("*.request.json"))[-last:]:
        result_file = request_file.with_name(request_file.name.replace(".request.json", ".json"))
        try:
            record = json.loads(result_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            record = {"status": "starting"}
        if record.get("status") == "running" and not pid_alive(int(record.get("pid") or 0)):
            record["status"] = "lost"
        row = {"run": f"{RUNS_DIR}/{result_file.name}", "status": record.get("status")}
        row.update({k: record[k] for k in ("op", "started", "finished", "ok") if k in record})
        if record.get("error"):
            row["error"] = {k: record["error"].get(k) for k in ("code", "message")}
        out.append(row)
    return out


def environment() -> dict[str, Any]:
    opticstudio = process_pids("OpticStudio.exe")
    return {
        "opticstudio_processes": opticstudio,
        "licence": {"limit": config.LICENSED_INSTANCES, "in_use": len(opticstudio),
                    "free": max(0, config.LICENSED_INSTANCES - len(opticstudio))},
        "instances": all_daemons(),
    }


def start(timeout: float = DEFAULT_START_TIMEOUT_S, backend: str | None = None) -> dict[str, Any]:
    current = status()
    if current.get("running"):
        raise SaosError(ErrorCode.DAEMON_ALREADY_RUNNING, "the daemon is already running", current)

    error_file = config.daemon_dir() / "start_error.json"
    error_file.unlink(missing_ok=True)
    started = time.monotonic()
    token = secrets.token_hex(8)
    proc = _spawn(token, backend)
    while time.monotonic() - started < timeout:
        if proc.poll() is not None:
            if error_file.is_file():
                err = json.loads(error_file.read_text(encoding="utf-8"))
                raise SaosError(err["code"], err["message"], {**(err.get("details") or {}), "log_tail": _log_tail()})
            raise SaosError(ErrorCode.DAEMON_START_FAILED, f"the daemon exited with code {proc.returncode}", {"log_tail": _log_tail()})
        state = read_state()
        if state is not None and state.get("token") == token:
            info = request("ping", timeout=10)
            return {"started": True, "startup_s": round(time.monotonic() - started, 2), **info}
        time.sleep(0.25)
    kill_tree(proc.pid)
    _clear_stale_state()
    raise SaosError(ErrorCode.DAEMON_TIMEOUT, f"the daemon was not ready within {timeout:.0f} s and was killed", {"log_tail": _log_tail()})


def stop(discard: bool = False, force: bool = False) -> dict[str, Any]:
    state = read_state()
    if state is None or not pid_alive(int(state.get("pid", 0))):
        _clear_stale_state()
        raise SaosError(ErrorCode.DAEMON_NOT_RUNNING, "the daemon is not running")
    pid = int(state["pid"])
    opticstudio = child_pids(pid, "OpticStudio.exe")
    try:
        request("shutdown", {"discard": discard}, timeout=30)
    except SaosError as exc:
        if not force:
            raise
        kill_tree(pid)
        _clear_stale_state()
        _clear_registry(pid)
        return {"stopped": True, "pid": pid, "forced": True, "reason": exc.to_dict()}

    deadline = time.monotonic() + STOP_WAIT_S
    while time.monotonic() < deadline:
        if not pid_alive(pid) and not any(pid_alive(p) for p in opticstudio):
            return {"stopped": True, "pid": pid, "forced": False, "opticstudio_pids": opticstudio}
        time.sleep(0.25)
    if force:
        for p in [pid, *opticstudio]:
            if pid_alive(p):
                kill_tree(p)
        _clear_stale_state()
        _clear_registry(pid)
        return {"stopped": True, "pid": pid, "forced": True, "reason": "exit timed out", "opticstudio_pids": opticstudio}
    raise SaosError(
        ErrorCode.DAEMON_TIMEOUT,
        f"the daemon or its OpticStudio did not exit within {STOP_WAIT_S:.0f} s; use --force to kill it",
        {"pid": pid, "opticstudio_pids": [p for p in opticstudio if pid_alive(p)]},
    )
