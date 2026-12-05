"""轴向矩形非序列平板组的光程和四条束腰定义光线。"""

import numpy as np


def optical_distance(plate, direction):
    cos_glass = np.sqrt(1 - np.sum(direction[:2]**2) / plate.index**2)
    return (plate.exit_z - plate.length) / direction[2] + plate.index * plate.length / cos_glass


def exit_pencil(plate, center, direction, offsets, slopes):
    points = center + offsets
    incoming = direction + slopes
    incoming /= np.linalg.norm(incoming, axis=1, keepdims=True)
    tangent = incoming[:, :2] / incoming[:, 2:]
    glass_xy = incoming[:, :2] / plate.index
    glass_tangent = glass_xy / np.sqrt(1 - np.sum(glass_xy**2, axis=1, keepdims=True))
    front = points[:, :2] + (plate.front - points[:, 2:]) * tangent
    back = front + plate.length * glass_tangent
    if np.any(abs(front) >= plate.widths[:2]) or np.any(abs(back) >= plate.widths[2:]):
        raise NotImplementedError("skew Gaussian defining ray outside the rectangular plate")
    xy = back + (plate.exit_z - plate.front - plate.length) * tangent
    return np.column_stack((xy, np.full(len(xy), plate.exit_z))), incoming
