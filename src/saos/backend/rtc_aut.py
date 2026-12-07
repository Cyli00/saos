import math

from .rtc_merit import Row

DENSE_GRID_TYPES = frozenset({"EVENASPH", "BICONIC", "BICONICX", "BICONICZ", "TOROIDAL", "BINARY_1", "BINARY_2"})


def center_weighted_spot_rows(lens, start_at: int = 1) -> list[Row]:
    if isinstance(start_at, bool) or not isinstance(start_at, int) or start_at < 1:
        raise ValueError("start_at must be a positive row number")
    interval = 0.22 if any(s.type.upper() in DENSE_GRID_TYPES for s in lens.surfaces) else 0.385
    n = math.ceil(1 / interval)
    coordinates = [(i + 0.5) * interval for i in range(-n, n)]
    pupil = [(x, y, 1 / (x * x + y * y)) for x in coordinates for y in coordinates if x * x + y * y <= 1]
    if lens.field_normalization == "rectangular":
        sx = max(abs(x) for x, _, _ in lens.fields)
        sy = max(abs(y) for _, y, _ in lens.fields)
    else:
        sx = sy = max(math.hypot(x, y) for x, y, _ in lens.fields)
    rows = []
    image = lens.surfaces[-1].index
    for config in range(1, lens.num_configs + 1):
        if lens.num_configs > 1:
            rows.append(Row("CONF", [config, 0, 0, 0, 0, 0, 0, 0]))
        for x, y, fw in lens.fields:
            if fw == 0:
                continue
            hx, hy = x / sx if sx else 0, y / sy if sy else 0
            for component in ("REAX", "REAY"):
                chief = start_at + len(rows)
                rows.append(Row(component, [image, lens.primary_wave, hx, hy, 0, 0, 0, 0]))
                for wave, (_, ww) in enumerate(lens.active_wavelengths, 1):
                    if ww == 0:
                        continue
                    for px, py, pw in pupil:
                        ray = start_at + len(rows)
                        rows.append(Row(component, [image, wave, hx, hy, px, py, 0, 0]))
                        rows.append(Row("DIFF", [ray, chief, 0, 0, 0, 0, 0, 0], weight=(fw * ww) ** 2 * pw))
    return rows
