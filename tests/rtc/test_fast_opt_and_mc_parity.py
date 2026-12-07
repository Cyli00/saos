from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

from rtc import kernel
from rtc.tolerance.criteria import Criterion
from rtc.tolerance.rows import Row
from rtc.tolerance.statistics import _try_native_mc, monte_carlo
from saos import prescription
from saos.backend.rtc import RtcBackend
from saos.backend.rtc_fast_opt import FastOpt
from saos.protocol import SaosError

CASES = Path(__file__).parents[1] / "fixtures" / "cases"
WIZARD = {"rings": 3, "arms": 6, "glass": [1.0, 10.0, 1.0], "air": [0.5, 50.0, 0.5]}


def _glasscat_ready() -> bool:
    from rtc.material import catalog_dir

    return any(p.stem.upper() == "SCHOTT" for p in catalog_dir().glob("*.[Aa][Gg][Ff]"))


needs_glass = pytest.mark.skipif(not _glasscat_ready(), reason="需要本机 Documents/Zemax/Glasscat/SCHOTT.AGF")
needs_native = pytest.mark.skipif(kernel._NATIVE is None, reason="需要原生 C 内核")


def _model_doublet() -> RtcBackend:
    raw = json.loads((CASES / "sequential.json").read_text(encoding="utf-8"))
    raw.pop("catalogs", None)
    raw["surfaces"][0]["material"] = {"model": {"nd": 1.5168, "vd": 64.17}}
    raw["surfaces"][1]["material"] = {"model": {"nd": 1.67271, "vd": 32.25}}
    backend = RtcBackend(None, standalone=True)
    backend.build(prescription.normalize(raw))
    return backend


def _assert_fast_matches_ref(problem, *, perturb: np.ndarray | None = None, atol_val=1e-10, rtol_val=1e-9, atol_jac=1e-7, rtol_jac=1e-6):
    fast = FastOpt.try_compile(problem)
    assert fast is not None, "FastOpt.try_compile 预期成功但返回了 None"
    x0 = problem.values()
    x = x0 if perturb is None else x0 + perturb

    res = fast.measure(x)
    assert res is not None
    r_fast, g_fast, merit_fast = res
    J_fast, G_fast = fast.jacobian(x)

    saved = problem._fast
    try:
        problem._fast = None
        ref = problem.measure(x)
        assert ref is not None
        J_ref, G_ref = problem.jacobian(ref, method="hybrid")
    finally:
        problem._fast = saved
        problem.apply(x0)

    assert fast.labels == ref.labels
    np.testing.assert_allclose(fast.scale, ref.scale, rtol=1e-12, atol=1e-12)
    np.testing.assert_allclose(r_fast, ref.r, rtol=rtol_val, atol=atol_val)
    np.testing.assert_allclose(g_fast, ref.g, rtol=rtol_val, atol=atol_val)
    assert merit_fast == pytest.approx(ref.merit, rel=rtol_val, abs=atol_val)
    np.testing.assert_allclose(J_fast, J_ref, rtol=rtol_jac, atol=atol_jac)
    np.testing.assert_allclose(G_fast, G_ref, rtol=rtol_jac, atol=atol_jac)


@needs_native
@needs_glass
@pytest.mark.parametrize("case", sorted(p.name for p in CASES.glob("*.zmx")))
def test_fast_opt_matches_reference_across_eligible_cases(case):
    backend = RtcBackend(None, standalone=True)
    try:
        backend.load(CASES / case)
    except (SaosError, ValueError, NotImplementedError):
        pytest.skip(f"无法在 rtc 加载 {case}")
    if backend.lens is None or len(backend.lens.surfaces) < 3:
        pytest.skip(f"{case} 面数不足")
    for s in backend.lens.surfaces[1:-1]:
        if s.type.upper() in ("STANDARD", "EVENASPH") and not s.mirror:
            try:
                backend.vary(s.index, "radius", True)
                break
            except (SaosError, ValueError, NotImplementedError):
                pass
    if not backend.variables():
        pytest.skip(f"{case} 无可设曲率变量的面")
    try:
        backend.merit_wizard(WIZARD)
        problem = backend._problem()
    except (SaosError, ValueError, NotImplementedError):
        pytest.skip(f"{case} 无法构建默认评价函数")
    if FastOpt.try_compile(problem) is None:
        pytest.skip(f"{case} 不走 FastOpt")
    _assert_fast_matches_ref(problem)


