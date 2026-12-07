from __future__ import annotations

import math
from typing import Any

RINGS = 4
SPOKES = 16
TOL = 1e-4


def aperture(spec: dict[str, Any] | None, sd: float) -> dict[str, Any]:
    spec = spec or {}
    kind = str(spec.get("type", ""))
    dx, dy = float(spec.get("ApertureXDecenter") or 0.0), float(spec.get("ApertureYDecenter") or 0.0)
    if "RectangularAperture" in kind and spec.get("XHalfWidth") and spec.get("YHalfWidth"):
        return {"shape": "rect", "hx": float(spec["XHalfWidth"]), "hy": float(spec["YHalfWidth"]), "dx": dx, "dy": dy, "rmin": 0.0, "explicit": True}
    if "EllipticalAperture" in kind and spec.get("XHalfWidth") and spec.get("YHalfWidth"):
        return {"shape": "ellipse", "hx": float(spec["XHalfWidth"]), "hy": float(spec["YHalfWidth"]), "dx": dx, "dy": dy, "rmin": 0.0, "explicit": True}
    if "CircularAperture" in kind and spec.get("MaximumRadius"):
        r = float(spec["MaximumRadius"])
        return {"shape": "circle", "hx": r, "hy": r, "dx": dx, "dy": dy, "rmin": 0.0, "explicit": True}
    return {"shape": "circle", "hx": sd, "hy": sd, "dx": 0.0, "dy": 0.0, "rmin": 0.0, "explicit": False}


def obscuration_paths(spec: dict[str, Any] | None, sd: float) -> dict[str, list]:
    spec = spec or {}
    kind = str(spec.get("type", ""))
    dx, dy = float(spec.get("ApertureXDecenter") or 0), float(spec.get("ApertureYDecenter") or 0)
    regions = []

    def boundary(shape, hx, hy):
        if hx <= 0 or hy <= 0:
            return []
        return outline({"shape": shape, "hx": hx, "hy": hy, "dx": dx, "dy": dy}, 64)

    if "CircularObscuration" in kind:
        outer = boundary("circle", float(spec.get("MaximumRadius") or 0), float(spec.get("MaximumRadius") or 0))
        inner = boundary("circle", float(spec.get("MinimumRadius") or 0), float(spec.get("MinimumRadius") or 0))
        regions = [[p for p in (outer, inner) if p]]
    elif "CircularAperture" in kind:
        inner = float(spec.get("MinimumRadius") or 0)
        regions = [[boundary("circle", inner, inner)]] if inner > 0 else []
    elif "Obscuration" in kind and ("Rectangular" in kind or "Elliptical" in kind):
        shape = "rect" if "Rectangular" in kind else "ellipse"
        regions = [[boundary(shape, float(spec.get("XHalfWidth") or 0), float(spec.get("YHalfWidth") or 0))]]
    elif "Spider" in kind:
        count = int(spec.get("NumberOfArms") or 0)
        half = abs(float(spec.get("WidthOfArms") or 0)) / 2
        if count > 1024:
            raise ValueError("蜘蛛显示最多支持 1024 条臂")
        for k in range(count):
            a = -2 * math.pi * k / count
            c, s = math.cos(a), math.sin(a)
            points = [(dx + c * x - s * y, dy + s * x + c * y)
                      for x, y in ((0, -half), (2 * sd, -half), (2 * sd, half), (0, half), (0, -half))]
            regions.append([points])
    result = {"rim": [], "profile_x": [], "profile_y": []}
    if sd <= 0:
        return result

    def clipped_segment(a, b):
        vx, vy = b[0] - a[0], b[1] - a[1]
        length = vx * vx + vy * vy
        if length == 0:
            return None
        dot = a[0] * vx + a[1] * vy
        disc = dot * dot - length * (a[0] ** 2 + a[1] ** 2 - sd * sd)
        if disc < 0:
            return None
        root = math.sqrt(disc)
        lo, hi = max(0.0, (-dot - root) / length), min(1.0, (-dot + root) / length)
        return [(a[0] + t * vx, a[1] + t * vy) for t in (lo, hi)] if hi > lo else None

    for contours in regions:
        for contour in contours:
            for a, b in zip(contour, contour[1:]):
                segment = clipped_segment(a, b)
                if segment:
                    result["rim"].append(segment)
        for axis, key in ((0, "profile_y"), (1, "profile_x")):
            crossings = []
            for contour in contours:
                for a, b in zip(contour, contour[1:]):
                    if (a[axis] <= 0 < b[axis]) or (b[axis] <= 0 < a[axis]):
                        t = -a[axis] / (b[axis] - a[axis])
                        crossings.append(a[1 - axis] + t * (b[1 - axis] - a[1 - axis]))
            crossings.sort()
            for lo, hi in zip(crossings[::2], crossings[1::2]):
                lo, hi = max(lo, -sd), min(hi, sd)
                if hi > lo:
                    result[key].append([(0.0, p) if axis == 0 else (p, 0.0)
                                        for p in (lo + (hi - lo) * k / 20 for k in range(21))])
    return result


