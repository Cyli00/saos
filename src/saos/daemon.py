from __future__ import annotations

import glob
import json
import logging
import math
import os
import secrets
import shutil
import sys
import time
from dataclasses import dataclass
from datetime import datetime
from multiprocessing.connection import Connection, Listener
from pathlib import Path
from typing import Any, Callable

from saos import config, geometry, i18n, jobs, lens_files, parallel, prescription, scripting, timing, workflow
from saos.backend import Backend, make_backend
from saos.backend.base import same_number, same_path
from saos.protocol import ErrorCode, SaosError, decode, encode, fail, ok, stamp, write_json

log = logging.getLogger("saos.daemon")


def _t(zh: str, en: str) -> str:
    return i18n.text(i18n.resolve(), zh, en)


REQUEST_READ_TIMEOUT_S = 30
LONG_OPS = frozenset({"opt.local", "opt.hammer", "opt.global", "opt.escape", "script.exec", "round.record", "round.confirm", "demand.check", "scan.run"})
VIEW_KEEPS = frozenset({"ping", "shutdown", "daemon.use", "lens.import", "lens.info", "lens.surfaces", "lens.describe", "lens.approve",
                        "lens.save", "lens.operand", "lens.analysis", "demand.check", "scan.run",
                        "metrics.list", "metrics.get", "metrics.select"})
VIEW_DURING_OPT_S = 5.0
VIEW_SHARE = 0.1
SEARCH_FILES = {"hammer": "{stem}_*_HAMMER.zmx", "global": "GLOPT_*.zmx", "escape": "GLOPT_*.zmx"}
ROUND_REMINDER = {"opt": 2, "exec": 15}
STAMPED = frozenset({"lens.operand", "lens.analysis", "metrics.get", "opt.merit", "opt.local", "opt.hammer", "opt.global", "opt.escape"})
RUN_KINDS = {"opt.local": "opt", "opt.hammer": "opt", "opt.global": "opt", "opt.escape": "opt", "script.exec": "exec", "scan.run": "scan"}
COMPARED_TEXT_KEYS = ("type", "comment", "material", "is_stop", "solves")
OPTICSTUDIO_ONLY = frozenset({"round.confirm"})
OPTICSTUDIO_SCANS = ("tolerance",)
STAGE_BACKENDS = {"interview": "rtc", "demand_confirm": "rtc", "modeling": "rtc", "model_approve": "rtc", "design": "rtc", "deliver": "zos",
                  "analyse": "rtc"}
UNROUTED = frozenset({"ping", "shutdown", "daemon.use", "lens.import", "lens.unload", "lens.info", "lens.surfaces", "lens.save",
                       "metrics.list", "metrics.select"})
REPLACING = {"lens.load": "loading another lens", "lens.build": "building a new lens"}
BACKEND_CHOICES = ("auto", "rtc", "zos")
COMPARED_NUMBER_KEYS = ("radius", "thickness", "conic", "semi_diameter")


@dataclass
class Loaded:
    job: jobs.Job
    path: Path
    dirty: bool = False
    rtc_unclosed: bool = False

    def __post_init__(self) -> None:
        self._persist()

    def mark_rtc(self, unclosed: bool) -> None:
        self.rtc_unclosed = bool(unclosed)
        self._persist()

    def _persist(self) -> None:
        if bool(self.job.read_state().get("rtc_unclosed", False)) != self.rtc_unclosed:
            self.job.update_state(rtc_unclosed=self.rtc_unclosed)

    def describe(self) -> dict[str, Any]:
        return {"job": self.job.id, "file": self.job.relative_lens(self.path), "dirty": self.dirty}


UNCLOSED_RTC = ("this lens holds rtc results pushed with fast.push and no OpticStudio optimisation has run since; "
                "close with saos opt local on the merit function before judging it (saos exec --help fast)")


def _warn_unclosed(loaded: Loaded | None, out: dict[str, Any]) -> dict[str, Any]:
    if loaded is not None and loaded.rtc_unclosed:
        out.setdefault("warnings", []).append(UNCLOSED_RTC)
    return out


def _arg(args: dict[str, Any], name: str, kind: type | tuple[type, ...], *, default: Any = ..., allow_none=False):
    if name not in args or (args[name] is None and not allow_none):
        if default is ...:
            raise SaosError(ErrorCode.BAD_ARGS, f"missing argument {name}")
        return default
    value = args[name]
    if value is None and allow_none:
        return None
    if kind is int and isinstance(value, bool) or not isinstance(value, kind):
        raise SaosError(ErrorCode.BAD_ARGS, f"argument {name} has the wrong type: {value!r}")
    return value


def _normalize_rtc_reload_snapshot(snapshot: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[str]]:
    expected = []
    warnings: list[str] = []
    for row in snapshot:
        solves = dict(row.get("solves") or {})
        idx = row.get("index")
        if solves.get("material") == "MaterialSubstitute":
            solves["material"] = "Fixed"
            warnings.append(
                f"surface {idx} material substitute variable is memory-only on rtc and was cleared on reload; "
                "re-run saos opt vary if continuing optimization"
            )
        if solves.get("semi_diameter") == "Variable":
            solves["semi_diameter"] = "Fixed"
            warnings.append(
                f"surface {idx} floating-stop semi_diameter variable is memory-only on rtc and was cleared on reload; "
                "re-run saos opt vary if continuing optimization"
            )
        expected.append({**row, "solves": solves})
    return expected, warnings


def compare_surfaces(before: list[dict[str, Any]], after: list[dict[str, Any]]) -> list[dict[str, Any]]:
    diffs = []
    if len(before) != len(after):
        return [{"field": "num_surfaces", "before": len(before), "after": len(after)}]
    for b, a in zip(before, after):
        for key in COMPARED_TEXT_KEYS:
            if b.get(key) != a.get(key):
                diffs.append({"surface": b["index"], "field": key, "before": b.get(key), "after": a.get(key)})
        for key in COMPARED_NUMBER_KEYS:
            x, y = float(b[key]), float(a[key])
            if not (same_number(x, y) or (math.isnan(x) and math.isnan(y))):
                diffs.append({"surface": b["index"], "field": key, "before": x, "after": y})
    return diffs


