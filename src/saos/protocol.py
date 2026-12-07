from __future__ import annotations

import json
import math
import numbers
import os
import tempfile
import time
from pathlib import Path
from typing import Any

REPLACE_RETRIES = 8
REPLACE_WAIT_S = 0.05


class ErrorCode:
    BACKEND_UNSUPPORTED = "BACKEND_UNSUPPORTED"
    LENS_COMPANION_MISMATCH = "LENS_COMPANION_MISMATCH"
    DAEMON_NOT_RUNNING = "DAEMON_NOT_RUNNING"
    DAEMON_ALREADY_RUNNING = "DAEMON_ALREADY_RUNNING"
    DAEMON_START_FAILED = "DAEMON_START_FAILED"
    DAEMON_TIMEOUT = "DAEMON_TIMEOUT"
    PROTOCOL_ERROR = "PROTOCOL_ERROR"
    UNKNOWN_OP = "UNKNOWN_OP"
    BAD_ARGS = "BAD_ARGS"
    JOB_NOT_FOUND = "JOB_NOT_FOUND"
    JOB_EXISTS = "JOB_EXISTS"
    PATH_OUTSIDE_JOB = "PATH_OUTSIDE_JOB"
    FILE_NOT_FOUND = "FILE_NOT_FOUND"
    FILE_EXISTS = "FILE_EXISTS"
    NO_LENS_LOADED = "NO_LENS_LOADED"
    JOB_MISMATCH = "JOB_MISMATCH"
    UNSAVED_CHANGES = "UNSAVED_CHANGES"
    VALUE_NOT_APPLIED = "VALUE_NOT_APPLIED"
    VERIFY_FAILED = "VERIFY_FAILED"
    SCRIPT_ERROR = "SCRIPT_ERROR"
    SPEC_CHANGED = "SPEC_CHANGED"
    DEMAND_NOT_CONFIRMED = "DEMAND_NOT_CONFIRMED"
    DEMAND_BLOCKED = "DEMAND_BLOCKED"
    CANCELLED = "CANCELLED"
    POOL_BUSY = "POOL_BUSY"
    BUSY = "BUSY"
    MODEL_NOT_APPROVED = "MODEL_NOT_APPROVED"
    LENS_MODIFIED_BY_CHECK = "LENS_MODIFIED_BY_CHECK"
    DUPLICATE_ROUND = "DUPLICATE_ROUND"
    EVIDENCE_TAMPERED = "EVIDENCE_TAMPERED"
    ZOS_ERROR = "ZOS_ERROR"
    ZOS_LOAD_FAILED = "ZOS_LOAD_FAILED"
    ZOS_SAVE_FAILED = "ZOS_SAVE_FAILED"
    ZOS_LICENSE = "ZOS_LICENSE"
    ZOS_VERSION_MISMATCH = "ZOS_VERSION_MISMATCH"
    ZOS_CONNECTION_LOST = "ZOS_CONNECTION_LOST"
    INTERNAL_ERROR = "INTERNAL_ERROR"


class SaosError(Exception):
    def __init__(self, code: str, message: str, details: dict[str, Any] | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or {}

    def to_dict(self) -> dict[str, Any]:
        return {"code": self.code, "message": self.message, "details": self.details}


def ok(result: Any) -> dict[str, Any]:
    return {"ok": True, "result": result}


def fail(err: SaosError) -> dict[str, Any]:
    return {"ok": False, "error": err.to_dict()}


def jsonable(value: Any) -> Any:
    if isinstance(value, float):
        if math.isnan(value):
            return None
        if math.isinf(value):
            return "inf" if value > 0 else "-inf"
        return value
    if isinstance(value, dict):
        return {k: jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [jsonable(v) for v in value]
    if type(value).__module__ == "numpy" and hasattr(value, "tolist"):
        return jsonable(value.tolist())
    return value


def write_json(path: Path, data: Any, *, strict: bool = False) -> None:
    text = json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) if strict else json.dumps(jsonable(data), ensure_ascii=False, indent=2)
    write_text(path, text)


def write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".", suffix=".tmp")
    tmp = Path(name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        for attempt in range(REPLACE_RETRIES):
            try:
                os.replace(tmp, path)
                return
            except PermissionError:
                if attempt == REPLACE_RETRIES - 1:
                    raise
                time.sleep(REPLACE_WAIT_S * (attempt + 1))
    finally:
        tmp.unlink(missing_ok=True)


def read_json(path: Path | str) -> Any:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise SaosError(ErrorCode.BAD_ARGS, f"cannot read JSON file {path}: {exc}") from exc


def read_jsonl(path: Path) -> list[Any]:
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def finite(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, numbers.Real):
        return None
    value = float(value)
    return value if math.isfinite(value) else None


TRUST_LEVELS = ("measured", "reconciled", "unreconciled", "refused")


def trust(backend: str | None, provenance: dict[str, Any] | None = None) -> str | None:
    if backend == "zos":
        return "measured"
    if backend != "rtc":
        return None
    if provenance is None:
        return "unreconciled"
    paths = provenance["unverified_affecting"] if "unverified_affecting" in provenance else provenance.get("unverified")
    return "unreconciled" if paths or provenance.get("operands_unverified") else "reconciled"


def stamp(backend: Any, single: bool = False) -> dict[str, Any]:
    identity = backend.identity()
    standalone = getattr(backend, "standalone", False) and hasattr(backend, "provenance")
    provenance = (backend.provenance(single=True) if single else backend.provenance()) if standalone else None
    return {"computed_by": provenance or identity, "trust": trust(identity.get("backend"), provenance)}


def encode(message: dict[str, Any]) -> bytes:
    return json.dumps(jsonable(message), ensure_ascii=False).encode("utf-8")


def decode(raw: bytes) -> dict[str, Any]:
    try:
        message = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise SaosError(ErrorCode.PROTOCOL_ERROR, f"cannot parse message: {exc}") from exc
    if not isinstance(message, dict):
        raise SaosError(ErrorCode.PROTOCOL_ERROR, "messages must be JSON objects")
    return message


class MaterialError(SaosError):
    pass
