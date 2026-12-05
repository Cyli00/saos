r"""面型：把 .zmx 的面参数换成内核的参数行，矢高和求交都在 rtc.kernel 里只有一份。

参数编号按手册（对照表见下文）。面型类只回答内核不管的事：顶点曲率、
是否对过账、OPD 能不能算。``vertex_curvature`` 可以吃 Dual，光瞳对设计变量的导数要用。

面型参数对照表：parN ↔ OpticStudio 参数表 ↔ .zmx 字段
====================

参数语义以公开 ZOS-API 的网格、逐面光线和往返存盘实测为准。

手册出处为安装目录附带手册的纯文本提取（`manual.txt`，章节号即手册章节号）。

## 面型 → 参数

### 坐标断点、面偏心和倾斜（OpticStudio 24.1，2026-12-05）

COORDBRK 自身就是新坐标系里的平面，继承入射介质。Par1–5 为 dx、dy、tx、ty、tz；
角度用度，旋转遵循右手法则。局部点到前一坐标系的变换为 R·p+t。Par6 为零时
R=Rx·Ry·Rz，t=(dx,dy,0)；非零时 R=Rz·Ry·Rx，t=R·(dx,dy,0)。厚度最后沿新 z 轴施加。
面属性 SCBD 行按 side、order、mode、dx、dy、tx、ty、tz 存。side=1/2 为前/后；
显式 mode=0，面后恢复 mode=2，文件同时写反序、反号的五个数，等价于面前刚体变换的逆。
REAX/Y/Z 和 REAA/B/C 用本面坐标，RAGX/Y/Z、RAGA/B/C 用 GLRS 指定的全局参考面。
GLCA/B/C 给面局部 z 轴在全局的三个分量；GLCR 的 Int2=1…9 按行取矩阵元素。
PICB 1 是缺省的“忽略坐标断点”，近轴追迹沿展开轴累积厚度。PICB 0 则把近轴光线变到本面顶点平面后按顶点光焦度折射。CB0 探针三个波长的
EFFL 等于 −h/u′；EPD 从 h=直径×1e−4 起步，FLOA/FNO 从 0.1 mm 起步。
出射 y 方向余弦绝对值超过 0.2 时将 h 除十，最多九次。CB0 到 h=1e−12 mm，
主波长为 −4.573296933092495e−12 mm；
忽略断点时同镜头为 100.53478118646503 mm。
PICB 0 的入瞳位置由固定 x=0、y 斜率 tan(0.001°) 的近轴光线求得：调面 1 的 y 高度 h，
使光阑局部 y=0，ENPP=−h/tan(0.001°)。浮动光阑用起点 h=1 mm 的平行光线的
局部光阑高度定入瞳半径，不减去 h=0 时的落点。
45° 折镜的第二次同向断点之后，几何方向沿局部 −z、后续厚度为负；批量方向余弦和
REAA/B/C 乘镜面奇偶符号 σ，全局方向只旋转这个报告向量。孔径裁剪、自动口径的径向高度
都在本面量，断点自身的自动半口径为零。倾斜光阑配 Float By Stop Size 时，近轴和实际
瞄准的目标都是光阑本面 (Px·半径, Py·半径)。两种瞄准及缓存开关的真机停止残差不同，
18 组录制中，rtc 与真机的最坏交点差为 3.06e−8 mm。
出瞳实测接近 ±0.01°（有限物距 ±0.01 mm 物高）两条主波长主光线的最近点，
两出射方向点积低于 0.9999 时将探针视场除十，再受实际最大径向视场限制。
取负视场线上该点的像面局部 z；空间异面光线的 EXPP 最大差 1.93e−6 mm。参考球以局部主光线
像点为球心，半径 |EXPP / n_chief|；OPD 加上物面到首面在发射系中的光程。

### Standard（§2.3.1.2，LDE 列）

| 量 | 来源 |
|---|---|
| 曲率 c | LDE "半径" 列，`.zmx` `CURV` |
| 圆锥系数 k | LDE "圆锥系数" 列，`.zmx` `CONI` |

`z = cρ²/(1+√(1−(1+k)c²ρ²))`。
**已实测**：`ORACLE.md` §2 的 SSAG 对照（R=50，h=1 与 h=6 一致到 1e-15）。

### Even Asphere（§2.3.1.2.24）

| 参数 | 含义 | `.zmx` |
|---|---|---|
| 1–8 | ρ²、ρ⁴ … ρ¹⁶ 的系数 α₂…α₁₆（**无归一化半径**） | `PARM 1..8` |

**已实测**（差分探测，`oracle/campaign_EvenAspheric.json`）：8 个参数逐个扰动，
幂次拟合得到 2.0000 / 4.0000 / … / 16.0000，缩放因子全部 = 1.0e-3（即扰动值本身），
证明无归一化。手册参数表同样只写 "1–8"。

### Biconic（`.zmx` 里写作 `BICONICX`，§2.3.1.2.7）

| 参数 | 含义 | `.zmx` |
|---|---|---|
| LDE 半径列 | **Y 方向**曲率半径 Ry | `CURV`（存曲率 1/R） |
| LDE 圆锥列 | **Y 方向**圆锥常数 ky | `CONI` |
| 1 | X 方向曲率半径 Rx（0 = 无穷） | `PARM 1` |
| 2 | X 方向圆锥常数 kx | `PARM 2` |

`z = (cx x² + cy y²)/(1 + √(1 − (1+kx)cx²x² − (1+ky)cy²y²))`，`cx=1/Rx`，`cy=1/Ry`。

证据：手册正文 "The radius in the x direction is set in the parameter 1 column" +
参数表 `1 → Rx, 2 → kx`；以及任务脚本自己的写法
（`fixtures/scripts/piA/compare_index_pairs.py` 的 `set_biconic`：`Radius=Ry, Conic=Ky,
Par1=Rx, Par2=Kx`）。数值旁证：pi-A r012 面 4 的 `CURV=-0.2`（Ry=−5）与 `PARM 1=-4.999459`
（Rx≈−5）、`CONI=-14.999979` 与 `PARM 2=-14.932061` 两两接近，符合"口径 0.115 mm 的近似对称透镜"。

### Biconic Zernike（§2.3.1.2.8）

| 参数 | 含义 | `.zmx` |
|---|---|---|
| 0 | 外推标志（0 = 归一化半径外忽略 Zernike 项） | `PARM 0` |
| 1 | X 方向曲率半径 Rx | `PARM 1` |
| 2 | X 方向圆锥常数 kx | `PARM 2` |
| 3 | Zernike 项数（最大 210） | `PARM 3` |
| 4 | Zernike 归一化半径 | `PARM 4` |
| 13–28 | x¹ … x¹⁶ 的系数 | `XDAT 1..16` |
| 29–44 | y¹ … y¹⁶ 的系数 | `XDAT 17..32` |
| 45–254 | Zernike Standard 项系数 | `XDAT 33..`（最多 210 项） |

Y 方向曲率/圆锥仍取 LDE 列（与 Biconic 相同）。

证据：手册参数表逐项；`XDAT_i = 参数(12+i)` 与三件镜头的取值一致
（pi-A 面 9 的 `XDAT 2 = -1.70402`、`XDAT 4 = -8.583354`、`XDAT 18 = -0.478973`、
`XDAT 20 = -13.747199`、`XDAT 22 = 277.948381`：只有偶次幂非零，符合对称面形；
若按"x⁰ 起"读法，`XDAT 1` 会是平移项、`XDAT 2` 是一次倾斜项，与轴上对称系统矛盾）。

### Toroidal（§2.3.1.2.71）

| 参数 | 含义 | `.zmx` |
|---|---|---|
| 0 | 外推标志 | `PARM 0` |
| 1 | **旋转半径** R（0 = 无穷 → 圆柱面） | `PARM 1` |
| 2–8 | Y–Z 截面曲线的偶次系数（y²、y⁴ … y¹⁴，16 阶项省略） | `PARM 2..8` |
| 13 | Zernike 项数 | `XDAT 1` |
| 14 | Zernike 归一化半径 | `XDAT 2` |
| 15–245 | Zernike Standard 项系数 | `XDAT 3..` |

LDE 半径列 = Y–Z 截面曲线的曲率半径，圆锥列 = 该曲线的圆锥常数。

三件任务的 30 个轮次里 `PARM 1` 恒为 0（`PARM 0..8` 全 0、`XDAT 2 = 100` 即归一化半径），
WP5 的正负 72 mm 变体另覆盖有限旋转半径与 Zernike 叠加。

### Paraxial（§2.3.1.2.58）

| 参数 | 含义 | `.zmx` |
|---|---|---|
| 1 | 焦距 f（空气中等效，0 = 无光焦度） | `PARM 1`（三件镜头都是 4.135） |
| 2 | OPD Mode（0/1/2/3，见下） | `PARM 2`（三件镜头都是 1） |

面形是平面；折射按 `n'·tan u' = n·tan u − y/f`。手册给出的四种 OPD 模式：

| Mode | 含义 |
|---|---|
| 0 | 按"实际 parabasal 光线"确定的共轭位置算 OPD（快，像差不大时准） |
| 1 | 对每条光线积分该面引入的实际相位（最慢、最准） |
| 2 | 假定无穷远共轭（入射光束不接近准直时结果是错的） |
| 3 | 用近轴光线而非实际光线（同 Mode 0 的前提） |

三件镜头都用 Mode 1 —— **这是必须按 Mode 1 实现的原因**，用 Mode 0 或 3 会得到不同的 OPD。

### Binary 2（§2.3.1.2.10）

| 参数 | 含义 |
|---|---|
| 0 | M，衍射级次 |
| 1–8 | 偶次非球面系数（与 Even Asphere 同） |
| 13 | 最大项数（0 = 无衍射效应，最大 240） |
| 14 | 归一化半径 |
| 15 | ρ̂² 上的相位系数（弧度） |
| 16 | ρ̂⁴ |
| 17–254 | ρ̂^(2(n−14)) |

相位 `φ = M·Σ Aᵢ ρ̂^(2i)`；相位的**斜率**才改变光线方向。追迹侧解
`n₂d′ = n₁d + (λ/2π)∇φ_t + s·N`（取 `d′·N > 0` 的根），光程加 `λφ/2π`（手册：
"The phase adds to the path length of the ray"）。正光焦度的二元面二次项为负，与手册符号约定一致。

非零相位系数的三波长实光线、PLEN、OPDX 用 `tests/fixtures/rtc/surfaces/BINARY_2.json` 回放。
分段 PLEN 用末面与起面的累计光程之差，因此会扣掉起面自己的相位。

### Fresnel（§2.3.1.2.32）

在顶点平面求交，按偶次非球面的局部斜率折射。参数 1–8 与 Even Asphere 相同。
Fresnel 放在双胶合的第一面或第二面时，实光线都与 OpticStudio 一致。
第二面在会聚光束中引入的光程积分尚未对账，波前计算报 `NotImplementedError`。
XFRESNEL、CFRESNEL 与 GEN_FRES 的 1–8 项均定义基底，CFRESNEL 只依赖 y。
XFRESNEL 的刻面斜率取基底斜率与第二组偶次系数斜率之和；CFRESNEL 和 GEN_FRES
分别只取刻面圆柱和归一化 XY 多项式的斜率。三种曲面基底 Fresnel 都有第一、第二面真机样本。


## `.zmx` 字段 ↔ 数据模型

| `.zmx` | 含义 | 备注 |
|---|---|---|
| `SURF n` + 缩进行 | 第 n 面 | 缩进行才是面属性，非缩进行从第一个 `SURF` 之后就是 MFE 操作数 |
| `TYPE` | 面型名 | 代码到面形的映射见本模块 `make` |
| `CURV` | 曲率 1/mm（LDE 半径的倒数） | 0 表示无穷 |
| `CONI` | 圆锥常数 | |
| `DISZ` | 厚度 | 多重结构用 `THIC` 覆盖 |
| `GLAS` | `名字 形式 0 nd Vd …` | `___BLANK` = 模型玻璃，nd/Vd 在第 4/5 个数上 |
| `DIAM` / `MEMA` | 通光半口径 / 机械半口径 | **不用于渐晕**：仅设半口径时 OpticStudio 不遮挡光线 |
| `PARM n v` / `VPAR n` | 参数 n 及其变量标记 | |
| `XDAT n v …` | 参数 (12+n) 的原始值 | 见上文各面型表 |
| `CLAP` / `FLAP` | 圆孔 / 浮动孔径：`CLAP 0 0.125 0`、`FLAP 0 0.115 0` | 前两个数当 (下限, 上限)；其后的偏移列在样本里恒为 0，未标定 |
| `STOP`（缩进） | 该面是光阑 | |
| `ENPD` / `OBNA` | 入瞳直径 / 物方 NA | |
| `FTYP` | 视场类型（0 = 角度） | 轴上单视场时不写 `XFLD/YFLD` |
| `RAIM 0 m …` | 光线瞄准：第 2 列 m = 0 关 / 1 近轴 / 2 实际 | 第 4、6、10 列为缓存、robust 和自动瞳偏移；EERA 首列为 enhanced |
| `PUSH z y x scale cx cy` | 瞳孔偏移与压缩（手册 §2.1.1.7 Pupil Shift 一节：3 个平移 + 2 个压缩） | 实测，第 4 列按视场缩放 |
| `HYPR` | 逐文件不同（Codex=1，另两件=0），语义未确认 | |
| `MNUM n m` | 多重结构数 n / **文件当前结构 m** | 实测 piA m=1 / piB m=1 / codex m=5，与 golden `info.csv` 的 `current_config` 逐位一致；它不是行数 |
| `THIC 面 结构 值 …` | 结构覆盖的厚度 | 值之后是求解数据列；中间轮次出现过 pickup（scale −1 / offset 0.1） |
| `<操作数> 面 结构 值 码 参数2 参数3 源结构 源行 比例 偏移 0 "" 0` | 多重结构单元格的列序（2026-11-07 实测，`GLSS` 的值是带引号的牌号，比例、偏移写 `0 0.0`） | 码：0 固定、1 变量、2 结构拾取，**热跟随 = 结构数 + 2**（2、3、4、6、12 个结构为 4、5、6、8、14）；规则见 `src/rtc/thermal.py` |
| `TCED α 0 0` | 这一面的膨胀系数（1e-6/K） | |

## 已知未标定项（写进代码里会报错，不会静默近似）

- 用户定义面孔径（类型 8/9，需要外部孔径文件）
- 以上全部需要 oracle（`SSAG` / `INDX` / `RAGA` 等）实测后才允许标为已验证

已经实现、但尚无 oracle 数值证据（可以算，不能当交付依据）：
模型玻璃（21 组表内）、MCE pickup、圆形以外的孔径与渐晕码、
Huygens PSF / STRH、DLS 的 AD 雅可比。

## 其它实测事实

从原 rtc 仓库的交接记录和差距分析搬来，文中的 `fixtures/` 已不在本仓库。

文件与结构：
- 保存时停在哪个结构，`LoadFile` 后 `MCE.CurrentConfiguration` 就是哪个：`MNUM` 第 2 列记的就是它（`codex-r017.zmx` 停在 5），拿结构 1 去比差 2e-2 mm。它与 MCE 行数不成比例（r012 是 1、有 6 行，r017 是 5、有 27 行），解析器按行形状识别 MCE 行。
- 厚度 pickup：`值 = scale·源厚度 + offset`，`scale`、`offset` 取 `solve[5]`、`solve[6]`，源面号取 `solve[4]`；`solve[3]` 不是源结构号（r003 随结构变、r004 恒为 1，两份文件实测都来自同结构）。
- AGF 有两种编码（`MISC2.AGF` 是 UTF-16LE，`SCHOTT.AGF` 是 ASCII），先看 BOM；按 UTF-16 解 ASCII 也会“成功”，只是解出乱码。

追迹：
- 只设通光半口径（`DIAM`）时 OpticStudio 不遮挡光线，渐晕不按 `DIAM` 判。
- 双锥面的梯度要用 `(cx,kx,U)`、`(cy,ky,U)` 分别算，`dz/dx = x/(1+S)·[2c + z·(1+k)c²/S]`，`U = cx·x² + cy·y²`。旋转对称圆锥面上这个式子与 `c·x/S` 相等（2026-11-05 核对）；原记录说后者只在 k=0 成立，不对。
- PARAXIAL 面：出射规则 `n'·tan u' = n·tan u − y/f`，之后换成 n'（2026-10-28，面后 N-BK7、N-SF6 差 ≤ 7e-18）；批量追迹的 OPL 列不含理想透镜相位，相位放 `RayBlock.phase`，波前用 `opl + phase`；相位是沿面积分 n'·(L', M') − n·(L, M)，以同视场主光线为零，入射光束有像差时 OpticStudio 的积分路径未公开，未对照。
- OBNA 实际瞄准的目标是 `(px·Rx, py·Ry)`，Rx、Ry 是射向近轴入瞳 x、y 边缘的两条实光线的光阑落点，带符号（piB：−0.03752733、−0.02444421，光线差 ≤ 8.9e-7 mm，2026-11-05）。piB 的光阑 y 高度在边缘光线处几乎到极值，那里 Newton 到不了，但近轴方向本身就是解。直接二维 Newton 会在圆柱面焦散处跳到反射分支，逐坐标二分会落到沿轴穿过光阑的伪根，所以 `trace` 沿光瞳坐标延拓，Newton 单步限幅 |Δu| ≤ 0.02，不收敛就减半步长而不换根。
- 模型玻璃的系数对 `(nd, 1/Vd)` 仿射回归残差 3.9e-2，不是简单线性关系（2026-10-26）。

ZOS-API：
- `GetOperandValue`：`SSAG`、`INDX` 固定评估第 1 个光学面，传面号无效；`CONF` 返回 0；`RAGA` 的 `field` 参数失效。
- 批量追迹 `ReadNextResult` 的签名是 `out int, out int, out int, 11×out double`：光线序号、错误码、渐晕码，`x,y,z,l,m,n`，法线 3 列、OPL、强度；均匀瞳无损时强度为 1，非均匀切趾可改变它。错误码只确认了 2 = 折射失败或全反射。
- `FRU__delta_init(): Attempt to start when running!` 是残留 `OpticStudio.exe` 进程的提示，不影响结果。

仍未定：`HYPR` 语义（`codex` = 1、另两件 = 0，文档未查到，可在同一镜头上 A/B 追迹判断）；`RAIM` 其余选项；`9e9`、`1e10` 哨兵的含义。

评价函数规模：`codex-r017` 有 1440 个 `STHI`、1485 个 `OPGT`、287 个 `OPDX`，单次残差就是几千项。
"""