def extent(ap: dict[str, Any]) -> float:
    if ap["shape"] == "rect":
        return math.hypot(ap["hx"] + abs(ap["dx"]), ap["hy"] + abs(ap["dy"]))
    return max(ap["hx"], ap["hy"]) + math.hypot(ap["dx"], ap["dy"])


def inside(ap: dict[str, Any], x: float, y: float) -> bool:
    u, v = x - ap["dx"], y - ap["dy"]
    eps = 1e-9 * max(ap["hx"], ap["hy"])
    if ap["shape"] == "rect":
        return abs(u) <= ap["hx"] + eps and abs(v) <= ap["hy"] + eps
    if ap["shape"] == "ellipse":
        return (u / ap["hx"]) ** 2 + (v / ap["hy"]) ** 2 <= 1 + 1e-9
    r = math.hypot(u, v)
    return ap["rmin"] - eps <= r <= ap["hx"] + eps


def outline(ap: dict[str, Any], n: int = 32) -> list[tuple[float, float]]:
    out = []
    for k in range(n + 1):
        a = 2 * math.pi * k / n
        c, sn = math.cos(a), math.sin(a)
        if ap["shape"] == "rect":
            t = min(ap["hx"] / abs(c) if abs(c) > 1e-12 else math.inf, ap["hy"] / abs(sn) if abs(sn) > 1e-12 else math.inf)
            out.append((ap["dx"] + t * c, ap["dy"] + t * sn))
        else:
            out.append((ap["dx"] + ap["hx"] * c, ap["dy"] + ap["hy"] * sn))
    return out


def chord(ap: dict[str, Any], axis: str) -> tuple[float, float, float]:
    across, along = ("dx", "dy") if axis == "y" else ("dy", "dx")
    half_across, half_along = (ap["hx"], ap["hy"]) if axis == "y" else (ap["hy"], ap["hx"])
    at = 0.0 if abs(ap[across]) <= half_across else ap[across]
    u = (at - ap[across]) / half_across
    half = half_along if ap["shape"] == "rect" else half_along * math.sqrt(max(0.0, 1 - u * u))
    return ap[along] - half, ap[along] + half, at


def fill_outside(points: list[tuple[float, float]], sags: list[float | None], ap: dict[str, Any]) -> list[float | None]:
    out = list(sags)
    for i, ((x, y), v) in enumerate(zip(points, out)):
        if v is None and i > 0 and not inside(ap, x, y):
            out[i] = out[i - SPOKES] if i > SPOKES else out[0]
    return out


def fill_beyond(points: list[tuple[float, float]], sags: list[float | None], clear: float) -> list[float | None]:
    out = list(sags)
    for i, ((x, y), v) in enumerate(zip(points, out)):
        if v is None and i > 0 and math.hypot(x, y) > clear:
            out[i] = out[i - SPOKES] if i > SPOKES else out[0]
    return out


