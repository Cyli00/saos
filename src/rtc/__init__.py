"""rtc：浮点 64 位的序列光线追迹内核（复现 OpticStudio 复现范围内的功能）。

模块地图：
- :mod:`rtc.zmx` / :mod:`rtc.material`：输入与折射率
- :mod:`rtc.kernel`：numba 内核，矢高、求交、折射/反射/衍射、孔径、瞄准，带切向的单步只有这一份
- :mod:`rtc.surface_series` / :mod:`rtc.forbes` / :mod:`rtc.implicit` / :mod:`rtc.zernike_sag`：按面的实际项数计算矢高、空间导数和系数偏导
- :mod:`rtc.chebyshev` / :mod:`rtc.freeform` / :mod:`rtc.polynomial`：Chebyshev、离轴二次曲面、二维 Forbes 曲面及二维齐次多项式
- :mod:`rtc.grating` / :mod:`rtc.ruled_grating`：光栅的刻线相位、切向偏折及其导数
- :mod:`rtc.grid_data` / :mod:`rtc.grid_surface`：DAT 交换和网格插值
- :mod:`rtc.sampled` / :mod:`rtc.ray_matrix`：径向样条、周期面和 ABCD 矩阵
- :mod:`rtc.facets`：Fresnel 基底与刻面法线
- :mod:`rtc.zoned`：二元分区面的连续相位和波带片的分段厚度
- :mod:`rtc.alternate`：Alternate 面后的反向球面分支
- :mod:`rtc.surface_layout`：基础行与可变长系数区布局
- :mod:`rtc.geometry`：把面参数排成内核的参数行，近轴曲率
- :mod:`rtc.trace`：发射与瞄准约定、RayBlock、理想透镜相位
- :mod:`rtc.coating` / :mod:`rtc.coating_operands` / :mod:`rtc.material.absorption`：薄膜、膜层约束与目录内透过率
- :mod:`rtc.polarization` / :mod:`rtc.analysis.transmission` / :mod:`rtc.analysis.polarization_pupil`：逐面三维电场、逐光线权重、全瞳透过率、椭圆与 Jones 瞳
- :mod:`rtc.psf`：出瞳、OPD、FFT/Huygens PSF、Strehl/STRH
- :mod:`rtc.operands`：派生操作数
- :mod:`rtc.analysis`：工程分析（扇形图、点列、场曲畸变、相对照度、波前、MTF……）
- :mod:`rtc.analysis.wavefront` / :mod:`rtc.analysis.zernike`：像面波前、光线积分和圆形或圆环上的 QR 拟合
- :mod:`rtc.analysis.rms` / :mod:`rtc.analysis.wave_export`：评价函数光瞳积分与分析数据导出
- :mod:`rtc.analysis.diffraction`：FFT 像面、方向 OTF 与频率插值
- :mod:`rtc.analysis.huygens` / :mod:`rtc.analysis.encircled`：平面波积分及有限像面内的能量
- :mod:`rtc.analysis.fans`：横向、OPD 和入瞳像差的光线扇图
- :mod:`rtc.analysis.spot`：点列、RMS/GEO 半径与像方光锥
- :mod:`rtc.analysis.fieldcurve`：单边差分场曲、Coddington 焦移与校准畸变
- :mod:`rtc.analysis.distortion` / :mod:`rtc.analysis.colour`：网格畸变、垂轴与纵向色差、色焦移
- :mod:`rtc.analysis.footprint` / :mod:`rtc.analysis.cardinal`：足迹、渐晕与一阶基点
- :mod:`rtc.analysis.sine_condition` / :mod:`rtc.analysis.biocular`：轴上正弦条件偏差、双眼会聚角
- :mod:`rtc.analysis.illumination` / :mod:`rtc.analysis.energy`：像方相对照度、等效 F 数、几何能量与 MTF
- :mod:`rtc.analysis.power`：参考光线在轴上时的逐面局部屈光度和焦长
- :mod:`rtc.analysis.gaussian` / :mod:`rtc.analysis.gaussian_nsc`：近轴高斯光束、GBP 操作数及轴向非序列平板组
- :mod:`rtc.analysis.skew_gaussian`：沿主光线传播偏斜高斯束，输出面上足迹、垂轴束腰及其方向
- :mod:`rtc.analysis.fiber`：由光瞳或像面复振幅计算单模光纤耦合与 FICL
- :mod:`rtc.pop`：从镜头逐面传播采样复场、读写 ZBF 和计算 POPD、POPI
- :mod:`rtc.analysis.pop_fiber`：由 POP 终面复场或 ZBF 计算与接收模的重叠及 FICP
- :mod:`rtc.analysis.ghost` / :mod:`rtc.analysis.ghost_energy`：折返镜头、近轴鬼像、实光线及有无镀膜的辐照度估计
- :mod:`rtc.lens_data`：镜头数据与材料约束操作数
- :mod:`rtc.tolerance.desens`：评价函数的公差灵敏度与制造良率操作数
- :mod:`rtc.surface_data`：孔径内的矢高、斜率、曲率和相位统计
- :mod:`rtc.tools` / :mod:`rtc.coordinates`：顺序处方的反转、缩放、折镜、双程、孔径、坐标与支点变换
- :mod:`rtc.quick`：快速调焦、调节半径或厚度，返回 RMS 和原生终点对账状态
- :mod:`rtc.analysis.report` / :mod:`rtc.analysis.scan`：数值处方报告与一、二维操作数扫描
- :mod:`rtc.analysis.aberrations`：CODE V 逐面五阶像差与七阶球差交叉核对
- :mod:`rtc.solves`：LDE 求解与拾取的原生记录和重算
- :mod:`rtc.registry`：按 OpticStudio 评价函数参数约定登记的操作数，saos 的 rtc 后端按名字求值
- :mod:`rtc.adtrace`：优化雅可比，给内核的单步播设计变量的切向种子
- :mod:`rtc.optimize`：最小二乘设计（残差和雅可比），带约束的生产优化器在 :mod:`saos.backend.rtc_optim`
- :mod:`rtc.cli`：``uv run python -m rtc.cli sag|trace|psf`` 命令行

面型参数对照、实测事实与未定项见 :mod:`rtc.geometry` 的模块说明。
"""

__version__ = "0.2.0"
