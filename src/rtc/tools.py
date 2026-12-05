"""顺序镜头编辑器工具。公开变换返回深副本，面号、单位和求解按原生编辑器定义。"""

from __future__ import annotations

import copy
from dataclasses import replace
import math

from . import solves, zmx
from .firstorder import effl
from .geometry import QTypeAsphere
from .coordinates import label_surfaces, refresh_coordinate_returns
from .sizing import auto_semi_diameters
from .system import OpticalSystem, paraxial_rays
from .trace import trace


def _copy(lens, *, groups=False):
    if lens.raw.get("MODE", "MODE SEQ").split()[1:] != ["SEQ"]:
        raise NotImplementedError("this lens editor tool requires sequential mode")
    if not groups and any(s.type == "NONSEQCO" for s in lens.surfaces):
        raise NotImplementedError("non-sequential component group")
    result = copy.deepcopy(lens)
    label_surfaces(result)
    return result


def _range(lens, first, last):
    if not 1 <= first <= last < len(lens.surfaces) - 1:
        raise ValueError("expected an ordered range of physical surfaces")


def _aperture(s, kind, radius=0.):
    for key in (*zmx.APERTURE_LINES, "CLAP", "FLAP", "OBDC"):
        s.raw.pop(key, None)
    s.aperture_code, s.ap_min, s.ap_max, s.ap_dx, s.ap_dy = kind, 0., radius, 0., 0.
    if kind:
        key = {1: "CLAP", 10: "FLAP"}[kind]
        s.raw[key] = f"{key} 0 {radius:.17g} 0"


def _mechanical(lens):
    start = 0
    glass = False
    for i, s in enumerate(lens.surfaces):
        if not s.mirror:
            glass = s.material is not None
        if glass and s.aperture_code not in (4, 5, 6, 7) and i + 1 < len(lens.surfaces):
            continue
        group = lens.surfaces[start:i + 1]
        def clear(row):
            return row.ap_max if row.aperture_code == 1 else row.semi_diameter
        radius = max(clear(row) for row in group)
        for row in group:
            if not row.mech_fixed:
                row.mech_semi_diameter = radius
        start = i + 1


def _configuration(lens, config):
    view = copy.deepcopy(lens)
    view.current_config = config
    for row in view.mce:
        if row.op == "APER" and row.config == config:
            if row.solve_code > 1:
                raise NotImplementedError("aperture configuration pickup")
            if view.aperture_type == "FLOA":
                stop = view.surface(view.stop_index)
                stop.semi_diameter = row.value
                stop.semi_fixed = True
            else:
                view.aperture_value = row.value
    view.mce = [r for r in view.mce if r.op != "APER"]
    view._cells_size = -1
    return view.configured(config)


def _sizes(lens):
    systems = [OpticalSystem(lens, w) for w, _ in lens.active_wavelengths]
    def rays(w, hx, hy, px, py):
        return trace(systems[w - 1], px, py, hx, hy)
    return auto_semi_diameters(systems[lens.primary_wave - 1], lens, len(systems), rays)


def _update_before_component(lens):
    entrance, image = lens.surfaces[-2:]
    if (entrance.type != "NONSEQCO" or any(s.type == "NONSEQCO" for s in lens.surfaces[:-2])
            or not image.semi_fixed or image.solves or entrance.solves or lens.num_configs != 1):
        raise NotImplementedError("resizing beyond a non-sequential component group")
    prefix = copy.deepcopy(lens)
    prefix.surfaces[-2] = zmx.Surface(entrance.index, thickness=0., is_stop=entrance.is_stop,
                                      semi_diameter=entrance.semi_diameter, semi_fixed=entrance.semi_fixed)
    update_editor(prefix)
    lens.surfaces[:-2] = prefix.surfaces[:-2]
    entrance.semi_diameter = prefix.surfaces[-2].semi_diameter