@needs_native
def test_fast_opt_covers_every_supported_operand_and_boundary():
    backend = _model_doublet()
    lens = backend.lens
    s1 = lens.surfaces[1]
    s1_asph = replace(s1, type="EVENASPH", params={**s1.params, 1: 0.0, 2: 1e-6, 3: -1e-9})
    lens = replace(lens, surfaces=[s1_asph if s.index == 1 else s for s in lens.surfaces])
    backend.lens = lens
    backend._systems.clear()

    backend.vary(1, "radius", True)
    backend.vary(1, "thickness", True)
    backend.vary(1, "conic", True)
    backend.vary(1, "par2", True)
    backend.vary(1, "material", True, mode="model")
    backend.vary(2, "radius", True)
    backend.vary(3, "radius", True)

    rows = [
        {"type": "EFFL", "int1": 0, "int2": 1, "target": 100.0, "weight": 1.0},
        {"type": "ISFN", "int1": 0, "int2": 1, "target": 5.0, "weight": 1.0},
        {"type": "TOTR", "target": 100.0, "weight": 1.0},
        {"type": "TTHI", "int1": 1, "int2": 3, "target": 50.0, "weight": 1.0},
        {"type": "EPDI", "target": 20.0, "weight": 1.0},
        {"type": "ENPP", "target": 0.0, "weight": 1.0},
        {"type": "CTVA", "int1": 1, "target": 4.0, "weight": 1.0},
        {"type": "CVVA", "int1": 1, "target": 0.01, "weight": 1.0},
        {"type": "COVA", "int1": 1, "target": 0.0, "weight": 1.0},
        {"type": "PMVA", "int1": 1, "int2": 2, "target": 0.0, "weight": 1.0},
        {"type": "RWCE", "int1": 2, "int2": 2, "data": [0.0, 0.5], "target": 0.0, "weight": 1.0},
        {"type": "RWCH", "int1": 2, "int2": 0, "data": [0.0, 0.5], "target": 0.0, "weight": 1.0},
        {"type": "TRAC", "int1": 0, "int2": 1, "data": [0.0, 0.5, 0.0, 0.5], "target": 0.0, "weight": 1.0},
        {"type": "TRAC", "int1": 0, "int2": 1, "data": [0.0, 0.5, 0.5, 0.0], "target": 0.0, "weight": 1.0},
        {"type": "TRCX", "int1": 0, "int2": 1, "data": [0.0, 0.5, 0.5, 0.0], "target": 0.0, "weight": 1.0},
        {"type": "TRCY", "int1": 0, "int2": 1, "data": [0.0, 0.5, 0.0, 0.5], "target": 0.0, "weight": 1.0},
        {"type": "TRAR", "int1": 0, "int2": 1, "data": [0.0, 0.5, 0.3, 0.4], "target": 0.0, "weight": 1.0},
        {"type": "TRAX", "int1": 0, "int2": 1, "data": [0.0, 0.5, 0.3, 0.4], "target": 0.0, "weight": 1.0},
        {"type": "TRAY", "int1": 0, "int2": 1, "data": [0.0, 0.5, 0.3, 0.4], "target": 0.0, "weight": 1.0},
        {"type": "TRAD", "int1": 0, "int2": 1, "data": [0.0, 0.5, 0.3, 0.4], "target": 0.0, "weight": 1.0},
        {"type": "TRAE", "int1": 0, "int2": 1, "data": [0.0, 0.5, 0.3, 0.4], "target": 0.0, "weight": 1.0},
        {"type": "ANAC", "int1": 0, "int2": 1, "data": [0.0, 0.5, 0.0, 0.5], "target": 0.0, "weight": 1.0},
        {"type": "ANCX", "int1": 0, "int2": 1, "data": [0.0, 0.5, 0.5, 0.0], "target": 0.0, "weight": 1.0},
        {"type": "ANCY", "int1": 0, "int2": 1, "data": [0.0, 0.5, 0.0, 0.5], "target": 0.0, "weight": 1.0},
        {"type": "ANAR", "int1": 0, "int2": 1, "data": [0.0, 0.5, 0.3, 0.4], "target": 0.0, "weight": 1.0},
        {"type": "ANAX", "int1": 0, "int2": 1, "data": [0.0, 0.5, 0.3, 0.4], "target": 0.0, "weight": 1.0},
        {"type": "ANAY", "int1": 0, "int2": 1, "data": [0.0, 0.5, 0.3, 0.4], "target": 0.0, "weight": 1.0},
        {"type": "OPDC", "int1": 0, "int2": 1, "data": [0.0, 0.5, 0.3, 0.4], "target": 0.0, "weight": 1.0},
        {"type": "OPDM", "int1": 0, "int2": 1, "data": [0.0, 0.5, 0.0, 0.5], "target": 0.0, "weight": 1.0},
        {"type": "OPDM", "int1": 0, "int2": 1, "data": [0.0, 0.5, 0.5, 0.0], "target": 0.0, "weight": 1.0},
        {"type": "OPDX", "int1": 0, "int2": 1, "data": [0.0, 0.5, 0.0, 0.5], "target": 0.0, "weight": 1.0},
        {"type": "OPDX", "int1": 0, "int2": 1, "data": [0.0, 0.5, 0.5, 0.0], "target": 0.0, "weight": 1.0},
        {"type": "CTGT", "int1": 1, "target": 1.0, "weight": 1.0},
        {"type": "CTLT", "int1": 1, "target": 12.0, "weight": 1.0},
        {"type": "MNCT", "int1": 1, "int2": 3, "target": 1.0, "weight": 1.0},
        {"type": "MXCT", "int1": 1, "int2": 3, "target": 20.0, "weight": 1.0},
        {"type": "MNCG", "int1": 1, "int2": 3, "target": 1.0, "weight": 1.0},
        {"type": "MXCG", "int1": 1, "int2": 3, "target": 20.0, "weight": 1.0},
        {"type": "MNCA", "int1": 1, "int2": 3, "target": 0.5, "weight": 1.0},
        {"type": "MXCA", "int1": 1, "int2": 3, "target": 150.0, "weight": 1.0},
        {"type": "MNET", "int1": 1, "int2": 3, "target": 0.5, "weight": 1.0},
        {"type": "MXET", "int1": 1, "int2": 3, "target": 20.0, "weight": 1.0},
        {"type": "MNEG", "int1": 1, "int2": 3, "target": 0.5, "weight": 1.0},
        {"type": "MXEG", "int1": 1, "int2": 3, "target": 20.0, "weight": 1.0},
        {"type": "MNEA", "int1": 1, "int2": 3, "target": 0.5, "weight": 1.0},
        {"type": "MXEA", "int1": 1, "int2": 3, "target": 150.0, "weight": 1.0},
        {"type": "CVGT", "int1": 1, "target": -0.1, "weight": 1.0},
        {"type": "CVLT", "int1": 1, "target": 0.1, "weight": 1.0},
        {"type": "MNCV", "int1": 1, "int2": 3, "target": -0.1, "weight": 1.0},
        {"type": "MXCV", "int1": 1, "int2": 3, "target": 0.1, "weight": 1.0},
        {"type": "COGT", "int1": 1, "target": -2.0, "weight": 1.0},
        {"type": "COLT", "int1": 1, "target": 2.0, "weight": 1.0},
        {"type": "PMGT", "int1": 1, "int2": 2, "target": -1e-4, "weight": 1.0},
        {"type": "PMLT", "int1": 1, "int2": 2, "target": 1e-4, "weight": 1.0},
        {"type": "OPGT", "int1": 1, "target": 50.0, "weight": 1.0},
        {"type": "OPLT", "int1": 1, "target": 150.0, "weight": 1.0},
    ]
    backend.merit_add(rows)
    problem = backend._problem()
    _assert_fast_matches_ref(problem)
    perturb = np.array([2e-4, 0.15, -0.05, 5e-8, 0.005, -0.5, -1e-4, 1e-4])
    _assert_fast_matches_ref(problem, perturb=perturb)


