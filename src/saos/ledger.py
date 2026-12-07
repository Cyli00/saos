from __future__ import annotations

import json
import math
import re
from pathlib import Path
from typing import Any

from saos import jobs
from saos.demand import TIERS, as_current, confirmation_for, digest
from saos.protocol import ErrorCode, SaosError, jsonable, read_jsonl, trust

LEDGER_FILE = "ledger.jsonl"
STOPS_FILE = "stops.jsonl"
RULED_OUT_FILE = "ruled_out.jsonl"
REBASE = "rebase"
CONFIRM = "confirm"
MEASURED = ("evaluation", "shortfall", "achieved", "parts_clash", "pursuing", "measurement_errors", "hard_failing", "values", "failing",
            "materials", "coatings", "model_glass", "trust")


def load(path: Path, demand: dict[str, Any] | None = None, *, raw: bool = False) -> list[dict[str, Any]]:
    rows = read_jsonl(path)
    for r in rows:
        r["shortfall"] = float(r["shortfall"])
        if r.get("trust") is None:
            r["trust"] = trust(r.get("backend", "zos"), r.get("provenance"))
        if demand is not None:
            stored = version(r)[0]
            current = as_current(stored, demand, "compute", path.parent)
            if current != stored:
                r["demand_sha"] = current
    return rows if raw else effective(rows)


def is_confirm(record: dict[str, Any]) -> bool:
    return record.get("tier") == CONFIRM


def effective(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    where: dict[int, int] = {}
    for r in rows:
        if not is_confirm(r):
            where[int(r["round"])] = len(out)
            out.append(r)
            continue
        k = where.get(int(r.get("confirm_of", -1)))
        if k is None or version(out[k]) != version(r):
            continue
        target = out[k]
        original = target.get("rtc") or {key: target[key] for key in MEASURED if key in target}
        merged = {key: v for key, v in target.items() if key not in MEASURED}
        merged.update({key: r[key] for key in MEASURED if key in r})
        merged.update(confirmed_by=int(r["round"]), agrees=bool(r.get("agrees")), measured_on="zos", rtc=original)
        out[k] = merged
    return out


def confirmed(record: dict[str, Any]) -> bool:
    return record.get("backend", "zos") != "rtc" or record.get("confirmed_by") is not None


def confirmation_failure(rounds: list[dict[str, Any]]) -> dict[str, Any] | None:
    confirmations = [r for r in rounds if r.get("confirmed_by") is not None]
    if not confirmations:
        return None
    latest = max(confirmations, key=lambda r: r["confirmed_by"])
    if not latest.get("agrees") and max(r["round"] for r in rounds) < latest["confirmed_by"]:
        return latest
    return None


def _current(stored: str | None, demand: dict[str, Any] | None, root: Path) -> str | None:
    return stored if demand is None else as_current(stored, demand, "compute", root)


def append(path: Path, record: dict[str, Any]) -> None:
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(jsonable(record), ensure_ascii=False) + "\n")


_EVIDENCE = re.compile(r"\b(?:scans|evaluations|scripts|analyses|parallel|explore|notes|sources|lenses|models|checks)/[\w./-]*\w", re.ASCII)
NOT_RUNNABLE = "not runnable:"
BEFORE_ROUNDS = -1


def _cites_evidence(root: Path, reason: str) -> bool:
    return any((root / path).exists() for path in _EVIDENCE.findall(reason))


def _require_evidence(root: Path, reason: str) -> None:
    if not _cites_evidence(root, reason):
        cited = _EVIDENCE.findall(reason)
        raise SaosError(ErrorCode.BAD_ARGS, f"--reason must cite an existing file of this job as evidence (scans/NNN, scripts/NNN-..., explore/...); found {cited or 'none'}")


def stops(root: Path) -> list[dict[str, Any]]:
    return read_jsonl(root / STOPS_FILE)


def stop_for(root: Path, demand_sha: str, demand: dict[str, Any] | None = None) -> dict[str, Any] | None:
    return next((s for s in reversed(stops(root)) if _current(s.get("demand_sha"), demand, root) == demand_sha), None)


def record_stop(root: Path, demand_sha: str, reason: str, quote: str, demand: dict[str, Any] | None = None, *, via: str = "cli") -> dict[str, Any]:
    reason, quote = str(reason or "").strip(), str(quote or "").strip()
    if via == "auto":
        jobs.require_autonomous(root, "stopping")
    if not reason or (via != "auto" and not quote):
        raise SaosError(ErrorCode.BAD_ARGS, "a stop needs --reason (why, with the evidence) and --quote (the user's own words deciding to stop)")
    rounds = load(root / LEDGER_FILE, demand)
    if rounds and version(rounds[-1])[0] == demand_sha:
        number = int(rounds[-1]["round"])
    else:
        if demand is None or confirmation_for(root, digest(demand), demand) is None:
            raise SaosError(ErrorCode.BAD_ARGS, "confirm the demand before stopping; a stop before any round needs a confirmed demand to judge against")
        _require_evidence(root, reason)
        number = BEFORE_ROUNDS
    record = {"round": number, "demand_sha": demand_sha, "reason": reason, "quote": quote, "via": via, "time": jobs.now_iso()}
    append(root / STOPS_FILE, record)
    return record


