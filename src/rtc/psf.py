"""出瞳、OPD、PSF（FFT / Huygens）、Strehl。

OPD 的定义（与 OpticStudio 一致）：
1. 以主光线在像面的交点为球心 C；
2. 参考球半径 R = |出瞳处主光线点 − C|；
3. 每条光线追到像面后沿其出射方向反向延伸到参考球面；
   OPD = (光程 + n_image·s) − 主光线的同一量。

Huygens PSF：出瞳每个采样点向像面每个网格点直接叠加子波，
复杂度 O(N光瞳 × N像面)，按像面行分块以限制内存。
"""

from __future__ import annotations

import numpy as np

from .system import OpticalSystem
from .trace import trace


def exit_pupil(system: OpticalSystem) -> tuple[float, float]:
    """(相对像面的位置, 半口径)。位置为负表示在像面之前。"""
    z, mag = system.exit_pupil()
    if system.stop is None:
        return z, float("nan")
    return z, abs(mag) * system.items[system.stop].semi


def pupil_grid(n: int = 32, kind: str = "square"):
    """归一化光瞳采样：(px, py, mask)。"""
    if kind == "square":
        v = np.linspace(-1.0, 1.0, n)
        px, py = np.meshgrid(v, v)
        px, py = px.ravel(), py.ravel()
        return px, py, np.hypot(px, py) <= 1.0
    if kind == "rings":
        arms = 2 * n
        px, py = [0.0], [0.0]
        for r in np.linspace(1.0 / n, 1.0, n):
            th = np.linspace(0.0, 2.0 * np.pi, arms, endpoint=False)
            px.extend((r * np.cos(th)).tolist())
            py.extend((r * np.sin(th)).tolist())
        return np.array(px), np.array(py), np.ones(len(px), dtype=bool)
    raise ValueError(f"未知光瞳网格 {kind}")


def _pupil_frame(system: OpticalSystem, px, py, mask):
    """出瞳采样点的物理坐标（全局 z，单位 mm）与参考球半径。"""
    z_pos, r_pupil = exit_pupil(system)
    k_img = len(system.items) - 1
    chief = trace(system, [0.0], [0.0])
    cx, cy, cz = chief.x[0, k_img], chief.y[0, k_img], chief.z[0, k_img]
    z_img = system.image_z
    z_p = z_img - z_pos if np.isfinite(z_pos) else z_img
    P = np.stack([r_pupil * px, r_pupil * py, np.full_like(px, z_p)], axis=-1)
    C = np.array([cx, cy, cz + (z_img - cz)])
    return P[mask], C, float(abs(z_pos)) if np.isfinite(z_pos) else np.inf


def _check_opd(system: OpticalSystem, experimental: bool = False) -> None:
    mirrors = [it.index for it in system.items if it.reflect and not (
        system.has_pose and it.surface.type == "STANDARD" and it.surface.curvature == 0.0)]
    if mirrors and not experimental:
        raise NotImplementedError(f"第 {mirrors} 面是反射面：反射系统的 OPD/波前尚未与 OpticStudio 对账")
    bad = [f"{it.index} ({type(it.shape).__name__})" for it in system.items if not it.shape.opd_supported]
    if bad:
        raise NotImplementedError(
            f"第 {bad} 面的相位光程尚未与 OpticStudio 对账，"
            "只能给几何追迹与横向结果"
        )


def opd_rays(system: OpticalSystem, px, py, hx: float = 0.0, hy: float = 0.0, *, experimental: bool = False):
    """视场 (hx, hy) 下一批光线相对该视场主光线的 OPD（mm），参考球心在主光线与像面的交点。
    返回 (opd, ok)：ok 为假的光线（追迹出错、被渐晕或拦截）opd 为 nan。不去倾斜；主光线自身的 OPD 恒为 0。

    定义见 :func:`opd_from_trace`。``experimental`` 只放开反射面。
    """
    _check_opd(system, experimental)
    px = np.atleast_1d(np.asarray(px, float))
    py = np.atleast_1d(np.asarray(py, float))
    px, py = np.broadcast_arrays(px, py)
    block = trace(system, np.r_[0.0, px.ravel()], np.r_[0.0, py.ravel()], hx, hy)
    opd, ok = opd_from_trace(system, block, chief_index=0, experimental=experimental, hx=hx, hy=hy)
    return opd[1:], ok[1:]


