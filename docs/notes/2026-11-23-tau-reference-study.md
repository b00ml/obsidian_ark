# Tau（editor-master）对 Ark v2 的深度参考调研

> 调研日期：2026-11-23（Asia/Shanghai）  
> 对照对象：`E:\vibe_coding\editor-master` 本地源码快照；Ark：`E:\vibe_coding\ark-v2\main`。  
> 用途：供 Ark 项目开发者学习、评估和拆解改进项；这是调研报告，不是已经批准的架构决策或实施计划。

## 结论摘要

Tau 值得 Ark 学习的核心，不是“功能更多”或“模块更多”，而是它把**产品入口、跨层契约、运行时边界、开发验证与交付操作**逐步落实成可以定位到代码、文档和检查步骤的工程对象。

但两个项目的产品目标不同：

- **Ark** 是围绕 Markdown vault 的个人知识服务与 Agent 基础设施。关键价值是多宿主共享知识、长期记忆和思考断点；MCP 是外部能力边界，写入可追踪和撤销是信任基础。主链路是 `ark serve` → MCP 工具/自带 Agent/扩展 → vault 与 Git。
- **Tau** 是更宽的个人知识管理和效率应用。它的 README 描述写作、白板、数据库、复习、知识地图、AI、插件等场景，仓库还包含桌面、移动、浏览器扩展、网站与协作相关应用。架构主链路是多宿主应用 → 共享业务包/契约 → 平台适配、存储与服务。

因此，“Tau 成熟度更高”应拆成具体维度看：本地目录显示 Tau 有更丰富的产品面和更系统的多端/插件工程文档；Ark 则在“外部 Agent 可直接复用、对 vault 写入可回滚、模型行为能从真实 trace 升格回归”的目标上有自己独特且值得保留的设计。目录快照、README 或代码存在本身不能证明功能当前可用、已发布或通过验收。

**推荐方向：借鉴 Tau 的边界清晰度和交付证据，不复制 Tau 的产品广度与实现规模。** Ark 当前最有价值的改进顺序是：澄清实现/验收状态 → 打磨一条首次成功路径 → 固化 MCP 工具契约和失败语义 → 补足扩展故障与敏感数据边界 → 让部署和评测结果更容易核验。

## 调研范围与证据口径

本轮阅读了两边的项目说明、Ark 设计与验收文档、代表性的服务/配置/安全/扩展/测试代码，以及 Tau 的桌面架构、RPC、插件、AI 与运维材料和代表性实现。报告中的文件链接是仓库内定位线索。

限制：

1. `editor-master` 当前目录不含 `.git`，无法核对它对应的提交、分支、提交历史或上游同步时间。报告只对本地快照负责。
2. 没有启动 Tau 或 Ark，没有运行测试，也没有做安装、发布、真实模型、移动设备或真实协作服务验收。报告不把代码/文档描述提升为运行态结论。
3. 两仓库体量、功能数量、测试数量不是质量的直接度量。本报告以实际接口、边界和验证方式为主，不做无证据的成熟度打分。
4. Tau 的产品与架构说明主要来自本地 `README.md`、`PRODUCT.md` 和 `docs/`；实现例子是佐证，不代表报告逐一审计了所有子系统。

## 一、产品形态：先学“完整用户任务”，不要学“功能清单”

### Tau 可参考之处

Tau 的 [`README.md`](../../../../editor-master/README.md) 按写作、白板、数据库、知识闭环、知识地图、AI、插件等用户可理解的工作组织介绍，而不是先要求读者理解 monorepo。根 [`PRODUCT.md`](../../../../editor-master/PRODUCT.md) 进一步给出使用者、目标、产品气质、避免方向和无障碍原则。这让产品“做什么”和“刻意不做什么”有一处相对稳定的表达。

**可迁移到 Ark 的做法：** README/入门文档先以一个可完成的任务串起产品：

1. 在既有 vault 初始化 Ark；
2. 启动 Core 并连接一个宿主；
3. 问一个库内能回答的问题并核对引用；
4. 问一个库内没有答案的问题并核对拒答；
5. 明确要求写入，再确认文件和 Git 快照；
6. 撤销这次写入并核对结果。

