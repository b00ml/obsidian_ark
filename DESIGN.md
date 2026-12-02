# DESIGN.md — Ark 前端设计铁律

适用于 `packages/ark-ui/`（共享原语库）、`packages/ark-obsidian/`（Obsidian 插件壳）、`plugins/*/view.js`（内建插件视图）以及未来 `/app` 独立壳的全部界面改动。**规则是数字与禁令，不是品味词**——每一条都可执行、可检查。

## 1. 布局与信息层级（硬禁令）

- **禁止盒子里套盒子**：不允许嵌套卡片（卡片内再放卡片/带边框的面板）。分组靠对齐与留白，不靠再加一层边框。
- **禁止多余分隔线**：分隔线只在两种层级语义都表达不了时才允许出现，同一视区内不许出现两条平行分隔线夹一段内容。
- **禁止废话副标题**：不允许 taglines / subtitles / 解释性标签 / 口号式文案。标题自己说清楚，不加"这里是xxx设置"式的复读。
- 层级 = 字重与明度对比（标题更重更深，正文更轻更淡）+ 留白，不是文字解释界面。

## 2. 视觉、色彩与 4px 栅格

- **4px 栅格，无例外**：全部间距、尺寸、偏移必须是 4 的整数倍（4 / 8 / 12 / 16 / 24 / 32…）。禁止 7px、13px、18px 这类随机数。
- **90:10 配色比**：约 90% 的面积是中性黑白灰，≤10% 用**单一**强调色标记核心动作或关键数据。强调色优先走 `--ark-accent`（主题控制器管理）。
- **状态色只表状态，不做装饰**：绿=成功/已确认、黄=等待/推断、红=错误/危险、蓝=信息链接。装饰性地用红黄蓝绿即违规。
- **禁止渐变**；**禁止复杂阴影**（至多一层低强度投影表示浮起；禁止多层彩色阴影）。
- 圆角用既有 token：`--ark-radius-sm`(4) / `--ark-radius`(8) / `--ark-radius-lg`(12) / `--ark-radius-pill`。不发明新半径。
- **保留既有 `--ark-*` 语义 token**：颜色一律取 `--ark-bg / --ark-bg-sunken / --ark-border / --ark-text / --ark-text-muted / --ark-accent / --ark-ok / --ark-warn / --ark-danger` 等，禁止在组件里写死色值；主题预设与强调色只能通过 `packages/ark-ui/src/tokens.css` + 主题控制器（`data-ark-theme` 属性）生效，`host` 预设必须保持零覆写。

## 3. 交互克制

- **次要操作默认隐藏**：列表行/卡片上的编辑、删除、复制等次要按钮，默认 `opacity: 0`（且 `pointer-events: none`，看不见的按钮不许吃点击），hover / focus-within 意图出现。常驻按钮只留给每屏一两个的主操作。
- 所有可点元素必须是原生 `<button>` / 表单元素，带可见焦点环；键盘可达性不许降级。
- 动效只做出现/展开类微动效（150–250ms），`prefers-reduced-motion` 下全部取消。

## 4. Obsidian 宿主选择器卫生

- Obsidian 的 `app.css` 有 `button:not(.clickable-icon)` 这条更高优先级规则，还会在元素上声明 `--text-color` 与 `box-shadow: var(--input-shadow)`。**因此本插件与插件视图写按钮样式必须用 `button.<ark-class>` 同级选择器重申**，容器级 `.ark-class button` 基线做去底色、静音色与 `box-shadow: none` 重置——这是既有 `styles.css` 末段与 `plugins/gardener/view.js` 的做法，新组件与插件视图必须沿用，不许只写单类选择器（会被宿主盖掉）。
- 设置页是 Obsidian 原生表单，保留原生观感，不套用插件内按钮基线。

## 5. 组件复用铁律（禁止就地手搓）

- **新界面优先复用 `packages/ark-ui/` 原语**（SplitDiffView、ActionConfirmBox、FilterBar、StatusBadge、EmptyState、主题控制器……以 `src/index.ts` 桶导出为准）。
- **缺原语时，先在 `ark-ui` 里把原语补出来（含 Vitest/jsdom 测试与 tokens 接入），再在消费方组装**；禁止在 Obsidian 壳或 `/app` 壳里就地手搓一份等价物。
- `ark-ui` 保持**零 `obsidian` 导入、零 Node 专属运行时 API**，保证双壳共用。

## 6. 渲染验收（最终标准）

- **新增独立页面必须先出原型、再写源码**：凡新建独立视图（如新插件 `view.js` 或新工作台 Tab），在**首个 UI Ticket** 即于 `.scratch/ui-proto/` 产出可交互 HTML 原型，经真实 Chromium 在宽/窄栏与多套主题下渲染并由用户确认布局后，再落地源码与后续功能票；禁止在 jsdom 里堆完多张功能票后再首次上真机验收。
- **浏览器真实渲染结果是唯一视觉验收标准**：改动涉及视觉/布局时，必须在真实 Chromium 里打开页面检查对齐、换行、留白与重叠并截图确认；jsdom/单测绿**不能**替代视觉验收，代码计算值更不能。
- 验收清单：4px 栅格无违例；无嵌套边框；次要控件 hover 才出现；窄栏（Obsidian 侧栏宽度）无溢出、无重叠、无错误换行；浅/深色与各主题预设下都成立。
- **可机器判定的那几项先跑脚本，再人工看图**：`cd packages/ark-ui && npm run harness` 后在浏览器打开 `harness/static/index.html`，再执行 `node packages/ark-ui/harness/measure.mjs --print` 把输出粘进 devtools。它检查水平溢出、焦点环、以及按钮是否被宿主 `--input-height` 覆盖（30px），返回 `{ok, findings, summary}`。这三项结果确定，失败必是真的；**它不判断好看与否**，节奏/色感/光学对齐仍归人工。

## 7. 工具与依赖禁令

- **禁止安装任何外部通用 UI Skill / 皮肤包**（如 "shadcn-style"、Linear-style skill 之类）。它们会诱导绕开 `ark-ui` 组件体系另画一套。审美分歧一律回本文件第 1–4 条裁决。
- 禁止引入 UI 框级新依赖（组件库、图标字体库、CSS 框架）。图标用 Obsidian 自带 lucide（`setIcon`）或 16px 内联 SVG。