def update_editor(lens):
    """在调用方持有的副本上按编辑器列序更新拾取、求解及自动口径。"""
    if any(s.type == "NONSEQCO" for s in lens.surfaces):
        return _update_before_component(lens)
    cells = [(s, col) for s in lens.surfaces for col in sorted(s.solves, key=solves.column_order)]
    for s, col in sorted(cells, key=lambda cell: cell[1] != "material"):
        solve = s.solves[col]
        if solve.kind == "Maximum":
            continue
        view = _configuration(lens, lens.current_config) if lens.num_configs > 1 else lens
        value = solves.evaluate(view, view.current_config, s.index, col, solve, lambda view=view: OpticalSystem(view))
        if col == "thickness" and solve.kind == "SurfacePickup" and solve.reference == 0 and math.isinf(value):
            value = math.copysign(1e10, value)
        solves.apply(s, col, value)
    refresh_coordinate_returns(lens)
    sizes = _sizes(_configuration(lens, lens.current_config) if lens.num_configs > 1 else lens)
    maximum = sizes.copy()
    if lens.num_configs > 1 and any(s.solves.get("semi_diameter") == solves.Solve("Maximum") for s in lens.surfaces):
        for config in range(1, lens.num_configs + 1):
            if config == lens.current_config:
                continue
            view = _configuration(lens, config)
            for s in view.surfaces:
                for col, solve in s.solves.items():
                    if solve.kind != "Maximum":
                        solves.apply(s, col, solves.evaluate(view, config, s.index, col, solve, lambda view=view: OpticalSystem(view)))
            for i, value in _sizes(view).items():
                maximum[i] = max(maximum[i], value)
    for s in lens.surfaces[1:]:
        if not s.semi_fixed and ("semi_diameter" not in s.solves or s.solves["semi_diameter"].kind == "Maximum"):
            s.semi_diameter = (maximum if "semi_diameter" in s.solves else sizes)[s.index]
        if s.aperture_code == 10:
            s.ap_max = s.semi_diameter
    _mechanical(lens)


def convert_semi_diameters(lens, kind="circular"):
    """将无孔径的物理面转为圆形、浮动或跨结构最大半口径。"""
    result = _copy(lens, groups=True)
    if kind not in ("circular", "floating", "maximum"):
        raise ValueError("expected circular, floating or maximum")
    if kind == "maximum" and lens.num_configs == 1:
        return result
    for s in result.surfaces[1:] if kind == "maximum" else result.surfaces[1:-1]:
        if s.type == "COORDBRK" or s.semi_diameter <= 0:
            continue
        pickup = s.solves.get("semi_diameter")
        if s.aperture_code and not (kind == "circular" and s.aperture_code == 10 and pickup and pickup.kind == "SurfacePickup"):
            continue
        if kind == "circular" and s.type != "NONSEQCO":
            _aperture(s, 1, s.semi_diameter)
            s.semi_fixed = True
            s.solves.pop("semi_diameter", None)
        elif kind == "floating":
            _aperture(s, 10, s.semi_diameter)
        elif kind == "maximum":
            s.semi_fixed = False
            s.solves["semi_diameter"] = solves.Solve("Maximum")
    if kind == "maximum":
        update_editor(result)
    return result


def remove_all_apertures(lens):
    """移除面孔径并重算受影响的自动半口径。"""
    result = _copy(lens, groups=True)
    changed = False
    for s in result.surfaces:
        if s.aperture_code:
            _aperture(s, 0)
            s.semi_fixed = False
            s.solves.pop("semi_diameter", None)
            changed = True
    if changed:
        update_editor(result)
    return result


def replace_vignetting(lens):
    """按当前视场渐晕设置固定各面通光孔径，然后清除视场渐晕。"""
    result = _copy(lens, groups=True)
    if not any(any(v) for v in lens.vignetting):
        return result
    for s in result.surfaces[1:-1]:
        if not s.is_stop and not s.aperture_code and s.type not in ("COORDBRK", "NONSEQCO"):
            _aperture(s, 1, s.semi_diameter)
    result.vignetting = [(0.,) * 5 for _ in result.fields]
    update_editor(result)
    return result


_REVERSIBLE_TYPES = ("STANDARD", "EVENASPH", "BINARY_2", "COORDBRK", "JONESMAT", "PARAXIAL", QTypeAsphere.kind)
_SCALABLE_TYPES = (*_REVERSIBLE_TYPES, "NONSEQCO")


def _has_xdat_solve(surface):
    return any(len(parts) > 3 and int(parts[3]) > 1
               for line in surface.raw.get("XDAT", "").splitlines() if (parts := line.split()))


