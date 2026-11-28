---
status: accepted
---
# 采用同库双栖双壳、Preact 共享组件层与 CodeMirror 6 独立编辑器

2026-11-28 确认：Ark 保持底层 100% 本地纯 Markdown 知识库与单一 `ark serve` 后端（ADR 0001），上层走「同库双栖」双壳演进——继续维护 Obsidian 插件壳的同时，在 `ark serve` 下建设功能更完整的独立全屏 Web 工作台 `/app`（两个壳共享同一本地目录、靠 `expected_hash` 乐观锁安全共存；面向非极客用户的独立桌面安装包推迟至 `/app` 稳定后再以 Tauri Windows 优先打包）。新增共享前端原语与 `/app` 统一放在 `packages/ark-ui/`，采用极轻量 Preact（约 4KB）与仓库现有 `esbuild` 构建，并由项目自有的 `DESIGN.md`（不引入外部 UI Skill）及 `--ark-*` 语义变量驱动（天然支持浅/深色与克制主题预设）；`/app` 的类 Obsidian Markdown 编辑器选定 CodeMirror 6 + 轻量 Live-Preview，保证源码始终是原始 Markdown、Git Diff 最小，且与 Obsidian 插件的 CM6 行内批注扩展同构。

## Considered Options

- **全量纯原生 DOM 拼接（无框架注入 `ViewContext.ui`）**：在独立 `/app` 需要三栏联动、原位双栏 Diff、划词浮窗与全屏编辑器时，手搓命令式 DOM 维护成本陡增，容易倒逼 `/app` 另起一套前端栈造成双壳分裂。
- **在 T11 同步重写现有 `tasks/view.js` 与 `collect/view.js`**：两个存量插件视图合计超 3200 行且已稳定运行，强行迁框架回归风险高、用户收益为零。
- **使用 ProseMirror / TipTap / Milkdown 富文本编辑器**：编辑态需要 Markdown ↔ 文档树双向序列化，容易改写用户原有缩进、列表与空行，破坏 Ark 的纯净 Markdown 与最小 Git Diff 原则。

## Consequences

- 现有 `plugins/tasks/view.js` 与 `plugins/collect/view.js` 零重写，继续经 `ViewContext` 在 Obsidian 与未来 `/app` 中原样挂载；所有新视图（`SplitDiffView`、批注面板、健康诊断/园丁、`/app` 壳）统一用 `packages/ark-ui/` 编写并在双壳 100% 复用。
- 前端审美与组件一致性由仓库自有 `DESIGN.md`（4px 栅格、90:10 中性色比、禁嵌套卡片、hover 显隐次要操作、真实浏览器渲染验收及「优先复用已有组件」硬约束）保障，不安装外部视觉 Skill 避免诱导模型绕开现有组件重画。
- 独立桌面软件的绝大部分工程投资直接沉淀在 `/app`，同时提前释放手机/平板浏览器经 Tailscale 访问的移动端红利。
