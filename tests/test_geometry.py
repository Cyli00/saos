from __future__ import annotations

import math

import pytest

from saos import geometry

IDENTITY = [1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0]


def surface(index, z, radius=math.inf, sd=5.0, material="", rot=IDENTITY, off=None, comment=""):
    def sag(x, y):
        if math.isinf(radius):
            return 0.0
        r2 = x * x + y * y
        return r2 / (radius * (1 + math.sqrt(1 - r2 / radius ** 2)))

    return {"index": index, "type": "Standard", "comment": comment, "material": material, "sd": sd, "rot": rot,
            "off": off or [0.0, 0.0, z], "sags": [sag(x, y) for x, y in geometry.polar_points(sd)]}


def lens(index, z, thickness, r1=20.0, r2=-20.0, sd=5.0):
    return [surface(index, z, r1, sd, "N-BK7"), surface(index + 1, z + thickness, r2, sd)]


def test_separate_lenses_and_a_cemented_doublet_are_clean():
    cemented = [surface(5, 20.0, 30.0, 5, "N-BK7"), surface(6, 24.0, -15.0, 5, "F2"), surface(7, 26.0, -60.0, 5)]
    out = geometry.interference([*lens(1, 0.0, 4.0), *lens(3, 8.0, 4.0), *cemented, surface(8, 40.0)])
    assert out["crossings"] == [] and out["overlaps"] == [] and out["tolerance"] == geometry.TOL


def test_a_biconvex_lens_with_negative_edge_thickness_crosses_itself():
    out = geometry.interference(lens(1, 0.0, 1.0))
    assert [c["surfaces"] for c in out["crossings"]] == [[1, 2]] and out["crossings"][0]["depth"] > 0.1


def test_a_negative_air_gap_that_buries_a_lens_inside_another_is_an_overlap():
    thin = [surface(3, 1.5, 200.0, 2.0, "N-BK7"), surface(4, 2.0, -200.0, 2.0)]
    out = geometry.interference([*lens(1, 0.0, 4.0), *thin])
    assert out["crossings"] == [] and [o["lenses"] for o in out["overlaps"]] == [[[1, 2], [3, 4]]]


def test_a_tilted_wall_through_a_lens_is_a_crossing_and_coordinate_breaks_keep_the_medium():
    c, s = math.cos(math.radians(30)), math.sin(math.radians(30))
    tilted = [1.0, 0.0, 0.0, 0.0, c, -s, 0.0, s, c]
    wall = [surface(3, 2.0, sd=8.0, material="SILICA", rot=tilted, comment="tube inner wall"),
            {"index": 4, "type": "Coordinate Break", "material": "", "sd": 0.0},
            surface(5, 3.0, sd=8.0, rot=tilted, comment="tube outer wall")]
    out = geometry.interference([*lens(1, 0.0, 4.0), *wall])
    pairs = [c["surfaces"] for c in out["crossings"]]
    assert [1, 3] in pairs or [2, 3] in pairs
    assert all(4 not in p for p in pairs) and out["crossings"][0]["comments"][1] in ("tube inner wall", "tube outer wall")
    assert wall[2]["boundary"] and not wall[1]["boundary"]


def test_prism_faces_and_dummy_surfaces_do_not_raise_false_alarms():
    c = math.cos(math.radians(45))
    hyp = [1.0, 0.0, 0.0, 0.0, c, -c, 0.0, c, c]
    prism = [surface(1, 0.0, sd=0.3, material="N-BK7", comment="prism entrance"),
             surface(2, 0.2, sd=0.85, material="MIRROR", rot=hyp, comment="prism hypotenuse"),
             surface(3, 0.2, sd=0.31, material="N-BK7", comment="dummy exit")]
    out = geometry.interference(prism)
    assert out["crossings"] == [] and out["overlaps"] == [] and out["tolerance"] == geometry.TOL
    assert prism[1]["in_glass_mirror"] and not prism[2]["boundary"]
    fold = surface(3, 2.0, sd=8.0, material="MIRROR", rot=hyp)
    assert [c["surfaces"] for c in geometry.interference([*lens(1, 0.0, 4.0), fold])["crossings"]]


