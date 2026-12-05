# TODO
- 偏斜高斯光束：折叠镜头同顶点平面镜附近的四个弱曲率半径和腰位读数略超 1e-9 相对差。真机对等价反射的半径读数变化可达 2.58e-9。
- 单模光纤：补齐两轴均截去瞳采样边缘、带位姿处方的非零重叠、浸没或弯曲接收面，以及离轴、反向或虚出瞳球面参考的 Huygens 耦合。核对快速法和 Huygens 小复振幅分量的剩余尾差，以及大于 256 的入瞳采样；有限源瞄准与视场渐晕因子的源功率归一化仍待测。
- POP 的 FICP 已用保存的终面场重算。仅有镜头处方时仍缺 POP 设置读取与逐面物理光学传播。
- 鬼像：24.1 公开接口未能导出 Ghost Focus Generator 原表或 GH 镜头。已用独立光线测得斜率、F 数和 EFL 大小，单反射点列与 MakeDoublePass 的六环采样对齐；仍需核对原表自身的列约定与采样。混合镜头 GPIM 导致真机退出。无镀膜辐照度已用 GAOI/RAID 和实际交点复核，镀膜双反射通量已对到独立展开镜头的 CODA。
- 近轴高斯光束：轴向矩形平板组已通过原生文件入口对账；通用 rtc 后端仍不能载入混合镜头。其他非序列物体及其逐光线交互待内核支持。

