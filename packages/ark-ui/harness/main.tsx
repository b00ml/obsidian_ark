/**
 * Static visual harness for the ark-ui primitives (see the Spec 3a ticket 06 and DESIGN.md §6).
 *
 * One page mounts every shared primitive in its real production container context (`.ark-history`
 * / `.ark-memory` / `.ark-chat-view`, which supply the button-reset cascade the plugin stylesheet
 * assumes), with one-click toggles for the host-like root's light/dark mode, the four theme
 * presets, the accent override and the wide/narrow preview width. The stylesheet is concatenated
 * by `build.mjs` in the same cascade order the deployed plugin sees — nothing here restyles a
 * primitive; every ark-class rule comes from the production stylesheets.
 *
 * Build + open: `npm run harness` in `packages/ark-ui`, then open `harness/static/index.html`
 * (offline, file:// or any static server, zero network).
 */

import {
  ACCENT_PALETTE,
  ActionConfirmBox,
  AnnotationsPanel,
  EmptyState,
  FilterBar,
  InlineRewriteDialog,
  SplitDiffView,
  StatusBadge,
  THEME_PRESETS,
  applyTheme,
  render,
  type ActionConfirmAction,
  type ActionConfirmState,
  type AnnotationView,
  type ArkThemePreset,
  type InlineRewriteAsk,
} from '../src/index';
import { useEffect, useRef, useState } from 'preact/hooks';

/* ------------------------------------------------------------------ fixtures -- */

/** CJK + Latin mixed single-file unified diff: a two-character CJK edit must highlight only the
 * changed characters, never the whole paragraph. */
const CJK_LATIN_DIFF = [
  'diff --git a/阅读笔记/深度工作.md b/阅读笔记/深度工作.md',
  '--- a/阅读笔记/深度工作.md',
  '+++ b/阅读笔记/深度工作.md',
  '@@ -1,6 +1,8 @@',
  ' 深度工作的敌人不是外部的干扰，而是内部的随意。',
  '-每天早上我会先查看邮件，然后再决定今天要做什么，这样的安排看似灵活，实则让注意力被切割得支离破碎。',
  '+每天早上我会先写下今天最重要的三件事，再开始工作；邮件统一放到午后集中处理。',
  ' 这种节奏坚持了两周之后，我明显感觉到下午的疲惫感减轻了。',
  '-专注是一种可以训练的技能，而不是天赋。',
  '+专注是一种可以刻意训练的技能，而不是天生固定的天赋。',
  '-The point is not to heroically will yourself into focus, but to design an environment where focus is the default.',
  '+The point is not to heroically will yourself into focus; design the environment so focus is the default.',
  '+The environment carries most of the work; motivation only gets you through the first few minutes.',
].join('\n');

/** Multi-file structured input: one modified, one added, one deleted file. */
const MULTI_FILES = [
  {
    path: '项目/周报.md',
    before: '# 周报\n\n- 完成历史页对比视图\n- 修复流式渲染的竞态问题\n- 下周：开始批注数据模型设计\n',
    after: '# 周报\n\n- 完成历史页对比视图\n- 修复流式渲染的竞态问题\n- 补充前后端契约快照测试\n- 下周：开始批注数据模型设计\n',
  },
  {
    path: '项目/契约记录.md',
    after: '# 契约记录\n\nark.failover 已纳入前端联合类型。\n',
  },
  {
    path: '草稿/废弃方案.md',
    before: '旧的对比方案，纯文本 pre 渲染。\n已废弃，留档。\n',
  },
];

const PENDING_WRITE: ActionConfirmAction = {
  action_id: 'act-write-001',
  tool: 'write_note',
  summary: '将「深度工作」的读书笔记写入 vault：笔记/深度工作.md（覆盖现有 12 段内容）',
  arguments: {
    path: '笔记/深度工作.md',
    mode: 'overwrite',
    content: '# 深度工作\n\n深度工作的敌人不是外部的干扰，而是内部的随意。每天早上我会先写下今天最重要的三件事……',
  },
};

