from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np
import pytest

from saos import ledger, model_gate
from saos.backend import rtc_merit
from saos.backend.rtc import RtcBackend
from saos.protocol import ErrorCode, SaosError

CASES = Path(__file__).parent / "fixtures" / "cases"
RTC_FIXTURES = Path(__file__).parent / "fixtures" / "rtc"
WIZARD = {"rings": 3, "arms": 6, "glass": [1.0, 10.0, 1.0], "air": [0.5, 50.0, 0.5]}


def _glasscat_ready() -> bool:
    from rtc.material import catalog_dir

    return any(p.stem.upper() == "SCHOTT" for p in catalog_dir().glob("*.[Aa][Gg][Ff]"))


needs_glass = pytest.mark.skipif(not _glasscat_ready(), reason="需要本机 Documents/Zemax/Glasscat/SCHOTT.AGF")


def _loaded(path: Path = CASES / "sequential.zmx") -> RtcBackend:
    backend = RtcBackend(None, standalone=True)
    backend.load(path)
    return backend


def _designed() -> RtcBackend:
    backend = _loaded()
    for surface in (1, 2, 3):
        backend.vary(surface, "radius", True)
    backend.merit_wizard(WIZARD)
    return backend


@needs_glass
def test_boundary_rows_read_their_target_when_met_and_count_nothing():
    backend = _loaded()
    backend.merit_add([{"type": "CTGT", "int1": 1, "target": 3.0, "weight": 1.0},
                       {"type": "CTGT", "int1": 1, "target": 5.0, "weight": 1.0}])
    rows = {r["row"]: r for r in backend.merit_rows()}
    met, broken = rows[2], rows[3]
    assert met["value"] == 3.0 and met["contribution"] == 0.0
    assert broken["value"] == pytest.approx(4.0) and broken["contribution"] == pytest.approx(100.0)
    assert backend.merit_value() == pytest.approx(math.sqrt(0.5))


@needs_glass
def test_local_optimisation_lowers_the_merit_and_meets_every_boundary_exactly():
    backend = _designed()
    backend.vary(1, "thickness", True)
    backend.merit_add([{"type": "CTGT", "int1": 1, "target": 5.0, "weight": 1.0}])
    result = backend.optimize("auto", max_seconds=60)
    assert result["final_merit"] < 0.1 * result["initial_merit"]
    assert result["constraints"] > 0 and result["violation"]["after"] <= 1e-6
    assert backend.get_param("1.thickness") >= 5.0 * (1 - 1e-9)
    assert result["algorithm"] == "dls" and result["backend"] == "rtc"


@needs_glass
def test_dls_restores_violated_constraints_in_damped_steps_when_the_full_step_fails(monkeypatch):
    from saos.backend import rtc_optim

    backend = _designed()
    backend.vary(1, "thickness", True)
    backend.merit_add([{"type": "CTGT", "int1": 1, "target": 6.0, "weight": 1.0}])
    problem = backend._problem()
    t_idx = problem.keys.index("1.thickness")
    raw_measure = problem.measure
    accepted_t = [float(problem.values()[t_idx])]

    def bounded_measure(x):
        if abs(float(x[t_idx]) - accepted_t[0]) > 0.8:
            return None
        return raw_measure(x)

    monkeypatch.setattr(problem, "measure", bounded_measure)
    run = rtc_optim.local(problem, iterations=30, on_progress=lambda _d: accepted_t.__setitem__(0, float(problem.values()[t_idx])))
    assert run["initial"].violation > 0.3
    assert run["final"].feasible and run["final"].violation <= 1e-9
    assert float(problem.values()[t_idx]) >= 6.0 * (1 - 1e-9)


@needs_glass
def test_dls_still_lowers_the_merit_when_a_violated_constraint_cannot_move():
    from saos.backend import rtc_optim

    backend = _loaded()
    for surface in (1, 2, 3):
        backend.vary(surface, "radius", True)
    backend.merit_wizard({**WIZARD, "air": [0.5, 500.0, 0.5]})
    backend.merit_add([{"type": "CTGT", "int1": 2, "target": 1e3, "weight": 1.0}])
    problem = backend._problem()
    start = problem.measure(problem.values())
    assert [label for label, g in zip(start.labels, start.g) if g < 0] == ["row 1 CTGT surface 2"]
    run = rtc_optim.local(problem, iterations=10)
    assert run["iterations"] > 1 and run["final"].phi < 0.5 * run["initial"].phi
    assert run["final"].violation == pytest.approx(run["initial"].violation)


