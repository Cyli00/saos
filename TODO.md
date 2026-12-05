# TODO

- 并发评估已有 `ctx.map` 和 `saos scan`（许可证上限 8 个实例）。暂缓：与 CPU 线程数配套的每实例优化线程分配。等真实任务需要时再做。
- 没有显式孔径的非圆零件（例如只写了半口径的切边镜片）仍按圆处理，可能漏报或误报。柱面管壁按孔径画成一圈，看不出管子的长度。
- 用户恢复目录 `Documents/Zemax/Autosave/Recovered` 中的 `fiber-air.*`（2026-10-14 00:29）会让每个新启动的 OpticStudio 弹出自动保存恢复提示，standalone 实例会因此卡住。是否清理由用户决定。
- 流程图窗口没有显示第 2 轮（2026-10-18，同一任务）：ledger 有第 0–2 轮，`evaluations/025/viz.json` 正常写出，用户反映第 2 轮结果没更新到界面、看不出第 1、2 轮的差别。界面服务 pid 103460 自 01:30 起运行。未查原因。
- `saos report` 只交付目标差距最小的一轮（本例 r001），其他轮次只在历史里列一行 G。用户要“交付这两轮的报告”时没有办法指定轮次或并排比较两轮的各项数值。
- 非序列还没覆盖的（第 0 步定为不在范围内，等用户的 issue 再做；2026-10-20 按 ZOS-API 2024 R1 反射核对）：光源页（偏振、光源颜色/光谱文件、Sobol/随机采样、预传播、阵列）；Type 页（Rays Ignore This Object、Consider/Ignore Objects、Object Is A Detector、探测器记录光谱）；衍射页（光栅 DLL、按级次分裂）；折射率页（GRIN、双折射）；体物理的光致发光模型（PhotoluminescenceModel：吸收、发射、量子产率文件）；混合模式（序列系统里的 NonSequential 面）；源功率单位（Watts/Lumens/Joules）；极坐标、彩色、体探测器的读数，Path Analysis；NSC 下的优化（NSDD/NSTR 进评价函数）和公差没试过。Standard Lens、CAD、多边形等常用类型没有轮廓（画不出，交叠检查也不覆盖），`GetFacetedObjectData` 的三角网格可能是通用办法，没试。方形探测器超出所在体物体时会把从体侧面漏出的光记进去（杂散荧光任务实测多记 1.8 个百分点），建模说明还没有这条检查。
- GlassExpert 的成本、重量、透过率、热膨胀过滤只能由调用方的 `feasible(ctx, surface)` 提供：saos 没有材料的价格、密度、内透过率和 CTE 数据，达不到 CODE V 配好材料属性后的筛选能力。等真实任务给出这类限制时再决定数据来源。
- OpticStudio 上 `saos opt vary --param radius` 碰到被 CRVT 行盖住的格时不生效也不报错：`RadiusCell.MakeSolveVariable()` 之后存盘的 `CURV` 和 `CRVT` 仍是固定（2026-11-07 实测）。rtc 已改成设在单元格上，ZOS 后端没动。
- `ctx.wavefront_rms` 和 FFT MTF 在非主波长上仍用本波长的参考球；向导波前行在所有波长用主波长的参考球。
- `ZOS_ERROR` 这个错误码实际表示任一后端的操作失败；改名会破坏协议，暂时只在 `saos --help` 里说明。
- rtc 上 `lens save` 出现过一次 `VERIFY_FAILED`（`sph2.zmx differs after reloading from the state before saving`，2026-11-07 评测任务 evalafter），原因没查。
- `tests/record_truth.py cases` 录 `wavefront_rms` 时把归一化视场坐标当视场单位传给了 `ctx.wavefront_rms`，`truth.json` 里的值因此对应 0.6°、1.0° 这类视场而不是视场表的 3°、5°（2026-11-10 离线回放确认）。`tests/rtc/test_case_truth.py` 按录入时的调用回放，数值可用；下次重录时改成按视场单位传，并同步那条测试。
- `truth.json` 的 `opd` 记录通过 `ctx.op` 单独求一行，不能检验自定义 OPDX 方格组的参考。序列向导 GQ、RA 两种采样已逐行回放；历史 21 点自定义方格组还需成组重录和核对。
- `BICONICZ` 在 `rtc.RECONCILED_TYPES` 里（`.zmx` 读得了），`rtc_lens.TYPES` 没有它（处方建不出），所以 `saos backends` 整表的 `surface_type` 不列它；`--lens` 的判定是对的。
- `capability.table()` 为取 `OPTICSTUDIO_ONLY`、`OPTICSTUDIO_SCANS`、`STAGE_BACKENDS` 三个常量导入了整个 `saos.daemon`。
- `tests/test_zemax_*.py` 里改成断言公开接口的几处（`ctx.dirty`、`configurations()`、`optical_system()`）没有在真机上跑过；下次 `SAOS_RUN_ZEMAX=1` 时确认。
- worker 单个条目的时限 `SAOS_WORKER_ITEM_S` 默认 7200 s 是兜底估计，没有业务依据；等真实任务里出现长条目时按实测定。
- **切趾**：顺序镜头的 GFAC、批追迹功率、点列图与几何 MTF 的等功率取样已对账。有限物距下 GENC 的半径仍差 1.85–15.14 µm，相对照度和衍射分析的加权待对账。
- 判定上收进度量目录（2026-11-13 统计 `work/` 里 18 份需求单的 254 个脚本判定；其中 `20261015-205649-fiber-grin-no1b` 在 `fiber`、`fiber-no1b` 两个工作区各有一份，按任务去重是 17 个任务、237 个）。2026-11-14 按判定 id 逐个重新归类（括号里是 id 种数）：点列/PSF/包围能量/波前 57（17），零件间隙与边厚 35（11），收集与 NA 31（7），畸变/视场 25（4），材料与透过率 24（14），长度类 23（11），焦点/变焦/热/F 数 22（14），有效性 15（6），外形尺寸与质量 7（4），CRA/相对照度 7（4），MTF 6（4），另有 2 个未归类（`monotonic`、`stat_error`），合计 254。原来的十类合计 235，间隙、长度、焦点、材料四类的边界没记下来，无法复核；95 个脚本没有 docstring。目录现有 11 项，`spot` 只算单波长、绕自身质心。最值得先收的是多色点列（参考点和波长权重要做成参数，各任务定义不一），其次是零件间隙/边厚和收集比例（`saos.micro` 已有原语）。按 `AGENTS.md`，上收前后同一批镜头的数值要逐项一致，需要把这些任务的镜头和脚本拿来对跑，还没做。
- 起型子 agent 实验（2026-11-13 暂缓，起型仍由主会话做）：当时的子 agent 草稿（只读检索、一阶/三阶估算、`opus` + `effort: high`）已按用户要求删除，重启时重写。评测方案已定：取 `work/` 里 ar-glasses-camera、lll-nightvision-obj、ar-glasses-telephoto、fiber-air 四份需求单复制成新任务，对照组主会话自己起型、实验组委托子 agent，之后同一优化预算、autonomous、只在 rtc 上跑，每格 3 次共 24 次；主量是最后一轮 `shortfall`（unreconciled 单列），另比 reach gate 是否通过、起型耗时与 token。重启前要先补工具隔离：frontmatter 的 `tools` 只能整件开关，按命令收窄要靠 frontmatter 的 `PreToolUse` hook；专利检索现在只能 `python -c` 调、hook 审查不了，需要一个只读的检索/缩放 CLI；草稿没给 Write 却要求写处方，`saos measure` 也不收处方。`effort` 会被环境变量 `CLAUDE_CODE_EFFORT_LEVEL` 覆盖。
- 通用接口计划（2026-11-13）原定验收里没达成、本轮不做的：
  - ctx 方法的 docstring 没有逐个写齐参数与单位、返回结构、后端差别、错误码四项（例：`ctx.op` 缺返回结构和单位）。
  - `saos backends` 的能力表没有拿 `tests/rtc/omnibus.py` 的全覆盖案例核对；预测为 `refused` 的操作数只测了 MTFT 一个。
  - 原要求技能里点名后端的行数明显下降，2026-11-13 计数反而由 57 增至 61。
  - 没有用 `non_sequential`、`mixed`、`reflective` 三个案例逐节走查阶段 1–2 的文字。
  - `saos measure` 只收操作数和度量目录项，追迹和点列没有无状态入口（脚本仍走 `exec`，分析走 `lens analysis`）。

