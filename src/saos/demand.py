from __future__ import annotations

import ast
import hashlib
import json
import math
import re
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

import yaml

from saos import i18n, jobs
from saos.protocol import ErrorCode, SaosError, read_jsonl, trust, write_json, write_text

if TYPE_CHECKING:
    from saos.scripting import ScriptContext

DEMAND_FILE = "sources/demand.yaml"
LEGACY_FILE = "sources/harness.yaml"
CONFIRMATIONS_FILE = "confirmations.jsonl"
SECTIONS = ("constants", "variables", "objectives")
KIND = {"constants": "constant", "variables": "variable", "objectives": "objective"}
HARD_KINDS = ("constant", "variable")
QUESTION_LINE = {"zh": "发现任何这个demand可能存在的问题，要大胆质疑和询问。",
                 "en": "If you find any possible problem with this demand, question it boldly and ask."}
TOP_KEYS = {"schema", *SECTIONS, "open_questions", "summary", "notes", "lang", "stop", "structure"}
STRUCTURE_MODES = ("free", "prescribed")
ITEM_KEYS = {
    "constants": {"id", "description", "value", "unit", "source", "check", "goal", "scale"},
    "variables": {"id", "description", "range", "options", "unit", "check", "scale", "source"},
    "objectives": {"id", "description", "unit", "check", "origin", "must", "minimize", "maximize", "ideal", "wish", "weight", "scale", "source", "class"},
}
DEFAULT_WEIGHT = {"user": 1.0, "agent": 0.3}
CHECK_CLASSES = ("first_order", "quality")
REACH_MULTIPLE = 5.0
REACH_HARD_MULTIPLE = 10.0
TIERS = ("local", "variables", "materials", "global", "structure")
DEFAULT_STOP = {"rel": 0.01, "max_rounds": 30, "tiers": list(TIERS)}
ID_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,47}$")
PATH_RE = re.compile(r"\['[^']*'\]|\[\d+\]|[A-Za-z_][A-Za-z0-9_ ]*")
BOUND_TOLERANCE = 1e-9
CHECKS_DIR = "checks"
SUPPORT_KEY = "_checks_tree"
CODE_KEY = "_saos_code"
_KIT_RE = re.compile(r"saos\.kit|from\s+saos\s+import\s+[^\n]*\bkit\b|\bctx\.(spot|trace|op|get|values|memo|lib|analysis|kept|restored|quick_focus|surface)\(")


def _bad(message: str, **details: Any) -> SaosError:
    return SaosError(ErrorCode.BAD_ARGS, f"demand: {message}", details or None)


def path_of(root: Path) -> Path:
    path = root / DEMAND_FILE
    if path.is_file():
        return path
    if (root / LEGACY_FILE).is_file():
        raise SaosError(ErrorCode.FILE_NOT_FOUND, f"{LEGACY_FILE} is the old format; rewrite it as {DEMAND_FILE} (.agents/skills/saos/demand.example.yaml) and get it confirmed with saos demand confirm")
    raise SaosError(ErrorCode.FILE_NOT_FOUND, f"no {DEMAND_FILE}; frame the need with the user first")


def load(path: Path) -> dict[str, Any]:
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise _bad(f"cannot read {path}: {exc}") from exc
    return validate(data)


def load_job(root: Path) -> dict[str, Any]:
    return load(path_of(root))