from __future__ import annotations

import numpy as np

from . import dual as D
from . import facets, forbes, freeform, grating, grid_surface, grin, implicit, kernel, ruled_grating, sampled, surface_series, zernike_sag, zoned
from .zmx import Surface, TiltDecenter


def transform(spec: TiltDecenter | None) -> np.ndarray:
    """局部坐标到变换前坐标的齐次矩阵；复数种子用于传播姿态导数。"""
    if spec is None:
        return np.eye(4)
    dx, dy, tx, ty, tz = spec.values()
    a, b, c = np.asarray((tx, ty, tz)) * (np.pi / 180)
    ca, cb, cc = np.cos((a, b, c))
    sa, sb, sc = np.sin((a, b, c))
    rx = np.array(((1, 0, 0), (0, ca, -sa), (0, sa, ca)))
    ry = np.array(((cb, 0, sb), (0, 1, 0), (-sb, 0, cb)))
    rz = np.array(((cc, -sc, 0), (sc, cc, 0), (0, 0, 1)))
    rot = rz @ ry @ rx if spec.order else rx @ ry @ rz
    origin = np.array((dx, dy, 0))
    pose = np.eye(4, dtype=np.result_type(rot, origin))
    pose[:3, :3] = rot
    pose[:3, 3] = rot @ origin if spec.order else origin
    return pose


