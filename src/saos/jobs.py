from __future__ import annotations

import hashlib
import json
import logging
import os
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path, PureWindowsPath
from typing import Any

from saos import config
from saos.protocol import ErrorCode, SaosError, write_json

JOB_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,79}$")
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,47}$")
LENS_SUFFIX = ".zmx"


def now_iso(*, timespec: str = "seconds") -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec=timespec)


SEALS_FILE = "seals.jsonl"
PROGRESS_FILE = "progress.json"
VIEW_FILE = "view.json"
METRICS_FILE = "metrics.json"
CANCEL_FILE = "cancel.request"
ARCHIVE_LENS_DIRS = ("rounds", "captures")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def next_archive_number(folder: Path) -> int:
    numbers = [int(p.name.split("-", 1)[0]) for p in folder.iterdir() if p.name.split("-", 1)[0].isdigit()]
    return max(numbers, default=0) + 1


@dataclass(frozen=True)
class Job:
    id: str
    root: Path

    @property
    def mode(self) -> str:
        return mode_of(self.root)

    @property
    def state_file(self) -> Path:
        return self.root / "job.json"

    @property
    def lenses_dir(self) -> Path:
        return self.root / "lenses"

    @property
    def log_file(self) -> Path:
        return self.root / "log.jsonl"

    def read_state(self) -> dict[str, Any]:
        return json.loads(self.state_file.read_text(encoding="utf-8"))

    def update_state(self, **fields: Any) -> dict[str, Any]:
        state = self.read_state()
        state.update(fields)
        state["updated_at"] = now_iso()
        write_json(self.state_file, state)
        return state

    def is_archive_lens(self, path: Path) -> bool:
        try:
            rel = path.resolve().relative_to(self.lenses_dir.resolve())
        except ValueError:
            return False
        return len(rel.parts) > 1 and rel.parts[0] in ARCHIVE_LENS_DIRS

    def seal(self, *paths: Path) -> None:
        lines = []
        for p in paths:
            p = Path(p)
            for f in sorted(p.rglob("*")) if p.is_dir() else [p]:
                if f.is_file():
                    lines.append(json.dumps({"path": f.resolve().relative_to(self.root.resolve()).as_posix(),
                                             "sha256": sha256_file(f), "time": now_iso()}, ensure_ascii=False))
        if lines:
            with (self.root / SEALS_FILE).open("a+b") as fh:
                fh.seek(0)
                if os.name == "nt":
                    import msvcrt

                    msvcrt.locking(fh.fileno(), msvcrt.LK_LOCK, 1)
                else:
                    import fcntl

                    fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
                try:
                    fh.seek(0, 2)
                    fh.write("".join(line + "\n" for line in lines).encode("utf-8"))
                    fh.flush()
                finally:
                    fh.seek(0)
                    if os.name == "nt":
                        msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
                    else:
                        fcntl.flock(fh.fileno(), fcntl.LOCK_UN)

    def verify_seals(self) -> list[dict[str, Any]]:
        path = self.root / SEALS_FILE
        if not path.is_file():
            return []
        latest: dict[str, str] = {}
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                row = json.loads(line)
                latest[row["path"]] = row["sha256"]
        problems = []
        for rel, sha in sorted(latest.items()):
            f = self.root / rel
            if not f.is_file():
                problems.append({"path": rel, "problem": "missing"})
            elif sha256_file(f) != sha:
                problems.append({"path": rel, "problem": "changed"})
        return problems

    def write_progress(self, **fields: Any) -> dict[str, Any]:
        current = self.read_progress() or {}
        current.update(fields, updated=now_iso())
        try:
            write_json(self.root / PROGRESS_FILE, current)
        except OSError as exc:
            logging.getLogger("saos.jobs").warning("progress.json of job %s not written: %s", self.id, exc)
            current["write_error"] = f"{type(exc).__name__}: {exc}"[:300]
        return current

    def read_progress(self) -> dict[str, Any] | None:
        path = self.root / PROGRESS_FILE
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def request_cancel(self) -> dict[str, Any]:
        (self.root / CANCEL_FILE).write_text(now_iso(), encoding="utf-8")
        detached = detached_runs(self.root)
        for run in detached:
            (self.root / run["folder"] / CANCEL_FILE).write_text(now_iso(), encoding="utf-8")
        return {"job": self.id, "cancel_requested": True, "progress": self.read_progress(), "detached": [r["folder"] for r in detached]}

    def cancel_requested(self) -> bool:
        return (self.root / CANCEL_FILE).is_file()

    def clear_cancel(self) -> None:
        (self.root / CANCEL_FILE).unlink(missing_ok=True)

    def append_log(self, record: dict[str, Any]) -> None:
        line = json.dumps({"time": now_iso(), **record}, ensure_ascii=False)
        with self.log_file.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")

    def resolve_lens(self, name: str, *, must_exist: bool) -> Path:
        if not name or Path(name).is_absolute() or Path(name).drive or PureWindowsPath(name).drive:
            raise SaosError(ErrorCode.PATH_OUTSIDE_JOB, f"lens files must be paths relative to lenses/: {name!r}")
        path = (self.lenses_dir / name).resolve()
        lenses = self.lenses_dir.resolve()
        if lenses not in path.parents:
            raise SaosError(
                ErrorCode.PATH_OUTSIDE_JOB,
                f"path escapes lenses/ of job {self.id}: {name!r}",
                {"job": self.id, "path": str(path)},
            )
        if path.suffix.lower() != LENS_SUFFIX:
            raise SaosError(ErrorCode.BAD_ARGS, f"lens files must be {LENS_SUFFIX}: {name!r}")
        if must_exist and not path.is_file():
            raise SaosError(ErrorCode.FILE_NOT_FOUND, f"job {self.id} has no lens file {name!r}")
        return path

    def relative_lens(self, path: Path) -> str:
        return path.resolve().relative_to(self.lenses_dir.resolve()).as_posix()


