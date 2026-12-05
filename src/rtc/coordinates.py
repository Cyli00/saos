"""在编辑器的全局三断点表示与相邻面局部断点表示间转换。"""

from __future__ import annotations

from itertools import groupby
import math

import numpy as np

from . import geometry, zmx


def _angles(rotation, reverse):
    r = rotation.T if reverse else rotation
    cy = math.hypot(r[0, 0], r[0, 1])
    y = math.atan2(r[0, 2], cy)
    if cy > 2e-14:
        x = math.atan2(-r[1, 2], r[2, 2])
        z = math.atan2(-r[0, 1], r[0, 0])
    else:
        x, z = math.atan2(r[2, 1], r[1, 1]), 0.
    return np.rad2deg([x, y, z]) * (-1 if reverse else 1)


def _set_break(surface, matrix, reverse):
    rotation, shift = matrix[:3, :3], matrix[:3, 3]
    if reverse:
        dx, dy, distance = rotation.T @ shift
    else:
        axis = rotation[:, 2]
        if abs(axis[2]) <= 2e-14:
            if abs(shift[2]) > 1e-12:
                raise NotImplementedError("a perpendicular forward break cannot represent this axial displacement")
            distance = 0.
        else:
            distance = shift[2] / axis[2]
        dx, dy = (shift - distance * axis)[:2]
    surface.params.update(enumerate((float(v) for v in (dx, dy, *_angles(rotation, reverse), int(reverse))), 1))
    surface.thickness = float(distance)
    surface.variable_params.difference_update(range(1, 7))
    surface.solves.pop("thickness", None)
    surface.solve_thickness = 0
    surface.raw.pop("VDSZ", None)
    for k in range(1, 7):
        surface.solves.pop(f"par{k}", None)


def _frames(lens):
    frame = np.eye(4)
    vertices, arrivals = [], []
    for surface in lens.surfaces:
        arrivals.append(frame)
        if surface.type == "COORDBRK":
            record = surface.raw.get("SCBD", "").split()
            if record:
                reference = int(record[3])
                target = arrivals[reference] if lens.surfaces[reference].type == "COORDBRK" else vertices[reference]
                _set_break(surface, geometry.inverse_pose(frame) @ target, True)
            before = zmx.TiltDecenter(*(surface.params.get(i, 0.) for i in range(1, 6)),
                                      order=int(bool(surface.params.get(6))))
        else:
            before = surface.before
        tilt = geometry.transform(before)
        vertex = frame @ tilt
        vertices.append(vertex)
        after = geometry.inverse_pose(tilt) if surface.reverse_after else geometry.transform(surface.after)
        frame = vertex @ after
        if math.isfinite(surface.thickness):
            frame[:3, 3] += frame[:3, 2] * surface.thickness
    return arrivals, vertices


def refresh_coordinate_returns(lens):
    """原地更新返回参考面的断点，其 ZMX 参数及厚度随前序面位姿联动。"""
    if any("SCBD" in s.raw for s in lens.surfaces):
        _frames(lens)


def _groups(lens, first, last):
    from .tools import _copy, _range

    _range(lens, first, last)
    if lens.surfaces[first].type == "COORDBRK" or lens.surfaces[last].type == "COORDBRK":
        raise ValueError("the first and last surfaces must not be coordinate breaks")
    result = _copy(lens, groups=True)
    groups = [list(g) for is_break, g in groupby(range(first, last + 1), key=lambda i: lens.surfaces[i].type == "COORDBRK")
              if is_break]
    return result, groups


def _editable(lens, groups, first, last, absolute):
    breaks = {i for group in groups for i in group}
    for row in lens.mce:
        if row.surface in breaks and row.op in ("PRAM", "THIC", "IGNR") or (
                absolute and first <= row.surface <= last and row.op in ("THIC", "IGNR")):
            raise NotImplementedError(f"coordinate conversion with a {row.op} configuration row on surface {row.surface}")
    for i in breaks:
        surface = lens.surfaces[i]
        if (surface.is_stop or surface.material or surface.aperture_code or surface.coating or surface.before
                or surface.after or surface.reverse_after):
            raise NotImplementedError(f"optical data on coordinate break {i}")


def _install(lens, groups, generated):
    from .tools import _indices, remap_surface_references

    mapping, rows = {}, []
    replacements = {group[0]: new for group, new in zip(groups, generated, strict=True)}
    removed = {i for group in groups for i in group[1:]}
    for row in lens.surfaces:
        if row.index not in removed:
            mapping[row.index] = len(rows)
            rows.extend(replacements.get(row.index, (row,)))
    remap_surface_references(lens, mapping)
    lens.surfaces = rows
    _indices(lens)


def label_surfaces(lens):
    """为未编号的面分配原生 SLAB 标签，返回最大的标签值。"""
    highest = max((int(s.raw.get("SLAB", "SLAB 0").split()[1]) for s in lens.surfaces), default=0)
    for s in (*lens.surfaces[1:], lens.surfaces[0]):
        if "SLAB" not in s.raw:
            highest += 1
            s.raw["SLAB"] = f"SLAB {highest}"
    return highest