def polar_points(sd: float) -> list[tuple[float, float]]:
    out = [(0.0, 0.0)]
    for k in range(1, RINGS + 1):
        r = sd * k / RINGS
        out += [(r * math.cos(2 * math.pi * m / SPOKES), r * math.sin(2 * math.pi * m / SPOKES)) for m in range(SPOKES)]
    return out


def _to_global(s: dict[str, Any], x: float, y: float, z: float) -> tuple[float, float, float]:
    r, o = s["rot"], s["off"]
    return (r[0] * x + r[1] * y + r[2] * z + o[0], r[3] * x + r[4] * y + r[5] * z + o[1], r[6] * x + r[7] * y + r[8] * z + o[2])


def _to_local(s: dict[str, Any], p: tuple[float, float, float]) -> tuple[float, float, float]:
    r, o = s["rot"], s["off"]
    d = (p[0] - o[0], p[1] - o[1], p[2] - o[2])
    return (r[0] * d[0] + r[3] * d[1] + r[6] * d[2], r[1] * d[0] + r[4] * d[1] + r[7] * d[2], r[2] * d[0] + r[5] * d[1] + r[8] * d[2])


def _sag_at(s: dict[str, Any], x: float, y: float) -> float | None:
    sd, sags = s["sd"], s["sags"]
    r = math.hypot(x, y)
    if r > sd * (1 + 1e-9) or ("ap" in s and not inside(s["ap"], x, y)):
        return None
    u = min(r / sd, 1.0) * RINGS
    k = min(int(u), RINGS - 1)
    fr = u - k
    v = (math.atan2(y, x) % (2 * math.pi)) / (2 * math.pi) * SPOKES
    m = int(v) % SPOKES
    ft = v - int(v)

    def ring(kk: int, mm: int) -> float:
        return sags[0] if kk == 0 else sags[1 + (kk - 1) * SPOKES + mm % SPOKES]

    inner = ring(k, m) * (1 - ft) + ring(k, m + 1) * ft
    outer = ring(k + 1, m) * (1 - ft) + ring(k + 1, m + 1) * ft
    return inner * (1 - fr) + outer * fr


def _points(s: dict[str, Any]) -> list[tuple[float, float, float]]:
    if "global" not in s:
        ap = s.get("ap")
        s["global"] = [_to_global(s, x, y, z) for (x, y), z in zip(polar_points(s["sd"]), s["sags"]) if ap is None or inside(ap, x, y)]
    return s["global"]


def _signed(s: dict[str, Any], p: tuple[float, float, float]) -> float | None:
    x, y, z = _to_local(s, p)
    sag = _sag_at(s, x, y)
    return None if sag is None else z - sag


def _near(a: dict[str, Any], b: dict[str, Any]) -> bool:
    reach = a["sd"] + b["sd"] + max(map(abs, a["sags"])) + max(map(abs, b["sags"])) + TOL
    return math.dist(a["off"], b["off"]) <= reach