Ark 的 [`README.md`](../../README.md) 与 [`docs/acceptance-claude-code-m1.md`](../acceptance-claude-code-m1.md) 已有相关内容，但 README 同时承担安装、宿主支持、扩展和评测说明。下一步应把“最短成功路径”和“宿主支持状态”做成读者可快速核对的入口，验收详情仍留在验收文档。

### 不应照搬的产品面

Tau 的多平台 GUI、知识图谱、白板、协作等功能对应它自身产品承诺。Ark 的设计文档明确优先验证知识问答、采集与接续思考。把 Tau 的场景目录当成 Ark 待办，会扩张产品边界且推迟核心路径验证。只有当真实用户任务证明 CLI/Obsidian/MCP 组合无法完成目标，才为对应任务增加 UI 或新宿主。

## 二、架构设计：借鉴“契约与适配器分离”，保留 Ark 的轻内核

### Tau 的具体结构

- [`docs/architecture/platform-rpc.md`](../../../../editor-master/docs/architecture/platform-rpc.md) 将业务命令 RPC 与平台能力分开：业务命令走统一命令契约；窗口、文件、shell 等平台能力走平台接口。Electron/Web 可使用不同实现，缺失能力有统一的 `UnsupportedError`，UI 可以用 `supports()` 决定是否展示入口。
- `packages/contracts` 与 `packages/rpc` 把 channel 名称和类型集中，命令注册和调用共享契约；Web Server 逐接口承接契约，而非把 Electron IPC 全量透传。
- [`docs/architecture/desktop/overview.md`](../../../../editor-master/docs/architecture/desktop/overview.md) 描述应用壳、页面协议、加载顺序、缓存和启动故障，而非只有目录树。

### Ark 的当前架构特点

Ark 的 Core 是 MCP Server，见 [`packages/ark-core/src/ark_core/server.py`](../../packages/ark-core/src/ark_core/server.py)。它注册 Core 工具，并合并配置扩展提供的 MCP 工具；自带 Agent 在进程内复用 Core 接口，外部宿主走 MCP。扩展启动与转发集中在 [`packages/ark-core/src/ark_core/extensions.py`](../../packages/ark-core/src/ark_core/extensions.py)。这是比“内部快捷调用 + 外部单独 API”更统一的产品边界，应继续保持。

### 建议

1. **Ark 暂不需要泛化成桌面/移动/Web 平台抽象。** Ark 当前主要入口是 CLI、MCP、Obsidian 和 HTTP 插件；现有边界数量有限。
2. **把 MCP schema 当作跨宿主命令契约。** 工具定义应由服务端实际注册结果作为事实来源，文档/验收对参数名、必填项、只读/写入属性及失败语义进行核对，不再另造一份彼此可能漂移的静态工具清单。
3. **明确外部协议与内部能力的边界。** Core tool、Agent tool、Ark 插件 HTTP/MCP、采集扩展分别由谁注册、谁鉴权、写入作用域如何绑定，维护者能沿一个工具名追完整链路即可。先改善索引和契约说明，不急于引入新的 registry 抽象。
4. **只抽取重复且稳定的边界。** Tau 的 `@tau/rpc` 和平台接口是服务于多个宿主实现的；若 Ark 没有第二个真实消费端，照搬抽象会增加跳转成本。

## 三、接口契约：这是 Tau 对 Ark 最直接、最高收益的参考

Tau 的插件开发文档明确要求，公开能力必须有消费者、执行端、输入校验和失败语义；插件作者 API 与宿主内部实现分开；不把 TS 可见性当安全边界。见 [`docs/guides/plugin-development.md`](../../../../editor-master/docs/guides/plugin-development.md) 和 [`packages/plugins/README.md`](../../../../editor-master/packages/plugins/README.md)。Tau 的 RPC 文档还通过集中命令工厂降低调用方和注册方的拼写/签名漂移。

