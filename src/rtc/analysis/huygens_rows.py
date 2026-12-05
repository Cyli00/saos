"""Huygens 像面强度的切向和弧矢调制传递函数。"""

from functools import partial

import numpy as np

from ..registry import register
from ..trace import trace
from .diffraction import interpolate
from .huygens import field_image
from .sampling import field_xy


def modulation_axes(image, pitch):
    """用两倍长的 DFT 求两轴调制度，频率刻度以像面采样端点为界。"""
    n = len(image)
    nodes = np.arange(n)*1000/((2*n - 1)*pitch)
    result = {}
    for axis, label in ((0, "Sagittal"), (1, "Tangential")):
        line = image.sum(axis=axis)
        result[label] = np.abs(np.fft.rfft(line, n=2*n))[:n]/line.sum()
    # 24.1 的弧矢末频点强制为零，轴对称光瞳也如此。
    result["Sagittal"][-1] = 0.
    return nodes, result


def _modulation(request, component):
    field, frequency, polarization, all_configurations, delta = request.data[:5]
    if request.int1 not in range(1, 5) or field not in range(1, len(request.lens.fields) + 1):
        raise ValueError("invalid Huygens sampling or field")
    if not np.isfinite(frequency) or frequency < 0:
        raise ValueError("Huygens MTF frequency must be finite and nonnegative")
    if polarization or all_configurations:
        raise NotImplementedError("Huygens MTF supports the current configuration without polarization")
    n = 16 << request.int1
    image, pitch = field_image(request.source, request.int2, int(field), n, n, delta, centroid=True)
    nodes, axes = modulation_axes(image, pitch)
    modulation = [float(np.clip(interpolate(axes[label], nodes[1], frequency), 0., 1.))
                  for label in ("Sagittal", "Tangential")]
    sagittal, tangential = modulation
    return {"S": sagittal, "T": tangential, "N": min(modulation), "X": max(modulation),
            "A": (sagittal + tangential)/2}[component]


for _component in "STNXA":
    register("MTH" + _component,
             summary="Huygens MTF; Samp, Wave, Field, Freq, Pol?, All Conf?, Ima Delta")(
        partial(_modulation, component=_component))


def _centroid(request, axis):
    field, polarization, pupil, image, all_configurations = request.data[:5]
    if pupil not in range(1, 5) or image not in range(1, 6):
        raise ValueError("invalid Huygens centroid sampling")
    if polarization or all_configurations:
        raise NotImplementedError("Huygens centroid supports the current configuration without polarization")
    system = request.system(request.int2)
    if field != int(field):
        raise ValueError(f"field {field} out of range")
    hx, hy = field_xy(system, int(field))
    pixels = 16 << int(image)
    intensity, pitch = field_image(request.source, request.int2, int(field), 16 << int(pupil), pixels, 0.)
    chief = trace(system, [0.], [0.], hx, hy)
    origin = (chief.x if axis == 0 else chief.y)[0, -1]
    # 质心只使用主光线两边成对的像元，FFT 和 PSF 显示则保留整张偶数网格。
    marginal = intensity[1:, 1:].sum(axis=axis)
    coordinate = (np.arange(1, pixels) - pixels//2)*pitch*.001
    return origin + np.dot(marginal, coordinate)/marginal.sum()


for _axis, _name in enumerate(("CEHX", "CEHY")):
    register(_name,
             summary="Huygens PSF centroid; unused, Wave, Field, Pol?, Pupil Samp, Image Samp, All Conf?")(
        partial(_centroid, axis=_axis))