def crossings(surfaces: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    bounds = [s for s in surfaces if s.get("boundary") and not (s.get("in_glass_mirror") and not (s.get("ap") or {}).get("explicit"))]
    for i, a in enumerate(bounds):
        for b in bounds[i + 1:]:
            if not _near(a, b):
                continue
            depth = 0.0
            for one, other in ((a, b), (b, a)):
                d = [v for v in (_signed(one, p) for p in _points(other)) if v is not None]
                if d and max(d) > TOL and min(d) < -TOL:
                    depth = max(depth, min(max(d), -min(d)))
            if depth:
                out.append({"surfaces": [a["index"], b["index"]], "comments": [a.get("comment", ""), b.get("comment", "")], "depth": depth})
    return out


def elements(surfaces: list[dict[str, Any]]) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    out = []
    bounds = [s for s in surfaces if s.get("boundary")]
    for front, back in zip(bounds, bounds[1:]):
        material = (front.get("material") or "").upper()
        if material and material != "MIRROR" and (back.get("material") or "").upper() != "MIRROR" and front.get("sd") and back.get("sd"):
            out.append((front, back))
    return out


def _inside(element: tuple[dict[str, Any], dict[str, Any]], p: tuple[float, float, float]) -> bool:
    front, back = element
    df, db = _signed(front, p), _signed(back, p)
    if df is None or db is None:
        return False
    sf = _signed(front, tuple(back["off"]))
    sb = _signed(back, tuple(front["off"]))
    if not sf or not sb:
        return False
    return df * math.copysign(1, sf) > TOL and db * math.copysign(1, sb) > TOL


def overlaps(surfaces: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    els = elements(surfaces)
    for i, e1 in enumerate(els):
        for e2 in els[i + 1:]:
            if {id(s) for s in e1} & {id(s) for s in e2} or not _near(e1[0], e2[0]):
                continue
            hit = sum(_inside(e1, p) for s in e2 for p in _points(s)) + sum(_inside(e2, p) for s in e1 for p in _points(s))
            if hit:
                out.append({"lenses": [[e1[0]["index"], e1[1]["index"]], [e2[0]["index"], e2[1]["index"]]],
                            "comments": [e1[0].get("comment", ""), e2[0].get("comment", "")], "points": hit})
    return out


def mark_boundaries(surfaces: list[dict[str, Any]]) -> None:
    before = ""
    for s in surfaces:
        if "Coordinate" in str(s.get("type", "")):
            s["boundary"] = False
            continue
        after = (s.get("material") or "").upper()
        s["boundary"] = after == "MIRROR" or after != before
        s["in_glass_mirror"] = after == "MIRROR" and before not in ("", "AIR")
        if after != "MIRROR":
            before = after


def part_radii(surfaces: list[dict[str, Any]]) -> dict[int, float]:
    mark_boundaries(surfaces)
    drawable = [s for s in surfaces if "clear" in s]
    explicit = {s["index"] for s in drawable if (s.get("ap") or {}).get("explicit")}
    radius = {s["index"]: s["clear"] if s["index"] in explicit else max(s["clear"], s.get("edge") or 0.0) for s in drawable}
    for front, back in elements([dict(s, sd=s["clear"]) for s in drawable]):
        a, b = front["index"], back["index"]
        if a in explicit or b in explicit:
            continue
        outer = max(radius[a], radius[b])
        radius[a] = max(radius[a], outer)
        radius[b] = max(radius[b], outer)
    return radius


def clearances(surfaces: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    bounds = [s for s in surfaces if s.get("boundary")]
    for a, b in zip(bounds, bounds[1:]):
        if "MIRROR" in ((a.get("material") or "").upper(), (b.get("material") or "").upper()) or not _near(a, b):
            continue
        toward = _signed(a, tuple(b["off"]))
        sign = math.copysign(1.0, toward) if toward else 1.0
        best = None
        for p in _points(b):
            d = _signed(a, p)
            if d is None:
                continue
            x, y, _ = _to_local(a, p)
            if best is None or d * sign < best[0]:
                best = (d * sign, math.hypot(x, y))
        if best is not None:
            medium = (a.get("material") or "").upper() or "AIR"
            out.append({"surfaces": [a["index"], b["index"]], "comments": [a.get("comment", ""), b.get("comment", "")],
                        "medium": medium, "glass": medium != "AIR", "min": best[0], "radius": best[1], "outer": max(a["sd"], b["sd"])})
    return out


def summary(clash: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {"crossings": clash.get("crossings") or [], "overlaps": clash.get("overlaps") or [],
                           "edges_from_clear": clash.get("edges_from_clear")}
    for glass, name in ((True, "thinnest_glass"), (False, "smallest_air_gap")):
        rows = [c for c in clash.get("clearances") or [] if bool(c.get("glass")) == glass]
        if rows:
            c = min(rows, key=lambda r: r["min"])
            out[name] = {k: c[k] for k in ("surfaces", "min", "radius", "outer")}
    return out


def merge_configurations(results: list[dict[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {"crossings": [], "overlaps": [], "configurations": len(results), "tolerance": TOL}
    gaps: dict[tuple[int, ...], dict[str, Any]] = {}
    lenses: dict[tuple[int, ...], dict[str, Any]] = {}
    radii: dict[int, float] = {}
    for c, r in enumerate(results, start=1):
        out["crossings"] += [{**x, "configuration": c} for x in r.get("crossings") or []]
        out["overlaps"] += [{**x, "configuration": c} for x in r.get("overlaps") or []]
        for gap in r.get("clearances") or []:
            key = tuple(gap["surfaces"])
            if key not in gaps or gap["min"] < gaps[key]["min"]:
                gaps[key] = {**gap, "configuration": c}
        for e in r.get("lenses") or []:
            key = tuple(e["surfaces"])
            old = lenses.get(key)
            lenses[key] = e if old is None else {**e, "clear": max(e["clear"], old["clear"]), "outer": max(e["outer"], old["outer"])}
        for idx, rad in (r.get("part_radii") or {}).items():
            k = int(idx)
            radii[k] = max(radii.get(k, 0.0), float(rad))
    out["clearances"] = list(gaps.values())
    out["lenses"] = list(lenses.values())
    out["part_radii"] = radii
    out["edges_from_clear"] = bool(out["lenses"]) and all(e["outer"] <= e["clear"] + TOL for e in out["lenses"])
    return out


def _nsc_circle(r: float, z: float, n: int = 32, ry: float | None = None) -> list[list[float]]:
    ry = r if ry is None else ry
    return [[r * math.cos(2 * math.pi * k / n), ry * math.sin(2 * math.pi * k / n), z] for k in range(n + 1)]


def _nsc_rect(hx: float, hy: float, z: float) -> list[list[float]]:
    return [[-hx, -hy, z], [hx, -hy, z], [hx, hy, z], [-hx, hy, z], [-hx, -hy, z]]


def object_outline(item: dict[str, Any]) -> dict[str, Any] | None:
    p = {str(q["name"]).strip().lower(): q["value"] for q in item["params"] if isinstance(q["value"], (int, float))}
    t = item["type"]
    if t in ("CylinderVolume", "CylinderPipe", "Cylinder2Volume", "Cylinder2Pipe"):
        rf, length, rb = p.get("front r", 0.0), p.get("z length", 0.0), p.get("back r", p.get("front r", 0.0))
        edges = [_nsc_circle(rf, 0.0), _nsc_circle(rb, length)] + [[[rf * c, rf * s, 0.0], [rb * c, rb * s, length]] for c, s in ((1, 0), (0, 1), (-1, 0), (0, -1))]
        section = [[[0.0, -rf, 0.0], [0.0, rf, 0.0], [0.0, rb, length], [0.0, -rb, length], [0.0, -rf, 0.0]]]
        return {"edges": edges, "section": section, "closed": True}
    if t in ("RectangularVolume", "DetectorVolume"):
        if t == "DetectorVolume":
            hx, hy, hz = p.get("x half width", 0.0), p.get("y half width", 0.0), p.get("z half width", 0.0)
            z0, z1, hx2, hy2 = -hz, hz, hx, hy
        else:
            hx, hy, z1 = p.get("x1 half width", 0.0), p.get("y1 half width", 0.0), p.get("z length", 0.0)
            hx2, hy2, z0 = p.get("x2 half width", hx), p.get("y2 half width", hy), 0.0
        front, back = _nsc_rect(hx, hy, z0), _nsc_rect(hx2, hy2, z1)
        edges = [front, back] + [[a, b] for a, b in zip(front[:4], back[:4])]
        section = [[[0.0, -hy, z0], [0.0, hy, z0], [0.0, hy2, z1], [0.0, -hy2, z1], [0.0, -hy, z0]]]
        return {"edges": edges, "section": section, "closed": True}
    if t in ("SourceVolumeCylindrical", "SourceVolumeRectangular", "SourceVolumeElliptical"):
        hx, hy, hz = p.get("x half width", 0.0), p.get("y half width", 0.0), p.get("z half width", 0.0)
        if t == "SourceVolumeRectangular":
            front, back = _nsc_rect(hx, hy, -hz), _nsc_rect(hx, hy, hz)
            edges = [front, back] + [[a, b] for a, b in zip(front[:4], back[:4])]
        else:
            edges = [_nsc_circle(hx, -hz, ry=hy), _nsc_circle(hx, hz, ry=hy)] + [[[hx * c, hy * s, -hz], [hx * c, hy * s, hz]] for c, s in ((1, 0), (0, 1), (-1, 0), (0, -1))]
        section = [[[0.0, -hy, -hz], [0.0, hy, -hz], [0.0, hy, hz], [0.0, -hy, hz], [0.0, -hy, -hz]]]
        return {"edges": edges, "section": section, "closed": True}
    if t in ("DetectorRectangle", "SourceRectangle", "Rectangle"):
        hx, hy = p.get("x half width", 0.0), p.get("y half width", 0.0)
        return {"edges": [_nsc_rect(hx, hy, 0.0)], "section": [[[0.0, -hy, 0.0], [0.0, hy, 0.0]]], "closed": False}
    if t in ("SourcePoint", "SourceTwoAngle", "SourceGaussian", "SourceDiode", "SourceEllipse"):
        hx, hy = p.get("x half width", 0.0), p.get("y half width", 0.0)
        if hx or hy:
            return {"edges": [_nsc_rect(hx, hy, 0.0)], "section": [[[0.0, -hy, 0.0], [0.0, hy, 0.0]]], "closed": False}
        return {"edges": [], "section": [], "point": [0.0, 0.0, 0.0], "closed": False}
    return None


def to_global(points: list[list[float]], tf: dict[str, Any]) -> list[list[float]]:
    rot, off = tf["rotation"], tf["offset"]
    return [[rot[0] * x + rot[1] * y + rot[2] * z + off[0], rot[3] * x + rot[4] * y + rot[5] * z + off[1],
             rot[6] * x + rot[7] * y + rot[8] * z + off[2]] for x, y, z in points]


def nsc_overlaps(items: list[dict[str, Any]]) -> dict[str, Any]:
    parents = {it["index"]: it.get("inside_of", 0) for it in items}

    def ancestors(i: int) -> set[int]:
        out: set[int] = set()
        while parents.get(i):
            i = parents[i]
            if i in out:
                break
            out.add(i)
        return out

    boxes, unchecked = {}, []
    for it in items:
        if it["kind"] != "object":
            continue
        shape = object_outline(it)
        if (shape is None or not shape.get("closed") or not it.get("global")) and it.get("mesh_box"):
            lo, hi = it["mesh_box"]
            boxes[it["index"]] = (list(lo), list(hi), it.get("comment", ""))
            continue
        if shape is None or not shape.get("closed") or not it.get("global"):
            unchecked.append(it["index"])
            continue
        pts = [p for e in shape["edges"] for p in to_global(e, it["global"])]
        boxes[it["index"]] = ([min(p[k] for p in pts) for k in range(3)], [max(p[k] for p in pts) for k in range(3)], it.get("comment", ""))
    overlaps = []
    keys = sorted(boxes)
    for n, a in enumerate(keys):
        for b in keys[n + 1:]:
            if a in ancestors(b) or b in ancestors(a):
                continue
            (lo1, hi1, c1), (lo2, hi2, c2) = boxes[a], boxes[b]
            if all(lo1[k] - TOL <= lo2[k] and hi2[k] <= hi1[k] + TOL for k in range(3)):
                continue
            depth = min(min(hi1[k], hi2[k]) - max(lo1[k], lo2[k]) for k in range(3))
            if depth > TOL:
                overlaps.append({"objects": [a, b], "comments": [c1, c2], "depth": depth})
    spill, unchecked_detectors = detector_spill(items)
    return {"mode": "non_sequential", "crossings": [], "overlaps": overlaps, "clearances": [], "lenses": [], "edges_from_clear": False,
            "tolerance": TOL, "method": "bounding boxes of the object outlines (exported meshes for types without one); conservative for tilted or curved objects",
            "unchecked": unchecked, "detector_spill": spill, "detectors_unchecked": unchecked_detectors}


def _local(point: list[float], tf: dict[str, Any]) -> list[float]:
    r, o = tf["rotation"], tf["offset"]
    d = [point[k] - o[k] for k in range(3)]
    return [r[0] * d[0] + r[3] * d[1] + r[6] * d[2], r[1] * d[0] + r[4] * d[1] + r[7] * d[2], r[2] * d[0] + r[5] * d[1] + r[8] * d[2]]


def _in_mesh(tris: list, p: list[float]) -> bool:
    d = (0.5773, 0.5774, 0.5775)
    count = 0
    for a, b, c in tris:
        e1 = [b[i] - a[i] for i in range(3)]
        e2 = [c[i] - a[i] for i in range(3)]
        h = [d[1] * e2[2] - d[2] * e2[1], d[2] * e2[0] - d[0] * e2[2], d[0] * e2[1] - d[1] * e2[0]]
        det = sum(e1[i] * h[i] for i in range(3))
        if abs(det) < 1e-14:
            continue
        s = [p[i] - a[i] for i in range(3)]
        u = sum(s[i] * h[i] for i in range(3)) / det
        if u < 0 or u > 1:
            continue
        q = [s[1] * e1[2] - s[2] * e1[1], s[2] * e1[0] - s[0] * e1[2], s[0] * e1[1] - s[1] * e1[0]]
        v = sum(d[i] * q[i] for i in range(3)) / det
        if v < 0 or u + v > 1:
            continue
        if sum(e2[i] * q[i] for i in range(3)) / det > 0:
            count += 1
    return count % 2 == 1


def _contains(it: dict[str, Any], point: list[float]) -> bool | None:
    p = {str(q["name"]).strip().lower(): q["value"] for q in it.get("params") or [] if isinstance(q["value"], (int, float))}
    t = it["type"]
    if t in ("CylinderVolume", "RectangularVolume", "AnnularVolume") and it.get("global"):
        x, y, z = _local(point, it["global"])
        length = p.get("z length", 0.0)
        if not -TOL <= z <= length + TOL:
            return False
        f = z / length if length else 0.0
        if t == "CylinderVolume":
            rf, rb = p.get("front r", 0.0), p.get("back r", p.get("front r", 0.0))
            return math.hypot(x, y) <= rf + (rb - rf) * f + TOL
        if t == "RectangularVolume":
            hx = p.get("x1 half width", 0.0) + (p.get("x2 half width", p.get("x1 half width", 0.0)) - p.get("x1 half width", 0.0)) * f
            hy = p.get("y1 half width", 0.0) + (p.get("y2 half width", p.get("y1 half width", 0.0)) - p.get("y1 half width", 0.0)) * f
            return abs(x) <= hx + TOL and abs(y) <= hy + TOL

        def lerp(front: str, rear: str) -> float:
            return p.get(front, 0.0) + (p.get(rear, p.get(front, 0.0)) - p.get(front, 0.0)) * f

        ax_min, ay_min = lerp("front x min", "rear x min"), lerp("front y min", "rear y min")
        ax_max, ay_max = lerp("front x max", "rear x max"), lerp("front y max", "rear y max")
        outer = ax_max > 0 and ay_max > 0 and (x / ax_max) ** 2 + (y / ay_max) ** 2 <= 1 + 1e-9
        inner = ax_min > 0 and ay_min > 0 and (x / ax_min) ** 2 + (y / ay_min) ** 2 < 1 - 1e-9
        return outer and not inner
    if it.get("mesh_tris"):
        return _in_mesh(it["mesh_tris"], point)
    return None


def detector_spill(items: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[int]]:
    volumes = [it for it in items if it["kind"] == "object"]
    found, unchecked = [], []
    for det in items:
        if det["kind"] != "detector" or not det.get("global"):
            continue
        shape = object_outline(det)
        if shape is None:
            unchecked.append(det["index"])
            continue
        pts = [q for e in shape["edges"] for q in to_global(e, det["global"])]
        center = to_global([[0.0, 0.0, 0.0]], det["global"])[0]
        holders = []
        unknown = False
        for v in volumes:
            inside = _contains(v, center)
            if inside is None:
                unknown = True
            elif inside:
                holders.append(v)
        if not holders:
            if unknown:
                unchecked.append(det["index"])
            continue
        holder = max(holders, key=lambda v: v["index"])
        absorbers = [v for v in volumes if str(v.get("material", "")).upper() == "ABSORB"]
        for q in pts:
            if _contains(holder, q) is False and not any(_contains(a, q) for a in absorbers):
                found.append({"detector": det["index"], "comment": det.get("comment", ""), "volume": holder["index"],
                              "volume_comment": holder.get("comment", ""), "point": [round(c, 6) for c in q]})
                break
    return found, unchecked


_ROTATIONAL = {"STANDARD", "EVENASPH", "EVENASPHERE", "ODDASPH", "ODDASPHERE"}
_BICONIC = {"BICONIC", "BICONICX", "BICONICZ", "BICONICZERNIKE"}
_TOROIDAL = {"TOROIDAL"}


def _kind(type_name: Any) -> str:
    return str(type_name or "").upper().replace(" ", "").replace("_", "")


def rotational(type_name: Any) -> bool:
    return _kind(type_name) in _ROTATIONAL


def undefined_surfaces(rows: list[dict[str, Any]], param: Any, radii: dict[int, float] | None = None) -> list[dict[str, Any]]:
    radii = {int(k): float(v) for k, v in (radii or {}).items()}
    out = []
    for s in rows[1:-1]:
        kind = _kind(s.get("type"))
        if kind not in _ROTATIONAL | _BICONIC | _TOROIDAL:
            continue
        edge = radii.get(int(s["index"])) or s.get("mech_semi_diameter") or s.get("semi_diameter") or 0.0
        if not edge or not math.isfinite(edge):
            continue
        radius = float(s.get("radius") or math.inf)
        c = 0.0 if not math.isfinite(radius) or radius == 0 else 1.0 / radius
        a = (1.0 + float(s.get("conic") or 0.0)) * c * c
        if kind in _BICONIC:
            rx = float(param(s["index"], 1) or 0.0)
            cx = 0.0 if rx == 0 or not math.isfinite(rx) else 1.0 / rx
            a = max(a, (1.0 + float(param(s["index"], 2) or 0.0)) * cx * cx)
        if a * edge * edge > 1.0 + TOL:
            out.append({"surface": s["index"], "type": s.get("type"), "edge": edge, "defined_to": 1.0 / math.sqrt(a)})
    return out


def interference(surfaces: list[dict[str, Any]]) -> dict[str, Any]:
    mark_boundaries(surfaces)
    usable = [s for s in surfaces if s.get("sd") and s.get("rot") and s.get("sags") and None not in s["sags"]]
    lenses = [{"surfaces": [f["index"], b["index"]], "clear": max(f.get("clear", f["sd"]), b.get("clear", b["sd"])), "outer": max(f["sd"], b["sd"])}
              for f, b in elements(usable)]
    return {"crossings": crossings(usable), "overlaps": overlaps(usable), "clearances": clearances(usable), "lenses": lenses,
            "part_radii": {int(s["index"]): float(s["sd"]) for s in usable},
            "edges_from_clear": bool(lenses) and all(e["outer"] <= e["clear"] + TOL for e in lenses), "tolerance": TOL}


def parts_clash(backend: Any, clash: dict[str, Any] | None = None) -> dict[str, Any] | None:
    from saos.protocol import SaosError

    if clash is None:
        try:
            clash = backend.interference()
        except SaosError:
            return None
    crossings_ = [{k: c[k] for k in ("surfaces", "depth", "configuration") if k in c} for c in clash.get("crossings") or []]
    overlaps_ = [{k: o[k] for k in ("lenses", "points", "objects", "depth", "configuration") if k in o} for o in clash.get("overlaps") or []]
    undefined = undefined_surfaces(backend.surfaces(), lambda i, n: backend.get_param(f"{i}.par{n}"), clash.get("part_radii"))
    if not (crossings_ or overlaps_ or undefined):
        return None
    return {"crossings": crossings_, "overlaps": overlaps_, **({"undefined": undefined} if undefined else {})}