def with_aperture(s, spec):
    ap = geometry.aperture(spec, s["sd"])
    s = {k: v for k, v in s.items() if k != "global"}
    return {**s, "ap": ap, "sd": geometry.extent(ap), "sags": [0.0] * len(geometry.polar_points(geometry.extent(ap)))}


def test_square_prism_faces_are_checked_by_their_rectangular_apertures():
    c = math.cos(math.radians(45))
    hyp = [1.0, 0.0, 0.0, 0.0, c, -c, 0.0, c, c]
    down = [1.0, 0.0, 0.0, 0.0, 0.0, -1.0, 0.0, 1.0, 0.0]
    square = {"type": "SurfaceApertureTypes.RectangularAperture", "XHalfWidth": 0.2, "YHalfWidth": 0.2}
    entrance = surface(1, 0.0, sd=0.26, material="N-BK7", comment="prism entrance")
    mirror = surface(2, 0.2, sd=0.85, material="MIRROR", rot=hyp, comment="hypotenuse")
    exit_ = surface(3, 0.2, sd=0.27, material="", rot=down, off=[0.0, -0.2, 0.2], comment="prism exit")
    discs = geometry.interference([entrance, mirror, exit_])
    assert [c["surfaces"] for c in discs["crossings"]] == [[1, 3]]
    squared = [with_aperture(entrance, square), with_aperture(mirror, {**square, "XHalfWidth": 0.2, "YHalfWidth": 0.2 * math.sqrt(2)}),
               with_aperture(exit_, square)]
    assert geometry.interference(squared)["crossings"] == []
    shifted = with_aperture(surface(2, 0.1, sd=0.85, material="MIRROR", rot=hyp), {**square, "YHalfWidth": 0.2 * math.sqrt(2)})
    assert [c["surfaces"] for c in geometry.interference([squared[0], shifted, squared[2]])["crossings"]] == [[1, 2]]


def test_aperture_outline_chord_and_extent():
    rect = geometry.aperture({"type": "RectangularAperture", "XHalfWidth": 0.3, "YHalfWidth": 0.2, "ApertureYDecenter": 0.1}, 1.0)
    rim = geometry.outline(rect, 32)
    assert len(rim) == 33 and rim[0] == (0.3, 0.1) and abs(rim[8][1] - 0.3) < 1e-12
    assert geometry.chord(rect, "y") == (-0.1, 0.30000000000000004, 0.0) and geometry.chord(rect, "x") == (-0.3, 0.3, 0.0)
    assert abs(geometry.extent(rect) - math.hypot(0.3, 0.3)) < 1e-12
    circle = geometry.aperture({"type": "CircularAperture", "MinimumRadius": 0.0, "MaximumRadius": 0.25}, 1.0)
    assert circle["explicit"] and geometry.extent(circle) == 0.25
    assert geometry.aperture({"type": "None"}, 0.4) == {"shape": "circle", "hx": 0.4, "hy": 0.4, "dx": 0.0, "dy": 0.0, "rmin": 0.0, "explicit": False}


@pytest.mark.parametrize("spec", [
    {"type": "CircularObscuration", "MinimumRadius": 0, "MaximumRadius": 15},
    {"type": "CircularAperture", "MinimumRadius": 15, "MaximumRadius": 45},
])
def test_obscuration_does_not_remove_material_from_the_structural_domain(spec):
    ap = geometry.aperture(spec, 45)
    assert ap["hx"] == ap["hy"] == 45
    assert ap["rmin"] == 0
    masks = geometry.obscuration_paths(spec, 45)
    assert len(masks["profile_y"]) == 1
    assert masks["profile_y"][0][0] == pytest.approx((0, -15))
    assert masks["profile_y"][0][-1] == pytest.approx((0, 15))


def test_decentered_obscuration_profile_is_clipped_to_outer_edge():
    masks = geometry.obscuration_paths({"type": "RectangularObscuration", "XHalfWidth": 2,
                                        "YHalfWidth": 4, "ApertureYDecenter": 4}, 5)
    assert masks["profile_y"][0][0] == pytest.approx((0, 0))
    assert masks["profile_y"][0][-1] == pytest.approx((0, 5))
    assert all(math.hypot(x, y) <= 5 + 1e-12 for line in masks["rim"] for x, y in line)


