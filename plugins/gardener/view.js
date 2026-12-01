// Standalone ES module served only while this trusted Ark plugin is enabled.
// Every color, font, radius and spacing value comes from the Ark shell tokens (--ark-*)
// so the page follows the user's Obsidian theme; no gardener rules live in the shell's
// styles.css (same contract as plugins/tasks/view.js and plugins/collect/view.js).
//
// Ticket 04's page: three ways to name the material (a directory, a tag, a hand-picked
// list) plus an optional target note to merge into, a submit button, the job list with
// status, and the parsed report. The deletion UI (ticket 05) and the plan/topic entries
// (ticket 06) are deliberately absent - see the two seams marked below, which are labelled
// rather than half-built.
//
// DESIGN.md §4 note: Obsidian's `button:not(.clickable-icon)` rule outranks a bare class,
// so every rule that declares height/padding/background/border/color on a button is written
// as `button.ark-gardener-…`. The literal px here are layout measures only (the 1px hairline
// borders, the input's 160px floor, the 200px source-list cap, the 640px/240px container-query
// breakpoints, the 2px focus ring), never a colour, size, radius or spacing - spacing is always a
// --ark-space-* token, since DESIGN.md §2 allows no exception to the 4px grid.

const VIEW_CSS = `
.ark-gardener-view{display:flex;flex-direction:column;gap:var(--ark-space-3);color:var(--ark-text);font-size:var(--ark-text-base)}
/* the view is its own query container: an Obsidian panel is not the window, so the report's
   two-column layout keys off the panel's real width (the collect view's precedent) */
.ark-gardener-view{container-type:inline-size}
.ark-gardener-view :focus-visible{outline:2px solid var(--ark-accent)}
/* author display values beat the UA [hidden] rule, so a hidden panel would render empty */
.ark-gardener-view [hidden]{display:none!important}

/* ------- header ------- */
.ark-gardener-head{display:flex;align-items:center;gap:var(--ark-space-2);flex-wrap:wrap}
.ark-gardener-title{font-size:var(--ark-text-md);font-weight:600;margin:0}
.ark-gardener-head-meta{color:var(--ark-text-faint);font-size:var(--ark-text-xs);margin:0}
.ark-gardener-spacer{flex:1}

/* ------- the material panel: three entries, one at a time ------- */
.ark-gardener-form{display:flex;flex-direction:column;gap:var(--ark-space-3);border:1px solid var(--ark-border);border-radius:var(--ark-radius-lg);background:var(--ark-bg-sunken);padding:var(--ark-space-3)}
.ark-gardener-entries{display:flex;align-items:center;gap:var(--ark-space-1);flex-wrap:wrap}
button.ark-gardener-entry{border:1px solid var(--ark-border);background:transparent;color:var(--ark-text-muted);border-radius:var(--ark-radius-pill);padding:var(--ark-space-1) var(--ark-space-3);font-size:var(--ark-text-sm);font-family:var(--ark-font);cursor:pointer;transition:border-color var(--ark-motion),color var(--ark-motion)}
button.ark-gardener-entry:hover{color:var(--ark-text);border-color:var(--ark-text-faint)}
button.ark-gardener-entry-on{background:color-mix(in srgb,var(--ark-accent) 16%,transparent);border-color:var(--ark-accent);color:var(--ark-accent);font-weight:600}

.ark-gardener-field{display:flex;flex-direction:column;gap:var(--ark-space-1)}
.ark-gardener-row{display:flex;align-items:center;gap:var(--ark-space-2);flex-wrap:wrap}
.ark-gardener-label{color:var(--ark-text-muted);font-size:var(--ark-text-sm)}
/* layout exemption: a text field needs a floor wide enough to read a vault path in */
.ark-gardener-input{flex:1;min-width:160px;background:var(--ark-bg);color:var(--ark-text);border:1px solid var(--ark-border);border-radius:var(--ark-radius);padding:var(--ark-space-1) var(--ark-space-2);font:inherit;font-size:var(--ark-text-sm)}
.ark-gardener-input:focus{outline:none;border-color:var(--ark-accent);box-shadow:0 0 0 2px color-mix(in srgb,var(--ark-accent) 22%,transparent)}
.ark-gardener-input::placeholder{color:var(--ark-text-faint)}
.ark-gardener-hint{margin:0;color:var(--ark-text-faint);font-size:var(--ark-text-xs)}
.ark-gardener-hint code{font-family:var(--ark-font-mono);color:var(--ark-text-muted)}

/* the hand-picked list / a cluster's candidate list: one row per note, checkbox + path.
   No border and no fill: DESIGN.md §1, 禁止盒子里套盒子. The material form around this list is
   already the region's one card, and the plan section groups by whitespace (§147). Padding stays
   because the scroll region needs its rows off the scrollbar; it is the only thing left to keep. */
.ark-gardener-sources{display:flex;flex-direction:column;gap:var(--ark-space-1);max-height:200px;overflow-y:auto;padding:var(--ark-space-1) 0}
.ark-gardener-source{display:flex;align-items:center;gap:var(--ark-space-2);padding:var(--ark-space-1) 0;min-width:0}
.ark-gardener-source input{flex:none;margin:0;accent-color:var(--ark-accent)}
.ark-gardener-source-path{font-family:var(--ark-font-mono);font-size:var(--ark-text-xs);color:var(--ark-text-muted);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.ark-gardener-source-title{color:var(--ark-text);font-size:var(--ark-text-sm);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
/* DESIGN.md §4: every rule below that declares a property Obsidian's own
   button:not(.clickable-icon) rule also declares must be written on the element-qualified
   selector, or the host wins and the control renders at its 30px, off-grid height.
   check_button_cascade.py does not scan plugins/, so this is by hand. */
button.ark-gardener-source-pick{flex:1;min-width:0;display:flex;align-items:baseline;gap:var(--ark-space-2);border:0;background:none;color:inherit;font:inherit;text-align:left;padding:0;cursor:pointer}
button.ark-gardener-source-pick:hover .ark-gardener-source-title{color:var(--ark-accent)}
.ark-gardener-empty{margin:0;color:var(--ark-text-faint);font-size:var(--ark-text-xs)}

.ark-gardener-actions{display:flex;align-items:center;gap:var(--ark-space-2);flex-wrap:wrap}
button.ark-gardener-btn{border:1px solid var(--ark-border);background:var(--ark-bg);color:var(--ark-text);border-radius:var(--ark-radius);padding:var(--ark-space-1) var(--ark-space-3);font-size:var(--ark-text-base);font-family:var(--ark-font);cursor:pointer;transition:border-color var(--ark-motion),background-color var(--ark-motion),color var(--ark-motion)}
button.ark-gardener-btn:hover{border-color:var(--ark-text-faint)}
button.ark-gardener-btn:disabled{opacity:.6;cursor:default}
button.ark-gardener-btn:disabled:hover{border-color:var(--ark-border)}
button.ark-gardener-run{background:var(--ark-accent);border-color:var(--ark-accent);color:var(--ark-accent-text);font-weight:600;white-space:nowrap}
button.ark-gardener-run:hover{background:color-mix(in srgb,var(--ark-accent) 85%,var(--ark-text))}
button.ark-gardener-ghost{background:transparent;border-color:transparent;color:var(--ark-text-muted)}
button.ark-gardener-ghost:hover{color:var(--ark-text);border-color:var(--ark-border)}

/* feedback lines: the problem is the server's own reason, kept visible */
.ark-gardener-problem{margin:0;color:var(--ark-danger);font-size:var(--ark-text-sm)}
.ark-gardener-problem:empty{display:none}

/* ------- job list ------- */
.ark-gardener-jobs{display:flex;flex-direction:column;gap:var(--ark-space-1)}
.ark-gardener-jobs-head{display:flex;align-items:center;gap:var(--ark-space-2)}
.ark-gardener-subtitle{font-size:var(--ark-text-sm);font-weight:600;margin:0;color:var(--ark-text-muted)}
button.ark-gardener-job{display:flex;align-items:center;gap:var(--ark-space-2);width:100%;border:1px solid transparent;border-radius:var(--ark-radius);background:none;color:inherit;font:inherit;text-align:left;padding:var(--ark-space-1) var(--ark-space-2);cursor:pointer;transition:background-color var(--ark-motion),border-color var(--ark-motion)}
button.ark-gardener-job:hover{background:var(--ark-bg-sunken)}
button.ark-gardener-job-on{background:var(--ark-bg-sunken);border-color:var(--ark-border)}
.ark-gardener-job-main{flex:1;min-width:0;display:flex;flex-direction:column;gap:var(--ark-space-1)}
.ark-gardener-job-title{color:var(--ark-text);font-size:var(--ark-text-sm);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.ark-gardener-job-sub{color:var(--ark-text-faint);font-size:var(--ark-text-xs);font-family:var(--ark-font-mono);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.ark-gardener-status{flex:none;font-size:var(--ark-text-xs);font-weight:600;white-space:nowrap}
.ark-gardener-status-queued,.ark-gardener-status-running{color:var(--ark-warn)}
.ark-gardener-status-succeeded{color:var(--ark-ok)}
.ark-gardener-status-failed,.ark-gardener-status-interrupted{color:var(--ark-danger)}

/* ------- the report ------- */
.ark-gardener-report{display:flex;flex-direction:column;gap:var(--ark-space-3)}
.ark-gardener-report-head{display:flex;align-items:baseline;gap:var(--ark-space-2);flex-wrap:wrap}
.ark-gardener-report-title{font-size:var(--ark-text-sm);font-weight:600;margin:0}
.ark-gardener-report-meta{color:var(--ark-text-faint);font-size:var(--ark-text-xs);margin:0;font-family:var(--ark-font-mono)}
.ark-gardener-group{display:flex;flex-direction:column;gap:var(--ark-space-1)}
.ark-gardener-group-head{color:var(--ark-text-muted);font-size:var(--ark-text-xs);font-weight:600;margin:0}
.ark-gardener-note{display:flex;flex-direction:column;gap:var(--ark-space-1);padding:var(--ark-space-2) 0;min-width:0}
button.ark-gardener-note-path{border:0;background:none;color:var(--ark-accent);font:inherit;font-family:var(--ark-font-mono);font-size:var(--ark-text-sm);text-align:left;padding:0;cursor:pointer;overflow:hidden;text-overflow:ellipsis}
button.ark-gardener-note-path:hover{text-decoration:underline}
.ark-gardener-note-sources{display:flex;flex-wrap:wrap;gap:var(--ark-space-1)}
button.ark-gardener-src{border:1px solid var(--ark-border);background:transparent;color:var(--ark-text-muted);border-radius:var(--ark-radius-pill);padding:0 var(--ark-space-2);font-size:var(--ark-text-xs);font-family:var(--ark-font-mono);cursor:pointer;transition:border-color var(--ark-motion),color var(--ark-motion)}
button.ark-gardener-src:hover{color:var(--ark-accent);border-color:var(--ark-accent)}
.ark-gardener-invalid{margin:0;color:var(--ark-warn);font-size:var(--ark-text-sm)}
.ark-gardener-raw{margin:0;color:var(--ark-text-muted);font-size:var(--ark-text-sm);white-space:pre-wrap;word-break:break-word}
.ark-gardener-failed{margin:0;color:var(--ark-danger);font-size:var(--ark-text-sm);white-space:pre-wrap;word-break:break-word}
.ark-gardener-progress{margin:0;color:var(--ark-text-muted);font-size:var(--ark-text-sm)}

/* ------- ticket 05: the deletion suggestions ------- */
.ark-gardener-invalid-report{display:flex;flex-direction:column;gap:var(--ark-space-2)}
.ark-gardener-deletions{display:flex;flex-direction:column;gap:var(--ark-space-2)}
.ark-gardener-deletion{display:flex;align-items:flex-start;gap:var(--ark-space-2);padding:var(--ark-space-2) 0;min-width:0}
/* the checkbox is a primary decision, never a hover-only secondary action (DESIGN.md §3) */
.ark-gardener-deletion input{flex:none;margin:0;accent-color:var(--ark-accent)}
.ark-gardener-deletion-body{flex:1;min-width:0;display:flex;flex-direction:column;gap:var(--ark-space-1)}
.ark-gardener-deletion-reason{margin:0;color:var(--ark-text-muted);font-size:var(--ark-text-xs)}
/* DESIGN.md §4: these declare border/background/color/padding, so every one is element-qualified
   - the host's button:not(.clickable-icon) rule outranks a bare class. check_button_cascade.py
   does not scan plugins/, so this is by hand. */
button.ark-gardener-absorber{border:1px solid var(--ark-border);background:transparent;color:var(--ark-text-muted);border-radius:var(--ark-radius-pill);padding:0 var(--ark-space-2);font-size:var(--ark-text-xs);font-family:var(--ark-font-mono);cursor:pointer;text-align:left;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;transition:border-color var(--ark-motion),color var(--ark-motion)}
button.ark-gardener-absorber:hover{color:var(--ark-accent);border-color:var(--ark-accent)}
/* The execute button reuses the ordinary button fill on purpose: DESIGN.md §2 keeps red for
   status only, and the invalid-report line and the failure line already spend the warn/danger
   slots on this page. The decision is made deliberate by the checkbox, not by colouring a button. */
.ark-gardener-outcome{flex:none;font-size:var(--ark-text-xs);font-weight:600;color:var(--ark-text-muted);font-family:var(--ark-font-mono)}

@container (min-width:640px){
  .ark-gardener-report-groups{display:grid;grid-template-columns:repeat(auto-fit,minmax(240px,1fr));gap:var(--ark-space-4);align-items:start}
}

/* ------- ticket 07: usage per row, the failure reason, and 重跑 ------- */
/* One row = the job button plus whatever actions it owns; the button keeps its own rule above,
   so the row only gains a flex context (the wrapper is not a card: no border, no background). */
.ark-gardener-job-row{display:flex;align-items:center;gap:var(--ark-space-1)}
.ark-gardener-job-row>button.ark-gardener-job{flex:1;min-width:0}
.ark-gardener-job-reason{color:var(--ark-danger);font-size:var(--ark-text-xs);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
/* DESIGN.md §3 would hide a row-level secondary action until hover. This one stays visible on
   purpose: it is the only recovery affordance a broken row has, and a user who has just been
   told a run failed must be able to see how to retry it. It is styled quiet instead. */
button.ark-gardener-rerun{flex:none;border:1px solid var(--ark-border);background:transparent;color:var(--ark-text-muted);border-radius:var(--ark-radius-pill);padding:0 var(--ark-space-2);font-size:var(--ark-text-xs);font-family:var(--ark-font);cursor:pointer;transition:border-color var(--ark-motion),color var(--ark-motion)}
button.ark-gardener-rerun:hover{color:var(--ark-accent);border-color:var(--ark-accent)}
button.ark-gardener-rerun:disabled{opacity:.6;cursor:default}
button.ark-gardener-rerun:disabled:hover{color:var(--ark-text-muted);border-color:var(--ark-border)}

/* ------- ticket 06: the plan section -------
   No new bordered box: the plan section groups by whitespace and type weight (DESIGN.md §1). A
   cluster's note list reuses .ark-gardener-sources, which is a scroll region with no border and no
   fill - the box lives on the enclosing card, never on the list (see the rule at its definition).
   The add-note row reuses .ark-gardener-input, so nothing here invents a control. */
.ark-gardener-plan{display:flex;flex-direction:column;gap:var(--ark-space-2)}
.ark-gardener-plan-head{display:flex;align-items:baseline;gap:var(--ark-space-2);flex-wrap:wrap}
.ark-gardener-clusters{display:flex;flex-direction:column;gap:var(--ark-space-3)}
.ark-gardener-cluster{display:flex;flex-direction:column;gap:var(--ark-space-1);min-width:0}
.ark-gardener-cluster-name{font-size:var(--ark-text-sm);font-weight:600;margin:0;color:var(--ark-text)}
.ark-gardener-cluster-desc{margin:0;color:var(--ark-text-muted);font-size:var(--ark-text-sm)}
.ark-gardener-cluster-actions{display:flex;align-items:center;gap:var(--ark-space-1);flex-wrap:wrap}

/* DESIGN.md §3: prefers-reduced-motion 下全部取消. Every transition above names its property, so
   this one block cancels the lot; the host's own animations are outside this rule but inside the
   media query, which is why the selector is the view root and everything under it. */
@media (prefers-reduced-motion: reduce){
  .ark-gardener-view,.ark-gardener-view *{transition:none}
}
`;