- 并发评估已有 `ctx.map` 和 `saos scan`（许可证上限 8 个实例）。暂缓：与 CPU 线程数配套的每实例优化线程分配。等真实任务需要时再做。
- 没有显式孔径的非圆零件（例如只写了半口径的切边镜片）仍按圆处理，可能漏报或误报。柱面管壁按孔径画成一圈，看不出管子的长度。
- 用户恢复目录 `Documents/Zemax/Autosave/Recovered` 中的 `fiber-air.*`（2026-10-14 00:29）会让每个新启动的 OpticStudio 弹出自动保存恢复提示，standalone 实例会因此卡住。是否清理由用户决定。
- 流程图窗口没有显示第 2 轮（2026-10-18，同一任务）：ledger 有第 0–2 轮，`evaluations/025/viz.json` 正常写出，用户反映第 2 轮结果没更新到界面、看不出第 1、2 轮的差别。界面服务 pid 103460 自 01:30 起运行。未查原因。
- `saos report` 只交付目标差距最小的一轮（本例 r001），其他轮次只在历史里列一行 G。用户要“交付这两轮的报告”时没有办法指定轮次或并排比较两轮的各项数值。
- 非序列还没覆盖的（第 0 步定为不在范围内，等用户的 issue 再做；2026-10-20 按 ZOS-API 2024 R1 反射核对）：光源页（偏振、光源颜色/光谱文件、Sobol/随机采样、预传播、阵列）；Type 页（Rays Ignore This Object、Consider/Ignore Objects、Object Is A Detector、探测器记录光谱）；衍射页（光栅 DLL、按级次分裂）；折射率页（GRIN、双折射）；体物理的光致发光模型（PhotoluminescenceModel：吸收、发射、量子产率文件）；混合模式（序列系统里的 NonSequential 面）；源功率单位（Watts/Lumens/Joules）；极坐标、彩色、体探测器的读数，Path Analysis；NSC 下的优化（NSDD/NSTR 进评价函数）和公差没试过。Standard Lens、CAD、多边形等常用类型没有轮廓（画不出，交叠检查也不覆盖），`GetFacetedObjectData` 的三角网格可能是通用办法，没试。方形探测器超出所在体物体时会把从体侧面漏出的光记进去（杂散荧光任务实测多记 1.8 个百分点），建模说明还没有这条检查。
- GlassExpert 的成本、重量、透过率、热膨胀过滤只能由调用方的 `feasible(ctx, surface)` 提供：saos 没有材料的价格、密度、内透过率和 CTE 数据，达不到 CODE V 配好材料属性后的筛选能力。等真实任务给出这类限制时再决定数据来源。
- OpticStudio 上 `saos opt vary --param radius` 碰到被 CRVT 行盖住的格时不生效也不报错：`RadiusCell.MakeSolveVariable()` 之后存盘的 `CURV` 和 `CRVT` 仍是固定（2026-11-07 实测）。rtc 已改成设在单元格上，ZOS 后端没动。
- `ZOS_ERROR` 这个错误码实际表示任一后端的操作失败；改名会破坏协议，暂时只在 `saos --help` 里说明。
- rtc 上 `lens save` 出现过一次 `VERIFY_FAILED`（`sph2.zmx differs after reloading from the state before saving`，2026-11-07 评测任务 evalafter），原因没查。
- `tests/record_truth.py cases` 录 `wavefront_rms` 时把归一化视场坐标当视场单位传给了 `ctx.wavefront_rms`，`truth.json` 里的值因此对应 0.6°、1.0° 这类视场而不是视场表的 3°、5°（2026-11-10 离线回放确认）。`tests/rtc/test_case_truth.py` 按录入时的调用回放，数值可用；下次重录时改成按视场单位传，并同步那条测试。
- `capability.table()` 为取 `OPTICSTUDIO_ONLY`、`OPTICSTUDIO_SCANS`、`STAGE_BACKENDS` 三个常量导入了整个 `saos.daemon`。
- `tests/test_zemax_*.py` 里改成断言公开接口的几处（`ctx.dirty`、`configurations()`、`optical_system()`）没有在真机上跑过；下次 `SAOS_RUN_ZEMAX=1` 时确认。
- worker 单个条目的时限 `SAOS_WORKER_ITEM_S` 默认 7200 s 是兜底估计，没有业务依据；等真实任务里出现长条目时按实测定。
- rtc 的点列、MTF、相对照度和包围能量还要接入 `rtc.analysis.transmission.ray_weights`。与波动分析共用瞳切趾时核对归一化：OpticStudio 24.1 的均匀、高斯和余弦三次切趾分别写 GFAC 0 0、0.8 1 和 0 2（实测样本在 `tests/fixtures/rtc/polar/probes/illumination.json`）。
- Jones 瞳的系统二向衰减与延迟已用两次正交输入的真机复场核对，尚缺独立整瞳分析对照。待核对衍射/理想相位面、膜层拾取。混合系统依赖 NONSEQCO 输出组内界面与介质。加密膜只读名称；处方构建、Jones 面准入和分析报告对偏振设置的覆盖待工作流集成。
- 判定上收进度量目录（2026-11-13 统计 `work/` 里 18 份需求单的 254 个脚本判定；其中 `20261015-205649-fiber-grin-no1b` 在 `fiber`、`fiber-no1b` 两个工作区各有一份，按任务去重是 17 个任务、237 个）。2026-11-14 按判定 id 逐个重新归类（括号里是 id 种数）：点列/PSF/包围能量/波前 57（17），零件间隙与边厚 35（11），收集与 NA 31（7），畸变/视场 25（4），材料与透过率 24（14），长度类 23（11），焦点/变焦/热/F 数 22（14），有效性 15（6），外形尺寸与质量 7（4），CRA/相对照度 7（4），MTF 6（4），另有 2 个未归类（`monotonic`、`stat_error`），合计 254。原来的十类合计 235，间隙、长度、焦点、材料四类的边界没记下来，无法复核；95 个脚本没有 docstring。目录现有 11 项，`spot` 只算单波长、绕自身质心。最值得先收的是多色点列（参考点和波长权重要做成参数，各任务定义不一），其次是零件间隙/边厚和收集比例（`saos.micro` 已有原语）。按 `AGENTS.md`，上收前后同一批镜头的数值要逐项一致，需要把这些任务的镜头和脚本拿来对跑，还没做。
- 起型子 agent 实验（2026-11-13 暂缓，起型仍由主会话做）：当时的子 agent 草稿（只读检索、一阶/三阶估算、`opus` + `effort: high`）已按用户要求删除，重启时重写。评测方案已定：取 `work/` 里 ar-glasses-camera、lll-nightvision-obj、ar-glasses-telephoto、fiber-air 四份需求单复制成新任务，对照组主会话自己起型、实验组委托子 agent，之后同一优化预算、autonomous、只在 rtc 上跑，每格 3 次共 24 次；主量是最后一轮 `shortfall`（unreconciled 单列），另比 reach gate 是否通过、起型耗时与 token。重启前要先补工具隔离：frontmatter 的 `tools` 只能整件开关，按命令收窄要靠 frontmatter 的 `PreToolUse` hook；专利检索现在只能 `python -c` 调、hook 审查不了，需要一个只读的检索/缩放 CLI；草稿没给 Write 却要求写处方，`saos measure` 也不收处方。`effort` 会被环境变量 `CLAUDE_CODE_EFFORT_LEVEL` 覆盖。
- 通用接口计划（2026-11-13）原定验收里没达成、本轮不做的：
  - ctx 方法的 docstring 没有逐个写齐参数与单位、返回结构、后端差别、错误码四项（例：`ctx.op` 缺返回结构和单位）。
  - `saos backends` 的能力表没有拿 `tests/rtc/omnibus.py` 的全覆盖案例核对；预测为 `refused` 的操作数只测了 MTHA 一个。
  - 原要求技能里点名后端的行数明显下降，2026-11-13 计数反而由 57 增至 61。
  - 没有用 `non_sequential`、`mixed`、`reflective` 三个案例逐节走查阶段 1–2 的文字。
  - `saos measure` 只收操作数和度量目录项，追迹和点列没有无状态入口（脚本仍走 `exec`，分析走 `lens analysis`）。