class Daemon:
    def __init__(self, backend: Backend, zos_info: dict[str, Any],
                 start_zos: Callable[[], tuple[Backend, dict[str, Any]]] | None = None):
        on_rtc = backend.identity().get("backend") == "rtc"
        self.rtc: Backend | None = backend if on_rtc else None
        self.zos: Backend | None = None if on_rtc else backend
        self.backend = backend
        self.zos_info = zos_info
        self._start_zos = start_zos if on_rtc else None
        self._zos_identity: dict[str, Any] | None = None if on_rtc else zos_info
        self.preference = "auto"
        self.pinned_stage: str | None = None
        self._pin_note: dict[str, Any] | None = None
        self._rtc_refused: dict[tuple[str, int], str] = {}
        self._switched: dict[str, Any] | None = None
        self.state_base: dict[str, Any] | None = None
        self.code_sha256 = config.code_sha256()
        self.started_at = time.time()
        self.loaded: Loaded | None = None
        self.stopping = False
        self.pool = parallel.Pool()
        self.live_worker = None
        self.background: dict[str, Any] = {}
        self.view_seq = 0
        self._view_at = 0.0
        self._view_cost = 0.0
        self._after: dict[str, Any] | None = None
        self.pool.select_backend(self.active)
        self.handlers: dict[str, Callable[[dict[str, Any]], Any]] = {
            "ping": self.op_ping,
            "shutdown": self.op_shutdown,
            "daemon.use": self.op_use,
            "lens.import": self.op_import,
            "lens.load": self.op_load,
            "lens.unload": self.op_unload,
            "lens.info": self.op_info,
            "lens.surfaces": self.op_surfaces,
            "lens.describe": self.op_describe,
            "lens.approve": self.op_approve,
            "lens.set": self.op_set,
            "lens.save": self.op_save,
            "lens.operand": self.op_operand,
            "lens.build": self.op_build,
            "lens.analysis": self.op_analysis,
            "opt.vary": self.op_vary,
            "opt.merit": self.op_merit,
            "opt.local": self.op_optimize,
            "opt.hammer": lambda args: self.op_search({**args, "kind": "hammer"}),
            "opt.escape": lambda args: self.op_search({**args, "kind": "escape"}),
            "opt.global": lambda args: self.op_search({**args, "kind": "global"}),
            "script.exec": self.op_exec,
            "demand.check": self.op_check,
            "scan.run": self.op_scan,
            "round.record": self.op_round,
            "round.confirm": self.op_confirm,
            "metrics.list": lambda args: self.op_metrics({**args, "action": "list"}),
            "metrics.get": lambda args: self.op_metrics({**args, "action": "get"}),
            "metrics.select": lambda args: self.op_metrics({**args, "action": "select"}),
        }


    def handle(self, request: dict[str, Any]) -> dict[str, Any]:
        op = request.get("op")
        args = request.get("args") or {}
        started = time.perf_counter()
        phases_before = timing.snapshot()
        error: SaosError | None = None
        result: Any = None
        self._switched = None
        self._pin_note = None
        try:
            if not isinstance(args, dict):
                raise SaosError(ErrorCode.BAD_ARGS, "args must be an object")
            handler = self.handlers.get(op)  # type: ignore[arg-type]
            if handler is None:
                raise SaosError(ErrorCode.UNKNOWN_OP, f"unknown operation {op!r}", {"available": sorted(self.handlers)})
            self._route(op, args)
            if self.live_worker is not None and (self.active != "rtc" or self._switched is not None or op not in VIEW_KEEPS
                                                or op in ("demand.check", "metrics.select")):
                self.live_worker.invalidate()
            if op in OPTICSTUDIO_ONLY and self.rtc_instance:
                raise SaosError(ErrorCode.BACKEND_UNSUPPORTED,
                                f"{op} needs OpticStudio; this daemon runs rtc only (saos daemon start --backend rtc). "
                                "Save the lens, run saos daemon stop, then saos daemon start on the same SAOS_INSTANCE", {"backend": "rtc"})
            if op not in ("ping", "shutdown") and not self.backend.healthy():
                raise self._connection_lost({"detected": "connection check before the operation"})
            self._progress_start(op, args)
            take_used = getattr(self.backend, "take_used", None)
            if take_used is not None:
                take_used()
            result = handler(args)
            if op in STAMPED and isinstance(result, dict) and not args.get("list"):
                result.update(stamp(self.backend, single=op == "lens.operand"))
        except SaosError as exc:
            error = exc
        except Exception as exc:
            log.exception(_t("操作 %s 出现未预期异常", "unexpected error in op %s"), op)
            error = self._unexpected(exc)
        duration_ms = round((time.perf_counter() - started) * 1000, 1)
        if op in LONG_OPS:
            self._progress_end(args, error, duration_ms)
        self._log_to_job(op, args, error, duration_ms, timing.delta(phases_before, timing.snapshot()))
        if error is None and op in RUN_KINDS and isinstance(result, dict):
            reminder = self._since_round(args)
            if reminder:
                result["since_round"] = reminder
        self._queue_refresh(op, args, result if error is None else None)
        if self._switched is not None:
            if error is not None:
                error.details = {**(error.details or {}), "backend_switch": self._switched}
            elif isinstance(result, dict):
                result["backend_switch"] = self._switched
        if self._pin_note is not None:
            if error is not None:
                error.details = {**(error.details or {}), "backend_pin": self._pin_note}
            elif isinstance(result, dict):
                result["backend_pin"] = self._pin_note
        return fail(error) if error else ok(result)

    def _since_round(self, args: dict[str, Any]) -> dict[str, Any] | None:
        from saos import demand, model_gate

        try:
            job = jobs.get_job(str(args.get("job")))
            if not demand.confirmations(job.root) or not any((job.root / "models").glob(f"*/{model_gate.APPROVAL_FILE}")):
                return None
            lines = job.log_file.read_text(encoding="utf-8").splitlines() if job.log_file.is_file() else []
        except (SaosError, OSError):
            return None
        counts = {"opt": 0, "exec": 0, "scan": 0}
        rounds = False
        for line in reversed(lines):
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if row.get("op") == "round.record" and row.get("ok"):
                rounds = True
                break
            kind = RUN_KINDS.get(row.get("op"))
            if kind and row.get("ok"):
                counts[kind] += 1
        out: dict[str, Any] = {**counts, "round_recorded": rounds}
        if counts["opt"] >= ROUND_REMINDER["opt"] or counts["exec"] >= ROUND_REMINDER["exec"]:
            since = "since the last round" if rounds else "and no round is recorded yet"
            out["note"] = (f"{counts['opt']} optimisation runs, {counts['exec']} scripts and {counts['scan']} scans {since}: once the lens is "
                           "worth judging, record it with saos round so that the ledger and the stop rule see the progress")
        return out

    def _progress_start(self, op: str, args: dict[str, Any]) -> jobs.Job | None:
        if op not in LONG_OPS or not isinstance(args.get("job"), str):
            return None
        try:
            job = jobs.get_job(args["job"])
        except SaosError:
            return None
        job.clear_cancel()
        detail = args.get("name") if op == "script.exec" else args.get("tier") if op == "round.record" else None
        (job.root / jobs.PROGRESS_FILE).unlink(missing_ok=True)
        job.write_progress(op=op, detail=detail, status="running", started=jobs.now_iso(), daemon_pid=os.getpid())
        return job

    def _progress_end(self, args: dict[str, Any], error: SaosError | None, duration_ms: float) -> None:
        try:
            job = jobs.get_job(str(args.get("job")))
        except SaosError:
            return
        if job.read_progress() is None:
            return
        status = "cancelled" if error is not None and error.code == ErrorCode.CANCELLED else "failed" if error else "done"
        job.write_progress(status=status, duration_s=round(duration_ms / 1000, 1), error=error.code if error else None)
        job.clear_cancel()

    def export_view(self, *, rays: bool = True) -> dict[str, Any] | None:
        loaded = self.loaded
        if loaded is None or os.environ.get("SAOS_VIEW") == "0":
            return None
        started = time.perf_counter()
        try:
            data: dict[str, Any] = {"ok": True, **self.backend.viz_data(None, full=False, rays=rays)}
        except Exception as exc:
            log.exception(_t("导出当前视图失败", "exporting the live view failed"))
            data = {"ok": False, "error": f"{type(exc).__name__}: {getattr(exc, 'message', exc)}"[:500]}
        described_at = time.perf_counter()
        try:
            data["model"] = self.backend.describe_model(None)
        except Exception as exc:  # noqa: BLE001 - 视图只是给人看的，错误随视图给出
            data["model_error"] = f"{type(exc).__name__}: {exc}"[:500]
        data["timing"] = {"viz_s": round(described_at - started, 6),
                          "model_s": round(time.perf_counter() - described_at, 6)}
        self.view_seq += 1
        data.update(lens=loaded.job.relative_lens(loaded.path), dirty=loaded.dirty, updated=jobs.now_iso(), seq=self.view_seq,
                    view=self.view_token, elapsed_s=round(time.perf_counter() - started, 3))
        write_json(loaded.job.root / jobs.VIEW_FILE, data)
        self._view_at, self._view_cost = time.monotonic(), data["elapsed_s"]
        clash = data.get("interference") or {}
        return {"elapsed_s": data["elapsed_s"], "timing": data["timing"], "ok": data["ok"],
                "interference": {k: clash.get(k) for k in ("crossings", "overlaps")} if clash else None}

    @property
    def view_token(self) -> str:
        return f"{os.getpid()}-{self.view_seq}"

    def view_tick(self, job: jobs.Job) -> None:
        loaded = self.loaded
        if loaded is None or loaded.job.id != job.id:
            return
        if time.monotonic() - self._view_at >= max(VIEW_DURING_OPT_S, self._view_cost / VIEW_SHARE):
            self.export_view()
            self._submit_live(job)

    def _submit_live(self, job: jobs.Job, *, iteration=None, merit=None) -> None:
        from saos import live, live_worker

        if self.active != "rtc" or os.environ.get("SAOS_VIEW") == "0" or live.budget_s() <= 0:
            if self.live_worker is not None:
                self.live_worker.invalidate()
            return
        try:
            if self.live_worker is None:
                self.live_worker = live_worker.LiveWorker()
            self.live_worker.submit(self.backend, job, self.view_token, iteration=iteration, merit=merit)
        except Exception:
            log.exception("提交实时指标快照失败")

    def _queue_refresh(self, op: Any, args: dict[str, Any], result: Any) -> None:
        loaded = self.loaded
        if loaded is None or self.stopping or not isinstance(args, dict) or args.get("job") != loaded.job.id:
            return
        pending = self._after or {"args": args, "view": False, "relabel": False, "evaluation": None, "source": None}
        changed = self._switched is not None or op not in VIEW_KEEPS
        if changed:
            pending.update(view=True, evaluation=None)
        if op == "lens.save" and result is not None:
            pending["relabel"] = True
        if op in ("demand.check", "round.record") and isinstance(result, dict):
            pending.update(evaluation=result.get("evaluation") if op == "round.record" else result, source=op.split(".")[1])
        if pending["view"] or pending["relabel"] or pending["evaluation"] is not None:
            self._after = {**pending, "args": args}

    def idle(self) -> None:
        pending, self._after = self._after, None
        loaded = self.loaded
        if pending is None or loaded is None or self.stopping or pending["args"].get("job") != loaded.job.id:
            return
        from saos import live

        try:
            if pending["view"]:
                self.export_view()
            elif pending["relabel"]:
                self._relabel_view()
            if os.environ.get("SAOS_VIEW") == "0":
                return
            if pending["evaluation"] is not None:
                if self.live_worker is not None:
                    self.live_worker.invalidate()
                live.record(loaded.job, pending["evaluation"], view=self.view_token, source=pending["source"])
            elif pending["view"]:
                if self.active == "rtc":
                    self._submit_live(loaded.job)
                else:
                    live.measure(self, loaded.job, self.view_token)
        except Exception:
            log.exception(_t("回复之后刷新当前镜头失败", "refreshing the live lens after the reply failed"))

    def _relabel_view(self) -> None:
        loaded = self.loaded
        path = loaded.job.root / jobs.VIEW_FILE
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        data.update(lens=loaded.job.relative_lens(loaded.path), dirty=loaded.dirty, updated=jobs.now_iso())
        write_json(path, data)

    def _unexpected(self, exc: Exception) -> SaosError:
        detail = {"exception": type(exc).__name__, "message": str(exc)[:2000]}
        if self.backend.healthy():
            return SaosError(ErrorCode.ZOS_ERROR, f"backend operation failed: {exc}", detail)
        return self._connection_lost(detail)

    def _connection_lost(self, detail: dict[str, Any]) -> SaosError:
        detail["lost_lens"] = self.loaded.describe() if self.loaded else None
        detail["daemon_exiting"] = True
        self.loaded = None
        self.stopping = True
        return SaosError(
            ErrorCode.ZOS_CONNECTION_LOST,
            "the OpticStudio connection is lost and the daemon is exiting; unsaved changes are gone. Run saos daemon start and load the lens again",
            detail,
        )

    def _log_to_job(self, op: Any, args: dict[str, Any], error: SaosError | None, duration_ms: float,
                    phases: dict[str, dict[str, float]] | None = None) -> None:
        job_id = args.get("job") if isinstance(args, dict) else None
        if not isinstance(job_id, str):
            return
        try:
            job = jobs.get_job(job_id)
        except SaosError:
            return
        if "source" in args:
            args = {**args, "source": f"<{len(str(args['source']))} chars>"}
        record: dict[str, Any] = {"op": op, "args": args, "ok": error is None, "duration_ms": duration_ms}
        if phases:
            record["phases"] = phases
        if error is not None:
            record["error"] = {"code": error.code, "message": error.message}
        try:
            job.append_log(record)
        except OSError:
            log.exception(_t("写入任务 %s 的执行记录失败", "writing the run record of job %s failed"), job_id)

    def _job(self, args: dict[str, Any]) -> jobs.Job:
        job = jobs.get_job(_arg(args, "job", str))
        jobs.require_zos_history(job.root)
        return job

    def close(self) -> None:
        if self.live_worker is not None:
            self.live_worker.close()
        for backend in {id(b): b for b in (self.backend, self.rtc, self.zos) if b is not None}.values():
            backend.close()

    @property
    def active(self) -> str:
        if self.rtc is None:
            return str(self.backend.identity().get("backend") or "zos")
        return "rtc" if self.backend is self.rtc else "zos"

    @property
    def rtc_instance(self) -> bool:
        return self.backend is self.rtc and self.zos is None and self._start_zos is None

    @property
    def dual(self) -> bool:
        return self.rtc is not None and (self.zos is not None or self._start_zos is not None)

    def write_state(self) -> None:
        if self.state_base is None:
            return
        write_json(config.daemon_state_file(), {**self.state_base, "opticstudio": self.zos_info,
                                                "backends": {"active": self.active, "preference": self.preference, "pinned_stage": self.pinned_stage,
                                                             "dual": self.dual, "zos_started": self.zos is not None}})

    def _ensure_zos(self) -> Backend:
        if self.zos is None:
            if self._start_zos is None:
                raise SaosError(ErrorCode.BACKEND_UNSUPPORTED, "this daemon runs rtc only (saos daemon start --backend rtc); "
                                "restart it with saos daemon start to compute on OpticStudio", {"backend": "rtc"})
            log.info(_t("按需启动 OpticStudio", "starting OpticStudio on demand"))
            self.zos, info = self._start_zos()
            self._zos_identity = info
        return self.zos

    def _wanted(self, op: str, args: dict[str, Any]) -> str | None:
        if not self.dual or op in UNROUTED:
            return None
        if op in OPTICSTUDIO_ONLY or (op == "scan.run" and any(k in (args.get("plan") or {}) for k in OPTICSTUDIO_SCANS)):
            return "zos"
        current = self._stage_of(args)
        if self.preference != "auto":
            if self.pinned_stage is None or current is None or current == self.pinned_stage:
                self._pin_note = {"backend": self.preference, "pinned_at": self.pinned_stage, "stage": current,
                                  "stage_rule": STAGE_BACKENDS.get(current) if current else None}
                return self.preference
            self._pin_note = {"released": self.preference, "pinned_at": self.pinned_stage, "stage": current}
            log.info(_t("流程阶段 %s → %s，放开固定的后端 %s", "stage %s -> %s, releasing the pinned backend %s"),
                     self.pinned_stage, current, self.preference)
            self.preference, self.pinned_stage = "auto", None
            self.write_state()
        return STAGE_BACKENDS.get(current) if current else None

    def _stage_of(self, args: dict[str, Any]) -> str | None:
        job_id = args.get("job")
        if not isinstance(job_id, str):
            job_id = self.loaded.job.id if self.loaded is not None else None
        if job_id is None:
            return None
        from saos.ui import stage

        try:
            snapshot = stage.snapshot(jobs.get_job(job_id))
        except SaosError:
            return None
        return "modeling" if snapshot.get("no_design") else snapshot["current"]

    def _route(self, op: str, args: dict[str, Any]) -> None:
        want = self._wanted(op, args)
        refused = self._rtc_cannot_build(op, args) if want == "rtc" and self.preference == "auto" else None
        if refused is not None:
            want = "zos"
            if want == self.active:
                self._switched = {"from": self.active, "to": self.active, "stayed": refused}
                return
        if want is None or want == self.active:
            return
        if self.running_background():
            raise SaosError(ErrorCode.BUSY, f"{op} computes on {want}, but detached scans still run on {self.active} "
                            f"({', '.join(self.running_background())}); wait for them or cancel them (saos job cancel)",
                            {"background": self.running_background()})
        self._switch(want, op, args)
        if refused is not None and self._switched is not None:
            self._switched["reason"] = refused

    def _rtc_cannot_build(self, op: str, args: dict[str, Any]) -> str | None:
        if op != "lens.build" or not isinstance(args.get("prescription"), dict):
            return None
        from saos.backend.rtc import RtcBackend

        try:
            glasses = getattr(self.rtc, "glasses", None)
            RtcBackend(None, glass_dir=glasses.folder if glasses is not None else None, standalone=True).build(
                prescription.normalize(args["prescription"]))
        except SaosError as exc:
            return exc.message if exc.code == ErrorCode.BACKEND_UNSUPPORTED else None
        return None

    def _switch(self, want: str, op: str, args: dict[str, Any]) -> None:
        from saos import handover

        source = self.active
        loaded = self.loaded
        note: dict[str, Any] = {"from": source, "to": want}
        if loaded is not None and op in REPLACING:
            self._check_not_dirty(bool(args.get("discard", False)), REPLACING[op])
        if want == "rtc" and op == "lens.load":
            path = jobs.get_job(str(args.get("job"))).resolve_lens(_arg(args, "file", str), must_exist=True)
            try:
                self.rtc.load(path)
            except SaosError as exc:
                if exc.code != ErrorCode.BACKEND_UNSUPPORTED:
                    raise
                self._switched = {**note, "to": source, "stayed": exc.message}
                return
        if op in REPLACING:
            self.loaded = None
            loaded = None
        if loaded is not None and loaded.dirty:
            raise SaosError(ErrorCode.UNSAVED_CHANGES, f"{op} computes on {want} at this workflow stage, and the lens has unsaved "
                            f"changes on {source}; save it first (saos lens save) so it can be handed over", loaded.describe())
        if want == "rtc" and loaded is not None:
            key = (str(loaded.path), loaded.path.stat().st_mtime_ns)
            if key in self._rtc_refused:
                self._switched = {**note, "to": source, "stayed": self._rtc_refused[key]}
                return
            try:
                self.rtc.load(loaded.path)
            except SaosError as exc:
                if exc.code != ErrorCode.BACKEND_UNSUPPORTED:
                    raise
                self._rtc_refused[key] = exc.message
                self._switched = {**note, "to": source, "stayed": exc.message}
                return
            target = self.rtc
        elif want == "rtc":
            target = self.rtc
        else:
            target = self._ensure_zos()
            if loaded is not None:
                target.load(loaded.path)
        self.backend = target
        self.zos_info = target.identity() if target is self.rtc else (self._zos_identity or self.zos_info)
        self.pool.select_backend(self.active)
        if loaded is not None:
            started = time.perf_counter()
            try:
                note["handover"] = handover.compare(self.rtc, self.zos)
            except SaosError as exc:
                self.rtc.handover = {"agrees": False, "mismatches": [f"comparison failed: {exc.message}"], "rays_agree": True, "rays": None}
                note["handover"] = dict(self.rtc.handover)
            note["handover"]["elapsed_s"] = round(time.perf_counter() - started, 3)
        self._switched = note
        self.write_state()
        log.info(_t("后端 %s → %s（%s）", "backend %s -> %s (%s)"), source, want, op)

    def op_use(self, args: dict[str, Any]) -> dict[str, Any]:
        choice = _arg(args, "backend", str)
        if choice not in BACKEND_CHOICES:
            raise SaosError(ErrorCode.BAD_ARGS, f"backend must be one of {list(BACKEND_CHOICES)}, got {choice!r}")
        if not self.dual and choice != "auto":
            raise SaosError(ErrorCode.BAD_ARGS, f"this daemon holds {self.active} only; start it with saos daemon start for both backends")
        self.preference = choice
        self.pinned_stage = self._stage_of(args) if choice != "auto" else None
        if choice != "auto" and choice != self.active:
            self._route("daemon.pin", {**args, "job": args.get("job")})
        self._pin_note = None
        self.write_state()
        return {"preference": self.preference, "pinned_stage": self.pinned_stage, "active": self.active, "dual": self.dual,
                "zos_started": self.zos is not None, **({"backend_switch": self._switched} if self._switched else {})}

    def _require_loaded(self, job: jobs.Job) -> Loaded:
        if self.loaded is None:
            raise SaosError(ErrorCode.NO_LENS_LOADED, f"job {job.id} has no lens loaded; run lens load first")
        if self.loaded.job.id != job.id:
            raise SaosError(
                ErrorCode.JOB_MISMATCH,
                f"the loaded lens belongs to job {self.loaded.job.id}; job {job.id} cannot act on it",
                self.loaded.describe(),
            )
        return self.loaded

    def _check_not_dirty(self, discard: bool, action: str) -> None:
        if self.loaded is not None and self.loaded.dirty and not discard:
            raise SaosError(
                ErrorCode.UNSAVED_CHANGES,
                f"the lens of job {self.loaded.job.id} has unsaved changes; save before {action}, or pass discard",
                self.loaded.describe(),
            )


    def op_ping(self, args: dict[str, Any]) -> dict[str, Any]:
        return {
            "pid": os.getpid(),
            "code_sha256": self.code_sha256,
            "started_at": datetime.fromtimestamp(self.started_at).astimezone().isoformat(timespec="seconds"),
            "uptime_s": round(time.time() - self.started_at, 1),
            "opticstudio": self.zos_info,
            "backends": {"active": self.active, "preference": self.preference, "pinned_stage": self.pinned_stage, "dual": self.dual, "zos_started": self.zos is not None},
            "backend_healthy": self.backend.healthy(),
            "loaded": self.loaded.describe() if self.loaded else None,
            "pool": self.pool.status(),
            "background": self.running_background(),
            "home": str(config.saos_home()),
        }

    def op_shutdown(self, args: dict[str, Any]) -> dict[str, Any]:
        running = self.running_background()
        if running:
            raise SaosError(ErrorCode.BUSY, f"detached scans are still running ({', '.join(running)}); cancel them with saos job cancel "
                                            "or wait for them (saos scan --show), then stop the daemon", {"background": running})
        self._check_not_dirty(bool(args.get("discard", False)), "exiting")
        self.stopping = True
        return {"stopping": True, "discarded": self.loaded.describe() if self.loaded and self.loaded.dirty else None}

    def op_import(self, args: dict[str, Any]) -> dict[str, Any]:
        job = self._job(args)
        src = Path(_arg(args, "src", str))
        if not src.is_absolute():
            raise SaosError(ErrorCode.BAD_ARGS, "src must be an absolute path")
        if not src.is_file():
            raise SaosError(ErrorCode.FILE_NOT_FOUND, f"source lens file does not exist: {src}")
        if src.suffix.lower() != jobs.LENS_SUFFIX:
            raise SaosError(ErrorCode.BAD_ARGS, f"only {jobs.LENS_SUFFIX} files can be imported")
        name = _arg(args, "name", str, default=src.name)
        dest = job.resolve_lens(name, must_exist=False)
        if job.is_archive_lens(dest):
            raise SaosError(ErrorCode.BAD_ARGS, "lenses/rounds/ and lenses/captures/ hold evidence written by the tools; import under another name")
        if self.loaded is not None and self.loaded.path == dest:
            raise SaosError(ErrorCode.BAD_ARGS, f"{name} is loaded; an import cannot overwrite it")
        if lens_files.exists(dest) and not args.get("overwrite", False):
            raise SaosError(ErrorCode.FILE_EXISTS, f"job {job.id} already has {name}; pass overwrite to replace it")
        dest.parent.mkdir(parents=True, exist_ok=True)
        from saos.lens_files import copy_lens

        copy_lens(src, dest)
        return {"job": job.id, "file": job.relative_lens(dest), "source": str(src)}

    def op_load(self, args: dict[str, Any]) -> dict[str, Any]:
        job = self._job(args)
        path = job.resolve_lens(_arg(args, "file", str), must_exist=True)
        lens_files.require_native(path)
        self._check_not_dirty(bool(args.get("discard", False)), "loading another lens")
        self.loaded = None
        self.backend.load(path)
        self.loaded = Loaded(job, path)
        rel = job.relative_lens(path)
        job.update_state(status="active", current_lens=rel)
        return {"job": job.id, "file": rel, "num_surfaces": len(self.backend.surfaces()), **self._object_count()}

    def op_unload(self, args: dict[str, Any]) -> dict[str, Any]:
        job = self._job(args)
        if self.loaded is None:
            return {"job": job.id, "unloaded": None}
        loaded = self._require_loaded(job)
        self._check_not_dirty(bool(args.get("discard", False)), "unloading")
        self.backend.new_system()
        self.loaded = None
        return {"job": job.id, "unloaded": loaded.describe()}

    def op_info(self, args: dict[str, Any]) -> dict[str, Any]:
        loaded = self._require_loaded(self._job(args))
        return {**loaded.describe(), "system": self.backend.system_info()}

    def op_metrics(self, args: dict[str, Any]) -> dict[str, Any]:
        from saos import live_worker, metrics

        job = self._job(args)
        loaded = self._require_loaded(job)
        action = _arg(args, "action", str, default="list")
        ctx = scripting.ScriptContext(self, job, {})
        if action == "list":
            return {"backend": self.active, "metrics": metrics.catalog(ctx), "selection": live_worker.selection(job)}
        if action == "select":
            items = live_worker.validate_selection(args.get("items"))
            reserved = {s["id"] for s in live_worker.demand_specs(job)}
            if any(item["key"] in reserved for item in items):
                raise SaosError(ErrorCode.BAD_ARGS, "selected metric keys must not conflict with demand ids")
            write_json(job.root / live_worker.SELECTION_FILE, items)
            self._submit_live(job)
            return {"selection": items, "file": live_worker.SELECTION_FILE}
        if action != "get":
            raise SaosError(ErrorCode.BAD_ARGS, "metrics action must be list, get or select")
        return {**loaded.describe(), "metric": metrics.measure(ctx, _arg(args, "id", str), **_arg(args, "params", dict, default={}))}

    def op_surfaces(self, args: dict[str, Any]) -> dict[str, Any]:
        loaded = self._require_loaded(self._job(args))
        objects = self.backend.objects()
        return {**loaded.describe(), "surfaces": self.backend.surfaces(), **({"objects": objects} if objects else {})}

    def _object_count(self) -> dict[str, Any]:
        info = self.backend.system_info()
        return {"num_objects": len(info["objects"])} if info.get("mode") == "non_sequential" else {}

    def op_describe(self, args: dict[str, Any]) -> dict[str, Any]:
        job = self._job(args)
        loaded = self._require_loaded(job)
        notes = _arg(args, "notes", dict, default=None)
        root = job.root / "models"
        root.mkdir(exist_ok=True)
        folder = root / f"{jobs.next_archive_number(root):03d}-{loaded.path.stem}"
        try:
            return self._describe_into(job, loaded, folder, notes, args)
        except BaseException:
            shutil.rmtree(folder, ignore_errors=True)
            raise

    def _describe_into(self, job, loaded, folder: Path, notes: dict[str, Any] | None, args: dict[str, Any]) -> dict[str, Any]:
        from saos import model_report

        if self.active == "rtc":
            desc = self.backend.describe_model(None)
            desc["layout"] = model_report.section_layout(self.backend.viz_data(None, full=False), folder)
        else:
            desc = self.backend.describe_model(folder, "layout")
        try:
            desc["interference"] = self.backend.interference()
        except SaosError as exc:
            desc["interference"] = {"error": exc.message}
        lens = loaded.path.relative_to(job.lenses_dir).as_posix()
        measured = model_report.measure_requirements(scripting.ScriptContext(self, job, {}))
        result = model_report.write(job, desc, folder, notes, lens, _arg(args, "lang", str, default=None), measured=measured)
        if notes is not None:
            notes_file = job.root / "notes" / f"model-{folder.name.split('-', 1)[0]}.json"
            write_json(notes_file, notes)
            job.seal(notes_file)
            result["notes"] = notes_file.relative_to(job.root).as_posix()
        return {**loaded.describe(), **result, "folder": folder.relative_to(job.root).as_posix()}

    def op_approve(self, args: dict[str, Any]) -> dict[str, Any]:
        from saos import model_gate

        return model_gate.approve(self._job(args), _arg(args, "model", str), str(args.get("quote") or ""), args.get("rebuild_reason") or "",
                                  via=str(args.get("via") or "cli"), reason=str(args.get("reason") or ""))

    def op_set(self, args: dict[str, Any]) -> dict[str, Any]:
        loaded = self._require_loaded(self._job(args))
        surface = _arg(args, "surface", int)
        param = _arg(args, "param", str)
        if "value" not in args:
            raise SaosError(ErrorCode.BAD_ARGS, "missing argument value")
        current = self.backend.surfaces()
        before = self.backend.surface_value(surface, param) if 0 <= surface < len(current) else None
        after = self.backend.set_surface(surface, param, args["value"])
        loaded.dirty = True
        return {**loaded.describe(), "surface": surface, "param": param, "before": before, "after": after.get(param)}

    def op_save(self, args: dict[str, Any]) -> dict[str, Any]:
        job = self._job(args)
        loaded = self._require_loaded(job)
        name = _arg(args, "file", str, default=None)
        target = loaded.path if name is None else job.resolve_lens(name, must_exist=False)
        if job.is_archive_lens(target):
            raise SaosError(ErrorCode.BAD_ARGS, "lenses/rounds/ and lenses/captures/ hold evidence written by the tools; save under another name")
        if target != loaded.path and lens_files.exists(target) and not args.get("overwrite", False):
            raise SaosError(ErrorCode.FILE_EXISTS, f"job {job.id} already has {name}; pass overwrite to replace it")
        verify = bool(args.get("verify", True))
        snapshot = self.backend.surfaces() if verify else None
        target.parent.mkdir(parents=True, exist_ok=True)
        self.backend.save_as(target)
        loaded.path = target
        loaded.dirty = False
        rel = job.relative_lens(target)
        job.update_state(current_lens=rel, last_saved=rel)
        result: dict[str, Any] = {"job": job.id, "file": rel, "verified": False}
        if verify:
            expected = snapshot or []
            reload_warnings: list[str] = []
            if self.active == "rtc":
                expected, reload_warnings = _normalize_rtc_reload_snapshot(expected)
            self.backend.load(target)
            diffs = compare_surfaces(expected, self.backend.surfaces())
            if diffs:
                raise SaosError(ErrorCode.VERIFY_FAILED, f"{rel} differs after reloading from the state before saving", {"diffs": diffs[:50]})
            result.update(verified=True, surfaces_checked=len(expected))
            if reload_warnings:
                result.setdefault("warnings", []).extend(reload_warnings)
        return result

    def op_build(self, args: dict[str, Any]) -> dict[str, Any]:
        job = self._job(args)
        presc = prescription.normalize(_arg(args, "prescription", dict))
        target = job.resolve_lens(_arg(args, "file", str), must_exist=False)
        if job.is_archive_lens(target):
            raise SaosError(ErrorCode.BAD_ARGS, "lenses/rounds/ and lenses/captures/ hold evidence written by the tools; save under another name")
        if lens_files.exists(target) and not args.get("overwrite", False):
            raise SaosError(ErrorCode.FILE_EXISTS, f"job {job.id} already has {job.relative_lens(target)}; pass overwrite to replace it")
        lens_files.require_native(target)
        self._check_not_dirty(bool(args.get("discard", False)), "building a new lens")
        self.loaded = None
        self.backend.build(presc)
        target.parent.mkdir(parents=True, exist_ok=True)
        self.backend.save_as(target)
        self.loaded = Loaded(job, target)
        rel = job.relative_lens(target)
        job.update_state(status="active", current_lens=rel, last_saved=rel)
        return {"job": job.id, "file": rel, "num_surfaces": len(self.backend.surfaces()), **self._object_count()}

    def op_analysis(self, args: dict[str, Any]) -> dict[str, Any]:
        job = self._job(args)
        if args.get("list"):
            return {"types": self.backend.analysis_types()}
        loaded = self._require_loaded(job)
        name = _arg(args, "type", str)
        folder = job.root / "analyses"
        folder.mkdir(exist_ok=True)
        stem = f"{jobs.next_archive_number(folder):03d}-{name}"
        data = self.backend.analysis(name, _arg(args, "settings", dict, default={}), folder / f"{stem}.txt")
        record = {"type": name, "lens": loaded.describe(), "time": jobs.now_iso(), **data}
        write_json(folder / f"{stem}.json", record)
        job.seal(*(p for p in (folder / f"{stem}.json", folder / f"{stem}.txt") if p.is_file()))
        rel = (folder / f"{stem}.json").relative_to(job.root).as_posix()
        brief = {**record, "grids": [{k: v for k, v in g.items() if k != "values"} for g in data["grids"]]}
        return {"file": rel, "text": f"analyses/{stem}.txt" if data.get("text_file") else None, **brief}

    def op_vary(self, args: dict[str, Any]) -> dict[str, Any]:
        if args.get("min") is not None or args.get("max") is not None:
            raise SaosError(ErrorCode.BAD_ARGS, "use boundary operands such as CTGT/CTLT/ETGT in the merit function")
        loaded = self._require_loaded(self._job(args))
        if args.get("config_rows") is not None:
            return self._vary_config(loaded, args)
        if args.get("objects") is not None:
            return self._vary_objects(loaded, args)
        param = _arg(args, "param", str)
        surfaces = _arg(args, "surfaces", list)
        if any(isinstance(s, bool) or not isinstance(s, int) for s in surfaces):
            raise SaosError(ErrorCode.BAD_ARGS, f"surfaces must be integers, got {surfaces!r}")
        on = bool(args.get("on", True))
        mode = _arg(args, "mode", str, default=None)
        catalog = _arg(args, "catalog", str, default=None)
        substitute = param == "material" and on and mode == "substitute"
        extra: dict[str, Any] = {}
        if substitute:
            catalog = self.backend.substitute_catalog(catalog)
            rows = self.backend.surfaces()
            glass = {int(s): str(rows[int(s)].get("material") or "") for s in surfaces if 0 <= int(s) < len(rows)}
            outside = [{"surface": s, "material": m} for s, m in glass.items() if m and self.backend.catalog_has(m, catalog) is False]
            extra = {"catalog": catalog or "all catalogs in use", "outside_catalog": outside}
            if outside:
                extra["note"] = (f"the current glass of surfaces {[o['surface'] for o in outside]} is not in {catalog}; substitution will "
                                 "replace it with glasses of that catalog. Pass --catalog per surface to stay with a maker")
        solves: dict[int, str] = {}
        try:
            for s in surfaces:
                solves[int(s)] = self.backend.vary(int(s), param, on, mode, catalog)
        except Exception as exc:
            if not (isinstance(exc, SaosError) and exc.code == ErrorCode.BAD_ARGS):
                loaded.dirty = True
            raise
        finally:
            if solves:
                loaded.dirty = True
        return {**loaded.describe(), "param": param, "solves": solves, **extra}

    def _vary_objects(self, loaded, args: dict[str, Any]) -> dict[str, Any]:
        objects = _arg(args, "objects", list)
        param = _arg(args, "param", str)
        group = _arg(args, "group", int, default=None)
        if any(isinstance(x, bool) or not isinstance(x, int) for x in objects):
            raise SaosError(ErrorCode.BAD_ARGS, f"objects must be integers, got {objects!r}")
        solves: dict[int, str] = {}
        try:
            for n in objects:
                solves[n] = self.backend.vary_object(group, n, param, bool(args.get("on", True)))
        finally:
            if solves:
                loaded.dirty = True
        return {**loaded.describe(), "param": param, "object_solves": solves}

    def _vary_config(self, loaded, args: dict[str, Any]) -> dict[str, Any]:
        rows = _arg(args, "config_rows", list)
        configs = _arg(args, "configs", list, default=None)
        if any(isinstance(x, bool) or not isinstance(x, int) for x in rows + (configs or [])):
            raise SaosError(ErrorCode.BAD_ARGS, "config_rows and configs must be integers")
        if args.get("param") is not None or args.get("surfaces"):
            raise SaosError(ErrorCode.BAD_ARGS, "give either --param with --surfaces or --config-rows, not both")
        try:
            solves = self.backend.vary_config(rows, configs, bool(args.get("on", True)))
        except SaosError as exc:
            if exc.code != ErrorCode.BAD_ARGS:
                loaded.dirty = True
            raise
        except Exception:
            loaded.dirty = True
            raise
        loaded.dirty = True
        return {**loaded.describe(), "config_solves": solves}

    def op_merit(self, args: dict[str, Any]) -> dict[str, Any]:
        job = self._job(args)
        loaded = self._require_loaded(job)
        action = _arg(args, "action", str)
        if action == "clear":
            self.backend.merit_clear()
        elif action == "wizard":
            self.backend.merit_wizard(_arg(args, "settings", dict, default={}))
        elif action == "add":
            self.backend.merit_add(_arg(args, "rows", list))
        elif action != "show":
            raise SaosError(ErrorCode.BAD_ARGS, f"unknown merit action {action}")
        if action != "show":
            loaded.dirty = True
        return {**loaded.describe(), "merit": self.backend.merit_value(), "rows": self.backend.merit_rows()}

    def _optimizer_hooks(self, job: jobs.Job, stage: str) -> Callable[[dict[str, Any]], None]:
        last_view = [time.monotonic()]

        def on_progress(data: dict[str, Any]) -> None:
            job.write_progress(stage=stage, **data)
            if time.monotonic() - last_view[0] >= VIEW_DURING_OPT_S:
                self.export_view(rays=False)
                self._submit_live(job, iteration=data.get("iteration", data.get("systems")), merit=data.get("merit"))
                last_view[0] = time.monotonic()

        return on_progress

    def _measure_ids(self, job: jobs.Job, args: dict[str, Any]) -> list[str] | None:
        from saos import demand

        spec = _arg(args, "measure", str, default=None)
        if not spec:
            return None
        specs = demand.checked(demand.load_job(job.root))
        if spec == "hard":
            return [s["id"] for s in specs if s["kind"] in demand.HARD_KINDS]
        if spec == "all":
            return [s["id"] for s in specs if s["goal"] is not None or "direction" in s]
        ids = list(dict.fromkeys(x.strip() for x in spec.split(",") if x.strip()))
        unknown = [i for i in ids if i not in {s["id"] for s in specs}]
        if unknown or not ids:
            raise SaosError(ErrorCode.BAD_ARGS, f"--measure: unknown check ids {unknown}" if unknown else "--measure lists no check id",
                            {"known": sorted(s["id"] for s in specs)})
        return ids

    def _measure_before(self, job: jobs.Job, ids: list[str] | None) -> dict[str, Any] | None:
        from saos import demand

        if ids is None:
            return None
        job.write_progress(stage="measure before")
        return demand.quick(scripting.ScriptContext(self, job, {}), ids)

    def _review(self, job: jobs.Job, ids: list[str] | None, before: dict[str, Any] | None) -> dict[str, Any]:
        from saos import demand

        out: dict[str, Any] = {}
        warnings: list[str] = []
        valid = True
        try:
            clash = self.backend.interference()
            out["interference"] = geometry.summary(clash)
            parts = geometry.parts_clash(self.backend, clash)
            if parts:
                out["parts_clash"] = parts
                valid = False
                warnings.append("parts cross or interpenetrate: the editor holds a physically invalid system")
        except Exception as exc:
            log.exception("interference check after the optimisation failed")
            out["interference"] = {"error": f"{type(exc).__name__}: {getattr(exc, 'message', exc)}"[:500]}
            valid = False
            warnings.append("the interference check after the run failed; check the lens before you trust it")
        if ids is not None and before is not None:
            job.write_progress(stage="measure after")
            try:
                after = demand.quick(scripting.ScriptContext(self, job, {}), ids)
            except Exception as exc:
                log.exception("measuring after the optimisation failed")
                out["measured"] = {"error": f"{type(exc).__name__}: {getattr(exc, 'message', exc)}"[:500]}
                out["valid"] = False
                out["warnings"] = [*warnings, "measuring the demand's checks after the run failed; the result is not judged"]
                return out

            def score(r: dict[str, Any], i: str) -> float:
                return float(r["gaps"].get(i, 0.0)) + float(r["pursuit"].get(i, 0.0))

            items = {i: {"before": before["values"].get(i), "after": after["values"].get(i),
                         "gap_before": score(before, i), "gap_after": score(after, i)} for i in ids}
            tol = 1e-9
            worse = [i for i, v in items.items() if v["gap_after"] > v["gap_before"] + tol * max(1.0, abs(v["gap_before"]))]
            better = [i for i, v in items.items() if v["gap_after"] < v["gap_before"] - tol * max(1.0, abs(v["gap_before"]))]
            out["measured"] = {"items": items, "shortfall": {"before": before["shortfall"], "after": after["shortfall"]},
                               "better": better, "worse": worse, "hard_failing": after["hard_failing"], "invalid": after["invalid"],
                               "errors": after["errors"]}
            if worse:
                warnings.append(f"the demand's checks got worse on {', '.join(worse)} whatever the merit function did")
            if after["hard_failing"] or after["invalid"] or after["errors"]:
                valid = False
                warnings.append("after the run, hard limits fail or checks give no valid value: "
                                f"{', '.join(after['hard_failing'] + after['invalid'] + sorted(after['errors']))}")
        out["valid"] = valid
        out["warnings"] = warnings
        return out

    def _run_budgeted_optimization(self, job, loaded, args, run):
        from saos.budget import Budget, Stop

        seconds = _arg(args, "max_seconds", (int, float), default=None)
        budget = Budget(seconds, job.cancel_requested)
        ids = self._measure_ids(job, args)
        result = {"initial_merit": None, "final_merit": None, "improved": False,
                  "converged": False, "succeeded": False}
        phase = "measure_before"
        try:
            with budget.interruptible():
                before = self._measure_before(job, ids)
            budget.check()
            phase = "optimization"
            try:
                result = run(budget.remaining())
            finally:
                loaded.dirty = True
            if not result.get("stopped_by"):
                loaded.mark_rtc(False)
            phase = "review"
            with budget.interruptible():
                review = self._review(job, ids, before)
            review["completed"] = True
        except Stop:
            result["stopped_by"] = result.get("stopped_by") or budget.stopped_by
            result["succeeded"] = False
            review = {"completed": False, "valid": False, "stopped_by": budget.stopped_by,
                      "phase": phase, "warnings": ["budget ended before the command and its review completed"]}
        if result.get("stopped_by"):
            job.write_progress(stopped_by=result["stopped_by"])
        result["optimizer_elapsed_s"] = result.get("elapsed_s")
        result["elapsed_s"] = round(time.monotonic() - budget.started, 3)
        result["budget_s"] = seconds
        top: dict[str, Any] = {}
        if review.get("parts_clash"):
            top = {"parts_clash": review["parts_clash"],
                   "hard_failing": (review.get("measured") or {}).get("hard_failing") or ["parts_clash"]}
        return {**loaded.describe(), **result, **top, "review": review}

    def op_optimize(self, args: dict[str, Any]) -> dict[str, Any]:
        if args.get("device") is not None:
            raise SaosError(ErrorCode.BAD_ARGS, "device is not a ZOS optimisation option")
        job = self._job(args)
        loaded = self._require_loaded(job)
        workflow.require_optimise(job, self.backend)
        def run(seconds):
            return self.backend.optimize(str(args.get("cycles", "auto")), args.get("cores") or config.compute_cores(),
                                         max_seconds=seconds, algorithm=_arg(args, "algorithm", str, default=None),
                                         on_progress=self._optimizer_hooks(job, "opt.local"), should_cancel=job.cancel_requested)
        return self._run_budgeted_optimization(job, loaded, args, run)

    def op_search(self, args: dict[str, Any]) -> dict[str, Any]:
        job = self._job(args)
        loaded = self._require_loaded(job)
        if args.get("method") is not None:
            raise SaosError(ErrorCode.BAD_ARGS, "method is not a ZOS search option; use native Hammer or Global")
        kind = _arg(args, "kind", str)
        if kind not in SEARCH_FILES:
            raise SaosError(ErrorCode.BAD_ARGS, f"kind must be one of {list(SEARCH_FILES)}")
        max_seconds = _arg(args, "max_seconds", (int, float))
        from saos.budget import Budget
        Budget(max_seconds)
        workflow.require_optimise(job, self.backend)
        native = self.backend.native_file() or loaded.path
        if not same_path(native.parent, loaded.path.parent):
            raise SaosError(ErrorCode.BAD_ARGS, f"the lens in memory was restored from a temporary copy ({native.name}), so {kind} search "
                            f"would write its systems outside the job; save it first (saos lens save, or --as NAME)",
                            {"native_file": str(native), "file": job.relative_lens(loaded.path)})
        lens_dir = loaded.path.parent
        pattern = SEARCH_FILES[kind].format(stem=glob.escape(native.stem))
        before = self._search_stamps(lens_dir, pattern)
        if kind in ("escape", "global") and before:
            raise SaosError(ErrorCode.BAD_ARGS, f"{len(before)} GLOPT_*.zmx files already lie next to {job.relative_lens(loaded.path)}; "
                            f"{kind} search would overwrite them. Save the lens elsewhere first (saos lens save --as NAME)")
        rel = _arg(args, "rel", (int, float), default=None)
        if rel is not None and (not math.isfinite(rel) or rel < 0):
            raise SaosError(ErrorCode.BAD_ARGS, f"rel must be a finite non-negative number, got {rel!r}")
        def run(seconds):
            try:
                extra = {"rel": float(rel)} if rel is not None else {}
                result = self.backend.optimize_search(kind, args.get("cores") or config.compute_cores(), max_seconds=seconds,
                                                      on_progress=self._optimizer_hooks(job, f"opt.{kind}"),
                                                      should_cancel=job.cancel_requested, **extra)
            finally:
                after = self._search_stamps(lens_dir, pattern)
                written = [lens_dir / name for name in sorted(after) if before.get(name) != after[name]]
                files = self._archive_search_files(job, kind, written)
            return {**result, "files": files}
        return self._run_budgeted_optimization(job, loaded, args, run)

    @staticmethod
    def _search_stamps(folder: Path, pattern: str) -> dict[str, int]:
        return {p.name: max(f.stat().st_mtime_ns for f in lens_files.files(p)) for p in lens_files.listing(folder, pattern)}

    @staticmethod
    def _archive_search_files(job: jobs.Job, kind: str, written: list[Path]) -> list[str]:
        if not written:
            return []
        root = job.lenses_dir / kind
        root.mkdir(parents=True, exist_ok=True)
        folder = root / f"{jobs.next_archive_number(root):03d}"
        folder.mkdir()
        out = []
        for p in written:
            for src in lens_files.files(p):
                shutil.move(str(src), folder / src.name)
            out.append(job.relative_lens(folder / p.name))
        return out

    def op_exec(self, args: dict[str, Any]) -> dict[str, Any]:
        job = self._job(args)
        if self.loaded is not None:
            self._require_loaded(job)
        try:
            return scripting.execute(self, job, _arg(args, "name", str), _arg(args, "source", str), _arg(args, "args", dict, default={}))
        finally:
            if self.loaded is not None and self.backend.healthy() and self.backend.needs_save():
                self.loaded.dirty = True

    def op_scan(self, args: dict[str, Any]) -> dict[str, Any]:
        from saos import scan

        job = self._job(args)
        plan = _arg(args, "plan", dict)
        refused = [k for k in OPTICSTUDIO_SCANS if k in plan]
        if refused and self.rtc_instance:
            raise SaosError(ErrorCode.BACKEND_UNSUPPORTED, f"{refused[0]} scans run on OpticStudio (they belong to delivery); "
                            "this daemon runs rtc only, so restart it with saos daemon start", {"backend": "rtc"})
        if "candidates" not in plan:
            self._require_loaded(job)
        return scan.run(scripting.ScriptContext(self, job, {}), plan, _arg(args, "workers", int, default=None),
                        detach=_arg(args, "detach", bool, default=False))

    def running_background(self) -> list[str]:
        return [name for name, thread in self.background.items() if thread.is_alive()]

    def op_check(self, args: dict[str, Any]) -> dict[str, Any]:
        job = self._job(args)
        self._require_loaded(job)
        return _warn_unclosed(self.loaded, workflow.check(scripting.ScriptContext(self, job, {}),
                                                          only=_arg(args, "only", list, default=None)))

    def op_round(self, args: dict[str, Any]) -> dict[str, Any]:
        job = self._job(args)
        self._require_loaded(job)
        ctx = scripting.ScriptContext(self, job, {})
        return _warn_unclosed(self.loaded, workflow.record_round(
            ctx, _arg(args, "tier", str, default=None), str(args.get("note", "")),
            merit=_arg(args, "merit", (int, float), default=None), viz=_arg(args, "viz", bool, default=True)))

    def op_confirm(self, args: dict[str, Any]) -> dict[str, Any]:
        job = self._job(args)
        loaded = self._require_loaded(job) if self.loaded is not None else None
        self._check_not_dirty(bool(args.get("discard", False)), "re-measuring a round")
        ctx = scripting.ScriptContext(self, job, {})
        try:
            result = workflow.confirm_round(ctx, _arg(args, "of", int, default=None), viz=_arg(args, "viz", bool, default=True))
        finally:
            if loaded is not None:
                self.backend.load(loaded.path)
                loaded.dirty = False
        return result

    def op_operand(self, args: dict[str, Any]) -> dict[str, Any]:
        loaded = self._require_loaded(self._job(args))
        name = _arg(args, "type", str)
        int1 = _arg(args, "int1", int, default=0)
        int2 = _arg(args, "int2", int, default=0)
        data = _arg(args, "data", list, default=[])
        value = self.backend.operand(name, int1, int2, data)
        return {**loaded.describe(), "type": name.upper(), "int1": int1, "int2": int2, "data": data, "value": value}