def _require_transform(surface, supported, operation):
    if surface.type not in supported:
        raise NotImplementedError(f"{operation} of {surface.type}")
    if surface.grid is not None or surface.grid_records or surface.raw.get("FIMP", "").split()[1:]:
        raise NotImplementedError(f"{operation} of an imported surface data file")
    if _has_xdat_solve(surface):
        raise NotImplementedError(f"{operation} of an XDAT coefficient solve")
    if surface.type == QTypeAsphere.kind and any(col.startswith("par") for col in surface.solves):
        raise NotImplementedError(f"{operation} of a Q surface with parameter pickups")


def _param_power(s, n):
    if s.type == QTypeAsphere.kind:
        return int(n >= QTypeAsphere.radius_param)
    if s.type == "NONSEQCO":
        return int(n in (1, 2, 3))
    if s.type == "COORDBRK":
        return 1 if n in (1, 2) else 0
    if s.type == "BINARY_2":
        return int(n >= 14) if n not in range(1, 9) else 1 - 2*n
    if s.type == "EVENASPH":
        return 1 - 2 * n
    if s.type == "PARAXIAL":
        return int(n == 1)
    if s.type == "JONESMAT" or not s.params.get(n, 0.):
        return 0
    raise NotImplementedError(f"scale exponent for {s.type} parameter {n}")


def _scale_component(surface, factor):
    if not surface.component_records:
        raise NotImplementedError("missing native non-sequential component records")
    for i, record in enumerate(surface.component_records):
        parts = record.split()
        key = parts[0]
        if key == "NSOH" and parts[1] != "NSC_RBLK":
            raise NotImplementedError(f"scaling non-sequential object {parts[1]}")
        if key == "NSOP":
            parts[1:4] = [f"{float(v) * factor:.17g}" for v in parts[1:4]]
        elif key == "NSOD" and int(parts[1]) > 5 and float(parts[2]):
            raise NotImplementedError("scaling a rectangular block with additional shape data")
        elif key == "NSOD" and 1 <= int(parts[1]) <= 5:
            if int(parts[3]) > 1:
                raise NotImplementedError("scaling an NSC object parameter pickup")
            parts[2] = f"{float(parts[2]) * factor:.17g}"
        else:
            continue
        surface.component_records[i] = " ".join(parts)
        surface.raw[key] = surface.component_records[i]


def scale_lens(lens, factor=None, *, focal_length=None):
    """按正倍率缩放镜头长度，保留工作波长、角度和无量纲数据。"""
    if focal_length is not None:
        if factor is not None:
            raise ValueError("specify one scale factor or target focal length")
        return make_focal(lens, focal_length)
    if factor is None or not math.isfinite(factor) or factor <= 0:
        raise ValueError("scale factor must be positive and finite")
    result = _copy(lens, groups=True)
    if any(r.op not in ("MOFF", "THIC", "SDIA", "MCSD", "CRVT", "PRAM", "CONN", "GLSS", "APER") for r in result.mce):
        raise NotImplementedError("scaling this multi-configuration operand")
    if any(r.op not in ("BLNK", "DMFS", "CONF", "RCMF") for r in result.mfe):
        raise NotImplementedError("scaling dimensional merit operands")
    if result.aperture_type == "EPD":
        result.aperture_value *= factor
    if result.field_type in ("OP1", "OP2", "OP3"):
        result.fields = [(x * factor, y * factor, w) for x, y, w in result.fields]
    for s in result.surfaces:
        _require_transform(s, _SCALABLE_TYPES, "scaling")
        if s.type == QTypeAsphere.kind:
            s.params[QTypeAsphere.radius_param] = QTypeAsphere(s).radius()
        if s.type == "NONSEQCO":
            _scale_component(s, factor)
        s.curvature /= factor
        s.thickness *= factor
        s.semi_diameter *= factor
        s.mech_semi_diameter *= factor
        s.ap_dx *= factor
        s.ap_dy *= factor
        s.ap_min *= factor
        if s.aperture_code != 3:
            s.ap_max *= factor
        for col in ("before", "after"):
            pose = getattr(s, col)
            if pose:
                setattr(s, col, replace(pose, decenter_x=pose.decenter_x * factor, decenter_y=pose.decenter_y * factor))
        for n, v in s.params.items():
            s.params[n] = v * factor ** _param_power(s, n)
        for n in s.extra:
            s.extra[n] = s.params[12 + n]
        for col, v in s.solves.items():
            if v.kind == "SurfacePickup":
                p = _param_power(s, int(col[3:])) if col.startswith("par") else int(col in ("thickness", "semi_diameter"))
                if v.offset:
                    s.solves[col] = replace(v, offset=v.offset * factor ** p, native="")
            elif col == "thickness" and v.kind in ("MarginalRayHeight", "ChiefRayHeight", "EdgeThickness", "Position", "Compensator"):
                s.solves[col] = replace(v, value=v.value * factor, zone=v.zone * factor if v.kind == "EdgeThickness" else v.zone, native="")
            elif col not in ("radius", "semi_diameter"):
                raise NotImplementedError(f"scale {col} {v.kind}")
    for cell in result.mce:
        if cell.op == "PRAM":
            power = _param_power(lens.surface(cell.surface), cell.param)
        elif cell.op == "CRVT":
            power = -1
        else:
            power = int(cell.op in ("THIC", "SDIA", "MCSD") or
                        (cell.op == "APER" and lens.aperture_type in ("EPD", "FLOA")))
        if power:
            if cell.solve_code > 1 and cell.op not in ("THIC", "SDIA", "MCSD"):
                raise NotImplementedError(f"scaling {cell.op} configuration pickup")
            mult = factor ** power
            cell.value *= mult
            if len(cell.solve) > 6:
                cell.solve[6] *= mult
            cell.edited = True
    return result


