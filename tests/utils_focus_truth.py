"""比较无焦像空间 Quick Focus 前后的固定间隔与轴上半瞳实光线的轴交距。"""

from case_variants import CASES
from rtc import zmx


def afocal_spacing(zos, base):
    from utils_truth import _apply

    path = CASES / f"{base}.zmx"
    zos.load(path)
    zos.system.SystemData.Aperture.AFocalImageSpace = True
    lens = zmx.parse(path)
    idx = lens.surfaces[-2].index
    row = zos.system.LDE.GetSurfaceAt(idx)
    before = float(row.Thickness)
    ray = zos.trace_batch([(lens.primary_wave, 0., 0., 0., .5)], idx)
    if ray.error[0] or ray.m[0] == 0:
        raise ValueError("half-pupil reference ray has no finite axis intercept")
    intercept = float(ray.z[0] - ray.y[0]*ray.n[0]/ray.m[0])
    error = _apply(zos, "focus", {"criterion": "SpotSizeRadial", "centroid": True})
    if error:
        raise ValueError(error)
    return {"before": before, "half_pupil_intercept": intercept, "result": float(row.Thickness)}