const PENDING_COMPLEX: ActionConfirmAction = {
  action_id: 'act-complex-002',
  tool: 'search_replace',
  summary: '对 3 个文件执行批量替换（共 4 处，含跨行匹配）',
  arguments: {
    edits: [
      { file: '笔记/深度工作.md', before: '看似灵活', after: '看似自由', multiline: false },
      { file: '笔记/深度工作.md', before: '注意力被切割', after: '注意力被切碎', multiline: false },
      {
        file: '项目/周报.md',
        before: '完成历史页\n对比视图',
        after: '完成历史页的\n对比视图',
        multiline: true,
      },
    ],
    options: { caseSensitive: false, backup: true, encoding: 'utf-8' },
  },
};

/** A broken frame: arguments arrive as plain junk text, no summary at all. */
const PENDING_MALFORMED: ActionConfirmAction = {
  action_id: 'act-malformed-003',
  tool: 'web_fetch',
  arguments: 'url=https://example.com/paper &timeout=30s <<<legacy frame>>>',
};

const DECIDED_APPROVED: ActionConfirmAction = {
  action_id: 'act-approved-004',
  tool: 'write_note',
  state: 'approved',
  summary: '将「深度工作」的读书笔记写入 vault：笔记/深度工作.md',
  arguments: { path: '笔记/深度工作.md', mode: 'append' },
};

const DECIDED_REJECTED: ActionConfirmAction = {
  action_id: 'act-rejected-005',
  tool: 'delete_note',
  state: 'rejected',
  summary: '删除草稿：草稿/废弃方案.md',
  arguments: { path: '草稿/废弃方案.md' },
};

const FILTER_SEGMENTS = [
  { value: 'all', label: '全部', count: 12 },
  { value: 'confirmed', label: '已确认', count: 8 },
  { value: 'pending', label: '待复核', count: 3 },
  { value: 'failed', label: '失败', count: 1 },
];

/**
 * AnnotationsPanel fixtures: the five intents, a resolved row, a drifted row (passage gone, range
 * fallen back to its section) and an Agent note — every shape a real `批注` tab renders.
 */
const ANNOTATIONS: AnnotationView[] = [
  {
    id: 'a-20261130-aaa111',
    note_path: '阅读笔记/深度工作.md',
    scope: 'selection',
    tag: 'delete',
    status: 'open',
    anchor: {
      exact: '每天早上我会先查看邮件，然后再决定今天要做什么，这样的安排看似灵活，实则让注意力被切割得支离破碎。',
      prefix: '深度工作的敌人不是外部的干扰，而是内部的随意。',
      suffix: '这种节奏坚持了两周之后，我明显感觉到下午的疲惫感减轻了。',
      heading: '第一节 · 注意力',
      line_hint: [3, 3],
      base_hash: 'a1b2c3',
    },
    comment: '这段和下一段的「先写下三件事」重复了，删掉。',
    created_at: '2026-11-30T09:10:00+08:00',
    updated_at: '2026-11-30T09:10:00+08:00',
    line_range: [3, 3],
    drifted: false,
  },
  {
    id: 'a-20261130-bbb222',
    note_path: '阅读笔记/深度工作.md',
    scope: 'selection',
    tag: 'rewrite',
    status: 'open',
    anchor: {
      exact: '专注是一种可以训练的技能，而不是天赋。',
      prefix: '',
      suffix: '',
      heading: '第二节 · 训练',
      line_hint: [9, 9],
      base_hash: 'a1b2c3',
    },
    comment: '「技能」和「天赋」对举读起来太像教科书，换一个更日常的说法。',
    created_at: '2026-11-30T09:12:00+08:00',
    updated_at: '2026-11-30T09:12:00+08:00',
    line_range: [9, 9],
    drifted: false,
  },
  {
    id: 'a-20261130-ccc333',
    note_path: '阅读笔记/深度工作.md',
    scope: 'selection',
    tag: 'verify',
    status: 'open',
    anchor: {
      exact: '这个方法来自 2019 年的一项研究。',
      prefix: '',
      suffix: '',
      heading: '第二节 · 训练',
      line_hint: [12, 12],
      base_hash: 'a1b2c3',
    },
    comment: '查一下到底是哪一年、哪篇论文，别留下一个空引用。',
    created_at: '2026-11-30T09:14:00+08:00',
    updated_at: '2026-11-30T09:14:00+08:00',
    line_range: [12, 12],
    drifted: false,
    agent_note: '查证后未找到对应论文，先保持待确认，等你补充来源。',
  },
  {
    id: 'a-20261130-ddd444',
    note_path: '阅读笔记/深度工作.md',
    scope: 'selection',
    tag: 'expand',
    status: 'open',
    anchor: {
      exact: '这一段本来要举的例子已经被我删了。',
      prefix: '',
      suffix: '',
      heading: '第三节 · 环境',
      line_hint: [17, 17],
      base_hash: 'a1b2c3',
    },
    comment: '这里补一个自己工作里的具体例子，否则太抽象。',
    created_at: '2026-11-30T09:16:00+08:00',
    updated_at: '2026-11-30T09:16:00+08:00',
    line_range: [15, 15],
    drifted: true,
  },
  {
    id: 'a-20261130-eee555',
    note_path: '阅读笔记/深度工作.md',
    scope: 'page',
    tag: 'idea',
    status: 'open',
    anchor: null,
    comment: '整篇的节奏都是「先讲道理再讲做法」，读下来有点说教；考虑把做法提前。',
    created_at: '2026-11-30T09:18:00+08:00',
    updated_at: '2026-11-30T09:18:00+08:00',
    line_range: null,
    drifted: false,
  },
  {
    id: 'a-20261130-fff666',
    note_path: '阅读笔记/深度工作.md',
    scope: 'selection',
    tag: 'rewrite',
    status: 'resolved',
    anchor: {
      exact: 'The point is not to heroically will yourself into focus.',
      prefix: '',
      suffix: '',
      heading: '第四节 · 引文',
      line_hint: [21, 21],
      base_hash: 'a1b2c3',
    },
    comment: '这句英文引文太长，压成一句中文转述。',
    created_at: '2026-11-30T09:20:00+08:00',
    updated_at: '2026-11-30T10:00:00+08:00',
    resolved_at: '2026-11-30T10:00:00+08:00',
    line_range: [21, 21],
    drifted: false,
  },
];