def inverse_pose(pose):
    """刚体变换的逆；转置保持复步导数。"""
    inv = np.eye(4, dtype=pose.dtype)
    inv[:3, :3] = pose[:3, :3].T
    inv[:3, 3] = -inv[:3, :3] @ pose[:3, 3]
    return inv


def relative_poses(items, thicknesses=None):
    """每面局部坐标到前一个面局部坐标的变换；首面相对发射系。"""
    previous = np.eye(4)
    poses = []
    for k, it in enumerate(items):
        s = it.surface
        spec = s.before
        if it.type == "COORDBRK":
            spec = TiltDecenter(*(s.params.get(i, 0) for i in range(1, 6)), order=int(s.params.get(6, 0) != 0))
        before = transform(spec)
        poses.append(previous @ before)
        after = inverse_pose(before) if s.reverse_after else transform(s.after)
        thickness = it.thickness if thicknesses is None else thicknesses[k]
        previous = after.astype(np.result_type(after, thickness), copy=False)
        if np.isfinite(thickness):
            previous[:3, 3] += previous[:3, 2] * thickness
    return np.array(poses)


def _val(x):
    return x.v if isinstance(x, D.Dual) else x


def _radial(row, params) -> None:
    for i in range(1, 9):
        row[kernel.EVEN + i - 1] = params.get(i, 0.0)


class Shape:
    """一种面型。``sag`` 返回 (z, ∂z/∂x, ∂z/∂y)；x、y 可广播。"""

    kind = "?"
    sag_normals = False
    verified = False
    #: 该面型是否给光线加相位（衍射面）。相位 φ 单位 rad，加进光程：OPL += λ/(2π)·φ（手册
    #: §2.3.1.2.10「The phase adds to the path length of the ray」）。
    diffractive = False
    #: OPD/波前是否能算。Fresnel 和 Alternate 的相位光程仍待对账。
    opd_supported = True
    #: 内核的求交方式
    mode = kernel.BRACKET

    def __init__(self, surface: Surface):
        self.surface = surface

    def row(self) -> np.ndarray:
        """内核的参数行。参数超出标定范围时报 NotImplementedError。"""
        row = np.zeros(kernel.ROW)
        self.fill(row, self.surface.params)
        row[kernel.HAS_EVEN] = float(np.any(row[kernel.EVEN:kernel.XP]))
        row[kernel.HAS_XY] = float(np.any(row[kernel.XP:kernel.FOCAL]))
        return row

    def fill(self, row, params) -> None:
        row[kernel.CX] = row[kernel.CY] = self.surface.curvature
        row[kernel.KX] = row[kernel.KY] = self.surface.conic

    def links(self, field: str, param: int = 0) -> list[tuple[int, float]]:
        """设计变量落在参数行的哪些列上：[(列, ∂列值/∂变量)]。没有作用的变量返回空表。"""
        if field == "curvature":
            return [(kernel.CX, 1.0), (kernel.CY, 1.0)]
        if field == "conic":
            return [(kernel.KX, 1.0), (kernel.KY, 1.0)]
        return []

    def sag(self, x, y):
        return kernel.sag(self.row(), x, y)

    def vertex_curvature(self, axis: str):
        """顶点处沿 x 或 y 的近轴曲率；float 和 Dual 都可以。"""
        return self.surface.curvature

    def petzval_curvature(self):
        """PETZ 用的曲率。近轴量计入的二次项，OpticStudio 的 PETZ 只有偶次非球面的 α₁ 计入（2026-11-05 实测）。"""
        return self.vertex_curvature("y")


class Standard(Shape):
    kind = "STANDARD"
    verified = True
    mode = kernel.CONIC


class Gradient(Standard):
    """梯度介质入口；面形与体内折射率独立。负列号指向介质参数。"""

    real_paraxial_operand = real_exit_pupil = True

    def paraxial_index(self, x, y, z):
        from .grin_paraxial import paraxial_profile
        if not hasattr(self, "_paraxial_profile"):
            self._paraxial_profile = paraxial_profile(self.profile)
        return grin.interface_index(self._paraxial_profile, x, y, z)

    def paraxial_matrix(self, thickness, axis):
        from .grin_paraxial import transfer, paraxial_profile
        if not hasattr(self, "_paraxial_profile"):
            self._paraxial_profile = paraxial_profile(self.profile)
        key = thickness, axis
        if key not in self._matrices:
            self._matrices[key] = transfer(self._paraxial_profile, thickness, axis)
        return self._matrices[key]

    def __init__(self, surface):
        super().__init__(surface)
        self._matrices = {}
        self.kind = surface.type
        self.profile_kind = grin.KINDS[surface.type]
        self.mode = kernel.BRACKET if self.profile_kind in (5, 9) else kernel.CONIC

    def fill(self, row, params):
        super().fill(row, params)
        if self.profile_kind in (5, 9):
            first = 9 if self.profile_kind == 5 else 2
            row[kernel.XP], row[kernel.YP] = params.get(first, 0.), params.get(first+1, 0.)

    def links(self, field, param=0):
        if field == "param" and ((self.profile_kind == 8 and param == 8) or (self.profile_kind == 12 and param == 2)):
            raise ValueError("a GRIN capping mode or polynomial order cannot be a continuous variable")
        links = super().links(field, param)
        if field == "curvature" and self.profile_kind == 7:
            links.append((-grin.CURVATURE, 1.))
        if field == "param" and 1 <= param <= grin.LAST_PAR[self.profile_kind]:
            if self.profile_kind in (5, 9):
                first = 9 if self.profile_kind == 5 else 2
                if param in (first, first+1):
                    return [(kernel.XP if param == first else kernel.YP, 1.)]
            links.append((-param, 1.))
        return links


class EvenAsphere(Shape):
    kind = "EVENASPH"
    verified = True
    mode = kernel.ASPHERE

    def fill(self, row, params) -> None:
        super().fill(row, params)
        _radial(row, params)

    def links(self, field, param=0):
        if field == "param" and 1 <= param <= 8:
            return [(kernel.EVEN + param - 1, 1.0)]
        return super().links(field, param)

    def vertex_curvature(self, axis: str):
        # 矢高里的 α₁r² 项改变顶点曲率：z ≈ (c/2 + α₁)r²
        return self.surface.curvature + 2.0 * self.surface.params.get(1, 0.0)


class ExtendedAsphere(Shape):
    """归一化径向幂级数，系数按 LDE 的最大项数截取。"""

    kind = "XASPHERE"
    mode = kernel.ASPHERE
    analytic_paraxial = True
    verified = True
    basis = surface_series.EVEN
    first = 15
    count_param = 13
    radius_param = 14
    default_count = 0
    default_radius = 100.0
    limit = 240

    def count(self):
        n = self.surface.params.get(self.count_param, self.default_count)
        if not 0 <= n <= self.limit or n != int(n):
            raise ValueError(f"{self.kind}: maximum term must be an integer in [0, {self.limit}]")
        return int(n)

    def radius(self):
        radius = self.surface.params.get(self.radius_param, self.default_radius)
        return radius if _val(radius) != 0 else self.default_radius

    def row(self):
        n = self.count()
        radius = self.radius()
        if not np.isfinite(radius) or radius <= 0:
            raise NotImplementedError(f"{self.kind}: normalization radius must be positive and finite")
        row = np.zeros(surface_series.COEFF + n)
        row[:kernel.ROW] = super().row()
        row[kernel.HAS_XY] += 1
        row[surface_series.COUNT] = n
        row[surface_series.BASIS] = self.basis
        row[surface_series.RADIUS] = radius
        for i in range(n):
            row[surface_series.COEFF + i] = self.surface.params.get(self.first + i, 0.0)
        return row

    def links(self, field, param=0):
        if field == "param":
            if self.first <= param < self.first + self.count():
                return [(surface_series.COEFF + param - self.first, 1.0)]
            if param == self.radius_param:
                return [(surface_series.RADIUS, 1.0)]
            if param == self.count_param:
                raise ValueError(f"{self.kind}: maximum term is a discrete parameter")
        return super().links(field, param)

    def quadratic_term(self, axis):
        return 1

    def vertex_curvature(self, axis):
        term = self.quadratic_term(axis)
        if term > self.count():
            return self.surface.curvature
        radius = self.radius()
        return self.surface.curvature + 2 * self.surface.params.get(self.first + term - 1, 0.0) / (radius * radius)


class ExtendedOddAsphere(ExtendedAsphere):
    kind = "XOSPHERE"
    basis = surface_series.ODD

    def quadratic_term(self, axis):
        return 2


class OddAsphere(ExtendedOddAsphere):
    kind = "ODDASPHE"
    first = 1
    count_param = radius_param = None

    def count(self):
        return 8

    def radius(self):
        return 1.0


class AlternateEven(EvenAsphere):
    kind = "ALTERNAT"
    mode = kernel.ALTERNATE
    analytic_paraxial = True
    opd_supported = False

    def vertex_curvature(self, axis):
        return -self.surface.curvature