def incoming_path(system: OpticalSystem, block, hx: float, hy: float) -> np.ndarray:
    """发射处到第 1 面交点的光程（mm）。RayBlock.opl 与 PLEN 一样从第 1 面计起，这一段要另补：
    无穷远物取交点在入射方向上的投影（同一入射等相位面），有限物距按每条光线首面交点相对物点的 z 取有符号距离。
    漏掉它时，第 1 面弯曲的镜头 OPD 差几百个波（sequential 案例对 OpticStudio OPDC 实测差 346–1092 个波）。"""
    first = np.c_[block.x[:, 0], block.y[:, 0], block.z[:, 0]]
    pose = system.items[0].launch_pose()
    first = first @ pose[:3, :3].T + pose[:3, 3]
    n0 = abs(system.n_before(0))
    if system.finite_object:
        ox, oy = system.object_point(hx, hy)
        origin = np.array([float(ox), float(oy), system.items[0].vertex_z - system.object_thickness])
        offset = first - origin
        return n0 * np.copysign(np.linalg.norm(offset, axis=1), offset[:, 2])
    fx, fy = system.field_slopes(hx, hy)
    direction = np.asarray([float(fx), float(fy), 1.0])
    direction /= np.linalg.norm(direction)
    return n0 * (first @ direction)


def reference_sphere(system: OpticalSystem, block, chief_index: int = 0) -> tuple[np.ndarray, float, float]:
    """参考球 (球心, 半径, 取根的符号)：球心在主光线像点，半径是出瞳平面沿主光线到像点的距离。"""
    z_pos, _ = exit_pupil(system)
    if not np.isfinite(z_pos):
        raise ValueError("出瞳在无穷远：请用平面参考（reference='planar'）而不是球面参考")
    k_img = len(system.items) - 1
    if int(block.error[chief_index]) != 0 or int(block.vig[chief_index]) != 0:
        raise ValueError("主光线追不到像面或被拦截，没有参考球面")
    C = np.array([block.x[chief_index, k_img], block.y[chief_index, k_img], block.z[chief_index, k_img]])
    # 奇数次反射后光线沿 −z 传播：方向还原成几何方向
    chief_n = system.items[-1].sign * block.n[chief_index, k_img]
    if abs(chief_n) < 1e-14:
        raise ValueError("主光线与像面相切，参考球半径没有定义")
    return C, abs(z_pos / chief_n), 1.0 if z_pos * chief_n > 0 else -1.0


def opd_from_trace(system: OpticalSystem, block, *, chief_index: int = 0,
                   experimental: bool = False, hx: float = 0.0, hy: float = 0.0, reference=None,
                   include_vignetted: bool = False, obscured_reference: bool = False, plane_normal=None):
    """从同一视场、包含主光线的追迹结果计算 OPD（mm），复用光程和像面交点。``hx``、``hy`` 必须是 block 的视场。
    include_vignetted=True 时也返回穿过遮挡后到达像面的几何光程差（对应逐条 OPDC）。

    参考球见 :func:`reference_sphere`；光程含发射处到第 1 面的一段（:func:`incoming_path`）。
    ``reference`` 给出别的系统的参考球时用它，OPD 仍相对本批的主光线：OpticStudio 的 OPDC/OPDM/OPDX 在非主波长上
    用的是主波长的参考球，球心和半径都取主波长（2026-11-10 真机：用本波长的参考球差 1.2e-2 个波，换成主波长后差 1e-10）。
    无穷远物、角度视场下与 OpticStudio OPDC 逐条对过（tests/rtc/test_case_truth.py，1e-5 个波以内）；
    有限物距与折叠平面镜对账见 tests/rtc/test_geometry_truth.py。``experimental`` 只放开反射面。"""
    _check_opd(system, experimental)
    k_img = len(system.items) - 1
    if int(block.error[chief_index]) != 0 or (block.vig[chief_index] and not obscured_reference):
        raise ValueError("主光线追不到像面或被拦截，没有参考球面")
    C, R, root_sign = reference_sphere(system, block, chief_index) if reference is None else reference
    incoming = incoming_path(system, block, hx, hy)
    sign = system.items[-1].sign
    n_img = abs(system.items[-1].n_after)

    def path(b):
        opl = b.opl[:, k_img] + b.phase[:, k_img] + incoming
        d = sign * np.stack([b.l[:, k_img], b.m[:, k_img], b.n[:, k_img]], axis=-1)
        P = np.stack([b.x[:, k_img], b.y[:, k_img], b.z[:, k_img]], axis=-1)
        diff = P - C[None, :]
        if system.lens.afocal_unit:
            normal = plane_normal
            if normal is None:
                if reference is None or system is system.primary_system():
                    normal = d[chief_index]
                else:
                    chief = trace(system.primary_system(), [0.], [0.], hx, hy)
                    normal = sign * np.array([chief.l[0, -1], chief.m[0, -1], chief.n[0, -1]])
            distance = (root_sign * R - diff @ normal) / (d @ normal)
            return -(opl + n_img * distance)
        bq = -(diff * d).sum(axis=1)
        cq = (diff * diff).sum(axis=1) - R * R
        # 延长到参考球面：s² − 2·bq·s + cq = 0，取出瞳所在一侧的根
        discriminant = bq * bq - cq
        s = bq + root_sign * np.sqrt(np.maximum(discriminant, 0.0))
        s = np.where(discriminant >= 0.0, s, np.nan)
        # 符号同 OpticStudio OPDC：光程比参考球面短为正（2026-10-28 对照，见 tests/test_paraxial_glass.py）；
        # Huygens 叠加里 ph = k·(phase0 − dist) 也要这个符号
        return -(opl + n_img * s)

    paths = path(block)
    opd = paths - paths[chief_index]
    ok = (block.error == 0) & np.isfinite(opd)
    if not include_vignetted:
        ok &= block.vig == 0
    return np.where(ok, opd, np.nan), ok


