# 仓库导航
- 现状以代码、测试和命令帮助为准：命令查 `uv run saos <命令> --help`，Python 接口查 `uv run saos api`，术语在 `.agents/skills/saos/references/terms.md`。能机械检查的约定写在测试里，不在这里重复：目录 `tests/test_repo_layout.py`，模块分层 `tests/test_layers.py`，注释、docstring 与技能的语言和路由 `tests/test_conventions.py`，命令与接口的文档同步 `tests/test_docs_sync.py`，lint `tests/test_lint.py`
- 一个决定为什么这样定：查提交历史（`git log -S<关键词>`）；2026-11-10 之前的设计文档、决策记录和计划也在历史里（`git show 3c488f0:DESIGN.md`、`docs/adr/`、`docs/plans/`），2026-12 删掉的注释、README 和流程图在 `git show aab7903:<路径>`
- 执行光学设计任务：按 `.agents/skills/saos/SKILL.md` 工作；修改 saos 本身不走这份工作流

# 开发约定
- pytest、基准脚本可以直接跑；启动 OpticStudio 的命令只在用户本轮明确要求时执行
- 测试断言真实行为。光学案例只用 `tests/fixtures/cases/` 的处方，需要变体时在测试里改副本（例如换成模型玻璃）；rtc 面型与模式覆盖用 `tests/rtc/omnibus.py`（没有 OpticStudio 真值）；不取 `work/` 里的任务
- 多个需要用户拍板的决定，用 AskUserQuestion 逐题问，每题带推荐项
- 用户的新决定按优先级落实：代码结构 → lint 或静态检查 → 测试 → 本文件；理由写进提交信息。没做完的事记进 `todo.json`，做完删掉。仓库里只留代码、结构化数据和技能
- 改了行为，同一次改动里改掉描述它的每一处（帮助、docstring、技能、`todo.json`）；文档与代码不符时以代码为准并当场改文档

# 代码表达不了的约束
- 方向：rtc 要能独立承担全部计算，让 saos 不装 OpticStudio 也能用（包括 macOS）。rtc 的行为以真机 OpticStudio 的实测为准，包括它与手册或界面标签不符的地方；对账真值只认 OpticStudio，CODE V 只作交叉核对和优化基准
- 现阶段交付数值只来自 OpticStudio：rtc 算不了或没对上的，报 `BACKEND_UNSUPPORTED` 或标进 `computed_by`，不给近似值
- 只经公开的 ZOS-API 用 OpticStudio，不调用它未公开的内部组件
- saos 是通用框架：代码、命令、技能都不按系统类别做配方，某类系统的经验提炼成与类别无关的规则
- 关卡只设在需求确认、模型确认和交付；不为防 agent 绕过流程加锁，封存哈希只用来发现意外改动。可以拒绝的另一类是注定无效的计算（自主任务的差距门禁）。过程记录缺了不拒绝，在确认页、轮次结论或交付报告里标出来
- 同一段任务脚本在第二个任务里复用时，上收成与系统类别无关的库函数，上收前后同一批镜头的数值逐项一致；测试只测工具，不测 agent 的设计能力
- 加速先测基线，做成通用的算法改进；rtc 内核的回退单项不超过 5%
- 语言：给用户的报告是中英双语 HTML；命令的报错用英文（尚未全部落实，见 `todo.json`）；仓库文档用中文；注释只写代码表达不了的约束（反直觉的算法、OpticStudio 的实测行为、协议），事件经过写进提交信息；访谈记录保留用户原话
- 流程图窗口只做深色主题

# 技能文档（`.agents/skills/saos/`）
- 技能只写判断：什么时候用、怎么选、出了什么结果该怎么办。接口写在环境里，技能只放指向它的指针（写在做决定的那一步，带具体命令和主题）：
  - 命令的参数、格式、结果字段、错误码 → `src/saos/cli_help.py`（大的帮助页按 `TOPICS` 分主题）
  - 脚本 import 的 Python 接口 → docstring（`saos api` 读出）；ctx 方法的英文部分生成 `exec --help`，转调 kit 函数的方法沿用函数的 docstring（`kit.documented_like`）
  - rtc 能算什么的清单从代码常量生成（`cli_help._operands`）；镜头能带什么由 `saos backends` 用探针镜头现场问（`src/saos/capability.py`），新增一类处方选项时在探针表里加一项
- 内容写进它所属的那一份：阶段做法 → `need.md`、`model.md`、`rounds.md`、`delivery.md`；分析任务 → `analyse.md`；停滞与诊断 → `diagnosis.md`；评价函数 → `merit.md`；脚本、循环、rtc 数字与 rtc 副本 → `scripting.md`；后端切换、许可证、长运行 → `session.md`；任务目录里的文件 → `files.md`
- `SKILL.md` 每次整份加载，只放每个阶段都用得到的内容：会话开始、阶段路由表、全局规则、停下询问、收尾
- 阶段文件先写该阶段默认后端的做法，另一个后端只写差别；只对一个后端成立的说法要点名后端
- 新能力写进决定用它的阶段文件，写明什么情况下用；实现进度、候选入口和实验开关留在 `todo.json`，技能只写 agent 现在能调用的