## rtc 待办（2026-11-10 从已删除的计划文档并入；当时的细节用 `git show 3c488f0:docs/plans/<文件>` 查）

按对通用接口的阻塞程度排（2026-11-13，计划第 11 步）：前两项决定序列系统（第 0 步定的 A2）能不能整段留在 rtc 上，其后是会把整份镜头或整类判定挡在 rtc 外面的，再往后是数值差异和性能。非序列不在范围内。

- **非同轴光路的严格对账**（OpticStudio 24.1，2026-12-05，18 个变体）：偏心倾斜光阑的近轴/实际瞄准都以本面坐标为目标；打开和关闭瞄准缓存时，真机迭代停止后少数交点仍相差至 3.06e−8 mm。须查清种子、缓存插值和停止准则。出瞳位置 `EXPP` 的双主光线构造在六组异面光线变体未达到 1e−9 相对误差，最大绝对差 1.93e−6 mm；`EXPD` 的非同轴放大率也待录制。十个 strict xfail 见 `tests/rtc/test_geometry_truth.py`。补测 Consider Coordinate Breaks 配物方 NA 的 EFFL 发射高度。已有 OPD 对账覆盖主波长、有限/无限物距及折叠平面镜，其余波长和曲面折镜待对照。
- **带姿态系统的衍射**：32×32 光瞳上，折叠与 SCBD 面偏心两例的 Huygens PSF 最大绝对差分别为 8.10e-6、5.10e-6，Huygens MTF 为 2.92e-5、1.36e-4。落实有倾斜或偏心时像面上光瞳单元的投影后再开放。folded 的复色 FFT PSF 最大绝对差 2.01e-7、最大相对差 2.87e-4，复色光瞳重采样仍待对账。sequential_reverse 在 32 点各波长的真机 FFT PSF 网格均为空，需补测更高采样后的强像差成像。
- **波前**：真实瞄准的出瞳位置会影响 OPD。iris_real 的 ZERN 系数在 32 点采样差到 1.35e-5 波；基础 iris 在 32/64/128 点的系数差小于 4e-8 波。强渐晕 iris 的 32 点、231 项 Standard 拟合矩阵条件数 3.62e8，QR 解与真机最大差 1.48 波，在 rtc 拒绝这一病态拟合。ZERN 和四项 RW 的全域仍标未对账。含非序列组的传播与带渐晕因子的 Zernike 随视场扫描待实现。成组 OPDX 的完整方格和 Y 视场的半瞳向导已对账，非对称系统半瞳组尚待测量。
- **FFT 衍射**：32 点 sequential 复色 PSF 第二视场最大绝对差 3.20e-7，低强度像元的相对差超标。待测 MTF 相位显示、随视场及离焦扫描、MTF 操作数的稀疏模式和自动采样加倍、MSW 系列。sequential 单色轴上 20 cycles/mm 在 32/64/128 点用 FFT 曲线代入稀疏 MTFT，差 −0.03007/+0.00506/+0.00316，MSWT 差 +0.00142/+0.00427/+0.00084。
- **衍射包围能量**：有限 PSF 的圆、方和两条线方向的像素面积积分已实现。sequential 第一波长轴上 10 µm 的能量分数在 32/64/128 点比 DENF 低 0.007878/0.002678/0.000958；80% 半径比 DENC 大 0.491/0.074/0.085 µm。待对准真机的积分边界、归一化和六种参考，之后再注册操作数。
- **Huygens**：平面参考、平像面的 PSF/MTF 和 STRH 已实测。待测球面参考、带渐晕因子的视场、显式裁光的光阑、反射系统含理想面的传播，以及 MTF 的自定义最高频率。STRH 的偏振、多配置与全域标记待核实。
- **后端仍拒绝、底层已有候选实现的**：蜘蛛、椭圆孔与遮挡、矩形遮挡（`rtc_lens.from_prescription(experimental=True)`）；非球面、双锥、环面反射镜和反射后的近轴面；反射系统的三阶像差。
- **rtc 还没有的评价函数行与操作数**：RAED。
- **还没对账的**：优化路径（步长和阻尼与 OpticStudio 的 DLS 不同，局部极小可能不同）。
- **曲面统计**：DSAG/DSLP/DCRV 的非球面最佳拟合球、复合/STAR 矢高、离轴或非圆孔径及 DCRV 非球面曲率仍待对账；球面曲率极差及旋转对称面的零弧矢斜率极值位置受数值舍入影响。DPHS/QSLP 已对账 Binary 2 一级衍射面的居中相位统计；其他级次和 Mode 1 未录制。
- **体积和质量操作数**：VOLU/TMAS 的偏心及非圆孔、存在共同通光区域的环形遮挡、两面相交或积分未收敛的双锥面及渐变材料密度仍待真机对账。OpticStudio 24.1 的公开评价函数枚举没有 OMMI、OMMX、OMSD。
- **曲率求解与出瞳**：主光线高度非零且面后折射率为负时，OpticStudio 的 ChiefRayAngle 每次编辑都会发散，rtc 报 BACKEND_UNSUPPORTED。PupilPosition 在平常光焦度上的实测与真机相符，强面自动降低差分视场的规则和强制迭代选项还需录制。零区带 OPD 用主光线与自身比较，厚度不定；真机接受目标后产生约 9.95e9 mm，rtc 报 BACKEND_UNSUPPORTED。非同轴系统的光线求解、跨坐标系的几何求解及坐标断点的主光线偏心/倾斜求解仍待对账。
- **CODE V AUT 对照**：同一 AUT 四轮终点，中心加权点列的误差函数与 CODE V 在 sequential 相差 0.0807%，iris 相差 0.7430%；核查 iris 的入瞳瞄准和非零 WTA 的加权约定。
- **自动半口径**：与 OpticStudio 对上的旋转对称取样规则（只沿 ±视场方向取边缘光线）还没成为生产默认；默认的 16 点算法在 33 个变体里有 5 个偏差超过 1e-6 mm，旋转对称最大 0.19 mm、环面 0.70 mm。双锥面、环面的规则没对上。
- **出瞳 EXPP、EXPD**：rtc 用近轴定义，OpticStudio 用小视场实光线。瞄准开时它的读数随最大视场变，规则没定出来（`iris_real` 的用例标 `xfail`）；面很强时它用的视场角会从 0.01° 降级，降级规则也没定。已查明的部分写在 `rtc.system.OpticalSystem.exit_pupil` 的说明里。
- **视场渐晕因子**：表外视场取曼哈顿距离最近的表内行，距离相等时怎么取没有样本；表外视场的 AD 追迹没有用例。Float By Stop Size 配瞄准 off 仍用近轴传递系数，没和 OpticStudio 的标定方式对齐。
- **遮挡**：窗口和报告叠画了遮挡折线，没做人工核对；实体交叠检查不扣除遮挡区。
- **光阑半口径变量**只在内存里，存盘只留数值。**换料变量**同样只在内存里：缺一份 OpticStudio 存盘样本，重新加载后要重新 `opt vary --param material`。
- **局部优化加速**（基线用 `tests/bench_rtc_optim.py` 测，2026-11-06：38 个变量、192 个残差，一次求值 4.8 ms，其中内核追迹只占 0.57 ms；雅可比 190 ms，占一次迭代的 87%）：切向导数（`rtc.adtrace`）接进 `rtc_optim`，先接 TRAC/TRAR/OPDX 残差行，要补 OPD 参考球、OPDX 的 piston 与倾斜、质心组、求解和模型玻璃的导数；差分时冻结自动半口径，只在评价函数不依赖半口径、也没有浮动孔径时做。切向没有差分噪声（带边界的 OPDX 案例里差分雅可比个别列相对差到 2.35e-2）。
- **顺序自由曲面**（OpticStudio 24.1，2026-12-05）：二维 Q-Type Freeform 已对到四阶，五阶及以上需要复现真实求交、法线及近轴项的映射。八阶的 43 个单项已做黑盒测量；公开递推对 m≥2、n≥2 与实测不符，m=1 的部分余弦项另影响 EFFL。`POLYNOMI` 八个纯 X/Y 偶次系数的网格矢高已对上，斜入射像面残差 3.43e−8 mm；继续查原生求交迭代取法线的位置。24.1 的公开枚举只有 Polynomial 和 Extended Polynomial，CODE V 的 XYP 可转换为后者。Alternate Even/Odd 下游含坐标断点、非球面或反射时的逆向交点和波前均待测。
- **衍射与数据曲面**：普通 Fresnel 第一、二面的实光线已在后端放行。第二面只计几何光程时 PLEN 最大差 0.0422 mm，试验积分的 OPDX 仍差 1.69e−6 波，波前接口拒绝。环形 Zernike Phase 的真机第 81 项可读，第 92 项 SPHS 使本实例断开，rtc 暂仅准入 80 项；继续测 Extended/Generalized/Cylinder Fresnel、Binary 3/4、Zone Plate、体全息。Grid Sag/Phase 的 DAT 插值、Cubic/Extended Cubic Spline、Periodic、Odd Cosine、ABCD、Retro Reflect、Slide 与 Lenslet Array 待实现。
- **后续媒质及自定义面**：Gradient 1–12、Gradium、Grid Gradient、双折射、NURBS、TrueFreeForm 与用户自定义面待测。
- 顺序特殊面的出瞳直径待严格对账。Elliptical Grating 1/2 与 Variable Line Space Grating 的 EXPD 最大差 9.73e−5 mm（Elliptical Grating 2）。Conjugate、Elliptical Grating 1、Variable Line Space Grating 的逐面 PARY/PATY 已核对特殊面在首面时的轴上 Y 瞳光线；非零视场、X 瞳和多个特殊面组合仍缺真值。
- **材料**：色散公式 4、10 没有真实目录样品，只有合成系数的观测；ZTG/MIL、GRIN、双折射、逐面局部环境、TCE 几何缩放没接入。
- **Expert 类**：与 CODE V 的速度对比没跑完（`tests/bench_experts.py`；CODE V 的 Glass Expert 双胶合 210.6 s、6 片专利镜头 1020.5 s）；CODE V 的 Asphere Expert 在 0 个非球面时的误差函数与 Glass Expert 的初值不一致，原因没查；切向排名在光阑前候选面上没和 OpticStudio 比过。
- **用 ZEBASE 选起点**：只有草案，没实现。动手前要用户确认许可条款：能否用程序只读访问 `ZebaseDb.db` 的明文规格表；能否把设计另存为 `.zmx` 放进任务目录；以它为起点的镜头交付第三方有没有限制；出处是专利的设计是否要做侵权排查。