def effective_focal_length(lens):
    """求编辑器用于整镜缩放的主波长有效焦距。"""
    view = lens
    if any(s.type == "NONSEQCO" for s in lens.surfaces):
        group = lens.surfaces[-2]
        axial_blocks = (group.type == "NONSEQCO" and group.component_records
                        and all(r.split()[1] == "NSC_RBLK" for r in group.component_records if r.startswith("NSOH "))
                        and all(not any(map(float, r.split()[4:7])) for r in group.component_records if r.startswith("NSOP "))
                        and not any(group.params.get(n, 0.) for n in (4, 5, 6)))
        if not axial_blocks:
            raise NotImplementedError("effective focal length across a powered non-sequential group")
        view = copy.deepcopy(lens)
        view.surfaces = view.surfaces[:-1]
        view.surfaces[-1] = zmx.Surface(group.index)
    system = OpticalSystem(view)
    if any(getattr(it.shape, "analytic_paraxial", False) or getattr(it.shape, "real_paraxial_step", False)
           for it in system.items):
        return effl(system)
    slope = paraxial_rays(system.items, 1., 0., system.n_before(0))[-1][2]
    return -1. / slope / system.items[-1].n_after if slope else math.inf


def make_focal(lens, focal_length):
    """以当前主波长的有效焦距求倍率，整体缩放至指定焦距。"""
    for s in lens.surfaces:
        _require_transform(s, _SCALABLE_TYPES, "make focal")
    return scale_lens(lens, focal_length / effective_focal_length(lens))


def remap_surface_references(lens, mapping):
    def mapped(index):
        if index not in mapping:
            raise ValueError(f"surface reference {index} was removed")
        return mapping[index]

    renumbered = any(i != j for i, j in mapping.items())
    for s in lens.surfaces:
        if renumbered and _has_xdat_solve(s):
            raise NotImplementedError("remapping XDAT coefficient solve references")
        for col, solve in s.solves.items():
            if solve.reference and mapped(solve.reference) != solve.reference:
                s.solves[col] = replace(solve, reference=mapped(solve.reference), native="")
        if s.coating_pickups and renumbered:
            raise NotImplementedError("remapping coating-layer pickup references")
        oema = s.raw.get("OEMA", "").split()
        if oema[:3] == ["OEMA", "0", "1"]:
            oema[3] = str(mapped(int(oema[3])))
            s.raw["OEMA"] = " ".join(oema)
        scbd = s.raw.get("SCBD", "").split()
        if scbd[:3] == ["SCBD", "3", "3"]:
            scbd[3] = str(mapped(int(scbd[3])))
            s.raw["SCBD"] = " ".join(scbd)
    reference = lens.raw.get("GLRS", "GLRS 1 0").split()
    reference[1] = str(mapped(int(reference[1])))
    lens.raw["GLRS"] = " ".join(reference)
    for r in lens.mce:
        if r.op in ("THIC", "CRVT", "PRAM", "SDIA", "MCSD", "CONN", "GLSS"):
            r.surface = mapped(r.surface)
            r.edited = True
        elif r.op not in ("MOFF", "APER", "TEMP", "PRES", "WAVL"):
            raise NotImplementedError(f"remapping {r.op} multi-configuration references")
    lens._cells_size = -1
    if any(row.op not in ("BLNK", "DMFS", "CONF", "RCMF") for row in lens.mfe):
        raise NotImplementedError("remapping merit-function surface references")


