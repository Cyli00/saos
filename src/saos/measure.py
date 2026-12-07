from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Any

from saos import config, jobs
from saos.protocol import ErrorCode, SaosError, finite, trust

KINDS = ("operand", "metric")


def _spec(check: Any) -> tuple[str, dict[str, Any]]:
    if not isinstance(check, dict) or len(check) != 1 or next(iter(check)) not in KINDS:
        raise SaosError(ErrorCode.BAD_ARGS, "each --check is one of {operand: {type, int1, int2, data}} or {metric: {id, params, pick}}, "
                        "as in a demand check; scripts run through saos exec, analyses through saos lens analysis",
                        {"got": check})
    kind, spec = next(iter(check.items()))
    if not isinstance(spec, dict) or ("type" if kind == "operand" else "id") not in spec:
        raise SaosError(ErrorCode.BAD_ARGS, f"{kind} needs {'type' if kind == 'operand' else 'id'}", {"got": check})
    return kind, spec


def _one(ctx, kind: str, spec: dict[str, Any]) -> Any:
    if kind == "operand":
        return ctx.backend.operand(str(spec["type"]), int(spec.get("int1", 0)), int(spec.get("int2", 0)),
                                   [float(x) for x in spec.get("data", [])])
    from saos import metrics

    return metrics.scalar(metrics.measure(ctx, spec["id"], **(spec.get("params") or {})), spec)


def run(lens: Path, checks: list[Any], *, job_root: Path | None = None, demand_ids: list[str] | None = None,
        demand: bool = False) -> dict[str, Any]:
    from saos.backend.rtc import RtcBackend
    from saos.parallel import WorkerContext

    lens = Path(lens)
    if not lens.is_file():
        raise SaosError(ErrorCode.FILE_NOT_FOUND, f"lens file not found: {lens}")
    specs = [_spec(c) for c in checks]
    if demand and job_root is None:
        raise SaosError(ErrorCode.BAD_ARGS, "--demand measures a job's demand checks; give --job")
    if not specs and not demand:
        raise SaosError(ErrorCode.BAD_ARGS, "give at least one --check, or --demand with --job")
    backend = RtcBackend(None, glass_dir=config.glass_dir(), standalone=True)
    try:
        backend.load(lens)
    except SaosError as exc:
        if exc.code == ErrorCode.BACKEND_UNSUPPORTED:
            exc.message += "; uv run saos backends --lens says why, and the daemon measures it on OpticStudio"
        raise
    paths = backend.unverified()
    with tempfile.TemporaryDirectory(prefix="saos-measure-") as scratch:
        ctx = WorkerContext(backend, Path(job_root) if job_root else Path(scratch), lens, 0)

        def graded(compute, single: bool = False) -> dict[str, Any]:
            backend.take_used()
            try:
                value = compute()
            except SaosError as exc:
                if exc.code == ErrorCode.BACKEND_UNSUPPORTED:
                    return {"value": None, "trust": "refused", "error": exc.message}
                raise
            raw = backend.take_used()
            used = backend.unreconciled(raw)
            provenance = {"unverified": paths, "operands_unverified": used}
            affecting = {"unverified_affecting": backend.affected_by(raw)} if single else {}
            return {"value": value, "trust": trust("rtc", {**provenance, **affecting}), **affecting,
                    **({"operands_unverified": used} if used else {})}

        items = []
        for kind, spec in specs:
            out = graded(lambda kind=kind, spec=spec: _one(ctx, kind, spec), single=kind == "operand")
            items.append({"check": {kind: spec}, **out, "value": finite(out["value"])})
        result: dict[str, Any] = {"lens": str(lens), "computed_by": {**backend.identity(), "unverified": paths}, "items": items}
        if demand:
            from saos import demand as demand_mod

            d = demand_mod.load_job(Path(job_root))
            wanted = demand_ids or [s["id"] for s in demand_mod.checked(d) if s["goal"] is not None or "direction" in s]
            rows = []
            kinds = {s["id"]: next(iter(s["check"])) for s in demand_mod.checked(d)}
            for item_id in dict.fromkeys(wanted):
                out = graded(lambda item_id=item_id: demand_mod.quick(ctx, [item_id]), single=kinds.get(item_id) == "operand")
                quick = out.pop("value") or {}
                error = (quick.get("errors") or {}).get(item_id)
                if error and (quick.get("error_kinds") or {}).get(item_id) == "backend":
                    out = {"trust": "refused"}
                elif error:
                    out = {}
                rows.append({"id": item_id, "value": finite((quick.get("values") or {}).get(item_id)), **out,
                             **({"error": error} if error else {})})
            result["demand"] = rows
    return result


def resolve(lens: str, job: str | None) -> tuple[Path, Path | None]:
    if job:
        j = jobs.get_job(job)
        return j.resolve_lens(lens, must_exist=True), j.root
    return Path(lens), None