def stopped_before_rounds(root: Path, demand_sha: str, demand: dict[str, Any] | None = None) -> dict[str, Any] | None:
    stop = stop_for(root, demand_sha, demand)
    if stop is None or int(stop["round"]) != BEFORE_ROUNDS:
        return None
    return None if any(version(r)[0] == demand_sha for r in load(root / LEDGER_FILE, demand)) else stop


def tiers_of(record: dict[str, Any]) -> list[str]:
    return [t for t in (record.get("tiers") or [record.get("tier")]) if t]


def ruled_out_for(root: Path, demand_sha: str, demand: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    return [r for r in read_jsonl(root / RULED_OUT_FILE) if _current(r.get("demand_sha"), demand, root) == demand_sha]


def record_rule_out(root: Path, demand_sha: str, tiers: list[str], reason: str, demand: dict[str, Any] | None = None) -> dict[str, Any]:
    reason = str(reason or "").strip()
    unknown = [t for t in tiers if t not in TIERS]
    if not tiers or unknown:
        raise SaosError(ErrorCode.BAD_ARGS, f"--tier must name tiers of the ladder ({', '.join(TIERS)}); got {unknown or tiers}")
    if not reason:
        raise SaosError(ErrorCode.BAD_ARGS, "--reason must say why the tier cannot help, citing the evidence (e.g. scans/NNN, a first-order result)")
    rounds = load(root / LEDGER_FILE, demand)
    if not rounds or version(rounds[-1])[0] != demand_sha:
        raise SaosError(ErrorCode.BAD_ARGS, "record a round under the current demand first; a tier is ruled out after a given round")
    unsupported = [] if _cites_evidence(root, reason) else ["no_evidence_file"]
    if "materials" in tiers and not reason.lower().startswith(NOT_RUNNABLE) and not _materials_tried(root, rounds):
        unsupported.append("materials_never_tried")
    record = {"round": int(rounds[-1]["round"]), "demand_sha": demand_sha, "tiers": list(dict.fromkeys(tiers)), "reason": reason,
              **({"unsupported": unsupported} if unsupported else {}), "time": jobs.now_iso()}
    append(root / RULED_OUT_FILE, record)
    warnings = {"no_evidence_file": "--reason cites no existing file of this job (scans/NNN, scripts/NNN-..., explore/...)",
                "materials_never_tried": "the materials tier was never tried in this job (no materials round, no GlassExpert "
                                         f"script) and --reason does not start with '{NOT_RUNNABLE}'"}
    return {**record, **({"warnings": [warnings[u] + "; the round decision and the delivery report will show this rule-out as unsupported"
                                       for u in unsupported]} if unsupported else {})}


def _materials_tried(root: Path, rounds: list[dict[str, Any]]) -> bool:
    if any("materials" in tiers_of(r) for r in rounds):
        return True
    folder = root / "scripts"
    return folder.is_dir() and any("GlassExpert" in p.read_text(encoding="utf-8", errors="replace") for p in folder.glob("*.py"))


def significant(best: float, g: float, rel: float) -> bool:
    if not math.isfinite(g):
        return False
    if not math.isfinite(best):
        return True
    return best > 0 and (best - g) / best >= rel


def version(record: dict[str, Any]) -> tuple[Any, Any]:
    return record.get("demand_sha", record.get("harness_sha")), record.get("method_sha")


def is_rebase(record: dict[str, Any]) -> bool:
    return record.get("tier") == REBASE


def _continues(prev: dict[str, Any], record: dict[str, Any]) -> bool:
    if record.get("stage", "exploration") != prev.get("stage", "exploration"):
        return False
    if version(record) == version(prev):
        return True
    return is_rebase(record) and bool(record.get("equivalent")) and version(record)[0] == version(prev)[0]


def current_window(rounds: list[dict[str, Any]]) -> list[dict[str, Any]]:
    start = max((k for k, r in enumerate(rounds) if k == 0 or not _continues(rounds[k - 1], r)), default=0)
    return rounds[start:]


def current_version(rounds: list[dict[str, Any]]) -> list[dict[str, Any]]:
    start = max((k for k, r in enumerate(rounds) if k == 0 or version(rounds[k - 1])[0] != version(r)[0]
                 or rounds[k - 1].get("stage", "exploration") != r.get("stage", "exploration")), default=0)
    return rounds[start:]


def valid(record: dict[str, Any]) -> bool:
    return not record.get("measurement_errors")


def deliverable(record: dict[str, Any]) -> bool:
    return not record.get("model_glass") and valid(record) and not record.get("hard_failing") and not record.get("parts_clash")


def deliver_round(window: list[dict[str, Any]]) -> dict[str, Any]:
    candidates = [r for r in window if deliverable(r)] or window
    best = min(candidates, key=lambda r: (r["shortfall"], r["round"]))
    achieved = [r for r in window if r.get("achieved") and deliverable(r)]
    deliver = min(achieved, key=lambda r: (r["shortfall"], -r["round"])) if achieved else best
    return deliver if math.isfinite(deliver["shortfall"]) else window[-1]


def decide(rounds: list[dict[str, Any]], stop: dict[str, Any], stopped: dict[str, Any] | None = None,
           ruled: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    if not rounds:
        raise ValueError("ledger has no rounds")
    if stopped is not None and int(stopped["round"]) == BEFORE_ROUNDS:
        stopped = None
    rel, cap, tiers = float(stop["rel"]), int(stop["max_rounds"]), [t for t in TIERS if t in stop["tiers"]]
    window = current_window(rounds)
    best, last_gain = (window[0]["shortfall"] if valid(window[0]) else math.inf), 0
    for k, r in enumerate(window[1:], start=1):
        if not valid(r):
            continue
        if significant(best, r["shortfall"], rel):
            last_gain = k
        best = min(best, r["shortfall"])
    since = [r for r in window[last_gain + 1 :] if not is_rebase(r)]
    tried = {t for r in since if valid(r) for t in tiers_of(r)}
    gain_round = int(window[last_gain]["round"])
    excluded = {t for x in ruled or [] if int(x["round"]) >= gain_round for t in x["tiers"]}
    unsupported = {t for x in ruled or [] if int(x["round"]) >= gain_round and x.get("unsupported") for t in x["tiers"]}
    untried = [t for t in tiers if t not in tried and t not in excluded]
    in_version = current_version(rounds)
    counted = sum(1 for r in in_version[1:] if not is_rebase(r))
    current = rounds[-1]
    number = int(current["round"])
    base = {
        "round": number,
        "best_shortfall": best,
        "last_gain_round": int(window[last_gain]["round"]),
        "rounds_without_gain": len(since),
        "tiers_tried_since_gain": sorted(tried & set(tiers), key=TIERS.index),
        "tiers_ruled_out_since_gain": sorted((excluded - tried) & set(tiers), key=TIERS.index),
        **({"tiers_ruled_out_without_evidence": sorted((unsupported - tried) & set(tiers), key=TIERS.index)}
           if (unsupported - tried) & set(tiers) else {}),
        "untried_tiers": untried,
        "rounds_in_version": counted,
    }
    failed = confirmation_failure(window)
    if failed is not None and stopped is None:
        return {**base, "status": "continue", "next_tier": untried[0] if untried else "local",
                "reason": f"OpticStudio disagreed with rtc on round {failed['round']}; return to design and record a new round",
                "confirm_failed": failed["round"]}
    if current.get("achieved") and deliverable(current):
        if not current.get("pursuing"):
            return {**base, "status": "achieved", "reason": "every constant, variable range and objective pass line is met"}
        if current["shortfall"] <= 0:
            return {**base, "status": "achieved", "reason": "every pass line is met and every objective to minimise or maximise is at its ideal value"}
        if not untried or counted >= cap:
            return {**base, "status": "achieved",
                    "reason": "every pass line is met and the objectives to minimise or maximise gained less than "
                              f"{rel:.0%} since round {base['last_gain_round']} " + ("after trying or ruling out every allowed tier" if not untried
                                                                                     else f"within max_rounds = {cap}")}
        return {**base, "status": "continue", "next_tier": untried[0],
                "reason": f"every pass line is met; keep improving the objectives to minimise or maximise, next escalate to {untried[0]} "
                          "if the current tier stops gaining"}
    if stopped is not None and int(stopped["round"]) >= int(in_version[0]["round"]):
        return {**base, "status": "stopped", "stopped": stopped,
                "reason": f"the user decided to stop after round {stopped['round']}: {stopped['reason']}"}
    if counted >= cap:
        return {**base, "status": "limit", "reason": f"reached max_rounds = {cap} for this demand version"}
    if not valid(current):
        return {**base, "status": "continue", "next_tier": untried[0] if untried else None,
                "reason": f"checks failed to run ({', '.join(current['measurement_errors'])}); fix them and measure again; this round is not a design result"}
    if current.get("achieved"):
        return {**base, "status": "continue", "next_tier": "materials",
                "reason": f"targets met, but surfaces {current['model_glass']} still use a model glass; replace it with a sourced material, "
                          f"e.g. ctx.GlassExpert({current['model_glass']}).run() in an exec script"}
    if not untried:
        return {
            **base,
            "status": "exhausted",
            "reason": f"no gain of at least {rel:.0%} since round {base['last_gain_round']} after trying or ruling out every allowed tier ({', '.join(tiers)})",
        }
    return {**base, "status": "continue", "reason": f"next escalate to {untried[0]} if the current tier stops gaining", "next_tier": untried[0]}