@needs_glass
def test_stop_semi_optimisation_reaches_recorded_epdi_and_wfno():
    from case_variants import truth

    backend = _loaded(CASES / "iris.zmx")
    expected = truth("iris_semi_2")["operands"]
    backend.vary(6, "semi_diameter", True)
    backend.merit_add([{"type": "EPDI", "target": expected["EPDI"], "weight": 1.0}])
    result = backend.optimize("auto", max_seconds=30)
    assert result["final_merit"] < result["initial_merit"]
    assert backend.get_param("6.semi_diameter") == pytest.approx(2.0, abs=1e-6)
    assert backend.operand("EPDI", 0, 0, []) == pytest.approx(expected["EPDI"], abs=1e-6)
    assert backend.operand("WFNO", 0, 0, []) == pytest.approx(expected["WFNO"], rel=1e-6)


@needs_glass
def test_merit_rows_rtc_cannot_compute_are_refused_as_a_batch():
    backend = _designed()
    before = len(backend.merit)
    with pytest.raises(SaosError) as err:
        backend.merit_add([{"type": "CTGT", "int1": 1, "target": 3.0}, {"type": "UNKN", "int1": 1, "target": 1.0}])
    assert err.value.code == ErrorCode.BACKEND_UNSUPPORTED and "UNKN" in err.value.message
    assert len(backend.merit) == before


@needs_glass
def test_wizard_rows_sample_the_pupil_by_gaussian_quadrature():
    backend = _loaded()
    rows = rtc_merit.wizard_rows(backend.lens, {"rings": 4, "arms": 8})
    first = [r for r in rows if r.type == "OPDX" and r.int2 == 1 and r.data[1] > 0][:16]
    radii = sorted({round(math.hypot(r.data[2], r.data[3]), 12) for r in first})
    import numpy as np

    nodes, _ = np.polynomial.legendre.leggauss(4)
    assert radii == pytest.approx(sorted(np.sqrt((1 + nodes) / 2)))
    angles = sorted({round(math.degrees(math.atan2(r.data[3], r.data[2])), 9) for r in first})
    assert angles == pytest.approx([-67.5, -22.5, 22.5, 67.5])


@needs_glass
def test_saved_lens_keeps_merit_rows_variables_and_carried_lines(tmp_path):
    from rtc.textio import decode_text

    backend = _designed()
    backend.optimize("5", max_seconds=30)
    target = tmp_path / "work.zmx"
    backend.save_as(target)
    text = decode_text(target.read_bytes())
    source = decode_text((CASES / "sequential.zmx").read_bytes())
    for line in source.splitlines():
        if line.startswith(("POLS", "GSTD", "COFN")):
            assert line.strip() in text
    again = _loaded(target)
    assert again.variables() == backend.variables()
    assert [(r.type, r.params, r.target, r.weight) for r in again.merit] == [(r.type, r.params, r.target, r.weight) for r in backend.merit]
    assert again.merit_value() == pytest.approx(backend.merit_value(), rel=1e-12)


@needs_glass
def test_unknown_surface_lines_are_refused(tmp_path):
    from rtc.textio import decode_text

    import re

    text = re.sub(r"SURF 2(\r?\n)", r"SURF 2\1  PZUP 1 1 0\1", decode_text((CASES / "sequential.zmx").read_bytes()), count=1)
    assert "PZUP" in text
    path = tmp_path / "pickup.zmx"
    path.write_bytes(b"\xff\xfe" + text.encode("utf-16-le"))
    with pytest.raises(SaosError) as err:
        _loaded(path)
    assert err.value.code == ErrorCode.BACKEND_UNSUPPORTED and "PZUP" in err.value.message