- **点列**：`kit.spot` 可接入 `rtc.analysis.spot.standard_spot` 已对账的六环和方格。Dithered 的确定性伪随机瞳序列仍缺逐点真值。24.1 的 Through Focus 和 Full Field 窗口没有数值输出。八份处方的五个离焦平面已通过移动像面的 Standard Spot 独立回放；Full Field 的非主光线共参考与放大倍率仍待直接验证。
- **几何分析对账**：ABCD 在偏轴场的矩阵分量最大绝对差 5.30e-8、最大相对差 8.39e-7；DISG 的最大绝对差 9.36e-9 个百分点、小畸变量的最大相对差 1.38e-6。须核对差分步长与载入后面数据。24.1 的 Grid Distortion 文本未单列 keystone、smile。混合处方有原厂窗口结果，等 rtc 支持组内非序列追迹后再启用。
- **相对照度**：均匀瞳、无偏振的像方方向余弦积分已经实现。RELI、EFNO 保持未对账。iris 的 RI 在密度 10、32、50 的最大相对差分别为 7.17e-5、3.01e-4、1.73e-4，须查像方反求光瞳的边缘处理。后端载入 iris_vignetting 时第 5 面半径由 2.888314 mm 重算到 2.953259 mm，RELI 最大相对差增至 3.37e-4。
- **OSCD**：同轴无穷远、瞄准关闭时的零瞳带 Welford 定义已对账。Shack 非零瞳带仍须查参考场角和投影，iris_vignetting 的候选公式最大绝对误差 2.69e-6。强曲面出瞳探测角自适应、有限物距及瞄准打开的模式也待核对。
- **几何能量与 MTF**：单色或非等权多色的衍射能量修正仍由 `experimental=True` 启用。在极低能量处相对误差可达 6.51e-6。GMTA、GMTS、GMTT 的方格模式已对账，快速模式的取样和权重待实测。GENC/GENF 无衍射缩放时 3,456 行中对上 3,168 行；另 288 行的光斑比艾里半径小且参考点不为顶点，自动量程待核。带衍射缩放的操作数也待核。
- **功率场图、瞳图**：POWF/POWP 的轴上瞳心已核对 1,944 个数据项和 72 个缺省参数组合。离轴或偏瞳环的投影仍未定，8/16 方位的候选方法在 iris 上最高差 0.0863 D，在 reflective 上最高差 8.21 mm。
- **有面位姿的中间面扇图**：folded 的第 1、3 面所在前组没有有限近轴焦点，OpticStudio 仍给出有限的横向与 OPD 扇图。用局部面交点和平面波直接作参考，第 3 面分别差 1.55e-3 µm、3.78e-3 波。待核对原厂无焦参考平面。这两类中间面请求已显式拒绝。
- **有面位姿的场曲和畸变**：folded 与 sequential_explicit 上，主光线微分焦移最大差 1.11e-11、1.63e-9 mm；畸变最大差 7.58e-8、5.38e-8 个百分点。待查斜主光线的差分精度和 Coddington 主截面在各面局部坐标间的传递。网格畸变的 ABCD 参考矩阵最大绝对差 5.73e-9、3.55e-8，folded 的 DIMX(Int1=0) 差 0.00979 个百分点。场曲与畸变组合窗口、网格窗口及相应的 FCGS、FCGT、ABCD、DISG、DIMX 均拒绝有面位姿的系统。独立 DISA、DISC、SMIA 已回放。
- **有面位姿的相对照度**：folded 与 sequential_explicit 在原厂采样上的最大相对误差分别为 1.39e-6、1.71e-3，有效 F/# 为 1.10e-6、3.01e-3。须核对离轴出瞳参考球与积分边界。相对照度窗口、RELI、EFNO 已显式拒绝有面位姿的系统。
