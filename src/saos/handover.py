from __future__ import annotations

from typing import Any

from saos import fast
from saos.lensdata import pupil


def compare(rtc, zos) -> dict[str, Any]:
    mismatches = rtc.reconcile(zos.describe_model(None))
    for mine, ref in list(zip(rtc.surfaces(), zos.surfaces()))[1:]:
        a, b = float(mine["semi_diameter"]), float(ref["semi_diameter"])
        if abs(a - b) > fast.POSITION_TOL:
            mismatches.append(f"surface {mine['index']} semi_diameter: OpticStudio {b}, rtc {a}")
    waves = range(1, rtc.wavelength_count() + 1)
    rows = [(w, hx, hy, px, py) for hx, hy in fast.field_points(rtc.lens) for w in waves for px, py in [(0.0, 0.0), *pupil(5)]]
    image = len(rtc.surfaces()) - 1
    rays = fast.agreement(rtc.trace_batch(rows, image), zos.trace_batch(rows, image))
    rays_agree = fast.within_tolerance(rays)
    rtc.handover = {"agrees": not mismatches and rays_agree, "mismatches": mismatches, "rays_agree": rays_agree, "rays": rays}
    return rtc.handover