Ark 的工具是外部 Agent 实际观察并调用的 API。现有优势包括：MCP SDK 提供 schema/调用接口，`server.py` 在统一路径做 operation scope，`security.py` 对 HTTP 请求进行 Bearer 鉴权并配置 Host/Origin 保护，`vault.py` 等模块把路径约束落在执行层。测试夹具 [`packages/ark-core/tests/conftest.py`](../../packages/ark-core/tests/conftest.py) 则通过真实服务进程和 MCP 客户端验证外部行为。

### 建议形成的最小“工具契约卡”

对核心和插件工具逐项记录以下信息（可以先补充现有 `docs/design.md`/`docs/plugins.md`，不必新增代码生成器）：

| 字段 | 维护要求 |
|---|---|
| 工具名、所属包、注册位置 | 能从实现定位到注册代码；说明是否转发自扩展 |
| 输入 schema | 必填/可选、边界、路径相对谁、空值与未知字段行为 |
| 副作用 | 只读、vault 写、模型调用、外部写；一次操作如何归组 |
| 授权/鉴权 | HTTP token、路径 guard、用户确认或宿主审批分别在哪层执行 |
| 输出与错误 | 成功的可观察结果、无数据、冲突、权限拒绝、依赖故障的区分 |
| 撤销/重试 | 是否生成 Git commit；超时或断连后能否安全重试，结果未知时怎么核验 |
| 验证证据 | 对应 MCP 黑盒测试、手动宿主验收，及尚未覆盖的平台/模型条件 |

### 先补的契约测试

- 从 `ark_server.tools()` 枚举对外工具，验证关键工具名和 schema 中必填参数；避免文档/Skill 继续调用已改名或不存在的参数。
- 对读、写、原始素材只读目录、非法路径、Git 工作区状态等分别核对**外部可见结果**，不只测内部 helper。
- 断言输出是否包含足够的路径、提交或状态信息，让宿主可以可靠判断完成，而不是依赖模型猜测。
- 覆盖扩展工具同名冲突、未配置/未知扩展、启动失败和运行中断时的可观察状态。

这类工作与 Ark 已有的 MCP 黑盒测试相容；重点是把覆盖矩阵补齐，而非另造平行 API 或完全镜像实现的测试。

## 四、可扩展性：借鉴生命周期治理，但别把插件能力无限铺开

Tau 插件系统的可参考点不在其 API 数量，而在生命周期、注册回收和权限边界被显式处理：启用时创建实例、停用时回收动态注册、处理迟到任务；插件规范也承认同进程执行并不提供沙箱隔离。参见 `packages/plugins/src/host.ts`、`src/lifecycle.ts` 和 [`docs/guides/plugin-development.md`](../../../../editor-master/docs/guides/plugin-development.md)。这是复杂插件体系下的工程约束，不代表 Ark 应移植其 SDK。

Ark 当前有两种不同扩展形态：

- 外部 MCP 扩展由 Core 子进程启动，通过 stdio 转发；`extensions.py` 的 `KNOWN` 名单限制可启动模块，扩展环境变量按名称前缀筛选，启动等待有超时，冲突工具跳过并记录日志。
- Ark 插件由 `ark-agent` 的插件宿主发现和装配，配置明确启用，插件文档在 [`docs/plugins.md`](../plugins.md)。这与采集型 MCP 子进程不是同一个插件协议，不应在文档里混称。

### 建议

1. **统一描述两类扩展，但不要强行统一实现。** 文档列出运行位置、加载授权、数据边界、失败是否影响 Core、配置变更是否需重启、工具如何暴露。
2. **为现有 Core 扩展做故障矩阵测试。** 启动超时、子进程提前退出、工具冲突、单次调用异常、关闭清理、环境变量隔离；验证“一个扩展坏了不拖垮 Core”是代码真实保证还是只对启动期成立。
3. **扩展错误对宿主保持可诊断、对外避免泄露内部细节。** 目前异常会被日志记录，同时错误文本也回传 MCP 调用方。建议核对异常内容能否包含本机路径、命令行、密钥或上游响应；若存在风险，外部返回稳定错误类别/短说明，详细原因留本机日志。此处是风险审查建议，不代表已确认泄露。
4. **设置扩展白名单的升级退出条件。** `KNOWN` 很简单且有利于控制信任边界；只有明确需要第三方安装/发现时，再设计签名、权限声明和卸载协议。不要把“插件可扩展”当作必须支持任意 Python 代码自动发现。