def local_to_global(lens, first, last, reference):
    """将选区断点改为返回参考面、三轴位移及倾斜三个断点。面号从物面 0 起。"""
    from .tools import new_surface

    result, groups = _groups(lens, first, last)
    if not 0 <= reference <= first:
        raise ValueError("the reference surface must be at or before the first selected surface")
    if reference == 0 and not math.isfinite(lens.surfaces[0].thickness):
        raise ValueError("the object reference surface is at infinity")
    if not groups:
        return result
    _editable(result, groups, first, last, True)
    arrivals, vertices = _frames(result)
    anchor = arrivals[reference] if result.surfaces[reference].type == "COORDBRK" else vertices[reference]
    highest = label_surfaces(result)
    generated = []
    for group in groups:
        head = result.surfaces[group[0]]
        returning = geometry.inverse_pose(arrivals[group[0]]) @ anchor
        placement = geometry.inverse_pose(anchor) @ arrivals[group[-1] + 1]
        head.comment = f"Return to {reference}"
        _set_break(head, returning, True)
        head.raw["SCBD"] = f"SCBD 3 3 {reference}"
        tilt = new_surface(result, "COORDBRK", "Tilt")
        shift = new_surface(result, "COORDBRK", "Decenter")
        for s in (tilt, shift):
            highest += 1
            s.raw["SLAB"] = f"SLAB {highest}"
            for key in ("FIMP", "HIDE", "MIRR", "POPS"):
                if key in head.raw:
                    s.raw[key] = head.raw[key]
        translation = np.eye(4)
        translation[:3, 3] = placement[:3, 3]
        _set_break(shift, translation, False)
        rotation = np.eye(4)
        rotation[:3, :3] = placement[:3, :3]
        _set_break(tilt, rotation, False)
        generated.append((head, shift, tilt))
    _install(result, groups, generated)
    return result


def global_to_local(lens, first, last, order="Forward"):
    """将各组连续断点合并为一个局部断点，顺序取 Forward（先偏心）或 Reverse（先旋转）。"""
    result, groups = _groups(lens, first, last)
    if order.lower() not in ("forward", "reverse"):
        raise ValueError("expected Forward or Reverse order")
    groups = [group for group in groups if len(group) > 1]
    if not groups:
        return result
    _editable(result, groups, first, last, False)
    arrivals, _ = _frames(result)
    generated = []
    for group in groups:
        head = result.surfaces[group[0]]
        head.raw.pop("SCBD", None)
        head.comment = "Local"
        _set_break(head, geometry.inverse_pose(arrivals[group[0]]) @ arrivals[group[-1] + 1], order.lower() == "reverse")
        generated.append((head,))
    _install(result, groups, generated)
    return result


def _tilt_about_pivot(lens, first, last, pose, pivot, global_coordinates):
    from . import solves
    from .tools import _copy, _indices, new_surface, remap_surface_references, transfer_gap, tilt_decenter_elements, update_editor

    result = _copy(lens)
    offset = np.asarray(pivot, dtype=float)
    if offset.shape != (3,) or not np.isfinite(offset).all():
        raise ValueError("the pivot requires three finite coordinates")
    if global_coordinates:
        _, vertices = _frames(result)
        local = geometry.inverse_pose(vertices[first]) @ vertices[lens.global_reference]
        offset = local[:3, :3] @ offset + local[:3, 3]
    if not np.any(offset):
        return tilt_decenter_elements(lens, first, last, *pose.values())
    highest = label_surfaces(result)
    remap_surface_references(result, {i: i + 3 * (i >= first) + 3 * (i > last) for i in range(len(result.surfaces))})
    pivot_return = new_surface(result, "COORDBRK", "Pivot Point:return")
    tilt = new_surface(result, "COORDBRK", "Element Tilt")
    start = new_surface(result, "COORDBRK", "Pivot Point")
    propagate = new_surface(result, comment="Dummy: Propagate to next surface")
    move = new_surface(result, comment="Dummy: Move to end of group")
    end = new_surface(result, "COORDBRK", "Element Tilt:return")
    for n, surface in enumerate((pivot_return, tilt, start, propagate, move, end), highest + 1):
        surface.raw["SLAB"] = f"SLAB {n}"
        for key in ("FIMP", "HIDE", "MIRR", "POPS"):
            if key in result.surfaces[0].raw:
                surface.raw[key] = result.surfaces[0].raw[key]
    for surface in (start, pivot_return):
        surface.raw["HIDE"] = "HIDE 0 0 0 2 0 0 0 0 0 0 0 0"
    for surface in (move, propagate):
        surface.raw["HIDE"] = "HIDE 0 0 1 0 0 0 0 1 0 0 0 0"
    pivot_pose = zmx.TiltDecenter(*offset[:2])
    start.params = dict(enumerate((*pivot_pose.values(), 0.), 1))
    start.thickness = float(offset[2])
    tilt.params = dict(enumerate((*pose.values(), 0.), 1))
    tilt.thickness = -start.thickness
    tilt.solves["thickness"] = solves.Solve("SurfacePickup", reference=first, scale=-1.)
    pivot_return.params = dict(enumerate((*pivot_pose.reverse().values(), 1.), 1))
    pivot_return.solves = {f"par{k}": solves.Solve("SurfacePickup", reference=first, scale=-1.) for k in (1, 2)}
    rear = result.surfaces[last]
    transfer_gap(rear, propagate)
    rear.thickness = -sum(s.thickness for s in result.surfaces[first:last])
    rear.solves["thickness"] = solves.Solve("Position", reference=first + 3)
    for dummy in (move, propagate):
        dummy.material = rear.material
        dummy.solves["material"] = solves.Solve("SurfacePickup", reference=last + 3)
    move.thickness = -rear.thickness
    move.solves["thickness"] = solves.Solve("SurfacePickup", reference=last + 3, scale=-1.)
    end.raw["SCBD"] = f"SCBD 3 3 {first}"
    result.surfaces[last + 1:last + 1] = [end, move, propagate]
    result.surfaces[first:first] = [start, tilt, pivot_return]
    _indices(result)
    refresh_coordinate_returns(result)
    update_editor(result)
    return result
