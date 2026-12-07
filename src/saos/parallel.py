from __future__ import annotations

import importlib
import json
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from pathlib import Path
from typing import Any

from saos import config, jobs
from saos.ctx.experts import ExpertMethods
from saos.kit import KitMethods
from saos.metrics import MetricMethods
from saos.protocol import ErrorCode, SaosError, jsonable, write_json

PARALLEL_DIR = "parallel"
DEFAULT_WORKERS = 4


def default_workers(backend: str | None = None) -> int:
    return DEFAULT_WORKERS


def backend_for(job: jobs.Job) -> str:
    jobs.require_zos_history(job.root)
    return config.backend_name()


PREFIX = "@@saos "
BELOW_NORMAL = 0x00004000


def idle_seconds() -> float:
    return float(os.environ.get("SAOS_POOL_IDLE_S", "600"))


def start_timeout_s() -> float:
    return float(os.environ.get("SAOS_WORKER_START_S", "300"))


def item_timeout_s() -> float:
    return float(os.environ.get("SAOS_WORKER_ITEM_S", "7200"))


WAIT_POLL_S = 0.25
STOP_WAIT_S = 60.0


class WorkerContext(KitMethods, MetricMethods, ExpertMethods):

    def __init__(self, backend, job_root: Path, base: Path | None, index: int, args: dict[str, Any] | None = None,
                 cache: dict[Any, Any] | None = None):
        self.backend = backend
        self.job_root = Path(job_root)
        self.job = jobs.Job(self.job_root.name, self.job_root)
        self.base = base
        self.worker = index
        self.args = args or {}
        self.cache: dict[Any, Any] = {} if cache is None else cache
        self.in_check = False

    @property
    def system(self):
        return self.backend.system

    @property
    def zosapi(self):
        from saos.backend.zos import _load_zosapi

        return _load_zosapi(self.backend.root)

    def reload(self) -> None:
        self.backend.load(self.base)
        self.cache.clear()

    def path(self, rel: str) -> Path:
        return jobs.inside(self.job_root, rel)

    def child(self, args: dict[str, Any], cache: dict[Any, Any] | None = None) -> WorkerContext:
        ctx = WorkerContext(self.backend, self.job_root, self.base, self.worker, args, self.cache if cache is None else cache)
        ctx.in_check = True
        return ctx

    def fast(self, freeze_solves: bool = False):
        from saos import fast

        return fast.from_context(self, freeze_solves)

    def measure(self, ids: list[str] | None = None) -> dict[str, Any]:
        from saos import demand

        return demand.quick(self, ids)

    def cancel_requested(self) -> bool:
        own = self.args.get("cancel_file")
        return self.job.cancel_requested() or bool(own and Path(own).is_file())

    def mark_dirty(self) -> None:
        pass

    def _editing(self, what: str) -> None:
        if self.in_check:
            raise SaosError(ErrorCode.BAD_ARGS, f"check scripts are read-only: {what} is not available in a check")

    def merit_add(self, rows: list[dict[str, Any]]) -> list[int]:
        from saos.scripting import ScriptContext

        return ScriptContext.merit_add(self, rows)  # type: ignore[arg-type]

    def merit_clear(self) -> None:
        from saos.scripting import ScriptContext

        ScriptContext.merit_clear(self)  # type: ignore[arg-type]

    def solve(self, key: str, kind: str, **parameters: Any) -> dict[str, Any]:
        from saos.scripting import ScriptContext

        return ScriptContext.solve(self, key, kind, **parameters)  # type: ignore[arg-type]


def _emit(message: dict[str, Any]) -> None:
    sys.stdout.write(PREFIX + json.dumps(jsonable(message), ensure_ascii=False) + "\n")
    sys.stdout.flush()