## 五、AI 能力：学习运行时治理，不拿 UI Agent 架构替代 Ark Agent

Tau 的 [`packages/ai/README.md`](../../../../editor-master/packages/ai/README.md) 将模型、会话、工具、运行时等共享协议放在公共 AI 包，业务工具与 UI 入口留在宿主；`packages/ai/src/tools` 的工具注册快照包含参数 schema 校验、权限审批、会话授权和代次撤销。Agent 工具在运行中被撤销时不会继续按旧注册执行；写工具被中断时可表达“结果未知、不能自动重放”。这些机制适用于桌面/移动共享 AI 工具的场景。

Ark 的运行形态不同：自带 Agent 通过模型循环调用 MCP 工具，Core 的授权/写入操作与 Git 快照围绕 vault；外部 Agent 的模型预算由宿主管理，Ark 自己的模型调用预算由 Ark 配置约束。Ark 已有一项特别值得保留的机制：`docs/eval-loops.md` 描述把真实对话 trace 升格成回归用例，`evals/gate.py` 将手写与升格用例分开运行。

### 可落地改进

- 对 AI 工具按 `read / vault-write / external-side-effect` 明确风险类别，并检查确认责任在 Ark Agent、外部宿主还是定时任务授权方；这应与设计文档的硬约束及实际 MCP 行为一致。
- 对工具调用超时、取消、宿主断连，区分“尚未执行”“确定失败”“已执行但响应丢失/结果未知”。非幂等写操作结果未知时，不自动重放；提供按操作 ID、路径或 commit 核验的恢复路径。
- Trace 默认最小化正文保留，Full 模式明确可能记录提示词、笔记正文、模型返回和工具参数；定期验证删除/保留策略、路径和 Git 忽略规则。不要为了“可观测”把敏感资料永久落盘。
- 继续从真实失败生成 eval cases，但在报告里标明执行模型、配置、用例版本、跳过/失败原因。缺模型配置时的 `SKIP` 是“未验证”，不是“通过”；CI 需要清晰呈现这一差别。

## 六、可维护性与开发规范：学习 Tau 的规则落地，避免规则沉积

Tau 的根 `AGENTS.md` 规定开发入口和边界，具体子系统规则下沉到专题文档；文档地图把架构事实、操作手册、产品要求等分开。其文档同时包含了大量精细实现状态，这能帮助维护者，但也增加了维护负担：如果没有对应代码检查或测试，长篇文档仍可能过时。

Ark 的根 [`AGENTS.md`](../../AGENTS.md) 只有短的路由信息，详细测试、评测、部署和复核规则分别放在 docs 中，结构上更轻。当前对照发现需优先核对的文档漂移：[`docs/design.md`](../design.md) 顶部仍标“设计基线 v0.7”，但同一文件后部已含 v0.8（2026-11-16）修订记录；标题和状态会让新读者误判当前基线。README 也将当前阶段写为“设计”，而仓库中已有服务、Agent、插件和验收代码。这里不代表已无设计未决项，而是建议改成准确的当前阶段表述，例如“实现/验收进度见 X”，并列出未完成项。

### 建议的文档维护规则

- 每项能力状态分成：**代码存在、自动测试通过、目标宿主手工验收、真实部署/用户验证**；不可用单一“支持/完成”概括。
- 设计文档说明当前架构和已确认边界；具体验收事实回到验收记录；未决方案保持明确标记。
- 对长文档中的接口事实使用源码/测试链接；重复的参数表应由唯一权威处维护。
- 规则命令必须能在当前仓库运行。`AGENTS.md` 中指向详细规则的路径应持续核对；本轮看到的部署与复核清单文件当前存在，后续若移动需同步修正入口，避免新会话按失效路径工作。

## 七、测试与质量：Ark 已有好底子，下一步是证据分类和接口覆盖