DETACHED_DIRS = ("scans",)


def inside(root: Path, rel: str) -> Path:
    import os

    base = Path(root).resolve()
    target = Path(os.path.normpath(base / rel))
    existing = target
    while not existing.exists() and existing != existing.parent:
        existing = existing.parent
    real = existing.resolve()
    if base not in target.parents or (real != base and base not in real.parents):
        raise SaosError(ErrorCode.PATH_OUTSIDE_JOB, f"path escapes the job directory: {rel}")
    return target


def detached_runs(root: Path) -> list[dict[str, Any]]:
    from saos import client

    out = []
    for name in DETACHED_DIRS:
        base = root / name
        if not base.is_dir():
            continue
        for folder in sorted(base.iterdir()):
            try:
                progress = json.loads((folder / PROGRESS_FILE).read_text(encoding="utf-8"))
                alive = (isinstance(progress, dict) and progress.get("status") == "running"
                         and client.pid_alive(int(progress.get("daemon_pid") or 0)))
            except (OSError, ValueError, TypeError, OverflowError, RecursionError):
                continue
            if alive:
                out.append({**progress, "folder": folder.relative_to(root).as_posix()})
    return out


def get_job(job_id: str) -> Job:
    if not isinstance(job_id, str) or not JOB_ID_RE.match(job_id):
        raise SaosError(ErrorCode.BAD_ARGS, f"malformed job id: {job_id!r}")
    root = config.jobs_dir() / job_id
    if not (root / "job.json").is_file():
        raise SaosError(ErrorCode.JOB_NOT_FOUND, f"no design job {job_id}")
    return Job(job_id, root)


MODES = ("interactive", "autonomous", "analyse")
REVISIONS_FILE = "revisions.jsonl"


def mode_of(root: Path) -> str:
    try:
        mode = json.loads((Path(root) / "job.json").read_text(encoding="utf-8")).get("mode")
    except (OSError, ValueError):
        mode = None
    return mode if mode in MODES else "interactive"


def require_autonomous(root: Path, what: str) -> None:
    mode = mode_of(root)
    if mode == "analyse":
        raise SaosError(ErrorCode.BAD_ARGS, f"{what} belongs to a design job; this is an analysis job, which has no gates. "
                        "For a design, create an interactive job and import the lens (saos job create, saos lens import)")
    if mode != "autonomous":
        raise SaosError(ErrorCode.BAD_ARGS, f"{what} by the agent alone is only for autonomous jobs; this job is interactive, so the user decides "
                        "(the workflow window's button, their words in the conversation with --quote, or their answer to your ask-user tool with --quote --asked)")


MODE_VIA = ("window", "cli", "ask")


