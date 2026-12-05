"""沿导引束的单轴平面角谱与束腰/球面 Fresnel 传递。两轴可选不同的相位参考。"""

import math

import numpy as np


def _ptp(values, axis, pitch, wavelength, distance):
    if distance == 0.:
        return values
    f = np.fft.fftfreq(values.shape[axis], pitch)
    phase = np.exp(1j * np.pi * wavelength * distance * f**2)
    if axis == 0:
        phase = phase[:, None]
    return np.fft.ifft(np.fft.fft(values, axis=axis) * phase, axis=axis)


def _transform(values, axis, positive):
    transform = np.fft.ifft if positive else np.fft.fft
    return np.fft.fftshift(transform(np.fft.ifftshift(values, axes=axis), axis=axis, norm="ortho"), axes=axis)


def _fresnel(values, axis, pitch, wavelength, distance, *, to_waist):
    n = values.shape[axis]
    new_pitch = abs(wavelength * distance) / (n * pitch)
    waist_pitch = new_pitch if to_waist else pitch
    x = (np.arange(n) - n//2) * waist_pitch
    phase = np.exp(-1j * np.pi * x**2 / (wavelength * distance))
    if axis == 0:
        phase = phase[:, None]
    if to_waist:
        values = _transform(values, axis, distance < 0) * np.conj(phase)
    else:
        values = _transform(values * phase, axis, distance > 0)
    phase0 = math.copysign(np.pi/4, distance) * (-1 if to_waist else 1)
    return values * (np.exp(1j * phase0) * math.sqrt(pitch / new_pitch)), new_pitch


def propagate_axis(values, axis, pitch, wavelength, pilot, distance):
    """按起止点相对瑞利区的位置传递一个复场分量，返回复场与新像元宽度。"""
    if distance == 0.:
        return values, pitch
    begin, end = pilot.position, pilot.position + distance
    outside1, outside2 = abs(begin) > pilot.rayleigh, abs(end) > pilot.rayleigh
    if not outside1 and not outside2:
        return _ptp(values, axis, pitch, wavelength, distance), pitch
    if outside1:
        values, pitch = _fresnel(values, axis, pitch, wavelength, begin, to_waist=True)
    else:
        values = _ptp(values, axis, pitch, wavelength, -begin)
    if outside2:
        return _fresnel(values, axis, pitch, wavelength, end, to_waist=False)
    return _ptp(values, axis, pitch, wavelength, end), pitch
