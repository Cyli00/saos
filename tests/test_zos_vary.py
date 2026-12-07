from __future__ import annotations

from types import SimpleNamespace

import pytest

from saos.backend.zos import ZosBackend
from saos.protocol import ErrorCode, SaosError


class _FakeCell:
    def __init__(self, solve_type: str = "Fixed", *, accept: bool = True):
        self.solve_type = solve_type
        self.accept = accept
        self.calls: list[str] = []

    def MakeSolveVariable(self):
        self.calls.append("variable")
        if self.accept:
            self.solve_type = "Variable"

    def MakeSolveFixed(self):
        self.calls.append("fixed")
        if self.accept:
            self.solve_type = "Fixed"

    def GetSolveData(self):
        return SimpleNamespace(Type=self.solve_type)


class _FakeMceRow:
    def __init__(self, op: str, p1: int, p2: int, cells: dict[int, _FakeCell]):
        self.TypeName = op
        self.Param1 = p1
        self.Param2 = p2
        self._cells = cells

    def GetOperandCell(self, cfg: int):
        return self._cells[cfg]


def _make_backend(mce_rows=(), current_config=1, radius_accept=True):
    radius_cell = _FakeCell("Fixed", accept=radius_accept)
    thick_cell = _FakeCell("Fixed")
    conic_cell = _FakeCell("Fixed")
    surf_row = SimpleNamespace(RadiusCell=radius_cell, ThicknessCell=thick_cell, ConicCell=conic_cell)
    lde = SimpleNamespace(NumberOfSurfaces=4, GetSurfaceAt=lambda idx: surf_row)
    mce = SimpleNamespace(
        NumberOfOperands=len(mce_rows),
        CurrentConfiguration=current_config,
        GetOperandAt=lambda j: mce_rows[j - 1],
    )
    backend = ZosBackend.__new__(ZosBackend)
    backend.app = SimpleNamespace(PrimarySystem=SimpleNamespace(LDE=lde, MCE=mce))
    return backend, radius_cell


def test_zos_vary_radius_sets_crvt_cell_when_covered_by_mce():
    crvt_cfg1 = _FakeCell("Fixed")
    crvt_cfg2 = _FakeCell("ThermalPickup")
    backend, lde_radius = _make_backend([_FakeMceRow("CRVT", 1, 0, {1: crvt_cfg1, 2: crvt_cfg2})], current_config=1)

    assert backend.vary(1, "radius", True) == "Variable"
    assert crvt_cfg1.calls == ["variable"]
    assert lde_radius.calls == []

    assert backend.vary(1, "radius", False) == "Fixed"
    assert crvt_cfg1.calls == ["variable", "fixed"]


def test_zos_vary_radius_refuses_pickup_crvt_cell_in_driven_config():
    crvt_cfg1 = _FakeCell("Fixed")
    crvt_cfg2 = _FakeCell("ThermalPickup")
    backend, lde_radius = _make_backend([_FakeMceRow("CRVT", 1, 0, {1: crvt_cfg1, 2: crvt_cfg2})], current_config=2)

    with pytest.raises(SaosError) as exc:
        backend.vary(1, "radius", True)
    assert exc.value.code == ErrorCode.BAD_ARGS
    assert "ThermalPickup" in exc.value.message
    assert crvt_cfg2.calls == []
    assert lde_radius.calls == []


def test_zos_vary_raises_value_not_applied_if_opticstudio_ignores_solve_change():
    backend, _ = _make_backend(mce_rows=(), radius_accept=False)
    with pytest.raises(SaosError) as exc:
        backend.vary(1, "radius", True)
    assert exc.value.code == ErrorCode.VALUE_NOT_APPLIED