def new_surface(lens, kind="STANDARD", comment=""):
    """分配原生 SSID，生成尚未插入编辑器的面。"""
    uid = int(lens.raw.get("LUID", f"LUID {len(lens.surfaces)-1}").split()[1]) + 1
    lens.raw["LUID"] = f"LUID {uid}"
    raw = {k: lens.surfaces[0].raw[k] for k in ("FIMP", "HIDE", "MIRR", "POPS") if k in lens.surfaces[0].raw}
    raw["SSID"] = f"SSID {uid}"
    return zmx.Surface(-1, type=kind, comment=comment, raw=raw)


def _indices(lens):
    for i, row in enumerate(lens.surfaces):
        row.index = i


def transfer_gap(source, dest):
    dest.thickness, source.thickness = source.thickness, 0.
    dest.solve_thickness, source.solve_thickness = source.solve_thickness, 0
    if "thickness" in source.solves:
        dest.solves["thickness"] = source.solves.pop("thickness")
    if "VDSZ" in source.raw:
        dest.raw["VDSZ"] = source.raw.pop("VDSZ")


def tilt_decenter_elements(lens, first, last, decenter_x=0., decenter_y=0.,
                           tilt_x=0., tilt_y=0., tilt_z=0., *, pivot=None, global_coordinates=False):
    """在所选面前后插入相互拾取的坐标断点和承接尾部间隔的虚拟面。"""
    _range(lens, first, last)
    pose = zmx.TiltDecenter(decenter_x, decenter_y, tilt_x, tilt_y, tilt_z)
    if pivot is not None or global_coordinates:
        from .coordinates import _tilt_about_pivot
        return _tilt_about_pivot(lens, first, last, pose, (0., 0., 0.) if pivot is None else pivot, global_coordinates)
    result = _copy(lens, groups=True)
    if any(s.type == "NONSEQCO" for s in result.surfaces[:last + 1]):
        raise NotImplementedError("tilting elements across a non-sequential group")
    remap_surface_references(result, {i: i + (i >= first) + 2 * (i > last) for i in range(len(result.surfaces))})
    start = new_surface(result, "COORDBRK", "Element Tilt")
    dummy = new_surface(result, comment="Dummy")
    end = new_surface(result, "COORDBRK", "Element Tilt:return")
    highest = label_surfaces(result)
    for i, row in enumerate((start, dummy, end), highest + 1):
        row.raw["SLAB"] = f"SLAB {i}"
    dummy.raw["HIDE"] = "HIDE 0 0 1 0 0 0 0 1 0 0 0 0"
    start.params = dict(enumerate((*pose.values(), 0.), 1))
    end.params = dict(enumerate((*pose.reverse().values(), 1.), 1))
    end.solves = {f"par{k}": solves.Solve("SurfacePickup", reference=first, scale=-1.) for k in range(1, 6)}
    rear = result.surfaces[last]
    transfer_gap(rear, dummy)
    dummy.material = rear.material
    dummy.solves["material"] = solves.Solve("SurfacePickup", reference=last + 1)
    rear.thickness = -sum(s.thickness for s in result.surfaces[first:last])
    rear.solves["thickness"] = solves.Solve("Position", reference=first)
    end.thickness = -rear.thickness
    end.solves["thickness"] = solves.Solve("SurfacePickup", reference=last + 1, scale=-1.)
    result.surfaces[last + 1:last + 1] = [end, dummy]
    result.surfaces.insert(first, start)
    _indices(result)
    update_editor(result)
    return result


