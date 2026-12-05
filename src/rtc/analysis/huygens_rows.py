"""Huygens 像面强度的切向和弧矢调制传递函数。"""

from functools import partial

import numpy as np

from ..registry import register
from .diffraction import interpolate
from .huygens import field_image


def modulation_axes(image, pitch):
    """用两倍长的 DFT 求两轴调制度，频率刻度以像面采样端点为界。"""
    n = len(image)
    nodes = np.arange(n)*1000/((2*n - 1)*pitch)
    result = {}
    for axis, label in ((0, "Sagittal"), (1, "Tangential")):
        line = image.sum(axis=axis)
        result[label] = np.abs(np.fft.rfft(line, n=2*n))[:n]/line.sum()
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
    register("MTH" + _component, reconciled=True,
             summary="Huygens MTF; Samp, Wave, Field, Freq, Pol?, All Conf?, Ima Delta")(
        partial(_modulation, component=_component))
