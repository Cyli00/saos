from __future__ import annotations

import hashlib
import importlib.util
import os
import shutil
import subprocess
import sys
import sysconfig
from pathlib import Path

_DIR = Path(__file__).resolve().parent
_SOURCE = _DIR / "_native.c"
_MOD = None
_TRIED = False


def _compile(so_path: Path) -> bool:
    import numpy

    cc = shutil.which("clang") or shutil.which("cc") or shutil.which("gcc")
    if not cc:
        return False
    inc = sysconfig.get_path("include")
    np_inc = numpy.get_include()
    tmp_path = so_path.with_suffix(so_path.suffix + f".{os.getpid()}.tmp")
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
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        if res.returncode != 0:
            tmp_path.unlink(missing_ok=True)
            return False
        os.replace(tmp_path, so_path)
        return True
    except OSError:
        tmp_path.unlink(missing_ok=True)
        return False


def load():
    global _MOD, _TRIED
    if _TRIED:
        return _MOD
    _TRIED = True
    if os.environ.get("RTC_DISABLE_NATIVE") == "1" or not _SOURCE.is_file():
        return None
    h = hashlib.sha256()
    for name in ("_native.c", "_fast_opt.inc", "_fast_mc.inc"):
        p = _DIR / name
        if p.is_file():
            h.update(p.read_bytes())
    digest = h.hexdigest()[:12]
    suffix = sysconfig.get_config_var("EXT_SUFFIX") or ".so"
    so_path = _DIR / f"_native_{digest}{suffix}"
    if not so_path.is_file():
        for old in _DIR.glob(f"_native_*{suffix}"):
            old.unlink(missing_ok=True)
        if not _compile(so_path):
            return None
    spec = importlib.util.spec_from_file_location("rtc._native", so_path)
    if spec is None or spec.loader is None:
        return None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    _MOD = mod
    return _MOD
