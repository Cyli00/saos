"""把 ``.zmx`` 变成可追迹的系统：材料、厚度、光阑、孔径、近轴量。"""

from __future__ import annotations

import copy
from dataclasses import dataclass, replace

import numpy as np

from . import geometry, grin, zmx
from .material import GlassCatalog, Medium, resolve

_CATALOG: GlassCatalog | None = None
AXIAL_PUPIL_PROBE_TYPES = frozenset({"STANDARD", "EVENASPH", "PARAXIAL", "BICONIC", "BICONICX", "BICONICZ", "TOROIDAL", "COORDBRK"})


def catalog() -> GlassCatalog:
    global _CATALOG
    if _CATALOG is None:
        _CATALOG = GlassCatalog()
    return _CATALOG


@dataclass
class Item:
    """一个面 + 它后面那段介质的追迹信息。"""

    index: int
    surface: zmx.Surface
    shape: geometry.Shape
    thickness: float          # 到下一面的轴向距离
    n_after: float            # 面后介质在working wavelength 下的折射率（反射之后带负号，见 OpticalSystem）
    semi: float
    is_stop: bool
    is_image: bool
    vertex_z: float
    focal: float | None = None  # PARAXIAL 面的焦距
    medium: Medium | None = None
    #: 反射面：方向按 d − 2(d·N)N 更新，面后介质的折射率带负号（OpticStudio 序列模式约定）
    reflect: bool = False
    #: 这一面之后的方向余弦符号 σ（反射一次翻一次）。追迹内部用几何方向，对外报告按 σ 乘回去，
    #: 与 OpticStudio 批量追迹一致：光线穿过奇数个反射面之后，它报的方向余弦仍是 σ·d。
    sign: float = 1.0
    wavelength: float = 0.0  # 微米，衍射面的光焦度要用

    axial_step: float = 0.0
    _relative: np.ndarray | None = None
    _absolute: np.ndarray | None = None

    @property
    def relative_pose(self):
        """本面局部系到上一面局部系的姿态；第一个面相对发射系。"""
        if self._relative is not None:
            return self._relative
        pose = np.eye(4)
        pose[2, 3] = self.axial_step
        return pose

    def launch_pose(self):
        """面坐标到发射坐标的姿态。"""
        if self._absolute is not None:
            return self._absolute
        pose = np.eye(4)
        pose[2, 3] = self.vertex_z
        return pose

    @property
    def type(self) -> str:
        return self.surface.type.upper()


def _paraxial_slope(it, height, slope, n, axis):
    if it.type == "RETROREF" and it.reflect:
        return slope
    if it.type == "PARAXIAL" and it.focal:
        return (n * slope - height / it.focal) / it.n_after
    if it.type == "PARAX_XY":
        power = it.surface.params.get(1 if axis == "x" else 2, 0.)
        return (n * slope - height * power) / it.n_after
    power = it.shape.vertex_curvature(axis) * (it.n_after - n)
    if it.shape.diffractive:
        power += it.shape.phase_power(it.wavelength)
    return (n * slope - height * power) / it.n_after


def _grin_translate(previous, height, slope, axis):
    a, b, c, d = previous.shape.paraxial_matrix(previous.thickness, axis)
    return a*height+b*slope, c*height+d*slope


def _grin_scale(item, x, y, slope2):
    from .dual import sqrt

    ratio = abs(item.n_after)/item.shape.paraxial_index(x, y, 0.)
    return ratio/sqrt(1.+slope2*(1.-ratio*ratio))


def paraxial_rays(items, y, u, n: float = 1.0, axis: str = "y"):
    """逐面近轴追迹，返回 [(y_at, u_before, u_after)]，y_at 是该面顶点处的光线高度。float 和 Dual 都可以。

    在光轴上它就是实光线的切向（iris、reflective、sequential 实测差 ≤ 4.4e-16）；单独保留是因为光瞳对设计变量的导数要二阶。
    """
    rows = []
    for k, it in enumerate(items):
        if k > 0:
            prev = items[k-1]
            if prev.type in grin.KINDS:
                y, u = _grin_translate(prev, y, u, axis)
                n = prev.sign*prev.shape.paraxial_index(0., 0., prev.thickness)
            else:
                y = y + u * prev.thickness
        if it.type == "ABCDSURF":
            y, ua = it.shape.paraxial(y, u, n, it.n_after, axis)
        else:
            ua = _paraxial_slope(it, y, u, n, axis)
        if it.type in grin.KINDS:
            xh, yh = (y, 0.) if axis == "x" else (0., y)
            ua = ua*_grin_scale(it, xh, yh, ua*ua)
        n = it.n_after
        rows.append((y, u, ua))
        u = ua
    return rows


def stop_transfer(items, stop: int, axis: str = "y"):
    """第 1 面到光阑面的近轴传递系数 (A, B)：y_stop = A·y1 + B·u1。入瞳、Float By Stop Size、OBNA 都由它们定义。"""
    if items[stop].type == "ABCDSURF":
        if stop == 0:
            return 1., 0.
        result = []
        for h, u in ((1., 0.), (0., 1.)):
            y, _, slope = paraxial_rays(items[:stop], h, u, axis=axis)[-1]
            result.append(y+items[stop-1].thickness*slope)
        return tuple(result)
    return paraxial_rays(items, 1.0, 0.0, axis=axis)[stop][0], paraxial_rays(items, 0.0, 1.0, axis=axis)[stop][0]


def na_pupil_radius(z_ep, object_distance: float, na: float):
    """OBNA 的入瞳半径：物点到入瞳的距离 × tanθ，物方 NA = sinθ（手册 §14.32，物方 n = 1）。"""
    return abs(z_ep + object_distance) * (na / np.sqrt(max(1e-300, 1.0 - na * na)))


def conjugate_power(items, distance, z_ep, axis="y"):
    """单位入瞳高度的近轴边缘光线在像方的负折合斜率，按给定物距追迹。"""
    if np.isfinite(distance):
        slope = 1 / (distance + z_ep)
        height = distance * slope
    else:
        height, slope = 1., 0.
    return -items[-2].n_after * paraxial_rays(items, height, slope, axis=axis)[-2][2]