/** The passage the 快捷润色 demo rewrites, and the suggestion a fake model hands back. */
const INLINE_SELECTION =
  '深度工作的敌人不是外部的干扰，而是内部的随意。每天早上我会先查看邮件，然后再决定今天要做什么。';
const INLINE_SUGGESTION = '深度工作的敌人是内部随意，而非外部干扰。每天早上先写下今天最重要的三件事，再开始工作。';

/** A local fake model call: the harness must never touch a server (DESIGN.md §6 is offline). */
async function fakeInlineRequest(ask: InlineRewriteAsk): Promise<{ rewritten: string; model: string }> {
  await new Promise((resolve) => setTimeout(resolve, 120));
  if (ask.signal.aborted) throw new DOMException('aborted', 'AbortError');
  return { rewritten: INLINE_SUGGESTION, model: 'openai/fake-fast' };
}

/** The 微伴写 dialog over a local fake model: applying reports what the host would do. */
function InlineRewriteDemo() {
  const [applied, setApplied] = useState('（尚未应用）');
  return (
    <div>
      <InlineRewriteDialog
        text={INLINE_SELECTION}
        request={fakeInlineRequest}
        onReplace={() => setApplied('已替换原文（宿主调编辑器 replaceRange，走原生撤销栈）')}
        onInsertBelow={() => setApplied('已在下方插入（原文保留，空行分隔，便于对照）')}
        onCancel={() => setApplied('已取消：在途请求已中止，未改动任何文字')}
      />
      <div class="ark-inline-rewrite-state">{applied}</div>
    </div>
  );
}

/* ------------------------------------------------------------------- demos -- */

/** ActionConfirmBox with a working decision flow: clicking updates the card like the host does. */
function ConfirmDemo({ initial }: { initial: ActionConfirmAction }) {
  const [action, setAction] = useState<ActionConfirmAction>(initial);
  return (
    <ActionConfirmBox
      action={action}
      onApprove={(id) => setAction((current) => ({ ...current, action_id: id, state: 'approved' as ActionConfirmState }))}
      onReject={(id) => setAction((current) => ({ ...current, action_id: id, state: 'rejected' as ActionConfirmState }))}
    />
  );
}

