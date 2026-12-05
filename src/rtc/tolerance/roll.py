"""以球心为轴心、以对面通光孔径两侧轴向跳动之差为输入的滚动公差。"""

import copy
import math

from scipy.spatial.transform import Rotation

from ..solves import Solve
from ..tools import transfer_gap, update_editor
from ..zmx import Surface
from .references import remap_references


def _rotation(tir, aperture, radius, distance, azimuth):
    half = tir / 2
    chord = math.hypot(aperture, half)
    if aperture <= 0 or chord > abs(radius) or not distance:
        raise ValueError("invalid read aperture, runout, or concentric roll surfaces")
    transverse = half * math.copysign(math.sqrt(radius**2 - chord**2), radius) / chord
    if abs(transverse) > abs(distance):
        raise ValueError("runout exceeds the range of the rolled read surface")
    theta = math.asin(transverse / distance)
    azimuth = math.radians(azimuth)
    rotvec = [-theta * math.sin(azimuth), theta * math.cos(azimuth), 0.]
    return Rotation.from_rotvec(rotvec).as_euler("XYZ", degrees=True)


def roll_layout(count, row):
    before = 3 if row.int3 == row.int1 else 2
    positions = {i: i + before * (i >= row.int1) + (5-before) * (i > row.int2) for i in range(count)}
    gaps = positions.copy()
    gaps[row.int2] += 5-before
    return positions, gaps


def _rolled(lens, row, tir, aperture, azimuth):
    first, last, pivot = row.int1, row.int2, row.int3
    front = pivot == first
    group = lens.surfaces[first:last + 1]
    read = group[-1] if front else group[0]
    span = sum(s.thickness for s in group[:-1])
    pivot_z = lens.surface(pivot).radius + (0. if front else span)
    read_center = read.radius + (span if front else 0.)
    turns = _rotation(tir, aperture, read.radius, pivot_z - read_center, azimuth)
    result = copy.deepcopy(lens)
    mapping, gaps = roll_layout(len(lens.surfaces), row)
    remap_references(result, mapping, gaps)
    rear = result.surfaces[last]
    duplicate = copy.deepcopy(result.surface(pivot))
    duplicate.comment = result.surface(pivot).comment = "Roll Surface"
    duplicate.is_stop = False
    pivot_point = Surface(-1, comment="Pivot Point", thickness=pivot_z)
    entry = Surface(-1, type="COORDBRK", comment=f"+{row.op} {first} {last}", thickness=-pivot_z)
    exit_break = Surface(-1, type="COORDBRK", comment=f"-{row.op} {first} {last}")
    dummy = Surface(-1, comment="Dummy")
    dummy.material = rear.material
    last_new = mapping[last]
    entry_index = mapping[first] - 1
    if front:
        duplicate.thickness = 0.
        duplicate.solve_thickness = 0
        duplicate.solves.pop("thickness", None)
        pivot_point.material = duplicate.material
        pivot_point.solves["material"] = Solve("SurfacePickup", reference=first)
        dummy.thickness = rear.thickness
    else:
        pivot_point.material = result.surface(first - 1).material
        transfer_gap(rear, duplicate)
    rear.thickness = pivot_z - span
    rear.solves["thickness"] = Solve("Position", reference=entry_index)
    rear.solve_thickness = 0
    exit_break.thickness = -rear.thickness
    entry.params = dict(enumerate((0., 0., *turns, 0.), 1))
    exit_break.params = dict(enumerate((0., 0., *(-turns), 1.), 1))
    exit_break.solves = {f"par{k}": Solve("SurfacePickup", reference=entry_index, scale=-1.) for k in range(1, 6)}
    exit_break.solves["thickness"] = Solve("SurfacePickup", reference=last_new, scale=-1.)
    entry.solves["thickness"] = Solve("SurfacePickup", reference=entry_index - 1, scale=-1.)
    dummy.solves["material"] = Solve("SurfacePickup", reference=last_new)
    before = ([duplicate] if front else []) + [pivot_point, entry]
    after = [exit_break, dummy] + ([] if front else [duplicate])
    uid = max(int(result.raw.get("LUID", "LUID 0").split()[1]),
              *(int(s.raw.get("SSID", "SSID 0").split()[1]) for s in result.surfaces))
    for uid, surface in enumerate(before + after, uid + 1):
        surface.raw["SSID"] = f"SSID {uid}"
        surface.raw.pop("SLAB", None)
    result.raw["LUID"] = f"LUID {uid}"
    result.surfaces[last + 1:last + 1] = after
    result.surfaces[first:first] = before
    for i, surface in enumerate(result.surfaces):
        surface.index = i
    update_editor(result)
    return result, mapping[read.index]


def roll(lens, row, value, *, angle=None):
    """球面组的 TRLX、TRLY、TRLR；value 为 mm，径向方位角以 +X 为 0°，灵敏度取 +Y。

    最大端点使用同一行最小端点求解后的读面半口径。给出 angle 表示独立的 Monte Carlo 扰动。
    """
    first, last, pivot = row.int1, row.int2, row.int3
    if row.op not in ("TRLX", "TRLY", "TRLR") or not (1 <= first < last < len(lens.surfaces)-1 and pivot in (first, last)):
        raise ValueError("roll requires a physical surface group and an endpoint pivot")
    if not math.isfinite(value) or (angle is not None and not math.isfinite(angle)):
        raise ValueError("runout and azimuth must be finite")
    if row.op == "TRLR" and (value < 0 or row.minimum < 0):
        raise ValueError("radial runout must be nonnegative")
    group = lens.surfaces[first:last + 1]
    if lens.units.upper() != "MM" or any(s.before or s.after or s.type == "COORDBRK" or s.mirror for s in group):
        raise NotImplementedError("roll requires coaxial transmissive surfaces in millimetres")
    if any(s.type != "STANDARD" or s.conic or not s.curvature for s in (group[0], group[-1])):
        raise NotImplementedError("roll requires spherical pivot and read surfaces")
    read = group[-1] if pivot == first else group[0]
    if read.aperture_code not in (0, 1, 10) or read.ap_dx or read.ap_dy:
        raise NotImplementedError("roll requires a centered circular read aperture")
    azimuth = 0. if row.op == "TRLX" else 90.
    if angle is not None and row.op == "TRLR":
        azimuth = angle
    aperture = read.semi_diameter
    if angle is None and value == row.maximum and row.minimum != value and row.minimum != 0:
        minimum, read_index = _rolled(lens, row, row.minimum, aperture, azimuth)
        aperture = minimum.surface(read_index).semi_diameter
    return _rolled(lens, row, value, aperture, azimuth)[0]
