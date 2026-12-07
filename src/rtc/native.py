from __future__ import annotations

import ctypes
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


def _find_vcvars() -> str | None:
    if sys.platform != "win32":
        return None
    arch_bat = "vcvars64.bat" if sys.maxsize > 2**32 else "vcvars32.bat"
    pf86 = os.environ.get("ProgramFiles(x86)") or r"C:\Program Files (x86)"
    vswhere = Path(pf86) / "Microsoft Visual Studio" / "Installer" / "vswhere.exe"
    if vswhere.is_file():
        try:
            res = subprocess.run(
                [
                    str(vswhere),
                    "-latest",
                    "-products",
                    "*",
                    "-requires",
                    "Microsoft.VisualStudio.Component.VC.Tools.x86.x64",
                    "-property",
                    "installationPath",
                ],
                capture_output=True,
                text=True,
                timeout=5,
            )
            install = res.stdout.strip()
            if install:
                bat = Path(install) / "VC" / "Auxiliary" / "Build" / arch_bat
                if bat.is_file():
                    return str(bat)
        except (OSError, subprocess.SubprocessError):
            pass
    return None


def _find_compiler() -> str | None:
    if sys.platform == "win32":
        cl = shutil.which("cl")
        if cl:
            return cl
        vcvars = _find_vcvars()
        if vcvars:
            return f"vcvars:{vcvars}"
        return shutil.which("clang") or shutil.which("gcc")
    return shutil.which("clang") or shutil.which("cc") or shutil.which("gcc")


def _win_has_avx2() -> bool:
    if sys.platform != "win32" or platform.machine().lower() not in ("amd64", "x86_64"):
        return False
    try:
        return bool(ctypes.windll.kernel32.IsProcessorFeaturePresent(40))
    except (AttributeError, OSError):
        return False


def _compiler_signature(cc: str) -> str:
    raw = cc[len("vcvars:"):] if cc.startswith("vcvars:") else cc
    try:
        real = os.path.realpath(raw)
        st = os.stat(real)
        sig = f"{cc}:{real}:{st.st_size}:{st.st_mtime_ns}"
    except OSError:
        sig = cc
    if sys.platform == "win32" and (cc.startswith("vcvars:") or Path(raw).stem.lower() == "cl"):
        sig += f":avx2={int(_win_has_avx2())}"
    return sig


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


def _python_win_lib() -> tuple[Path, str] | None:
    lib_name = f"python{sys.version_info.major}{sys.version_info.minor}.lib"
    for root in (Path(sys.base_prefix), Path(sys.prefix)):
        libs = root / "libs"
        if (libs / lib_name).is_file():
            return libs, lib_name
    return None


def _compile_msvc(so_path: Path, cc: str, inc: str, np_inc: str) -> bool:
    py_lib = _python_win_lib()
    if py_lib is None:
        _set_error("python import library (.lib) not found for MSVC build")
        return False
    libs_dir, lib_name = py_lib
    stem = f"{so_path.stem}.{os.getpid()}.tmp"
    tmp_path = so_path.with_name(f"{stem}{so_path.suffix}")
    obj_path = so_path.with_name(f"{stem}.obj")
    exp_path = so_path.with_name(f"{stem}.exp")
    lib_out = so_path.with_name(f"{stem}.lib")

    cl_flags = [
        "/nologo",
        "/O2",
        "/Oi",
        "/fp:precise",
        "/std:c11",
        "/utf-8",
        "/LD",
        f"/I{inc}",
        f"/I{np_inc}",
        f"/I{_DIR}",
    ]
    if _win_has_avx2():
        cl_flags.append("/arch:AVX2")
    cl_args = [
        *cl_flags,
        str(_SOURCE),
        f"/Fo{obj_path}",
        f"/Fe{tmp_path}",
        "/link",
        f"/LIBPATH:{libs_dir}",
        lib_name,
        f"/IMPLIB:{lib_out}",
    ]

    cmd_script: Path | None = None
    if cc.startswith("vcvars:"):
        bat = cc[len("vcvars:"):]
        cmd_script = so_path.with_name(f"{stem}.cmd")
        quoted = subprocess.list2cmdline(["cl", *cl_args])
        cmd_script.write_text(
            f'@echo off\r\ncall "{bat}" >nul\r\nif errorlevel 1 exit /b %errorlevel%\r\n{quoted}\r\n',
            encoding="utf-8",
        )
        cmd = ["cmd.exe", "/d", "/c", str(cmd_script)]
    else:
        cmd = [cc, *cl_args]

    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=_COMPILE_TIMEOUT)
    except subprocess.TimeoutExpired:
        for p in (tmp_path, obj_path, exp_path, lib_out, cmd_script):
            if p is not None:
                _unlink_quiet(p)
        _set_error(f"compile timed out after {_COMPILE_TIMEOUT}s")
        return False
    except (OSError, subprocess.SubprocessError) as exc:
        for p in (tmp_path, obj_path, exp_path, lib_out, cmd_script):
            if p is not None:
                _unlink_quiet(p)
        _set_error(f"compile launch failed: {exc}")
        return False

    for p in (obj_path, exp_path, lib_out, cmd_script):
        if p is not None:
            _unlink_quiet(p)

    if res.returncode != 0 or not tmp_path.is_file():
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


def _compile(so_path: Path, cc: str, np_inc: str) -> bool:
    inc = sysconfig.get_path("include")
    if not inc:
        _set_error("python include directory not found")
        return False

    if sys.platform == "win32" and (cc.startswith("vcvars:") or Path(cc).stem.lower() == "cl"):
        return _compile_msvc(so_path, cc, inc, np_inc)

    tmp_path = so_path.with_name(f"{so_path.name}.{os.getpid()}.tmp")
    cmd = [
        cc,
        "-O3",
        "-fno-math-errno",
        "-fno-trapping-math",
        "-shared",
        f"-I{inc}",
        f"-I{np_inc}",
    ]
    if sys.platform == "darwin":
        cmd += ["-fPIC", "-mcpu=native", "-undefined", "dynamic_lookup"]
    elif sys.platform == "win32":
        py_lib = _python_win_lib()
        if py_lib is None:
            _set_error("python import library (.lib) not found for Windows build")
            return False
        libs_dir, lib_name = py_lib
        if sys.maxsize > 2**32:
            cmd.append("-DMS_WIN64")
        cmd += ["-march=native", str(_SOURCE), "-o", str(tmp_path), f"-L{libs_dir}", f"-l{Path(lib_name).stem}", "-lm"]
    else:
        cmd += ["-fPIC", "-march=native", "-pthread", "-lm"]

    if sys.platform != "win32":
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
