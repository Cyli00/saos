from __future__ import annotations

from types import SimpleNamespace

from saos.backend.zos import exact_double

X = -0.020209160377426934


class Cell:

    def __init__(self, solve="Fixed", parse=float, drops_variable=False):
        self.solve, self.parse, self.drops_variable, self.value, self.texts = solve, parse, drops_variable, 0.0, []

    def GetSolveData(self):
        return SimpleNamespace(Type=self.solve)

    @property
    def DoubleValue(self):
        return self.value

    @DoubleValue.setter
    def DoubleValue(self, v):
        self.value = float(f"{v:.15g}")

    @property
    def Value(self):
        return repr(self.value)

    @Value.setter
    def Value(self, text):
        self.texts.append(text)
        self.value = self.parse(text)
        if self.drops_variable and self.solve == "Variable":
            self.solve = "Fixed"

    def MakeSolveVariable(self):
        self.solve = "Variable"

    def MakeSolveFixed(self):
        self.solve = "Fixed"


def _write(cell, v):
    cell.DoubleValue = v
    return exact_double(cell, v, cell.DoubleValue)


def test_a_rounded_write_is_completed_through_the_string_and_an_exact_one_is_left_alone():
    cell = Cell()
    assert _write(cell, X) == X and cell.value == X
    plain = Cell()
    assert _write(plain, 0.25) == 0.25 and plain.texts == []
    assert _write(Cell(), float("inf")) == float("inf")
    variable = Cell(solve="Variable")
    assert _write(variable, X) == X and variable.solve == "Variable"


def test_a_cell_under_a_solve_keeps_the_numeric_write():
    cell = Cell(solve="Pickup")
    assert _write(cell, X) == float(f"{X:.15g}") and cell.texts == []
    assert exact_double(None, X, float(f"{X:.15g}")) == float(f"{X:.15g}")


def test_a_wrong_parse_or_a_lost_variable_status_falls_back_to_the_numeric_write():
    comma = Cell(parse=lambda text: float(text.replace(".", "")))
    assert _write(comma, X) == float(f"{X:.15g}") == comma.value
    lost = Cell(solve="Variable", drops_variable=True)
    assert _write(lost, X) == float(f"{X:.15g}") and lost.solve == "Variable"


def test_minus_infinity_read_back_as_plus_infinity_did_not_take():
    from saos.backend.zos_params import _same

    inf = float("inf")
    assert not _same(inf, -inf) and not _same(-inf, inf) and not _same(1.0, inf)
    assert _same(inf, inf) and _same(1.0 + 1e-13, 1.0) and not _same(1.0 + 1e-11, 1.0)