## rtc 待办（2026-11-10 从已删除的计划文档并入；当时的细节用 `git show 3c488f0:docs/plans/<文件>` 查）

按对通用接口的阻塞程度排（2026-11-13，计划第 11 步）：前两项决定序列系统（第 0 步定的 A2）能不能整段留在 rtc 上，其后是会把整份镜头或整类判定挡在 rtc 外面的，再往后是数值差异和性能。非序列不在范围内。

- **非同轴光路的严格对账**（OpticStudio 24.1，2026-12-05，18 个变体）：偏心倾斜光阑的近轴/实际瞄准都以本面坐标为目标；打开和关闭瞄准缓存时，真机迭代停止后少数交点仍相差至 3.06e−8 mm。须查清种子、缓存插值和停止准则。出瞳位置 `EXPP` 的双主光线构造在六组异面光线变体未达到 1e−9 相对误差，最大绝对差 1.93e−6 mm。新增四份处方、32 个场表，直接用真机出射光线重建最近点仍有同样残差；三个 sequential 缩小一半物理探测角，残差约降至四分之一，须核实 EXPP 的取点规则；`EXPD` 的非同轴放大率也待录制。十个 strict xfail 见 `tests/rtc/test_geometry_truth.py`。补测 Consider Coordinate Breaks 配物方 NA 的 EFFL 发射高度；非同轴 Huygens 的出瞳采样尚未实现。已有 OPD 对账覆盖主波长、有限/无限物距及折叠平面镜，其余波长和曲面折镜待对照。
- **Huygens PSF**：`rtc.psf.psf_huygens` 已有，但出瞳取法与 OpticStudio 没对上账（变形面不一致），所以 `ctx.huygens` 在 rtc 上报 `BACKEND_UNSUPPORTED`，吃它结果的 `kit.psf_widths`、`kit.psf_axial` 也用不了，所以衍射类判定（PSF 宽度、Strehl、包围能量）在设计轮次里只能占许可证上 OpticStudio。2026-11-13 统计的 254 个脚本判定里，点列/PSF/包围能量类有 57 个，其中 psf_x/psf_y/psf_z、strehl_ratio、ee80 属于这一类。要按 OpticStudio Huygens 的出瞳与取样约定逐项对账后再放开。
- **后端仍拒绝、底层已有候选实现的**：蜘蛛、椭圆孔与遮挡、矩形遮挡（`rtc_lens.from_prescription(experimental=True)`）；非球面、双锥、环面反射镜和反射后的近轴面；反射系统的波前、三阶像差、Huygens PSF；`BINARY_2`、`FRESNELS`（没有 OpticStudio 真值）。
- **rtc 还没有的评价函数行与操作数**：STRH、RAED。
- **还没对账的**：FFT MTF（rtc 各波长以自己的主光线为参考，OpticStudio 以主波长主光线为参考）、优化路径（步长和阻尼与 OpticStudio 的 DLS 不同，局部极小可能不同）。
- **曲面统计**：DSAG/DSLP/DCRV 的非球面最佳拟合球、复合/STAR 矢高、离轴或非圆孔径及 DCRV 非球面曲率仍待对账；球面曲率极差及旋转对称面的零弧矢斜率极值位置受数值舍入影响。DPHS/QSLP 已对账 Binary 2 一级衍射面的居中相位统计，生产后端仍拒绝这一面型；其他级次和 Mode 1 未录制。
- **体积和质量操作数**：VOLU/TMAS 的偏心及非圆孔、存在共同通光区域的环形遮挡、两面相交或积分未收敛的双锥面及渐变材料密度仍待真机对账。OpticStudio 24.1 的公开评价函数枚举没有 OMMI、OMMX、OMSD。
- **曲率求解与出瞳**：主光线高度非零且面后折射率为负时，OpticStudio 的 ChiefRayAngle 每次编辑都会发散，rtc 报 BACKEND_UNSUPPORTED。PupilPosition 在平常光焦度上的实测与真机相符，强面自动降低差分视场的规则和强制迭代选项还需录制。零区带 OPD 用主光线与自身比较，厚度不定；真机接受目标后产生约 9.95e9 mm，rtc 报 BACKEND_UNSUPPORTED。非同轴系统的光线求解、跨坐标系的几何求解及坐标断点的主光线偏心/倾斜求解仍待对账。
- **CODE V AUT 对照**：同一 AUT 四轮终点，中心加权点列的误差函数与 CODE V 在 sequential 相差 0.0807%，iris 相差 0.7430%；核查 iris 的入瞳瞄准和非零 WTA 的加权约定。
- **自动半口径**：渐晕瞳、混合经纬角、双锥和环面的 SDMA 累计取样已对账。158 个已有真机存盘样本有 154 个逐面达标，有限物距实像高两例最多差 5.82e−9 mm，倾斜光阑开启瞄准两例最多差 1.99e−8 mm。另测开启实际瞄准的 FNO 变体仍有 8.84e−8 mm 偏差。
- **出瞳 EXPP、EXPD**：同轴角度和物高视场、瞄准开关及缓存开关已在存盘的有效 PUSH 下对账。修改镜头后的自动瞳偏移、横向偏移与压缩仍需补测。RAIM 第六项与 EERA 首项分别保存 robust、enhanced，同时启用时真机保留 robust；一个 sequential 的 180 条光线打开任一开关逐位相同，打开缓存最大变化 1.74e−8 mm。困难光线的备选瞄准路径待测。
- **有限物距及近轴瞄准**：有限物距、关闭瞄准的 sequential 在 85、0、−30 mm 下，浮动光阑的近轴入瞳标定与实测相符。另测 38 个强正负光焦度、光阑位置和倾斜变体，入瞳直径最大偏差 1.14e−13 mm。有限物距瞄准打开时，18 个 sequential 组合中有三个像面位置残差超过 1e−9 mm，最大 1.039e−9 mm。另测 84 个变体、每个 180 条入射光线。无偏移的首面平面光阑关闭缓存时直达光阑；曲面首光阑或后置光阑的无限物距近轴瞄准可差 1.463e−6 mm。缓存只在表内场点使用，二维表的插值种子仍需核实。iris_real 的 EXPP/EXPD 已达标，同一份镜头 324 个像面交点仍最多差 5.22e−9 mm。
- **遮挡**：窗口和报告叠画了遮挡折线，没做人工核对；实体交叠检查不扣除遮挡区。
- **光阑半口径变量**只在内存里，存盘只留数值。**换料变量**同样只在内存里：缺一份 OpticStudio 存盘样本，重新加载后要重新 `opt vary --param material`。
- **局部优化加速**（基线用 `tests/bench_rtc_optim.py` 测，2026-11-06：38 个变量、192 个残差，一次求值 4.8 ms，其中内核追迹只占 0.57 ms；雅可比 190 ms，占一次迭代的 87%）：切向导数（`rtc.adtrace`）接进 `rtc_optim`，先接 TRAC/TRAR/OPDX 残差行，要补 OPD 参考球、OPDX 的 piston 与倾斜、质心组、求解和模型玻璃的导数；差分时冻结自动半口径，只在评价函数不依赖半口径、也没有浮动孔径时做。切向没有差分噪声（带边界的 OPDX 案例里差分雅可比个别列相对差到 2.35e-2）。
- **`BINARY_2` 的手写文件**：文件写 N=0 却带 A1 时，OpticStudio 的实光线不用 A1、近轴量却用，rtc 的 EFFL、EXPP、EXPD 与它不一致（一个样例 EFFL 差 3.6%）。OpticStudio 另存后会清掉未启用的系数，重载后两边一致。
- **材料**：色散公式 4、10 没有真实目录样品，只有合成系数的观测；ZTG/MIL、GRIN、双折射、逐面局部环境、TCE 几何缩放没接入。
- **Expert 类**：与 CODE V 的速度对比没跑完（`tests/bench_experts.py`；CODE V 的 Glass Expert 双胶合 210.6 s、6 片专利镜头 1020.5 s）；CODE V 的 Asphere Expert 在 0 个非球面时的误差函数与 Glass Expert 的初值不一致，原因没查；切向排名在光阑前候选面上没和 OpticStudio 比过。
- **用 ZEBASE 选起点**：只有草案，没实现。动手前要用户确认许可条款：能否用程序只读访问 `ZebaseDb.db` 的明文规格表；能否把设计另存为 `.zmx` 放进任务目录；以它为起点的镜头交付第三方有没有限制；出处是专利的设计是否要做侵权排查。

