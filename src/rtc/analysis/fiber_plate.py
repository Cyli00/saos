"""将原生混合处方的轴向平板展开为真实的入、出射界面，用于光纤场积分。"""

from dataclasses import replace

import numpy as np

from ..system import OpticalSystem
from ..zmx import Surface
from .gaussian_nsc import _native_system


class _PlateSystem(OpticalSystem):
    def __init__(self, lens, wavelength, glasses, plate_faces):
        super().__init__(lens, wavelength, glasses=glasses)
        self.plate_faces = tuple(plate_faces)


def require_plate_hits(system, rays):
    """入射光线越过矩形体的边缘时，需要通用非序列追迹才能确定后续路径。"""
    if isinstance(system, _PlateSystem) and np.isin(rays.vig, system.plate_faces).any():
        raise NotImplementedError("fiber pupil rays miss the rectangular NSC plate faces")


def fiber_system(path, wave=0):
    """从原生文件读取当前结构与波长，保留平板玻璃的厚度、色散和吸收。"""
    system, plates = _native_system(path, wave, "SingleModeFiberCoupling")
    if not plates:
        return system
    surfaces = [system.lens.surface(0)]
    plate_faces = []
    for item in system.items:
        s = replace(item.surface, index=len(surfaces), thickness=item.thickness, solves={})
        surfaces.append(s)
        if plate := plates.get(item.index):
            s.thickness = plate.front
            for j, gap in enumerate((plate.length, plate.exit_z - plate.front - plate.length + item.thickness)):
                face = Surface(len(surfaces), thickness=gap, aperture_code=4,
                               ap_min=plate.widths[2*j], ap_max=plate.widths[2*j+1])
                if j == 0:
                    face.material = plate.material
                plate_faces.append(face.index)
                surfaces.append(face)
    return _PlateSystem(replace(system.lens, surfaces=surfaces), system.wavelength, system.glasses, plate_faces)