const JSON_HEADERS = { 'Content-Type': 'application/json' };

// The exact sentence the spec pins for a report that could not be parsed. It is a constant
// rather than an inline string so the invalid branch and any test read the same one text.
const INVALID_SENTENCE = '报告格式无效，删除建议不可执行';

const STATUS_TEXT = {
  queued: '排队中',
  running: '运行中',
  succeeded: '已完成',
  failed: '失败',
  interrupted: '已中断',
};

// The three entries, in the ticket's order. `plan`/topic entries are ticket 06's and are
// intentionally absent: a half-built entry would be worse than a missing one.
const ENTRIES = [
  { key: 'folder', label: '目录' },
  { key: 'tag', label: '标签' },
  { key: 'paths', label: '手动多选' },
];

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function btn(className, text) {
  const node = el('button', className, text);
  node.type = 'button';
  return node;
}

/** One job's material as a readable line: the folder, the tag, or how many notes were picked. */
function materialLine(job) {
  if (job.entry === 'folder') return `目录 ${job.material || '—'}`;
  if (job.entry === 'tag') return `标签 ${job.material || '—'}`;
  if (job.entry === 'paths') return `手动多选 ${job.source_count} 篇`;
  if (job.kind === 'plan') return job.scope === 'topic' ? '主题规划' : '全库规划';
  return '整理';
}