/** FilterBar with working segments + search state. */
function FilterDemo() {
  const [segment, setSegment] = useState('all');
  const [text, setText] = useState('');
  return (
    <FilterBar
      label="按状态筛选"
      segments={FILTER_SEGMENTS}
      activeSegment={segment}
      onSegmentChange={setSegment}
      searchText={text}
      onSearchChange={setText}
      searchPlaceholder="搜索快照路径…"
      actions={
        <button type="button" class="ark-btn" onClick={() => { setSegment('all'); setText(''); }}>
          清除
        </button>
      }
    />
  );
}

/**
 * AnnotationsPanel with the whole management surface live: both filter dimensions, the row
 * editor, the prune confirmation and the undo stack. The host callbacks here are local promises,
 * so the harness never touches a server — what it proves is the rendering and the click flow.
 */
function AnnotationsPanelDemo() {
  const [rows, setRows] = useState<AnnotationView[]>(ANNOTATIONS);
  const [scope, setScope] = useState<'page' | 'all'>('page');
  const [status, setStatus] = useState<'open' | 'resolved' | 'all'>('all');
  const [said, setSaid] = useState('（尚未操作）');
  const visible = rows.filter((row) => status === 'all' || row.status === status);
  const openCounts = { '阅读笔记/深度工作.md': rows.filter((r) => r.status === 'open').length };

  return (
    <div>
      <AnnotationsPanel
        annotations={visible}
        scope={scope}
        activeNotePath="阅读笔记/深度工作.md"
        statusFilter={status}
        openCounts={openCounts}
        resolvedCount={rows.filter((r) => r.status === 'resolved').length}
        onAddPage={() => {
          setSaid('+ 整页：宿主会弹出输入框，这里不真的写盘');
        }}
        onScopeChange={setScope}
        onStatusFilterChange={setStatus}
        onLocate={() => setSaid('定位：滚动编辑器到原文')}
        onToggleStatus={(row) =>
          setRows((current) =>
            current.map((entry) =>
              entry.id === row.id
                ? { ...entry, status: entry.status === 'open' ? 'resolved' : 'open' }
                : entry,
            ),
          )
        }
        onEdit={(row, edit) =>
          setRows((current) =>
            current.map((entry) =>
              entry.id === row.id ? { ...entry, comment: edit.comment, tag: edit.tag } : entry,
            ),
          )
        }
        onDelete={(row) => {
          setRows((current) => current.filter((entry) => entry.id !== row.id));
          setSaid(`删除了「${row.comment.slice(0, 8)}…」，可按 ↩ 撤销`);
        }}
        onCopy={() => setSaid('复制：把导出接口的 Markdown 写进剪贴板')}
        onClearResolved={() => {
          setRows((current) => current.filter((entry) => entry.status !== 'resolved'));
          setSaid('清理已解决：调用清空接口后刷新');
        }}
        onUndo={() => setSaid('撤销：把最近一次操作按原路由回滚')}
        onEmptyAction={() => {
          setSaid('空列表的唯一出口');
        }}
      />
      <div class="ark-inline-rewrite-state">{said}</div>
    </div>
  );
}

const PENCIL_ICON = (
  <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
    <path d="M17 3a2.828 2.828 0 1 1 4 4L7.5 20.5 2 22l1.5-5.5L17 3z" />
  </svg>
);

const TRASH_ICON = (
  <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
    <path d="M3 6h18M8 6V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2m3 0v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6h14z" />
  </svg>
);

/** The host's hover-reveal row pattern (sessions drawer), exercising the production classes:
 * secondary actions are opacity-0 + pointer-events-none until row hover / focus-within. */
