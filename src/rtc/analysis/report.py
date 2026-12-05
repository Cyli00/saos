"""处方和系统报告的数值表；面号、结构和主波长沿用当前 LDE。"""

from dataclasses import asdict
from copy import deepcopy
import math

from .. import firstorder
from ..operands import Operands
from ..registry import OPERANDS
from ..trace import trace
from .cardinal import cardinal_points, first_order_data, paraxial_ray
from .sampling import field_xy
from .scan import LensSource
from .spot import working_f_numbers


def _summary(lens, surface, image):
    optical = surface.type != "COORDBRK"
    mechanical = surface.semi_diameter if surface.type == "NONSEQCO" else surface.mech_semi_diameter
    return {
        "index": surface.index, "type": surface.type, "glass": "MIRROR" if surface.mirror else surface.glass, "mirror": surface.mirror,
        "radius": surface.radius if optical else None, "conic": surface.conic if optical else None,
        "thickness": None if surface.index == image else lens.thickness(surface.index, lens.current_config),
        "semi_diameter": surface.semi_diameter if optical else None,
        "mech_semi_diameter": mechanical if optical else None,
        "edge_thickness": None, "vertex": None, "rotation": None, "paraxial": None,
    }


def _exit_diameter(system, position):
    if not system.has_pose:
        return Operands(system).expd()
    height = .001
    rays = trace(system, [0., 0.], [0., height])
    if rays.error.any() or (rays.n[:, -1] == 0).any():
        raise NotImplementedError("exit-pupil probe misses the image plane")
    y = rays.y[:, -1] + (position - rays.z[:, -1]) * rays.m[:, -1] / rays.n[:, -1]
    return 2. * abs(y[1] - y[0]) / height


def _glass_quantities(source, i):
    try:
        return tuple(OPERANDS.evaluate(op, source, i, i, ()) for op in ("VOLU", "TMAS"))
    except NotImplementedError:
        return None, None


def _sequential_rows(source, rows, group):
    view = source.lens_view()
    system = source.system(view.primary_wave)
    elements = []
    for row, surface in zip(rows, view.surfaces, strict=True):
        i = surface.index
        if (i or system.finite_object) and view.global_reference < len(rows):
            rotation, vertex = system.global_matrix(i)
            row.update(rotation=rotation.tolist(), vertex=vertex.tolist())
        if not i:
            continue
        if group is None:
            row["paraxial"] = {"marginal": paraxial_ray(system, i, 0., 0., 0., 1.),
                               "chief": paraxial_ray(system, i, 0., 1., 0., 0.)}
        if i == view.surfaces[-1].index:
            row["edge_thickness"] = (0., 0.) if group is None else None
            continue
        row["edge_thickness"] = tuple(OPERANDS.evaluate("ETVA", source, i, axis, ()) for axis in (1, 0))
        if surface.mirror or surface.material is None or i + 1 == group:
            continue
        volume, mass = _glass_quantities(source, i)
        efl = OPERANDS.evaluate("EFLA", source, i, view.primary_wave, ())
        glass = getattr(system.items[i-1].medium, "glass", None)
        elements.append({"first": i, "last": i+1, "volume_mm3": volume * 1000. if volume is not None else None, "mass_g": mass,
                         "density_g_cm3": glass.ed[2] if glass is not None else None,
                         "focal_length_mm": efl, "power_per_mm": 1. / efl if efl else None})
    return elements


def prescription_data(lens):
    """主波长的一阶数据、元件、各面及各视场波长的 F 数。长度为 mm，密度为 g/cm³。

    逐面边厚按 (+X,+Y) 排列；近轴边缘光线为 Py=1，主光线为 Hy=1。几何表、光线、
    材料质量均从当前处方求出。纯非序列模式只有系统设置。混合模式列出全部 LDE 面、
    首个非序列组前的元件、边厚及可定位的顶点；逐面近轴光线与全系统光学量为 None。
    """
    if lens.units.upper() != "MM":
        raise NotImplementedError("prescription report requires millimeter lens units")
    source = LensSource(lens)
    view = source.lens_view()
    mode = view.raw.get("MODE", "MODE SEQ").split()[-1]
    report = {
        "units": view.units, "fields": list(view.fields), "wavelengths": list(view.active_wavelengths),
        "primary_wave": view.primary_wave, "temperature_c": view.environment.temperature,
        "pressure_atm": view.environment.pressure, "surfaces": [], "elements": None,
        "first_order": None, "f_numbers": None, "cardinal": None, "first_nonsequential_group": None,
    }
    if mode == "NSC":
        report["fields"] = []
        return report
    if mode != "SEQ":
        raise NotImplementedError(f"unknown system mode {mode}")
    image = view.surfaces[-1].index
    rows = report["surfaces"] = [_summary(view, s, image) for s in view.surfaces]
    group = next((s.index for s in view.surfaces if s.type == "NONSEQCO"), None)
    if group is not None:
        report["first_nonsequential_group"] = group
        prefix = deepcopy(view)
        prefix.surfaces = prefix.surfaces[:group+1]
        entrance = prefix.surfaces[-1]
        entrance.type, entrance.curvature, entrance.conic, entrance.material = "STANDARD", 0., 0., None
        report["elements"] = _sequential_rows(LensSource(prefix), rows[:group+1], group)
        return report

    system = source.system(view.primary_wave)
    report["elements"] = _sequential_rows(source, rows, None)

    first = first_order_data(system)
    first.pop("cardinal")
    exit_position = Operands(system).expp()
    first.update(BFL=cardinal_points(system, 1, image-1).focal_plane[1], TOTR=firstorder.totr(system),
                 ENPD=firstorder.entrance_pupil_diameter(system), ENPP=firstorder.entrance_pupil_position(system),
                 EXPD=_exit_diameter(system, exit_position), EXPP=exit_position, stop_radius=system.stop_pupil_radius(),
                 maximum_radial_field=max(math.hypot(x, y) for x, y, _ in view.fields))
    report["first_order"] = first
    report["cardinal"] = []
    report["f_numbers"] = []
    for w in range(1, len(view.active_wavelengths)+1):
        system = source.system(w)
        report["cardinal"].append(asdict(cardinal_points(system)))
        for f in range(1, len(view.fields)+1):
            sagittal, tangential = working_f_numbers(system, *field_xy(system, f))
            report["f_numbers"].append({"field": f, "wave": w, "tangential": tangential, "sagittal": sagittal})
    return report