/** The subject line: what to sort, or which note it was merged into. */
function jobSubject(job) {
  if (job.target) return `并入 ${job.target}`;
  const created = job.report && Array.isArray(job.report.created) ? job.report.created : [];
  if (created.length === 1) return created[0].path;
  if (created.length > 1) return `${created.length} 篇成熟笔记`;
  return materialLine(job);
}

/* --------------------------------------------------- ticket 07: usage and 重跑 -- */

/** One job's model spend, as the record carries it (`{input, output}`). Zero is a real answer. */
function usageLine(job) {
  const usage = job && typeof job.usage === 'object' && job.usage !== null ? job.usage : {};
  const input = Number(usage.input) || 0;
  const output = Number(usage.output) || 0;
  if (!input && !output) return '';
  return `${input} 入 / ${output} 出`;
}

/** Why a row cannot be rerun, in the user's words: the route's three 400 reasons, mapped. */
function rerunProblem(error) {
  const text = error instanceof Error ? error.message : String(error);
  if (text.includes('already succeeded')) return '重跑失败：这个作业已经成功，没有可重跑的';
  if (text.includes('still running') || text.includes('still queued')) {
    return '重跑失败：作业还没结束，等它结束（或被中断）再试';
  }
  if (text.includes('unknown job')) return '重跑失败：找不到这个作业';
  return `重跑失败：${text}`;
}

/** Only a run whose work never landed may be repeated: `succeeded` is already a snapshot. */
function canRerun(job) {
  return job.status === 'failed' || job.status === 'interrupted';
}

