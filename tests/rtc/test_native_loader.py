from __future__ import annotations

import importlib.util
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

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


def test_linux_compile_links_pthread(monkeypatch, tmp_path):
    _reset(monkeypatch)
    captured = {}

    def fake_run(cmd, **kwargs):
        captured["cmd"] = cmd
        return SimpleNamespace(returncode=1, stdout="", stderr="stop")

    monkeypatch.setattr(native.sys, "platform", "linux")
    monkeypatch.setattr(native.subprocess, "run", fake_run)
    assert native._compile(tmp_path / "_native_test.so", "/usr/bin/gcc", "/np/inc") is False
    assert "-pthread" in captured["cmd"]
    assert "-lm" in captured["cmd"]


def test_native_kernel_parallel_trace_matches_numba_fallback():
    import numpy as np
    from rtc import kernel
    from saos.backend.rtc import RtcBackend

    if kernel._NATIVE is None:
        return
    backend = RtcBackend(None, standalone=True)
    backend.load(Path("tests/fixtures/cases/sequential.zmx"))
    packed = backend._system(1).packed()
    rng = np.random.default_rng(7)
    n = 1024
    r = np.sqrt(rng.random(n)) * 8.0
    th = rng.random(n) * 2 * np.pi
    x0 = r * np.cos(th)
    y0 = r * np.sin(th)
    z0 = np.zeros(n)
    d = np.tile(np.array([0.0, 0.05, np.sqrt(1 - 0.05**2)]), (n, 1))
    out_nat, err_nat, vig_nat, _ = kernel.trace(packed, x0, y0, z0, d)
    saved = kernel._NATIVE
    try:
        kernel._NATIVE = None
        out_py, err_py, vig_py, _ = kernel.trace(packed, x0, y0, z0, d)
    finally:
        kernel._NATIVE = saved
    assert np.array_equal(err_nat, err_py)
    assert np.array_equal(vig_nat, vig_py)
    assert np.allclose(out_nat, out_py, rtol=1e-12, atol=1e-12, equal_nan=True)


@pytest.mark.parametrize("out_mode", [1, 2, 3])
def test_native_kernel_posed_out_modes_match_numba_without_overflow(out_mode):
    import numpy as np
    from rtc import kernel
    from saos.backend.rtc import RtcBackend

    if kernel._NATIVE is None:
        return
    backend = RtcBackend(Path("tests/fixtures/cases/folded.zmx"), standalone=True)
    packed = backend._system(1).packed()
    assert packed.poses is not None
    rng = np.random.default_rng(13)
    n = 1024
    r = np.sqrt(rng.random(n)) * 4.0
    th = rng.random(n) * 2 * np.pi
    x0 = r * np.cos(th)
    y0 = r * np.sin(th)
    z0 = np.zeros(n)
    d = np.tile(np.array([0.0, 0.02, np.sqrt(1 - 0.02**2)]), (n, 1))
    out_nat, err_nat, vig_nat, _ = kernel.trace(packed, x0, y0, z0, d, out_mode=out_mode)
    saved = kernel._NATIVE
    try:
        kernel._NATIVE = None
        out_py, err_py, vig_py, _ = kernel.trace(packed, x0, y0, z0, d, out_mode=out_mode)
    finally:
        kernel._NATIVE = saved
    assert out_nat.shape == out_py.shape
    assert np.array_equal(err_nat, err_py)
    assert np.array_equal(vig_nat, vig_py)
    assert np.allclose(out_nat, out_py, rtol=1e-12, atol=1e-12, equal_nan=True)