def opd_map(system: OpticalSystem, px=None, py=None, n: int = 32, kind: str = "square",
            wavefront: bool = True, remove_tilt: bool = True, hx: float = 0.0, hy: float = 0.0,
            *, experimental: bool = False):
    """OPD 图。返回 (opd, mask, px, py)，单位：``wavefront`` 真时是 waves，否则 mm。
    ``hx``、``hy`` 是归一化视场；mask 不含追迹出错、被渐晕或拦截的光线（它们的 opd 置 0）。

    若光路含相位光程尚未对账的面型，抛出 NotImplementedError。
    """
    if px is None or py is None:
        px, py, mask = pupil_grid(n, kind)
    else:
        px = np.atleast_1d(np.asarray(px, float))
        py = np.atleast_1d(np.asarray(py, float))
        mask = np.hypot(px, py) <= 1.0
    opd, ok = opd_rays(system, px, py, hx, hy, experimental=experimental)
    mask = mask & ok
    opd = np.where(ok, opd, 0.0)
    # 去掉 piston；再按需去掉倾斜（倾斜只让像点平移，不改变 Strehl——Zemax 的 STRH 与倾斜无关）
    opd = opd - opd[np.argmin(np.hypot(px, py))]
    if remove_tilt and mask.sum() >= 3:
        A = np.stack([np.ones(mask.sum()), px[mask], py[mask]], axis=1)
        coef, *_ = np.linalg.lstsq(A, opd[mask], rcond=None)
        opd = opd - (coef[0] + coef[1] * px + coef[2] * py)
    if wavefront:
        opd = opd / (system.wavelength * 1e-3)
    return opd, mask, px, py


def psf_fft(system: OpticalSystem, n: int = 64, pad: int = 2, kind: str = "square", *, experimental: bool = False):
    """FFT PSF：光瞳函数 A·exp(i2πW) 补零后做 FFT，取模方并归一化。"""
    if kind == "square" and pad == 2 and not system.lens.afocal_unit:
        from .analysis.diffraction import fft_image

        return fft_image([(system, 1.)], n=n, normalize=True, experimental=experimental)[0]
    opd, mask, px, py = opd_map(system, n=n, kind=kind, wavefront=True, experimental=experimental)
    if not mask.any():
        raise ValueError("没有可用光瞳采样点，无法计算 PSF")
    grid = np.zeros((n, n), dtype=complex)
    ix = np.clip(np.round((px + 1.0) / 2.0 * (n - 1)).astype(int), 0, n - 1)
    iy = np.clip(np.round((py + 1.0) / 2.0 * (n - 1)).astype(int), 0, n - 1)
    np.add.at(grid, (iy[mask], ix[mask]), np.sqrt(system.pupil_weight(px[mask], py[mask])) * np.exp(2j * np.pi * opd[mask]))
    m = n * pad
    psf = np.abs(np.fft.fftshift(np.fft.fft2(grid, s=(m, m)))) ** 2
    return psf / psf.max()