@needs_glass
def test_hammer_keeps_the_start_or_finds_a_feasible_better_lens(tmp_path):
    backend = _designed()
    backend.save_as(tmp_path / "work.zmx")
    backend.optimize("auto", max_seconds=30)
    start = backend.merit_value()
    backend.vary(1, "material", True, "substitute", "")
    progress_events = []
    result = backend.optimize_search("hammer", max_seconds=3, on_progress=progress_events.append)
    assert result["final_merit"] <= start * (1 + 1e-12)
    assert result["stopped_by"] == "timeout" and result["systems"] >= 1
    assert result["checkpoints"][0]["systems"] == 1 and result["best_at_s"] is not None
    assert "best_at_s" in progress_events[-1]
    assert (tmp_path / "work_0000_HAMMER.zmx").is_file() == result["solver_succeeded"]


@needs_glass
def test_hammer_tries_candidates_in_a_process_pool_and_leaves_no_worker_behind():
    import multiprocessing

    from saos.backend import rtc_optim

    backend = _designed()
    problem = backend._problem()
    out = rtc_optim.search(problem, "hammer", max_seconds=8, substitutes={}, seed=1, local_iterations=5, workers=2)
    assert out["workers"] == 2 and out["systems"] > 2 and out["stopped_by"] == "timeout"
    assert out["best"].merit <= out["initial_merit"] and backend.merit_value() == pytest.approx(out["best"].merit)
    assert multiprocessing.active_children() == []


@needs_glass
def test_search_stops_early_when_checkpoint_gain_is_below_rel():
    from saos.backend import rtc_optim

    backend = _designed()
    backend.optimize("auto", max_seconds=30)
    problem = backend._problem()
    out = rtc_optim.search(problem, "hammer", max_seconds=30, substitutes={}, rel=0.5, checkpoint_s=0.0, local_iterations=3)
    assert out["stopped_by"] == "stalled" and out["systems"] == 2 and len(out["checkpoints"]) == 2


@needs_glass
def test_description_fingerprint_includes_the_native_system_settings():
    recorded = json.loads((RTC_FIXTURES / "doublet.json").read_text(encoding="utf-8"))
    desc = _loaded(RTC_FIXTURES / "doublet.zmx").describe_model(None)
    approved = model_gate.fingerprint(recorded["model"])
    assert model_gate.fingerprint_changes(approved, model_gate.fingerprint(desc), desc) == []
    assert desc["unread"] == []
    for key in ("apodization", "polarization", "coating_file"):
        assert desc[key] == recorded["model"][key]


@needs_glass
def test_fft_mtf_is_one_at_zero_frequency_and_falls_to_zero_at_cutoff():
    backend = _designed()
    backend.optimize("auto", max_seconds=30)
    out = backend.analysis("FftMtf", {"ShowDiffractionLimit": True, "SampleSize": "S_32x32"}, Path("unused.txt"))
    assert out["status"] == "ok" and out["series"][0]["description"] == "Diff. Limit"
    assert len(out["series"]) == 1 + len(backend.lens.fields)
    for series in out["series"]:
        for curve in series["y"].values():
            assert curve[0] == pytest.approx(1.0, abs=1e-9)
            assert curve[-1] == pytest.approx(0.0, abs=1e-2)


def _round(n: int, **extra) -> dict:
    return {"round": n, "tier": "local", "tiers": ["local"], "shortfall": 1.0, "achieved": False, "values": {"a": 1.0},
            "hard_failing": [], "measurement_errors": [], "model_glass": [], "evaluation": f"evaluations/{n:03d}/result.json",
            "demand_sha": "d", "method_sha": "m", "backend": "rtc", **extra}


def test_a_confirmation_replaces_the_numbers_of_the_round_it_confirms():
    rows = [_round(0, tier="baseline", tiers=["baseline"]), _round(1, achieved=True, shortfall=0.0),
            {**_round(2, achieved=False, shortfall=0.4, values={"a": 1.2}), "tier": ledger.CONFIRM, "tiers": [ledger.CONFIRM],
             "confirm_of": 1, "agrees": False, "backend": "zos"}]
    rounds = ledger.effective(rows)
    assert [r["round"] for r in rounds] == [0, 1]
    confirmed = rounds[1]
    assert confirmed["confirmed_by"] == 2 and confirmed["agrees"] is False and confirmed["measured_on"] == "zos"
    assert confirmed["shortfall"] == 0.4 and confirmed["achieved"] is False and confirmed["values"] == {"a": 1.2}
    assert confirmed["rtc"]["shortfall"] == 0.0 and confirmed["rtc"]["achieved"] is True
    assert ledger.confirmed(confirmed) and not ledger.confirmed(rounds[0])