def _hash(body: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(body, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()


def _body(demand: dict[str, Any], drop: frozenset[str]) -> dict[str, Any]:
    body: dict[str, Any] = {"schema": demand.get("schema"), "stop": demand.get("stop")}
    for section in SECTIONS:
        body[section] = [{k: v for k, v in e.items() if k not in drop} for e in demand.get(section) or []]
    if "structure" in demand:
        body["structure"] = demand["structure"]
    return body


LAYERS = ("confirm", "compute")


def digest(demand: dict[str, Any]) -> str:
    return _hash(_body(demand, frozenset({"description"})))


def compute_digest(demand: dict[str, Any]) -> str:
    body = _body(demand, frozenset({"description", "source", "class"}))
    if "structure" in body:
        body["structure"] = {k: v for k, v in body["structure"].items() if k != "reason"}
    return _hash(body)


def legacy_digest(demand: dict[str, Any]) -> str:
    body = {k: demand.get(k) for k in ("schema", *SECTIONS, "stop")}
    if "structure" in demand:
        body["structure"] = demand["structure"]
    return _hash(body)


def as_current(stored: str | None, demand: dict[str, Any], layer: str = "compute", root: Path | None = None) -> str | None:
    if layer not in LAYERS:
        raise ValueError(f"unknown hash layer {layer!r}")
    if stored is None:
        return stored
    convert = digest if layer == "confirm" else compute_digest
    target = convert(demand)
    if stored in (target, legacy_digest(demand)):
        return target
    for archived in archived_demands(root) if root is not None else ():
        hashes = {legacy_digest(archived), digest(archived),
                  _hash(_body(archived, frozenset({"description", "source"})))}
        if stored in hashes and convert(archived) == target:
            return target
    return stored


def archived_demands(root: Path):
    for record in confirmations(root):
        try:
            if record.get("content"):
                yield validate(yaml.safe_load(record["content"]))
        except (SaosError, yaml.YAMLError, TypeError, ValueError):
            continue
    for path in sorted((root / "evaluations").glob("*/result.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            yield validate(data["demand"])
        except (OSError, ValueError, KeyError, TypeError, SaosError):
            continue


def structure_mode(demand: dict[str, Any]) -> str:
    rule = demand.get("structure") or {}
    return "prescribed" if isinstance(rule, dict) and rule.get("mode") == "prescribed" and str(rule.get("reason", "")).strip() else "free"


def checked(demand: dict[str, Any]) -> list[dict[str, Any]]:
    items = []
    for section in SECTIONS:
        for entry in demand.get(section) or []:
            if "check" not in entry:
                continue
            bound = {"constants": entry.get("goal"), "variables": entry.get("range"), "objectives": entry.get("must")}[section]
            item = {"id": entry["id"], "kind": KIND[section], "description": entry.get("description", ""), "check": entry["check"], "goal": bound,
                    "weight": weight(entry) if section == "objectives" else 1.0}
            if section == "objectives":
                item["origin"] = entry["origin"]
                direction = pursuit_of(entry)
                if direction:
                    item["direction"] = direction
                    item["ideal"] = float(entry.get("ideal", 0.0))
            if entry.get("wish") is not None:
                item["wish"] = entry["wish"]
            if "scale" in entry:
                item["scale"] = entry["scale"]
            items.append(item)
    return items


ASSUMPTION_RE = re.compile(r"^\s*agent\s+assumption", re.I)


def weak_basis(demand: dict[str, Any]) -> list[dict[str, Any]]:
    out = []
    for section in SECTIONS:
        for entry in demand.get(section) or []:
            bound = {"constants": entry.get("goal", entry.get("value")), "variables": entry.get("range"), "objectives": entry.get("must")}[section]
            if bound is None:
                continue
            source = str(entry.get("source") or "").strip()
            if not source or ASSUMPTION_RE.match(source):
                out.append({"id": entry["id"], "section": section, "bound": bound, "source": source or None})
    return out


def weight(entry: dict[str, Any]) -> float:
    return float(entry.get("weight", DEFAULT_WEIGHT[entry["origin"]]))


def pursuit_of(entry: dict[str, Any]) -> str | None:
    return "min" if entry.get("minimize") else "max" if entry.get("maximize") else None


def scored(entry: dict[str, Any]) -> bool:
    return entry.get("must") is not None or pursuit_of(entry) is not None


def blocking_questions(demand: dict[str, Any]) -> list[str]:
    return [q["question"] for q in demand.get("open_questions") or [] if q.get("blocking")]


def support_files(root: Path) -> dict[str, str]:
    base = root / CHECKS_DIR
    if not base.is_dir():
        return {}
    return {f.relative_to(root).as_posix(): jobs.sha256_file(f) for f in sorted(base.rglob("*"))
            if f.is_file() and "__pycache__" not in f.parts}


def prepare_scripts(root: Path, demand: dict[str, Any]) -> dict[str, dict[str, Any]]:
    scripts = {}
    for item in checked(demand):
        if "script" not in item["check"]:
            continue
        rel = str(item["check"]["script"])
        path = (root / rel).resolve()
        if root.resolve() not in path.parents:
            raise SaosError(ErrorCode.PATH_OUTSIDE_JOB, f"path escapes the job directory: {rel}")
        if (root / CHECKS_DIR).resolve() not in path.parents:
            raise SaosError(ErrorCode.BAD_ARGS, f"{item['id']}: check scripts live under {CHECKS_DIR}/ (got {rel})")
        try:
            source = path.read_text(encoding="utf-8")
            scripts[item["id"]] = {"source": source, "sha256": hashlib.sha256(source.encode("utf-8")).hexdigest()}
        except (OSError, UnicodeError) as exc:
            scripts[item["id"]] = {"source": None, "sha256": None, "error": f"{type(exc).__name__}: {exc}"}
    files = support_files(root)
    scripts[SUPPORT_KEY] = {"source": None, "sha256": hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest(), "files": files}
    code = code_files(root)
    if any("metric" in item["check"] for item in checked(demand)):
        from saos import config

        for name in ("metrics.py", "kit.py", "micro.py"):
            code[f"src/saos/{name}"] = jobs.sha256_file(config.code_path(f"src/saos/{name}"))
    if code:
        scripts[CODE_KEY] = {"source": None, "sha256": hashlib.sha256(json.dumps(code, sort_keys=True).encode()).hexdigest(), "files": code}
    return scripts


def code_files(root: Path) -> dict[str, str]:
    from saos import config

    base = root / CHECKS_DIR
    if not base.is_dir():
        return {}
    text = "\n".join(f.read_text(encoding="utf-8", errors="ignore") for f in sorted(base.rglob("*.py")) if "__pycache__" not in f.parts)
    names = []
    if re.search(r"\bctx\.metrics?\s*\(|\bsaos\.metrics\b|from\s+saos\s+import\s+[^\n]*\bmetrics\b", text):
        names.extend(("metrics.py", "micro.py", "kit.py"))
    if names or _KIT_RE.search(text):
        names.append("kit.py")
    return {f"src/saos/{name}": jobs.sha256_file(config.code_path(f"src/saos/{name}")) for name in names}


def method_digest(scripts: dict[str, dict[str, Any]]) -> str:
    versions = {key: value["sha256"] for key, value in scripts.items()}
    return hashlib.sha256(json.dumps(versions, sort_keys=True).encode()).hexdigest()


def _check_goal(where: str, goal: Any) -> None:
    if not isinstance(goal, dict) or not ({"max", "min", "equals"} & set(goal)) or set(goal) - {"max", "min", "equals", "tol"}:
        raise _bad(f"{where} needs max, min or equals (with tol), nothing else")
    for key in ("min", "max", "equals"):
        if key in goal and not _finite_number(goal[key]):
            raise _bad(f"{where}.{key} must be a finite number")
    if "equals" in goal and ("min" in goal or "max" in goal):
        raise _bad(f"{where}: equals cannot be combined with min or max")
    if "min" in goal and "max" in goal and goal["min"] > goal["max"]:
        raise _bad(f"{where}: min must not exceed max")
    if "equals" in goal and not _positive(goal.get("tol")):
        raise _bad(f"{where}: equals needs a positive tol")


def _check_method(where: str, check: Any) -> None:
    if not isinstance(check, dict) or len(check) != 1 or next(iter(check)) not in ("operand", "analysis", "script", "metric"):
        raise _bad(f"{where}: check must have exactly one of operand / analysis / script / metric")
    if "metric" in check:
        from saos import metrics

        metrics.validate(check["metric"], judging=True)


def validate(data: Any) -> dict[str, Any]:
    if not isinstance(data, dict) or data.get("schema") != 2:
        raise _bad("must be a mapping with schema: 2")
    unknown = set(data) - TOP_KEYS
    if unknown:
        raise _bad(f"unknown fields {sorted(unknown)}; allowed: {sorted(TOP_KEYS)}")
    if "structure" in data:
        rule = data["structure"]
        if not isinstance(rule, dict) or set(rule) - {"mode", "reason"} or rule.get("mode") not in STRUCTURE_MODES:
            raise _bad(f"structure must be {{mode: free|prescribed, reason}}, got {rule!r}")
        if rule["mode"] == "prescribed" and not str(rule.get("reason", "")).strip():
            raise _bad("structure: mode prescribed needs the reason the user gave for fixing the structure")
    notes = data.get("notes")
    if notes is not None and not (isinstance(notes, list) and all(isinstance(n, str) and n.strip() for n in notes)):
        raise _bad("notes must be a list of non-empty strings")
    seen: set[str] = set()
    for section in SECTIONS:
        entries = data.get(section) or []
        if not isinstance(entries, list):
            raise _bad(f"{section} must be a list")
        for e in entries:
            if not isinstance(e, dict) or not ID_RE.match(str(e.get("id", ""))):
                raise _bad(f"each entry of {section} needs an id (letters, digits, _)", entry=e)
            where = f"{section}.{e['id']}"
            if e["id"] in seen:
                raise _bad(f"duplicate id {e['id']} (ids are unique across all sections)")
            seen.add(e["id"])
            extra = set(e) - ITEM_KEYS[section]
            if extra:
                raise _bad(f"{where}: unknown fields {sorted(extra)}; allowed: {sorted(ITEM_KEYS[section])}")
            if not str(e.get("description", "")).strip():
                raise _bad(f"{where}: description is required")
            if "check" in e:
                _check_method(where, e["check"])
            bounds = {"constants": ("goal",), "variables": ("range",), "objectives": ("must", "wish")}[section]
            for key in bounds:
                if e.get(key) is not None:
                    _check_goal(f"{where}.{key}", e[key])
            if section == "constants" and not str(e.get("source", "")).strip():
                raise _bad(f"{where}: source is required (the user, a datasheet or paper, or 'agent assumption: <why>')")
            if section != "objectives" and ("check" in e) != (e.get(bounds[0]) is not None):
                raise _bad(f"{where}: give {bounds[0]} and check together (a bound must be measured; a check needs a bound)")
            if section == "objectives":
                if "check" not in e:
                    raise _bad(f"{where}: an objective needs a check")
                if e.get("origin") not in DEFAULT_WEIGHT:
                    raise _bad(f"{where}: origin must be user (stated or explicitly accepted by the user) or agent (filled in by you)")
                if e.get("minimize") not in (None, True) or e.get("maximize") not in (None, True) or (e.get("minimize") and e.get("maximize")):
                    raise _bad(f"{where}: write minimize: true or maximize: true, not both")
                direction = pursuit_of(e)
                if "ideal" in e and (direction is None or not _finite_number(e["ideal"])):
                    raise _bad(f"{where}: ideal is a finite number and goes with minimize / maximize")
                if direction == "max" and "ideal" not in e:
                    raise _bad(f"{where}: maximize needs ideal, the best value physically possible (e.g. 100 for a percentage); "
                               "G counts the distance to it")
                must = e.get("must")
                if "class" in e and (e["class"] not in CHECK_CLASSES or must is None):
                    raise _bad(f"{where}: class goes with must and is one of {CHECK_CLASSES}: first_order when powers, spacings and "
                               "conserved quantities fix the value, quality when optimisation brings it down")
                if must is not None and set(must) == {"max"} and float(must["max"]) == 0.0:
                    raise _bad(f"{where}: must {{max: 0}} is a pass line no design can meet, so the demand could never be achieved. "
                               "For 'as small as possible' write minimize: true with a scale, and keep must for the pass line the user "
                               "actually gave (ask for one if there is none)")
                if direction and not _positive(e.get("scale", _default_scale(must) if must else None)):
                    raise _bad(f"{where}: minimize / maximize needs a positive scale (the size of a difference that matters)")
                if "weight" in e and (not scored(e) or not _positive(e["weight"])):
                    raise _bad(f"{where}: weight must be a positive number and needs must, minimize or maximize (only those enter the shortfall)")
            if "options" in e and not (isinstance(e["options"], list) and e["options"]):
                raise _bad(f"{where}: options must be a non-empty list")
            for key in bounds[:1]:
                if e.get(key) is not None:
                    scale = e.get("scale", _default_scale(e[key]))
                    if not _positive(scale):
                        raise _bad(f"{where}: scale must be a positive number (the bound is 0, so give one explicitly)")
    if not data.get("objectives"):
        raise _bad("objectives must be a non-empty list")
    counted = [o for o in data["objectives"] if scored(o)]
    user = [weight(o) for o in counted if o["origin"] == "user"]
    over = [o["id"] for o in counted if o["origin"] == "agent" and user and weight(o) > min(user)]
    if over:
        raise _bad(f"agent objectives {over} weigh more than the lightest user objective ({min(user)})")
    questions = data.get("open_questions") or []
    if not isinstance(questions, list) or any(not isinstance(q, dict) or not str(q.get("question", "")).strip()
                                              or set(q) - {"question", "blocking"} or not isinstance(q.get("blocking", False), bool) for q in questions):
        raise _bad("open_questions must be a list of {question, blocking: true|false}")
    summary = data.get("summary")
    if not isinstance(summary, str) or not summary.strip():
        raise _bad("summary is required: a short account of the interview")
    if data.get("lang") is not None and data["lang"] not in i18n.LANGS:
        raise _bad(f"lang must be one of {i18n.LANGS} (the language the user writes in)")
    stop = {**DEFAULT_STOP, **(data.get("stop") or {})}
    if not (_positive(stop["rel"]) and isinstance(stop["max_rounds"], int) and stop["max_rounds"] > 0):
        raise _bad("stop.rel must be > 0 and stop.max_rounds a positive integer")
    if not stop["tiers"] or any(t not in TIERS for t in stop["tiers"]):
        raise _bad(f"stop.tiers must be a non-empty subset of {TIERS}")
    return {**data, "stop": stop}


def _finite_number(x: Any) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def _positive(x: Any) -> bool:
    return _finite_number(x) and x > 0


def _default_scale(goal: dict[str, Any]) -> float | None:
    if "equals" in goal:
        return float(goal["tol"])
    bound = goal.get("max", goal.get("min"))
    return abs(float(bound)) if bound is not None and float(bound) != 0 else None


def excess(goal: dict[str, Any], value: float) -> float:
    if "equals" in goal:
        return abs(value - float(goal["equals"])) - float(goal["tol"])
    if "max" in goal and "min" in goal:
        return max(value - float(goal["max"]), float(goal["min"]) - value)
    if "max" in goal:
        return value - float(goal["max"])
    return float(goal["min"]) - value


def miss_multiple(goal: dict[str, Any], value: float, scale: float | None = None) -> float:
    value = float(value)
    if not math.isfinite(value):
        return math.inf
    scale = float(scale if scale is not None else _default_scale(goal) or 1.0)
    over = excess(goal, value)
    if over <= BOUND_TOLERANCE * scale:
        return 1.0
    if "equals" not in goal:
        if "max" in goal and float(goal["max"]) > 0 and value > float(goal["max"]):
            return value / float(goal["max"])
        if "min" in goal and float(goal["min"]) > 0 and value < float(goal["min"]):
            return float(goal["min"]) / value if value > 0 else math.inf
    return 1.0 + over / scale


def reach(demand: dict[str, Any], values: dict[str, Any] | None) -> dict[str, Any]:
    items, blocking, unclassified = [], [], []
    for entry in demand.get("objectives") or []:
        goal = entry.get("must")
        if goal is None:
            continue
        check_class = entry.get("class")
        if check_class is None:
            unclassified.append(entry["id"])
        value = (values or {}).get(entry["id"])
        if value in ("inf", "-inf"):
            value = math.inf
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            items.append({"id": entry["id"], "class": check_class, "multiple": None, "blocking": False, "waivable": False})
            continue
        multiple = miss_multiple(goal, value, entry.get("scale"))
        blocks = multiple > 1.0 if check_class == "first_order" else multiple >= REACH_MULTIPLE
        items.append({"id": entry["id"], "class": check_class, "multiple": multiple, "blocking": blocks,
                      "waivable": blocks and check_class != "first_order" and multiple < REACH_HARD_MULTIPLE})
        if blocks:
            blocking.append(entry["id"])
    return {"threshold": REACH_MULTIPLE, "hard_threshold": REACH_HARD_MULTIPLE, "items": items, "blocking": blocking, "unclassified": unclassified,
            "measured": sum(i["multiple"] is not None for i in items), "prescribed": (demand.get("structure") or {}).get("mode") == "prescribed"}


def pursuit(item: dict[str, Any], value: float | None) -> float:
    if value is None or not math.isfinite(value):
        return math.inf
    ideal = float(item.get("ideal", 0.0))
    scale = float(item.get("scale", _default_scale(item["goal"]) if item.get("goal") else 1.0))
    return max(0.0, (value - ideal) if item["direction"] == "min" else (ideal - value)) / scale


def shortfall(item: dict[str, Any], value: float | None) -> float:
    if value is None or not math.isfinite(value):
        return math.inf
    goal = item["goal"]
    scale = float(item.get("scale", _default_scale(goal)))
    over = excess(goal, value)
    return 0.0 if over <= BOUND_TOLERANCE * scale else over / scale


def confirmations(root: Path) -> list[dict[str, Any]]:
    return read_jsonl(root / CONFIRMATIONS_FILE)


def confirmation_for(root: Path, sha: str, demand: dict[str, Any] | None = None) -> dict[str, Any] | None:
    return next((c for c in reversed(confirmations(root))
                 if (c.get("demand_sha") if demand is None else as_current(c.get("demand_sha"), demand, "confirm", root)) == sha), None)


CONFIRM_VIA = ("window", "cli", "ask", "auto")


def check_scripts(root: Path, demand: dict[str, Any]) -> list[dict[str, Any]]:
    out = []
    for item_id, script in prepare_scripts(root, demand).items():
        if item_id in (SUPPORT_KEY, CODE_KEY):
            continue
        spec = next(i for i in checked(demand) if i["id"] == item_id)
        doc = None
        if script.get("source") is not None:
            try:
                doc = (ast.get_docstring(ast.parse(script["source"])) or "").split("\n\n")[0].strip() or None
            except SyntaxError:
                doc = None
        out.append({"id": item_id, "script": spec["check"]["script"], "sha256": script.get("sha256"), "doc": doc})
    return out


def _changed_since(confirmed: dict[str, Any] | None, scripts: list[dict[str, Any]]) -> list[str] | None:
    if confirmed is None or "check_scripts" not in confirmed:
        return None
    at = confirmed["check_scripts"]
    return [s["id"] for s in scripts if at.get(s["id"]) != s["sha256"]]


def confirm(root: Path, quote: str, *, via: str = "cli", shown_sha: str | None = None, reason: str = "") -> dict[str, Any]:
    if via not in CONFIRM_VIA:
        raise SaosError(ErrorCode.BAD_ARGS, f"via must be one of {CONFIRM_VIA}")
    quote, reason = str(quote or "").strip(), str(reason or "").strip()
    if via in ("cli", "ask") and not quote:
        raise SaosError(ErrorCode.BAD_ARGS, "--quote must hold the user's own words of approval")
    if via == "auto":
        jobs.require_autonomous(root, "confirming the demand")
        if not reason:
            raise SaosError(ErrorCode.BAD_ARGS, "--reason must say why this demand is fit to work on (the problem statement it follows, the assumptions made)")
    path = path_of(root)
    d = load(path)
    sha = digest(d)
    if via == "window" and shown_sha != sha:
        raise SaosError(ErrorCode.BAD_ARGS, "the demand changed after the window showed it; read the new version and confirm again", {"demand_sha": sha})
    weak = weak_basis(d)
    missing = [w["id"] for w in weak if w["source"] is None]
    if missing:
        raise SaosError(ErrorCode.BAD_ARGS, f"every limit needs a source (the user, a datasheet, a paper, a textbook table, or 'agent assumption: <why>'); missing for {missing}",
                        {"missing_source": missing})
    scripts = {s["id"]: s["sha256"] for s in check_scripts(root, d)}
    record = {"demand_sha": sha, "via": via, "quote": quote, "time": jobs.now_iso(), "weak_basis": weak, "check_scripts": scripts,
              "content": path.read_text(encoding="utf-8")}
    if via == "auto":
        record["reason"] = reason
    with (root / CONFIRMATIONS_FILE).open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False) + "\n")
    return {**{k: v for k, v in record.items() if k != "content"}, "blocking_questions": blocking_questions(d)}


def confirm_gate(root: Path) -> dict[str, Any] | None:
    try:
        d = load_job(root)
    except SaosError:
        return None
    sha = digest(d)
    if confirmation_for(root, sha, d) is not None:
        return None
    weak = weak_basis(d)
    try:
        scripts = [{k: s[k] for k in ("id", "script", "doc")} for s in check_scripts(root, d)]
    except SaosError:
        scripts = []
    return {"demand_sha": sha, "summary": d["summary"], "weak_basis": weak, "missing_source": [w["id"] for w in weak if w["source"] is None],
            "blocking_questions": blocking_questions(d), "check_scripts": scripts}


def show(root: Path) -> dict[str, Any]:
    d = load_job(root)
    sha = digest(d)
    confirmed = confirmation_for(root, sha, d)
    scripts = check_scripts(root, d)
    changed = _changed_since(confirmed, scripts)
    return {"demand_sha": sha, "confirmed": confirmed, "blocking_questions": blocking_questions(d),
            "check_scripts": [{k: s[k] for k in ("id", "script", "doc")} for s in scripts],
            "undocumented_checks": [s["id"] for s in scripts if s["doc"] is None],
            **({"checks_changed_since_confirm": changed} if changed else {}),
            "open_questions": [q["question"] for q in d.get("open_questions") or [] if not q.get("blocking")],
            "counts": {s: len(d.get(s) or []) for s in SECTIONS}, "checks": [i["id"] for i in checked(d)],
            "summary": d["summary"], "notes": d.get("notes") or [],
            "weak_basis": weak_basis(d)}


def pick(data: Any, path: str) -> Any:
    tokens = PATH_RE.findall(path)
    current = data
    for token in (t.strip() for t in tokens):
        if not token:
            continue
        if token.startswith("['"):
            current = current[token[2:-2]]
        elif token.startswith("["):
            current = current[int(token[1:-1])]
        else:
            current = current[token]
    return current


def _evidence_path(ctx, path: Path) -> str | None:
    try:
        return path.relative_to(ctx.job.root).as_posix()
    except ValueError:
        return None


def error_kind(exc: Exception) -> str:
    from saos.protocol import ErrorCode, MaterialError, SaosError

    if isinstance(exc, MaterialError):
        return "material"
    if isinstance(exc, SaosError) and exc.code == ErrorCode.BACKEND_UNSUPPORTED:
        return "backend"
    return "computation"


def measure(ctx: ScriptContext, item: dict[str, Any], folder: Path, scripts: dict[str, dict[str, Any]]) -> dict[str, Any]:
    kind, spec = next(iter(item["check"].items()))
    evidence: dict[str, Any] = {}
    try:
        if kind == "operand":
            value = ctx.backend.operand(str(spec["type"]), int(spec.get("int1", 0)), int(spec.get("int2", 0)), [float(x) for x in spec.get("data", [])])
            evidence = {"operand": spec}
        elif kind == "metric":
            from saos import metrics

            result = metrics.measure(ctx, spec["id"], **spec.get("params", {}))
            output = folder / f"{item['id']}.json"
            write_json(output, result)
            evidence = {"metric": spec, "result": _evidence_path(ctx, output)}
            selected = metrics.scalar(result, spec)
            value = math.inf if selected is None else selected
        elif kind == "analysis":
            text_path = folder / f"{item['id']}.txt"
            data = ctx.backend.analysis(str(spec["type"]), dict(spec.get("settings") or {}), text_path)
            write_json(folder / f"{item['id']}.json", data)
            evidence = {"analysis": spec["type"], "settings": spec.get("settings") or {}, "path": spec["path"],
                        "text": _evidence_path(ctx, text_path) if data.get("text_file") else None}
            value = pick(data, str(spec["path"]))
        else:
            script = scripts[item["id"]]
            if script["source"] is None:
                return {"value": None, "error": script["error"], "evidence": {"source": str(spec)}}
            copy = folder / f"{item['id']}.py"
            write_text(copy, script["source"])
            evidence = {"script": _evidence_path(ctx, copy), "source": str(spec), "sha256": script["sha256"]}
            namespace: dict[str, Any] = {"__name__": f"saos_check_{item['id']}", "__file__": str(ctx.path(str(spec)))}
            exec(compile(script["source"], str(copy), "exec"), namespace)
            value = namespace["run"](ctx.child({"target": item["id"]}))
        value = float(value)
    except Exception as exc:
        if not ctx.backend.healthy() or (isinstance(exc, SaosError) and exc.code == ErrorCode.ZOS_CONNECTION_LOST):
            raise
        return {"value": None, "error": f"{type(exc).__name__}: {exc}", "error_kind": error_kind(exc), "evidence": evidence}
    if not math.isfinite(value):
        return {"value": None, "design_failure": True, "evidence": evidence}
    return {"value": value, "evidence": evidence}


def evaluate(ctx: ScriptContext, demand: dict[str, Any], scripts: dict[str, dict[str, Any]] | None = None,
             only: list[str] | None = None, lens: dict[str, Any] | None = None) -> dict[str, Any]:
    specs = checked(demand)
    if only is not None:
        unknown = sorted(set(only) - {s["id"] for s in specs})
        if unknown or not only:
            raise SaosError(ErrorCode.BAD_ARGS, f"--only needs ids of checks in the demand; unknown: {unknown}",
                            {"known": [s["id"] for s in specs]})
        specs = [s for s in specs if s["id"] in set(only)]
    scripts = prepare_scripts(ctx.job.root, demand) if scripts is None else scripts
    root = ctx.path("evaluations")
    root.mkdir(exist_ok=True)
    folder = root / f"{jobs.next_archive_number(root):03d}"
    folder.mkdir()
    support = scripts.get(SUPPORT_KEY, {}).get("files") or {}
    for rel in support:
        target_file = folder / "support" / rel
        target_file.parent.mkdir(parents=True, exist_ok=True)
        target_file.write_bytes((ctx.job.root / rel).read_bytes())
    from saos import config

    code = scripts.get(CODE_KEY, {}).get("files") or {}
    for rel in code:
        target_file = folder / "support" / "_saos" / rel
        target_file.parent.mkdir(parents=True, exist_ok=True)
        target_file.write_bytes(config.code_path(rel).read_bytes())
    items = []
    total = 0.0
    shared = ctx.child(ctx.args, cache={})
    identity = ctx.backend.identity()
    backend_name = identity["backend"]
    take_used = getattr(ctx.backend, "take_used", None) if getattr(ctx.backend, "standalone", False) else None
    paths = None
    if take_used is not None:
        paths = ctx.backend.unverified()
        take_used()
    operands: set[str] = set()
    for index, spec in enumerate(specs):
        item_folder = folder / f"{index:03d}-{spec['id']}"
        item_folder.mkdir()
        started = time.monotonic()
        measured = measure(shared, spec, item_folder, scripts)
        item = {k: v for k, v in spec.items() if k != "check"} | measured | {"duration_s": round(time.monotonic() - started, 2)}
        raw = take_used() if take_used is not None else frozenset()
        used = ctx.backend.unreconciled(raw) if take_used is not None else []
        operands.update(used)
        if used:
            item["operands_unverified"] = used
        provenance = {"unverified": paths, "operands_unverified": used} if take_used is not None else None
        if provenance is not None and "operand" in spec["check"]:
            provenance["unverified_affecting"] = ctx.backend.affected_by(raw)
            item["unverified_affecting"] = provenance["unverified_affecting"]
        if measured.get("error_kind") == "backend":
            item["trust"] = "refused"
        elif not measured.get("error"):
            item["trust"] = trust(backend_name, provenance)
        value = measured["value"]
        if spec["goal"] is not None:
            g = shortfall(spec, value)
            item.update(shortfall=g, passed=g == 0)
            total += spec["weight"] * g
        if "direction" in spec:
            item["pursuit"] = pursuit(spec, value)
            total += spec["weight"] * item["pursuit"]
        if "wish" in spec:
            item["wish_met"] = value is not None and excess(spec["wish"], value) <= BOUND_TOLERANCE * (_default_scale(spec["wish"]) or 1.0)
        items.append(item)
    judged = [i for i in items if i["goal"] is not None]
    daemon = getattr(ctx, "_daemon", None)
    provenance = {"unverified": paths, "operands_unverified": sorted(operands)} if take_used is not None else None
    from saos import geometry

    clash = geometry.parts_clash(ctx.backend)
    hard_failing = [i["id"] for i in judged if i["kind"] in HARD_KINDS and not i["passed"]] + (["parts_clash"] if clash else [])
    result = {"shortfall": total,
              "achieved": only is None and bool(judged) and all(i["passed"] for i in judged) and clash is None, "items": items,
              "partial": only is not None,
              "pursuing": any("direction" in i for i in items),
              "hard_failing": hard_failing,
              **({"parts_clash": clash} if clash else {}),
              "measurement_errors": [i["id"] for i in items if i.get("error")],
              "backend_unsupported": [i["id"] for i in items if i.get("error_kind") == "backend"],
              "trust": trust(backend_name, provenance),
              "demand": demand, "demand_sha": compute_digest(demand), "method_sha": method_digest(scripts),
              "support_files": support, **({"saos_code_files": code} if code else {}),
              "environment": {"saos_code_sha256": getattr(daemon, "code_sha256", None),
                              "opticstudio": identity["version"] if backend_name == "zos" else None,
                              "backend": backend_name,
                              "backend_version": identity["version"],
                              "precision": identity["precision"],
                              **({"provenance": provenance} if provenance else {})},
              "lens": lens or ctx.describe(), "evidence_dir": folder.relative_to(ctx.job.root).as_posix(),
              "evidence_file": (folder / "result.json").relative_to(ctx.job.root).as_posix()}
    write_json(folder / "result.json", result)
    ctx.job.seal(folder)
    return result


_PREPARED: dict[str, tuple[tuple[Any, ...], dict[str, Any], dict[str, dict[str, Any]]]] = {}


def _prepared(root: Path) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    checks = root / CHECKS_DIR
    stamp = (path_of(root).stat().st_mtime_ns,
             tuple(sorted((p.as_posix(), p.stat().st_mtime_ns) for p in checks.rglob("*") if p.is_file())) if checks.is_dir() else ())
    key = str(root.resolve())
    hit = _PREPARED.get(key)
    if hit is None or hit[0] != stamp:
        d = load_job(root)
        hit = (stamp, d, prepare_scripts(root, d))
        _PREPARED[key] = hit
    return hit[1], hit[2]


def quick(ctx, ids: list[str] | None = None, *, deadline: float | None = None) -> dict[str, Any]:
    import shutil
    import tempfile

    d, scripts = _prepared(ctx.job.root)
    specs = {s["id"]: s for s in checked(d)}
    wanted = list(dict.fromkeys(ids)) if ids is not None else [i for i, s in specs.items() if s["goal"] is not None or "direction" in s]
    unknown = [i for i in wanted if i not in specs]
    if unknown:
        raise SaosError(ErrorCode.BAD_ARGS, f"measure: unknown check ids {unknown}", {"known": sorted(specs)})
    shared = ctx.child(getattr(ctx, "args", {}), cache={})
    folder = Path(tempfile.mkdtemp(prefix="saos-measure-"))
    values: dict[str, float | None] = {}
    errors: dict[str, str] = {}
    error_kinds: dict[str, str] = {}
    gaps: dict[str, float] = {}
    pursued: dict[str, float] = {}
    durations: dict[str, float] = {}
    metric_results: dict[str, Any] = {}
    skipped: list[str] = []
    total = 0.0
    try:
        for item_id in wanted:
            if deadline is not None and time.monotonic() >= deadline:
                skipped.append(item_id)
                continue
            spec = specs[item_id]
            sub = folder / item_id
            sub.mkdir()
            started = time.monotonic()
            measured = measure(shared, spec, sub, scripts)
            durations[item_id] = round(time.monotonic() - started, 3)
            if "metric" in spec["check"] and not measured.get("error"):
                metric_results[item_id] = json.loads((sub / f"{item_id}.json").read_text(encoding="utf-8"))
            values[item_id] = measured["value"]
            if measured.get("error"):
                errors[item_id] = measured["error"]
                error_kinds[item_id] = measured.get("error_kind", "computation")
            if spec["goal"] is not None:
                gaps[item_id] = shortfall(spec, measured["value"])
                total += spec["weight"] * gaps[item_id]
            if "direction" in spec:
                pursued[item_id] = pursuit(spec, measured["value"])
                total += spec["weight"] * pursued[item_id]
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    from saos import geometry

    clash = geometry.parts_clash(ctx.backend)
    hard_failing = [i for i, g in gaps.items() if specs[i]["kind"] in HARD_KINDS and g > 0]
    return {"values": values, "shortfall": total, "gaps": gaps, "pursuit": pursued,
            "hard_failing": hard_failing + (["parts_clash"] if clash else []),
            **({"parts_clash": clash} if clash else {}),
            "invalid": [i for i, v in values.items() if v is None and i not in errors], "errors": errors, "error_kinds": error_kinds,
            "durations": durations, "skipped": skipped,
            **({"metric_results": metric_results} if metric_results else {})}