- **点列**：`kit.spot` 可接入 `rtc.analysis.spot.standard_spot` 已对账的六环和方格。Dithered 的确定性伪随机瞳序列仍缺逐点真值。24.1 的 Through Focus 和 Full Field 窗口没有数值输出。八份处方的五个离焦平面已通过移动像面的 Standard Spot 独立回放；Full Field 的非主光线共参考与放大倍率仍待直接验证。
- **几何分析对账**：ABCD 在偏轴场的矩阵分量最大绝对差 5.30e-8、最大相对差 8.39e-7；DISG 的最大绝对差 9.36e-9 个百分点、小畸变量的最大相对差 1.38e-6。须核对差分步长与载入后面数据。24.1 的 Grid Distortion 文本未单列 keystone、smile。混合处方有原厂窗口结果，等 rtc 支持组内非序列追迹后再启用。
- **相对照度**：均匀瞳、无偏振的像方方向余弦积分已经实现。RELI、EFNO 保持未对账。iris 的 RI 在密度 10、32、50 的最大相对差分别为 7.17e-5、3.01e-4、1.73e-4，须查像方反求光瞳的边缘处理。渐晕瞳的自动半口径现已逐面对账；照度积分边界的残差仍存在。
- **OSCD**：同轴无穷远、瞄准关闭时的零瞳带 Welford 定义已对账。Shack 非零瞳带仍须查参考场角和投影，iris_vignetting 的候选公式最大绝对误差 2.69e-6。强曲面出瞳探测角自适应、有限物距及瞄准打开的模式也待核对。
- **几何能量与 MTF**：单色或非等权多色的衍射能量修正仍由 `experimental=True` 启用。在极低能量处相对误差可达 6.51e-6。GMTA、GMTS、GMTT 的方格模式已对账，快速模式的取样和权重待实测。GENC/GENF 无衍射缩放时 3,456 行中对上 3,168 行；另 288 行的光斑比艾里半径小且参考点不为顶点，自动量程待核。带衍射缩放的操作数也待核。
- **功率场图、瞳图**：POWF/POWP 的轴上瞳心已核对 1,944 个数据项和 72 个缺省参数组合。离轴或偏瞳环的投影仍未定，8/16 方位的候选方法在 iris 上最高差 0.0863 D，在 reflective 上最高差 8.21 mm。
- **有面位姿的中间面扇图**：folded 的第 1、3 面所在前组没有有限近轴焦点，OpticStudio 仍给出有限的横向与 OPD 扇图。用局部面交点和平面波直接作参考，第 3 面分别差 1.55e-3 µm、3.78e-3 波。待核对原厂无焦参考平面。这两类中间面请求已显式拒绝。
- **有面位姿的场曲和畸变**：folded 与 sequential_explicit 上，主光线微分焦移最大差 1.11e-11、1.63e-9 mm；畸变最大差 7.58e-8、5.38e-8 个百分点。待查斜主光线的差分精度和 Coddington 主截面在各面局部坐标间的传递。网格畸变的 ABCD 参考矩阵最大绝对差 5.73e-9、3.55e-8，folded 的 DIMX(Int1=0) 差 0.00979 个百分点。场曲与畸变组合窗口、网格窗口及相应的 FCGS、FCGT、ABCD、DISG、DIMX 均拒绝有面位姿的系统。独立 DISA、DISC、SMIA 已回放。
- **有面位姿的相对照度**：folded 与 sequential_explicit 在原厂采样上的最大相对误差分别为 1.39e-6、1.71e-3，有效 F/# 为 1.10e-6、3.01e-3。须核对离轴出瞳参考球与积分边界。相对照度窗口、RELI、EFNO 已显式拒绝有面位姿的系统。
- **系统视场、孔径组合**：近轴像高、实像高、经纬角、工作 F/# 和物方锥角的同轴关闭瞄准路径已与 sequential 样本对比。有限物距实像高的真机迭代在目标前停止，在 12 个变体各 131 个视场中偏差最大 4.404e−8 mm。独立改变物距、曲率、孔径及场表的 13 个处方各测 245 个像高，强曲率处方中误差偏离径向；单纯调整径向 Newton 的停止阈值无法复现。EPD 配近轴像高或经纬角、工作 F/# 配角度，在关闭缓存的首面平面光阑下，有限和无限物距的两种瞄准均已对账（12 个组合，最大 3.03e−14 mm）。后置光阑下这些组合及锥角仍可差 5.09e−8 mm；首面锥角的直接发射可差 0.06469 mm。非同轴、倒向经纬角、实像高带渐晕及远心开启瞄准仍待测。
- **无焦像空间**：六种角度单位下的单色像面扇图、平面 OPD、点列半径及 FFT 角频率标定已用 sequential 对账。4° 场 FFT MTF 幅值在 32、64、128、256 采样仍分别差 0.316、0.243、0.112、0.147；多色 OPDC 和 OPD 扇图、实际准直出射的双胶合望远镜已核对；四个 RMS 光斑半径操作数在单色与多色下使用系统角度单位。衍射能量、艾里圈与 FFT 幅值待核对。