Ark 的 [`docs/testing.md`](../testing.md) 规定，测试通过临时 Git vault、真实 `ark serve` 子进程和 MCP 客户端从外部观察；文档说明全量测试约 402 个用例、耗时约 25 分钟。**该数字是仓库文档中的自述，本轮没有执行验证。** `conftest.py` 的 fixture 能覆盖真实 HTTP/MCP 交互，这比只测内部函数更贴近宿主实际调用。

Tau 的测试分布在各工作区包，另有启动依赖、数据库边界、文档、插件进程边界等专门检查脚本。可借鉴的是测试要对应关键边界和事故类别，不是“再增加更多测试脚本”。

### 建议的 Ark 质量矩阵

| 层 | 验证内容 | 证据类型 |
|---|---|---|
| 单元/模块 | 路径归一化、schema 校验、预算计算、状态迁移 | 快、确定；不声称覆盖真实宿主 |
| 服务契约 | 启动真实 Core，经 MCP 枚举/调用工具，检查文件和 Git 状态 | 自动回归，覆盖跨层集成 |
| 扩展故障 | 子进程启动、冲突、超时、退出、错误返回 | 自动故障注入 |
| AI 回归 | 升格 case 与真实 trace，报告模型和条件；缺配置标 SKIP | 模型条件下的行为证据 |
| 宿主验收 | 真实 Claude/Codex/dsh/Obsidian 完成提问、拒答、写入、撤销 | 手动验收，不被自动测试冒充 |
| 发布/部署 | 版本、产物摘要、配置与健康状态核对 | 发布证据，不被本地 build 冒充 |

建议优先补“工具契约清单 × MCP 黑盒测试 × 宿主验收矩阵”的关联，确保每个公开能力都能回答：谁在用、如何验证、哪些情况还没验收。

## 八、部署与运维：把“本地服务能跑”推进到“可恢复、可核对”

Tau 的运维指南展示了成熟桌面产品的发布流程：准备依赖、执行构建、核对签名/摘要/版本，上传后再通过真实旧版本设备验证升级。该复杂度对应的是桌面/移动分发，不适合直接移植给 Ark。

Ark 的部署边界是个人机器上持续运行的 Core。已有 [`docs/autostart.md`](../autostart.md)、README 的初始化步骤、配置 Token 和宿主接入说明。相比 Tau 的发行链，Ark 当前更需要把长期运行风险讲清楚：

- 服务进程是否运行、监听地址/端口是什么、怎样确认 MCP 可达；
- Token 缺失/错误、端口占用、扩展启动失败、配置错误分别如何诊断；
- 如何安全升级 Python 包/Ark 代码，升级前 vault 如何备份，回退时什么可恢复；
- Git 快照失败、vault 非 Git 仓库、手工编辑与 Agent 写入冲突时，系统如何报告以及用户如何恢复；
- 开机启动后怎样确认实际启动的是预期版本/配置，而不只是“进程存在”。

**具体建议：**以一个全新临时 vault 写一份从初始化到恢复的运行手册演练，逐条记录命令、预期输出和错误恢复；添加轻量 `ark doctor` 前先检查现有 CLI 能否通过只读诊断命令覆盖相同需求。不要先加后台守护进程、自动更新或复杂安装器。

## 九、优先级建议（建议先讨论再进入任务）

