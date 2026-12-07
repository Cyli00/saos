from __future__ import annotations

import importlib.util
import subprocess
from pathlib import Path
from types import SimpleNamespace

from rtc import native


def _reset(monkeypatch):
    monkeypatch.setattr(native, "_MOD", None)
    monkeypatch.setattr(native, "_TRIED", False)
    monkeypatch.setattr(native, "_LAST_ERROR", None)
    monkeypatch.delenv("RTC_DISABLE_NATIVE", raising=False)


def test_compile_timeout_falls_back_and_records_reason(monkeypatch, tmp_path):
    _reset(monkeypatch)
    monkeypatch.setenv("RTC_NATIVE_CACHE_DIR", str(tmp_path))
    monkeypatch.setattr(native, "_find_compiler", lambda: "/usr/bin/cc")

    def boom(*args, **kwargs):
        raise subprocess.TimeoutExpired(cmd=args[0], timeout=60)

    monkeypatch.setattr(native.subprocess, "run", boom)

    assert native.load() is None
    err = native.last_error()
    assert err is not None and "timed out" in err
    assert list(tmp_path.glob("*.tmp")) == []


def test_compile_nonzero_records_stderr(monkeypatch, tmp_path):
    _reset(monkeypatch)
    monkeypatch.setenv("RTC_NATIVE_CACHE_DIR", str(tmp_path))
    monkeypatch.setattr(native, "_find_compiler", lambda: "/usr/bin/cc")
    monkeypatch.setattr(
        native.subprocess,
        "run",
        lambda *a, **kw: SimpleNamespace(returncode=1, stdout="", stderr="fatal error: bad flag"),
    )

    assert native.load() is None
    err = native.last_error()
    assert err is not None and "rc=1" in err and "bad flag" in err


def test_load_importerror_falls_back_and_records_reason(monkeypatch, tmp_path):
    _reset(monkeypatch)
    monkeypatch.setenv("RTC_NATIVE_CACHE_DIR", str(tmp_path))
    monkeypatch.setattr(native, "_find_compiler", lambda: "/usr/bin/cc")

    def fake_compile(so_path: Path, cc: str, np_inc: str) -> bool:
        so_path.write_bytes(b"not a real binary")
        return True

    class BadLoader:
        def create_module(self, spec):
            return None

        def exec_module(self, module):
            raise ImportError("incompatible architecture")

    monkeypatch.setattr(native, "_compile", fake_compile)
    monkeypatch.setattr(
        importlib.util,
        "spec_from_file_location",
        lambda name, loc: importlib.util.spec_from_loader(name, BadLoader()),
    )

    assert native.load() is None
    err = native.last_error()
    assert err is not None and "ImportError" in err and "incompatible architecture" in err


def test_corrupt_cached_binary_triggers_recompile(monkeypatch, tmp_path):
    _reset(monkeypatch)
    monkeypatch.setenv("RTC_NATIVE_CACHE_DIR", str(tmp_path))
    monkeypatch.setattr(native, "_find_compiler", lambda: "/usr/bin/cc")

    compile_calls = []

    def fake_compile(so_path: Path, cc: str, np_inc: str) -> bool:
        compile_calls.append(so_path)
        so_path.write_bytes(b"good")
        return True

    attempts = {"n": 0}

    class FlakyLoader:
        def create_module(self, spec):
            return None

        def exec_module(self, module):
            attempts["n"] += 1
            if attempts["n"] == 1:
                raise OSError("truncated shared object")
            module.ok = True

    monkeypatch.setattr(native, "_compile", fake_compile)
    monkeypatch.setattr(
        importlib.util,
        "spec_from_file_location",
        lambda name, loc: importlib.util.spec_from_loader(name, FlakyLoader()),
    )

    import numpy
    suffix = native.sysconfig.get_config_var("EXT_SUFFIX") or ".so"
    host = native._host_tag()
    digest = native._cache_digest("/usr/bin/cc", numpy.get_include(), suffix)
    cached = tmp_path / f"_native_{host}_{digest}{suffix}"
    cached.write_bytes(b"corrupt")

    mod = native.load()
    assert mod is not None and getattr(mod, "ok", False) is True
    assert native.last_error() is None
    assert len(compile_calls) == 1
    assert attempts["n"] == 2


def test_cache_key_changes_with_machine_and_lives_outside_package(monkeypatch, tmp_path):
    monkeypatch.setattr(native.platform, "machine", lambda: "arm64")
    monkeypatch.setattr(native.platform, "node", lambda: "host-a")
    d1 = native._cache_digest("/usr/bin/cc", "/inc", ".so")

    monkeypatch.setattr(native.platform, "machine", lambda: "x86_64")
    d2 = native._cache_digest("/usr/bin/cc", "/inc", ".so")

    monkeypatch.setattr(native.platform, "machine", lambda: "arm64")
    monkeypatch.setattr(native.platform, "node", lambda: "host-b")
    d3 = native._cache_digest("/usr/bin/cc", "/inc", ".so")

    assert d1 != d2
    assert d1 != d3

    monkeypatch.setenv("RTC_NATIVE_CACHE_DIR", str(tmp_path))
    cache = native._cache_dir()
    assert cache == tmp_path
    assert cache != native._DIR