@needs_native
@pytest.mark.parametrize("ap_type,ap_value", [("EPD", 20.0), ("FNO", 5.0), ("FLOA", 10.0)])
def test_fast_opt_matches_reference_across_aperture_types(ap_type, ap_value):
    backend = _model_doublet()
    lens = backend.lens
    if ap_type == "FLOA":
        surfaces = [
            replace(s, semi_diameter=ap_value / 2.0, semi_fixed=True) if s.is_stop else s
            for s in lens.surfaces
        ]
        lens = replace(lens, surfaces=surfaces)
    backend.lens = replace(lens, aperture_type=ap_type, aperture_value=ap_value)
    backend._systems.clear()
    for s in (1, 2, 3):
        backend.vary(s, "radius", True)
    if ap_type == "FLOA":
        backend.vary(1, "semi_diameter", True)
    backend.merit_wizard(WIZARD)
    problem = backend._problem()
    _assert_fast_matches_ref(problem)


@needs_native
def test_fast_opt_matches_reference_with_solves():
    from rtc.solves import Solve

    backend = _model_doublet()
    lens = backend.lens
    surfaces = list(lens.surfaces)
    surfaces[2] = replace(surfaces[2], solves={"radius": Solve("SurfacePickup", reference=1, scale=-1.0, offset=0.0)})
    surfaces[3] = replace(surfaces[3], solves={"thickness": Solve("MarginalRayHeight", value=0.0, zone=0.0)})
    backend.lens = replace(lens, surfaces=surfaces)
    backend._systems.clear()
    backend.vary(1, "radius", True)
    backend.vary(1, "thickness", True)
    backend.vary(3, "radius", True)
    backend.merit_wizard(WIZARD)
    problem = backend._problem()
    _assert_fast_matches_ref(problem, perturb=np.array([1e-4, 0.1, -1e-4]))