| 优先级 | 改进项 | Ark 目标位置 | 可验收结果 |
|---|---|---|---|
| P0 | 修订项目状态和文档基线 | `README.md`、`docs/design.md`、现有 acceptance 文档 | 新维护者能区分设计、实现、自动验证、宿主验收；基线版本与修订记录一致 |
| P0 | 首次成功路径和宿主支持矩阵 | `README.md`、`docs/acceptance-*.md` | 从干净 vault 按说明完成连接、问答/拒答、写入/撤销；未验收宿主明确标未验收 |
| P1 | MCP 工具契约与覆盖关联 | `docs/design.md`、`docs/plugins.md`、`packages/ark-core/tests/` | 每个公开工具有 schema/副作用/错误/验证证据；自动测试能发现工具或必填参数漂移 |
| P1 | 扩展故障矩阵与错误信息边界 | `packages/ark-core/src/ark_core/extensions.py`、对应测试、`docs/plugins.md` | 启动失败/冲突/子进程退出/调用异常各有确定外部行为，Core 基础工具仍可用；外部错误不泄露不必要本机信息 |
| P1 | Trace 隐私与恢复语义校核 | `packages/ark-agent/src/ark_agent/trace.py`、Core trace 配置、`docs/eval-loops.md` | Full trace 的敏感范围、保留/删除、SKIP 口径和结果未知写操作恢复方式有测试或明确步骤 |
| P2 | 部署与升级演练 | `docs/autostart.md`、README、CLI 相关模块 | 新建 vault 可完成首次启动、确认版本与健康、备份/升级/故障恢复，步骤可重复 |
| P2 | 仅在多个真实消费者出现时抽取平台/插件公共抽象 | Core/Agent/扩展组合边界 | 通过第二消费者和测试证明抽象减少重复或解耦，不以目录数量作为完成指标 |

这张表是调研提出的候选项，不是承诺每项都做。每项开始前应确认实际用户问题、最小改变和验证成本；P2 抽象项尤其应等待真实需求。

## 十、明确不建议 Ark 现在做的事

1. **不为了“像成熟应用”而先做桌面 GUI/移动端。** Ark 的价值链不要求复制 Tau 的应用形态。
2. **不照搬 Tau 的大型插件 API。** Ark 的轻内核和 MCP 可组合性是核心资产；无消费者的扩展能力是维护负担。
3. **不照搬 Tau 的 RPC/Web 兼容层。** Ark 当前已有 MCP 标准边界，不需要再叠一层同职责协议。
4. **不把同进程插件的类型封装误认为安全隔离。** Tau 文档明确区分 API 边界与进程安全；Ark 的扩展/插件也必须按实际进程和写入权限描述。
5. **不以文档长度、包数量、自动化脚本数量或总测试数衡量成熟度。** 对 Ark，最关键的是能否正确回答、明确拒答、受控写入、可追踪撤销，并能被目标宿主可靠使用。
6. **不让 trace/eval 成为“有数据就算可观测”。** Full trace 可能携带用户笔记与提示内容；存储、访问和保留策略是产品安全的一部分。

## 参考文件索引

### Ark

- [`README.md`](../../README.md)
- [`docs/design.md`](../design.md)
- [`docs/testing.md`](../testing.md)
- [`docs/eval-loops.md`](../eval-loops.md)
- [`docs/plugins.md`](../plugins.md)
- [`docs/autostart.md`](../autostart.md)
- [`docs/acceptance-claude-code-m1.md`](../acceptance-claude-code-m1.md)
- [`packages/ark-core/src/ark_core/server.py`](../../packages/ark-core/src/ark_core/server.py)
- [`packages/ark-core/src/ark_core/extensions.py`](../../packages/ark-core/src/ark_core/extensions.py)
- [`packages/ark-core/src/ark_core/security.py`](../../packages/ark-core/src/ark_core/security.py)
- [`packages/ark-core/tests/conftest.py`](../../packages/ark-core/tests/conftest.py)
- [`packages/ark-agent/src/ark_agent/trace.py`](../../packages/ark-agent/src/ark_agent/trace.py)

### Tau（本地快照）

- [`README.md`](../../../../editor-master/README.md)
- [`PRODUCT.md`](../../../../editor-master/PRODUCT.md)
- [`docs/architecture/platform-rpc.md`](../../../../editor-master/docs/architecture/platform-rpc.md)
- [`docs/architecture/desktop/overview.md`](../../../../editor-master/docs/architecture/desktop/overview.md)
- [`docs/architecture/ai-capabilities.md`](../../../../editor-master/docs/architecture/ai-capabilities.md)
- [`docs/guides/plugin-development.md`](../../../../editor-master/docs/guides/plugin-development.md)
- [`packages/ai/README.md`](../../../../editor-master/packages/ai/README.md)
- [`packages/plugins/README.md`](../../../../editor-master/packages/plugins/README.md)
- `packages/plugins/src/host.ts`、`src/lifecycle.ts`、`packages/ai/src/tools/index.ts`