def _serve_one(daemon: Daemon, conn: Connection) -> None:
    if not conn.poll(REQUEST_READ_TIMEOUT_S):
        return
    try:
        request = decode(conn.recv_bytes())
        response = daemon.handle(request)
    except SaosError as exc:
        response = fail(exc)
    conn.send_bytes(encode(response))


def _acquire_unix_lock(lock_path: Path):
    import fcntl

    lock_path.parent.mkdir(parents=True, exist_ok=True)
    fh = lock_path.open("a+", encoding="utf-8")
    try:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        fh.close()
        raise
    return fh


def _release_unix_lock(fh) -> None:
    if fh is None:
        return
    try:
        fh.close()
    except OSError:
        pass


def serve(token: str = "") -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
        except AttributeError:
            pass
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    ddir = config.daemon_dir()
    ddir.mkdir(parents=True, exist_ok=True)
    error_file = ddir / "start_error.json"
    error_file.unlink(missing_ok=True)

    address = config.pipe_address()
    family = config.pipe_family()
    unix_lock = None
    if family == "AF_UNIX":
        sock_path = Path(address)
        try:
            unix_lock = _acquire_unix_lock(sock_path.with_suffix(".lock"))
        except OSError as exc:
            write_json(error_file, SaosError(ErrorCode.DAEMON_ALREADY_RUNNING, f"the socket is in use: {address} ({exc})").to_dict())
            return 1

    name = config.backend_name()
    log.info(_t("后台进程 %s 启动，后端 %s", "daemon %s starting, backend %s"), os.getpid(), name)
    start_zos = None
    eager = None
    try:
        if name in ("auto", "zos"):
            backend = make_backend("rtc")
            zos_info = backend.start()
            if name == "zos":
                zos = make_backend("zos")
                eager = (zos, zos.start())

            def start_zos():
                if eager is not None:
                    return eager
                zos = make_backend("zos")
                return zos, zos.start()
        else:
            backend = make_backend(name)
            zos_info = backend.start()
    except SaosError as exc:
        _release_unix_lock(unix_lock)
        log.error(_t("启动失败：%s", "start failed: %s"), exc.message)
        write_json(error_file, exc.to_dict())
        return 1
    except Exception as exc:
        _release_unix_lock(unix_lock)
        log.exception(_t("启动失败", "start failed"))
        write_json(error_file, SaosError(ErrorCode.DAEMON_START_FAILED, str(exc)).to_dict())
        return 1

    authkey = secrets.token_bytes(32)
    if family == "AF_UNIX":
        sock_path = Path(address)
        if sock_path.exists():
            prev = client.read_state()
            if prev and client.pid_alive(int(prev.get("pid", 0))):
                backend.close()
                if eager is not None:
                    eager[0].close()
                _release_unix_lock(unix_lock)
                write_json(error_file, SaosError(ErrorCode.DAEMON_ALREADY_RUNNING, f"the socket is in use: {address}").to_dict())
                return 1
            sock_path.unlink(missing_ok=True)
    try:
        listener = Listener(address, family=family, authkey=authkey)
    except OSError as exc:
        backend.close()
        if eager is not None:
            eager[0].close()
        _release_unix_lock(unix_lock)
        write_json(error_file, SaosError(ErrorCode.DAEMON_ALREADY_RUNNING, f"the named pipe is in use: {exc}").to_dict())
        return 1

    config.daemon_authkey_file().write_bytes(authkey)
    registry_entry = _register()
    daemon = Daemon(backend, zos_info, start_zos)
    if eager is not None:
        daemon._ensure_zos()
    daemon.state_base = {"pid": os.getpid(), "token": token, "address": config.pipe_address(),
                         "started_at": datetime.now().astimezone().isoformat(timespec="seconds")}
    daemon.write_state()
    log.info(_t("就绪：%s，%s %s", "ready: %s, %s %s"), config.pipe_address(), zos_info.get("backend", "zos"), zos_info.get("version"))
    try:
        while not daemon.stopping:
            try:
                conn = listener.accept()
            except Exception as exc:  # noqa: BLE001 - 认证失败等只影响单个连接
                log.warning(_t("拒绝连接：%s", "connection refused: %s"), exc)
                continue
            try:
                _serve_one(daemon, conn)
            except Exception:
                log.exception(_t("处理请求时出错", "error while handling a request"))
            finally:
                conn.close()
            daemon.idle()
    finally:
        log.info(_t("正在退出", "shutting down"))
        daemon.pool.close()
        daemon.close()
        listener.close()
        config.daemon_state_file().unlink(missing_ok=True)
        config.daemon_authkey_file().unlink(missing_ok=True)
        if registry_entry is not None:
            registry_entry.unlink(missing_ok=True)
        _release_unix_lock(unix_lock)
        log.info(_t("已退出", "stopped"))
    return 0


def _register() -> Path | None:
    entry = config.daemon_registry_dir() / f"{os.getpid()}.json"
    try:
        entry.parent.mkdir(parents=True, exist_ok=True)
        write_json(entry, {"pid": os.getpid(), "home": str(config.saos_home()),
                           "started_at": datetime.now().astimezone().isoformat(timespec="seconds")})
    except OSError as exc:
        log.warning(_t("写入本机 daemon 登记失败：%s", "registering the daemon machine-wide failed: %s"), exc)
        return None
    return entry