def resolve(fn: str, script: Path | None):
    if script is not None:
        namespace: dict[str, Any] = {"__name__": f"saos_parallel_{script.stem.replace('-', '_')}", "__file__": str(script)}
        exec(compile(script.read_text(encoding="utf-8"), str(script), "exec"), namespace)
        target = namespace.get(fn)
    else:
        module, _, name = fn.rpartition(":")
        target = getattr(importlib.import_module(module), name, None)
    if not callable(target):
        raise SaosError(ErrorCode.BAD_ARGS, f"{fn} is not a function of {script or 'the module'}")
    return target


def worker_main(index: int) -> int:
    from saos.backend import make_backend

    for stream in (sys.stdin, sys.stdout):
        stream.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    started = time.perf_counter()
    try:
        backend = make_backend(os.environ.get("SAOS_WORKER_BACKEND"))
        backend.start()
    except Exception as exc:  # noqa: BLE001 - 启动失败（如许可证）只让这个 worker 不可用
        _emit({"ready": False, "error": f"{type(exc).__name__}: {exc}"[:500]})
        return 1
    _emit({"ready": True, "start_s": round(time.perf_counter() - started, 2)})
    functions: dict[tuple[str, str, int], Any] = {}
    loaded_base: str | None = None
    try:
        for line in sys.stdin:
            msg = json.loads(line)
            if msg.get("stop"):
                break
            t0 = time.perf_counter()
            try:
                script = Path(msg["script"]) if msg.get("script") else None
                key = (str(script), msg["fn"], script.stat().st_mtime_ns if script else 0)
                if key not in functions:
                    functions[key] = resolve(msg["fn"], script)
                base = msg["base"]
                wctx = WorkerContext(backend, Path(msg["job"]), Path(base) if base else None, index, msg.get("args") or {})
                if not base:
                    loaded_base = None
                elif msg.get("reset", True) or base != loaded_base:
                    backend.load(Path(base))
                    loaded_base = base
                result = functions[key](wctx, msg["item"])
                _emit({"i": msg["i"], "ok": True, "result": result, "s": round(time.perf_counter() - t0, 3)})
            except Exception as exc:  # noqa: BLE001 - 单个条目出错不影响其余条目
                _emit({"i": msg["i"], "ok": False, "error": "".join(traceback.format_exception_only(type(exc), exc)).strip()[:1000],
                       "traceback": traceback.format_exc()[-1500:]})
    finally:
        backend.close()
    return 0