class AlternateOdd(OddAsphere):
    kind = "ALTERNAO"
    mode = kernel.ALTERNATE
    opd_supported = False

    def sag(self, x, y):
        row = self.row()
        z, gx, gy = kernel.sag(row, x, y)
        if row[kernel.KY] != 0.:
            # NORX/NORY 使用球面基底并单独归一化横分量，实际求交及折射使用处方的圆锥系数。
            row[kernel.KX] = row[kernel.KY] = 0.
            _, gx, gy = kernel.sag(row, x, y)
        w = np.sqrt(1. + gx*gx + gy*gy)
        return z, gx/w, gy/w

    def vertex_curvature(self, axis):
        return -self.surface.curvature


class ExtendedPolynomial(ExtendedAsphere):
    kind = "XPOLYNOM"
    basis = surface_series.XY
    limit = 230

    def quadratic_term(self, axis):
        return 3 if axis == "x" else 5


class QTypeAsphere(ExtendedAsphere):
    kind = "QED_TYPE"
    first = 16
    count_param = 14
    radius_param = 15
    default_count = 2
    default_radius = 1.0
    limit = forbes.MAX_TERMS

    @property
    def basis(self):
        variation = self.surface.params.get(13, 0)
        if variation not in (0, 1):
            raise ValueError("Q-type variation must be 0 (Qbfs) or 1 (Qcon)")
        return surface_series.QCON if variation else surface_series.QBFS

    def links(self, field, param=0):
        if field == "param" and param == 13:
            raise ValueError("Q-type variation is a discrete parameter")
        return super().links(field, param)

    def vertex_curvature(self, axis):
        curvature = self.surface.curvature
        if self.basis == surface_series.QBFS:
            n = self.count()
            coefs = np.zeros(n)
            total = sum(self.surface.params.get(self.first + i, 0.0) * forbes.series(coefs, 0., True, i)[0] for i in range(n))
            radius = self.radius()
            curvature += 2 * total / (radius * radius)
        return curvature


class Implicit(ExtendedAsphere):
    first = 1
    count_param = radius_param = None
    param_count = 0

    def count(self):
        return self.param_count if self.count_param is None else super().count()

    def fill(self, row, params):
        pass

    def row(self):
        row = super().row()
        row[surface_series.OFFSET_X] = self.surface.curvature
        row[surface_series.OFFSET_Y] = self.surface.conic
        return row

    def links(self, field, param=0):
        if field == "curvature":
            return [(surface_series.OFFSET_X, 1.0)]
        if field == "conic":
            return [(surface_series.OFFSET_Y, 1.0)]
        return super().links(field, param)

    def vertex_curvature(self, axis):
        return self.surface.curvature


class Superconic(Implicit):
    kind = "SUPERCON"
    basis = implicit.SUPERCONIC
    first = 14
    count_param = 13
    default_count = 1
    real_paraxial_step = True


class Irregular(Implicit):
    kind = "IRREGULA"
    real_exit_pupil = True
    basis = implicit.IRREGULAR
    param_count = 8

    def radius(self):
        if self.surface.semi_diameter <= 0 and any(self.surface.params.get(p, 0) for p in (5, 6, 7)):
            raise NotImplementedError("Irregular aberration amplitudes require the surface clear semi-diameter")
        return self.surface.semi_diameter or 1.0

    def links(self, field, param=0):
        if field == "semi_diameter":
            return [(surface_series.RADIUS, 1.0)]
        return super().links(field, param)


class Conjugate(Implicit):
    kind = "CONJUGAT"
    real_paraxial_step = True
    basis = implicit.CONJUGATE
    param_count = 6

    def row(self):
        row = super().row()
        if not all(row[surface_series.COEFF + i] for i in (2, 5)):
            raise NotImplementedError("Conjugate construction points need nonzero axial distances")
        return row


class OffAxisConic(Implicit):
    kind = "OFFAXISCF"
    basis = freeform.OFFAXIS
    first = 16
    count_param = 14
    radius_param = 15
    default_count = 0
    default_radius = 100.0
    limit = 239

    def row(self):
        row = super().row()
        row[surface_series.EXTRAPOLATE] = self.surface.params.get(13, 0.0)
        return row

    def links(self, field, param=0):
        if field == "param" and param == 13:
            return [(surface_series.EXTRAPOLATE, 1.0)]
        return super().links(field, param)


