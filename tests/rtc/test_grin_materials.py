"""重放真机保存的 iris 材料变体，覆盖局部空气基准、热结构和 ZTG 小表。"""

import json
import shutil
from pathlib import Path

import numpy as np
import pytest

from rtc import zmx
from rtc.material import Environment, GlassCatalog, catalog_dir
from rtc.material.absorption import internal_transmission
from rtc.system import OpticalSystem
from rtc.trace import trace

DATA = Path(__file__).resolve().parents[1] / "fixtures" / "rtc" / "grin_material"
TRUTH = json.loads((DATA / "truth.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def glasses(tmp_path_factory):
    directory = tmp_path_factory.mktemp("wp13-glasscat")
    for source in [catalog_dir() / "SCHOTT.AGF", *DATA.glob("*.AGF"), *DATA.glob("*.ZTG")]:
        shutil.copyfile(source, directory / source.name)
    return GlassCatalog(directory)


def _replay(lens, case, glasses, config=1):
    waves = [w for w, _ in lens.active_wavelengths]
    rays = np.array(case["rays"])
    for i, wavelength in enumerate(waves, 1):
        system = OpticalSystem(lens, wavelength, config=config, glasses=glasses)
        for idx, values in case["index"].items():
            assert system.items[int(idx) - 1].n_after == pytest.approx(values[i - 1], rel=0, abs=1e-9)
        for _, hx, hy, px, py, error, vig, *xyzlmn in rays[rays[:, 0] == i]:
            block = trace(system, [px], [py], hx, hy)
            assert (block.error[0], block.vig[0]) == (error, vig)
            hit = [getattr(block, k)[0, -1] for k in ("x", "y", "z", "l", "m", "n")]
            np.testing.assert_allclose(hit, xyzlmn, rtol=0, atol=1e-9)


@pytest.mark.parametrize("name", TRUTH["materials"])
def test_catalog_mil_and_table_indices_and_rays(name, glasses):
    entry = TRUTH["materials"][name]
    lens = zmx.parse_text(entry["zmx"])
    for environment, case in zip(TRUTH["environments"], entry["environments"], strict=True):
        lens.environment = Environment(*environment)
        _replay(lens, case, glasses)


@pytest.mark.parametrize("name", TRUTH["local_media"])
def test_single_configuration_glass_and_air_at_distinct_environments(name, glasses):
    case = TRUTH["local_media"][name]
    _replay(zmx.parse_text(case["zmx"]), case, glasses)


def test_local_thermal_pickup_geometry_indices_and_rays(glasses):
    entry = TRUTH["local"]
    lens = zmx.parse_text(entry["zmx"])
    lens.glass_lookup = glasses.get
    for config, case in enumerate(entry["configurations"], 1):
        _replay(lens, case, glasses, config)
        view = lens.configured(config)
        for i, (radius, thickness) in enumerate(case["geometry"], 1):
            s = view.surface(i)
            assert s.curvature == pytest.approx(1 / float(radius), rel=0, abs=1e-14)
            assert s.thickness == pytest.approx(thickness, rel=0, abs=1e-10)


@pytest.mark.parametrize("name", TRUTH["expansion"])
def test_mil_and_table_glasses_follow_local_surface_tce(name, glasses):
    case = TRUTH["expansion"][name]
    lens = zmx.parse_text(case["zmx"])
    lens.glass_lookup = glasses.get
    for config, (radius, thickness) in enumerate(case["geometry"], 1):
        s = lens.configured(config).surface(1)
        assert 1 / s.curvature == pytest.approx(radius, rel=0, abs=1e-10)
        assert s.thickness == pytest.approx(thickness, rel=0, abs=1e-10)


@pytest.mark.parametrize("name", TRUTH["bulk"])
def test_table_absorption_matches_measured_transmission(name, glasses):
    table = glasses.table(name)
    for wave, thickness, first, interface, total in TRUTH["bulk"][name]:
        result = first * internal_transmission(table, wave, thickness) * interface
        assert result == pytest.approx(total, rel=0, abs=2e-11)


def test_local_environment_rows_survive_backend_save_and_reopen(tmp_path, glasses):
    from saos.backend import rtc_lens
    from saos.backend.rtc import RtcBackend

    case = TRUTH["local_media"]["WP13TAB.ZTG"]
    path = tmp_path / "iris-local.zmx"
    lens = zmx.parse_text(case["zmx"])
    rtc_lens.write(lens, path)
    backend = RtcBackend(path, glass_dir=glasses.folder, standalone=True, freeze_solves=True)
    try:
        envrows = [(r["type"], r["values"]) for r in backend.configurations()["operands"] if r["type"] in ("TEMP", "PRES")]
        assert envrows == [("TEMP", [62.]), ("PRES", [.32]), ("TEMP", [-18.]), ("PRES", [.89])]
        wave = [w for w, _ in lens.active_wavelengths]
        np.testing.assert_allclose(backend.medium_indices(1, wave), case["index"]["1"], atol=1e-9, rtol=0)
    finally:
        backend.close()
