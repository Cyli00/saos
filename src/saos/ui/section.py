from __future__ import annotations

import math
from typing import Any

Vec = tuple[float, float, float]
AXES = {"x": (1.0, 0.0, 0.0), "y": (0.0, 1.0, 0.0), "z": (0.0, 0.0, 1.0)}
REL_TOL = 1e-6


def _sub(a, b) -> Vec:
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _dot(a, b) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross(a, b) -> Vec:
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _unit(a) -> Vec | None:
    n = math.sqrt(_dot(a, a))
    return None if n < 1e-12 else (a[0] / n, a[1] / n, a[2] / n)


def _candidates(surfaces: list[dict[str, Any]], vertices: list[Vec]) -> list[Vec]:
    out: list[Vec] = [AXES["x"], AXES["y"]]
    for k in range(2, len(vertices)):
        n = _unit(_cross(_sub(vertices[1], vertices[0]), _sub(vertices[k], vertices[0])))
        if n:
            out.append(n)
            break
    for s in surfaces:
        for key in ("profile_y", "profile_x"):
            p = s[key]
            chord = _sub(p[-1], p[0])
            mid = tuple((a + b) / 2 for a, b in zip(p[0], p[-1]))
            n = _unit(_cross(chord, _sub(p[len(p) // 2], mid)))
            if n:
                out.append(n)
    unique: list[Vec] = []
    for n in out:
        if all(abs(_dot(n, m)) < 1 - 1e-9 for m in unique):
            unique.append(n)
    return unique


def _in_plane(points, n: Vec, c: float, tol: float) -> bool:
    return all(abs(_dot(n, p) - c) <= tol for p in points)


def _name(axis: Vec, fallback: str) -> tuple[Vec, str]:
    for name, a in AXES.items():
        d = _dot(axis, a)
        if abs(d) > 1 - 1e-9:
            return (a, name)
    return (axis, fallback)


def section_plane(viz: dict[str, Any]) -> dict[str, Any] | None:
    surfaces = [s for s in viz.get("surfaces") or [] if s.get("profile_y") and s.get("profile_x") and s.get("vertex")]
    if not surfaces:
        return None
    vertices = [tuple(s["vertex"]) for s in surfaces]
    points = [p for s in surfaces for p in s.get("rim") or s["profile_y"]] + vertices
    size = max((max(p[k] for p in points) - min(p[k] for p in points) for k in range(3)), default=0.0)
    tol = max(REL_TOL * size, 1e-12)
    rays = (viz.get("layout") or {}).get("rays") or []
    first_field = min((r["field"] for r in rays), default=None)
    for n in _candidates(surfaces, vertices):
        c = _dot(n, vertices[0])
        if not _in_plane(vertices, n, c, tol):
            continue
        profiles = {}
        for s in surfaces:
            key = next((k for k in ("profile_y", "profile_x") if _in_plane(s[k], n, c, tol)), None)
            if key is None:
                break
            profiles[s["index"]] = key
        else:
            fan = None
            for zero in ("px", "py"):
                traced = [r for r in rays if r["field"] == first_field and r[zero] == 0]
                if traced and all(_in_plane(r["points"], n, c, tol) for r in traced):
                    fan = zero
                    break
            if rays and fan is None:
                continue
            ref = AXES["z"] if abs(n[2]) < 0.9 else min(AXES["x"], AXES["y"], key=lambda a: abs(_dot(a, n)))
            u = _unit(_sub(ref, tuple(_dot(ref, n) * x for x in n)))
            v = _unit(_cross(n, u))
            if max(v, key=abs) < 0:
                v = (-v[0], -v[1], -v[2])
            u, u_name = _name(u, "u")
            v, v_name = _name(v, "v")
            return {"normal": list(n), "offset": c, "u": list(u), "v": list(v), "u_name": u_name, "v_name": v_name,
                    "profiles": profiles, "fan": fan or "px"}
    return None