@needs_native
def test_fast_opt_rejects_unsupported_rw_and_unfixed_floa():
    backend = _model_doublet()
    backend.vary(1, "radius", True)
    backend.merit_add([{"type": "RWCE", "int1": 2, "int2": 1, "data": [0.0, 0.5], "target": 0.0, "weight": 1.0}])
    assert FastOpt.try_compile(backend._problem()) is None

    b2 = _model_doublet()
    b2.lens = replace(b2.lens, aperture_type="FLOA", aperture_value=10.0)
    b2._systems.clear()
    b2.vary(1, "radius", True)
    b2.merit_wizard(WIZARD)
    assert FastOpt.try_compile(b2._problem()) is None


@needs_native
@pytest.mark.parametrize("criterion_kind", ["wavefront", "spot", "spot_x", "spot_y"])
@pytest.mark.parametrize("compensation", ["none", "paraxial"])
def test_native_mc_matches_python_path_every_sample(criterion_kind, compensation):
    backend = _model_doublet()
    lens = backend.lens
    s1 = replace(lens.surfaces[1], type="EVENASPH", params={**lens.surfaces[1].params, 1: 0.0, 2: 1e-6})
    surfaces = [replace(s1 if s.index == 1 else s, solves={}) for s in lens.surfaces]
    lens = replace(lens, surfaces=surfaces)

    rows = [
        Row(op="TRAD", int1=1, int2=0, minimum=-0.2, maximum=0.2),
        Row(op="TRAD", int1=2, int2=1, minimum=-0.5, maximum=0.5),
        Row(op="TCUR", int1=3, minimum=-2e-4, maximum=2e-4),
        Row(op="TCON", int1=1, minimum=-0.05, maximum=0.05),
        Row(op="TTHI", int1=1, int2=0, minimum=-0.05, maximum=0.05),
        Row(op="TTHI", int1=2, int2=3, minimum=-0.05, maximum=0.05),
        Row(op="TIND", int1=1, minimum=-0.002, maximum=0.002),
        Row(op="TABB", int1=2, minimum=-0.5, maximum=0.5),
        Row(op="TPAR", int1=1, int2=2, minimum=-1e-7, maximum=1e-7),
        Row(op="TSDI", int1=1, minimum=-0.2, maximum=0.2),
    ]
    crit = Criterion(criterion_kind)
    nat = monte_carlo(lens, 30, rows=rows, criterion=crit, compensation=compensation, seed=2026)

    saved = kernel._NATIVE
    try:
        kernel._NATIVE = None
        py = monte_carlo(lens, 30, rows=rows, criterion=crit, compensation=compensation, seed=2026)
    finally:
        kernel._NATIVE = saved

    np.testing.assert_allclose(nat.values, py.values, rtol=1e-9, atol=1e-11, equal_nan=True)
    assert nat.statistics.mean == pytest.approx(py.statistics.mean, rel=1e-9, abs=1e-11)
    assert nat.statistics.sample_sd == pytest.approx(py.statistics.sample_sd, rel=1e-9, abs=1e-11)


@needs_native
def test_native_mc_falls_back_cleanly_for_unsupported_ops():
    backend = _model_doublet()
    lens = replace(backend.lens, surfaces=[replace(s, solves={}) for s in backend.lens.surfaces])
    from rtc.tolerance import engine
    rows = [
        Row(op="TRAD", int1=1, minimum=-0.1, maximum=0.1),
        Row(op="TEDX", int1=1, int2=2, minimum=-0.05, maximum=0.05),
    ]
    entries, _ = engine.plan(lens, rows)
    deviations = np.zeros((4, len(entries)))
    assert _try_native_mc(lens, entries, Criterion("spot"), "paraxial", deviations, 0.0) is None