def test_a_confirmation_under_other_checks_is_ignored():
    rows = [_round(0), {**_round(1, shortfall=9.0), "tier": ledger.CONFIRM, "confirm_of": 0, "method_sha": "other"}]
    rounds = ledger.effective(rows)
    assert rounds[0]["shortfall"] == 1.0 and "confirmed_by" not in rounds[0]


def test_the_delivered_round_is_the_achieved_one_with_the_smallest_shortfall():
    window = [_round(0, shortfall=3.0), _round(1, achieved=True, shortfall=0.5), _round(2, achieved=True, shortfall=0.5),
              _round(3, shortfall=0.1, model_glass=[2])]
    assert ledger.deliver_round(window)["round"] == 2
    assert ledger.deliver_round([_round(0, shortfall=math.inf)])["round"] == 0


@needs_glass
@pytest.mark.parametrize("op, expected", [("SUMM", 3.0), ("DIFF", 3.0), ("PROD", 0.0), ("DIVI", 1e13)])
def test_arithmetic_with_a_zero_second_operand(op, expected):
    backend = _loaded()
    backend.merit_clear()
    backend.merit_append([{"type": "CONS", "target": 3.0}, {"type": "CONS", "target": 0.0}, {"type": op, "params": [1, 2]}])
    row = backend.merit_rows()[2]
    assert row["value"] == expected
    assert "error" not in row


@needs_glass
@pytest.mark.parametrize("column", [0, 6, 7])
@pytest.mark.parametrize("value", [math.nan, math.inf, -math.inf])
def test_nonfinite_merit_input_is_rejected_without_replacing_the_lens(tmp_path, column, value):
    from rtc.textio import decode_text

    backend = _loaded()
    original = backend.lens
    numbers = [0.0] * 10
    numbers[column] = value
    text = decode_text((CASES / "sequential.zmx").read_bytes())
    path = tmp_path / "invalid.zmx"
    path.write_bytes(b"\xff\xfe" + (text + "\nCONS " + " ".join(map(str, numbers)) + "\n").encode("utf-16-le"))
    with pytest.raises(SaosError, match=f"column {column + 1}") as error:
        backend.load(path)
    assert error.value.code == ErrorCode.BAD_ARGS
    assert backend.lens is original


@needs_glass
def test_continuously_varied_model_glass_does_not_grow_the_shared_cache():
    from rtc.material import Model

    backend = _loaded()
    size = len(backend._media)
    for i in range(100):
        backend.set_param("1.material", {"nd": 1.5 + i * 1e-5, "vd": 60.0})
        backend.optical_system(2)
    assert len(backend._media) == size
    assert all(not isinstance(key[0], Model) for key in backend._media)
    assert backend.operand("INDX", 1, 2, []) > 1.5


@needs_glass
def test_batched_ray_operands_match_individual_operands(monkeypatch):
    from rtc import trace as trace_module
    from saos.ctx.rows import compile_rows

    backend = _loaded()
    specs = [{"type": op, "int1": surface, "int2": 2, "data": [0, 0.6, 0, py], "weight": 1}
             for surface in (1, 3, 4) for py in (-0.5, 0.0, 0.5) for op in ("REAX", "REAY", "REAC", "RAID")]
    expected = [backend.operand(s["type"], s["int1"], s["int2"], s["data"]) for s in specs]
    rows = rtc_merit.from_specs(compile_rows(specs, 1))
    evaluator = rtc_merit.Evaluator(backend, rows)
    calls = []
    trace = trace_module.trace

    def counted(*args, **kwargs):
        calls.append(1)
        return trace(*args, **kwargs)

    monkeypatch.setattr(trace_module, "trace", counted)
    for _ in range(2):
        result = evaluator.evaluate()
        assert not result.failed
        assert result.values == pytest.approx(expected, abs=1e-12)
    assert len(calls) == 2


