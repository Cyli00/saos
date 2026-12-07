from __future__ import annotations

import json
from typing import Any

from saos import client, demand, i18n, jobs, ledger, model_gate
from saos.protocol import ErrorCode, SaosError, finite

STEPS = ("interview", "demand_confirm", "modeling", "model_approve", "design", "deliver")
ANALYSE_STEPS = ("analyse",)
FINAL = ("achieved", "exhausted", "limit", "stopped")


def _daemon() -> dict[str, Any]:
    state = client.read_state()
    if state is None or not client.pid_alive(int(state.get("pid", 0))):
        return {"running": False, "backend": None}
    backends = state.get("backends") or {}
    backend = backends.get("active") or (state.get("opticstudio") or {}).get("backend") or "zos"
    return {"running": True, "pid": state.get("pid"), "backend": backend,
            "dual": bool(backends.get("dual")), "zos_started": bool(backends.get("zos_started", backend != "rtc"))}


def exploration_of(job: jobs.Job) -> dict[str, Any] | None:
    root = job.root / "scans"
    plans = sorted(root.glob("*/plan.json")) if root.is_dir() else []
    for plan_file in reversed(plans):
        try:
            plan = json.loads(plan_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if plan.get("mode") != "candidates":
            continue
        out: dict[str, Any] = {"folder": plan_file.parent.relative_to(job.root).as_posix(), "candidates": len(plan.get("candidates") or []),
                               "finished": False, "kept": None}
        try:
            result = json.loads((plan_file.parent / "result.json").read_text(encoding="utf-8"))
            out.update(finished=True, kept=len(result.get("kept") or []))
        except (OSError, ValueError):
            pass
        return out
    return None


def starts_of(job: jobs.Job) -> dict[str, Any] | None:
    for path in sorted((job.root / "explore" / "starts").glob("*/generated.json"), reverse=True):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return {"count": data["count"], "not_evaluated": len(data.get("not_evaluated", [])),
                    "folder": path.parent.relative_to(job.root).as_posix()}
        except (OSError, ValueError, KeyError):
            continue
    return None


def starts_detail(job: jobs.Job) -> dict[str, Any]:
    paths = sorted((job.root / "explore" / "starts").glob("*/generated.json"), reverse=True)
    if not paths:
        return {"generated": None, "scans": []}
    folder = paths[0].parent
    data = json.loads(paths[0].read_text(encoding="utf-8"))
    candidates = []
    for c in data.get("candidates", []):
        p = c.get("prediction") or {}
        third = (p.get("third_order") or {}).get("totals") or {}
        candidates.append({"id": c["id"], "form": c.get("form"), "provenance": c.get("provenance") or {},
                           "constraints": c.get("constraints") or {}, "first_order": p.get("first_order"),
                           "petzval": p.get("petzval"), "seidel": list(((p.get("third_order") or {}).get("totals") or {}).values()),
                           "chromatic": {k: third.get(k) for k in ("LchC", "TchC") if k in third},
                           "incidence_max": max((s["max_deg"] for s in (p.get("incidence") or {}).get("surfaces", []) if s.get("max_deg") is not None), default=None),
                           "errors": p.get("errors") or {}})
    rel = folder.relative_to(job.root).as_posix()
    scans = []
    for plan_file in sorted((job.root / "scans").glob("*/plan.json")) if (job.root / "scans").is_dir() else []:
        try:
            plan = json.loads(plan_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if plan.get("generation") != rel:
            continue
        result_file = plan_file.parent / "result.json"
        rows = []
        if result_file.is_file():
            try:
                result = json.loads(result_file.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                result = {}
            rows = [{k: r.get(k) for k in ("id", "verdict", "valid", "shortfall", "start_shortfall", "problems", "numeric_warnings",
                                           "still_improving", "kept", "error")} for r in result.get("rows", [])]
        stages_ = plan.get("stages") or []
        scans.append({"folder": plan_file.parent.relative_to(job.root).as_posix(), "finished": result_file.is_file(),
                      "budget_s": sum(float(next(iter(s.values())).get("max_seconds", 0)) for s in stages_),
                      "optimised": bool(stages_), "rows": rows,
                      "page": (plan_file.parent / "index.html").relative_to(job.root).as_posix() if (plan_file.parent / "index.html").is_file() else None})
    return {"generated": {"folder": rel, "constraints": data.get("constraints"), "allow_extrapolation": data.get("allow_extrapolation"),
                          "excluded": data.get("excluded", []), "not_evaluated": data.get("not_evaluated", []), "candidates": candidates},
            "scans": scans}


def rounds_of(job: jobs.Job) -> list[dict[str, Any]]:
    out = []
    try:
        current_demand = demand.load_job(job.root)
    except SaosError:
        current_demand = None
    for r in ledger.load(job.root / ledger.LEDGER_FILE, current_demand):
        evaluation = r.get("evaluation") or ""
        folder = evaluation.rsplit("/", 1)[0] if evaluation else ""
        viz_path = (job.root / folder / "viz.json") if folder else None
        has_viz = bool(viz_path is not None and viz_path.is_file())
        viz_mtime = viz_path.stat().st_mtime_ns if has_viz and viz_path is not None else None
        out.append({"round": r["round"], "tiers": ledger.tiers_of(r), "note": r.get("note", ""), "shortfall": finite(r["shortfall"]),
                    "achieved": bool(r.get("achieved")), "deliverable": ledger.deliverable(r), "time": r.get("time"),
                    "evaluation": evaluation, "demand_sha": ledger.version(r)[0], "viz": has_viz, "viz_mtime": viz_mtime,
                    "backend": r.get("backend", "zos"),
                    **({"confirmed_by": r["confirmed_by"], "agrees": bool(r.get("agrees"))} if r.get("confirmed_by") is not None else {}),
                    "values": {k: finite(v) for k, v in (r.get("values") or {}).items()},
                    "failing": ({k: finite(v) for k, v in r["failing"].items()} if isinstance(r.get("failing"), dict) else None)})
    return out


def metric_items(d: dict[str, Any], metrics: list[str] | None) -> list[dict[str, Any]]:
    if metrics is None:
        metrics = [s["id"] for s in demand.checked(d)]
    entries = {e["id"]: (section, e) for section in demand.SECTIONS for e in d.get(section) or []}
    out = []
    for k in metrics:
        section, e = entries.get(k, (None, {}))
        bound = e.get("goal") or e.get("must") or e.get("range") or ({"equals": e["value"]} if section == "constants" and "value" in e else None)
        out.append({"id": k, "section": section, "missing": section is None, "description": e.get("description"), "unit": e.get("unit"),
                    "bound": bound, "direction": "minimize" if e.get("minimize") is not None else "maximize" if e.get("maximize") is not None else None})
    return out


def _report_current(root) -> bool:
    report = root / "report" / "index.html"
    if not report.is_file():
        return False
    inputs = [root / name for name in (ledger.LEDGER_FILE, ledger.STOPS_FILE, ledger.RULED_OUT_FILE)]
    scans = root / "scans"
    for folder in sorted((p for p in scans.iterdir() if p.is_dir()), key=lambda p: p.name, reverse=True) if scans.is_dir() else ():
        result = folder / "result.json"
        try:
            if not result.is_file() or "tolerance" not in json.loads((folder / "plan.json").read_text(encoding="utf-8")):
                continue
            data = json.loads(result.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if data.get("mode") == "tolerance" and not data.get("cancelled"):
            inputs.append(result)
            break
    made = report.stat().st_mtime
    return all(made >= p.stat().st_mtime for p in inputs if p.is_file())


def pending_revisions(job: jobs.Job, sha: str, demand_confirmed: bool) -> list[dict[str, Any]]:
    root = job.root
    models = sorted(p for p in (root / "models").glob("*/model.json")) if (root / "models").is_dir() else []
    latest = models[-1].parent if models else None
    open_targets = set()
    if not demand_confirmed:
        open_targets.add(("demand", sha))
    if latest is not None and not (latest / model_gate.APPROVAL_FILE).is_file():
        open_targets.add(("model", latest.relative_to(root).as_posix()))
    return [r for r in jobs.revisions(root) if (r.get("gate"), r.get("target")) in open_targets]


def snapshot(job: jobs.Job) -> dict[str, Any]:
    root = job.root
    status = dict.fromkeys(STEPS, "pending")
    detail: dict[str, Any] = {}
    job_state = job.read_state()
    ui = job_state.get("ui") or {}
    out: dict[str, Any] = {"job": job.id, "name": job_state.get("name"), "mode": job.mode, "daemon": _daemon(), "progress": None,
                           "blocking": [], "decision": None, "rounds": rounds_of(job), "ui": ui, "revisions": []}
    try:
        out["metrics"] = json.loads((root / jobs.METRICS_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        out["metrics"] = None
    view = root / jobs.VIEW_FILE
    out["live"] = view.stat().st_mtime_ns if view.is_file() else None
    progress = job.read_progress()
    if progress and progress.get("status") == "running":
        out["progress"] = progress
    else:
        detached = jobs.detached_runs(job.root)
        if detached:
            out["progress"] = {**detached[-1], "detail": detached[-1]["folder"]}

    if job.mode == "analyse":
        out["lang"] = i18n.resolve()
        return {**out, "steps": [{"id": "analyse", "status": "active", "detail": {"lens": job_state.get("current_lens")}}],
                "current": "analyse"}
    out["feasibility"] = (root / "explore" / "feasibility" / "README.md").is_file()
    try:
        d = demand.load_job(root)
    except SaosError as exc:
        status["interview"] = "active"
        detail["interview"] = "no_demand" if exc.code == ErrorCode.FILE_NOT_FOUND else "invalid_demand"
        out["lang"] = i18n.resolve()
        return {**out, "steps": [{"id": s, "status": status[s], "detail": detail.get(s)} for s in STEPS], "current": "interview"}

    out["lang"] = i18n.resolve(d.get("lang"))
    out["metric_items"] = metric_items(d, ui.get("metrics"))
    try:
        jobs.require_zos_history(root)
    except SaosError as exc:
        status["design"] = "blocked"
        out["blocking"] = [{"question": exc.message, "blocking": True}]
        return {**out, "steps": [{"id": key, "status": status[key], "detail": {"legacy": True} if key == "design" else None}
                                for key in STEPS], "current": "design"}
    sha = demand.digest(d)
    csha = demand.compute_digest(d)
    status["interview"] = "done"
    confirmed = demand.confirmation_for(root, sha, d) is not None
    out["revisions"] = pending_revisions(job, sha, confirmed)
    if not confirmed:
        status["demand_confirm"] = "waiting"
        detail["demand_confirm"] = "reconfirm" if demand.confirmations(root) else "first"
        current = "demand_confirm"
    else:
        status["demand_confirm"] = "done"
        models = sorted(p for p in (root / "models").glob("*/model.json")) if (root / "models").is_dir() else []
        approved = [m for m in models if (m.parent / model_gate.APPROVAL_FILE).is_file()]
        latest_approved = False
        out["model_evidence"] = []
        needs_description = False
        latest = {}
        try:
            latest = json.loads(models[-1].read_text(encoding="utf-8")) if models else {}
            current_model = latest.get("model")
            live = json.loads(view.read_text(encoding="utf-8")) if view.is_file() else {}
            live_lens, current_lens = live.get("lens"), job.read_state().get("current_lens")
            same_lens = (isinstance(live_lens, str) and isinstance(current_lens, str)
                         and job.resolve_lens(live_lens, must_exist=False) == job.resolve_lens(current_lens, must_exist=False))
            live_is_newer = bool(models) and view.is_file() and view.stat().st_mtime_ns >= models[-1].stat().st_mtime_ns
            if live.get("model") and same_lens and live_is_newer:
                current_model = live["model"]
                env = (latest.get("notes") or {}).get("environment") or []
                needs_description = not latest.get("model") or bool(model_gate.structure_changes(latest["model"], current_model, env))
            if approved and current_model:
                matched = model_gate.require_approved(job, current_model)
                latest_approved = True
                out["model_evidence"] = matched["evidence_problems"]
                if matched["legacy_unsealed"]:
                    out["model_evidence"].append({"path": matched["model"], "code": "LEGACY_UNSEALED"})
            elif approved:
                latest_approved = bool((models[-1].parent / model_gate.APPROVAL_FILE).is_file())
        except SaosError as exc:
            out["model_evidence"] = exc.details.get("problems", [])
        except (OSError, ValueError, KeyError):
            pass
        explored = exploration_of(job)
        generated = starts_of(job)
        if generated is not None:
            detail["modeling"] = {"starts": generated}
        if explored is not None:
            detail.setdefault("modeling", {})["exploration"] = explored
        if needs_description and not latest_approved:
            status["modeling"] = "active"
            detail.setdefault("modeling", {})["needs_description"] = True
            current = "modeling"
        elif not approved and not models:
            status["modeling"] = "active"
            current = "modeling"
        elif models and not latest_approved:
            status["modeling"] = "done"
            status["model_approve"] = "waiting"
            detail["model_approve"] = models[-1].parent.relative_to(root).as_posix()
            current = "model_approve"
        else:
            status["modeling"] = status["model_approve"] = "done"
            rows = ledger.load(root / ledger.LEDGER_FILE, d)
            in_version = [r for r in ledger.current_window(rows) if ledger.version(r)[0] == csha] if rows else []
            decision = None
            if in_version:
                decision = ledger.decide(rows, d["stop"], ledger.stop_for(root, csha, d), ledger.ruled_out_for(root, csha, d))
                out["decision"] = {k: finite(v) if isinstance(v, float) else v for k, v in decision.items() if k != "stopped"}
            detail["design"] = {"rounds": len(in_version), "last": out["rounds"][-1] if in_version else None,
                                "rtc_unclosed": bool(job_state.get("rtc_unclosed"))}
            if decision is not None and "confirm_failed" in decision:
                detail["design"]["confirm_failed"] = decision["confirm_failed"]
            if decision is not None and decision["status"] in FINAL:
                status["design"] = "done"
                status["deliver"] = "done" if _report_current(root) else "active"
                current = "deliver"
                detail["deliver"] = decision["status"]
                shown = ledger.deliver_round(ledger.current_window(rows))
                if not ledger.confirmed(shown):
                    out["confirm_pending"] = shown["round"]
            else:
                status["design"] = "active"
                current = "design"
        if ledger.stopped_before_rounds(root, csha, d) is not None:
            status["modeling"] = "done"
            status["model_approve"] = status["design"] = "pending"
            status["deliver"] = "done" if _report_current(root) else "active"
            current = "deliver"
            detail["deliver"] = "stopped"
            out["no_design"] = True
        blocking = demand.blocking_questions(d)
        if blocking and status[current] in ("active", "waiting"):
            status[current] = "blocked"
            out["blocking"] = blocking
    return {**out, "steps": [{"id": s, "status": status[s], "detail": detail.get(s)} for s in STEPS], "current": current}
