from __future__ import annotations

import hashlib
import importlib.util
import logging
import os
import platform
import re
import shutil
import subprocess
import sys
import sysconfig
import tempfile
from pathlib import Path

_DIR = Path(__file__).resolve().parent
_SOURCE = _DIR / "_native.c"
_SOURCES = ("_native.c", "_fast_opt.inc", "_fast_mc.inc")
_COMPILE_TIMEOUT = 60
_LOG = logging.getLogger(__name__)
_MOD = None
_TRIED = False
_LAST_ERROR: str | None = None


def last_error() -> str | None:
    return _LAST_ERROR


def _set_error(msg: str) -> None:
    global _LAST_ERROR
    _LAST_ERROR = msg
    _LOG.debug("rtc native fallback: %s", msg)


def _find_compiler() -> str | None:
    return shutil.which("clang") or shutil.which("cc") or shutil.which("gcc")


def _compiler_signature(cc: str) -> str:
    try:
        real = os.path.realpath(cc)
        st = os.stat(real)
        return f"{real}:{st.st_size}:{st.st_mtime_ns}"
    except OSError:
        return cc


def _cache_dir() -> Path | None:
    candidates: list[Path] = []
    override = os.environ.get("RTC_NATIVE_CACHE_DIR")
    if override:
        candidates.append(Path(override))
    else:
        if sys.platform == "win32":
            base = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
            candidates.append(base / "rtc" / "native")
        elif sys.platform == "darwin":
            candidates.append(Path.home() / "Library" / "Caches" / "rtc" / "native")
        else:
            xdg = os.environ.get("XDG_CACHE_HOME")
            base = Path(xdg) if xdg else (Path.home() / ".cache")
            candidates.append(base / "rtc" / "native")
        user_tag = re.sub(r"[^A-Za-z0-9_.-]+", "_", os.environ.get("USER") or os.environ.get("USERNAME") or "user")
        candidates.append(Path(tempfile.gettempdir()) / f"rtc-native-{user_tag}")

    for path in candidates:
        try:
            path.mkdir(parents=True, exist_ok=True)
            probe = path / f".probe.{os.getpid()}"
            probe.write_bytes(b"")
            probe.unlink(missing_ok=True)
            return path
        except OSError:
            continue
    return None


def _host_tag() -> str:
    raw = f"{platform.node()}-{platform.machine()}-{sys.platform}"
    return hashlib.sha256(raw.encode("utf-8", "replace")).hexdigest()[:8]


def _cache_digest(cc: str, np_inc: str, suffix: str) -> str:
    h = hashlib.sha256()
    for name in _SOURCES:
        p = _DIR / name
        if p.is_file():
            h.update(name.encode("utf-8"))
            h.update(b"\0")
            h.update(p.read_bytes())
            h.update(b"\0")
    meta = "\n".join([
        sys.platform,
        platform.machine(),
        platform.processor(),
        platform.node(),
        sysconfig.get_platform(),
        f"{sys.version_info.major}.{sys.version_info.minor}",
        suffix,
        np_inc,
        _compiler_signature(cc),
    ])
    h.update(meta.encode("utf-8", "replace"))
    return h.hexdigest()[:16]


def _compile(so_path: Path, cc: str, np_inc: str) -> bool:
    inc = sysconfig.get_path("include")
    if not inc:
        _set_error("python include directory not found")
        return False
    tmp_path = so_path.with_name(f"{so_path.name}.{os.getpid()}.tmp")
    cmd = [
        cc,
        "-O3",
        "-fno-math-errno",
        "-fno-trapping-math",
        "-fPIC",
        "-shared",
        f"-I{inc}",
        f"-I{np_inc}",
    ]
    if sys.platform == "darwin":
        cmd += ["-mcpu=native", "-undefined", "dynamic_lookup"]
    else:
        cmd += ["-march=native", "-lm"]
    cmd += [str(_SOURCE), "-o", str(tmp_path)]
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=_COMPILE_TIMEOUT)
    except subprocess.TimeoutExpired:
        _unlink_quiet(tmp_path)
        _set_error(f"compile timed out after {_COMPILE_TIMEOUT}s")
        return False
    except (OSError, subprocess.SubprocessError) as exc:
        _unlink_quiet(tmp_path)
        _set_error(f"compile launch failed: {exc}")
        return False

    if res.returncode != 0:
        _unlink_quiet(tmp_path)
        detail = (res.stderr or res.stdout or "").strip()
        if len(detail) > 600:
            detail = detail[:600] + "..."
        _set_error(f"compile failed (rc={res.returncode}): {detail}" if detail else f"compile failed (rc={res.returncode})")
        return False

    try:
        os.replace(tmp_path, so_path)
    except OSError as exc:
        _unlink_quiet(tmp_path)
        if so_path.is_file():
            return True
        _set_error(f"cache commit failed: {exc}")
        return False
    return True


def _unlink_quiet(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass


def _exec_module(so_path: Path):
    spec = importlib.util.spec_from_file_location("rtc._native", so_path)
    if spec is None or spec.loader is None:
        _set_error(f"load spec unavailable for {so_path.name}")
        return None
    mod = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(mod)
    except (ImportError, OSError, RuntimeError) as exc:
        _set_error(f"load failed ({so_path.name}): {type(exc).__name__}: {exc}")
        return None
    return mod


def load():
    global _MOD, _TRIED, _LAST_ERROR
    if _TRIED:
        return _MOD
    _TRIED = True
    _LAST_ERROR = None
    if os.environ.get("RTC_DISABLE_NATIVE") == "1" or not _SOURCE.is_file():
        return None

    cc = _find_compiler()
    if not cc:
        _set_error("no C compiler found")
        return None

    try:
        import numpy
        np_inc = numpy.get_include()
    except (ImportError, AttributeError, OSError) as exc:
        _set_error(f"numpy include unavailable: {exc}")
        return None

    cache = _cache_dir()
    if cache is None:
        _set_error("no writable cache directory for native kernel")
        return None

    suffix = sysconfig.get_config_var("EXT_SUFFIX") or ".so"
    host = _host_tag()
    digest = _cache_digest(cc, np_inc, suffix)
    so_path = cache / f"_native_{host}_{digest}{suffix}"

    compiled_now = False
    if not so_path.is_file():
        for old in cache.glob(f"_native_{host}_*{suffix}"):
            if old != so_path:
                _unlink_quiet(old)
        if not _compile(so_path, cc, np_inc):
            return None
        compiled_now = True

    mod = _exec_module(so_path)
    if mod is None and not compiled_now:
        _unlink_quiet(so_path)
        if _compile(so_path, cc, np_inc):
            mod = _exec_module(so_path)
    if mod is None:
        return None

    _LAST_ERROR = None
    _MOD = mod
    return _MOD