class QFreeform(Implicit):
    """默认采用实测折射法线。sag_normals 使用实际求交曲面的梯度，包括投影因子的全部导数。"""
    kind = "QFREEFORM"
    basis = freeform.QFREE
    first = 13
    count_param = 3
    radius_param = 4
    default_count = 0
    default_radius = 5.0
    limit = freeform.MAX_POWER

    def power(self):
        return super().count()

    def count(self):
        p = self.power()
        return max(0, (p - 4) // 2 + 1) + sum(2 * ((p - m) // 2 + 1) for m in range(1, p + 1))

    def row(self):
        row = super().row()
        if self.sag_normals:
            row[surface_series.BASIS] = freeform.QFREE_INTERCEPT
        row[surface_series.COUNT] = self.power()
        row[surface_series.EXTRAPOLATE] = self.surface.params.get(1, 0.0)
        row[surface_series.OBSCURATION] = self.surface.params.get(2, 0.0)
        return row

    def links(self, field, param=0):
        if field == "param" and param in (1, 2):
            return [(surface_series.EXTRAPOLATE if param == 1 else surface_series.OBSCURATION, 1.0)]
        return super().links(field, param)

    def vertex_curvature(self, axis):
        amplitude = freeform.curvature_amplitude(self.surface.params, self.power())
        radius = self.radius()
        return self.surface.curvature + 2 * amplitude / (radius * radius)


class Chebyshev(Shape):
    kind = "CHEBYSHV"
    mode = kernel.CHEBYSHEV
    verified = True
    analytic_paraxial = True

    def row(self):
        from . import chebyshev

        params = self.surface.params
        nx, ny, rx, ry = chebyshev.settings(params)
        n = (nx + 1) * (ny + 1) - 1
        row = np.zeros(surface_series.COEFF + n)
        row[kernel.CX] = row[kernel.CY] = self.surface.curvature
        row[kernel.HAS_XY] = 1
        row[surface_series.BASIS] = surface_series.CHEBYSHEV
        row[surface_series.COUNT], row[surface_series.RADIUS] = nx, ny
        row[surface_series.OFFSET_X], row[surface_series.OFFSET_Y] = rx, ry
        row[surface_series.COEFF:] = [params.get(13 + i, 0.) for i in range(n)]
        return row

    def links(self, field, param=0):
        if field == "curvature":
            return Shape.links(self, field)
        if field == "param":
            if param in (1, 2):
                raise ValueError("Chebyshev orders are discrete")
            if param in (3, 4):
                return [(surface_series.OFFSET_X if param == 3 else surface_series.OFFSET_Y, 1.)]
            if 13 <= param < 13 + (self.surface.params.get(1, 1)+1)*(self.surface.params.get(2, 1)+1)-1:
                return [(surface_series.COEFF + param - 13, 1.)]
        return []


class Polynomial(Shape):
    """默认使用原生迭代缓存的法线；sag_normals 取实际交点处的矢高梯度。"""
    kind = "POLYNOMI"
    verified = True
    analytic_paraxial = True

    @property
    def mode(self):
        return kernel.BRACKET if self.sag_normals else kernel.POLYNOMIAL

    def fill(self, row, params):
        for j in range(4):
            row[kernel.XP + 2*j + 1] = params.get(1 + j, 0.0)
            row[kernel.YP + 2*j + 1] = params.get(5 + j, 0.0)

    def links(self, field, param=0):
        if field == "param" and 1 <= param <= 8:
            start = kernel.XP if param <= 4 else kernel.YP
            return [(start + 2*((param - 1) % 4) + 1, 1.0)]
        return []

    def vertex_curvature(self, axis):
        return 2 * self.surface.params.get(1 if axis == "x" else 5, 0.0)


class Tilted(Shape):
    kind = "TILTSURF"
    verified = True
    analytic_paraxial = True

    def fill(self, row, params):
        row[kernel.XP] = params.get(1, 0.0)
        row[kernel.YP] = params.get(2, 0.0)

    def links(self, field, param=0):
        if field == "param" and param in (1, 2):
            return [(kernel.XP if param == 1 else kernel.YP, 1.0)]
        return []

    def vertex_curvature(self, axis):
        return 0.0


class ZernikeStandardSag(ExtendedAsphere):
    kind = "SZERNSAG"
    basis = surface_series.STANDARD
    limit = 231
    default_extrapolate = 1
    centered_parameters = True

    def fill(self, row, params):
        super().fill(row, params)
        _radial(row, params)

    def row(self):
        row = super().row()
        params = self.surface.params
        row[surface_series.EXTRAPOLATE] = params.get(0, self.default_extrapolate)
        if self.centered_parameters:
            row[surface_series.OFFSET_X] = params.get(9, 0.0)
            row[surface_series.OFFSET_Y] = params.get(10, 0.0)
        return row

    def links(self, field, param=0):
        if field == "param":
            if param == 0:
                raise ValueError("Zernike extrapolation is a discrete parameter")
            if self.centered_parameters and param in (9, 10):
                return [(surface_series.OFFSET_X if param == 9 else surface_series.OFFSET_Y, 1.0)]
            if 1 <= param <= 8:
                return [(kernel.EVEN + param - 1, 1.0)]
        return super().links(field, param)

    def defocus_curvature(self):
        if self.count() < 4:
            return 0.0
        scale = 4 if self.basis == surface_series.FRINGE else 4*np.sqrt(3.)
        radius = self.radius()
        return scale*self.surface.params.get(self.first + 3, 0.0)/(radius*radius)

    def vertex_curvature(self, axis):
        return self.surface.curvature + 2*self.surface.params.get(1, 0.0) + self.defocus_curvature()

    def petzval_curvature(self):
        return self.surface.curvature


class ZernikeFringeSag(ZernikeStandardSag):
    kind = "FZERNSAG"
    basis = surface_series.FRINGE
    limit = 37


class ZernikeAnnularSag(ZernikeStandardSag):
    kind = "AZERNSAG"
    basis = surface_series.ANNULAR
    limit = 80
    first = 16
    count_param = 14
    radius_param = 15
    centered_parameters = False

    def row(self):
        row = super().row()
        epsilon = self.surface.params.get(13, 0.0)
        if not 0 <= epsilon < 1:
            raise ValueError("annular obscuration must be in [0, 1)")
        row[surface_series.OBSCURATION] = epsilon
        return np.concatenate((row, zernike_sag.annular_recurrence(epsilon)))

    def links(self, field, param=0):
        if field == "param" and param == 13:
            raise NotImplementedError("annular obscuration as a design variable")
        return super().links(field, param)

    def defocus_curvature(self):
        return 0.0


class Biconic(Shape):
    """LDE 半径/圆锥作用于 Y；参数 1 = Rx（0 表示 X 方向平直），参数 2 = kx。"""

    kind = "BICONICX"
    verified = True

    def fill(self, row, params) -> None:
        rx = params.get(1, 0.0)
        row[kernel.CX] = 0.0 if rx == 0.0 else 1.0 / rx
        row[kernel.KX] = params.get(2, 0.0)
        row[kernel.CY] = self.surface.curvature
        row[kernel.KY] = self.surface.conic

    def links(self, field, param=0):
        if field == "curvature":
            return [(kernel.CY, 1.0)]
        if field == "conic":
            return [(kernel.KY, 1.0)]
        if field == "param" and param == 1:
            rx = float(self.surface.params.get(1, 0.0))
            return [(kernel.CX, -1.0 / (rx * rx))] if rx else []
        if field == "param" and param == 2:
            return [(kernel.KX, 1.0)]
        return []

    def vertex_curvature(self, axis: str):
        if axis != "x":
            return self.surface.curvature
        rx = self.surface.params.get(1, 0.0)
        return 0.0 if _val(rx) == 0.0 else 1.0 / rx


class BiconicZernike(ZernikeStandardSag, Biconic):
    """双锥基底、独立 X/Y 幂级数与 Zernike Standard 展开。"""

    kind = "BICONICZ"
    first = 45
    limit = 210
    count_param = 3
    radius_param = 4
    default_radius = 1.
    default_extrapolate = 0
    centered_parameters = False
    @property
    def mode(self):
        return kernel.EXTRAPOLATED_INTERSECTION if self.count() and not self.surface.params.get(0, 0) else kernel.BRACKET

    @property
    def analytic_paraxial(self):
        return self.count() > 0

    def row(self):
        return super().row() if self.count() else Shape.row(self)

    def fill(self, row, params) -> None:
        Biconic.fill(self, row, params)
        for i in range(1, 17):
            row[kernel.XP + i - 1] = params.get(12 + i, 0.0)
            row[kernel.YP + i - 1] = params.get(28 + i, 0.0)

    def links(self, field, param=0):
        if field == "param" and 13 <= param <= 28:
            return [(kernel.XP + param - 13, 1.0)]
        if field == "param" and 29 <= param <= 44:
            return [(kernel.YP + param - 29, 1.0)]
        if field == "param" and (param == 0 or param >= 3):
            return ExtendedAsphere.links(self, field, param)
        return Biconic.links(self, field, param)

    def vertex_curvature(self, axis: str):
        # x²、y² 项（参数 14、30）改变顶点曲率，OpticStudio 的近轴量同样计入（2026-11-05 实测 EFLX、EFLY、ENPP）
        return Biconic.vertex_curvature(self, axis) + 2.0 * self.surface.params.get(14 if axis == "x" else 30, 0.0) + self.defocus_curvature()

    def petzval_curvature(self):
        return self.surface.curvature


class Toroidal(ZernikeStandardSag):
    """绕平行于 Y 轴的直线旋转 Y–Z 截面，再叠加 Zernike Standard 矢高。"""

    kind = "TOROIDAL"
    basis = surface_series.TOROIDAL
    centered_parameters = False
    default_extrapolate = 0
    mode = kernel.BRACKET

    @property
    def extended(self):
        return self.count() != 0 or _val(self.surface.params.get(1, 0.0)) != 0.0

    @property
    def analytic_paraxial(self):
        return self.extended

    def row(self):
        if not self.extended:
            return Shape.row(self)
        row = super().row()
        base = [self.surface.curvature, self.surface.conic, *(self.surface.params.get(i, 0.0) for i in range(1, 9))]
        return np.concatenate((row, base))

    def fill(self, row, params):
        if not self.extended:
            row[kernel.CY] = self.surface.curvature
            row[kernel.KY] = self.surface.conic
            for i in range(1, 8):
                row[kernel.YP + 2*i - 1] = params.get(1+i, 0.0)

    def links(self, field, param=0):
        if self.extended:
            end = surface_series.COEFF + self.count()
            if field == "curvature":
                return [(end, 1.)]
            if field == "conic":
                return [(end+1, 1.)]
            if field == "param" and 1 <= param <= 8:
                return [(end+1+param, 1.)]
            return super().links(field, param)
        if field == "curvature":
            return [(kernel.CY, 1.0)]
        if field == "conic":
            return [(kernel.KY, 1.0)]
        if field == "param" and 2 <= param <= 8:
            return [(kernel.YP + 2*(param-1) - 1, 1.0)]
        return []

    def vertex_curvature(self, axis):
        if axis == "x":
            rotation = self.surface.params.get(1, 0.0)
            base = 1 / rotation if _val(rotation) else 0.0
        else:
            base = self.surface.curvature + 2.0*self.surface.params.get(2, 0.0)
        return base + self.defocus_curvature()

    def petzval_curvature(self):
        return self.surface.curvature


class Paraxial(Shape):
    """面形是平面；折射按 n'·tan u' = n·tan u − y/f。"""

    kind = "PARAXIAL"
    verified = True
    mode = kernel.PLANE

    def fill(self, row, params) -> None:
        row[kernel.FOCAL] = params.get(1, 0.0)

    def links(self, field, param=0):
        return [(kernel.FOCAL, 1.0)] if field == "param" and param == 1 else []


class ParaxialXY(Shape):
    """平面上的两轴独立光焦度，按折射率加权的光线斜率传递。"""

    kind = "PARAX_XY"
    mode = kernel.ANAMORPHIC
    verified = True
    analytic_paraxial = True

    def fill(self, row, params):
        row[kernel.POWER_X] = params.get(1, 0.)
        row[kernel.POWER_Y] = params.get(2, 0.)

    def links(self, field, param=0):
        if field == "param" and param in (1, 2):
            return [(kernel.POWER_X if param == 1 else kernel.POWER_Y, 1.)]
        return []

    def vertex_curvature(self, axis):
        return 0.


class RetroReflect(Shape):
    real_paraxial_operand = real_paraxial_step = True
    kind = "RETROREF"
    mode = kernel.RETRO
    verified = True
    analytic_paraxial = True

    def row(self):
        return np.zeros(surface_series.COEFF)

    def links(self, field, param=0):
        return []

    def vertex_curvature(self, axis):
        return 0.


class RayMatrix(RetroReflect):
    kind = "ABCDSURF"
    mode = kernel.ABCD
    opd_supported = False

    def row(self):
        return np.concatenate((super().row(), [self.surface.params.get(i, 0.) for i in range(1, 9)]))

    def links(self, field, param=0):
        return [(surface_series.COEFF+param-1, 1.)] if field == "param" and 1 <= param <= 8 else []

    def paraxial(self, height, slope, before, after, axis):
        start = 1 if axis == "x" else 5
        a, b, c, d = (self.surface.params.get(i, 0.) for i in range(start, start+4))
        u = before*slope
        q = (c*height+d*u)/after
        ratio = before/after
        return a*height+b*u, q*ratio/D.sqrt(1.+(1.-ratio*ratio)*q*q)


class PhaseSurface:
    diffractive = True
    mode = kernel.DIFFRACT
    order_param = 0
    unit = 1.0

    def row(self):
        row = super().row()
        row[kernel.HAS_XY] = 0.
        row[kernel.NTERM] = self.count()
        row[kernel.ORDER] = self.unit * self.surface.params.get(self.order_param, 1.)
        return row

    def phase_power(self, wavelength_um):
        return 0.

    def links(self, field, param=0):
        if field == "param" and param == self.order_param:
            raise NotImplementedError("diffraction order is discrete")
        return super().links(field, param)


class Binary2(PhaseSurface, ExtendedAsphere):
    """偶次非球面基底；归一化相位系数以弧度计。实光线使用项数截断，近轴光焦度读取首项。"""

    kind = "BINARY_2"

    def fill(self, row, params):
        Shape.fill(self, row, params)
        _radial(row, params)

    def links(self, field, param=0):
        if field == "param" and 1 <= param <= 8:
            return [(kernel.EVEN + param - 1, 1.)]
        return super().links(field, param)

    def vertex_curvature(self, axis):
        return EvenAsphere.vertex_curvature(self, axis)

    def phase_power(self, wavelength_um):
        params = self.surface.params
        radius = self.radius()
        return -wavelength_um * 1e-3 / np.pi * params.get(0, 1.) * params.get(15, 0.) / (radius * radius)


class OddCosine(Shape):
    kind = "ODDCOSIN"
    mode = kernel.ASPHERE
    analytic_paraxial = True
    verified = True

    def row(self):
        params = self.surface.params
        n = params.get(29, 0.)
        if not 0 <= n <= 6 or n != int(n):
            raise ValueError("Odd Cosine requires 0 to 6 cosine terms")
        row = np.zeros(surface_series.COEFF + 16 + int(n)*4)
        row[:kernel.ROW] = super().row()
        row[kernel.HAS_XY] = 1.
        row[surface_series.BASIS] = sampled.COSINE
        row[surface_series.COUNT] = n
        row[surface_series.RADIUS] = params.get(30, 0.)
        row[surface_series.COEFF:] = [params.get(j, 0.) for j in (*range(13, 29), *range(31, 31+int(n)*4))]
        return row

    def links(self, field, param=0):
        if field == "param":
            if 13 <= param <= 28:
                return [(surface_series.COEFF+param-13, 1.)]
            if param == 29:
                raise ValueError("cosine term count is discrete")
            if param == 30:
                return [(surface_series.RADIUS, 1.)]
            if 31 <= param < 31+4*self.surface.params.get(29, 0):
                return [(surface_series.COEFF+16+param-31, 1.)]
        return super().links(field, param)

    def vertex_curvature(self, axis):
        return self.surface.curvature+2.*self.surface.params.get(14, 0.)


class Periodic(Shape):
    real_paraxial_step = True
    real_paraxial_operand = True
    kind = "PERIODIC"
    mode = kernel.ASPHERE
    analytic_paraxial = True
    verified = True

    def row(self):
        row = np.zeros(surface_series.COEFF + 3)
        row[:kernel.ROW] = super().row()
        row[kernel.HAS_XY] = 1.
        row[surface_series.BASIS] = sampled.PERIODIC
        row[surface_series.COEFF:] = [self.surface.params.get(i, 0.) for i in (1, 2, 3)]
        return row

    def links(self, field, param=0):
        if field == "param" and 1 <= param <= 3:
            return [(surface_series.COEFF+param-1, 1.)]
        return super().links(field, param)

    def vertex_curvature(self, axis):
        p = self.surface.params
        f = p.get(2 if axis == "x" else 3, 0.)
        return self.surface.curvature + 2.*np.pi**2*p.get(1, 0.)*f*f


class CubicSpline(Shape):
    real_paraxial_step = True
    verified = True
    real_paraxial_operand = True
    kind = "CUSPLINE"
    mode = kernel.ASPHERE
    analytic_paraxial = True
    first = 1

    def count(self):
        return 8

    def spacing(self):
        return self.surface.semi_diameter/8.

    @staticmethod
    def moments(values, boundary="clamped"):
        from scipy.interpolate import CubicSpline as Interpolant

        knots = np.arange(len(values))
        return Interpolant(knots, values, bc_type=boundary)(knots, 2)

    def row(self):
        n, step = self.count(), self.spacing()
        if not np.isfinite(step) or step <= 0:
            raise ValueError(f"{self.kind}: expected a positive finite spline spacing")
        vals = np.array([0., *(self.surface.params.get(self.first+i, 0.) for i in range(n))])
        row = np.zeros(surface_series.COEFF+2*(n+1))
        row[kernel.HAS_XY] = 1.
        row[surface_series.EXTRAPOLATE] = float(self.first == 1)
        row[surface_series.BASIS] = sampled.SPLINE
        row[surface_series.RADIUS] = step
        row[surface_series.COUNT] = n
        row[surface_series.COEFF:] = np.concatenate((vals, self.moments(vals)))
        return row

    def sag(self, x, y):
        # SSAG 取自然边界，真实交点和 NORX/NORY 取端点斜率为零的夹持边界。
        row = self.row()
        _, zx, zy = kernel.sag(row, x, y)
        first = surface_series.COEFF
        end = first + self.count()+1
        row[end:] = self.moments(row[first:end], "natural")
        return kernel.sag(row, x, y)[0], zx, zy

    def links(self, field, param=0):
        if field == "semi_diameter" and self.first == 1:
            return [(surface_series.RADIUS, .125)]
        n = self.count()
        if field != "param" or not self.first <= param < self.first+n:
            return []
        i = param-self.first+1
        unit = np.zeros(n+1)
        unit[i] = 1.
        return [(surface_series.COEFF+i, 1.), *((surface_series.COEFF+n+1+j, v)
                 for j, v in enumerate(self.moments(unit)) if v)]

    def vertex_curvature(self, axis):
        step = self.spacing()
        return 2.*self.surface.params.get(self.first, 0.)/(step*step)


class ExtendedCubicSpline(CubicSpline):
    real_paraxial_step = False
    real_paraxial_operand = False
    kind = "XCUSPLIN"
    first = 15

    def count(self):
        n = self.surface.params.get(13, 4.)
        if not 4 <= n <= 240 or n != int(n):
            raise ValueError("Extended Cubic Spline requires 4 to 240 points")
        return int(n)

    def spacing(self):
        return self.surface.params.get(14, 1.)

    def links(self, field, param=0):
        if field == "param":
            if param == 14:
                return [(surface_series.RADIUS, 1.)]
            if param == 13:
                raise ValueError("spline point count is discrete")
        return super().links(field, param)


class GridSag(ZernikeStandardSag):
    """默认双线性模式独立插值节点斜率。sag_normals 取双线性矢高的解析梯度。"""
    kind = "GRID_SAG"
    interpolation_param = 0
    verified = True

    def __init__(self, surface, curvature_variables=()):
        super().__init__(surface)
        self.curvature_variables = curvature_variables

    def vertex_curvature(self, axis):
        semi = self.surface.semi_diameter
        if semi <= 0.:
            raise NotImplementedError("Grid Sag paraxial curvature requires a positive clear semi-diameter")
        h = .001*semi
        delta = 1e-6
        ray = np.repeat([-h, h], 5)
        zeros = np.zeros(10)
        x, y = (ray.copy(), zeros) if axis == "x" else (zeros, ray.copy())
        x += np.tile((0., delta, -delta, 0., 0.), 2)
        y += np.tile((0., 0., 0., delta, -delta), 2)
        row = self.row()
        z, zx, zy = kernel.sag(row, x, y)
        if self.curvature_variables:
            size = self.curvature_variables[0][2].d.size
            tangent = np.zeros((size, 10))
            for field, param, variable in self.curvature_variables:
                if field == "semi_diameter":
                    h = .001*variable
                    a = 0 if axis == "x" else 1
                    normal = zx if a == 0 else zy
                    slope = normal
                    if self.surface.grid is not None and self.surface.params.get(self.interpolation_param, 0.) == 1:
                        offsets = np.array([grid_surface.parts(row, u, v, -1) for u, v in zip(x, y)])
                        slope = normal + (offsets[:, 7+a] - offsets[:, 1+a])
                    tangent += variable.d[:, None] * (slope*np.sign(ray)*.001)
                else:
                    for col, weight in self.links(field, param):
                        partial = [kernel._sag_derivative(row, col, *sample)[0]
                                   for sample in zip(x, y, z, zx, zy)]
                        tangent += variable.d[:, None] * (weight*np.asarray(partial))
            z = D.Dual(z, tangent)
        # 两端单位法线投影到子午截面并求交，取沿原三维法线的有向距离均值。
        gx = [(z[i+1]-z[i+2])/(x[i+1]-x[i+2]) for i in (0, 5)]
        gy = [(z[i+3]-z[i+4])/(y[i+3]-y[i+4]) for i in (0, 5)]
        s0, s1 = (D.sqrt(1+u*u+v*v) for u, v in zip(gx, gy))
        g0, g1 = gx if axis == "x" else gy
        determinant = (g1-g0)/(s0*s1)
        if abs(determinant.v if isinstance(determinant, D.Dual) else determinant) < 1e-12:
            return 0.*determinant
        dz = z[5]-z[0]
        return 2*(g1-g0)/((2*h+g1*dz)*s0+(2*h+g0*dz)*s1)

    def row(self):
        row = super().row()
        row[surface_series.EXTRAPOLATE] = 1.
        grid = self.surface.grid
        if grid is None:
            return row
        mode = self.surface.params.get(self.interpolation_param, 0.)
        if mode not in ((0, 1, 2) if self.diffractive else (0, 1)):
            raise ValueError(f"{self.kind}: unsupported interpolation mode {mode}")
        row[surface_series.BASIS] = grid_surface.GRID
        if self.sag_normals and not self.diffractive and mode == 1:
            mode = grid_surface.LINEAR_GRADIENT
        nodes = np.where(grid.nodes[:, :, 4:5] != 0., 0., grid.nodes[:, :, :4])
        return np.concatenate((row, [grid.nx, grid.ny, grid.dx, grid.dy, grid.xdec, grid.ydec, mode], nodes.ravel()))

    def links(self, field, param=0):
        if field == "grid":
            grid = self.surface.grid
            if grid is None or not 0 <= param < grid.nx * grid.ny:
                raise ValueError("grid node index is outside the surface")
            if grid.nodes.reshape(-1, 5)[param, 4]:
                return []
            return [(surface_series.COEFF + self.count() + grid_surface.HEADER + 4*param, 1.)]
        return super().links(field, param)


class GridPhase(GridSag):
    """相位网格位于顶点平面；真机加载时忽略 CURV 和 CONI。"""
    verified = True
    kind = "GRID_PHA"
    diffractive = True
    mode = kernel.DIFFRACT
    interpolation_param = 2

    def count(self):
        return 0

    def row(self):
        row = super().row()
        row[kernel.CX:kernel.KY+1] = 0.
        row[surface_series.OBSCURATION] = self.surface.params.get(1, 0.)
        row[kernel.HAS_EVEN] = row[kernel.HAS_XY] = 0.
        row[kernel.NTERM] = float(self.surface.grid is not None)
        row[kernel.ORDER] = self.surface.params.get(0, 1.)
        return row

    def links(self, field, param=0):
        if field == "param":
            if param == 1:
                return [(surface_series.OBSCURATION, 1.)]
            raise ValueError("Grid Phase order and interpolation are discrete")
        return super().links(field, param) if field == "grid" else []

    def vertex_curvature(self, axis):
        return 0.

    def phase_power(self, wavelength_um):
        return 0.


class Binary1(Binary2):
    kind = "BINARY_1"
    basis = surface_series.XY
    limit = 230
    real_paraxial_step = True

    def row(self):
        row = super().row()
        if self.surface.params.get(9, 0.):
            row[surface_series.BASIS] = surface_series.ABSOLUTE_XY
        return row

    def links(self, field, param=0):
        if field == "param" and param == 9:
            raise ValueError("Binary 1 absolute coordinates is a discrete parameter")
        return super().links(field, param)

    def phase_power(self, wavelength_um):
        return 0.


class FringePhase(PhaseSurface, ZernikeFringeSag):
    kind = "FZERNPHA"
    basis = surface_series.FRINGE_PHASE
    unit = 2*np.pi
    centered_parameters = False

    def fill(self, row, params):
        Shape.fill(self, row, params)

    def row(self):
        row = super().row()
        row[surface_series.EXTRAPOLATE] = self.surface.params.get(1, 0.)
        return row

    def links(self, field, param=0):
        if field == "param" and param in (0, 1):
            raise NotImplementedError("diffraction order and extrapolation are discrete")
        return ExtendedAsphere.links(self, field, param)

    def vertex_curvature(self, axis):
        return self.surface.curvature


class StandardPhase(FringePhase):
    kind = "SZERNPHA"
    basis = surface_series.STANDARD_PHASE
    limit = 231


class AnnularPhase(StandardPhase):
    kind = "AZERNPHA"
    basis = surface_series.ANNULAR
    limit = 80

    def row(self):
        row = super().row()
        epsilon = self.surface.params.get(2, 0.)
        if not 0 <= epsilon < 1:
            raise ValueError("annular obscuration must be in [0, 1)")
        row[surface_series.OBSCURATION] = epsilon
        return np.concatenate((row, zernike_sag.annular_recurrence(epsilon)))

    def links(self, field, param=0):
        if field == "param" and param == 2:
            raise NotImplementedError("annular obscuration as a design variable")
        return super().links(field, param)


class RuledGrating(Implicit):
    diffractive = True
    mode = kernel.RULED
    real_exit_pupil = True
    order_param = 0
    default_order = 1.
    series_count = 13
    count_param = None
    max_terms = 240

    def count(self):
        if self.series_count is None:
            return self.param_count
        n = self.surface.params.get(self.series_count, 0)
        if not 0 <= n <= self.max_terms or n != int(n):
            raise ValueError(f"{self.kind}: grating term count must be an integer in [0, {self.max_terms}]")
        return 14 + int(n)

    def row(self):
        row = super().row()
        if self.series_count is not None and not row[surface_series.COEFF+13]:
            row[surface_series.COEFF+13] = 100.
        row[kernel.ORDER] = 2*np.pi*self.surface.params.get(self.order_param, self.default_order)
        row[kernel.NTERM] = 1
        return row

    def links(self, field, param=0):
        if field == "param" and param in (self.order_param, self.series_count):
            raise ValueError("grating order and term count are discrete")
        return super().links(field, param)

    def phase_power(self, wavelength_um):
        return 0.



def _integer_parameter(surface, par, default, low, high):
    n = surface.params.get(par, default)
    if not low <= n <= high or int(n) != n:
        raise ValueError(f"{surface.type}: par{par} must be an integer in [{low}, {high}]")
    return int(n)


class Binary3(Implicit):
    kind = "BINARY_3"
    basis = zoned.BINARY3
    mode = kernel.RULED
    diffractive = real_exit_pupil = True

    def count(self):
        return 13+4*_integer_parameter(self.surface, 13, 0, 0, 60)

    def row(self):
        row = super().row()
        p = row[surface_series.COEFF:]
        if not 0. < p[2] < p[3] or p[7] not in (0, 1):
            raise ValueError("Binary3 requires 0 < A1 < A2 and a binary break flag")
        row[kernel.ORDER], row[kernel.NTERM] = 2*np.pi, 1.
        return row

    def vertex_curvature(self, axis):
        return self.surface.curvature + (2*self.surface.params.get(14, 0.) if self.count() > 13 else 0.)

    def phase_power(self, wavelength_um):
        p = self.surface.params
        return -wavelength_um*.001*p.get(5, 1.)*p.get(15, 0.)/(np.pi*p[3]*p[3]) if self.count() > 13 else 0.

    def links(self, field, param=0):
        if field == "param" and param == 1 and not self.surface.params.get(1, 0.):
            raise ValueError("a zero radius denotes a plane and cannot be varied continuously")
        if field == "param" and param in (5, 6, 7, 8, 13):
            raise ValueError("Binary3 order, break, term count and phase offset readout are discrete or derived")
        return super().links(field, param)


class Binary4(Implicit):
    kind = "BINARY_4"
    basis = zoned.BINARY4
    mode = kernel.RULED
    diffractive = real_exit_pupil = True

    def counts(self):
        s = self.surface
        return _integer_parameter(s, 1, 4, 1, 60), _integer_parameter(s, 2, 2, 0, 20), _integer_parameter(s, 3, 2, 0, 20)

    def count(self):
        zones, na, np_ = self.counts()
        size = zones*(4+na+np_)
        if size > 242:
            raise ValueError("Binary4 supports up to 242 zone parameters")
        return 12+size

    def row(self):
        row = super().row()
        zones, na, np_ = self.counts()
        p = row[surface_series.COEFF:]
        p[:3] = zones, na, np_
        radii = p[12::4+na+np_]
        if radii[0] <= 0. or np.any(np.diff(radii) <= 0.):
            raise ValueError("Binary4 zone radii must be positive and strictly increasing")
        row[kernel.ORDER], row[kernel.NTERM] = 2*np.pi, 1.
        return row

    def vertex_curvature(self, axis):
        p = self.surface.params
        r = p.get(14, 0.)
        return (1./r if _val(r) else 0.) + (2*p.get(17, 0.)/(p[13]*p[13]) if self.counts()[1] else 0.)

    def phase_power(self, wavelength_um):
        p = self.surface.params
        _, na, np_ = self.counts()
        return -wavelength_um*.001*p.get(16, 0.)*p.get(17+na, 0.)/(np.pi*p[13]*p[13]) if np_ else 0.

    def links(self, field, param=0):
        _, na, np_ = self.counts()
        if field == "param" and param >= 14 and (param-14) % (4+na+np_) == 0 and not self.surface.params.get(param, 0.):
            raise ValueError("a zero radius denotes a plane and cannot be varied continuously")
        if field == "param" and (param <= 4 or (param >= 16 and (param-16) % (4+na+np_) == 0)):
            raise ValueError("Binary4 zone counts, orders and phase offset readout are discrete or derived")
        if field in ("curvature", "conic"):
            return []
        return super().links(field, param)


class ZonePlate(Implicit):
    real_paraxial_operand = True
    kind = "ZONEPLAT"
    basis = zoned.ZONEPLATE
    mode = kernel.ZONE_PLATE
    real_paraxial_step = real_exit_pupil = True
    media = None

    def count(self):
        return 13+_integer_parameter(self.surface, 13, 1, 0, 240)

    def sag(self, x, y):
        if self.media is None:
            raise ValueError("ZonePlate sag requires the incident and transmitted media from an OpticalSystem")
        return super().sag(x, y)

    def depth(self, wave):
        before, after, env, mirror = self.media
        n1 = float(before.index(wave, env)) if before is not None else 1.
        n2 = -n1 if mirror else float(after.index(wave, env))
        return .001*wave/(n2-n1) if n1 != n2 else 0.

    def row(self):
        row = super().row()
        p = row[surface_series.COEFF:]
        if p[0] not in (0., 1.) or p[1] <= 0. or p[2] <= 0.:
            raise ValueError("ZonePlate requires mode 0 or 1, positive radial spacing and reference wavelength")
        row[surface_series.RADIUS] = self.depth(p[2]) if self.media is not None else np.nan
        return row

    def vertex_curvature(self, axis):
        return 0.

    def links(self, field, param=0):
        if field == "param" and param in (1, 13):
            raise ValueError("ZonePlate mode and zone count are discrete")
        if field == "param" and param == 3:
            wave = self.surface.params[3]
            h = wave*1e-6
            return [(surface_series.RADIUS, (self.depth(wave+h)-self.depth(wave-h))/(2*h))]
        if field in ("curvature", "conic"):
            return []
        return super().links(field, param)


class RadialGrating(RuledGrating):
    kind = "RGRATING"
    basis = ruled_grating.RADIAL

    def vertex_curvature(self, axis):
        return self.surface.curvature + 2*self.surface.params.get(1, 0.)

    def links(self, field, param=0):
        if field == "param" and param == 9:
            raise ValueError("radial grating mode is discrete")
        return super().links(field, param)


class ToroidalGrating(RuledGrating):
    kind = "TOROGRAT"
    basis = ruled_grating.TOROIDAL
    order_param = 3
    default_order = 0.
    param_count = 3
    series_count = None

    def vertex_curvature(self, axis):
        if axis == "y":
            return self.surface.curvature
        rx = self.surface.params.get(1, 0.)
        return 1. / rx if _val(rx) else 0.


class EllipticalGrating(RuledGrating):
    kind = "ELLIGRAT"
    basis = grating.ELLIPTICAL1
    order_param = 2
    default_order = 0.
    real_paraxial_step = True
    paraxial_diffraction = False

    def vertex_curvature(self, axis):
        params = self.surface.params
        factor = params.get(3 if axis == "x" else 4, 0.)
        term = 17 if axis == "x" else 19
        radius = params.get(14, 100.)
        curvature = params.get(5, 0.) * factor * factor
        if params.get(13, 0.) >= term-14:
            curvature += 2*params.get(term, 0.)/(radius*radius)
        return curvature


class EllipticalGrating2(EllipticalGrating):
    kind = "ELLIGRA2"
    basis = grating.ELLIPTICAL2
    real_paraxial_step = False

    def vertex_curvature(self, axis):
        return 0.


class VariableLineGrating(RuledGrating):
    kind = "VARLSGRT"
    basis = grating.VARIABLE
    order_param = 1
    default_order = 0.
    series_count = None
    param_count = 5
    real_paraxial_step = True


class DiffractionGrating(PhaseSurface, ExtendedPolynomial):
    kind = "DGRATING"
    order_param = 2
    unit = 2000*np.pi
    real_exit_pupil = True

    def count(self):
        return 2

    def radius(self):
        return 1.

    def row(self):
        row = super().row()
        row[surface_series.COEFF:]= (0., self.surface.params.get(1, 0.))
        return row

    def links(self, field, param=0):
        if field == "param" and param == 1:
            return [(surface_series.COEFF+1, 1.)]
        if field == "param" and param != self.order_param:
            return []
        return PhaseSurface.links(self, field, param)

    def vertex_curvature(self, axis):
        return self.surface.curvature


class Hologram1(PhaseSurface, ExtendedAsphere):
    kind = "HOLOGRM1"
    basis = surface_series.HOLOGRAM1
    first = 1
    count_param = radius_param = None
    order_param = 8
    real_paraxial_step = True
    real_exit_pupil = True

    def count(self):
        return 7

    def row(self):
        row = super().row()
        beams = row[surface_series.COEFF:]
        if self.surface.params.get(13, 0.) or beams[6] <= 0 or not np.any(beams[:3]) or not np.any(beams[3:6]):
            raise NotImplementedError("surface hologram needs two construction points and a positive construction wavelength")
        row[surface_series.OFFSET_X] = self.surface.curvature
        row[surface_series.OFFSET_Y] = self.surface.conic
        return row

    def links(self, field, param=0):
        links = super().links(field, param)
        if field in ("curvature", "conic"):
            links.append((surface_series.OFFSET_X if field == "curvature" else surface_series.OFFSET_Y, 1.))
        return links

    def vertex_curvature(self, axis):
        return self.surface.curvature


class Hologram2(Hologram1):
    kind = "HOLOGRM2"
    basis = surface_series.HOLOGRAM2



class ExtendedFresnel(Implicit):
    real_paraxial_operand = True
    kind = "XFRESNEL"
    basis = facets.EXTENDED
    mode = kernel.EXTRAPOLATED_INTERSECTION
    real_paraxial_step = real_exit_pupil = True
    opd_supported = False

    def count(self):
        return 15+_integer_parameter(self.surface, 13, 0, 0, 8)

    def vertex_curvature(self, axis):
        p = self.surface.params
        c = p.get(14, 0.) + (2*p.get(16, 0.) if self.count() > 15 else 0.)
        if self.basis == facets.CYLINDER:
            return 0. if axis == "x" else c
        return self.surface.curvature + 2*p.get(1, 0.) + c

    def links(self, field, param=0):
        if field == "param" and param == 13:
            raise ValueError("Fresnel term count is discrete")
        return super().links(field, param)


class CylinderFresnel(ExtendedFresnel):
    kind = "CFRESNEL"
    basis = facets.CYLINDER


class GeneralizedFresnel(ExtendedFresnel):
    kind = "GEN_FRES"
    basis = facets.GENERAL

    def count(self):
        return 14+_integer_parameter(self.surface, 13, 0, 0, 230)

    def row(self):
        row = super().row()
        if row[surface_series.COEFF+13] <= 0.:
            raise ValueError("GeneralizedFresnel requires a positive normalization radius")
        return row

    def vertex_curvature(self, axis):
        p = self.surface.params
        col = 17 if axis == "x" else 19
        r = p.get(14, 100.)
        return (2*p.get(col, 0.)/(r*r)) if self.count() >= col else 0.


class Fresnel(EvenAsphere):
    """平面求交，按偶次非球面基底的法线折射。会聚光束的相位积分尚未对账。"""

    kind = "FRESNELS"
    verified = False
    opd_supported = False
    mode = kernel.PLANE

    def sag(self, x, y):
        _, zx, zy = super().sag(x, y)
        return np.zeros_like(zx), zx, zy


_SHAPES = {
    "STANDARD": Standard,
    "COORDBRK": Standard,
    "EVENASPH": EvenAsphere,
    **{cls.kind: cls for cls in (OddAsphere, AlternateEven, AlternateOdd, ExtendedAsphere, ExtendedOddAsphere, ExtendedPolynomial, QTypeAsphere, Tilted,
                                 Superconic, Irregular, Conjugate, OffAxisConic, QFreeform, Chebyshev, Polynomial, ZernikeFringeSag, ZernikeStandardSag, ZernikeAnnularSag)},
    "BICONICX": Biconic,
    **dict.fromkeys(grin.KINDS, Gradient),
    "BICONIC": Biconic,
    "BICONICZ": BiconicZernike,
    "TOROIDAL": Toroidal,
    "PARAXIAL": Paraxial,
    "RETROREF": RetroReflect,
    "ABCDSURF": RayMatrix,
    "PARAX_XY": ParaxialXY,
    **{cls.kind: cls for cls in (CubicSpline, ExtendedCubicSpline, Periodic, OddCosine, GridSag, GridPhase, ExtendedFresnel, CylinderFresnel, GeneralizedFresnel, Binary1, Binary2, Binary3, Binary4, ZonePlate, RadialGrating, ToroidalGrating, EllipticalGrating, EllipticalGrating2, VariableLineGrating, DiffractionGrating, FringePhase, StandardPhase, AnnularPhase, Hologram1, Hologram2)},
    "FRESNELS": Fresnel,
    "FRESNEL": Fresnel,
}


def make(surface: Surface, *, sag_normals=False) -> Shape:
    kind = surface.type.upper()
    cls = _SHAPES.get(kind)
    if cls is None:
        raise NotImplementedError(f"面型 {surface.type} 不在复现范围内")
    shape = cls(surface)
    shape.sag_normals = sag_normals
    return shape


# 内核实现的面孔径；用户定义孔径（8/9）需要外部孔径文件，未实现，报错而不是当作无孔径
_APERTURES = (0, 1, 2, 3, 4, 5, 6, 7, 10)


def aperture_row(item, aiming: bool) -> np.ndarray:
    """内核的孔径行。金标准 is_ray_vignetted：容差乘在半径平方上，光阑面在瞄准时放宽一个量级。"""
    s = item.surface
    code = s.aperture_code
    if code in (8, 9):
        raise NotImplementedError("用户定义面孔径（类型 8/9）需要外部孔径文件，未实现（两者的码值语义相反）")
    if code not in _APERTURES:
        raise NotImplementedError(f"孔径类型码 {code} 不在 1–10 范围内")
    epsilon = 1.0 - (1e-7 if item.is_stop and aiming else 1e-8)
    return np.array([code, s.ap_min, s.ap_max, s.ap_dx, s.ap_dy, (item.semi or s.ap_max) if code == 10 else 0.0, epsilon], dtype=float)


def alternate_start(surfaces):
    """已对过账的反向根路径，返回第一个 Alternate 面号。"""
    first = next((s.index for s in surfaces if s.type in ("ALTERNAT", "ALTERNAO")), None)
    if first is not None and (any(s.has_pose or s.mirror for s in surfaces)
                              or any(s.type != "STANDARD" or s.conic for s in surfaces if s.index > first)):
        raise NotImplementedError("Alternate surfaces require a coaxial transmitting lens followed by spherical or plane Standard surfaces")
    return first


def pack(system) -> kernel.Packed:
    """把系统排成内核数据。"""
    items = system.items
    aiming = system.lens.ray_aiming > 0
    rows = [it.shape.row() for it in items]
    first = alternate_start(system.lens.surfaces)
    modes = [kernel.REVERSE_SPHERE if first is not None and it.index > first else it.shape.mode for it in items]
    if first is not None or kernel.POLYNOMIAL in modes or any(len(row) != kernel.ROW for row in rows):
        parameters = (np.concatenate(rows), np.cumsum([0, *(len(row) for row in rows)], dtype=np.int64))
    else:
        parameters = np.asarray(rows)
    profiles = None
    if any(it.type in grin.KINDS for it in items):
        profiles = np.zeros((len(items), grin.WIDTH))
        for i, it in enumerate(items):
            if it.type in grin.KINDS:
                profiles[i] = it.shape.profile
    return kernel.Packed(
        mode=np.array(modes, dtype=np.int64),
        P=parameters,
        AP=np.array([aperture_row(it, aiming) for it in items], dtype=np.float64),
        vz=np.array([it.vertex_z for it in items], dtype=np.float64),
        nafter=np.array([it.n_after for it in items], dtype=np.float64),
        mirror=np.array([bool(it.reflect) for it in items], dtype=np.bool_),
        sign=np.array([float(it.sign) for it in items], dtype=np.float64),
        index=np.array([it.index for it in items], dtype=np.int64),
        n0=float(system.n_before(0)),
        wavelength_mm=float(system.wavelength) * 1e-3,
        stop=-1 if system.stop is None else int(system.stop),
        poses=(np.array([inverse_pose(it.relative_pose)[:3] for it in items])
               if system.has_pose or profiles is not None else None),
        profiles=profiles,
        error_controlled=system.grin_integration == "error_controlled",
    )