def fno_pupil_radius(items, f_number: float, axis: str = "y"):
    """Image Space F/# 的近轴入瞳半径 = |EFL| / (2·F#)；近轴 EFL = −1/(u_像·n_像)，不依赖入瞳直径本身。"""
    if not (np.isfinite(f_number) and f_number > 0):
        raise ValueError(f"像方 F 数必须为有限正数，当前为 {f_number}")
    rows = paraxial_rays(items, 1.0, 0.0, axis=axis)
    u = rows[-2][2] if len(rows) >= 2 else rows[-1][2]
    u_v = float(np.ravel(getattr(u, "v", u))[0])
    if not np.isfinite(u_v) or abs(u_v) < 1e-14:
        raise ValueError("近轴边缘光线像方斜率为 0，无焦系统的像方 F 数入瞳半径无定义")
    n_img = abs(float(items[-2].n_after)) if len(items) >= 2 else 1.0
    return 1.0 / (2.0 * float(f_number) * n_img * abs(u))


def skew_exit_position(positive, negative, projected_direction, axial_direction):
    """异面轴旁光线按轴向投影迭代到两最近点之间。"""
    axial = np.asarray(axial_direction).flat[0].real
    if axial == 0:
        return negative
    ratio = 1 - projected_direction / axial_direction
    q = np.asarray(ratio).flat[0].real
    start = np.asarray(negative).flat[0].real
    width = np.asarray(positive - negative).flat[0].real
    if not (start and width and 0 < abs(q) < 1):
        return negative
    same_sign = np.signbit(start) == np.signbit(width)
    if q > 0 and same_sign:
        return negative
    steps = max(1, int(np.ceil((np.log(abs(width)) - np.log(abs(start))) / np.log(abs(q)))))
    if q < 0 and (steps % 2 == 1) != same_sign:
        steps += 1
    return negative * (1 - ratio ** steps)