function SessionRowsDemo() {
  return (
    <div>
      <div class="ark-session-row ark-session-row-active">
        <button type="button" class="ark-session-main">
          <span class="ark-session-title">深度工作读书笔记</span>
          <span class="ark-session-meta">3 小时前 · 12 条消息</span>
        </button>
        <div class="ark-session-actions">
          <button type="button" class="ark-icon-btn" aria-label="重命名会话">{PENCIL_ICON}</button>
          <button type="button" class="ark-icon-btn ark-icon-btn-danger" aria-label="删除会话">{TRASH_ICON}</button>
        </div>
      </div>
      <div class="ark-session-row">
        <button type="button" class="ark-session-main">
          <span class="ark-session-title">契约快照字段核对</span>
          <span class="ark-session-meta">昨天 · 5 条消息</span>
        </button>
        <div class="ark-session-actions">
          <button type="button" class="ark-icon-btn" aria-label="重命名会话">{PENCIL_ICON}</button>
          <button type="button" class="ark-icon-btn ark-icon-btn-danger" aria-label="删除会话">{TRASH_ICON}</button>
        </div>
      </div>
      <div class="ark-session-row">
        <button type="button" class="ark-session-main">
          <span class="ark-session-title">一条标题特别长的会话，用来核对悬停操作出现时标题不会被挤压换行或截断</span>
          <span class="ark-session-meta">上周 · 41 条消息</span>
        </button>
        <div class="ark-session-actions">
          <button type="button" class="ark-icon-btn" aria-label="重命名会话">{PENCIL_ICON}</button>
          <button type="button" class="ark-icon-btn ark-icon-btn-danger" aria-label="删除会话">{TRASH_ICON}</button>
        </div>
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ shell -- */

type HostMode = 'light' | 'dark';

function App() {
  const [mode, setMode] = useState<HostMode>('light');
  const [preset, setPreset] = useState<ArkThemePreset>('host');
  const [accent, setAccent] = useState<string | null>(null);
  const [wide, setWide] = useState(true);
  const previewRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    document.body.classList.toggle('theme-light', mode === 'light');
    document.body.classList.toggle('theme-dark', mode === 'dark');
  }, [mode]);

  useEffect(() => {
    if (previewRef.current) applyTheme(previewRef.current, { preset, accent });
  }, [preset, accent]);

  return (
    <>
      <header class="harness-bar">
        <span>ark-ui 视觉验收工装</span>
        <label>
          宿主模式{' '}
          <button type="button" aria-pressed={mode === 'dark'} onClick={() => setMode(mode === 'light' ? 'dark' : 'light')}>
            {mode === 'light' ? '浅色' : '深色'}
          </button>
        </label>
        <label>
          主题预设{' '}
          <select value={preset} onChange={(e) => setPreset((e.target as HTMLSelectElement).value as ArkThemePreset)}>
            {THEME_PRESETS.map((name) => (
              <option key={name} value={name}>{name}</option>
            ))}
          </select>
        </label>
        <label>
          强调色{' '}
          <select value={accent ?? ''} onChange={(e) => setAccent((e.target as HTMLSelectElement).value || null)}>
            <option value="">默认（无覆盖）</option>
            {ACCENT_PALETTE.map((swatch) => (
              <option key={swatch.value} value={swatch.value}>{swatch.label} {swatch.value}</option>
            ))}
          </select>
        </label>
        <label>
          预览宽度{' '}
          <button type="button" aria-pressed={!wide} onClick={() => setWide(!wide)}>
            {wide ? '宽栏 900px' : '窄栏 320px'}
          </button>
        </label>
      </header>

      <div class="harness-stage">
        <div ref={previewRef} class={`ark-preview ${wide ? 'ark-preview-wide' : 'ark-preview-narrow'}`}>
          <div class="harness-section-title">SplitDiffView · 中英混排词级 diff（unified diff 输入）</div>
          <div class="ark-history">
            <SplitDiffView diff={CJK_LATIN_DIFF} />
          </div>

          <div class="harness-section-title">SplitDiffView · 多文件快照（结构化输入：修改 / 新增 / 删除）</div>
          <div class="ark-history">
            <SplitDiffView files={MULTI_FILES} />
          </div>

          <div class="harness-section-title">SplitDiffView · 空态 / 加载态 / 报错态</div>
          <div class="ark-history">
            <SplitDiffView diff="" />
            <SplitDiffView loading />
            <SplitDiffView error="快照 diff 拉取失败：服务未响应（演示错误文案）" />
          </div>

          <div class="harness-section-title">ActionConfirmBox · 待确认（对象参数 + 附言输入）</div>
          <div class="ark-chat-view harness-panel-pad">
            <ConfirmDemo initial={PENDING_WRITE} />
          </div>

          <div class="harness-section-title">ActionConfirmBox · 复杂参数与异常残帧（嵌套对象 / 纯文本参数 / 无摘要）</div>
          <div class="ark-chat-view harness-panel-pad">
            <ConfirmDemo initial={PENDING_COMPLEX} />
            <ConfirmDemo initial={PENDING_MALFORMED} />
          </div>

          <div class="harness-section-title">ActionConfirmBox · 已决态（approved / rejected）</div>
          <div class="ark-chat-view harness-panel-pad">
            <ConfirmDemo initial={DECIDED_APPROVED} />
            <ConfirmDemo initial={DECIDED_REJECTED} />
          </div>

          <div class="harness-section-title">FilterBar · 分段筛选 + 搜索 + 右侧动作槽</div>
          <div class="ark-history">
            <FilterDemo />
          </div>

          <div class="harness-section-title">StatusBadge · 五种色调 + EmptyState 恢复出口</div>
          <div class="ark-memory">
            <p>
              <StatusBadge tone="success" label="已确认" />{' '}
              <StatusBadge tone="warning" label="推断中" />{' '}
              <StatusBadge tone="danger" label="失败" />{' '}
              <StatusBadge tone="neutral" label="快照" />{' '}
              <StatusBadge tone="accent" label="最新" />{' '}
              <StatusBadge tone={'未知色调' as never} label="回退中性" />
            </p>
            <EmptyState
              title="没有匹配的快照"
              description="换个关键词，或清除当前筛选后重试。"
              actionLabel="清除筛选"
              onAction={() => {}}
            />
          </div>

          <div class="harness-section-title">InlineRewriteDialog · 快捷润色（三档 + 自定义指令 + 词级对照预览 + 替换原文 / 在下方插入）</div>
          <div class="ark-chat-view harness-panel-pad">
            <InlineRewriteDemo />
          </div>

          <div class="harness-section-title">次要操作 hover 显隐（宿主会话行模式：悬停 / focus-within 出现）</div>
          <div class="ark-chat-view harness-panel-pad">
            <SessionRowsDemo />
          </div>

          <div class="harness-section-title">AnnotationsPanel · 批注列表（五类意图 / 漂移提示 / Agent 备注 / 已解决）</div>
          <div class="ark-annotations-view">
            <AnnotationsPanel
              annotations={ANNOTATIONS}
              scope="page"
              activeNotePath="阅读笔记/深度工作.md"
              onAddPage={() => {}}
              onLocate={() => {}}
              onToggleStatus={() => {}}
              onDelete={() => {}}
              onEmptyAction={() => {}}
            />
          </div>

          <div class="harness-section-title">AnnotationsPanel · 管理面（双维筛选 / 复制 / 清理已解决 / ↩ 撤销 / 行内编辑）</div>
          <div class="ark-annotations-view">
            <AnnotationsPanelDemo />
          </div>

          {/* The state the editor sets: an underline was clicked, so this is the card to read.
              It has to be visibly one of a list, not a card among cards (DESIGN.md §1). */}
          <div class="harness-section-title">AnnotationsPanel · 从编辑器下划线跳来的高亮行</div>
          <div class="ark-annotations-view">
            <AnnotationsPanel
              annotations={ANNOTATIONS}
              scope="page"
              highlightedId="a-20261130-bbb222"
              activeNotePath="阅读笔记/深度工作.md"
              onAddPage={() => {}}
              onLocate={() => {}}
              onToggleStatus={() => {}}
              onDelete={() => {}}
              onEmptyAction={() => {}}
            />
          </div>

          <div class="harness-section-title">AnnotationsPanel · 空态（唯一的空列表形态：一句说明 + 一个出口）</div>
          <div class="ark-annotations-view">
            <AnnotationsPanel
              annotations={[]}
              scope="page"
              activeNotePath="阅读笔记/深度工作.md"
              onAddPage={() => {}}
              onLocate={() => {}}
              onToggleStatus={() => {}}
              onDelete={() => {}}
              onEmptyAction={() => {}}
            />
          </div>
        </div>
      </div>
    </>
  );
}

render(<App />, document.getElementById('app')!);