@needs_glass
def test_wavefront_evaluation_uses_one_trace_per_wavelength(monkeypatch):
    from rtc import trace as trace_module
    from rtc.psf import opd_from_trace, reference_sphere

    backend = _loaded()
    rows = rtc_merit.wizard_rows(backend.lens, {"rings": 3, "arms": 6, "reference": "Unreferenced"})
    evaluator = rtc_merit.Evaluator(backend, rows)
    trace = trace_module.trace
    primary = backend.optical_system(backend.lens.primary_wave)
    expected = []
    for row in rows:
        if row.type == "OPDC":
            hx, hy, px, py = row.data[:4]
            system = backend.optical_system(row.int2)
            sphere = reference_sphere(primary, trace(primary, [0.0], [0.0], hx, hy))
            opd, ok = opd_from_trace(system, trace(system, [0.0, px], [0.0, py], hx, hy), hx=hx, hy=hy, reference=sphere)
            assert ok[1]
            expected.append(opd[1] / (system.wavelength * 1e-3))
    calls = []

    def counted(*args, **kwargs):
        calls.append(1)
        return trace(*args, **kwargs)

    monkeypatch.setattr(trace_module, "trace", counted)
    result = evaluator.evaluate()
    assert [v for row, v in zip(rows, result.values) if row.type == "OPDC"] == pytest.approx(expected, abs=1e-9)
    assert len(calls) == len(backend.lens.active_wavelengths)


@needs_glass
@pytest.mark.parametrize("stop", ["cancel", "timeout", "error"])
@pytest.mark.parametrize("jacobian", ["hybrid", "difference"])
def test_optimisation_restores_the_accepted_point_when_an_evaluation_is_interrupted(monkeypatch, stop, jacobian):
    import time
    import numpy as np
    from saos.backend import rtc_optim

    backend = _designed()
    problem = backend._problem()
    problem.jacobian_method = jacobian
    initial = problem.values()
    evaluate = problem.evaluator.evaluate
    measurements = []
    clock = [0.0]
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])

    def interrupted():
        measurements.append(problem.values())
        result = evaluate()
        if len(measurements) == 2:
            clock[0] = 2.0
            if stop == "error":
                raise RuntimeError("求值中断")
        return result

    monkeypatch.setattr(problem.evaluator, "evaluate", interrupted)
    if stop == "error":
        with pytest.raises(RuntimeError, match="求值中断"):
            rtc_optim.local(problem, iterations=5)
    else:
        result = rtc_optim.local(problem, iterations=5, deadline=1.0 if stop == "timeout" else None,
                                 should_cancel=lambda: stop == "cancel" and len(measurements) >= 2)
        assert result["stopped_by"] == stop
    assert len(measurements) == 2
    np.testing.assert_array_equal(problem.values(), initial)


@pytest.mark.parametrize("achieved", [False, True])
def test_disagreed_confirmation_returns_to_design_even_at_the_round_limit(achieved):
    rows = [_round(0), _round(1, achieved=not achieved),
            {**_round(2, achieved=achieved), "tier": ledger.CONFIRM, "confirm_of": 0, "agrees": False, "backend": "zos"}]
    stop = {"rel": 0.01, "max_rounds": 1, "tiers": ["local"]}
    rounds = ledger.effective(rows)
    assert ledger.confirmation_failure(rounds)["round"] == 0
    decision = ledger.decide(rounds, stop)
    assert decision["status"] == "continue" and decision["confirm_failed"] == 0
    assert ledger.confirmation_failure(rounds + [_round(3)]) is None


@needs_glass
def test_medium_indices_follow_indx_at_the_lens_wavelengths():
    backend = _loaded()
    waves = [w["um"] for w in backend.system_info()["wavelengths"]]
    for surface in (1, 2):
        indx = [backend.operand("INDX", surface, k, []) for k in range(1, len(waves) + 1)]
        assert backend.medium_indices(surface, waves) == pytest.approx(indx, abs=1e-12)


@needs_glass
def test_glass_coordinates_of_the_current_material_need_no_opticstudio_on_rtc():
    from types import SimpleNamespace

    from saos.ctx.experts import GlassExpert
    from saos.scripting import ScriptContext

    backend = _loaded()
    expert = GlassExpert(ScriptContext(SimpleNamespace(backend=backend), None, {}), [1], catalogs=["SCHOTT"])
    expert._spectral(backend.system_info())
    long, reference, short = backend.medium_indices(1, list(expert.spectral_waves))
    n, v, _ = expert._coordinates(1)
    assert n == pytest.approx(reference) and v == pytest.approx((reference - 1) / (short - long))