def _flip_z(row):
    _require_transform(row, _REVERSIBLE_TYPES, "axial reversal")
    row.curvature = -row.curvature
    if row.type == "COORDBRK":
        for n in (3, 4):
            row.params[n] = -row.params.get(n, 0.)
    elif row.type == QTypeAsphere.kind:
        for n in row.params:
            if n >= QTypeAsphere.first:
                row.params[n] *= -1.
                if n - 12 in row.extra:
                    row.extra[n - 12] = row.params[n]
    elif row.type in ("EVENASPH", "BINARY_2"):
        for n in row.params:
            if 1 <= n <= 8:
                row.params[n] *= -1.
    elif row.type != "STANDARD" and any(row.params.values()):
        raise NotImplementedError(f"axial reversal of {row.type}")
    for attr in ("before", "after"):
        pose = getattr(row, attr)
        if pose:
            setattr(row, attr, replace(pose, tilt_x=-pose.tilt_x, tilt_y=-pose.tilt_y))


def add_fold_mirror(lens, surface, axis, angle):
    """在平面插入折叠反射镜，以下游坐标断点拾取半折转角。"""
    _range(lens, surface, surface)
    if axis not in ("XTilt", "YTilt") or not math.isfinite(angle):
        raise ValueError("expected XTilt or YTilt and a finite fold angle")
    result = _copy(lens)
    mirror = result.surfaces[surface]
    if mirror.type != "STANDARD" or mirror.curvature or mirror.material is not None:
        raise ValueError("add fold mirror requires a plane standard surface in air")
    remap_surface_references(result, {i: i + (i >= surface) + (i > surface) for i in range(len(result.surfaces))})
    start = new_surface(result, "COORDBRK")
    end = new_surface(result, "COORDBRK")
    highest = label_surfaces(result)
    start.raw["SLAB"] = f"SLAB {highest + 1}"
    end.raw["SLAB"] = f"SLAB {highest + 2}"
    n = 3 if axis == "XTilt" else 4
    start.params = dict.fromkeys(range(1, 7), 0.)
    start.params[n] = angle / 2
    end.params = start.params.copy()
    end.solves[f"par{n}"] = solves.Solve("SurfacePickup", reference=surface)
    transfer_gap(mirror, end)
    mirror.mirror = True
    if mirror.semi_fixed and not mirror.aperture_code:
        _aperture(mirror, 10, mirror.semi_diameter)
    end.thickness *= -1.
    for row in result.surfaces[surface + 1:]:
        _flip_z(row)
        row.thickness *= -1.
    result.surfaces[surface:surface + 1] = [start, mirror, end]
    _indices(result)
    update_editor(result)
    return result


def reverse_elements(lens, first, last):
    """反转所选面段的顺序和曲率，把两面间介质与间隔移至反向传播的一侧。"""
    _range(lens, first, last)
    result = _copy(lens, groups=True)
    block = result.surfaces[first:last + 1]
    if any(s.type == "NONSEQCO" for s in block):
        raise NotImplementedError("reversal of non-sequential component objects")
    for s in block:
        _require_transform(s, _REVERSIBLE_TYPES, "element reversal")
    if len(block) == 1:
        return result
    mirrors = sum(s.mirror for s in block)
    sign = 1 if mirrors % 2 else -1
    mapping = {i: first + last - i if first <= i <= last else i for i in range(len(result.surfaces))}
    if len(block) > 2:
        remap_surface_references(result, mapping)
    rows = []
    for i, original in enumerate(reversed(block)):
        j = last - i
        s = copy.deepcopy(original)
        if sign < 0:
            _flip_z(s)
        # 真机 Reverse Elements 只交换面前后的倾斜偏心，不改倾斜符号（tools_folded.json）
        s.before, s.after = original.after, original.before
        gap = block[-1] if j == first else result.surfaces[j - 1]
        if not s.mirror:
            s.material = None if gap.mirror else gap.material
        s.thickness = gap.thickness * (-1 if mirrors % 2 and j != first else 1)
        s.solve_thickness = gap.solve_thickness
        s.solves.pop("thickness", None)
        if "thickness" in gap.solves:
            s.solves["thickness"] = gap.solves["thickness"]
        if original.mirror:
            sign *= -1
        slot = block[i]
        for key in ("SSID", "SLAB"):
            if key in slot.raw:
                s.raw[key] = slot.raw[key]
        if len(block) == 2:
            s.is_stop = slot.is_stop
        rows.append(s)
    result.surfaces[first:last + 1] = rows
    _indices(result)
    update_editor(result)
    return result