def test_a_surface_whose_sag_is_undefined_inside_its_edge_is_found_from_radius_and_conic():
    def row(i, kind, radius, conic, sd, mech=None):
        return {"index": i, "type": kind, "radius": radius, "conic": conic, "semi_diameter": sd, "mech_semi_diameter": mech}

    params = {(2, 1): 0.05, (2, 2): -0.5, (3, 1): 0.0}
    rows = [row(0, "Standard", math.inf, 0, 0),
            row(1, "Standard", 0.2, 0.0, 0.1),
            row(2, "Biconic Zernike", 1.0, 0.0, 0.125),
            row(3, "TOROIDAL", 0.1, 0.0, 0.08, 0.12),
            row(4, "Paraxial", math.inf, math.inf, 1.0),
            row(5, "Standard", math.inf, 0, 0)]
    found = geometry.undefined_surfaces(rows, lambda i, n: params.get((i, n), 0.0))
    assert [u["surface"] for u in found] == [2, 3]
    assert found[0]["defined_to"] == pytest.approx(0.05 / math.sqrt(0.5)) and found[0]["edge"] == 0.125
    assert found[1]["defined_to"] == pytest.approx(0.1) and found[1]["edge"] == 0.12


def test_a_parts_clash_fails_check_opt_and_scan_at_the_top_level(saos_home, tmp_path):
    import json
    import yaml
    from saos import demand, jobs
    from saos.backend.fake import FakeBackend, fake_surface
    from saos.daemon import Daemon

    rows = [fake_surface(0, thickness=float("inf")),
            fake_surface(1, radius=50.0, thickness=5.0, material="N-BK7", semi_diameter=8.0, is_stop=True),
            fake_surface(2, radius=-50.0, thickness=2.0, semi_diameter=8.0),
            fake_surface(3, radius=80.0, thickness=4.0, material="N-BK7", semi_diameter=6.0),
            fake_surface(4, radius=-80.0, thickness=80.0, semi_diameter=6.0),
            fake_surface(5, semi_diameter=1.0)]
    src = tmp_path / "two.zmx"
    src.write_text(json.dumps({"title": "two", "surfaces": rows}), encoding="utf-8")
    backend = FakeBackend()
    daemon = Daemon(backend, backend.start())
    job = jobs.create_job("clash")
    (job.root / "sources" / "demand.yaml").write_text(yaml.safe_dump({
        "schema": 2, "structure": {"mode": "prescribed", "reason": "two lenses"}, "summary": "two lenses",
        "variables": [{"id": "gap", "description": "air gap"}],
        "objectives": [{"id": "length", "description": "total track", "check": {"operand": {"type": "TOTR"}},
                        "origin": "user", "must": {"max": 120.0}, "scale": 5.0, "source": "user"}]}), encoding="utf-8")
    demand._PREPARED.clear()
    demand.confirm(job.root, "ok")
    call = lambda op, **args: daemon.handle({"op": op, "args": {"job": job.id, **args}})
    assert call("lens.import", src=str(src), name="a.zmx")["ok"] and call("lens.load", file="a.zmx")["ok"]
    notes = {"surfaces": {str(k): f"s{k}" for k in range(6)}, "assumptions": ["test"], "first_order": ["f=50"],
             "exploration": {"fixed_by_user": {"parts": "two lenses", "quote": "use two lenses"}}}
    model = call("lens.describe", notes=notes)["result"]["folder"]
    assert call("lens.approve", model=model, quote="approve")["ok"]
    try:
        assert call("demand.check")["result"]["hard_failing"] == []

        scan = call("scan.run", plan={"points": [{"2.thickness": 2.0}, {"2.thickness": -3.0}]})["result"]
        assert "parts_clash" not in scan and scan["best"]["set"] == {"2.thickness": 2.0}
        clashing = next(r for r in scan["top"] if r["set"] == {"2.thickness": -3.0})
        assert clashing["parts_clash"]["overlaps"] and "parts_clash" in clashing["hard_failing"]

        assert call("lens.set", surface=2, param="thickness", value=-3.0)["ok"]
        check = call("demand.check")["result"]
        assert check["parts_clash"]["overlaps"] and check["hard_failing"] == ["parts_clash"] and not check["achieved"]
        backend.optimize = lambda cycles, cores, **kw: {"merit": 1.0}
        opt = call("opt.local")["result"]
        assert opt["parts_clash"]["overlaps"] and opt["hard_failing"] == ["parts_clash"] and not opt["review"]["valid"]
    finally:
        daemon.pool.close()