@needs_glass
def test_merit_jacobian_predicts_the_residual_change_and_leaves_the_lens_alone():
    from saos.backend import rtc_optim

    backend = _designed()
    before = {key: backend.get_param(key) for key in backend.variables()}
    dirty = backend.needs_save()
    jac = backend.merit_jacobian()
    assert jac["variables"] == list(before) and {key: backend.get_param(key) for key in before} == before
    assert backend.needs_save() == dirty
    J = np.asarray(jac["jacobian"])
    assert J.shape == (len(jac["rows"]), len(before)) == (len(jac["residuals"]), 3)
    rows = {row["row"]: row for row in backend.merit_rows()}
    assert all(rows[n]["weight"] > 0 and rows[n]["type"] not in rtc_merit.BOUNDARY for n in jac["rows"])
    G = np.asarray(jac["constraints"]["jacobian"])
    assert G.shape == (len(jac["constraints"]["labels"]), 3) and len(jac["constraints"]["values"]) == G.shape[0]

    problem = rtc_optim.Problem(backend, backend.merit, list(before))
    x = problem.values()
    d = 20.0 * np.asarray(jac["steps"]) * np.array([1.0, -0.7, 0.4])
    moved = problem.measure(x + d)
    problem.apply(x)
    actual = moved.r - np.asarray(jac["residuals"])
    assert np.linalg.norm(actual) > 0
    assert np.linalg.norm(actual - J @ d) <= 5e-3 * np.linalg.norm(actual)
    singular = np.linalg.svd(J / np.linalg.norm(J, axis=0), compute_uv=False)
    assert singular[-1] > 1e-6 * singular[0]


def _model_glass_doublet() -> RtcBackend:
    from saos import prescription

    raw = json.loads((CASES / "sequential.json").read_text(encoding="utf-8"))
    raw.pop("catalogs")
    raw["surfaces"][0]["material"] = {"model": {"nd": 1.5168, "vd": 64.17}}
    raw["surfaces"][1]["material"] = {"model": {"nd": 1.67271, "vd": 32.25}}
    backend = RtcBackend(None, standalone=True)
    backend.build(prescription.normalize(raw))
    for surface in (1, 2, 3):
        backend.vary(surface, "radius", True)
    backend.merit_wizard(WIZARD)
    return backend


@pytest.mark.parametrize("method, extra", [("difference", []), ("hybrid", [{"type": "RWCE", "int1": 2, "target": 0.0, "weight": 1.0}])])
def test_merit_jacobian_differences_agree_with_the_analytic_columns(method, extra):
    backend = _model_glass_doublet()
    backend.merit_add(extra)
    jac = backend.merit_jacobian(method=method)
    J = np.asarray(jac["jacobian"])
    assert J.shape == (len(jac["rows"]), 3) and np.isfinite(J).all()
    assert len(jac["variable_effects"]["rows"]) == len(backend.merit)
    assert jac["differenced_rows"]
    if method == "difference":
        analytic = np.asarray(backend.merit_jacobian(method="hybrid")["jacobian"])
        assert np.linalg.norm(J - analytic) <= 1e-3 * np.linalg.norm(analytic)


def test_merit_jacobian_is_refused_where_the_backend_has_none():
    from saos.backend.fake import FakeBackend

    with pytest.raises(SaosError) as err:
        FakeBackend().merit_jacobian()
    assert err.value.code == ErrorCode.BACKEND_UNSUPPORTED


@needs_glass
@pytest.mark.parametrize("settings, operand, shift", [
    ({"reference": "Unreferenced"}, "OPDC", {1: 1.214e-2, 3: 1.155e-2}),
    ({"reference": "Chief Ray", "data": "Spot Radius"}, "TRAR", {1: 1.408e-4, 3: 1.813e-4}),
])
def test_chief_referenced_rows_use_the_primary_wavelength_chief_ray(settings, operand, shift):
    from rtc.psf import opd_rays
    from rtc.trace import trace

    backend = _loaded()
    rows = rtc_merit.wizard_rows(backend.lens, {"rings": 3, "arms": 6, **settings})
    values = rtc_merit.Evaluator(backend, rows).evaluate().values
    worst = {1: 0.0, 2: 0.0, 3: 0.0}
    for row, value in zip(rows, values):
        if row.type != operand:
            continue
        hx, hy, px, py = row.data[:4]
        system = backend.optical_system(row.int2)
        if operand == "OPDC":
            opd, _ = opd_rays(system, [px], [py], hx, hy)
            own = opd[0] / (system.wavelength * 1e-3)
        else:
            block = trace(system, [0.0, px], [0.0, py], hx, hy)
            own = math.hypot(block.x[1, -1] - block.x[0, -1], block.y[1, -1] - block.y[0, -1])
        worst[row.int2] = max(worst[row.int2], abs(value - own))
    assert worst[2] == pytest.approx(0.0, abs=1e-12)
    assert {w: worst[w] for w in shift} == pytest.approx(shift, rel=2e-3)


