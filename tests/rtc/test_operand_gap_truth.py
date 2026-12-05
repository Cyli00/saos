"""原生处方上的逐面操作数、反射光线路径与衍射图。"""

import gzip
import json
from pathlib import Path

import numpy as np
import pytest

from rtc_accuracy import assert_reconciled
from saos.backend.rtc import RtcBackend
from saos.protocol import ErrorCode, SaosError

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "rtc" / "gaps" / "operand-rays.json.gz"
RECORDS = json.loads(gzip.decompress(FIXTURE.read_bytes()))
KINDS = {
    **dict.fromkeys("EPDI ENPP TOTR TTHI PETZ EXPP EXPD PARY REAR RAGX RAGY RAGZ REAZ".split(), "mm"),
    **dict.fromkeys("ISFN WFNO".split(), "fraction"),
    **dict.fromkeys("PATY RAGA RAGB RAGC REAA REAB".split(), "direction_cosine"),
    "RANG": "radian", "RAID": "degree",
}


@pytest.mark.parametrize("record", RECORDS, ids=[f"{d['case']}-{d['factor']}" for d in RECORDS])
def test_native_surface_operands_and_mirrors(record, tmp_path):
    path = tmp_path / "system.zmx"
    path.write_text(record["zmx"], encoding="utf-16")
    backend = RtcBackend(path, standalone=True)
    for op, surf, wave, params, expected in record["rows"]:
        if op in {"PARY", "PATY"} and backend.lens.field_type == "OP3":
            with pytest.raises(SaosError) as exc:
                backend.operand(op, surf, wave, params)
            assert exc.value.code == ErrorCode.BACKEND_UNSUPPORTED
            continue
        actual = backend.operand(op, surf, wave, params)
        if op == "RAID" and backend.lens.surface(surf).type == "COORDBRK":
            assert backend.unreconciled([op]) == [op]
            continue
        if op == "PETC":
            assert abs(actual - expected) < 1e-12
        else:
            assert_reconciled(KINDS[op], actual, expected)
        if op != "RAID":
            assert backend.unreconciled([op]) == []

    if "mirror" in record:
        samples, columns, analyses = record["mirror"]
        rays = backend.trace_batch(samples, backend.surface_count() - 1)
        for key, expected in zip(("x", "y", "z", "l", "m", "n", "error", "vignette"), columns, strict=True):
            actual = getattr(rays, key)
            if key in {"error", "vignette"}:
                np.testing.assert_array_equal(actual, expected)
            else:
                assert_reconciled("mm" if key in {"x", "y", "z"} else "direction_cosine", actual, expected)
        for name, settings, grids in analyses:
            result = backend.analysis(name, settings, path.with_suffix(".txt"))
            if grids and grids[0]["nx"]:
                assert_reconciled("fraction", result["grids"][0]["values"], grids[0]["values"])
            else:
                assert result["status"] == "empty"


@pytest.mark.parametrize("name", ["AUT", "dls_5", "dls_auto", "od_5"])
def test_float_stop_calibration_at_optimizer_endpoints(name, tmp_path):
    record = json.loads(gzip.decompress(FIXTURE.with_name("float-stop-endpoints.json.gz").read_bytes()))[name]
    path = tmp_path / "optimized.zmx"
    path.write_text(record["zmx"], encoding="utf-16")
    backend = RtcBackend(path, standalone=True)
    for op, expected in record["expected"].items():
        actual = backend.operand(op, 0, 0, [])
        kind = KINDS.get(op, "mm")
        if name == "dls_auto" and op in {"EPDI", "ISFN", "WFNO", "EXPP", "EXPD"}:
            assert backend.unreconciled([op]) == [op]
            with pytest.raises(AssertionError, match=kind):
                assert_reconciled(kind, actual, expected)
        else:
            assert_reconciled(kind, actual, expected)