export function setup(ctx) {
  // What a routed notification asked this page to open (`ark://plugin/gardener/workbench?job=<id>`,
  // routed by the shell). It lives on the view rather than in the mount closure because the shell
  // may reveal before or after the mount: before, `load()` consumes it; after, `onReveal` does.
  let revealTarget = null;

  const view = {
    id: 'workbench', label: '知识园丁', icon: 'sprout',

    reveal(target) {
      if (!target || typeof target.job !== 'string' || !target.job) return;
      revealTarget = target.job;
      if (view.onReveal) view.onReveal(target.job);
    },

    /** Set by `mount` while mounted, cleared on unmount; null when nothing is on screen. */
    onReveal: null,

    mount(container) {
      const style = el('style');
      style.textContent = VIEW_CSS;
      container.classList.add('ark-gardener-view');

      let disposed = false;
      let jobs = [];
      let folder = '整理/';
      let entry = 'folder';
      let picked = null;          // the selected job id whose report (or plan) is open
      let candidates = [];        // the hand-picked list's rows, from the notes endpoint
      let pollTimer = null;
      const chosen = new Set();   // paths ticked in the manual multi-select
      // Ticket 06's cluster edits, keyed by `<plan job id>:<cluster index>`: the paths the user
      // unticked and the paths they added. Kept here rather than in the DOM so a poll re-render
      // cannot silently undo an edit - the plan record is immutable, the user's decision is not.
      const clusterDrops = new Map();   // key -> Set of dropped paths
      const clusterAdds = new Map();    // key -> array of added paths
      const discarded = new Set();      // keys the user threw away
      // Ticket 05's deletion ticks, keyed by `<job id>` -> Set of ticked paths. Kept here for the
      // same reason as the cluster edits above, and more urgently: 删除始终是我的决定 (story 34),
      // so a poll repaint that silently cleared a tick would put a real deletion one click away
      // from a decision the user had already made. `executed` jobs drop their key (the rows become
      // facts, and the outcome text replaces the checkboxes).
      const tickedDeletions = new Map();
      // A half-typed path in a cluster's "补充一篇笔记的路径" field. The field is rebuilt by every
      // `renderPlan()`, so its value would otherwise be lost when a poll lands mid-typing.
      const clusterDrafts = new Map();  // key -> the text the user has typed but not submitted

      /* --------------------------------------------------------------- header -- */
      const head = el('div', 'ark-gardener-head');
      const heading = el('h2', 'ark-gardener-title', '知识园丁');
      const folderNote = el('p', 'ark-gardener-head-meta ark-gardener-folder');
      const spacer = el('span', 'ark-gardener-spacer');
      const refresh = btn('ark-gardener-btn ark-gardener-ghost', '⟳');
      refresh.title = '刷新作业列表';
      head.append(heading, folderNote, spacer, refresh);

      /* ----------------------------------------------------------- the form -- */
      const form = el('div', 'ark-gardener-form');
      const entries = el('div', 'ark-gardener-entries');
      const entryButtons = {};
      for (const item of ENTRIES) {
        const button = btn('ark-gardener-entry', item.label);
        button.dataset.entry = item.key;
        button.onclick = () => { entry = item.key; renderEntryPanels(); };
        entryButtons[item.key] = button;
        entries.append(button);
      }

      // directory panel
      const folderPanel = el('div', 'ark-gardener-field');
      const folderRow = el('div', 'ark-gardener-row');
      const folderLabel = el('label', 'ark-gardener-label', '整理哪个目录');
      const folderInput = el('input', 'ark-gardener-input');
      folderInput.type = 'text';
      folderInput.placeholder = '笔记';
      folderLabel.htmlFor = 'ark-gardener-folder';
      folderInput.id = 'ark-gardener-folder';
      folderRow.append(folderLabel, folderInput);
      folderPanel.append(folderRow, el('p', 'ark-gardener-hint',
        '子目录一并纳入；留空即全库。只读来源，整理结果写进成熟笔记文件夹。'));

      // tag panel
      const tagPanel = el('div', 'ark-gardener-field');
      const tagRow = el('div', 'ark-gardener-row');
      const tagLabel = el('label', 'ark-gardener-label', '整理哪个标签');
      const tagInput = el('input', 'ark-gardener-input');
      tagInput.type = 'text';
      tagInput.placeholder = '结论';
      tagLabel.htmlFor = 'ark-gardener-tag';
      tagInput.id = 'ark-gardener-tag';
      tagRow.append(tagLabel, tagInput);
      tagPanel.append(tagRow, el('p', 'ark-gardener-hint',
        '按笔记的标签匹配；正文里的 #标签 同样算。'));

      // manual multi-select panel
      const pathsPanel = el('div', 'ark-gardener-field');
      const pathsRow = el('div', 'ark-gardener-row');
      const pathsLabel = el('label', 'ark-gardener-label', '多选要整理的笔记');
      const pathsLoad = btn('ark-gardener-btn ark-gardener-ghost ark-gardener-load', '载入笔记列表');
      const pathsCount = el('span', 'ark-gardener-hint');
      pathsRow.append(pathsLabel, pathsLoad, pathsCount);
      const pathsBox = el('div', 'ark-gardener-sources');
      pathsPanel.append(pathsRow, pathsBox, el('p', 'ark-gardener-hint',
        '点「载入笔记列表」列出库内笔记，勾选要整理的几篇。'));

      // the target note and the submit row
      const targetField = el('div', 'ark-gardener-field');
      const targetRow = el('div', 'ark-gardener-row');
      const targetLabel = el('label', 'ark-gardener-label', '并入已有笔记（可选）');
      const targetInput = el('input', 'ark-gardener-input');
      targetInput.type = 'text';
      targetInput.placeholder = '整理/某篇成熟笔记.md';
      targetLabel.htmlFor = 'ark-gardener-target';
      targetInput.id = 'ark-gardener-target';
      targetRow.append(targetLabel, targetInput);
      targetField.append(targetRow, el('p', 'ark-gardener-hint',
        '填了就并入这篇笔记（用 patch 带内容哈希），不新建文件。'));

      const actions = el('div', 'ark-gardener-actions');
      // The base class carries the box (padding/radius/font); `ark-gardener-run` only adds the
      // accent fill. Without it the page's primary action renders at the host's 30px, off-grid
      // height - `check_button_cascade.py` does not scan plugins/, so this is by hand (DESIGN.md §4).
      const run = btn('ark-gardener-btn ark-gardener-run', '开始整理');
      const problem = el('p', 'ark-gardener-problem');
      actions.append(run, problem);

      // Ticket 06's entry: one topic box plus the vault-plan button, in the same form as the three
      // material entries because it is the other way to name what to work on. The seam ticket 04
      // left beside `reportSection` is where this lands.
      const planField = el('div', 'ark-gardener-field');
      const planRow = el('div', 'ark-gardener-row');
      const planLabel = el('label', 'ark-gardener-label', '主题 / 任务 / 问题');
      const planInput = el('input', 'ark-gardener-input');
      planInput.type = 'text';
      planInput.placeholder = '把最近一周采集的内容整合一下';
      planLabel.htmlFor = 'ark-gardener-plan-text';
      planInput.id = 'ark-gardener-plan-text';
      const planRun = btn('ark-gardener-btn ark-gardener-plan-run', '规划');
      const planVault = btn('ark-gardener-btn ark-gardener-plan-vault', '全库规划');
      planRow.append(planLabel, planInput, planRun, planVault);
      planField.append(planRow, el('p', 'ark-gardener-hint',
        '先只读标题、目录、标签与标题大纲，列出主题簇；确认某一簇之后才开始整理。'));

      form.append(entries, folderPanel, tagPanel, pathsPanel, targetField, planField, actions);

      /* -------------------------------------------------------------- jobs -- */
      const jobsSection = el('section', 'ark-gardener-jobs');
      const jobsHead = el('div', 'ark-gardener-jobs-head');
      const jobsTitle = el('h3', 'ark-gardener-subtitle', '整理作业');
      const jobsCount = el('span', 'ark-gardener-hint');
      jobsHead.append(jobsTitle, jobsCount);
      const jobList = el('div', 'ark-gardener-jobs');
      jobsSection.append(jobsHead, jobList);

      /* ------------------------------------------------------------ report -- */
      const reportSection = el('section', 'ark-gardener-report');
      // Ticket 05's deletion renders are appended below as their own functions (renderDeletions,
      // renderInvalidReport); `renderReport` calls them from its two branches and owns no deletion
      // markup itself.

      // Ticket 06's own region, appended after the report and rendered by `renderPlan` alone.
      // Kept as a separate section on purpose: a plan is not a report, and a page that mixed the
      // two would show a cluster list above a synthesise report with nothing saying which is
      // which. This is the one region ticket 06 adds; nothing above it is restructured.
      const planSection = el('section', 'ark-gardener-plan');
      const planHead = el('div', 'ark-gardener-plan-head');
      const planTitle = el('h3', 'ark-gardener-report-title', '主题规划');
      const planMeta = el('p', 'ark-gardener-report-meta');
      planHead.append(planTitle, planMeta);
      const clustersBox = el('div', 'ark-gardener-clusters');
      planSection.append(planHead, clustersBox);

      container.append(style, head, form, jobsSection, reportSection, planSection);

      /* ------------------------------------------------------------ render -- */
      function renderEntryPanels() {
        for (const item of ENTRIES) {
          entryButtons[item.key].classList.toggle('ark-gardener-entry-on', entry === item.key);
          entryButtons[item.key].setAttribute('aria-pressed', String(entry === item.key));
        }
        folderPanel.hidden = entry !== 'folder';
        tagPanel.hidden = entry !== 'tag';
        pathsPanel.hidden = entry !== 'paths';
      }

      function renderCandidates() {
        pathsBox.replaceChildren();
        if (!candidates.length) {
          pathsBox.append(el('p', 'ark-gardener-empty', '还没有载入笔记列表。'));
          pathsCount.textContent = '';
          return;
        }
        pathsCount.textContent = `已选 ${chosen.size} / ${candidates.length}`;
        for (const note of candidates) {
          const row = el('div', 'ark-gardener-source');
          const box = el('input');
          box.type = 'checkbox';
          box.checked = chosen.has(note.path);
          box.onchange = () => {
            if (box.checked) chosen.add(note.path);
            else chosen.delete(note.path);
            pathsCount.textContent = `已选 ${chosen.size} / ${candidates.length}`;
          };
          const pick = btn('ark-gardener-source-pick');
          pick.append(
            el('span', 'ark-gardener-source-title', note.title || note.path),
            el('span', 'ark-gardener-source-path', note.path),
          );
          pick.title = '在 Obsidian 中打开';
          pick.onclick = () => ctx.openNote(note.path);
          row.append(box, pick);
          pathsBox.append(row);
        }
      }

      function renderJobs() {
        jobList.replaceChildren();
        jobsCount.textContent = jobs.length ? `${jobs.length} 个` : '';
        if (!jobs.length) {
          jobList.append(el('p', 'ark-gardener-empty', '还没有整理作业。'));
          return;
        }
        for (const job of jobs) {
          const row = btn('ark-gardener-job');
          if (job.id === picked) row.classList.add('ark-gardener-job-on');
          const main = el('div', 'ark-gardener-job-main');
          const usage = usageLine(job);
          main.append(
            el('span', 'ark-gardener-job-title', jobSubject(job)),
            el('span', 'ark-gardener-job-sub',
              `${materialLine(job)} · ${(job.created_at || '').replace('T', ' ').slice(0, 16)}`
              + (usage ? ` · ${usage}` : '')),
          );
          // `interrupted` and `failed` rows carry their reason in the list, not only in the
          // report: the one sentence that explains a dead run is worth reading without a click.
          if (canRerun(job) && job.error) {
            main.append(el('span', 'ark-gardener-job-reason', job.error));
          }
          const status = el('span', `ark-gardener-status ark-gardener-status-${job.status}`,
            STATUS_TEXT[job.status] || job.status);
          row.append(main, status);
          // Selecting a row repaints all three regions: the report (05/07), the plan (06), and
          // the list itself. A plan row must not leave a stale synthesise report painted above it.
          row.onclick = () => { picked = job.id; renderJobs(); renderReport(); renderPlan(); };
          const wrapper = el('div', 'ark-gardener-job-row');
          wrapper.append(row);
          if (canRerun(job)) wrapper.append(rerunButton(job));
          jobList.append(wrapper);
        }
      }

      /** The 重跑 button of one dead run: submit the same input again, then re-read the list. */
      function rerunButton(job) {
        const button = btn('ark-gardener-rerun', '重跑');
        button.title = '用相同的输入再跑一次';
        button.onclick = async event => {
          event.stopPropagation();  // the row's own click opens the report; this is not that
          button.disabled = true;
          problem.textContent = '';
          try {
            const accepted = await ctx.request(`/jobs/${encodeURIComponent(job.id)}/rerun`, {
              method: 'POST',
              headers: JSON_HEADERS,
            });
            if (disposed) return;
            // The new run opens on its own report: the user asked for it, and watching the
            // new row is the only reason to press the button.
            picked = accepted && typeof accepted.id === 'string' ? accepted.id : picked;
            await load();
          } catch (error) {
            if (!disposed) problem.textContent = rerunProblem(error);
          } finally {
            if (!disposed) button.disabled = false;
          }
        };
        return button;
      }

      function noteRow(path, sources) {
        const wrap = el('div', 'ark-gardener-note');
        const open = btn('ark-gardener-note-path', path);
        open.title = '在 Obsidian 中打开';
        open.onclick = () => ctx.openNote(path);
        const list = el('div', 'ark-gardener-note-sources');
        for (const source of sources) {
          const chip = btn('ark-gardener-src', source);
          chip.title = '在 Obsidian 中打开来源';
          chip.onclick = () => ctx.openNote(source);
          list.append(chip);
        }
        wrap.append(open, list);
        return wrap;
      }

      function renderReport() {
        reportSection.replaceChildren();
        if (!picked) {
          reportSection.append(el('p', 'ark-gardener-empty', '选择一个作业查看整理报告。'));
          return;
        }
        const job = jobs.find(item => item.id === picked);
        if (!job) {
          reportSection.append(el('p', 'ark-gardener-empty', '这个作业已不在列表里。'));
          return;
        }
        if (job.kind === 'plan') {
          // A plan has no report; its clusters are in the plan section below. Saying so here is
          // the honest answer, and it keeps the report pane from reading a plan's raw text as an
          // unusable report.
          reportSection.append(el('p', 'ark-gardener-empty', '这是一个规划作业，主题簇在下方的「主题规划」里。'));
          return;
        }
        const reportHead = el('div', 'ark-gardener-report-head');
        reportHead.append(
          el('h3', 'ark-gardener-report-title', '整理报告'),
          el('p', 'ark-gardener-report-meta',
            `${STATUS_TEXT[job.status] || job.status} · ${materialLine(job)}`
            + (job.target ? ` · 并入 ${job.target}` : '')),
        );
        reportSection.append(reportHead);
        if (job.status === 'queued' || job.status === 'running') {
          reportSection.append(el('p', 'ark-gardener-progress',
            job.status === 'queued'
              ? '作业已排队，轮到时开始整理。'
              : '正在整理，写入会在完成后合成一个可撤销快照。'));
          return;
        }
        if (job.status === 'failed' || job.status === 'interrupted') {
          reportSection.append(el('p', 'ark-gardener-failed', job.error || '作业失败，没有原因记录。'));
          if (job.result_text) reportSection.append(el('p', 'ark-gardener-raw', job.result_text));
          return;
        }
        if (!job.report_is_valid || !job.report) {
          // The one branch that renders an unusable report. It builds its own subtree in
          // `renderInvalidReport` and returns nothing else, which is what makes "no checkbox"
          // structural: there is no shared node the valid branch and this one both append to.
          reportSection.append(renderInvalidReport(job));
          return;
        }
        const groups = el('div', 'ark-gardener-report-groups');
        const created = job.report.created || [];
        const modified = job.report.modified || [];
        if (created.length) {
          const group = el('div', 'ark-gardener-group');
          group.append(el('p', 'ark-gardener-group-head', `新建 ${created.length} 篇`));
          for (const note of created) group.append(noteRow(note.path, note.sources || []));
          groups.append(group);
        }
        if (modified.length) {
          const group = el('div', 'ark-gardener-group');
          group.append(el('p', 'ark-gardener-group-head', `修改 ${modified.length} 篇`));
          for (const note of modified) group.append(noteRow(note.path, note.sources || []));
          groups.append(group);
        }
        reportSection.append(groups);
        if (!created.length && !modified.length) {
          reportSection.append(el('p', 'ark-gardener-empty', '这次整理没有写入任何笔记。'));
        }
        reportSection.append(renderDeletions(job));
      }

      /* ------------------------------------------------- ticket 05: deletions -- */
      // Everything below is ticket 05's, appended in one block so the ticket-04 render above stays
      // untouched (tickets 06 and 07 add their own blocks the same way).

      /** The invalid-report subtree: the pinned sentence plus the model's own answer, and nothing
       *  else. It takes no checkbox and no button, and it is a *separate* construction from
       *  `renderDeletions` - so "an unusable report renders no deletion option" cannot regress by
       *  a shared helper learning to emit one. */
      function renderInvalidReport(job) {
        const wrap = el('div', 'ark-gardener-invalid-report');
        wrap.append(el('p', 'ark-gardener-invalid', INVALID_SENTENCE));
        if (job.result_text) wrap.append(el('p', 'ark-gardener-raw', job.result_text));
        return wrap;
      }

      /** The deletion suggestions: one row per suggestion with its source, its absorber, its
       *  reason and a checkbox, plus the execute button (or the per-row outcomes once executed). */
      function renderDeletions(job) {
        const wrap = el('div', 'ark-gardener-deletions');
        const rows = job.report && Array.isArray(job.report.deletions) ? job.report.deletions : [];
        const executed = job.execution !== null && job.execution !== undefined;
        const head = el('p', 'ark-gardener-group-head', '删除建议');
        wrap.append(head);
        if (!rows.length) {
          wrap.append(el('p', 'ark-gardener-empty', '这次整理没有删除建议。'));
          return wrap;
        }
        // The user's ticks outlive this render: they live in `tickedDeletions`, so a poll that
        // repaints the pane re-creates the checkboxes from the record rather than from the DOM.
        // Intersected with this run's own suggestions so a stale key cannot tick a row that is
        // gone, and dropped once an execution is on record (the rows are facts by then).
        const paths = rows.map(row => row.path);
        if (executed) {
          tickedDeletions.delete(job.id);
        } else {
          const kept = new Set([...(tickedDeletions.get(job.id) || new Set())].filter(path => paths.includes(path)));
          if (kept.size) tickedDeletions.set(job.id, kept);
          else tickedDeletions.delete(job.id);
        }
        const ticked = () => tickedDeletions.get(job.id) || new Set();
        const boxes = new Map();
        for (const row of rows) {
          const entry = el('div', 'ark-gardener-deletion');
          // The outcome replaces the checkbox once an execution is recorded: after it, the row is
          // a fact, not a choice - which is also why a second click cannot delete anything.
          if (executed) {
            entry.append(el('span', 'ark-gardener-outcome', row.outcome || '未选'));
          } else {
            const box = el('input', 'ark-gardener-deletion-pick');
            box.type = 'checkbox';
            box.checked = ticked().has(row.path);
            box.setAttribute('aria-label', `删除 ${row.path}`);
            boxes.set(row.path, box);
            entry.append(box);
          }
          const body = el('div', 'ark-gardener-deletion-body');
          const open = btn('ark-gardener-note-path', row.path);
          open.title = '在 Obsidian 中打开被删除的来源';
          open.onclick = () => ctx.openNote(row.path);
          const absorber = btn('ark-gardener-absorber', `并入 ${row.absorbed_by}`);
          absorber.title = '在 Obsidian 中打开吸收它的成熟笔记';
          absorber.onclick = () => ctx.openNote(row.absorbed_by);
          body.append(open, absorber, el('p', 'ark-gardener-deletion-reason', row.reason));
          entry.append(body);
          wrap.append(entry);
        }
        if (executed) {
          wrap.append(el('p', 'ark-gardener-hint', '这次执行已经记录，重复点执行不会再次删除。'));
          return wrap;
        }
        const actions = el('div', 'ark-gardener-actions');
        const run = btn('ark-gardener-btn ark-gardener-delete-run', '执行删除');
        const problem = el('p', 'ark-gardener-problem');
        const chosenPaths = () => paths.filter(path => ticked().has(path));
        const sync = () => { run.disabled = chosenPaths().length === 0; };
        for (const [path, box] of boxes) {
          box.onchange = () => {
            // The Set is the state; the checkbox only reflects it. `dataset.path` is for the
            // tests and for a reader of the DOM, not the source of truth.
            const next = new Set(ticked());
            if (box.checked) next.add(path);
            else next.delete(path);
            if (next.size) tickedDeletions.set(job.id, next);
            else tickedDeletions.delete(job.id);
            box.dataset.path = path;
            sync();
          };
        }
        run.disabled = chosenPaths().length === 0;
        run.onclick = () => {
          const selected = chosenPaths();
          if (!selected.length) return;
          run.disabled = true;
          problem.textContent = '';
          ctx.request('/delete', {
            method: 'POST',
            headers: JSON_HEADERS,
            body: JSON.stringify({ job: job.id, selected }),
          }).then(() => {
            if (!disposed) void load();
          }).catch(error => {
            if (!disposed) {
              problem.textContent = `执行失败：${error.message}`;
              run.disabled = false;
            }
          });
        };
        actions.append(run, problem);
        wrap.append(actions);
        return wrap;
      }

      /* ------------------------------------------------------- ticket 06: plan -- */
      // The plan section has its own renderer and its own container. It reads the same `jobs`
      // array; it never touches reportSection, jobsSection or the form's own state.

      /** The plan job this section shows: the picked one when it is a plan, else the newest. */
      function visiblePlan() {
        const current = picked ? jobs.find(item => item.id === picked) : null;
        if (current && current.kind === 'plan') return current;
        return jobs.find(item => item.kind === 'plan') || null;
      }

      function clusterKey(jobId, index) {
        return `${jobId}:${index}`;
      }

      /** A cluster's notes after the user's edits: the plan's list, minus drops, plus adds. */
      function clusterNotes(job, cluster, index) {
        const key = clusterKey(job.id, index);
        const dropped = clusterDrops.get(key) || new Set();
        const added = clusterAdds.get(key) || [];
        const kept = (cluster.notes || []).filter(path => !dropped.has(path));
        for (const path of added) if (!kept.includes(path)) kept.push(path);
        return kept;
      }

      function notePick(path, checked, onToggle) {
        const row = el('label', 'ark-gardener-source');
        const box = el('input');
        box.type = 'checkbox';
        box.checked = checked;
        box.onchange = () => onToggle(box.checked);
        const title = el('span', 'ark-gardener-source-path', path);
        row.append(box, title);
        return row;
      }

      function renderCluster(job, cluster, index) {
        const key = clusterKey(job.id, index);
        const wrap = el('div', 'ark-gardener-cluster');
        wrap.dataset.cluster = String(index);
        wrap.append(
          el('h4', 'ark-gardener-cluster-name', cluster.name),
          el('p', 'ark-gardener-cluster-desc', cluster.description),
        );

        // The candidate list: a real checkbox per note, so the user can drop one by unticking it.
        const list = el('div', 'ark-gardener-sources');
        const drawn = clusterNotes(job, cluster, index);
        for (const path of drawn) {
          list.append(notePick(path, !(clusterDrops.get(key) || new Set()).has(path), checked => {
            const dropped = clusterDrops.get(key) || new Set();
            if (checked) dropped.delete(path);
            else dropped.add(path);
            clusterDrops.set(key, dropped);
            // The added list may hold this path too; a re-tick must not double it.
            const added = (clusterAdds.get(key) || []).filter(item => item !== path);
            clusterAdds.set(key, added);
            renderPlan();
          }));
        }
        if (!drawn.length) {
          list.append(el('p', 'ark-gardener-empty', '这一簇已经没有笔记了，取消勾选的可以重新勾上。'));
        }
        wrap.append(list);

        // Adding a note: a path the plan left out. It is a plain text field because the page has
        // no vault picker of its own, and the server re-resolves the path anyway (an unknown or
        // AI-excluded one is refused with its own reason).
        const addRow = el('div', 'ark-gardener-row');
        const addInput = el('input', 'ark-gardener-input');
        addInput.type = 'text';
        addInput.placeholder = '补充一篇笔记的路径';
        // Re-created on every render, so a poll landing mid-typing would otherwise clear it.
        addInput.value = clusterDrafts.get(key) || '';
        addInput.oninput = () => {
          if (addInput.value) clusterDrafts.set(key, addInput.value);
          else clusterDrafts.delete(key);
        };
        const addButton = btn('ark-gardener-btn ark-gardener-cluster-add', '添加');
        addButton.onclick = () => {
          const path = addInput.value.trim();
          if (!path) return;
          const added = clusterAdds.get(key) || [];
          if (!added.includes(path)) added.push(path);
          clusterAdds.set(key, added);
          clusterDrafts.delete(key);
          addInput.value = '';
          renderPlan();
        };
        addRow.append(addInput, addButton);
        wrap.append(addRow);

        const row = el('div', 'ark-gardener-cluster-actions');
        // DESIGN.md §2: the page's one accent belongs to 开始整理, so a per-cluster 确认 is a
        // plain button. A list of N accent buttons would spend the 10% on a repeated affordance
        // and leave the form's primary action indistinguishable.
        const keep = btn('ark-gardener-btn ark-gardener-cluster-keep', '确认');
        keep.onclick = () => { void confirmCluster(job, cluster, index, keep); };
        const drop = btn('ark-gardener-btn ark-gardener-ghost ark-gardener-cluster-drop', '丢弃');
        drop.onclick = () => { discarded.add(key); renderPlan(); };
        const problem = el('p', 'ark-gardener-problem ark-gardener-cluster-problem');
        row.append(keep, drop, problem);
        wrap.append(row);
        return wrap;
      }

      async function confirmCluster(job, cluster, index, button) {
        const key = clusterKey(job.id, index);
        const paths = clusterNotes(job, cluster, index);
        const problem = clustersBox.querySelector(
          `.ark-gardener-cluster[data-cluster="${index}"] .ark-gardener-cluster-problem`,
        );
        if (!paths.length) {
          if (problem) problem.textContent = '这一簇没有勾选任何笔记。';
          return;
        }
        button.disabled = true;
        if (problem) problem.textContent = '';
        try {
          const accepted = await ctx.request('/confirm', {
            method: 'POST',
            headers: JSON_HEADERS,
            body: JSON.stringify({
              cluster: cluster.name,
              text: job.text || null,
              paths,
            }),
          });
          if (disposed) return;
          discarded.add(key);  // confirmed: the cluster is no longer pending
          picked = accepted && typeof accepted.id === 'string' ? accepted.id : picked;
          await load();
        } catch (error) {
          // The server's own reason, on this cluster's own row: an excluded or vanished path.
          if (!disposed && problem) problem.textContent = `提交失败：${error.message}`;
        } finally {
          if (!disposed) button.disabled = false;
        }
      }

      function renderPlan() {
        clustersBox.replaceChildren();
        planMeta.textContent = '';
        const job = visiblePlan();
        if (!job) {
          clustersBox.append(el('p', 'ark-gardener-empty', '还没有规划作业。'));
          return;
        }
        const where = job.scope === 'topic' ? `主题 · ${job.text || '—'}` : '全库';
        planMeta.textContent = `${STATUS_TEXT[job.status] || job.status} · ${where}`;
        if (job.status === 'queued' || job.status === 'running') {
          clustersBox.append(el('p', 'ark-gardener-progress',
            job.status === 'queued'
              ? '规划已排队，轮到时开始。'
              : '正在读元数据、分组，规划不写任何笔记。'));
          return;
        }
        if (job.status === 'failed' || job.status === 'interrupted') {
          clustersBox.append(el('p', 'ark-gardener-failed', job.error || '作业失败，没有原因记录。'));
          if (job.result_text) clustersBox.append(el('p', 'ark-gardener-raw', job.result_text));
          return;
        }
        if (!job.plan_is_valid) {
          // Ticket 06's hard rule: an unusable plan means **no confirm path at all** - not a
          // disabled button, not a disabled checkbox. The raw answer stays readable.
          clustersBox.append(el('p', 'ark-gardener-invalid', '规划格式无效，没有可确认的主题簇'));
          if (job.result_text) clustersBox.append(el('p', 'ark-gardener-raw', job.result_text));
          return;
        }
        const clusters = Array.isArray(job.clusters) ? job.clusters : [];
        const live = clusters
          .map((cluster, index) => ({ cluster, index }))
          .filter(item => !discarded.has(clusterKey(job.id, item.index)));
        if (!live.length) {
          clustersBox.append(el('p', 'ark-gardener-empty',
            clusters.length ? '这一轮的簇都已确认或丢弃。' : '这次规划没有给出主题簇。'));
          return;
        }
        for (const { cluster, index } of live) {
          clustersBox.append(renderCluster(job, cluster, index));
        }
      }

      /* ------------------------------------------------------------ loading -- */
      async function load() {
        try {
          const data = await ctx.request('/jobs');
          if (disposed) return;
          folder = typeof data.folder === 'string' ? data.folder : folder;
          jobs = Array.isArray(data.jobs) ? data.jobs : [];
          folderNote.textContent = `成熟笔记文件夹：${folder}`;
          renderJobs();
          renderReport();
          renderPlan();
          schedulePoll();
        } catch (error) {
          if (!disposed) problem.textContent = `作业列表读取失败：${error.message}`;
        }
      }

      /** Poll only while something is unsettled, so an idle page costs nothing. */
      function schedulePoll() {
        if (pollTimer) clearTimeout(pollTimer);
        pollTimer = null;
        if (disposed) return;
        const live = jobs.some(job => job.status === 'queued' || job.status === 'running');
        if (!live) return;
        pollTimer = setTimeout(() => { pollTimer = null; void load(); }, 4000);
      }

      async function loadCandidates() {
        try {
          // The plugin's own route resolves the vault's note list; the view never reassembles
          // a data_dir prefix (docs/plugins.md: every route answers vault-relative paths).
          const data = await ctx.request('/notes');
          if (disposed) return;
          candidates = Array.isArray(data.notes) ? data.notes : [];
          for (const path of [...chosen]) {
            if (!candidates.some(note => note.path === path)) chosen.delete(path);
          }
          renderCandidates();
        } catch (error) {
          if (!disposed) problem.textContent = `笔记列表读取失败：${error.message}`;
        }
      }

      async function submit() {
        problem.textContent = '';
        run.disabled = true;
        const body = { entry };
        if (entry === 'folder') body.folder = folderInput.value.trim();
        if (entry === 'tag') body.tag = tagInput.value.trim();
        if (entry === 'paths') body.paths = [...chosen];
        const target = targetInput.value.trim();
        if (target) body.target = target;
        try {
          const accepted = await ctx.request('/jobs', {
            method: 'POST',
            headers: JSON_HEADERS,
            body: JSON.stringify(body),
          });
          if (disposed) return;
          picked = accepted && typeof accepted.id === 'string' ? accepted.id : picked;
          await load();
        } catch (error) {
          // The server's own reason, kept visible: it names the empty folder or the missing path.
          if (!disposed) problem.textContent = `提交失败：${error.message}`;
        } finally {
          if (!disposed) run.disabled = false;
        }
      }

      async function submitPlan(scope) {
        problem.textContent = '';
        const text = planInput.value.trim();
        if (scope === 'topic' && !text) {
          problem.textContent = '先写一个主题 / 任务 / 问题。';
          return;
        }
        const buttons = scope === 'topic' ? [planRun] : [planVault];
        for (const button of buttons) button.disabled = true;
        try {
          const accepted = await ctx.request('/plan', {
            method: 'POST',
            headers: JSON_HEADERS,
            body: JSON.stringify(scope === 'topic' ? { scope, text } : { scope }),
          });
          if (disposed) return;
          picked = accepted && typeof accepted.id === 'string' ? accepted.id : picked;
          await load();
        } catch (error) {
          // The server's own reason: an empty vault, or a topic with no text.
          if (!disposed) problem.textContent = `规划提交失败：${error.message}`;
        } finally {
          if (!disposed) for (const button of buttons) button.disabled = false;
        }
      }

      run.onclick = () => { void submit(); };
      refresh.onclick = () => { void load(); };
      pathsLoad.onclick = () => { void loadCandidates(); };
      planRun.onclick = () => { void submitPlan('topic'); };
      planVault.onclick = () => { void submitPlan('vault'); };
      for (const input of [folderInput, tagInput, targetInput]) {
        input.onkeydown = event => {
          if (event.key === 'Enter') { event.preventDefault(); void submit(); }
        };
      }
      planInput.onkeydown = event => {
        if (event.key === 'Enter') { event.preventDefault(); void submitPlan('topic'); }
      };

      /** Open one job's report by id, from a routed notification.
       *
       * All three regions repaint, because the page is three panes over one `picked` id and a
       * notice names *one* job. Painting only the report and the list left the plan section
       * showing whichever plan it had chosen before (`visiblePlan` falls back to the newest plan
       * when `picked` is not one), so a notice routed to a plan job scrolled to a row while the
       * cluster list above it belonged to a different run. The row's own click handler has always
       * painted all three; this is the same set.
       */
      function revealJob(jobId) {
        revealTarget = null;
        picked = jobId;
        // Paint only once the list actually holds this job. On the mount path `revealTarget` is
        // consumed *before* `void load()` resolves, so `jobs` is still [] here: painting then would
        // write "这个作业已不在列表里。" - the opposite of what the notice just promised - and a load
        // that subsequently fails would leave that sentence standing for good. The load that
        // follows paints the panes, so there is nothing to do in that case.
        const job = jobs.find(item => item.id === jobId);
        renderJobs();
        if (job) {
          renderReport();
          renderPlan();
        }
        // The report region is below the job list on a narrow panel; bring the region that
        // actually belongs to this job into view, so the notice's promise ("open the page at that
        // report") holds without scrolling. A plan's answer is in the plan section, not the
        // report pane - which only says where to look.
        const target = job && job.kind === 'plan' ? planSection : reportSection;
        target.scrollIntoView?.({ block: 'nearest' });
      }

      view.onReveal = revealJob;
      if (revealTarget) revealJob(revealTarget);

      renderEntryPanels();
      renderCandidates();
      renderPlan();
      void load();

      return () => {
        disposed = true;
        // Only clear the slot if it is still ours: a second mount without the first disposer
        // (a plugin re-mount, or a caller that only drops the node) would otherwise have its
        // reveal handler wiped by the older disposer, and both closures would arm their own poll.
        if (view.onReveal === revealJob) view.onReveal = null;
        if (pollTimer) clearTimeout(pollTimer);
        pollTimer = null;
        run.onclick = null;
        refresh.onclick = null;
        pathsLoad.onclick = null;
        planRun.onclick = null;
        planVault.onclick = null;
        planInput.onkeydown = null;
        for (const input of [folderInput, tagInput, targetInput]) input.onkeydown = null;
        for (const button of Object.values(entryButtons)) button.onclick = null;
        container.classList.remove('ark-gardener-view');
      };
    },
  };

  return ctx.registerView(view);
}