def make_double_pass(lens, surface):
    """在指定面反射并沿原镜组返回，以拾取约束返回段的材料、曲率、圆锥系数及间隔。"""
    _range(lens, surface, surface)
    for row in lens.surfaces[1:surface + 1]:
        _require_transform(row, ("STANDARD", "COORDBRK", "EVENASPH", "BINARY_2", "PARAXIAL", "JONESMAT"), "double pass")
    result = convert_semi_diameters(_copy(lens))
    image_id = result.surfaces[-1].raw.get("SSID")
    image_label = result.surfaces[-1].raw["SLAB"]
    highest = label_surfaces(result)
    free_labels = sorted(int(s.raw["SLAB"].split()[1]) for s in result.surfaces[surface + 1:-1])
    labels = iter(free_labels + list(range(highest + 1, highest + surface + 1)))
    original_ref = result.global_reference
    result.surfaces = result.surfaces[:surface + 1]
    forward = result.surfaces
    return_rows = []
    for src in forward[1:]:
        if src.type != "COORDBRK":
            src.semi_fixed = True
        src.solves.clear()
        src.solve_radius = src.solve_thickness = 0
        src.variable_params.clear()
        src.semi_variable = False
        src.raw.pop("VDSZ", None)
        src.raw.pop("VCON", None)
        r = copy.deepcopy(src)
        j = src.index
        r.raw["SLAB"] = image_label if j == 1 else f"SLAB {next(labels)}"
        if j == 1 and image_id:
            r.raw["SSID"] = image_id
        elif j > 1:
            r.raw["SSID"] = new_surface(result).raw["SSID"]
        r.raw["HIDE"] = "HIDE 0 0 0 0 1 0 0 0 0 0 0 0"
        if r.type != "COORDBRK":
            r.raw["OEMA"] = f'OEMA 0 1 {j} 0 1 ""'
        if r.mirror:
            r.raw["MIRR"] = "MIRR 0 0"
        r.is_stop = False
        r.thickness = max(-1.e10, min(1.e10, -forward[j - 1].thickness))
        r.solves["thickness"] = solves.Solve("SurfacePickup", reference=j - 1, scale=-1.)
        if r.type == "COORDBRK":
            for n in range(1, 6):
                r.params[n] = -r.params.get(n, 0.)
                r.solves[f"par{n}"] = solves.Solve("SurfacePickup", reference=j, scale=-1.)
            r.params[6] = float(not r.params.get(6))
        else:
            r.solve_radius = 4
            for col in ("radius", "conic"):
                r.solves[col] = solves.Solve("SurfacePickup", reference=j)
            prev = forward[j - 1]
            if src.mirror:
                r.solves["material"] = solves.Solve("SurfacePickup", reference=j)
            else:
                r.material = None if prev.mirror else prev.material
                if not prev.mirror:
                    r.solves["material"] = solves.Solve("SurfacePickup", reference=j - 1)
            if j != surface:
                r.semi_fixed = False
                r.solves["semi_diameter"] = solves.Solve("SurfacePickup", reference=j)
            for n in r.params:
                r.solves[f"par{n}"] = solves.Solve("SurfacePickup", reference=j)
        if src.before or src.after:
            # 真机 Make Double Pass 只把偏心取反放到返程面，倾斜丢弃（tools_folded.json）
            def offset(pose):
                return zmx.TiltDecenter(-pose.decenter_x, -pose.decenter_y) if pose else None
            r.before, r.after = offset(src.after), offset(src.before)
        return_rows.append(r)
    mirror = forward[-1]
    mirror.material = zmx.Mirror()
    mirror.raw["MIRR"] = "MIRR 0 0"
    mirror.reverse_after = True
    mirror.thickness = 0.
    if not any(s.is_stop for s in forward):
        mirror.is_stop = True
    result.surfaces = forward + list(reversed(return_rows))
    _indices(result)
    if original_ref > surface:
        parts = result.raw.get("GLRS", "GLRS 1 0").split()
        parts[1] = str(2 * surface)
        result.raw["GLRS"] = " ".join(parts)
    if any(r.op != "MOFF" and r.surface > surface for r in result.mce):
        raise NotImplementedError("double pass removes surfaces used by configuration operands")
    if any(r.op not in ("BLNK", "DMFS", "CONF", "RCMF") for r in result.mfe):
        raise NotImplementedError("double pass with merit-function surface references")
    return result
