from __future__ import annotations

import numpy as np


class Dual:
    __slots__ = ("v", "d")
    __array_ufunc__ = None
    __array_priority__ = 1000.0

    def __init__(self, v, d=None):
        self.v = v
        self.d = np.zeros((0,) + np.shape(v)) if d is None else d

    @staticmethod
    def konst(v):
        return Dual(np.asarray(v, dtype=np.float64))

    @staticmethod
    def param(v, i, p):
        d = np.zeros((p,) + np.shape(v))
        d[i] = 1.0
        return Dual(np.asarray(v, dtype=np.float64), d)

    def __getitem__(self, i):
        if self.d.shape[0] == 0:
            return Dual(np.asarray(self.v)[i], self.d)
        return Dual(np.asarray(self.v)[i], self.d[(slice(None), i)])

    def __bool__(self):
        return bool(np.all(self.v))

    def __add__(self, o):
        av, ad, bv, bd = _pair(self, o)
        return Dual(av + bv, ad + bd)

    __radd__ = __add__

    def __sub__(self, o):
        av, ad, bv, bd = _pair(self, o)
        return Dual(av - bv, ad - bd)

    def __rsub__(self, o):
        av, ad, bv, bd = _pair(self, o)
        return Dual(bv - av, bd - ad)

    def __mul__(self, o):
        av, ad, bv, bd = _pair(self, o)
        return Dual(av * bv, ad * bv + av * bd)

    __rmul__ = __mul__

    def __truediv__(self, o):
        av, ad, bv, bd = _pair(self, o)
        v = av / bv
        return Dual(v, ad / bv - v * bd / bv)

    def __rtruediv__(self, o):
        return _as(o).__truediv__(self)

    def __neg__(self):
        return Dual(-self.v, -self.d)

    def __abs__(self):
        return Dual(np.abs(self.v), np.where(self.v >= 0.0, self.d, -self.d))

    def sqrt(self):
        v = np.sqrt(self.v)
        return Dual(v, self.d / (2.0 * v))


def _as(o) -> Dual:
    return o if isinstance(o, Dual) else Dual.konst(o)


def _lift(o: Dual, shape, p: int):
    v = o.v if np.shape(o.v) == shape else np.broadcast_to(o.v, shape)
    d = o.d
    if d.shape == (p,) + shape:
        return v, d
    if d.shape[0] == 0:
        return v, np.zeros((p,) + shape)
    pad = len(shape) - (d.ndim - 1)
    d = d.reshape((d.shape[0],) + (1,) * pad + d.shape[1:])
    return v, np.broadcast_to(d, (p,) + shape)


def _pair(a, b):
    a, b = _as(a), _as(b)
    pa, pb = a.d.shape[0], b.d.shape[0]
    if pa and pb and pa != pb:
        raise ValueError(f"Dual 参数个数不一致：{pa} 与 {pb}")
    shape = np.broadcast_shapes(np.shape(a.v), np.shape(b.v))
    if a.d.shape == b.d.shape and np.shape(a.v) == np.shape(b.v) == shape:
        return a.v, a.d, b.v, b.d
    p = max(pa, pb)
    return (*_lift(a, shape, p), *_lift(b, shape, p))


def sqrt(o):
    return o.sqrt() if isinstance(o, Dual) else np.sqrt(o)