def _huygens_setup(system: OpticalSystem, n: int, kind: str):
    """出瞳采样：返回 (opd_mm, mask, P, C, R)。"""
    if system.lens.afocal_unit:
        raise NotImplementedError("afocal Huygens image sampling")
    if system.has_pose:
        raise NotImplementedError("Huygens pupil sampling for tilted or decentred systems")
    opd, mask, px, py = opd_map(system, n=n, kind=kind, wavefront=False)
    P, C, R = _pupil_frame(system, px, py, mask)
    return opd, mask, P, C, R


def _huygens_intensity(phase0, P, C, R, xs, ys, lam, reference: str = "planar", chunk: int = 16):
    """Huygens 叠加：出瞳每个采样点向像面每个点叠加子波。phase0 单位 mm，未归一化强度。"""
    k = 2.0 * np.pi / lam
    if reference == "spherical" and np.isfinite(R):
        # 球面参考：出瞳平面上的点到参考球面还有 r²/(2R) 的二次附加光程
        r2 = (P[:, 0] - C[0]) ** 2 + (P[:, 1] - C[1]) ** 2
        phase0 = phase0 - 0.5 * r2 / R
    z_img = C[2]
    field = np.zeros((len(ys), len(xs)), dtype=complex)
    for j0 in range(0, len(ys), chunk):
        j1 = min(j0 + chunk, len(ys))
        gx, gy = np.meshgrid(xs, ys[j0:j1])
        Q = np.stack([gx, gy, np.full(gx.shape, z_img)], axis=-1)
        diff = Q[None, :, :, :] - P[:, None, None, :]
        dist = np.sqrt((diff * diff).sum(axis=-1))
        dist = np.maximum(dist, 1e-9)
        ph = k * (phase0[:, None, None] - (dist - np.abs(C[2] - P[:, 2])[:, None, None]))
        field[j0:j1] = (np.exp(1j * ph) / dist).sum(axis=0)
    return np.abs(field) ** 2


