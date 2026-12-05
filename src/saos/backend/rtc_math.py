"""评价函数数学行的值及对其上游行的局部导数。"""

import operator

import numpy as np


BINARY = {"SUMM": operator.add, "DIFF": operator.sub, "PROD": operator.mul, "DIVI": operator.truediv}
RANGES = {"OSUM", "QSUM", "EQUA", "MAXX", "MINN"}
TRIG = {"COSI": np.cos, "SINE": np.sin, "TANG": np.tan,
        "ACOS": np.arccos, "ASIN": np.arcsin, "ATAN": np.arctan}
ARITHMETIC = frozenset({"CONS", "OPVA", "ABSO", "SQRT", "LOGE", "LOGT", "RECI", "DIVB", "PROB"}
                       | BINARY.keys() | RANGES | TRIG.keys())


RADIANS_PER_DEGREE = .0174532925199433


def references(row):
    if row.type in BINARY or row.type in RANGES:
        return (row.int1, row.int2)
    return () if row.type == "CONS" else (row.int1,)


def evaluate(row, values, lifted=None):
    """lifted 为已有上游切向构造复步长样本，分段选择始终由实数基点决定。"""
    op = row.type
    if op == "CONS":
        return row.target

    def val(i):
        value = values[i-1]
        if value is None:
            raise ValueError(f"row {i} has no value")
        return value

    def sample(i):
        return val(i) if lifted is None else lifted(i-1)

    a, b = row.int1, row.int2
    if op in RANGES:
        if b < a:
            return sample(a) if op in ("MAXX", "MINN") else 0.
        indices = range(a, b+1)
        if op in ("MAXX", "MINN"):
            winner = (max if op == "MAXX" else min)(indices, key=val)
            return sample(winner)
        seq = [sample(i) for i in indices]
        if op == "OSUM":
            return sum(seq)
        if op == "QSUM":
            return np.sqrt(sum(v*v for v in seq)) if any(val(i) for i in indices) else 0.
        mean = sum(seq)/len(seq)
        center = sum(val(i) for i in indices)/len(seq)
        return row.target + sum(np.sign(val(i)-center)*(v-mean)
                   for i, v in zip(indices, seq) if abs(val(i)-center) > row.target)
    x = sample(a)
    real = val(a)
    if op == "OPVA":
        return x
    if op == "ABSO":
        return np.sign(real)*x
    if op == "SQRT":
        return np.sqrt(np.sign(real)*x) if real else 0.
    if op == "RECI":
        return 1./x if abs(real) > 1e-20 else 1e20
    if op in ("LOGE", "LOGT"):
        return (np.log(x) if op == "LOGE" else np.log10(x)) if real > 0. else 0.
    if op in ("PROB", "DIVB"):
        factor = row.params[2]
        return x*factor if op == "PROB" else (x/factor if factor else 0.)
    if op in BINARY:
        if op == "DIVI" and val(b) == 0.:
            return 1e13
        return BINARY[op](x, sample(b))
    if op in ("ACOS", "ASIN", "ATAN"):
        if op == "ASIN" and abs(real) > 1.:
            raise ValueError("ASIN is outside its real domain")
        if op != "ATAN" and abs(real) >= 1.:
            x = min(1., max(-1., real))
        angle = TRIG[op](x)
        return angle/RADIANS_PER_DEGREE if b else angle
    return TRIG[op](x*RADIANS_PER_DEGREE if b else x)
