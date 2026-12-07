from __future__ import annotations

import hashlib
import json
from datetime import datetime
from pathlib import Path
import math
from typing import Any

from saos import jobs
from saos.protocol import ErrorCode, SaosError, write_json

APPROVAL_FILE = "approval.json"


def _num(v: Any) -> Any:
    if isinstance(v, float):
        return "inf" if math.isinf(v) else round(v, 9)
    return v


def medium_kind(surface: dict[str, Any]) -> str:
    return str((surface.get("material_source") or {}).get("kind", "none"))


def medium_class(surface: dict[str, Any]) -> str:
    kind = medium_kind(surface)
    return "glass" if kind in ("model", "catalog") else kind


def _tilted(s: dict[str, Any]) -> bool:
    if s.get("tilt_decenter"):
        return True
    return s["type"] == "Coordinate Break" and any(_num(p["value"]) not in (0, 0.0) for p in s.get("params") or [])


def _aperture_fingerprint(aperture: dict[str, Any]) -> dict[str, Any]:
    keys = ("ApertureXDecenter", "ApertureYDecenter", "MinimumRadius", "MaximumRadius", "XHalfWidth", "YHalfWidth")
    return {**{k: _num(v) for k, v in aperture.items() if k not in keys}, "type": aperture.get("type", "None"),
            **{k: _num(aperture.get(k) or 0.0) for k in keys}}


def _break_fingerprint(surface: dict[str, Any]) -> dict[str, Any]:
    columns = {int(p["par"]): _num(p["value"]) for p in surface.get("params") or [] if p.get("par") is not None}
    return {str(n): columns.get(n, 0.0) for n in sorted(set(range(1, 7)) | set(columns))}


CONDITION_OPERANDS = ("TEMP", "PRES")
LATER_KEYS = ("configurations", "environment", "apodization", "polarization", "coating_file")


def _configurations(cfg: dict[str, Any]) -> dict[str, Any]:
    return {"count": cfg.get("count", 1),
            "operands": [[o["type"], o.get("params") or [], [_num(v) for v in o["values"]] if o["type"] in CONDITION_OPERANDS else None]
                         for o in cfg.get("operands") or []]}


def _medium_class_nsc(item: dict[str, Any]) -> str:
    kind = str((item.get("material_source") or {}).get("kind", "none"))
    return "glass" if kind in ("model", "catalog") else kind


def _fingerprint_objects(objects: list[dict[str, Any]], given: set[int], all_given: bool = False) -> list[dict[str, Any]]:
    from saos.backend.nsc import SAMPLING_HEADERS

    out = []
    for o in objects:
        locked = all_given or o["index"] in given
        item: dict[str, Any] = {"type": o["type"], "ref": o["ref"], "inside_of": o["inside_of"]}
        item.update({k: str(o[k]).upper() for k in ("file", "file2") if o.get(k)})
        params = {p["name"]: _num(p["value"]) for p in o.get("params") or [] if str(p["name"]).strip().lower() not in SAMPLING_HEADERS}
        placement = {"position": [_num(v) for v in o["position"]], "tilt": [_num(v) for v in o["tilt"]]}
        vp = o.get("volume_physics")
        faces = o.get("faces") or []
        if o["kind"] != "object" or locked:
            item["faces"] = [{k: _deep(v) for k, v in f.items() if k != "name"} for f in faces]
            for key in ("scatter_to", "source", "type_options", "diffraction", "index_model"):
                if o.get(key):
                    item[key] = _deep(o[key])
        else:
            item["faces"] = [[f.get("is"), (f.get("scatter") or {}).get("model")] for f in faces]
            item["diffraction"] = (o.get("diffraction") or {}).get("split")
            item["index_model"] = (o.get("index_model") or {}).get("type")
        if o["kind"] != "object":
            item.update(params=params, **placement)
        elif locked:
            item.update(medium=str((o.get("material_source") or {}).get("kind", "none")), material=str(o.get("material", "")).upper(),
                        params=params, volume_physics=_deep(vp or {}), **placement)
        else:
            item.update(medium=_medium_class_nsc(o), volume_physics={k: (vp or {}).get(k) for k in ("model", "dll")})
        out.append(item)
    return out


