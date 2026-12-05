"""rtc：浮点 64 位的序列光线追迹内核（复现 OpticStudio 复现范围内的功能）。

模块地图：
- :mod:`rtc.zmx` / :mod:`rtc.material`：输入与折射率
- :mod:`rtc.kernel`：numba 内核，矢高、求交、折射/反射/衍射、孔径、瞄准，带切向的单步只有这一份
- :mod:`rtc.surface_series` / :mod:`rtc.forbes` / :mod:`rtc.implicit` / :mod:`rtc.zernike_sag`：按面的实际项数计算矢高、空间导数和系数偏导
- :mod:`rtc.chebyshev` / :mod:`rtc.freeform` / :mod:`rtc.polynomial`：Chebyshev、离轴二次曲面、二维 Forbes 曲面及二维齐次多项式
- :mod:`rtc.grating` / :mod:`rtc.ruled_grating`：光栅的刻线相位、切向偏折及其导数
- :mod:`rtc.alternate`：Alternate 面后的反向球面分支
- :mod:`rtc.surface_layout`：基础行与可变长系数区布局
- :mod:`rtc.geometry`：把面参数排成内核的参数行，近轴曲率
- :mod:`rtc.trace`：发射与瞄准约定、RayBlock、理想透镜相位
- :mod:`rtc.psf`：出瞳、OPD、FFT/Huygens PSF、Strehl/STRH
- :mod:`rtc.operands`：派生操作数
- :mod:`rtc.analysis`：工程分析（扇形图、点列、场曲畸变、相对照度、波前、MTF……）
- :mod:`rtc.registry`：按 OpticStudio 评价函数参数约定登记的操作数，saos 的 rtc 后端按名字求值
- :mod:`rtc.adtrace`：优化雅可比，给内核的单步播设计变量的切向种子
- :mod:`rtc.optimize`：最小二乘设计（残差和雅可比），带约束的生产优化器在 :mod:`saos.backend.rtc_optim`
- :mod:`rtc.cli`：``uv run python -m rtc.cli sag|trace|psf`` 命令行

面型参数对照、实测事实与未定项见 :mod:`rtc.geometry` 的模块说明。
"""

__version__ = "0.2.0"
