from __future__ import annotations

import hashlib
import os
import re
from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parent
REPO_ROOT = PACKAGE_DIR.parents[1]
IN_CHECKOUT = (REPO_ROOT / "pyproject.toml").is_file() and (REPO_ROOT / "src" / "saos").resolve() == PACKAGE_DIR
PACKAGED_LIBRARY = PACKAGE_DIR / "_library"
PACKAGED_SKILL = PACKAGE_DIR / "_skill"


def library_dir() -> Path:
    explicit = os.environ.get("SAOS_LIBRARY")
    if explicit:
        return Path(explicit).resolve()
    return REPO_ROOT / "library" if IN_CHECKOUT else PACKAGED_LIBRARY


def skill_dir() -> Path:
    return REPO_ROOT / ".agents" / "skills" / "saos" if IN_CHECKOUT else PACKAGED_SKILL


def code_path(rel: str) -> Path:
    prefix = "src/saos/"
    if not rel.startswith(prefix):
        raise ValueError(f"not a saos code label: {rel}")
    return PACKAGE_DIR / rel[len(prefix):]

DEFAULT_OPTICSTUDIO_DIR = r"C:\Program Files\Ansys Zemax OpticStudio 2024 R1.00"
EXPECTED_ZOS_VERSION = (24, 1, 0)
LICENSED_INSTANCES = 8


RESERVED_CORES = 2


def compute_cores() -> int:
    return max(1, (os.cpu_count() or 1) - RESERVED_CORES)


WORK_ROOT = REPO_ROOT / "work" if IN_CHECKOUT else Path.home() / ".saos" / "work"
DEFAULT_INSTANCE = "main"
INSTANCE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,47}$")


def saos_home() -> Path:
    explicit = os.environ.get("SAOS_HOME")
    if explicit:
        return Path(explicit).resolve()
    instance = os.environ.get("SAOS_INSTANCE") or DEFAULT_INSTANCE
    if not INSTANCE_RE.match(instance):
        from saos.protocol import ErrorCode, SaosError

        raise SaosError(ErrorCode.BAD_ARGS, f"SAOS_INSTANCE: letters, digits, - and _, 1–48 chars, starting with a letter or digit: {instance!r}")
    return (WORK_ROOT / instance).resolve()


def jobs_dir() -> Path:
    return saos_home() / "jobs"


def daemon_dir() -> Path:
    return saos_home() / "daemon"


def daemon_state_file() -> Path:
    return daemon_dir() / "state.json"


def daemon_authkey_file() -> Path:
    return daemon_dir() / "authkey"


def daemon_log_file() -> Path:
    return daemon_dir() / "daemon.log"


def daemon_registry_dir() -> Path:
    explicit = os.environ.get("SAOS_DAEMON_REGISTRY")
    if explicit:
        return Path(explicit)
    return Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "saos" / "daemons"


def pipe_family() -> str:
    return "AF_PIPE" if os.name == "nt" else "AF_UNIX"


def pipe_address() -> str:
    digest = hashlib.sha1(str(saos_home()).lower().encode("utf-8")).hexdigest()[:12]
    if os.name == "nt":
        return rf"\\.\pipe\saos-{digest}"
    import tempfile

    return str(Path(tempfile.gettempdir()) / f"saos-{digest}.sock")


def opticstudio_dir() -> str:
    return os.environ.get("SAOS_OPTICSTUDIO_DIR", DEFAULT_OPTICSTUDIO_DIR)


def backend_name() -> str:
    return os.environ.get("SAOS_BACKEND", "auto").strip().lower()


def glass_dir() -> Path | None:
    value = os.environ.get("SAOS_GLASSCAT", "").strip()
    return Path(value) if value else None


COMPUTE_PRECISION = "float64"


def code_sha256() -> str:
    import hashlib

    pkg = Path(__file__).resolve().parent
    h = hashlib.sha256()
    for f in sorted(pkg.rglob("*.py")):
        h.update(f.relative_to(pkg).as_posix().encode("utf-8") + b"\0" + f.read_bytes() + b"\0")
    return h.hexdigest()