class OpticalSystem:
    """一个结构、一个波长下的可追迹系统。

    ``sag_normals=True`` 在 Grid Sag 双线性模式、Polynomial 和 Q Freeform 的实光线中使用求交面的梯度，
    默认采用 OpticStudio 的法线。该计算选项只属于本次追迹，处方仍可用原生格式交换。

    ``grin_integration="native"`` 依处方步长推进。选 ``"error_controlled"`` 时，按局部误差自适应细分。

    ``media``：调用方持有的介质缓存，同一镜头环境与玻璃库下跨多次重建复用，
    改参数后重建系统时不必重算折射率。``primary``：同一结构主波长下的系统，非主波长系统借它取光阑半径。
    """

    def __init__(self, lens: zmx.Lens, wavelength_um: float | None = None, config: int | None = None,
                 aim_scale: tuple[float, float] | None = None, glasses: GlassCatalog | None = None,
                 media: dict | None = None, primary: "OpticalSystem | None" = None, allow_unverified: bool = False,
                 *, sag_normals: bool = False, grin_integration: str = "native"):
        # 只按手册定义实现、尚未与 OpticStudio 逐条对账的路径（有限物距发射、物高视场、按实光线定的 OBNA 光阑半径）
        # 默认拒绝；调用方显式打开时照算，结果须标 unverified
        if grin_integration not in ("native", "error_controlled"):
            raise ValueError("grin_integration must be native or error_controlled")
        self.grin_integration = grin_integration
        self.sag_normals = sag_normals
        self.allow_unverified = bool(allow_unverified)
        # 调用方可以给自己的玻璃库（例如 OpticStudio 实际使用的 Glasscat 目录）；默认用进程内共享的那份
        self.glasses = glasses if glasses is not None else catalog()
        # 默认用文件保存时选中的结构（MNUM 第 2 个数）。codex-r017 保存时停在第 5 个结构，
        # 拿结构 1 去比会差 2e-2 mm（rtc.geometry 模块说明「其它实测事实」）。
        self.config = lens.current_config if config is None else config
        if glasses is not None and lens.glass_lookup is None:
            lens = replace(lens, glass_lookup=glasses.get)
        lens = lens.configured(self.config)
        self.lens = lens
        self.aim_scale = aim_scale
        self.wavelength = wavelength_um if wavelength_um is not None else lens.wavelengths[lens.primary_wave - 1][0]
        self.primary = primary
        self._media = media if media is not None else {}
        self.items: list[Item] = []
        self.object_thickness = lens.surface(0).thickness
        z = 0.0
        image_index = max(s.index for s in lens.surfaces)
        # 带符号的折射率：每过一次反射面符号翻一次（OpticStudio 的序列模式约定，反射面之后介质不变）。
        # 这样同一套 Snell 与近轴公式在 n' = −n 时正好给出反射，光程按 |n|·路程累计。
        sigma, material_before = 1.0, 1.0
        incoming_medium = None
        for s in sorted(lens.surfaces, key=lambda s: s.index):
            if s.index == 0:
                continue
            shape = geometry.make(s, sag_normals=sag_normals)
            if s.type in grin.KINDS:
                shape.profile = grin.profile(s, self.wavelength, self.glasses.folder, lens.gradium_file,
                                             environment=lens.environment)
                n_material = grin.interface_index(shape.profile, 0., 0., 0.)
                if not np.isfinite(n_material) or n_material <= 0:
                    raise ValueError(f"surface {s.index}: invalid GRIN index at the vertex")
                medium = None
            else:
                medium, n_material = self._medium(s.material, s.local_environment)
            reflect = bool(getattr(medium, "reflect", False))
            if s.type == "COORDBRK":
                if s.before or s.after or s.reverse_after:
                    raise NotImplementedError("surface tilt/decenter on a coordinate break")
                if s.material is not None or s.curvature or s.conic:
                    raise ValueError(f"surface {s.index}: a coordinate break is a plane and inherits its medium")
                n_after = sigma * material_before
            elif reflect:
                sigma = -sigma
                n_after = sigma * material_before
            else:
                n_after = sigma * n_material
                material_before = n_material
            focal = s.params.get(1) if s.type.upper() == "PARAXIAL" else None
            item = Item(
                index=s.index,
                surface=s,
                shape=shape,
                thickness=lens.thickness(s.index, self.config),
                n_after=n_after,
                semi=s.semi_diameter,
                is_stop=s.is_stop,
                is_image=s.index == image_index,
                vertex_z=z,
                axial_step=self.items[-1].thickness if self.items else 0.0,
                focal=focal,
                medium=medium,
                reflect=reflect,
                sign=sigma,
                wavelength=self.wavelength,
            )
            if s.type == "ZONEPLAT":
                item.shape.media = incoming_medium, medium, lens.environment, reflect
            if not reflect and s.type != "COORDBRK":
                incoming_medium = medium
            self.items.append(item)
            if np.isfinite(item.thickness):
                z += item.thickness
        self._update_poses()
        for front, back in zip(self.items, self.items[1:]):
            if front.type in grin.KINDS:
                if back.reflect:
                    raise NotImplementedError(f"surface {front.index}: reflection back into a GRIN medium")
                pose = back.relative_pose
                if (back.shape.mode != geometry.kernel.CONIC or not np.allclose(pose[:3, :3], np.eye(3), rtol=0., atol=1e-15)
                        or np.any(pose[:2, 3] != 0.)):
                    raise NotImplementedError(f"surface {front.index}: GRIN exit requires an aligned conic surface")
        self.image_z = z
        self.stop = next((i for i, it in enumerate(self.items) if it.is_stop), None)

    def _update_poses(self):
        self.has_pose = any(it.surface.has_pose for it in self.items)
        self.consider_breaks = self.has_pose and self.lens.consider_coordinate_breaks
        if self.has_pose:
            absolute = np.eye(4)
            for it, relative in zip(self.items, geometry.relative_poses(self.items)):
                absolute = absolute @ relative
                it._relative, it._absolute = relative, absolute

    def global_matrix(self, index: int, ref: int | None = None):
        """局部点 p 在参考面 ref（缺省为 GLRS）坐标中的位置为 R @ p + t。"""
        ref = self.lens.global_reference if ref is None else ref

        def pose(i):
            if i == 0:
                if not self.finite_object:
                    raise ValueError("object surface is at infinity")
                matrix = np.eye(4)
                matrix[2, 3] = -self.object_thickness
                return matrix
            if not 1 <= i <= len(self.items):
                raise ValueError(f"surface {i} out of range")
            return self.items[i - 1].launch_pose()

        result = geometry.inverse_pose(pose(ref)) @ pose(index)
        return result[:3, :3], result[:3, 3]

    # ---- 材料 ----
    def _medium(self, spec, environment=None) -> tuple[Medium, float]:
        """面后介质与它在本波长下的折射率；同一 (材料, 波长) 只算一次。"""
        from .material import Model

        env = environment or self.lens.environment
        key = (spec, tuple(self.lens.catalogs), env, self.lens.environment)
        # 模型玻璃的连续参数每步都变，跨系统缓存只保留目录材料。
        cacheable = not isinstance(spec, Model)
        entry = self._media.get(key) if cacheable else None
        if entry is None:
            entry = (resolve(spec, self.glasses, self.lens.catalogs), {})
            if cacheable:
                self._media[key] = entry
        medium, values = entry
        n = values.get(self.wavelength)
        if n is None:
            n = values[self.wavelength] = float(medium.index(self.wavelength, env, reference=self.lens.environment))
        return medium, n

    def packed(self):
        """编译内核的面数据，首次调用时排好。"""
        if "_packed" not in self.__dict__:
            self._packed = geometry.pack(self)
        return self._packed

    def invalidate(self) -> None:
        """改过 items 之后调用：丢掉由面数据导出的缓存（内核数据、入瞳、光阑半径、Float By Stop Size 的入瞳半径）。"""
        z, step = 0.0, 0.0
        for it in self.items:
            it.vertex_z, it.axial_step = z, step
            it._relative = it._absolute = None
            step = it.thickness if np.isfinite(it.thickness) else 0.0
            z += step
        self.image_z = z
        self._update_poses()
        for name in ("_packed", "_entrance_pupil", "_exit_position", "_exit_pupil", "_stop_radius", "_stop_hits", "_float_pupil_radius", "_fno_pupil_radius"):
            self.__dict__.pop(name, None)
        self.primary = None

    def primary_system(self) -> "OpticalSystem":
        """当前面数据在主波长下的系统；直接改 items 的设计副本也必须同步。"""
        wavelength = self.lens.active_wavelengths[self.lens.primary_wave - 1][0]
        if wavelength == self.wavelength:
            return self
        if self.primary is None:
            lens = copy.deepcopy(self.lens)
            for it in self.items:
                surface = copy.deepcopy(it.surface)
                surface.thickness, surface.semi_diameter = it.thickness, it.semi
                lens.surfaces[lens.surfaces.index(lens.surface(it.index))] = surface
            for row in lens.mce:
                if row.op == "THIC" and row.config == self.config:
                    row.value = lens.surface(row.surface).thickness
            self.primary = OpticalSystem(lens, wavelength_um=wavelength, config=self.config,
                                         aim_scale=self.aim_scale, glasses=self.glasses,
                                         media=self._media, allow_unverified=self.allow_unverified, sag_normals=self.sag_normals,
                                         grin_integration=self.grin_integration)
        return self.primary

    def n_before(self, k: int) -> float:
        return 1.0 if k == 0 else self.items[k - 1].n_after

    # ---- 视场 ----
    @property
    def finite_object(self) -> bool:
        return bool(np.isfinite(self.object_thickness))

    def require_verified(self, what: str) -> None:
        """只按手册定义实现的路径：allow_unverified 为假时报 NotImplementedError，不给近似值。"""
        if not self.allow_unverified:
            raise NotImplementedError(f"{what} 只按 OpticStudio 手册定义实现，尚未与 OpticStudio 对账；"
                                      "需要时以 allow_unverified=True 构造系统，结果须标 unverified")

    def _field_scale(self) -> tuple[float, float]:
        fx = [f[0] for f in self.lens.fields] or [0.0]
        fy = [f[1] for f in self.lens.fields] or [0.0]
        if self.lens.field_normalization == "rectangular":
            return max(abs(v) for v in fx), max(abs(v) for v in fy)
        r = max(float(np.hypot(a, b)) for a, b in zip(fx, fy))
        return r, r

    def object_point(self, hx, hy):
        """有限物距：归一化视场 → 物面上的点 (x, y)；物面在第 1 面顶点之前 object_thickness 处。

        物高视场（FTYP 1）按 Hx、Hy 的归一化直接缩放。角度视场按手册"瞄准关时光线射向近轴入瞳"：
        主光线从物点射向入瞳中心、与 z 轴夹角为视场角，所以物点 = −tanθ·(z_ep + 物距)。z_ep 取主波长的：
        物点不随波长变（2026-11-05 OpticStudio 实测，三个波长的物点逐位相同）。
        """
        hx = np.asarray(hx, dtype=float)
        hy = np.asarray(hy, dtype=float)
        sx, sy = self._field_scale()
        if self.lens.field_type == "OP1":
            return hx * sx, hy * sy
        z_ep, _ = self.primary_system().entrance_pupil()
        if not np.isfinite(z_ep):
            raise NotImplementedError("angular field requires a finite pupil position")
        tx, ty = self.field_slopes(hx, hy)
        span = z_ep + self.object_thickness
        return -tx * span, -ty * span

    def field_slopes(self, hx, hy):
        """主波长下穿过入瞳中心的物方斜率，输入为归一化视场。"""
        sx, sy = self._field_scale()
        return self._field_slopes_native(np.asarray(hx) * sx, np.asarray(hy) * sy)

    def _field_slopes_native(self, x, y):
        if self.lens.field_type in ("ANGLE", "OP4"):
            if self.lens.field_type == "OP4" and (np.any(abs(x) >= 90) or np.any(abs(y) >= 90)):
                raise NotImplementedError("backward theodolite fields")
            return np.tan(np.radians(x)), np.tan(np.radians(y))
        if self.lens.field_type == "OP2":
            ref = self.primary_system()
            ep = ref.entrance_pupil()[0]
            return tuple(v * conjugate_power(ref.items, ref.object_thickness, ep, axis) for v, axis in ((x, "x"), (y, "y")))
        if self.lens.field_type == "OP3":
            from . import kernel

            ref = self.primary_system()
            if self.lens.ray_aiming or self.has_pose or np.any(self.lens.vignetting):
                raise NotImplementedError("real image height requires a centred lens without aiming or vignetting factors")
            x, y = np.broadcast_arrays(x, y)
            xy, inverse = np.unique(np.column_stack((x.ravel(), y.ravel())), axis=0, return_inverse=True)
            zero = np.zeros(len(xy))
            ep = np.full_like(zero, ref.entrance_pupil()[0])
            image = ref.packed()._replace(stop=len(ref.items) - 1)
            tx, ty, ok = kernel.aim_directions(image, zero, zero, ep, zero, zero, *xy.T)
            if not ok.all():
                raise ValueError("real image height chief ray did not converge")
            return tx[inverse].reshape(x.shape), ty[inverse].reshape(y.shape)
        raise NotImplementedError(f"field slopes for {self.lens.field_type}")

    # ---- 近轴 ----
    def _paraxial(self, y: float, u: float, k0: int = 0, n: float | None = None, axis: str = "y"):
        """逐面近轴追迹，见 :func:`paraxial_rays`。"""
        return paraxial_rays(self.items[k0:], y, u, self.n_before(k0) if n is None else n, axis)

    def paraxial_path(self, xy, slopes, last=None, *, real_surfaces=False):
        """考虑坐标断点的近轴光线：在各面局部顶点平面上传递，返回 (x,y,ux,uy)。"""
        dtype = np.result_type(*xy, *slopes, float)
        point = np.array([*xy, 0.0], dtype=dtype)
        direction = np.array([*slopes, 1.0], dtype=dtype)
        rows = []
        for k, it in enumerate(self.items if last is None else self.items[:last + 1]):
            n = self.n_before(k)
            if k and self.items[k-1].type in grin.KINDS:
                prev = self.items[k-1]
                for j, axis in enumerate(("x", "y")):
                    point[j], direction[j] = _grin_translate(prev, point[j], direction[j]/direction[2], axis)
                point[2], direction[2] = prev.thickness, 1.
                n = prev.sign*prev.shape.paraxial_index(0., 0., prev.thickness)
            frame = it.relative_pose
            rotation = frame[:3, :3].T
            point = rotation @ (point - frame[:3, 3])
            direction = rotation @ direction
            if abs(direction[2]) < 1e-15:
                raise ValueError(f"paraxial ray is parallel to surface {it.index}")
            if it.type == "ABCDSURF" or (real_surfaces and getattr(it.shape, "real_paraxial_step", False)):
                from . import kernel

                incoming = direction / np.linalg.norm(direction)
                local = self.packed().local_surface(k, diffraction=getattr(it.shape, "paraxial_diffraction", True))
                ray, error, _, _ = kernel.trace(local, *point, incoming)
                if error[0]:
                    raise ValueError(f"paraxial ray missed surface {it.index}")
                point, direction = ray[0, 0, :3], ray[0, 0, 3:6]
                direction = direction / direction[2]
                rows.append((point[0], point[1], direction[0], direction[1]))
                continue
            direction /= direction[2]
            point -= point[2] * direction
            for j, axis in enumerate(("x", "y")):
                direction[j] = _paraxial_slope(it, point[j], direction[j], n, axis)
            if it.type in grin.KINDS:
                direction[:2] *= _grin_scale(it, point[0], point[1], direction[0]**2 + direction[1]**2)
            rows.append((point[0], point[1], direction[0], direction[1]))
        return rows

    def aim_target(self, px, py):
        """光阑面上的瞄准目标点（毫米）。

        EPD：目标是 (px,py)×光阑半径。光阑半径取主波长的实际边缘光线（轴上、平行入射、高度 EPD/2）在光阑面的
        高度，所有波长共用（手册：光阑半径由主波长边缘光线追迹确定）。不读 LDE 的半口径：改过参数它就过时。
        2026-10-26 在光阑位于镜后的 4 面双胶合上与 OpticStudio 24.1 对照：它瞄准的光阑交点比这个半径短 2.8e-9（相对），
        是它自己的瞄准收敛误差；近轴高度 |A|·EPD/2 则差 1e-3 量级，不是它的定义。
        有限物距（含 OBNA）：见 :meth:`_marginal_stop_hits`，两向分开、带符号。``aim_scale`` 可用实测值覆盖。
        """
        px = np.asarray(px, dtype=float)
        py = np.asarray(py, dtype=float)
        if self.aim_scale is not None:
            rx, ry = self.aim_scale
            return px * rx, py * ry
        if self.stop is None:
            return px, py
        if self.lens.aperture_type == "FLOA":
            # Float By Stop Size：瞄准目标就是光阑的半口径本身，不经近轴换算（手册 §2.1.1.1）
            semi = self.stop_semi_diameter()
            return px * semi, py * semi
        if self.finite_object and self.lens.ray_aiming != 1:
            rx, ry = self._marginal_stop_hits()
            return px * rx, py * ry
        semi = self.stop_radius()
        return px * semi, py * semi

    def stop_radius(self) -> float:
        """EPD / FNO 系统的光阑半径：主波长的轴上实际边缘光线在光阑面的高度（见 :meth:`aim_target`），算一次后缓存。"""
        if getattr(self, "_stop_radius", None) is None:
            from .trace import stop_hits

            primary = self.lens.active_wavelengths[self.lens.primary_wave - 1][0]
            if primary != self.wavelength:
                ref = self.primary_system()
                self._stop_radius = ref.stop_radius()
                return self._stop_radius
            if self.finite_object or self.lens.ray_aiming == 1:
                if self.has_pose:
                    self.require_verified("变换坐标后的有限物距或近轴瞄准光阑半径")
                self._stop_radius = self._marginal_stop_height()
                return self._stop_radius
            ref = self
            h = self.pupil_radius() if self.lens.aperture_type in ("FNO", "WFNO") else self.lens.aperture_value / 2.0
            _, y = stop_hits(ref, np.array([0.0]), np.array([h]), np.array([0.0]), np.array([[0.0, 0.0, 1.0]]))
            self._stop_radius = abs(float(y[0]))
        return self._stop_radius

    def _marginal_stop_hits(self) -> tuple[float, float]:
        """有限物距：轴上物点射向近轴入瞳 x、y 边缘的两条实光线在光阑面的落点，带符号，两向分开算。

        OpticStudio 的光阑落点就是 (px·Rx, py·Ry)。piB（2026-11-05 实测）是 (−0.03752733·px, −0.02444421·py)：
        变形系统两向不同；入瞳是虚的时 px > 0 的光线朝 −x 走，所以是负的。
        """
        if getattr(self, "_stop_hits", None) is None:
            from .trace import stop_hits

            if self.lens.active_wavelengths[self.lens.primary_wave - 1][0] != self.wavelength:
                self._stop_hits = self.primary_system()._marginal_stop_hits()
                return self._stop_hits
            z_ep, _ = self.entrance_pupil()
            if not np.isfinite(z_ep):
                raise NotImplementedError("入瞳在无穷远（物方远心）时没有边缘光线定义")
            u = self.pupil_radius() / (z_ep + self.object_thickness)
            start = (np.zeros(1), np.zeros(1), np.array([-self.object_thickness]))
            norm = np.sqrt(1.0 + u * u)
            rx = float(stop_hits(self, *start, np.array([[u / norm, 0.0, 1.0 / norm]]))[0][0])
            ry = float(stop_hits(self, *start, np.array([[0.0, u / norm, 1.0 / norm]]))[1][0])
            if not (np.isfinite(rx) and np.isfinite(ry)):
                raise NotImplementedError("边缘光线追不到光阑面（手册：此时 OpticStudio 改用近轴光线定光阑半径，未实现）")
            self._stop_hits = (rx, ry)
        return self._stop_hits

    def _marginal_stop_height(self) -> float:
        """手册 §2.1.1.7：光阑半径由主波长下从物面中心出发的边缘光线追到光阑面确定；近轴瞄准用近轴光线，实际瞄准用实光线。
        边缘光线射向近轴入瞳边缘（y 方向）。"""
        from .trace import stop_hits

        if self.lens.ray_aiming == 1:
            return self._paraxial_stop_height()
        if self.finite_object:
            return abs(self._marginal_stop_hits()[1])
        z0, y0, d = 0., self.pupil_radius(), np.array([0., 0., 1.])
        _, y = stop_hits(self, np.array([0.0]), np.array([y0]), np.array([z0]), d[None, :])
        value = abs(float(y[0]))
        if not np.isfinite(value):
            raise NotImplementedError("边缘光线追不到光阑面（手册：此时 OpticStudio 改用近轴光线定光阑半径，未实现）")
        return value

    def _paraxial_stop_height(self) -> float:
        """轴上物点射向近轴入瞳边缘的近轴光线在光阑面的高度。"""
        r = self.pupil_radius()
        if not self.finite_object:
            return abs(float(self._paraxial(r, 0.0)[self.stop][0]))
        z_ep, _ = self.entrance_pupil()
        if not np.isfinite(z_ep):
            raise NotImplementedError("入瞳在无穷远（物方远心）时没有边缘光线定义")
        u = r / (z_ep + self.object_thickness)
        return abs(float(self._paraxial(u * self.object_thickness, u)[self.stop][0]))

    def pupil_transfer(self, axis: str = "y") -> float:
        """从第 1 面到光阑面的近轴传递系数 B：y_stop = B·u0（锚在第 1 面轴上）。"""
        if self.stop is None:
            return 0.0
        return stop_transfer(self.items, self.stop, axis)[1]

    def entrance_pupil(self) -> tuple[float, float]:
        """(入瞳相对第 1 面的位置 z_ep, 光阑的顶点 z)。z_ep=inf 表示入瞳在无穷远。"""
        if "_entrance_pupil" not in self.__dict__:
            self._entrance_pupil = self._find_entrance_pupil()
        return self._entrance_pupil

    def _find_entrance_pupil(self) -> tuple[float, float]:
        if self.stop is None:
            return 0.0, self.items[0].vertex_z
        if self.lens.telecentric_object:
            return 1e10, self.items[self.stop].vertex_z
        if self.consider_breaks:
            slope = np.tan(np.deg2rad(0.001))
            height = 0.0
            for _ in range(30):
                y = self.paraxial_path((0, height + 1e-30j), (0, slope), self.stop)[-1][1]
                if abs(y.real) < 1e-14:
                    return -height / slope, self.items[self.stop].vertex_z
                derivative = y.imag / 1e-30
                if abs(derivative) < 1e-14:
                    return float("inf"), self.items[self.stop].vertex_z
                height -= y.real / derivative
            raise NotImplementedError("paraxial entrance pupil did not converge")
        A, B = stop_transfer(self.items, self.stop)
        if abs(A) < 1e-12:
            return float("inf"), self.items[self.stop].vertex_z
        return B / A, self.items[self.stop].vertex_z

    def _real_exit_position(self):
        """由像面两条轴旁主光线的最近点与轴向投影迭代求出瞳 z。"""
        from .trace import _trace_block, aim, aiming

        primary = self.primary_system()
        if primary is not self:
            return primary._real_exit_position()
        if hasattr(self, "_exit_position"):
            return self._exit_position
        zero = np.zeros(2)
        ep, _ = self.entrance_pupil()
        if not np.isfinite(ep):
            raise NotImplementedError("tilted system with an entrance pupil at infinity")

        paired = self.has_pose or any(getattr(it.shape, "real_exit_pupil", False) for it in self.items)

        def rays(height):
            if self.lens.ray_aiming and not paired:
                from .trace import aimed_exit_probe

                return aimed_exit_probe(self, height, 0., maximum)
            field = np.array([height, -height])
            span = self.object_thickness + ep
            if self.finite_object and span == 0:
                raise NotImplementedError("exit pupil probe at an object coincident with the entrance pupil")
            if not self.has_pose and self.lens.field_type != "OP1":
                _, slopes = self._field_slopes_native(zero, field)
            else:
                slopes = -field / span if self.finite_object else np.tan(np.deg2rad(field))
            if self.finite_object:
                z = np.full(2, -self.object_thickness)
                y = -span * slopes
            else:
                z = np.full(2, ep)
                y = zero
            d = np.column_stack((zero, slopes, np.ones(2)))
            d /= np.linalg.norm(d, axis=1)[:, None]
            start = (zero, y, z, d)
            if aiming(self):
                start = aim(self, *start, zero, zero)
            return _trace_block(self, zero, zero, start=start)

        maximum = max((np.hypot(x, y) for x, y, _ in self.lens.fields), default=0.0)
        gradient = any(it.type in grin.KINDS for it in self.items)
        height = 0.0001 if gradient else 0.01
        for attempt in range(10):
            block = rays(height)
            directions = np.column_stack((block.l[:, -1], block.m[:, -1], block.n[:, -1]))
            cosine = 1 - 2 * directions[0, :2] @ directions[0, :2] if len(directions) == 1 else directions[0] @ directions[1]
            if gradient:
                if np.any(block.error):
                    raise ValueError("GRIN exit pupil chief ray misses a surface")
                if cosine < 0.9999 or attempt == 2:
                    break
                height *= 10.
            else:
                if not np.any(block.error) and cosine >= 0.9999:
                    break
                height *= 0.1
        else:
            raise NotImplementedError("exit pupil chief rays cannot be traced near the axis")
        if 0 < maximum < height:
            block = rays(maximum)
            if np.any(block.error):
                raise ValueError("exit pupil chief ray misses a surface")
            directions = np.column_stack((block.l[:, -1], block.m[:, -1], block.n[:, -1]))
        positions = np.column_stack((block.x[:, -1], block.y[:, -1], block.z[:, -1]))
        if not paired:
            m, n = directions[0, 1:]
            return positions[0, 2] - positions[0, 1] * n / m if m else -np.inf
        parameters, _, rank, _ = np.linalg.lstsq(directions.T * [1.0, -1.0], positions[1] - positions[0], rcond=None)
        if rank < 2:
            return -np.inf
        positive, negative = positions[:, 2] + parameters * directions[:, 2]
        self._exit_position = skew_exit_position(
            positive, negative, directions[0, 2] * (directions[0] @ directions[1]), directions[1, 2]
        )
        return self._exit_position

    @property
    def posed_exit_probe(self):
        """有位姿时已对账的主光线与正 Y 近轴瞳光线出瞳探针。"""
        return (self.has_pose and not self.finite_object and self.lens.aperture_type == "EPD"
                and self.lens.field_type == "ANGLE" and not self.lens.ray_aiming
                and not np.any(self.lens.vignetting))

    def exit_pupil(self) -> tuple[float, float]:
        """出瞳：光阑被其后各面成像。返回 (相对像面的位置, 相对光阑半口径的放大率)。

        已对账的同轴面型用轴旁主光线与 Py=0.001 求位置、直径，探针忽略渐晕。Binary 2 用正负瞳高之差求直径。
        其余面型保留近轴放大率；带位姿或指定双主光线探测的面型取两条主光线的最近处求位置。
        """
        if self.stop is None:
            return 0.0, 1.0
        if self.posed_exit_probe:
            from .trace import _trace_block

            primary = self.primary_system()
            if primary is not self:
                return primary.exit_pupil()
            if not hasattr(self, "_exit_pupil"):
                z = self._real_exit_position()
                if not np.isfinite(z):
                    return z, float("inf")
                step = .001
                block = _trace_block(self, [0., 0.], [0., step])
                if np.any(block.error) or np.any(block.n[:, -1] == 0):
                    raise ValueError("exit pupil sampling rays missed the image")
                t = (z - block.z[:, -1]) / block.n[:, -1]
                x = block.x[:, -1] + t * block.l[:, -1]
                y = block.y[:, -1] + t * block.m[:, -1]
                self._exit_pupil = z, np.hypot(x[1] - x[0], y[1] - y[0]) / (step * self.stop_pupil_radius())
            return self._exit_pupil
        special_pupil = any(getattr(it.shape, "real_exit_pupil", False) for it in self.items)
        if any(it.type in grin.KINDS for it in self.items):
            from .trace import trace

            primary = self.primary_system()
            if primary is not self:
                return primary.exit_pupil()
            if hasattr(self, "_exit_pupil"):
                return self._exit_pupil
            position = self._real_exit_position()
            if not np.isfinite(position):
                return position, float("inf")
            step = .001
            block = trace(self, [0., 0.], [step, 0.])
            if np.any(block.error) or np.any(block.n[:, -1] == 0):
                raise ValueError("GRIN exit pupil sampling rays missed the image")
            travel = (position-block.z[:, -1])/block.n[:, -1]
            x = block.x[:, -1] + block.l[:, -1]*travel
            y = block.y[:, -1] + block.m[:, -1]*travel
            radius = np.hypot(x[0]-x[1], y[0]-y[1])/step
            self._exit_pupil = position, radius/self.stop_pupil_radius()
            return self._exit_pupil
        if not self.has_pose and any(it.surface.type == "BINARY_2" for it in self.items):
            from .trace import trace

            position = self._real_exit_position()
            if not np.isfinite(position):
                return position, float("inf")
            # 24.1 的 EXPP/EXPD 用实光线：N=0 时首项只影响近轴光焦度。
            step = 0.001
            block = trace(self, [0., 0.], [-step, step])
            if np.any(block.error) or np.any(block.n[:, -1] == 0):
                raise ValueError("Binary 2 exit pupil sampling rays missed the image")
            hits = block.y[:, -1] + block.m[:, -1]/block.n[:, -1] * (position-block.z[:, -1])
            diameter = abs(hits[1]-hits[0])/step
            return position, diameter/(2*self.stop_pupil_radius())
        if not self.has_pose and all(it.type in AXIAL_PUPIL_PROBE_TYPES for it in self.items) and self.lens.field_type in ("ANGLE", "OP1", "OP4", "OP2", "OP3"):
            if self.lens.ray_aiming and any(v for i, v in enumerate(self.lens.pupil_shift) if i not in (0, 3)):
                raise NotImplementedError("transverse pupil shift or compression in exit pupil probes")
            from .trace import _trace_block, launch

            primary = self.primary_system()
            if primary is not self:
                return primary.exit_pupil()
            if hasattr(self, "_exit_pupil"):
                return self._exit_pupil
            z = self._real_exit_position()
            if not np.isfinite(z):
                return z, float("inf")
            px, py = np.zeros(1), np.array([0.001])
            if self.lens.ray_aiming:
                from .trace import aimed_exit_probe

                block = aimed_exit_probe(self, 0., py[0], 0.)
            elif self.lens.aperture_type == "CONE":
                slope = py * np.tan(np.deg2rad(self.lens.aperture_value))
                cosine = np.cos(np.arctan(slope))
                # 真机出瞳探针从余弦反求正弦，极小锥角下的舍入进入 EXPD。
                direction = np.column_stack((px, np.sqrt(1 - cosine*cosine), cosine))
                start = px, px, np.full_like(px, -self.object_thickness), direction
                block = _trace_block(self, px, py, start=start)
            else:
                block = _trace_block(self, px, py, start=launch(self, px, py))
            if block.error[0] or block.n[0, -1] == 0:
                raise ValueError("exit pupil marginal probe cannot reach the image")
            height = block.y[0, -1] + (z - block.z[0, -1]) * block.m[0, -1] / block.n[0, -1]
            stop_radius = self.stop_pupil_radius()
            if not stop_radius:
                raise ValueError("exit pupil magnification is undefined for zero stop radius")
            self._exit_pupil = z, abs(height) / (py[0] * stop_radius)
            return self._exit_pupil
        r1 = self._paraxial(1.0, 0.0, k0=self.stop)
        r2 = self._paraxial(0.0, 1.0, k0=self.stop)
        # 最后一面之后还有一段到像面（像面就是最后一项），用像面处的光线
        yA, uA = r1[-1][0], r1[-1][2]
        yB, uB = r2[-1][0], r2[-1][2]
        # 出瞳在过光阑中心的光线（B）与光轴的交点；放大率取光阑边缘出发的光线（A）在那里的高度。
        # 此前取 A、B 两条线的交点，与 OpticStudio 不符（piB 的 EXPP：旧 +0.2665，新 −0.226188 与 golden 一致）
        real = self.has_pose or special_pupil
        if abs(uB) < 1e-300:
            return self._real_exit_position() if real else float("-inf"), float("inf")
        z = -yB / uB                  # 相对像面的偏移（负为在像面之前）
        return self._real_exit_position() if real else z, abs(yA + uA * z)

    # ---- 视场渐晕因子 ----
    def vignetting_factors(self, hx, hy) -> np.ndarray:
        """视场渐晕：取原生物理坐标下曼哈顿距离最近的表内视场，等距取首行。

        由 iris_vignetting、iris_set_vignetting 的 4 个表外视场反解所得；(0.26, 0.72)、(1, 0) 排除了欧氏距离。
        矩形归一化视场 (0.5, 0) 到前两行等距，实测取第一行。浮点与 AD 共用此映射。
        """
        hx, hy = np.broadcast_arrays(np.atleast_1d(np.asarray(hx, float)),
                                     np.atleast_1d(np.asarray(hy, float)))
        if not np.all(np.isfinite(hx)) or not np.all(np.isfinite(hy)):
            raise ValueError("视场坐标必须有限")
        rows = self.lens.vignetting or []
        out = np.zeros(hx.shape + (5,))
        if not rows or not np.any(rows):
            return out
        sx, sy = self._field_scale()
        fields = np.asarray([(x, y) for x, y, _ in self.lens.fields], dtype=float)
        factors = np.zeros((len(fields), 5))
        factors[:min(len(rows), len(fields))] = rows[:len(fields)]
        points = np.column_stack([(hx * sx).ravel(), (hy * sy).ravel()])
        nearest = np.abs(points[:, None, :] - fields).sum(axis=2).argmin(axis=1)
        return factors[nearest].reshape(hx.shape + (5,))

    def vignetted_pupil(self, px, py, hx, hy):
        """按渐晕因子把归一化光瞳坐标变成实际入瞳上的点（手册「Vignetting Factors」）：

        先 ``Px' = VDX + Px·(1−VCX)``、``Py' = VDY + Py·(1−VCY)``（偏心 + 压缩），再绕光轴转 ``VAN``（度）。
        只影响发射位置，不改变内核追迹。
        """
        px = np.asarray(px, dtype=float)
        py = np.asarray(py, dtype=float)
        f = self.vignetting_factors(hx, hy)
        vdx, vdy, vcx, vcy, van = (f[..., k] for k in range(5))
        if not np.any(vdx) and not np.any(vdy) and not np.any(vcx) and not np.any(vcy) and not np.any(van):
            return px, py
        qx = vdx + px * (1.0 - vcx)
        qy = vdy + py * (1.0 - vcy)
        th = np.radians(van)
        c, s = np.cos(th), np.sin(th)
        return qx * c - qy * s, qx * s + qy * c

    # ---- 孔径 ----
    def angular_frequency_cutoff(self):
        """无焦像空间中每系统角度单位的截止频率。"""
        diameter = 2 * self.exit_pupil()[1] * self.stop_pupil_radius()
        return diameter * zmx.RADIANS_PER_UNIT[self.lens.afocal_unit] / (.001 * self.wavelength)

    def pupil_weight(self, px, py):
        """切趾的相对功率，取应用视场渐晕前的归一化光瞳坐标。"""
        rho2 = np.asarray(px)**2 + np.asarray(py)**2
        if self.lens.apodization == "Uniform":
            return np.ones_like(rho2, dtype=float)
        if self.lens.apodization == "Gaussian":
            return np.exp(-2 * self.lens.apodization_factor * rho2)
        z, radius = self.pupil_reference()
        return (1 + rho2 * (radius / (self.object_thickness + z))**2)**-1.5

    def equal_flux_pupil(self, pupil):
        """点列和几何 MTF 的等功率样点，用径向累积功率的逆函数变换单位圆。"""
        kind = self.lens.apodization
        if kind == "Uniform" or (kind == "Gaussian" and self.lens.apodization_factor == 0) or (kind == "CosineCubed" and self.lens.aperture_type == "CONE"):
            return pupil
        area = np.clip(np.sum(pupil*pupil, axis=1), 0., 1.)
        if kind == "Gaussian":
            rate = 2*self.lens.apodization_factor
            if rate < 1.:
                mapped = -np.log1p(area * np.expm1(-rate)) / rate
            else:
                with np.errstate(divide="ignore"):
                    mapped = -np.logaddexp(np.log1p(-area), np.log(area)-rate) / rate
        else:
            z, radius = self.pupil_reference()
            a = (radius / (self.object_thickness + z))**2
            if not a:
                # 无限物距的 cos³ 批量光线强度为一，点列和几何 MTF 的等通量样点却全部落在瞳心。
                return np.zeros_like(pupil)
            root = np.sqrt(1+a)
            q = area * a / (root*(1+root))
            mapped = q*(2-q) / (a*(1-q)**2)
        return pupil * np.sqrt(np.maximum(mapped, 0.) / np.where(area, area, 1.))[:, None]

    def stop_semi_diameter(self) -> float:
        """光阑面的半口径（Float By Stop Size 用它定义孔径；文件里 DIAM 与浮动孔径同值）。"""
        if self.stop is None:
            raise NotImplementedError("系统里没有光阑面，Float By Stop Size 没有定义")
        it = self.items[self.stop]
        semi = float(it.semi or it.surface.ap_max)
        if not (np.isfinite(semi) and semi > 0):
            raise NotImplementedError(f"光阑面 {it.index} 的半口径为 {semi}，不能用于 Float By Stop Size")
        return semi

    def float_stop_pupil_radius(self) -> float:
        """Float By Stop Size 的入瞳半径 = 光阑半口径 / |A|，A 是第 1 面到光阑面的近轴横向传递系数。

        实测三类镜头共 38 个变体，含强正负光焦度与倾斜光阑，真机按近轴传递标定。
        强球差镜头实际边缘光线超过光阑半径 24.88%，仍使用近轴直径。
        """
        if getattr(self, "_float_pupil_radius", None) is None:
            if self.stop is None:
                raise NotImplementedError("系统里没有光阑面，Float By Stop Size 没有定义")
            transfer = (self.paraxial_path((0, 1), (0, 0), self.stop)[-1][1] if self.consider_breaks
                        else stop_transfer(self.items, self.stop)[0])
            if not (np.isfinite(float(transfer)) and float(transfer) != 0.0):
                raise NotImplementedError("第 1 面到光阑面的近轴传递系数为 0，Float By Stop Size 的入瞳半径无定义")
            self._float_pupil_radius = self.stop_semi_diameter() / abs(float(transfer))
        return self._float_pupil_radius

    def stop_pupil_radius(self) -> float:
        """光阑面处的边缘光线高度：瞄准 off 时用近轴高度，其余用 :meth:`stop_radius`；FLOA 用指定半口径。

        EXPD 用它：reflective 案例的光阑半口径是 45 mm 而边缘光线只到 40 mm，OpticStudio 报的 EXPD 51.65 = 2×0.6456×40。
        """
        if self.lens.aperture_type == "FLOA":
            return self.stop_semi_diameter()
        # 光阑在反射镜之后时两种高度才分得开（reflective_stop_on_secondary）：瞄准 off 的 EXPD 18.94419 是近轴高度
        # 9.46349 算出的，瞄准 real 的 18.97750 是实际高度 9.48013 算出的。有限物距同样如此（2026-11-05，6 组 NA/物距差 ≤ 5.5e-8）
        if self.lens.ray_aiming == 0:
            return self._paraxial_stop_height()
        return self.stop_radius()

    def pupil_radius(self) -> float:
        if self.lens.aperture_type == "EPD":
            return self.lens.aperture_value / 2.0
        if self.lens.aperture_type == "FLOA":
            return self.float_stop_pupil_radius()
        if self.lens.aperture_type == "FNO":
            # 焦距按主波长算（同 pupil_reference 冻在主波长上），否则各波长的入瞳半径随色散不同
            if self.lens.active_wavelengths[self.lens.primary_wave - 1][0] != self.wavelength:
                return self.primary_system().pupil_radius()
            if getattr(self, "_fno_pupil_radius", None) is None:
                self._fno_pupil_radius = float(fno_pupil_radius(self.items, self.lens.aperture_value))
            return self._fno_pupil_radius
        z_ep, _ = self.entrance_pupil()
        if self.lens.aperture_type == "CONE":
            span = self.object_thickness + z_ep
            if not (np.isfinite(span) and span > 0 and 0 < self.lens.aperture_value < 90):
                raise ValueError("object cone angle requires a positive pupil distance and a half angle between 0 and 90 degrees")
            return span * np.tan(np.deg2rad(self.lens.aperture_value))
        if self.lens.aperture_type == "WFNO":
            ref = self.primary_system()
            power = conjugate_power(ref.items, ref.object_thickness, ref.entrance_pupil()[0])
            if not power:
                raise NotImplementedError("paraxial working F/# is undefined for a parallel image cone")
            return 0.5 / (self.lens.aperture_value * abs(power))
        if self.lens.aperture_type != "OBNA":
            raise NotImplementedError(f"system aperture {self.lens.aperture_type}")
        if not np.isfinite(z_ep):
            return float(self.lens.aperture_value)
        return na_pupil_radius(z_ep, self.object_thickness if self.finite_object else 0.0, self.lens.aperture_value)

    def pupil_reference(self) -> tuple[float, float]:
        """发射用的入瞳 (位置 z_ep, 半径 R)，按**主波长**定，所有波长共用。

        2026-11-04 与 OpticStudio 24.1 实测（iris 案例）：同一光瞳坐标在 F 线与 C 线上打在面 1 的交点逐位相同，
        说明它把入瞳位置和半径都冻在主波长上；rtc 早先按各波长自己的色散算 z_ep，两条谱线在面 1 差 6.9e-3 mm。
        """
        primary = self.lens.active_wavelengths[self.lens.primary_wave - 1][0]
        if abs(primary - self.wavelength) <= 1e-15:
            return self.entrance_pupil()[0], self.pupil_radius()
        ref = self.primary_system()
        return ref.entrance_pupil()[0], ref.pupil_radius()

    def marginal_image_ray(self):
        """像方边缘光线的方向余弦（用于定标 PSF 网格与 NA）。"""
        from .trace import trace

        b = trace(self, [1.0], [0.0])
        k = len(self.items) - 1
        return (float(b.l[0, k]), float(b.m[0, k]), float(b.n[0, k]))