def _deep(v: Any) -> Any:
    if isinstance(v, dict):
        return {k: _deep(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_deep(x) for x in v]
    return _num(v)


def _fingerprint_nsc(desc: dict[str, Any], environment: Any = ()) -> dict[str, Any]:
    given = {int(i) for i in environment or ()}
    return {"mode": "non_sequential", "lens_units": desc.get("lens_units"),
            "wavelengths": [[_num(w["um"]), bool(w["primary"])] for w in desc["wavelengths"]],
            "coating_file": str(desc.get("coating_file") or "").upper(),
            "simple_ray_splitting": bool((desc.get("nsc") or {}).get("simple_ray_splitting")),
            "objects": _fingerprint_objects(desc["objects"], given)}


def fingerprint(desc: dict[str, Any], environment: Any = ()) -> dict[str, Any]:
    if desc.get("mode") == "non_sequential":
        return _fingerprint_nsc(desc, environment)
    ap = desc["aperture"]
    given = {int(i) for i in environment or ()}
    surfaces = []
    for s in desc["surfaces"]:
        aperture = s.get("aperture") or {}
        item: dict[str, Any] = {"type": s["type"], "stop": bool(s.get("is_stop"))}
        if s["index"] in given:
            item.update(medium=medium_kind(s), material=str(s.get("material", "")).upper(),
                        aperture=_aperture_fingerprint(aperture),
                        radius=_num(float(s["radius"])), conic=_num(float(s.get("conic", 0.0))))
            if s["type"] == "Coordinate Break":
                item["break"] = _break_fingerprint(s)
            if s.get("tilt_decenter"):
                item["tilt_decenter"] = {k: _num(v) for k, v in s["tilt_decenter"].items()}
            if "coating" in s:
                item["coating"] = str(s["coating"]).upper()
        else:
            item.update(medium=medium_class(s), aperture={"type": aperture.get("type")}, tilted=_tilted(s))
            if "Fresnel" in str(s["type"]):
                item["substrate_flat"] = math.isinf(float(s["radius"]))
        if s.get("objects") is not None:
            item["objects"] = _fingerprint_objects(s["objects"], set(), all_given=s["index"] in given)
        surfaces.append(item)
    out = {
        "aperture": {k: _num(ap.get(k)) for k in ("type", "value", "telecentric_object", "afocal_image")},
        "ray_aiming": desc.get("ray_aiming"),
        "fields": {"type": desc["fields"]["type"], "normalization": desc["fields"].get("normalization"),
                   "items": [[_num(f["x"]), _num(f["y"])] for f in desc["fields"]["items"]]},
        "wavelengths": [[_num(w["um"]), bool(w["primary"])] for w in desc["wavelengths"]],
        "surfaces": surfaces,
    }
    if "afocal_units" in ap:
        out["aperture"]["afocal_units"] = ap["afocal_units"]
    if ap.get("type") == "FloatByStopSize":
        out["aperture"].pop("value", None)
    if "configurations" in desc:
        out["configurations"] = _configurations(desc["configurations"])
    for key in ("environment", "apodization", "polarization"):
        if key in desc:
            out[key] = {k: [_num(x) for x in v] if isinstance(v, list) else _num(v) for k, v in desc[key].items()}
    if "coating_file" in desc:
        out["coating_file"] = str(desc["coating_file"]).upper()
    return out


def _align(approved: dict[str, Any], current: dict[str, Any]) -> None:
    if approved.get("aperture", {}).get("type") == current.get("aperture", {}).get("type") == "FloatByStopSize":
        approved["aperture"].pop("value", None)
        current["aperture"].pop("value", None)
    for key in LATER_KEYS:
        if key not in approved:
            current.pop(key, None)
    if "afocal_units" not in approved.get("aperture", {}):
        current.get("aperture", {}).pop("afocal_units", None)
    for a, b in zip(approved.get("surfaces") or [], current.get("surfaces") or []):
        if "coating" not in a:
            b.pop("coating", None)


def structure_changes(approved: dict[str, Any], current: dict[str, Any], environment: Any = ()) -> list[str]:
    return fingerprint_changes(fingerprint(approved, environment), fingerprint(current, environment), current)


def fingerprint_changes(approved: dict, current: dict, desc: dict | None = None) -> list[str]:
    import copy

    a, b = copy.deepcopy(approved), copy.deepcopy(current)
    if a.get("mode") != b.get("mode"):
        return ["mode"]
    _align(a, b)
    for key in (desc or {}).get("unread") or ():
        a.pop(key, None)
        b.pop(key, None)
    for get, put in ((lambda f: f["fields"]["items"], lambda f, v: f["fields"].__setitem__("items", v)),
                     (lambda f: f["wavelengths"], lambda f, v: f.__setitem__("wavelengths", v))):
        try:
            old, new = get(a), get(b)
        except KeyError:
            continue
        if len(new) > len(old) and new[:len(old)] == old:
            put(b, new[:len(old)])
    labels = _break_labels(desc or {})
    return [labels.get(path, path) for path in diff(a, b)]


def _break_labels(desc: dict[str, Any]) -> dict[str, str]:
    return {f"surfaces[{k}].break.{int(p['par'])}": f"surfaces[{k}].break.{p['name']}"
            for k, surface in enumerate(desc.get("surfaces") or []) for p in surface.get("params") or []
            if p.get("par") is not None and p.get("name")}


def digest(fp: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(fp, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


MODEL_GLASS_OPERANDS = ("MIND", "MABB", "MDPG")


def materials(desc: dict[str, Any]) -> list[dict[str, Any]]:
    out = []
    for o in desc.get("objects") or []:
        src = o.get("material_source") or {}
        if o["kind"] == "object" and src.get("kind") in ("model", "catalog"):
            item = {"object": o["index"], "kind": src["kind"], "n": o.get("n")}
            item.update({"name": src.get("name"), "catalogs": src.get("catalogs"), "status": src.get("status")} if src["kind"] == "catalog"
                        else {"nd": src.get("nd"), "vd": src.get("vd")})
            out.append(item)
    for s in desc["surfaces"]:
        src = s.get("material_source") or {}
        if src.get("kind") in ("model", "catalog"):
            item = {"surface": s["index"], "kind": src["kind"], "n": s.get("n")}
            item.update({"name": src.get("name"), "catalogs": src.get("catalogs"), "status": src.get("status")} if src["kind"] == "catalog"
                        else {"nd": src.get("nd"), "vd": src.get("vd"), "dpgf": src.get("dpgf")})
            if src.get("approximation"):
                item["approximation"] = src["approximation"]
            out.append(item)
    for op in (desc.get("configurations") or {}).get("operands") or []:
        if op["type"] == "GLSS" and op.get("params"):
            for c, (name, src) in enumerate(zip(op["values"], op.get("sources") or [{}] * len(op["values"])), start=1):
                if src.get("kind") == "catalog":
                    out.append({"surface": op["params"][0], "configuration": c, "kind": "catalog", "name": str(name).upper(),
                                "catalogs": src.get("catalogs"), "status": src.get("status")})
    return out


def model_glass_surfaces(desc: dict[str, Any]) -> list[int]:
    out = [s["index"] for s in desc["surfaces"] if medium_kind(s) == "model"]
    out += [o["index"] for o in desc.get("objects") or [] if str((o.get("material_source") or {}).get("kind")) == "model"]
    for op in (desc.get("configurations") or {}).get("operands") or []:
        if op["type"] in MODEL_GLASS_OPERANDS and op.get("params") and op["params"][0] not in out:
            out.append(op["params"][0])
    return sorted(out)


def coatings(desc: dict[str, Any]) -> list[dict[str, Any]]:
    return [{"surface": s["index"], "coating": s["coating"]} for s in desc["surfaces"] if s.get("coating")]


def diff(a: Any, b: Any, path: str = "") -> list[str]:
    if isinstance(a, dict) and isinstance(b, dict):
        return [d for k in sorted(set(a) | set(b)) for d in diff(a.get(k), b.get(k), f"{path}.{k}" if path else k)]
    if isinstance(a, list) and isinstance(b, list) and len(a) == len(b):
        return [d for k, (x, y) in enumerate(zip(a, b)) for d in diff(x, y, f"{path}[{k}]")]
    return [] if a == b else [path or "(root)"]


def _rebuild_needed(previous: list[dict[str, Any]], data: dict[str, Any]) -> bool:
    env = sorted((data.get("notes") or {}).get("environment") or [])
    return bool(previous and (previous[-1]["environment"] != env or
                fingerprint_changes(previous[-1]["fingerprint"], data["fingerprint"], data.get("model"))))


def reach_blocking(data: dict[str, Any]) -> list[dict[str, Any]]:
    reach = (data.get("shown") or {}).get("reach") or {}
    return [i for i in reach.get("items") or [] if i.get("blocking")]


def _require_reachable(job: jobs.Job, data: dict[str, Any]) -> dict[str, Any] | None:
    from saos import ledger

    if (data.get("approval_schema") or 0) < 4:
        return None
    reach = (data.get("shown") or {}).get("reach")
    if not reach or not reach.get("measured"):
        raise SaosError(ErrorCode.BAD_ARGS, "this description measured no must objective, so nothing shows the structure can reach the demand: "
                        "fix the checks or the demand, run lens describe again")
    if reach["unclassified"]:
        raise SaosError(ErrorCode.BAD_ARGS, f"give these must objectives a class (first_order or quality) in the demand and confirm it again: {reach['unclassified']}",
                        {"unclassified": reach["unclassified"]})
    if not reach["blocking"] or reach["prescribed"]:
        return None
    blocking = reach_blocking(data)
    hard = [i["id"] for i in blocking if not i.get("waivable")]
    evidence = str((data.get("notes") or {}).get("reach_evidence") or "").strip()
    cited = [path for path in ledger._EVIDENCE.findall(evidence) if (job.root / path).exists()]
    if hard or not cited:
        limit = reach.get("hard_threshold")
        waiver = "" if hard or limit is None else (
            f" These are under {limit:g} times off, so the gate also opens on evidence: write notes.reach_evidence naming the mechanism that closes "
            "each gap and its expected gain, citing an existing file of this job (scans/NNN, explore/...), then run lens describe again.")
        raise SaosError(ErrorCode.BAD_ARGS, f"structure too far from the demand to enter the rounds: {hard or reach['blocking']}. A first_order must has to pass, a quality must has to be "
                        f"under {reach['threshold']:g} times its bound, on a converged optimisation. Optimise to convergence, ramp, change the form or add elements "
                        "(skill: model.md, reach gate); if no structure passes, report the gap instead of approving." + waiver,
                        {"blocking": blocking, "reach_evidence_cited": cited})
    return {"items": [{"id": i["id"], "multiple": i["multiple"]} for i in blocking], "evidence": evidence, "cited": cited}


def approval_gate(job: jobs.Job) -> dict[str, Any] | None:
    root = job.root / "models"
    models = sorted(root.glob("*/model.json")) if root.is_dir() else []
    if not models or (models[-1].parent / APPROVAL_FILE).is_file():
        return None
    data = json.loads(models[-1].read_text(encoding="utf-8"))
    page = models[-1].parent / "index.html"
    return {"model": models[-1].parent.relative_to(job.root).as_posix(), "shown_sha": data.get("shown_sha"),
            "page": page.relative_to(job.root).as_posix() if page.is_file() else None,
            "rebuild_required": _rebuild_needed(approvals(job), data),
            "rebuild_reason": str((data.get("notes") or {}).get("rebuild_reason") or "").strip() or None,
            "exploration_missing": (data.get("approval_schema") or 0) >= 3 and not data.get("exploration_recorded"),
            "reach_blocking": reach_blocking(data)}


def approve(job: jobs.Job, model: str, quote: str, rebuild_reason: str = "", *, via: str = "cli", shown_sha: str | None = None,
            reason: str = "") -> dict[str, Any]:
    from saos.demand import CONFIRM_VIA

    if via not in CONFIRM_VIA:
        raise SaosError(ErrorCode.BAD_ARGS, f"via must be one of {CONFIRM_VIA}")
    folder = (job.root / model).resolve()
    if job.root.resolve() not in folder.parents or folder.parent.name != "models":
        raise SaosError(ErrorCode.BAD_ARGS, "model must be a folder under the job's models/, e.g. models/001-start")
    data_file = folder / "model.json"
    if not data_file.is_file():
        raise SaosError(ErrorCode.FILE_NOT_FOUND, f"{model} has no model.json; run lens describe first")
    if via in ("cli", "ask") and not quote.strip():
        raise SaosError(ErrorCode.BAD_ARGS, "quote must keep the user's own words of approval")
    reason = str(reason or "").strip()
    if via == "auto":
        jobs.require_autonomous(job.root, "approving a model")
        if not reason:
            raise SaosError(ErrorCode.BAD_ARGS, "--reason must say why this structure is the one to design (the search, the screening, the first-order numbers)")
    notes_file = job.root / "notes" / f"model-{folder.name.split('-', 1)[0]}.json"
    if not notes_file.is_file():
        raise SaosError(ErrorCode.FILE_NOT_FOUND, f"{model} was described without notes; run lens describe --notes with what each surface is, "
                        "the assumptions and the first-order analysis, then show the new page to the user")
    data = json.loads(data_file.read_text(encoding="utf-8"))
    _verify_description(job, data_file, data)
    if via == "window":
        if not data.get("shown_sha") or shown_sha != data["shown_sha"]:
            raise SaosError(ErrorCode.BAD_ARGS, "this description changed after the window showed it; open the new page and approve again",
                            {"shown_sha": data.get("shown_sha")})
        rebuild_reason = rebuild_reason or str((data.get("notes") or {}).get("rebuild_reason") or "")
    if via == "auto":
        rebuild_reason = rebuild_reason or str((data.get("notes") or {}).get("rebuild_reason") or "")
    exploration_missing = (data.get("approval_schema") or 0) >= 3 and not data.get("exploration_recorded")
    waived = _require_reachable(job, data) if via == "auto" else None
    if not isinstance(rebuild_reason, str):
        raise SaosError(ErrorCode.BAD_ARGS, "重建原因必须为文字")
    previous = approvals(job)
    changed = _rebuild_needed(previous, data)
    if changed and not rebuild_reason.strip():
        raise SaosError(ErrorCode.BAD_ARGS, "结构与上次确认不同；请在建模说明的 notes.rebuild_reason 写明重建原因并重新 lens describe" if via == "window"
                        else "结构与上次确认不同；请用 --rebuild-reason 说明重建原因")
    record = {"rebuild_reason": rebuild_reason.strip() if changed else None, "model": folder.relative_to(job.root).as_posix(), "lens": data.get("lens"),
              "via": via, "quote": quote.strip(), **({"reason": reason} if via == "auto" else {}),
              "time": jobs.now_iso(timespec="microseconds"), "approval_sequence": max((r.get("approval_sequence", 0) for r in previous), default=0) + 1,
              "fingerprint_sha": data["fingerprint_sha"],
              "warnings_acknowledged": data.get("warnings", []),
              **({"exploration_missing": True} if exploration_missing else {}),
              **({"reach_waived": waived} if waived else {})}
    if "shown_sha" in data:
        record["shown_sha"] = data["shown_sha"]
        record["unknowns_acknowledged"] = data.get("unknowns", [])
    write_json(folder / APPROVAL_FILE, record)
    job.seal(folder / APPROVAL_FILE)
    return record


def approvals(job: jobs.Job, *, problems: list | None = None) -> list[dict[str, Any]]:
    root = job.root / "models"
    out = []

    seals = job.root / jobs.SEALS_FILE
    recorded = set()
    if seals.is_file():
        for line in seals.read_text(encoding="utf-8").splitlines():
            if line.strip():
                recorded.add(json.loads(line)["path"])
    for f in sorted(root.glob(f"*/{APPROVAL_FILE}")) if root.is_dir() else []:
        model_path = f.parent / "model.json"
        relative = f.relative_to(job.root).as_posix()
        model_relative = model_path.relative_to(job.root).as_posix()
        try:
            record = json.loads(f.read_text(encoding="utf-8"))
            model = json.loads(model_path.read_text(encoding="utf-8"))
            sequence = record.get("approval_sequence", 0)
            if not isinstance(model["fingerprint"], dict) or isinstance(sequence, bool) or not isinstance(sequence, int) or sequence < 0:
                raise SaosError(ErrorCode.EVIDENCE_TAMPERED, "malformed model approval", {"path": relative})
            legacy = ("approval_schema" not in model and "shown" not in model
                      and relative not in recorded and model_relative not in recorded)
            if not legacy:
                _verify_description(job, model_path, model)
                if not jobs.sealed(job.root, relative):
                    raise SaosError(ErrorCode.EVIDENCE_TAMPERED, "model approval is unsealed or changed", {"path": relative})
            if digest(model["fingerprint"]) != model["fingerprint_sha"] or record["fingerprint_sha"] != model["fingerprint_sha"]:
                raise SaosError(ErrorCode.EVIDENCE_TAMPERED, "approval and description fingerprints differ", {"path": relative})
            env = sorted(int(i) for i in ((model.get("notes") or {}).get("environment") or []))
            out.append({**record, "model": f.parent.relative_to(job.root).as_posix(),
                        "fingerprint": model["fingerprint"], "desc": model.get("model"), "environment": env,
                        "legacy_unsealed": legacy, "evidence_context": model.get("evidence_context")})
        except (OSError, ValueError, KeyError, TypeError, AttributeError, SaosError) as exc:
            if problems is not None:
                problems.append({"path": getattr(exc, "details", {}).get("path", relative),
                                 "message": str(exc), "code": ErrorCode.EVIDENCE_TAMPERED})
    def approval_time(record):
        try:
            return datetime.fromisoformat(record.get("time", "").replace("Z", "+00:00")).timestamp()
        except (ValueError, TypeError, AttributeError, OverflowError, OSError):
            return None
    return sorted(out, key=lambda r: (approval_time(r) is not None, approval_time(r) or 0,
                                      r.get("approval_sequence", 0), r["model"]))


def _verify_description(job: jobs.Job, path: Path, data: dict[str, Any]) -> None:

    if not jobs.sealed(job.root, path.relative_to(job.root).as_posix()):
        raise SaosError(ErrorCode.EVIDENCE_TAMPERED, "model description is unsealed or changed; describe it again", {"path": path.relative_to(job.root).as_posix()})
    if "shown" in data or (data.get("approval_schema") or 0) >= 2:
        if not data.get("shown_sha") or digest(data.get("shown")) != data["shown_sha"]:
            raise SaosError(ErrorCode.EVIDENCE_TAMPERED, "model description has no matching shown_sha", {"path": path.relative_to(job.root).as_posix()})


def require_approved(job: jobs.Job, desc: dict[str, Any]) -> dict[str, Any]:
    problems: list[dict] = []
    found = approvals(job, problems=problems)
    latest_changes: list[str] = []
    for record in reversed(found):
        env = record["environment"]
        changes = fingerprint_changes(record["fingerprint"], fingerprint(desc, env), desc)
        if not changes:
            return {"model": record["model"], "fingerprint_sha": digest(fingerprint(desc, env)), "environment": env,
                    "legacy_unsealed": record["legacy_unsealed"], "evidence_problems": problems}
        if record is found[-1]:
            latest_changes = changes
    details: dict[str, Any] = {"fingerprint_sha": digest(fingerprint(desc))}
    if found:
        details["latest_approved"] = found[-1]["model"]
        details["changed"] = latest_changes[:30]
        message = ("the model changed since the last approved description (see details.changed); "
                   "run lens describe, show the page to the user and lens approve with their words before recording rounds")
    else:
        message = "no approved model description; run lens describe, show the page to the user and lens approve with their words before recording rounds"
    if problems:
        details["problems"] = problems
        raise SaosError(ErrorCode.EVIDENCE_TAMPERED, "no intact approval matches the current model; see details.problems and describe/approve again", details)
    raise SaosError(ErrorCode.MODEL_NOT_APPROVED, message, details)


def evidence_notes(job: jobs.Job, desc: dict[str, Any], method_sha: str) -> list[str]:
    problems: list[dict] = []
    records = approvals(job, problems=problems)
    notes = [f"历史模型确认不可用：{p['path']}：{p['message']}" for p in problems]
    if not records:
        return notes
    if any(r["legacy_unsealed"] for r in records):
        notes.append("存在封存机制之前的旧模型确认，未补写封存记录。")
    context = records[-1].get("evidence_context") or {}
    if context.get("method_sha") and context["method_sha"] != method_sha:
        notes.append("判定方法已变，模型确认仍按结构适用。")
    scan = context.get("scan")
    if scan:
        try:
            result = json.loads(jobs.inside(job.root, scan + "/result.json").read_text(encoding="utf-8"))
            current = digest(fingerprint(desc))
            matched = any((r.get("structure") or {}).get(k, {}).get("fingerprint") == current
                          for r in result.get("rows", []) for k in ("as_built", "end"))
        except (OSError, ValueError):
            matched = False
        if not matched:
            notes.append("确认时的比较已不对应当前模型，模型确认仍按结构适用。")
    return notes
