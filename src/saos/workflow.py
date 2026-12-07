from __future__ import annotations

import hashlib
import json
import math
import time
from pathlib import Path
from typing import Any

from saos import demand, jobs, ledger, lens_files, model_gate
from saos.demand import TIERS
from saos.backend.base import merit_or_none
from saos.protocol import ErrorCode, SaosError, jsonable, write_json

REVIEW_AFTER = 2
DOUBT_AFTER = 2


def check(ctx, only: list[str] | None = None) -> dict[str, Any]:
    if ctx.lens is None:
        raise SaosError(ErrorCode.NO_LENS_LOADED, f"job {ctx.job.id} has no lens loaded")
    before, _ = lens_state(ctx)
    result = {**ctx.describe(), **demand.evaluate(ctx, demand.load_job(ctx.job.root), only=only)}
    after, _ = lens_state(ctx)
    changed = lens_changes(before, after)
    if changed:
        result["lens_modified_by_checks"] = changed[:30]
    return result


def preflight(root: Path) -> tuple[dict[str, Any], str, str]:
    jobs.require_zos_history(root)
    d = demand.load_job(root)
    confirmed = demand.confirmation_for(root, demand.digest(d), d)
    if confirmed is None:
        raise SaosError(ErrorCode.DEMAND_NOT_CONFIRMED, "this version of the demand has no user confirmation: show it to the user, then record their words with saos demand confirm",
                        {"demand_sha": demand.digest(d)})
    blocking = demand.blocking_questions(d)
    if blocking:
        raise SaosError(ErrorCode.DEMAND_BLOCKED, "the demand has blocking open questions; ask the user before spending compute", {"blocking_questions": blocking})
    return d, demand.compute_digest(d), hashlib.sha256(confirmed["quote"].encode("utf-8")).hexdigest()[:16]


def require_optimise(job, backend) -> tuple[dict[str, Any], str]:
    h, sha, _ = preflight(job.root)
    problems: list[dict[str, Any]] = []
    if model_gate.approvals(job, problems=problems) or problems:
        model_gate.require_approved(job, backend.describe_model(None))
    return h, sha


def doubts(d: dict[str, Any], window: list[dict[str, Any]]) -> list[str]:
    valid = [r for r in window if ledger.valid(r)]
    if not valid:
        return []
    out = []
    current = valid[-1]
    weak = {w["id"]: w for w in demand.weak_basis(d)}
    for item in demand.checked(d):
        k = item["id"]
        run = 0
        for r in reversed(valid):
            v = (r.get("values") or {}).get(k)
            if isinstance(v, (int, float)) and math.isfinite(v):
                break
            run += 1
        if run >= DOUBT_AFTER:
            out.append(f"{k} has had no valid value for {run} rounds: recheck its preconditions and the structure, "
                       "or whether the demand asks for something this setup cannot give")
        if item["kind"] in demand.HARD_KINDS and len(valid) >= DOUBT_AFTER and all(k in (r.get("hard_failing") or []) for r in valid):
            out.append(f"{k} has not been met in any of the {len(valid)} rounds of this demand version: is the limit right (source: {_source(d, k)})?")
        if k in (current.get("failing") or {}) and k in weak:
            out.append(f"{k} fails and its limit rests on {weak[k]['source'] or 'no source'}: confirm the limit with the user before spending more compute")
    return out


def _source(d: dict[str, Any], item_id: str) -> str:
    entry = next((e for s in demand.SECTIONS for e in d.get(s) or [] if e["id"] == item_id), {})
    return str(entry.get("source") or "none")