def make_interactive(job: Job, quote: str = "", via: str = "window") -> dict[str, Any]:
    if via not in MODE_VIA:
        raise SaosError(ErrorCode.BAD_ARGS, f"via must be one of {MODE_VIA}")
    quote = str(quote or "").strip()
    if job.mode == "analyse":
        raise SaosError(ErrorCode.BAD_ARGS, "an analysis job has no gates to hand to the user; create an interactive job for a design")
    if via in ("cli", "ask") and not quote:
        raise SaosError(ErrorCode.BAD_ARGS, "--quote must hold the user's own words asking to take the gates back")
    if job.mode == "interactive":
        return {"mode": "interactive", "changed": False}
    time = now_iso()
    job.update_state(mode="interactive", mode_changed_at=time, mode_changed_via=via)
    job.append_log({"op": "job.mode", "ok": True, "args": {"mode": "interactive", "via": via}})
    channel = {"window": "在窗口里", "cli": "在对话里", "ask": "在询问工具里"}[via]
    interview = job.root / "sources" / "interview.md"
    interview.parent.mkdir(parents=True, exist_ok=True)
    with interview.open("a", encoding="utf-8") as fh:
        fh.write(f"\n## {time} 用户{channel}把任务改为参与（interactive）\n\n{quote[:4000] or '（窗口按钮，无原话）'}\n")
    return {"mode": "interactive", "changed": True}


def record_revision(job: Job, gate: str, target: str, note: str) -> dict[str, Any]:
    note = str(note or "").strip()
    if gate not in ("demand", "model") or not target or not note:
        raise SaosError(ErrorCode.BAD_ARGS, "a change request needs the gate (demand or model), the version shown and the user's note")
    record = {"gate": gate, "target": target, "note": note[:4000], "time": now_iso()}
    with (job.root / REVISIONS_FILE).open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False) + "\n")
    label = {"demand": f"需求单 {target[:8]}", "model": f"建模说明 {target}"}[gate]
    interview = job.root / "sources" / "interview.md"
    interview.parent.mkdir(parents=True, exist_ok=True)
    with interview.open("a", encoding="utf-8") as fh:
        fh.write(f"\n## {record['time']} 用户在窗口里要求修改（{label}）\n\n{record['note']}\n")
    return record


def revisions(root: Path) -> list[dict[str, Any]]:
    path = Path(root) / REVISIONS_FILE
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def create_job(name: str, mode: str = "interactive") -> Job:
    if not NAME_RE.match(name or ""):
        raise SaosError(ErrorCode.BAD_ARGS, "job names: letters, digits, - and _, 1–48 chars, starting with a letter or digit")
    if mode not in MODES:
        raise SaosError(ErrorCode.BAD_ARGS, f"mode must be one of {MODES}")

    job_id = f"{datetime.now():%Y%m%d-%H%M%S}-{name}"
    root = config.jobs_dir() / job_id
    try:
        root.mkdir(parents=True, exist_ok=False)
    except FileExistsError as exc:
        raise SaosError(ErrorCode.JOB_EXISTS, f"design job {job_id} already exists") from exc

    job = Job(job_id, root)
    job.lenses_dir.mkdir()
    (root / "sources").mkdir()

    created = now_iso()
    write_json(
        job.state_file,
        {
            "id": job_id,
            "name": name,
            "mode": mode,
            "status": "created",
            "created_at": created,
            "updated_at": created,
            "current_lens": None,
            "last_saved": None,
        },
    )
    job.append_log({"op": "job.create", "ok": True, "args": {"name": name, "mode": mode}})
    return job


def list_jobs() -> list[dict[str, Any]]:
    root = config.jobs_dir()
    if not root.is_dir():
        return []
    result = []
    for entry in sorted(root.iterdir()):
        state_file = entry / "job.json"
        if state_file.is_file():
            state = json.loads(state_file.read_text(encoding="utf-8"))
            result.append({k: state.get(k) for k in ("id", "status", "created_at", "current_lens")})
    return result


def sealed(root: Path, relative: str) -> bool:
    path, recorded = root / SEALS_FILE, None
    if not path.is_file() or not (root / relative).is_file():
        return False
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            row = json.loads(line)
            if row.get("path") == relative:
                recorded = row.get("sha256")
    return recorded is not None and recorded == sha256_file(root / relative)


def require_zos_history(root: Path) -> None:
    legacy = (root / "stages" / "zos.json").is_file()
    path = root / "ledger.jsonl"
    if path.is_file() and not legacy:
        with path.open(encoding="utf-8") as stream:
            legacy = any(json.loads(line).get("stage") == "exploration" for line in stream if line.strip())
    if legacy:
        raise SaosError(ErrorCode.BAD_ARGS,
                        "this is a legacy hybrid job; keep its evidence unchanged, create a new job, "
                        "import an OpticStudio .zmx or rebuild from the original prescription, then confirm and measure again")
