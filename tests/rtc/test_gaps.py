import json
from pathlib import Path

import numpy as np
import pytest

from saos.backend.rtc import RtcBackend

DATA = Path(__file__).parents[1] / "fixtures" / "rtc" / "gaps"


@pytest.mark.parametrize("name", ["sequential", "iris", "folded", "reflective"])
def test_ray_emergence_relative_to_local_normal(name):
    backend = RtcBackend(DATA.parents[1] / "cases" / f"{name}.zmx", standalone=True)
    rows = json.loads((DATA / "ray-angles.json").read_bytes())[name]
    backend.merit_clear()
    backend.merit_add([{"type": "RAED", "int1": surface, "int2": wave, "data": xy, "weight": 1.}
                       for surface, wave, xy, _ in rows])
    expected = [r[-1] for r in rows]
    np.testing.assert_allclose([r["value"] for r in backend.merit_rows()], expected, atol=1e-9, rtol=1e-6)
    for surface, wave, xy, angle in rows:
        assert backend.operand("RAED", surface, wave, xy) == pytest.approx(angle, abs=1e-9, rel=1e-6)


@pytest.mark.parametrize("name", ["folded", "sequential_reverse", "sequential_explicit"])
def test_posed_exit_diameter_and_huygens_pixels(name, tmp_path):
    import gzip

    doc = json.loads(gzip.decompress((DATA / "posed-pupils.json.gz").read_bytes()))[name]
    source = (DATA.parent / "geometry" / f"{name}.json" if name == "sequential_explicit"
              else DATA.parent / "wave" / f"{name}-posed.json")
    path = tmp_path / "posed.zmx"
    path.write_text(json.loads(source.read_bytes())["zmx"], encoding="utf-16")
    backend = RtcBackend(path, standalone=True)
    rays = np.array(doc["rays"])
    hits = rays[:, :2] + rays[:, 3:5] * ((doc["EXPP"]-rays[:, 2])/rays[:, 5])[:, None]
    assert 2000*np.linalg.norm(hits[1] - hits[0]) == pytest.approx(doc["EXPD"], abs=1e-10)
    assert backend.operand("EXPD", 0, 0, []) == pytest.approx(doc["EXPD"], rel=1e-6)
    assert "EXPD" not in backend.unreconciled(["EXPD"])
    result = backend.analysis("HuygensPsf", doc["settings"], tmp_path / "psf.txt")
    np.testing.assert_allclose(result["grids"][0]["values"], doc["huygens"], rtol=1e-6, atol=1e-9)


@pytest.mark.parametrize("path", sorted(DATA.glob("sequential-*.gz")) + sorted(DATA.glob("reflective-*.gz")),
                         ids=lambda p: p.name.split(".")[0])
def test_aperture_edges_and_diffraction(path, tmp_path):
    import gzip

    import case_variants
    from saos import prescription
    from saos.backend.rtc_lens import from_prescription

    doc = json.loads(gzip.decompress(path.read_bytes()))
    raw = case_variants.base(doc["case"])
    raw["surfaces"][doc["index"] - 1]["aperture"] = doc["aperture"]
    from_prescription(prescription.normalize(raw))
    path = tmp_path / "aperture.zmx"
    path.write_text(doc["zmx"], encoding="utf-16")
    backend = RtcBackend(path, standalone=True)
    rays = backend.trace_batch(doc["rays"], backend.surface_count() - 1)
    np.testing.assert_array_equal(rays.error, doc["error"])
    if doc["aperture"]["type"] == "spider":
        from rtc_accuracy import assert_reconciled

        ap = doc["aperture"]
        surface = doc["index"]
        hits = backend.trace_batch(doc["rays"], surface)
        for i in np.flatnonzero(rays.vignette != doc["vignette"]):
            assert surface in (rays.vignette[i], doc["vignette"][i])
            distance = _spider_edge_distance(ap, hits.x[i], hits.y[i])
            assert_reconciled("mm", distance, 0.)
    else:
        np.testing.assert_array_equal(rays.vignette, doc["vignette"])
    for name, settings, grids, series in doc["analyses"]:
        result = backend.analysis(name, settings, path.with_suffix(".txt"))
        for actual, expected in zip(result["grids"], grids, strict=True):
            for key in ("nx", "ny", "dx", "dy", "min_x", "min_y", "values"):
                np.testing.assert_allclose(actual[key], expected[key], rtol=1e-6, atol=1e-9)
        for actual, expected in zip(result["series"], series, strict=True):
            np.testing.assert_allclose(actual["x"], expected["x"], rtol=1e-6, atol=1e-9)
            for axis in expected["y"]:
                np.testing.assert_allclose(actual["y"][axis], expected["y"][axis], rtol=1e-6, atol=1e-9)