def brief(d: dict[str, Any], evaluation: dict[str, Any], decision: dict[str, Any], window: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    objectives = [{k: i.get(k) for k in ("id", "origin", "weight", "value", "goal", "direction", "ideal", "pursuit", "wish", "passed", "wish_met") if k in i}
                  for i in evaluation["items"] if i["kind"] == "objective"]
    stalled = decision.get("rounds_without_gain", 0) >= REVIEW_AFTER
    escalating = decision.get("next_tier") in ("global", "structure")
    review = None
    if decision["status"] in ("exhausted", "limit", "stopped") or stalled or escalating:
        why = (f"rounds stopped ({decision['status']})" if decision["status"] in ("exhausted", "limit", "stopped")
               else f"{decision['rounds_without_gain']} rounds without a clear gain" if stalled
               else f"next tier is {decision['next_tier']}")
        review = (f"{why}. Before spending more compute, reread the demand summary and your first-order analysis. If the demand, "
                  "the structure or a measurement looks wrong or unreachable, stop and ask the user, with the evidence, its impact and options.")
    far = demand.reach(d, {i["id"]: i.get("value") for i in evaluation["items"]})["blocking"]
    before = demand.reach(d, window[-2].get("values") or {})["blocking"] if window and len(window) > 1 else []
    newly_far = sorted(set(far) - set(before))
    if newly_far:
        warning = (f"{newly_far} are too far from their bounds (a first-order miss, or 5 times off or more). Read the reach gate in model.md "
                   "before spending more compute. If the structure cannot reach them, stop and ask the user, with the evidence, its impact and options.")
        review = f"{review} {warning}" if review else warning
    found = doubts(d, window or [])
    out = {"objectives": objectives, "hard_failing": evaluation.get("hard_failing", []),
           "open_questions": [q["question"] for q in d.get("open_questions") or []], "review": review, "doubts": found}
    if far:
        out["reach_blocking"] = far
    if found:
        out["reminder"] = demand.QUESTION_LINE["en"]
    return out


def lens_state(ctx) -> tuple[dict[str, Any], str]:
    desc = ctx.backend.describe_model(None)
    body = jsonable({k: v for k, v in desc.items() if k not in ("file", "layout")})
    return desc, hashlib.sha256(json.dumps(body, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


LENS_RTOL = 1e-12
LENS_ATOL = 1e-15


def lens_changes(before: dict[str, Any], after: dict[str, Any]) -> list[str]:
    return _changes(jsonable(before), jsonable(after), "")


def _changes(a: Any, b: Any, path: str) -> list[str]:
    if isinstance(a, dict) and isinstance(b, dict):
        return [d for k in sorted(set(a) | set(b)) for d in _changes(a.get(k), b.get(k), f"{path}.{k}" if path else k)]
    if isinstance(a, list) and isinstance(b, list) and len(a) == len(b):
        return [d for k, (x, y) in enumerate(zip(a, b)) for d in _changes(x, y, f"{path}[{k}]")]
    numbers = all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in (a, b))
    if numbers and math.isclose(a, b, rel_tol=LENS_RTOL, abs_tol=LENS_ATOL):
        return []
    return [] if a == b else [path or "(root)"]


def _set_aside(ctx, target) -> None:
    lens_files.require_native(target)
    if not target.exists():
        return
    folder = target.parent / "orphaned"
    folder.mkdir(exist_ok=True)
    stamp = jobs.now_iso().replace(":", "").replace("+", "_")
    for f in target.parent.glob(target.stem + ".*"):
        f.rename(folder / f"{f.stem}-{stamp}{f.suffix}")


VIZ_FILE = "viz.json"
REBASE_PURPOSE = "rebase"


def export_viz(ctx, evidence_dir: str) -> dict[str, Any]:
    folder = ctx.job.root / evidence_dir
    started = time.monotonic()
    try:
        data = {"ok": True, **ctx.backend.viz_data(folder / "viz")}
    except Exception as exc:  # noqa: BLE001 - 界面数据缺失不影响轮次
        data = {"ok": False, "error": f"{type(exc).__name__}: {getattr(exc, 'message', exc)}"}
    data["elapsed_s"] = round(time.monotonic() - started, 2)
    write_json(folder / VIZ_FILE, data)
    ctx.job.seal(folder / VIZ_FILE, *sorted((folder / "viz").glob("*")) if (folder / "viz").is_dir() else ())
    return {"file": f"{evidence_dir}/{VIZ_FILE}", "ok": data["ok"], "elapsed_s": data["elapsed_s"],
            "errors": data.get("errors") or ({"viz": data["error"]} if not data["ok"] else {})}


def record_round(ctx, tier: str | None = None, note: str = "", merit: float | None = None, viz: bool = True) -> dict[str, Any]:
    if ctx.lens is None:
        raise SaosError(ErrorCode.NO_LENS_LOADED, f"job {ctx.job.id} has no lens loaded")
    h, sha, confirmation = preflight(ctx.job.root)
    stop_policy = h["stop"]
    desc, lens_sha = lens_state(ctx)
    approved = model_gate.require_approved(ctx.job, desc)
    scripts = demand.prepare_scripts(ctx.job.root, h)
    method_sha = demand.method_digest(scripts)
    path = ctx.path(ledger.LEDGER_FILE)
    number = len(ledger.load(path, h, raw=True))
    history = ledger.load(path, h)
    ruled = ledger.ruled_out_for(ctx.job.root, sha, h)
    best = None
    if not history:
        tiers = ["baseline"]
    else:
        tiers = list(dict.fromkeys(t.strip() for t in str(tier or "").split(",") if t.strip()))
        if not tiers or any(t not in h["stop"]["tiers"] for t in tiers):
            raise SaosError(ErrorCode.BAD_ARGS, f"tier must be one or more (comma-separated) of {h['stop']['tiers']} (ladder: {', '.join(TIERS)})")
        last = history[-1]
        status = ledger.decide(history, stop_policy, ledger.stop_for(ctx.job.root, sha, h), ruled)["status"]
        if ledger.version(last) == (sha, method_sha):
            if status != "continue":
                raise SaosError(ErrorCode.BAD_ARGS, f"rounds already stopped ({status}); review the demand with the user to continue", {"status": status})
            if last.get("lens_sha") == lens_sha:
                raise SaosError(ErrorCode.DUPLICATE_ROUND, f"round {last['round']} already recorded this lens under the same demand and checks",
                                {"round": last["round"], "file": last.get("file"), "evaluation": last.get("evaluation")})
        elif ledger.version(last)[0] == sha:
            if status in ("limit", "stopped"):
                raise SaosError(ErrorCode.BAD_ARGS, f"rounds already stopped ({status}) under this demand version, and changed checks do not lift that; "
                                "review the demand with the user to continue", {"status": status})
            window = [r for r in ledger.current_window(history) if ledger.valid(r) and r.get("file")]
            best = min(window, key=lambda r: r["shortfall"]) if window else None
    merit_from_agent = merit is not None
    if merit is not None:
        if isinstance(merit, bool) or not isinstance(merit, (int, float)) or not math.isfinite(merit):
            raise SaosError(ErrorCode.BAD_ARGS, f"--merit must be a finite number (got {merit!r})")
        merit = float(merit)
    else:
        merit = merit_or_none(ctx.backend)
        if merit is not None and not math.isfinite(merit):
            merit = None
    evaluation = demand.evaluate(ctx, h, scripts)
    desc_after, _ = lens_state(ctx)
    changed = lens_changes(desc, desc_after)
    if changed:
        raise SaosError(ErrorCode.LENS_MODIFIED_BY_CHECK, "a check changed the lens while measuring; make the checks read-only (work on a copy or restore the lens), then record again",
                        {"changed": changed[:30], "evaluation": evaluation["evidence_dir"]})
    clash = evaluation.get("parts_clash")
    working = ctx.lens
    rebase_number, number = (number, number + 1) if best is not None else (None, number)
    _set_aside(ctx, ctx.job.resolve_lens(f"rounds/r{number:03d}.zmx", must_exist=False))
    rel = ctx.save_as(f"rounds/r{number:03d}.zmx", archive=True)
    archived = ctx.path(f"lenses/{rel}")
    if working is not None and not ctx.job.is_archive_lens(working):
        ctx.save_as(ctx.job.relative_lens(working), overwrite=True)
    rebase = None
    if best is not None:
        rebase = _rebase(ctx, h, scripts, best, rebase_number, sha, method_sha, confirmation)
        if rebase["equivalent"] and status != "continue" and best.get("method_sha"):
            raise SaosError(ErrorCode.BAD_ARGS, f"rounds already stopped ({status}) and the new checks give the same numbers; review the demand with the user to continue",
                            {"status": status, "evaluation": rebase["evaluation"]})
    measured_by = evaluation.get("environment") or {}
    record = {
        "round": number,
        "stage": "zos",
        "backend": measured_by.get("backend", "zos"),
        **({"provenance": measured_by["provenance"]} if measured_by.get("provenance") else {}),
        "trust": evaluation.get("trust"),
        "tier": tiers[0],
        "tiers": tiers,
        "note": str(note),
        "file": rel,
        "lens_sha": lens_sha,
        "evaluation": evaluation["evidence_file"],
        "shortfall": evaluation["shortfall"],
        "achieved": evaluation["achieved"],
        **({"parts_clash": clash} if clash else {}),
        **({"pursuing": True} if evaluation.get("pursuing") else {}),
        "measurement_errors": evaluation["measurement_errors"],
        "hard_failing": evaluation["hard_failing"],
        "values": {i["id"]: i["value"] for i in evaluation["items"]},
        "failing": {i["id"]: i["shortfall"] for i in evaluation["items"] if i.get("shortfall", 0) > 0},
        "merit": merit,
        **({"merit_source": "agent"} if merit_from_agent else {}),
        "demand_sha": sha,
        "method_sha": method_sha,
        "confirmation": confirmation,
        "model": approved["model"],
        "materials": model_gate.materials(desc),
        "coatings": model_gate.coatings(desc),
        "model_glass": [i for i in model_gate.model_glass_surfaces(desc) if i not in approved["environment"]],
        "environment": approved["environment"],
        "time": jobs.now_iso(),
    }
    if not lens_files.files(archived):
        raise SaosError(ErrorCode.FILE_NOT_FOUND, f"the archived lens of round {number} was not written; nothing is recorded")
    ctx.job.seal(*lens_files.files(archived))
    added = [rebase, record] if rebase is not None else [record]
    for row in added:
        ledger.append(path, row)
    decision = ledger.decide(history + added, stop_policy, ledger.stop_for(ctx.job.root, sha, h), ruled)
    ctx.job.update_state(round=number, round_status=decision["status"])
    out = {"record": record, "decision": decision, "brief": brief(h, evaluation, decision, ledger.current_window(history + added)),
           "evaluation": evaluation, "evidence_notes": model_gate.evidence_notes(ctx.job, desc, method_sha),
           **({"parts_clash": clash, "hard_failing": record["hard_failing"]} if clash else {})}
    if rebase is not None:
        out["rebase"] = {k: rebase[k] for k in ("round", "rebase_of", "equivalent", "diffs", "shortfall", "evaluation")}
    if viz:
        out["viz"] = export_viz(ctx, evaluation["evidence_dir"])
    return out


CONFIRM_PURPOSE = "confirm"


def confirm_round(ctx, of: int | None = None, viz: bool = True) -> dict[str, Any]:
    if ctx.backend.identity().get("backend") == "rtc":
        raise SaosError(ErrorCode.BACKEND_UNSUPPORTED, "round --confirm re-measures on OpticStudio; this daemon runs rtc only, so restart it with saos daemon start")
    h, sha, confirmation = preflight(ctx.job.root)
    scripts = demand.prepare_scripts(ctx.job.root, h)
    method_sha = demand.method_digest(scripts)
    path = ctx.path(ledger.LEDGER_FILE)
    number = len(ledger.load(path, h, raw=True))
    rounds = ledger.load(path, h)
    if not rounds:
        raise SaosError(ErrorCode.BAD_ARGS, f"job {ctx.job.id} has no recorded rounds")
    if of is None:
        target = ledger.deliver_round(ledger.current_window(rounds))
    else:
        target = next((r for r in rounds if int(r["round"]) == int(of)), None)
        if target is None:
            raise SaosError(ErrorCode.BAD_ARGS, f"round {of} is not in the ledger (confirmations are no rounds of their own)")
    if target.get("backend") != "rtc":
        raise SaosError(ErrorCode.BAD_ARGS, f"round {target['round']} was measured on OpticStudio already; nothing to confirm",
                        {"round": target["round"]})
    if ledger.version(target) != (sha, method_sha):
        raise SaosError(ErrorCode.SPEC_CHANGED, f"round {target['round']} was judged under another demand or check version; "
                        "record a new round on the rtc instance first", {"round": target["round"]})
    ctx.job.write_progress(stage=f"confirm r{int(target['round']):03d}")
    ctx.backend.load(ctx.path(f"lenses/{target['file']}"))
    desc, lens_sha = lens_state(ctx)
    approved = model_gate.require_approved(ctx.job, desc)
    ev = demand.evaluate(ctx, h, scripts, lens={"file": target["file"], "round": target["round"], "purpose": CONFIRM_PURPOSE})
    desc_after, _ = lens_state(ctx)
    clash = ev.get("parts_clash")
    merit = merit_or_none(ctx.backend)
    view = export_viz(ctx, ev["evidence_dir"]) if viz else None
    if lens_changes(desc, desc_after):
        raise SaosError(ErrorCode.LENS_MODIFIED_BY_CHECK, f"a check changed the lens of round {target['round']} while re-measuring it; "
                        "make the checks read-only", {"evaluation": ev["evidence_dir"]})
    values = {i["id"]: i["value"] for i in ev["items"]}
    achieved = ev["achieved"]
    model_glass = [i for i in model_gate.model_glass_surfaces(desc) if i not in approved["environment"]]
    measured = {"achieved": achieved, "hard_failing": ev["hard_failing"], "measurement_errors": ev["measurement_errors"],
                "model_glass": model_glass, **({"parts_clash": clash} if clash else {})}
    verdict = {"achieved": achieved, "deliverable": ledger.deliverable(measured)}
    rtc = target.get("rtc") or target
    before = {"achieved": bool(rtc.get("achieved")), "deliverable": ledger.deliverable(rtc)}
    agrees = verdict == before and sorted(ev["hard_failing"]) == sorted(rtc.get("hard_failing") or [])
    old = rtc.get("values") or {}
    diffs = {k: {"rtc": old.get(k), "zos": values.get(k)} for k in sorted(set(old) | set(values)) if not _same(old.get(k), values.get(k))}
    record = {
        "round": number, "stage": "zos", "backend": (ev.get("environment") or {}).get("backend", "zos"),
        "tier": ledger.CONFIRM, "tiers": [ledger.CONFIRM], "confirm_of": int(target["round"]),
        "note": f"r{int(target['round']):03d} re-measured on OpticStudio", "file": target["file"], "lens_sha": lens_sha,
        "agrees": agrees, "verdict": {"rtc": before, "zos": verdict}, "diffs": diffs,
        "evaluation": ev["evidence_file"], "shortfall": ev["shortfall"], **measured,
        **({"pursuing": True} if ev.get("pursuing") else {}),
        "values": values, "failing": {i["id"]: i["shortfall"] for i in ev["items"] if i.get("shortfall", 0) > 0},
        "merit": merit if merit is not None and math.isfinite(merit) else None,
        "demand_sha": sha, "method_sha": method_sha, "confirmation": confirmation, "model": approved["model"],
        "materials": model_gate.materials(desc), "coatings": model_gate.coatings(desc), "environment": approved["environment"],
        "time": jobs.now_iso(),
    }
    ledger.append(path, record)
    decision = ledger.decide(ledger.load(path, h), h["stop"], ledger.stop_for(ctx.job.root, sha, h), ledger.ruled_out_for(ctx.job.root, sha, h))
    ctx.job.update_state(round=number, round_status=decision["status"])
    out = {"record": record, "decision": decision, "evaluation": ev, "agrees": agrees,
           "next": "deliver: saos report" if agrees else
                   "the OpticStudio verdict differs from rtc's; go back to the design stage on the rtc instance (see diffs) and record new rounds"}
    if view is not None:
        out["viz"] = view
    return out


EQUAL_RTOL = 1e-9


def _same(a: Any, b: Any) -> bool:
    if a is None or b is None:
        return a is None and b is None
    a, b = float(a), float(b)
    return a == b or abs(a - b) <= EQUAL_RTOL * max(abs(a), abs(b))


def _rebase(ctx, h: dict[str, Any], scripts: dict[str, Any], best: dict[str, Any], number: int, sha: str, method_sha: str,
            confirmation: str) -> dict[str, Any]:
    current = ctx.lens
    try:
        ctx.job.write_progress(stage=f"rebase r{int(best['round']):03d}")
        ctx.backend.load(ctx.path(f"lenses/{best['file']}"))
        desc_before, before = lens_state(ctx)
        ev = demand.evaluate(ctx, h, scripts, lens={"file": best["file"], "round": best["round"], "purpose": REBASE_PURPOSE})
        desc_after, _ = lens_state(ctx)
        clash = ev.get("parts_clash")
    finally:
        ctx.backend.load(current)
    if lens_changes(desc_before, desc_after):
        raise SaosError(ErrorCode.LENS_MODIFIED_BY_CHECK, f"a check changed the lens of round {best['round']} while re-measuring it; make the checks read-only",
                        {"evaluation": ev["evidence_dir"]})
    values = {i["id"]: i["value"] for i in ev["items"]}
    old = best.get("values") or {}
    diffs = {k: {"recorded": old.get(k), "now": values.get(k)} for k in sorted(set(old) | set(values)) if not _same(old.get(k), values.get(k))}
    return {
        "round": number, "tier": ledger.REBASE, "tiers": [ledger.REBASE], "note": f"r{int(best['round']):03d} re-measured with the new checks",
        "file": best["file"], "lens_sha": before, "rebase_of": best["round"],
        "equivalent": not diffs and not ev["measurement_errors"], "diffs": diffs,
        "evaluation": ev["evidence_file"], "shortfall": ev["shortfall"], "achieved": ev["achieved"],
        **({"parts_clash": clash} if clash else {}),
        **({"pursuing": True} if ev.get("pursuing") else {}),
        "measurement_errors": ev["measurement_errors"], "hard_failing": ev["hard_failing"], "values": values,
        "failing": {i["id"]: i["shortfall"] for i in ev["items"] if i.get("shortfall", 0) > 0},
        "merit": best.get("merit"), "demand_sha": sha, "method_sha": method_sha, "confirmation": confirmation,
        "backend": (ev.get("environment") or {}).get("backend", "zos"),
        "trust": ev.get("trust"),
        **{k: best.get(k) for k in ("model", "materials", "coatings", "model_glass", "environment", "stage")}, "time": jobs.now_iso(),
    }