def test_high_aspect_rectangular_outline_and_corner_crossing():
    rect = geometry.aperture({"type": "RectangularAperture", "XHalfWidth": 10.0, "YHalfWidth": 0.5}, 10.1)
    rim = geometry.outline(rect, 32)
    assert len(rim) == 33
    assert rim[0] == pytest.approx((10.0, 0.0))
    assert rim[4] == pytest.approx((10.0, 0.5))
    assert rim[8] == pytest.approx((0.0, 0.5))
    assert rim[12] == pytest.approx((-10.0, 0.5))
    assert rim[20] == pytest.approx((-10.0, -0.5))
    assert rim[28] == pytest.approx((10.0, -0.5))

    def cylinder_surface(index, z, ry, material=""):
        sd = geometry.extent(rect)

        def sag(x, y):
            if abs(y) > ry:
                return None
            return y * y / (ry * (1 + math.sqrt(1 - y * y / (ry * ry))))

        grid = geometry.polar_points(sd)
        ap_grid = geometry.aperture_points(rect)
        return {"index": index, "type": "Toroidal", "comment": f"s{index}", "material": material, "sd": sd,
                "ap": rect, "rot": IDENTITY, "off": [0.0, 0.0, z],
                "sags": geometry.fill_outside(grid, [sag(x, y) for x, y in grid], rect),
                "ap_sags": [sag(x, y) for x, y in ap_grid]}

    # 在 x=10 端点相交、但在中心 x=0 不相交的细长柱面管壁（ry=1 < 管半长 10）：极坐标采样在 |y|>ry 无定义且漏掉四角，ap_sags 矩形采样必须抓到
    c, s = math.cos(math.radians(5)), math.sin(math.radians(5))
    tilted_y = [c, 0.0, s, 0.0, 1.0, 0.0, -s, 0.0, c]
    a = cylinder_surface(1, 0.0, 1.0, "N-BK7")
    b = {**cylinder_surface(2, 0.5, 1.0, ""), "rot": tilted_y}
    out = geometry.interference([a, b])
    assert [x["surfaces"] for x in out["crossings"]] == [[1, 2]] and out["crossings"][0]["depth"] > 0.2


def test_implicit_non_circular_warning_and_merge():
    tor = {**surface(1, 0.0, sd=3.0, material="N-BK7"), "type": "Toroidal",
           "ap": geometry.aperture({"type": "None"}, 3.0)}
    user_ap = {**surface(2, 2.0, sd=3.0, material=""), "type": "Standard",
               "ap": geometry.aperture({"type": "SurfaceApertureTypes.UserAperture"}, 3.0)}
    out = geometry.interference([tor, user_ap])
    assert [(x["surface"], x["reason"]) for x in out["implicit_non_circular"]] == [(1, "non_rotational"), (2, "user_aperture")]
    assert geometry.summary(out)["implicit_non_circular"] == out["implicit_non_circular"]
    merged = geometry.merge_configurations([out, out])
    assert [x["surface"] for x in merged["implicit_non_circular"]] == [1, 2]

    explicit = {**tor, "ap": geometry.aperture({"type": "RectangularAperture", "XHalfWidth": 3.0, "YHalfWidth": 1.0}, 3.0)}
    explicit_back = {**surface(2, 2.0, sd=3.0, material=""), "ap": geometry.aperture({"type": "None"}, 3.0)}
    assert geometry.interference([explicit, explicit_back])["implicit_non_circular"] == []

    from saos import model_report

    desc = {
        "mode": "sequential", "lens_units": "Millimeters",
        "aperture": {"type": "EntrancePupilDiameter", "value": 4.0},
        "fields": {"items": [{"x": 0.0, "y": 0.0}]},
        "surfaces": [{"index": 0, "type": "Standard", "radius": math.inf, "thickness": math.inf, "material": ""},
                     {"index": 1, "type": "Toroidal", "radius": 2.0, "thickness": 1.0, "material": "N-BK7"},
                     {"index": 2, "type": "Standard", "radius": math.inf, "thickness": 0.0, "material": ""}],
        "interference": out,
    }
    codes = [code for code, _ in model_report.checks(desc, notes=None)]
    assert "implicit_non_circular" in codes