class _Worker:
    def __init__(self, index: int, backend: str):
        self.index = index
        self.error: str | None = None
        self.start_s: float | None = None
        self.items = 0
        flags = BELOW_NORMAL if os.name == "nt" else 0
        self.proc = subprocess.Popen([sys.executable, "-m", "saos.parallel", str(index)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.DEVNULL, text=True, encoding="utf-8", creationflags=flags,
                                     env={**os.environ, "SAOS_WORKER_BACKEND": backend})
        self._messages: queue.Queue[dict[str, Any] | None] = queue.Queue()
        threading.Thread(target=self._pump, daemon=True).start()

    def _pump(self) -> None:
        try:
            for line in self.proc.stdout:  # type: ignore[union-attr]
                if line.startswith(PREFIX):
                    self._messages.put(json.loads(line[len(PREFIX):]))
        except ValueError as exc:
            self.error = f"unreadable message from the worker: {exc}"[:500]
            self.kill()
        finally:
            self._messages.put(None)

    def _receive(self, timeout_s: float, cancelled=None) -> dict[str, Any] | None:
        deadline = time.monotonic() + timeout_s
        while True:
            try:
                message = self._messages.get(timeout=max(0.0, min(WAIT_POLL_S, deadline - time.monotonic())))
            except queue.Empty:
                pass
            else:
                if message is None:
                    self.error = self.error or "the worker exited"
                return message
            if cancelled is not None and cancelled():
                self.error = "cancelled while waiting for the worker"
            elif time.monotonic() >= deadline:
                self.error = f"no answer from the worker within {timeout_s:.0f} s"
            else:
                continue
            self.kill()
            return None

    def wait_ready(self) -> bool:
        hello = self._receive(start_timeout_s())
        if not hello or not hello.get("ready"):
            self.error = (hello or {}).get("error") or self.error or "the worker exited before it was ready"
            self.stop()
            return False
        self.start_s = hello.get("start_s")
        return True

    @property
    def alive(self) -> bool:
        return self.error is None and self.proc.poll() is None

    def ask(self, message: dict[str, Any], cancelled=None) -> dict[str, Any] | None:
        try:
            self.proc.stdin.write(json.dumps(message, ensure_ascii=False) + "\n")  # type: ignore[union-attr]
            self.proc.stdin.flush()  # type: ignore[union-attr]
        except (OSError, ValueError) as exc:
            self.error = f"the worker exited: {exc}"
            return None
        return self._receive(item_timeout_s(), cancelled)

    def kill(self) -> None:
        from saos.client import kill_tree

        if self.proc.poll() is None:
            kill_tree(self.proc.pid)
        try:
            self.proc.wait(timeout=STOP_WAIT_S)
        except subprocess.TimeoutExpired:
            self.proc.kill()

    def stop(self) -> None:
        try:
            self.proc.stdin.write(json.dumps({"stop": True}) + "\n")  # type: ignore[union-attr]
            self.proc.stdin.close()  # type: ignore[union-attr]
        except (OSError, ValueError):
            pass
        try:
            self.proc.wait(timeout=STOP_WAIT_S)
        except subprocess.TimeoutExpired:
            self.kill()


class Pool:

    def __init__(self) -> None:
        self.workers: list[_Worker] = []
        self.refused: list[str] = []
        self.cap: int | None = None
        self.lock = threading.Lock()
        self.timer: threading.Timer | None = None
        self.next_index = 0
        self.backend = config.backend_name()

    def status(self) -> dict[str, Any]:
        return {"workers": sum(1 for w in self.workers if w.alive), "cap": self.cap, "refused": self.refused[-3:], "backend": self.backend}

    def select_backend(self, backend: str) -> None:
        if backend != self.backend:
            self.close()
            self.refused.clear()
            self.backend = backend

    def ensure(self, count: int) -> dict[str, Any]:
        self._cancel_timer()
        self.workers = [w for w in self.workers if w.alive]
        wanted = count if self.cap is None else min(count, self.cap)
        new = [_Worker(self._take_index(), self.backend) for _ in range(max(0, wanted - len(self.workers)))]
        started = time.perf_counter()
        ready: dict[int, bool] = {}
        threads = [threading.Thread(target=lambda w=w: ready.__setitem__(w.index, w.wait_ready()), daemon=True) for w in new]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        refused = [w.error for w in new if not ready.get(w.index)]
        if refused:
            self.refused.extend(e or "" for e in refused)
            self.cap = len(self.workers) + sum(1 for w in new if ready.get(w.index))
        self.workers.extend(w for w in new if ready.get(w.index))
        return {"started": [{"worker": w.index, "start_s": w.start_s} for w in new if ready.get(w.index)],
                "unavailable": refused, "start_wall_s": round(time.perf_counter() - started, 2) if new else 0.0}

    def _take_index(self) -> int:
        self.next_index += 1
        return self.next_index - 1

    def _cancel_timer(self) -> None:
        if self.timer is not None:
            self.timer.cancel()
            self.timer = None

    def touch(self) -> None:
        self._cancel_timer()
        if self.workers:
            self.timer = threading.Timer(idle_seconds(), self._idle_close)
            self.timer.daemon = True
            self.timer.start()

    def _idle_close(self) -> None:
        if self.lock.acquire(blocking=False):
            try:
                self.close()
            finally:
                self.lock.release()

    def close(self) -> None:
        self._cancel_timer()
        workers, self.workers = self.workers, []
        threads = [threading.Thread(target=w.stop, daemon=True) for w in workers]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.cap = None


def spare_map(ctx, fn: str, items: list[Any], *, keep_free: int = 2, min_workers: int = 2, label: str = "spare") -> dict[str, Any] | None:
    from saos import client

    if not (isinstance(fn, str) and fn.startswith("saos.") and ":" in fn):
        raise SaosError(ErrorCode.BAD_ARGS, f"spare_map runs a saos module function (saos.<module>:<function>), got {fn!r}")
    if not isinstance(items, list) or not items:
        raise SaosError(ErrorCode.BAD_ARGS, "items must be a non-empty list of JSON-able values")
    pool = getattr(getattr(ctx, "_daemon", None), "pool", None)
    export = getattr(ctx.backend, "export_native", None)
    if pool is None or export is None:
        return None
    alive = sum(1 for w in pool.workers if w.alive)
    free = config.LICENSED_INSTANCES - len(client.process_pids("OpticStudio.exe"))
    count = min(len(items), config.compute_cores(), alive + max(0, free - int(keep_free)))
    if count < int(min_workers) or not pool.lock.acquire(blocking=False):
        return None
    folder: Path | None = None
    try:
        folder = Path(tempfile.mkdtemp(prefix="saos-spare-"))
        snapshot = folder / "lens.zmx"
        try:
            export(snapshot)
        except Exception:  # noqa: BLE001 - 存不出副本就让调用方串行
            return None
        if not snapshot.is_file():
            return None
        return dispatch(pool, ctx.job, snapshot, fn, None, items, count, True, None,
                        progress=lambda stage: ctx.job.write_progress(stage=f"{label} {stage}"), cancelled=lambda: False)
    finally:
        pool.lock.release()
        if folder is not None:
            shutil.rmtree(folder, ignore_errors=True)


def run_map(ctx, fn: str, items: list[Any], workers: int | None = None, reset: bool = True, args: dict[str, Any] | None = None,
            archive: bool = True) -> dict[str, Any]:
    if ctx.lens is None:
        raise SaosError(ErrorCode.NO_LENS_LOADED, f"job {ctx.job.id} has no lens loaded")
    if ctx.dirty:
        raise SaosError(ErrorCode.UNSAVED_CHANGES, "parallel workers load the saved lens file; save your changes first (lens save or ctx.save_as)")
    if not isinstance(items, list) or not items:
        raise SaosError(ErrorCode.BAD_ARGS, "items must be a non-empty list of JSON-able values")
    script: Path | None = None
    if ":" in fn and fn.rpartition(":")[0].endswith(".py"):
        rel, _, fn = fn.rpartition(":")
        script = ctx.path(rel)
    elif ":" in fn:
        if not fn.startswith("saos."):
            raise SaosError(ErrorCode.BAD_ARGS, f"{fn}: a module function must be a saos one (saos.scan:point); job code goes in a .py file")
    else:
        script = getattr(ctx, "script", None)
        if script is None:
            raise SaosError(ErrorCode.BAD_ARGS, f"{fn!r} needs the script it lives in; write 'path/in/job.py:{fn}'")
    if script is not None and not script.is_file():
        raise SaosError(ErrorCode.FILE_NOT_FOUND, f"cannot read {script}")
    if script is not None:
        resolve(fn, script)
    jobs.require_zos_history(ctx.job.root)
    backend = backend_for(ctx.job)
    count = min(len(items), int(workers or default_workers(backend)), config.compute_cores())
    if count < 1:
        raise SaosError(ErrorCode.BAD_ARGS, "workers must be at least 1")
    folder: Path | None = None
    if archive:
        root = ctx.path(PARALLEL_DIR)
        root.mkdir(exist_ok=True)
        folder = root / f"{jobs.next_archive_number(root):03d}"
        folder.mkdir()
        if script is not None:
            shutil.copy2(script, folder / "work.py")
        write_json(folder / "plan.json", {"fn": fn, "script": None if script is None else script.relative_to(ctx.job.root).as_posix(),
                                          "lens": ctx.job.relative_lens(ctx.lens), "workers": count, "reset": reset,
                                          "args": jsonable(args or {}), "items": jsonable(items)})
    pool: Pool = ctx._daemon.pool
    if not pool.lock.acquire(timeout=2):
        raise SaosError(ErrorCode.POOL_BUSY, "the worker pool is busy with a detached scan; wait for it (saos scan show) or cancel it (saos job cancel)",
                        {"pool": pool.status()})
    try:
        result = dispatch(pool, ctx.job, ctx.lens, fn, script, items, count, reset, args,
                          progress=lambda stage: ctx.job.write_progress(stage=stage), cancelled=ctx.job.cancel_requested)
    finally:
        pool.lock.release()
    result["folder"] = None if folder is None else folder.relative_to(ctx.job.root).as_posix()
    if folder is not None:
        write_json(folder / "result.json", result)
        ctx.job.seal(folder)
    if not result["workers_available"]:
        raise SaosError(ErrorCode.ZOS_ERROR, f"no parallel worker could start: {result['startup']['unavailable']}",
                        {"folder": result["folder"], "startup": result["startup"], "pool": pool.status()})
    return result


def dispatch(pool: Pool, job: jobs.Job, lens: Path | None, fn: str, script: Path | None, items: list[Any], count: int, reset: bool,
             args: dict[str, Any] | None, progress, cancelled) -> dict[str, Any]:
    started = time.perf_counter()
    progress(f"parallel: starting {count} workers")
    jobs.require_zos_history(job.root)
    startup = pool.ensure(count)
    active = [w for w in pool.workers if w.alive][:count]
    temp = Path(tempfile.mkdtemp(prefix="saos-parallel-"))
    pending = list(range(len(items)))
    lock = threading.Lock()
    results: list[Any] = [None] * len(items)
    errors: dict[int, str] = {}
    report: list[dict[str, Any]] = []
    completed = [0]
    stop = threading.Event()

    def drive(worker: _Worker) -> None:
        base = None if lens is None else temp / f"lens-{worker.index}{lens.suffix}"
        if base is not None:
            from saos.lens_files import copy_lens

            copy_lens(lens, base)
        info: dict[str, Any] = {"worker": worker.index, "items": 0, "busy_s": 0.0}
        first = True
        try:
            while not stop.is_set():
                with lock:
                    if not pending:
                        break
                    i = pending.pop(0)
                reply = worker.ask({"i": i, "item": items[i], "fn": fn, "script": None if script is None else str(script),
                                    "base": None if base is None else str(base), "job": str(job.root), "args": args or {},
                                    "reset": reset or first}, cancelled)
                first = False
                if reply is None:
                    with lock:
                        if cancelled():
                            pending.append(i)
                            stop.set()
                        else:
                            errors[i] = f"{worker.error} while working on this item"
                    info["died"] = True
                    break
                with lock:
                    if reply["ok"]:
                        results[i] = reply["result"]
                    else:
                        errors[i] = reply["error"]
                    info["items"] += 1
                    info["busy_s"] = round(info["busy_s"] + float(reply.get("s") or 0.0), 3)
                    completed[0] += 1
                    progress(f"parallel {completed[0]}/{len(items)}")
                if cancelled():
                    stop.set()
        finally:
            with lock:
                report.append(info)

    threads = [threading.Thread(target=drive, args=(w,), daemon=True) for w in active]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    shutil.rmtree(temp, ignore_errors=True)
    pool.touch()
    report.sort(key=lambda r: r["worker"])
    return {
        "workers": report,
        "workers_available": len(active),
        "startup": startup,
        "results": results,
        "errors": {str(k): v for k, v in sorted(errors.items())},
        "not_run": sorted(pending),
        "cancelled": stop.is_set(),
        "elapsed_s": round(time.perf_counter() - started, 2),
    }


if __name__ == "__main__":
    sys.exit(worker_main(int(sys.argv[1])))
