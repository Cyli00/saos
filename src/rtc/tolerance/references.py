"""公差工具插入坐标断点时，按 MFE 的面号列和已生成的厚度约束重建表。"""

from dataclasses import replace

from ..tools import remap_surface_references


_SINGLE = frozenset("REAX REAY REAZ RAGX RAGY RAGZ RAID CTVA CVVA COVA CTGT CTLT CVGT CVLT COGT COLT "
                    "DMVA ETVA PMVA PMGT PMLT TTVA TTGT TTLT HYLD".split())
_RANGE = frozenset("TTHI MNCT MNCG MNCA MXCT MXCG MXCA MNET MNEG MNEA MXET MXEG MXEA ZTHI TGTH VOLU".split())
_OTHER = frozenset("BLNK DMFS EFFL TOTR SUMM DIFF PROD DIVI ABSO SQRT OPGT OPLT TRAC CONF RCMF TOLR ASBL SABR".split())
_WIZARD = frozenset("MNCA MXCA MNEA MNCG MXCG MNEG".split())


def _numbered(row, indices):
    if list(indices) == row.numbers[:len(indices)]:
        return row
    raw = row.raw.split(maxsplit=len(indices)+1)
    if len(raw) <= len(indices) or raw[0] != row.op:
        raise ValueError(f"invalid native merit row {row.op}")
    return replace(row, numbers=[*map(float, indices), *row.numbers[len(indices):]],
                   raw=" ".join([raw[0], *map(str, indices), *raw[len(indices)+1:]]))


def _boundary_rows(rows, start, positions):
    stop = start
    while stop < len(rows) and rows[stop].op in _WIZARD:
        stop += 1
    block = rows[start:stop]
    width, rem = divmod(len(block), len(positions) - 2)
    if rem or not width:
        raise NotImplementedError("nonuniform wizard thickness constraints")
    pattern = block[:width]
    for i, row in enumerate(block):
        n, k = divmod(i, width)
        if row.numbers[:2] != [n+1, n+1] or (row.op, row.numbers[2:]) != (pattern[k].op, pattern[k].numbers[2:]):
            raise NotImplementedError("nonuniform wizard thickness constraints")
    generated = [_numbered(row, (n, n)) for n in range(1, positions[len(positions)-1]) for row in pattern]
    return stop, generated


def remap_references(lens, positions, gaps):
    """就地更新引用。SAVE 中 CTVA、TTHI 等面号仍指向原物理面，组后的厚度补偿器另由 gaps 定位。"""
    if positions.keys() != gaps.keys() or len(positions) != len(lens.surfaces):
        raise ValueError("incomplete tolerance surface map")
    original = lens.mfe
    rewritten = []
    i, wizard = 0, False
    while i < len(original):
        row = original[i]
        i += 1
        wizard |= row.op == "DMFS"
        if row.op in _SINGLE or row.op in _RANGE:
            count = 2 if row.op in _RANGE else 1
            if len(row.numbers) < count or any(v not in positions for v in row.numbers[:count]):
                raise ValueError(f"invalid {row.op} merit surface reference")
            row = _numbered(row, [positions[v] for v in row.numbers[:count]])
        elif row.op not in _OTHER:
            raise NotImplementedError(f"remapping {row.op} merit-function references")
        rewritten.append(row)
        if wizard and row.op == "BLNK" and row.raw.startswith("BLNK Default individual "):
            i, generated = _boundary_rows(original, i, positions)
            rewritten.extend(generated)
    lens.mfe = []
    try:
        remap_surface_references(lens, positions)
    except BaseException:
        lens.mfe = original
        raise
    lens.mfe = rewritten