@needs_glass
@pytest.mark.parametrize("settings, operand, shift", [
    ({"data": "Spot Radius"}, "TRAC", {1: 1.357e-2, 2: 1.447e-2, 3: 1.322e-2}),
    ({"data": "Wavefront"}, "OPDX", {1: 4.499e-1, 2: 4.067e-1, 3: 3.188e-1}),
])
def test_half_pupil_centroid_groups_are_completed_by_mirror_symmetry(settings, operand, shift):
    backend = _loaded()
    rows = rtc_merit.wizard_rows(backend.lens, {"rings": 3, "arms": 6, **settings})
    assert all(row.data[2] >= 0 for row in rows if row.type == operand)
    evaluator = rtc_merit.Evaluator(backend, rows)
    values = evaluator.evaluate().values
    traces = evaluator._traces(evaluator._compile(rows, 0, len(rows)))
    groups: dict[tuple, list[int]] = {}
    for k, row in enumerate(rows):
        if row.type == operand:
            groups.setdefault((row.int2, float(row.data[0]), float(row.data[1])), []).append(k)
    worst = {1: 0.0, 2: 0.0, 3: 0.0}
    for key, members in groups.items():
        entry = traces[key]
        index = [entry["index"][(float(rows[k].data[2]), float(rows[k].data[3]))] for k in members]
        weights = np.array([rows[k].weight for k in members])
        px, py = (np.array([rows[k].data[j] for k in members]) for j in (2, 3))
        if operand == "TRAC":
            x, y = entry["x"][index], entry["y"][index]
            naive = np.hypot(x - np.average(x, weights=weights), y - np.average(y, weights=weights))
            assert key[2] != 0.0 or values[members[0]] == pytest.approx(float(np.hypot(x[0], y[0])), abs=1e-12)
        else:
            opd = entry["opd"][index]
            basis = np.stack([np.ones(len(members)), px, py], axis=1) * np.sqrt(weights)[:, None]
            fit, *_ = np.linalg.lstsq(basis, opd * np.sqrt(weights), rcond=None)
            naive = opd - (fit[0] + fit[1] * px + fit[2] * py)
        for k, value in zip(members, naive):
            worst[key[0]] = max(worst[key[0]], abs(values[k] - value))
    assert worst == pytest.approx(shift, rel=2e-3)


def test_a_refused_batch_keeps_automatic_semi_diameters_and_the_saved_state():
    backend = RtcBackend(CASES / "sequential.zmx", standalone=True)
    before = backend.surfaces()
    assert before[2]["solves"]["semi_diameter"] == "Automatic" and not backend.needs_save()
    with pytest.raises(SaosError) as err:
        backend.apply_values({"1.curvature": 0., "2.curvature": 0., "3.curvature": 0., "2.semi_diameter": 5.})
    assert err.value.code == ErrorCode.VALUE_NOT_APPLIED
    assert backend.surfaces() == before and not backend.needs_save()


def test_a_surface_without_a_radius_refuses_one_and_stays_unchanged():
    backend = RtcBackend(CASES / "folded.zmx", standalone=True)
    before = backend.surfaces()
    fold = next(s["index"] for s in before if s["type"] == "COORDBRK")
    for attempt in (lambda: backend.set_param(f"{fold}.curvature", .01),
                    lambda: backend.apply_values({f"{fold}.radius": 50.}),
                    lambda: backend.vary(fold, "radius", True)):
        with pytest.raises(SaosError) as err:
            attempt()
        assert err.value.code == ErrorCode.BAD_ARGS
    assert backend.surfaces() == before
    backend.set_param(f"{fold}.radius", before[fold]["radius"])
    assert backend.surfaces() == before