def test_zero_dimx_uses_the_positive_normalized_y_field(tmp_path):
    from rtc import zmx
    from saos.backend.rtc_lens import write

    for row in json.loads((DATA / "dimx.json").read_bytes()):
        lens = zmx.parse(DATA.parents[1] / "cases" / "sequential.zmx")
        x, y = row["field"]
        lens.fields = [(0., 0., 1.), (x/2, y/2, 1.), (x, y, 1.)]
        lens.field_normalization = "rectangular" if row["normalization"] else "radial"
        path = tmp_path / "dimx.zmx"
        write(lens, path)
        backend = RtcBackend(path, standalone=True)
        for absolute, expected in enumerate(row["expected"]):
            assert backend.operand("DIMX", 0, 2, [absolute]) == pytest.approx(expected, abs=1e-9, rel=1e-6)


def test_replay_tolerance_uses_the_larger_bound():
    from rtc_accuracy import assert_reconciled

    assert_reconciled("mm", [1e-6, 10.000009], [0., 10.])
    with pytest.raises(AssertionError, match="mm"):
        assert_reconciled("mm", 10.0000105, 10.)
    with pytest.raises(AssertionError, match="direction_cosine"):
        assert_reconciled("direction_cosine", 2e-8, 0.)


def _spider_edge_distance(aperture, x, y):
    """点到各臂并集边界的距离：边界是各臂两条长边和中心端边里不落在其他臂上的部分。"""
    p = np.array([x - aperture.get("x_decenter", 0.), y - aperture.get("y_decenter", 0.)])
    half = aperture["width"] / 2
    angles = np.arange(aperture["arms"]) * (2*np.pi / aperture["arms"])
    arms = [(np.array([np.cos(a), np.sin(a)]), np.array([-np.sin(a), np.cos(a)])) for a in angles]
    best = np.inf
    for k, (u, v) in enumerate(arms):
        for start, direction, length in ((half*v, u, np.inf), (-half*v, u, np.inf), (-half*v, v, 2*half)):
            pieces = [(0., length)]
            for j, arm in enumerate(arms):
                lo, hi = (np.inf, -np.inf) if j == k else _arm_cover(start, direction, *arm, half)
                if lo < hi:
                    pieces = [(a, b) for a0, b0 in pieces for a, b in ((a0, min(b0, lo)), (max(a0, hi), b0)) if b > a]
            for a, b in pieces:
                t = np.clip((p - start) @ direction, a, b)
                best = min(best, np.linalg.norm(p - start - t*direction))
    return best


def _arm_cover(start, direction, u, v, half, slack=1e-12):
    """直线 start + t·direction 落在一条臂（含边，放宽 slack）上的 t 区间。"""
    lo, hi = -np.inf, np.inf
    for c0, c1, low, high in ((start @ u, direction @ u, -slack, np.inf), (start @ v, direction @ v, -half - slack, half + slack)):
        if abs(c1) < 1e-15:
            if not low <= c0 <= high:
                return np.inf, -np.inf
            continue
        t1, t2 = (low - c0) / c1, (high - c0) / c1
        lo, hi = max(lo, min(t1, t2)), min(hi, max(t1, t2))
    return lo, hi


def test_spider_arm_counts_at_measured_edges():
    import gzip

    import case_variants
    from gaps_truth import SHAPES, _samples
    from rtc_accuracy import assert_reconciled
    from saos import prescription

    for arms, hits in json.loads(gzip.decompress((DATA / "spider-arms.json.gz").read_bytes())):
        raw = case_variants.base("sequential")
        aperture = dict(SHAPES["spider"], arms=arms, x_decenter=.3125, y_decenter=-.15625)
        raw["surfaces"][0]["aperture"] = aperture
        backend = RtcBackend(None, standalone=True)
        backend.build(prescription.normalize(raw))
        rays = backend.trace_batch(_samples(aperture), 1)
        recorded = np.array(hits)
        np.testing.assert_allclose(np.column_stack((rays.x, rays.y)), recorded[:, :2], rtol=0, atol=1e-12)
        for i in np.flatnonzero(rays.vignette != recorded[:, 2]):
            assert_reconciled("mm", _spider_edge_distance(aperture, *recorded[i, :2]), 0.)
