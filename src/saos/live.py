from __future__ import annotations

import json
import math
import os
import time
from typing import Any

from saos import demand, jobs, metrics, scripting, workflow
from saos.protocol import SaosError, finite, write_json

BUDGET_ENV = "SAOS_LIVE_S"
DEFAULT_BUDGET_S = 3.0


def budget_s() -> float:
    raw = os.environ.get(BUDGET_ENV, "")
    try:
        value = float(raw) if raw.strip() else DEFAULT_BUDGET_S
    except ValueError:
        return DEFAULT_BUDGET_S
    return max(value, 0.0) if math.isfinite(value) else DEFAULT_BUDGET_S


def read(job: jobs.Job) -> dict[str, Any]:
    try:
        data = json.loads((job.root / jobs.METRICS_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"items": {}}
    if not isinstance(data, dict) or not isinstance(data.get("items"), dict):
        return {"items": {}}
    return data


def _entry(value: Any, view: str, source: str, *, gap: Any = None, error: Any = None, duration_s: Any = None) -> dict[str, Any]:
    out = {"value": finite(value), "view": view, "source": source, "t": time.time()}
    if finite(gap) is not None:
        out["gap"] = finite(gap)
    if error:
        out["error"] = str(error)[:300]
    if finite(duration_s) is not None:
        out["duration_s"] = finite(duration_s)
    return out


def record(job: jobs.Job, evaluation: dict[str, Any], *, view: str, source: str) -> None:
    from saos.live_worker import WRITE_LOCK

    with WRITE_LOCK:
        _record(job, evaluation, view=view, source=source)


def _record(job: jobs.Job, evaluation: dict[str, Any], *, view: str, source: str) -> None:
    data = read(job)
    for item in evaluation.get("items") or []:
        entry = _entry(item.get("value"), view, source, gap=item.get("shortfall"), error=item.get("error"),
                       duration_s=item.get("duration_s"))
        evidence = item.get("evidence") or {}
        if evidence.get("metric") and evidence.get("result"):
            result = json.loads(jobs.inside(job.root, evidence["result"]).read_text(encoding="utf-8"))
            entry = {**result, **entry, "metric_id": result["id"], "id": item["id"], "goal": item.get("goal"),
                     "passed": item.get("passed"), "display_only": False, **metrics.picked(evidence["metric"])}
        data["items"][item["id"]] = entry
    if not evaluation.get("partial"):
        data["shortfall"] = {"value": finite(evaluation.get("shortfall")), "view": view, "source": source}
    data.update(view=view, evidence=evaluation.get("evidence_file"), updated=jobs.now_iso())
    data["live"] = {"status": "recorded", "view": view, "source": source}
    write_json(job.root / jobs.METRICS_FILE, data)


def measure(daemon: Any, job: jobs.Job, view: str) -> dict[str, Any]:
    backend = daemon.backend
    data = read(job)
    data.pop("error", None)
    data.update(view=view, backend=backend.identity().get("backend"), budget_s=budget_s())
    started = time.monotonic()
    try:
        merit = float(backend.merit_value())
        data["merit"] = finite(merit)
        data["merit_error"] = None if math.isfinite(merit) else "a merit row cannot be computed"
    except Exception as exc:  # noqa: BLE001 - 没有评价函数时只是没有这个值
        data.update(merit=None, merit_error=f"{type(exc).__name__}: {getattr(exc, 'message', exc)}"[:300])
    try:
        d, scripts = demand._prepared(job.root)
    except SaosError as exc:
        data["error"] = exc.message[:300]
        return _write(job, data, started)
    budget = data["budget_s"]
    method = demand.method_digest(scripts)
    if budget <= 0 or (data.get("paused") or {}).get("method_sha") == method:
        return _write(job, data, started)
    data.pop("paused", None)
    specs = demand.checked(d)
    items = data["items"]
    slow = [s["id"] for s in specs if (finite((items.get(s["id"]) or {}).get("duration_s")) or 0.0) > budget]
    order = sorted((s["id"] for s in specs if s["id"] not in slow), key=lambda i: (items.get(i) or {}).get("t", 0.0))
    before = backend.surfaces()
    res = demand.quick(scripting.ScriptContext(daemon, job, {}), order, deadline=started + budget)
    changed = workflow.lens_changes(before, backend.surfaces())
    if changed:
        if daemon.loaded is not None:
            daemon.loaded.dirty = True
        data["paused"] = {"method_sha": method, "changes": changed[:30]}
    for item_id, value in res["values"].items():
        result = res.get("metric_results", {}).get(item_id, {})
        items[item_id] = {**result, **_entry(value, view, "live", gap=res["gaps"].get(item_id), error=res["errors"].get(item_id),
                                          duration_s=res["durations"].get(item_id))}
        if result:
            spec = next(s for s in specs if s["id"] == item_id)
            items[item_id].update(id=item_id, metric_id=result["id"], goal=spec["goal"], display_only=False,
                                  **metrics.picked(spec["check"]["metric"]))
            if spec["goal"] is not None:
                items[item_id]["passed"] = res["gaps"].get(item_id) == 0
    from saos import live_worker

    for extra in live_worker.selection(job):
        if time.monotonic() >= started + budget:
            break
        ctx = scripting.ScriptContext(daemon, job, {})
        try:
            result = metrics.measure(ctx, extra["id"], **extra.get("params", {}))
            items[extra["key"]] = {**result, **_entry(metrics.scalar(result, extra), view, "live"),
                                    "id": extra["key"], "metric_id": result["id"], "display_only": True, **metrics.picked(extra)}
        except Exception as exc:
            if not backend.healthy():
                raise
            items[extra["key"]] = {**_entry(None, view, "live", error=exc), "id": extra["key"],
                                    "metric_id": extra["id"], "display_only": True, **metrics.picked(extra)}
    pursued = [s["id"] for s in specs if s["goal"] is not None or "direction" in s]
    if all(i in res["values"] for i in pursued):
        data["shortfall"] = {"value": finite(res["shortfall"]), "view": view, "source": "live"}
    data.update(slow=slow, skipped=res["skipped"])
    return _write(job, data, started)


def _write(job: jobs.Job, data: dict[str, Any], started: float) -> dict[str, Any]:
    data.update(updated=jobs.now_iso(), elapsed_s=round(time.monotonic() - started, 3))
    write_json(job.root / jobs.METRICS_FILE, data)
    return data