def _planar_square(system, n, image_pixels, half_width):
    from .analysis.huygens import planar_image
    from .firstorder import wfno

    pitch = (system.wavelength*wfno(system.primary_system())/np.sqrt(n) if half_width is None
             else 2000*half_width/(image_pixels-1))
    chief = trace(system, [0.], [0.])
    coordinate = (np.arange(image_pixels)-image_pixels//2)*pitch*.001
    intensity = planar_image(system, 0., 0., pupil=n, pixels=image_pixels, delta=pitch)
    return intensity, coordinate+chief.x[0, -1], coordinate+chief.y[0, -1]


def psf_huygens(system: OpticalSystem, n: int = 24, image_pixels: int = 48,
                half_width: float | None = None, reference: str = "planar",
                kind: str = "square", chunk: int = 16):
    """Huygens PSF：出瞳每个采样点向像面每个点叠加子波。

    ``reference``：
    - ``planar``：方格光瞳按像面上的实际传播方向叠加平面波；
    - ``spherical``：再减去相对于参考球面的二次相位差 r²/(2R)。

    返回 ``(psf, xs, ys)``，xs/ys 是像面网格坐标（mm），psf 已归一化到峰值 1。
    """
    if kind == "square" and reference == "planar":
        intensity, xs, ys = _planar_square(system, n, image_pixels, half_width)
        return intensity/intensity.max(), xs, ys
    opd, mask, P, C, R = _huygens_setup(system, n, kind)
    xs, ys = _image_grid(system, C, half_width, image_pixels)
    psf = _huygens_intensity(opd[mask], P, C, R, xs, ys, system.wavelength * 1e-3,
                             reference=reference, chunk=chunk)
    return psf / psf.max(), xs, ys


def _image_grid(system: OpticalSystem, C, half_width, image_pixels: int):
    if half_width is None:
        # 以像方数值孔径定标：艾里半径 ≈ 0.61λ/NA，取 6 倍
        m = system.marginal_image_ray()
        na = abs(system.items[-1].n_after) * float(np.hypot(m[0], m[1]))
        half_width = 6.0 * 0.61 * (system.wavelength * 1e-3) / max(na, 1e-6)
    xs = C[0] + np.linspace(-half_width, half_width, image_pixels)
    ys = C[1] + np.linspace(-half_width, half_width, image_pixels)
    return xs, ys


def strehl_huygens(system: OpticalSystem, n: int = 24, image_pixels: int = 48,
                   half_width: float | None = None, reference: str = "planar",
                   kind: str = "square", chunk: int = 16) -> float:
    """单色 Huygens PSF 峰值与无像差峰值之比。评价函数 STRH 另用质心和半像元间距。

    分母用**同一组出瞳采样点、同一个像面网格、同一个参考相位设置**，只是把相位全置 0
    （即手册里"STRH 的结果受 Huygens 参考相位设置影响"的那一层要两边一致，否则比值无意义）。
    手册 §2.1.1.6.4 把 STRH 归为依赖 Huygens 积分的操作数。
    """
    if kind == "square" and reference == "planar":
        intensity, _, _ = _planar_square(system, n, image_pixels, half_width)
        return float(intensity.max())
    opd, mask, P, C, R = _huygens_setup(system, n, kind)
    xs, ys = _image_grid(system, C, half_width, image_pixels)
    lam = system.wavelength * 1e-3
    peak = _huygens_intensity(opd[mask], P, C, R, xs, ys, lam, reference=reference,
                              chunk=chunk).max()
    ideal = _huygens_intensity(np.zeros(int(mask.sum())), P, C, R, xs, ys, lam,
                               reference=reference, chunk=chunk).max()
    return float(peak / ideal)


def strehl(system: OpticalSystem, n: int = 32, kind: str = "square", *, experimental: bool = False) -> float:
    """Strehl = |Σ A·exp(i2πW)|² / (Σ A)²（= OPD 全零时的峰值归一化）。"""
    opd, mask, px, py = opd_map(system, n=n, kind=kind, wavefront=True, experimental=experimental)
    if not mask.any():
        raise ValueError("没有可用光瞳采样点，无法计算 Strehl")
    amplitude = np.sqrt(system.pupil_weight(px[mask], py[mask]))
    field = amplitude * np.exp(2j * np.pi * opd[mask])
    return float(np.abs(field.sum()) ** 2 / amplitude.sum()**2)


def rms_wavefront(system: OpticalSystem, n: int = 32, kind: str = "square", *, experimental: bool = False) -> float:
    """波前 RMS（waves，已去 piston 与倾斜）。"""
    opd, mask, _, _ = opd_map(system, n=n, kind=kind, wavefront=True, experimental=experimental)
    if not mask.any():
        raise ValueError("没有可用光瞳采样点，无法计算波前 RMS")
    w = opd[mask]
    return float(np.sqrt(np.mean((w - w.mean()) ** 2)))


def otf_fft(system: OpticalSystem, hx: float = 0.0, hy: float = 0.0, n: int = 64, aberrated: bool = True):
    """单色复 OTF 的切向、弧矢曲线和公用频率步长（有焦 cycles/mm，无焦为每角度单位的周期数），不同轴的物理步长由 otf_axes 单独给出。"""
    from .analysis.diffraction import interpolate, otf_axes

    (sagittal, sx), (tangential, sy) = otf_axes(system, hx, hy, n, aberrated)
    if sx != sy:
        sagittal = interpolate(sagittal, sx, sy*np.arange(n))
    return tangential, sagittal, sy


def mtf_fft(systems, hx: float = 0.0, hy: float = 0.0, frequencies=None, n: int = 64, aberrated: bool = True,
            *, method: str = "fft") -> dict:
    """多色 FFT MTF，在指定频率上叠加各波长的复 OTF。单色参考本波长，复色参考主波长像点。
    默认使用 FFT；pupil_autocorrelation 直接积分移位光瞳，能在任意频率求值，免去频率插值。"""
    from .analysis.diffraction import autocorrelation, mtf

    if method == "pupil_autocorrelation":
        if frequencies is None:
            raise ValueError("direct pupil autocorrelation needs the evaluation frequencies")
        return autocorrelation(systems, hx, hy, frequencies, n=n, aberrated=aberrated)
    if method != "fft":
        raise ValueError("method must be fft or pupil_autocorrelation")
    return mtf(systems, hx, hy, frequencies, n, aberrated)