def test_rtc_cylindrical_tube_wall_viz_guides_and_implicit_warning():
    from saos import prescription
    from saos.backend.rtc import RtcBackend

    backend = RtcBackend(None, standalone=True)
    backend.start()
    try:
        spec = {
            "title": "cylindrical tube wall",
            "aperture": {"type": "entrance_pupil_diameter", "value": 0.5},
            "fields": {"type": "angle", "y": [0.0]},
            "wavelengths": {"um": [0.5876], "weights": [1], "primary": 1},
            "object": {"thickness": "inf"},
            "surfaces": [
                {"type": "Toroidal", "radius": 1.0, "thickness": 0.2, "material": {"model": {"nd": 1.5, "vd": 60.0}},
                 "semi_diameter": 0.6, "stop": True, "params": {"par1": 0.0}},
                {"type": "Toroidal", "radius": 1.2, "thickness": 5.0, "semi_diameter": 0.6, "params": {"par1": 0.0}},
            ],
        }
        backend.build(prescription.normalize(spec))
        clash_before = backend.interference()
        assert [x["surface"] for x in clash_before["implicit_non_circular"]] == [1, 2]
        viz_before = backend.viz_data(None, full=False, rays=False)
        s1_before = next(s for s in viz_before["surfaces"] if s["index"] == 1)
        assert len(s1_before["guides"]) == 6

        spec["surfaces"][0]["aperture"] = {"type": "rectangular", "x_half": 4.0, "y_half": 0.4}
        spec["surfaces"][1]["aperture"] = {"type": "rectangular", "x_half": 4.0, "y_half": 0.4}
        backend.build(prescription.normalize(spec))
        clash_after = backend.interference()
        assert clash_after["implicit_non_circular"] == []
        assert clash_after["crossings"] == []
        viz_after = backend.viz_data(None, full=False, rays=False)
        s1_after = next(s for s in viz_after["surfaces"] if s["index"] == 1)
        assert len(s1_after["guides"]) == 6
        xs = [p[0] for p in s1_after["rim"]]
        assert min(xs) == pytest.approx(-4.0) and max(xs) == pytest.approx(4.0)
        assert s1_after["rim"][4][0] == pytest.approx(4.0) and s1_after["rim"][4][1] == pytest.approx(0.4)
    finally:
        backend.close()


def test_cylinder_guides_and_annular_nsc_outline():
    rect = geometry.aperture({"type": "RectangularAperture", "XHalfWidth": 5.0, "YHalfWidth": 0.4}, 5.1)
    line_x = [(-5.0 + 10.0 * k / 20, 0.0) for k in range(21)]
    line_y = [(0.0, -0.4 + 0.8 * k / 20) for k in range(21)]
    sag_flat = [0.0] * 21
    sag_cyl = [y * y / (1.0 * (1 + math.sqrt(1 - y * y))) for _, y in line_y]
    guides = geometry.cylinder_guides(rect, line_x, sag_flat, line_y, sag_cyl)
    assert len(guides) == 6
    # 前四条是沿管轴 x 的全长母线，覆盖 [-5, +5]
    for ruling in guides[:4]:
        assert ruling[0][0] == pytest.approx(-5.0) and ruling[-1][0] == pytest.approx(5.0)
    # 球面与平面不生成柱面母线
    assert geometry.cylinder_guides(rect, line_x, sag_flat, line_y, sag_flat) == []
    assert geometry.cylinder_guides(rect, line_x, [x * x / 100.0 for x, _ in line_x], line_y, sag_cyl) == []

    ann = geometry.object_outline({
        "type": "AnnularVolume",
        "params": [
            {"name": "Z Length", "value": 10.0},
            {"name": "Front X Min", "value": 1.0}, {"name": "Front Y Min", "value": 1.0},
            {"name": "Front X Max", "value": 2.0}, {"name": "Front Y Max", "value": 2.0},
        ],
    })
    assert ann is not None and ann["closed"] and len(ann["edges"]) == 12 and len(ann["section"]) == 2
