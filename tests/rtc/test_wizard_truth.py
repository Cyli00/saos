"""用 OpticStudio 保存的行和逐行数值回放序列向导。"""

import json
from pathlib import Path

import numpy as np
import pytest

from rtc import zmx
from rtc.material import catalog_dir
from saos.backend import rtc_merit
from saos.backend.rtc import RtcBackend
from saos.protocol import ErrorCode, SaosError

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
TRUTH = json.loads((FIXTURES / "rtc" / "optim" / "wizard.json").read_text(encoding="utf-8"))
CASES = TRUTH["cases"]
needs_glass = pytest.mark.skipif(not (catalog_dir() / "SCHOTT.AGF").is_file(), reason="需要本机 SCHOTT.AGF")


@pytest.fixture(params=CASES)
def recorded_case(request, tmp_path):
    name = request.param
    path = FIXTURES / "cases" / f"{name}.zmx"
    if name in TRUTH["variants"]:
        path = tmp_path / f"{name}.zmx"
        path.write_text(TRUTH["variants"][name], encoding="utf-16")
    return name, path


@needs_glass
def test_wizard_matches_the_native_rows_and_merit(recorded_case):
    name, path = recorded_case
    if name in ("mixed", "non_sequential"):
        with pytest.raises(SaosError) as error:
            RtcBackend(path, standalone=True)
        assert error.value.code == ErrorCode.BACKEND_UNSUPPORTED
        if name == "non_sequential":
            return
        backend = None
        lens = zmx.parse(path)
    else:
        backend = RtcBackend(path, standalone=True)
        lens = backend.lens
    for example in CASES[name]:
        settings = example["settings"]
        if backend is None and settings.get("delete_vignetted"):
            continue
        prefix = settings.get("start_at", 1) - 1
        if backend:
            backend.merit_clear()
            if prefix:
                backend.merit_add([{"type": "BLNK"}])
            backend.merit_wizard(settings)
            got = backend.merit
        else:
            got = rtc_merit.wizard_rows(lens, settings)
        expected = [TRUTH["rows"][k] for k in example["rows"]]
        assert len(got) == len(expected), settings
        actual_columns, native_columns = [], []
        for row, saved in zip(got, expected, strict=True):
            if isinstance(saved, str):
                assert (row.type + " " + row.comment).strip() == saved, settings
            else:
                assert row.type == saved[0], settings
                actual_columns.append([*row.params, row.target, row.weight])
                native_columns.append(saved[1:])
        np.testing.assert_allclose(actual_columns, native_columns, rtol=1e-12, atol=1e-12, err_msg=str(settings))
        if backend:
            evaluated = backend.merit_rows()
            for row in evaluated:
                want = example["values"][row["row"] - 1]
                if want is not None:
                    tolerance = 1e-6 if row["type"] in ("OPDC", "OPDM", "OPDX", "MECS", "MECT") else 1e-9
                    assert row["value"] == pytest.approx(want, abs=tolerance, rel=0), (name, settings, row["row"], row["type"])
            assert backend.merit_value() == pytest.approx(example["merit"], rel=1e-6, abs=1e-12), (name, settings)
