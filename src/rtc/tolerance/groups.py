"""元件公差的成对坐标断点、厚度回位及嵌套组的面号映射。"""

from ..coordinates import label_surfaces
from ..solves import Solve
from ..tools import new_surface, update_editor
from .references import remap_references


def layout(count, groups):
    sequence, positions, gaps = [], {}, {}
    for i in range(count):
        sequence.extend(("enter", g) for g in groups if g[0] == i)
        positions[i] = len(sequence)
        sequence.append(("surface", i))
        for g in reversed(groups):
            if g[1] == i:
                sequence.append(("leave", g))
                if g[0] != g[1]:
                    sequence.append(("gap", g))
        gaps[i] = len(sequence) - 1
    return sequence, positions, gaps


def surround(lens, groups, group_names, *, monte_carlo=False):
    sequence, positions, gaps = layout(len(lens.surfaces), groups)
    remap_references(lens, positions, gaps)
    original = lens.surfaces
    gap_lengths = {end: original[end].thickness for _, end in groups}
    highest = label_surfaces(lens)
    inserted = {}
    for g, values in groups.items():
        first, last = g
        name = f"{group_names[g]} {first} {last}"
        for kind in (("enter", "gap", "leave") if first != last else ("enter", "leave")):
            highest += 1
            if kind == "gap":
                s = new_surface(lens, comment="Dummy")
                s.raw["HIDE"] = "HIDE 0 0 1 0 0 0 0 0 0 0 0 0"
            else:
                entering = kind == "enter"
                s = new_surface(lens, "COORDBRK", ("+" if entering else "-") + name)
                s.params = {j: v if entering else -v for j, v in enumerate(values, 1)}
                reverse_order = monte_carlo or sum(v != 0. for v in values) > 1
                s.params[6] = float(not entering and reverse_order)
            s.raw["SLAB"] = f"SLAB {highest}"
            inserted[kind, g] = s

    output, starts = [], {}
    medium = 0
    for index, (kind, key) in enumerate(sequence):
        if kind == "surface":
            s = original[key]
            if s.type != "COORDBRK" and not s.mirror:
                medium = key
        else:
            s = inserted[kind, key]
            first, last = key
            if kind == "enter":
                starts[key] = index
            elif kind == "gap":
                s.material = original[medium].material
                s.solves["material"] = Solve("SurfacePickup", reference=positions[medium])
            else:
                rear = output[-1]
                rear.solves.pop("thickness", None)
                rear.solve_thickness = 0
                rear.raw.pop("VDSZ", None)
                if first == last:
                    rear.thickness = 0.
                else:
                    rear.thickness = -sum(row.thickness for row in output[starts[key]:-1])
                    rear.solves["thickness"] = Solve("Position", reference=starts[key])
                    s.thickness = -rear.thickness
                    s.solves["thickness"] = Solve("SurfacePickup", reference=rear.index, scale=-1.)
            if index == gaps[last]:
                s.thickness = gap_lengths[last]
        s.index = index
        output.append(s)
    lens.surfaces = output
    update_editor(lens)
    return lens
