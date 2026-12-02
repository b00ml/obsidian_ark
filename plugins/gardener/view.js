// Standalone ES module served only while this trusted Ark plugin is enabled.
// Every color, font, radius and spacing value comes from the Ark shell tokens (--ark-*)
// so the page follows the user's Obsidian theme; no gardener rules live in the shell's
// styles.css (same contract as plugins/tasks/view.js and plugins/collect/view.js).
//
// DESIGN.md §4 note: Obsidian's `button:not(.clickable-icon)` rule outranks a bare class,
// so every rule that declares height/padding/background/border/color on a button is written
// as `.ark-gardener-view button.ark-gardener-…`. Every literal px here is a 4px-grid layout
// measure (plus 1px hairline borders and the 2px focus ring); spacing always uses --ark-space-*.

const VIEW_CSS = `
.ark-gardener-view{container-type:inline-size;display:flex;flex-direction:column;gap:var(--ark-space-6);color:var(--ark-text);font-size:var(--ark-text-base)}
.ark-gardener-view :focus-visible{outline:2px solid var(--ark-accent);outline-offset:1px}
.ark-gardener-view [hidden]{display:none!important}
.ark-gardener-view button{box-shadow:none}

/* ------- header ------- */
.ark-gardener-head{display:flex;align-items:center;gap:var(--ark-space-3);flex-wrap:wrap}
.ark-gardener-title{font-size:16px;font-weight:600;letter-spacing:-0.01em;margin:0;line-height:24px}
.ark-gardener-folder{display:inline-flex;align-items:center;height:24px;padding:0 var(--ark-space-2);border-radius:var(--ark-radius-pill);background:var(--ark-bg-sunken);color:var(--ark-text-muted);font-family:var(--ark-font-mono);font-size:var(--ark-text-xs);margin:0}
.ark-gardener-spacer{flex:1}
.ark-gardener-head-actions{display:flex;align-items:center;gap:var(--ark-space-2)}

/* ------- shared button primitives (DESIGN.md §4) ------- */
.ark-gardener-view button.ark-gardener-btn{display:inline-flex;align-items:center;justify-content:center;gap:var(--ark-space-1);height:32px;padding:0 var(--ark-space-3);border:1px solid var(--ark-border);border-radius:var(--ark-radius);background:var(--ark-bg);color:var(--ark-text);font-family:var(--ark-font);font-size:var(--ark-text-sm);font-weight:500;line-height:1;cursor:pointer;white-space:nowrap;transition:border-color var(--ark-motion),background-color var(--ark-motion),color var(--ark-motion)}
.ark-gardener-view button.ark-gardener-btn:hover{border-color:var(--ark-text-faint);background:var(--ark-bg-sunken)}
.ark-gardener-view button.ark-gardener-btn:disabled{opacity:.45;cursor:default}
.ark-gardener-view button.ark-gardener-btn:disabled:hover{border-color:var(--ark-border);background:var(--ark-bg)}

.ark-gardener-view button.ark-gardener-run{background:var(--ark-accent);border-color:var(--ark-accent);color:var(--ark-accent-text);font-weight:600}
.ark-gardener-view button.ark-gardener-run:hover{background:color-mix(in srgb,var(--ark-accent) 88%,var(--ark-text));border-color:color-mix(in srgb,var(--ark-accent) 88%,var(--ark-text))}
.ark-gardener-view button.ark-gardener-run:disabled:hover{background:var(--ark-accent);border-color:var(--ark-accent)}

.ark-gardener-view button.ark-gardener-ghost{border-color:transparent;background:transparent;color:var(--ark-text-muted)}
.ark-gardener-view button.ark-gardener-ghost:hover{border-color:transparent;background:var(--ark-bg-sunken);color:var(--ark-text)}

.ark-gardener-view button.ark-gardener-icon-btn{display:inline-flex;align-items:center;justify-content:center;width:32px;height:32px;padding:0;border:1px solid transparent;border-radius:var(--ark-radius);background:transparent;color:var(--ark-text-muted);cursor:pointer;transition:background-color var(--ark-motion),color var(--ark-motion)}
.ark-gardener-view button.ark-gardener-icon-btn:hover{background:var(--ark-bg-sunken);color:var(--ark-text)}

.ark-gardener-view button.ark-gardener-btn-lg{height:36px;padding:0 var(--ark-space-4);font-size:var(--ark-text-base)}

/* ------- focused single-mode composer (one bordered box, zero nested cards) ------- */
.ark-gardener-form{display:flex;flex-direction:column;gap:var(--ark-space-4);padding:var(--ark-space-4);border:1px solid var(--ark-border-soft);border-radius:var(--ark-radius-lg);background:var(--ark-bg-sunken)}
.ark-gardener-composer-top{display:flex;align-items:center;justify-content:space-between;gap:var(--ark-space-3);flex-wrap:wrap}

.ark-gardener-mode-tabs{display:inline-flex;align-items:center;gap:var(--ark-space-4)}
.ark-gardener-view button.ark-gardener-mode-tab{position:relative;height:28px;padding:0;border:0;border-radius:0;background:transparent;color:var(--ark-text-muted);font-family:var(--ark-font);font-size:var(--ark-text-base);font-weight:500;cursor:pointer;transition:color var(--ark-motion)}
.ark-gardener-view button.ark-gardener-mode-tab:hover{color:var(--ark-text)}
.ark-gardener-view button.ark-gardener-mode-tab.active{color:var(--ark-text);font-weight:600}
.ark-gardener-view button.ark-gardener-mode-tab.active::after{content:"";position:absolute;left:0;right:0;bottom:-4px;height:2px;background:var(--ark-accent);border-radius:2px}

.ark-gardener-entries{display:inline-flex;align-items:center;gap:var(--ark-space-1);flex-wrap:wrap}
.ark-gardener-view button.ark-gardener-entry{height:28px;padding:0 var(--ark-space-3);border:1px solid transparent;border-radius:var(--ark-radius-pill);background:transparent;color:var(--ark-text-muted);font-family:var(--ark-font);font-size:var(--ark-text-sm);font-weight:500;cursor:pointer;transition:background-color var(--ark-motion),color var(--ark-motion),border-color var(--ark-motion)}
.ark-gardener-view button.ark-gardener-entry:hover{color:var(--ark-text);background:color-mix(in srgb,var(--ark-text) 5%,transparent)}
.ark-gardener-view button.ark-gardener-entry-on{background:var(--ark-bg);border-color:var(--ark-border);color:var(--ark-accent);font-weight:600}

.ark-gardener-compose-body{display:flex;flex-direction:column;gap:var(--ark-space-3)}
.ark-gardener-field{display:flex;flex-direction:column;gap:var(--ark-space-2)}
.ark-gardener-row{display:flex;align-items:center;gap:var(--ark-space-2);flex-wrap:wrap}
.ark-gardener-input{flex:1;min-width:160px;height:36px;padding:0 var(--ark-space-3);border:1px solid var(--ark-border);border-radius:var(--ark-radius);background:var(--ark-bg);color:var(--ark-text);font-family:var(--ark-font);font-size:var(--ark-text-base);transition:border-color var(--ark-motion)}
.ark-gardener-input:focus{outline:none;border-color:var(--ark-accent);box-shadow:0 0 0 2px color-mix(in srgb,var(--ark-accent) 20%,transparent)}
.ark-gardener-input::placeholder{color:var(--ark-text-faint)}
.ark-gardener-input-sm{height:32px;font-size:var(--ark-text-sm)}

.ark-gardener-compose-foot{display:flex;align-items:center;justify-content:space-between;gap:var(--ark-space-3);flex-wrap:wrap}
.ark-gardener-view button.ark-gardener-link-toggle{display:inline-flex;align-items:center;gap:var(--ark-space-1);height:24px;padding:0;border:0;background:transparent;color:var(--ark-text-muted);font-family:var(--ark-font);font-size:var(--ark-text-sm);cursor:pointer;transition:color var(--ark-motion)}
.ark-gardener-view button.ark-gardener-link-toggle:hover{color:var(--ark-accent)}
.ark-gardener-merge-label{font-size:var(--ark-text-sm);color:var(--ark-text-muted);white-space:nowrap}

/* candidate & cluster note list: no border, no fill (DESIGN.md §1) */
.ark-gardener-count-meta{font-size:var(--ark-text-xs);color:var(--ark-text-faint);font-family:var(--ark-font-mono)}
.ark-gardener-sources{display:flex;flex-direction:column;gap:var(--ark-space-1);max-height:192px;overflow-y:auto;padding:var(--ark-space-1) 0}
.ark-gardener-source{display:flex;align-items:center;gap:var(--ark-space-2);min-height:32px;padding:var(--ark-space-1) var(--ark-space-2);border-radius:var(--ark-radius-sm);min-width:0;transition:background-color var(--ark-motion)}
.ark-gardener-source:hover{background:color-mix(in srgb,var(--ark-text) 4%,transparent)}
.ark-gardener-source input{flex:none;width:16px;height:16px;margin:0;accent-color:var(--ark-accent);cursor:pointer}
.ark-gardener-source-label{flex:1;min-width:0;display:flex;align-items:baseline;gap:var(--ark-space-2);cursor:pointer}
.ark-gardener-source-title{font-size:var(--ark-text-sm);color:var(--ark-text);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.ark-gardener-source-path{font-family:var(--ark-font-mono);font-size:var(--ark-text-xs);color:var(--ark-text-faint);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.ark-gardener-view button.ark-gardener-source-pick{flex:none;height:24px;padding:0 var(--ark-space-2);border:0;border-radius:var(--ark-radius-sm);background:transparent;color:var(--ark-text-muted);font-size:var(--ark-text-xs);font-family:var(--ark-font);cursor:pointer;opacity:0;pointer-events:none;transition:opacity var(--ark-motion),color var(--ark-motion)}
.ark-gardener-source:hover button.ark-gardener-source-pick,.ark-gardener-source:focus-within button.ark-gardener-source-pick{opacity:1;pointer-events:auto}
.ark-gardener-view button.ark-gardener-source-pick:hover{color:var(--ark-accent)}

.ark-gardener-problem{margin:0;color:var(--ark-danger);font-size:var(--ark-text-sm)}
.ark-gardener-problem:empty{display:none}

/* ------- master-detail workbench ------- */
.ark-gardener-workbench{display:flex;flex-direction:column;gap:var(--ark-space-6);min-width:0}
@container (min-width:680px){
  .ark-gardener-workbench{display:grid;grid-template-columns:minmax(264px,308px) minmax(0,1fr);gap:var(--ark-space-8);align-items:start}
  .ark-gardener-rail{position:sticky;top:0;padding-right:var(--ark-space-6);border-right:1px solid var(--ark-border-soft)}
}

/* ------- left rail: jobs queue ------- */
.ark-gardener-rail{display:flex;flex-direction:column;gap:var(--ark-space-3);min-width:0}
.ark-gardener-jobs-head{display:flex;align-items:center;justify-content:space-between;gap:var(--ark-space-2)}
.ark-gardener-subtitle{margin:0;font-size:var(--ark-text-xs);font-weight:600;letter-spacing:0.04em;color:var(--ark-text-faint)}
.ark-gardener-filters{display:inline-flex;align-items:center;gap:var(--ark-space-1)}
.ark-gardener-view button.ark-gardener-filter{height:24px;padding:0 var(--ark-space-2);border:0;border-radius:var(--ark-radius-sm);background:transparent;color:var(--ark-text-faint);font-family:var(--ark-font);font-size:var(--ark-text-xs);font-weight:500;cursor:pointer;transition:color var(--ark-motion),background-color var(--ark-motion)}
.ark-gardener-view button.ark-gardener-filter:hover{color:var(--ark-text)}
.ark-gardener-view button.ark-gardener-filter.active{background:var(--ark-bg-sunken);color:var(--ark-text);font-weight:600}

.ark-gardener-jobs{display:flex;flex-direction:column;gap:var(--ark-space-1)}
.ark-gardener-job-row{display:flex;flex-direction:column;border:1px solid transparent;border-radius:var(--ark-radius);transition:background-color var(--ark-motion),border-color var(--ark-motion)}
.ark-gardener-job-row:hover{background:var(--ark-bg-sunken)}
.ark-gardener-job-row.active{background:var(--ark-bg-sunken);border-color:var(--ark-border)}

.ark-gardener-view button.ark-gardener-job{display:flex;flex-direction:column;align-items:stretch;gap:var(--ark-space-1);width:100%;height:auto;min-height:52px;padding:var(--ark-space-3);border:0;border-radius:var(--ark-radius);background:transparent;color:inherit;font-family:var(--ark-font);text-align:left;cursor:pointer}
.ark-gardener-job-top{display:flex;align-items:center;justify-content:space-between;gap:var(--ark-space-2);min-width:0}
.ark-gardener-job-title{flex:1;min-width:0;font-size:var(--ark-text-base);font-weight:500;line-height:1.4;color:var(--ark-text);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.ark-gardener-job-on .ark-gardener-job-title{font-weight:600}
.ark-gardener-job-sub{display:flex;align-items:center;gap:var(--ark-space-2);font-size:var(--ark-text-xs);line-height:1.4;color:var(--ark-text-faint);font-family:var(--ark-font-mono);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.ark-gardener-job-kind{font-family:var(--ark-font);color:var(--ark-text-muted)}

.ark-gardener-job-error-bar{display:flex;align-items:center;justify-content:space-between;gap:var(--ark-space-2);padding:0 var(--ark-space-3) var(--ark-space-3)}
.ark-gardener-job-reason{flex:1;min-width:0;font-size:var(--ark-text-xs);color:var(--ark-danger);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.ark-gardener-view button.ark-gardener-rerun{flex:none;height:24px;padding:0 var(--ark-space-2);border:1px solid var(--ark-border);border-radius:var(--ark-radius-pill);background:var(--ark-bg);color:var(--ark-text-muted);font-family:var(--ark-font);font-size:var(--ark-text-xs);cursor:pointer;transition:border-color var(--ark-motion),color var(--ark-motion)}
.ark-gardener-view button.ark-gardener-rerun:hover{border-color:var(--ark-accent);color:var(--ark-accent)}
.ark-gardener-view button.ark-gardener-rerun:disabled{opacity:.45;cursor:default}
.ark-gardener-view button.ark-gardener-rerun:disabled:hover{border-color:var(--ark-border);color:var(--ark-text-muted)}

.ark-gardener-status{display:inline-flex;align-items:center;gap:var(--ark-space-1);flex:none;font-size:var(--ark-text-xs);font-weight:500;white-space:nowrap}
.ark-gardener-status-queued,.ark-gardener-status-running{color:var(--ark-warn)}
.ark-gardener-status-succeeded{color:var(--ark-ok)}
.ark-gardener-status-failed,.ark-gardener-status-interrupted{color:var(--ark-danger)}

/* ------- right pane: unified inspector (document, not a card) ------- */
.ark-gardener-detail{display:flex;flex-direction:column;gap:var(--ark-space-6);min-width:0}
.ark-gardener-detail-head{display:flex;flex-direction:column;gap:var(--ark-space-2);padding-bottom:var(--ark-space-4);border-bottom:1px solid var(--ark-border-soft)}
.ark-gardener-detail-title-row{display:flex;align-items:center;justify-content:space-between;gap:var(--ark-space-3);flex-wrap:wrap}
.ark-gardener-detail-title{margin:0;font-size:16px;font-weight:600;line-height:1.4;color:var(--ark-text);word-break:break-word}
.ark-gardener-detail-meta{display:flex;align-items:center;gap:var(--ark-space-3);flex-wrap:wrap;font-size:var(--ark-text-xs);color:var(--ark-text-muted);font-family:var(--ark-font-mono)}

.ark-gardener-report,.ark-gardener-plan{display:flex;flex-direction:column;gap:var(--ark-space-6);min-width:0}
.ark-gardener-block{display:flex;flex-direction:column;gap:var(--ark-space-3);min-width:0}
.ark-gardener-block-head{display:flex;align-items:center;justify-content:space-between;gap:var(--ark-space-2)}
.ark-gardener-group-head{margin:0;font-size:var(--ark-text-sm);font-weight:600;color:var(--ark-text-muted)}

.ark-gardener-note-list{display:flex;flex-direction:column;gap:var(--ark-space-4)}
.ark-gardener-note{display:flex;flex-direction:column;gap:var(--ark-space-2);min-width:0}
.ark-gardener-note-head{display:flex;align-items:center;gap:var(--ark-space-2);min-width:0}
.ark-gardener-note-tag{flex:none;padding:0 var(--ark-space-2);height:20px;line-height:20px;border-radius:var(--ark-radius-sm);background:var(--ark-bg-sunken);color:var(--ark-text-muted);font-size:var(--ark-text-xs);font-weight:600}
.ark-gardener-view button.ark-gardener-note-path{height:auto;padding:0;border:0;background:transparent;color:var(--ark-accent);font-family:var(--ark-font-mono);font-size:var(--ark-text-base);font-weight:500;text-align:left;cursor:pointer;word-break:break-all}
.ark-gardener-view button.ark-gardener-note-path:hover{text-decoration:underline}

.ark-gardener-note-sources{display:flex;flex-wrap:wrap;gap:var(--ark-space-2);padding-left:var(--ark-space-1)}
.ark-gardener-view button.ark-gardener-src{height:24px;padding:0 var(--ark-space-2);border:1px solid var(--ark-border);border-radius:var(--ark-radius-pill);background:transparent;color:var(--ark-text-muted);font-family:var(--ark-font-mono);font-size:var(--ark-text-xs);cursor:pointer;transition:border-color var(--ark-motion),color var(--ark-motion)}
.ark-gardener-view button.ark-gardener-src:hover{border-color:var(--ark-accent);color:var(--ark-accent)}

/* ------- deletions (ticket 05) ------- */
.ark-gardener-invalid-report{display:flex;flex-direction:column;gap:var(--ark-space-3)}
.ark-gardener-deletions{display:flex;flex-direction:column;gap:var(--ark-space-3);padding-top:var(--ark-space-4);border-top:1px solid var(--ark-border-soft)}
.ark-gardener-deletion-list{display:flex;flex-direction:column;gap:var(--ark-space-3)}
.ark-gardener-deletion{display:flex;align-items:flex-start;gap:var(--ark-space-3);padding:var(--ark-space-2) 0;min-width:0}
.ark-gardener-deletion input{flex:none;width:16px;height:16px;margin:4px 0 0;accent-color:var(--ark-accent);cursor:pointer}
.ark-gardener-deletion-body{flex:1;min-width:0;display:flex;flex-direction:column;gap:var(--ark-space-1)}
.ark-gardener-deletion-top{display:flex;align-items:center;gap:var(--ark-space-2);flex-wrap:wrap}
.ark-gardener-view button.ark-gardener-absorber{height:24px;padding:0 var(--ark-space-2);border:1px solid var(--ark-border);border-radius:var(--ark-radius-pill);background:var(--ark-bg-sunken);color:var(--ark-text-muted);font-family:var(--ark-font-mono);font-size:var(--ark-text-xs);cursor:pointer;text-align:left;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;transition:border-color var(--ark-motion),color var(--ark-motion)}
.ark-gardener-view button.ark-gardener-absorber:hover{border-color:var(--ark-accent);color:var(--ark-accent)}
.ark-gardener-deletion-reason{margin:0;color:var(--ark-text-muted);font-size:var(--ark-text-sm);line-height:1.55}
.ark-gardener-outcome{flex:none;height:24px;line-height:24px;padding:0 var(--ark-space-2);border-radius:var(--ark-radius-sm);background:var(--ark-bg-sunken);color:var(--ark-text-muted);font-size:var(--ark-text-xs);font-weight:600;font-family:var(--ark-font-mono)}
.ark-gardener-outcome.deleted{color:var(--ark-ok)}
.ark-gardener-actions{display:flex;align-items:center;justify-content:space-between;gap:var(--ark-space-3);padding-top:var(--ark-space-3);flex-wrap:wrap}
.ark-gardener-decision-summary{font-size:var(--ark-text-sm);color:var(--ark-text-muted)}

/* ------- plan clusters (ticket 06) ------- */
.ark-gardener-clusters{display:flex;flex-direction:column;gap:var(--ark-space-6)}
.ark-gardener-cluster{display:flex;flex-direction:column;gap:var(--ark-space-3);padding-top:var(--ark-space-4);border-top:1px solid var(--ark-border-soft);min-width:0}
.ark-gardener-cluster:first-child{padding-top:0;border-top:0}
.ark-gardener-cluster-head{display:flex;align-items:baseline;gap:var(--ark-space-2)}
.ark-gardener-cluster-idx{font-family:var(--ark-font-mono);font-size:var(--ark-text-xs);font-weight:600;color:var(--ark-accent);flex:none}
.ark-gardener-cluster-name{margin:0;font-size:var(--ark-text-md);font-weight:600;color:var(--ark-text);line-height:1.4}
.ark-gardener-cluster-count{margin-left:auto;font-family:var(--ark-font-mono);font-size:var(--ark-text-xs);color:var(--ark-text-faint);flex:none}
.ark-gardener-cluster-desc{margin:0;font-size:var(--ark-text-base);color:var(--ark-text-muted);line-height:1.6}
.ark-gardener-cluster-add-row{display:flex;align-items:center;gap:var(--ark-space-2);max-width:440px}
.ark-gardener-cluster-actions{display:flex;align-items:center;gap:var(--ark-space-2);padding-top:var(--ark-space-1);flex-wrap:wrap}

/* ------- special states ------- */
.ark-gardener-invalid{margin:0;color:var(--ark-warn);font-size:var(--ark-text-base);font-weight:600}
.ark-gardener-raw{margin:0;padding:var(--ark-space-3);border-radius:var(--ark-radius);background:var(--ark-bg-sunken);color:var(--ark-text-muted);font-family:var(--ark-font-mono);font-size:var(--ark-text-xs);white-space:pre-wrap;word-break:break-word;line-height:1.6}
.ark-gardener-failed{margin:0;color:var(--ark-danger);font-size:var(--ark-text-base)}
.ark-gardener-progress{margin:0;color:var(--ark-text-muted);font-size:var(--ark-text-base)}
.ark-gardener-empty{margin:0;padding:var(--ark-space-2) 0;color:var(--ark-text-faint);font-size:var(--ark-text-sm)}
.ark-gardener-hint{margin:0;color:var(--ark-text-faint);font-size:var(--ark-text-xs)}

@media (prefers-reduced-motion: reduce){
  .ark-gardener-view,.ark-gardener-view *{transition:none;animation:none}
}
`;

const JSON_HEADERS = { 'Content-Type': 'application/json' };

// The exact sentence the spec pins for a report that could not be parsed.
const INVALID_SENTENCE = '报告格式无效，删除建议不可执行';

const STATUS_TEXT = {
  queued: '排队中',
  running: '运行中',
  succeeded: '已完成',
  failed: '失败',
  interrupted: '已中断',
};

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

function statusBadge(status) {
  const badge = el('span', `ark-gardener-status ark-gardener-status-${status}`);
  badge.innerHTML = '<svg width="8" height="8" viewBox="0 0 8 8" aria-hidden="true"><circle cx="4" cy="4" r="3" fill="currentColor"/></svg>';
  badge.append(document.createTextNode(STATUS_TEXT[status] || status));
  return badge;
}

/** One job's material as a readable line: the folder, the tag, or how many notes were picked. */
function materialLine(job) {
  if (job.kind === 'plan') return job.scope === 'topic' ? `主题 · ${job.text || '—'}` : '全库规划';
  if (job.entry === 'folder') return `目录 ${job.material || '—'}`;
  if (job.entry === 'tag') return `标签 ${job.material || '—'}`;
  if (job.entry === 'paths') return `手动多选 ${job.source_count} 篇`;
  return '整理';
}

/** The subject line: what to sort, or which note it was merged into. */
function jobSubject(job) {
  if (job.kind === 'plan') return job.scope === 'topic' ? `主题规划：${job.text || '—'}` : '全库规划';
  if (job.target) return `并入 ${job.target}`;
  const created = job.report && Array.isArray(job.report.created) ? job.report.created : [];
  if (created.length === 1) return created[0].path;
  if (created.length > 1) return `${created.length} 篇成熟笔记`;
  return materialLine(job);
}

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
  let revealTarget = null;

  const view = {
    id: 'workbench', label: '知识园丁', icon: 'sprout',

    reveal(target) {
      if (!target || typeof target.job !== 'string' || !target.job) return;
      revealTarget = target.job;
      if (view.onReveal) view.onReveal(target.job);
    },

    onReveal: null,

    mount(container) {
      const style = el('style');
      style.textContent = VIEW_CSS;
      container.classList.add('ark-gardener-view');

      let disposed = false;
      let jobs = [];
      let folder = '整理/';
      let composerOpen = true;
      let mode = 'synthesize';      // 'synthesize' | 'plan'
      let entry = 'folder';         // 'folder' | 'tag' | 'paths'
      let mergeOpen = false;
      let jobFilter = 'all';        // 'all' | 'synthesize' | 'plan'
      let picked = null;
      let candidates = [];
      let candidateFilter = '';
      let pollTimer = null;
      const chosen = new Set();
      const clusterDrops = new Map();
      const clusterAdds = new Map();
      const discarded = new Set();
      const tickedDeletions = new Map();
      const clusterDrafts = new Map();

      /* --------------------------------------------------------------- header -- */
      const head = el('header', 'ark-gardener-head');
      const heading = el('h2', 'ark-gardener-title', '知识园丁');
      const folderNote = el('p', 'ark-gardener-folder');
      const spacer = el('span', 'ark-gardener-spacer');
      const headActions = el('div', 'ark-gardener-head-actions');
      const toggleComposer = btn('ark-gardener-btn ark-gardener-ghost ark-gardener-compose-toggle', '收起发起栏');
      const refresh = btn('ark-gardener-icon-btn ark-gardener-refresh', '⟳');
      refresh.title = '刷新作业列表';
      refresh.setAttribute('aria-label', '刷新作业列表');
      headActions.append(toggleComposer, refresh);
      head.append(heading, folderNote, spacer, headActions);

      /* ---------------------------------------------------- single-mode form -- */
      const form = el('section', 'ark-gardener-form');
      const composerTop = el('div', 'ark-gardener-composer-top');
      const modeTabs = el('div', 'ark-gardener-mode-tabs');
      const synTab = btn('ark-gardener-mode-tab', '直接整理');
      synTab.dataset.mode = 'synthesize';
      const planTab = btn('ark-gardener-mode-tab', '智能规划');
      planTab.dataset.mode = 'plan';
      modeTabs.append(synTab, planTab);

      const entries = el('div', 'ark-gardener-entries');
      const entryButtons = {};
      for (const item of ENTRIES) {
        const button = btn('ark-gardener-entry', item.label);
        button.dataset.entry = item.key;
        button.onclick = () => { entry = item.key; renderEntryPanels(); };
        entryButtons[item.key] = button;
        entries.append(button);
      }
      composerTop.append(modeTabs, entries);

      const composeBody = el('div', 'ark-gardener-compose-body');

      // Synthesize: folder panel
      const folderPanel = el('div', 'ark-gardener-field');
      const folderRow = el('div', 'ark-gardener-row');
      const folderInput = el('input', 'ark-gardener-input');
      folderInput.type = 'text';
      folderInput.id = 'ark-gardener-folder';
      folderInput.placeholder = '输入目录路径，如「笔记/Agent应用」（留空整理全库）';
      folderInput.setAttribute('aria-label', '整理目录');
      const run = btn('ark-gardener-btn ark-gardener-run ark-gardener-btn-lg', '开始整理');
      folderRow.append(folderInput, run);
      folderPanel.append(folderRow);

      // Synthesize: tag panel
      const tagPanel = el('div', 'ark-gardener-field');
      const tagRow = el('div', 'ark-gardener-row');
      const tagInput = el('input', 'ark-gardener-input');
      tagInput.type = 'text';
      tagInput.id = 'ark-gardener-tag';
      tagInput.placeholder = '输入标签名，如「结论」或「#架构」';
      tagInput.setAttribute('aria-label', '整理标签');
      const runTag = btn('ark-gardener-btn ark-gardener-run ark-gardener-btn-lg', '开始整理');
      tagRow.append(tagInput, runTag);
      tagPanel.append(tagRow);

      // Synthesize: manual multi-select panel
      const pathsPanel = el('div', 'ark-gardener-field');
      const pathsRow = el('div', 'ark-gardener-row');
      const pathsLoad = btn('ark-gardener-btn ark-gardener-load', '载入笔记列表');
      const pathsSearch = el('input', 'ark-gardener-input ark-gardener-input-sm');
      pathsSearch.type = 'text';
      pathsSearch.placeholder = '筛选笔记标题或路径…';
      pathsSearch.hidden = true;
      const pathsSpacer = el('span', 'ark-gardener-spacer');
      const pathsCount = el('span', 'ark-gardener-count-meta');
      const runPaths = btn('ark-gardener-btn ark-gardener-run', '开始整理');
      pathsRow.append(pathsLoad, pathsSearch, pathsSpacer, pathsCount, runPaths);
      const pathsBox = el('div', 'ark-gardener-sources');
      pathsPanel.append(pathsRow, pathsBox);

      // Optional merge target
      const composeFoot = el('div', 'ark-gardener-compose-foot');
      const mergeToggle = btn('ark-gardener-link-toggle', '+ 并入已有成熟笔记（可选）');
      composeFoot.append(mergeToggle);

      const targetField = el('div', 'ark-gardener-field');
      const targetRow = el('div', 'ark-gardener-row');
      const targetLabel = el('label', 'ark-gardener-merge-label', '并入目标');
      targetLabel.htmlFor = 'ark-gardener-target';
      const targetInput = el('input', 'ark-gardener-input ark-gardener-input-sm');
      targetInput.type = 'text';
      targetInput.id = 'ark-gardener-target';
      targetInput.placeholder = '整理/某篇成熟笔记.md（留空则新建成熟笔记）';
      targetRow.append(targetLabel, targetInput);
      targetField.append(targetRow);
      targetField.hidden = true;

      // Plan mode panel
      const planField = el('div', 'ark-gardener-field');
      const planRow = el('div', 'ark-gardener-row');
      const planInput = el('input', 'ark-gardener-input');
      planInput.type = 'text';
      planInput.id = 'ark-gardener-plan-text';
      planInput.placeholder = '输入想整理的主题、任务或问题，先只读大纲分簇…';
      planInput.setAttribute('aria-label', '主题 / 任务 / 问题');
      const planRun = btn('ark-gardener-btn ark-gardener-run ark-gardener-btn-lg ark-gardener-plan-run', '主题规划');
      const planVault = btn('ark-gardener-btn ark-gardener-btn-lg ark-gardener-plan-vault', '全库规划');
      planRow.append(planInput, planRun, planVault);
      planField.append(planRow);

      const problem = el('p', 'ark-gardener-problem');
      composeBody.append(folderPanel, tagPanel, pathsPanel, composeFoot, targetField, planField, problem);
      form.append(composerTop, composeBody);

      /* ----------------------------------------- master-detail workbench -- */
      const workbench = el('div', 'ark-gardener-workbench');

      // Left rail: jobs
      const rail = el('aside', 'ark-gardener-rail');
      const jobsHead = el('div', 'ark-gardener-jobs-head');
      const jobsTitle = el('h3', 'ark-gardener-subtitle', '整理作业');
      const filters = el('div', 'ark-gardener-filters');
      const filterButtons = {};
      for (const [key, label] of [['all', '全部'], ['synthesize', '整理'], ['plan', '规划']]) {
        const fb = btn('ark-gardener-filter', label);
        fb.dataset.filter = key;
        fb.onclick = () => { jobFilter = key; renderJobs(); };
        filterButtons[key] = fb;
        filters.append(fb);
      }
      jobsHead.append(jobsTitle, filters);
      const jobList = el('div', 'ark-gardener-jobs');
      rail.append(jobsHead, jobList);

      // Right pane: unified inspector (holds detail head + either reportSection or planSection)
      const detail = el('main', 'ark-gardener-detail');
      const reportSection = el('section', 'ark-gardener-report');
      const planSection = el('section', 'ark-gardener-plan');
      const clustersBox = el('div', 'ark-gardener-clusters');
      planSection.append(clustersBox);
      detail.append(reportSection, planSection);

      workbench.append(rail, detail);
      container.append(style, head, form, workbench);

      /* ------------------------------------------------------------ render -- */
      function renderEntryPanels() {
        form.hidden = !composerOpen;
        toggleComposer.textContent = composerOpen ? '收起发起栏' : '+ 新建任务';

        synTab.classList.toggle('active', mode === 'synthesize');
        planTab.classList.toggle('active', mode === 'plan');
        entries.hidden = mode !== 'synthesize';

        for (const item of ENTRIES) {
          entryButtons[item.key].classList.toggle('ark-gardener-entry-on', entry === item.key);
          entryButtons[item.key].setAttribute('aria-pressed', String(entry === item.key));
        }
        folderPanel.hidden = mode !== 'synthesize' || entry !== 'folder';
        tagPanel.hidden = mode !== 'synthesize' || entry !== 'tag';
        pathsPanel.hidden = mode !== 'synthesize' || entry !== 'paths';
        composeFoot.hidden = mode !== 'synthesize';
        targetField.hidden = mode !== 'synthesize' || !mergeOpen;
        mergeToggle.textContent = mergeOpen ? '− 收起并入目标' : '+ 并入已有成熟笔记（可选）';
        planField.hidden = mode !== 'plan';
      }

      function renderCandidates() {
        pathsBox.replaceChildren();
        pathsSearch.hidden = !candidates.length;
        if (!candidates.length) {
          pathsBox.append(el('p', 'ark-gardener-empty', '还没有载入笔记列表。'));
          pathsCount.textContent = '';
          return;
        }
        pathsCount.textContent = `已选 ${chosen.size} / ${candidates.length}`;
        const kw = candidateFilter.trim().toLowerCase();
        const visible = candidates.filter(note =>
          !kw || (note.title || '').toLowerCase().includes(kw) || note.path.toLowerCase().includes(kw)
        );
        for (const note of visible) {
          const row = el('div', 'ark-gardener-source');
          const box = el('input');
          box.type = 'checkbox';
          box.checked = chosen.has(note.path);
          box.onchange = () => {
            if (box.checked) chosen.add(note.path);
            else chosen.delete(note.path);
            pathsCount.textContent = `已选 ${chosen.size} / ${candidates.length}`;
          };
          const label = el('label', 'ark-gardener-source-label');
          label.append(
            el('span', 'ark-gardener-source-title', note.title || note.path),
            el('span', 'ark-gardener-source-path', note.path),
          );
          label.onclick = () => { box.click(); };
          const pick = btn('ark-gardener-source-pick', '打开');
          pick.title = '在 Obsidian 中打开';
          pick.onclick = () => ctx.openNote(note.path);
          row.append(box, label, pick);
          pathsBox.append(row);
        }
      }

      function renderJobs() {
        jobList.replaceChildren();
        const visibleJobs = jobs.filter(j => jobFilter === 'all' || j.kind === jobFilter);
        jobsTitle.textContent = visibleJobs.length ? `作业 · ${visibleJobs.length}` : '整理作业';
        for (const [k, fb] of Object.entries(filterButtons)) {
          fb.classList.toggle('active', jobFilter === k);
        }
        if (!visibleJobs.length) {
          jobList.append(el('p', 'ark-gardener-empty', jobs.length ? '当前筛选下没有作业。' : '还没有整理作业。'));
          return;
        }
        for (const job of visibleJobs) {
          const wrapper = el('div', 'ark-gardener-job-row');
          if (job.id === picked) wrapper.classList.add('active');
          const row = btn('ark-gardener-job');
          if (job.id === picked) row.classList.add('ark-gardener-job-on');

          const top = el('div', 'ark-gardener-job-top');
          top.append(
            el('span', 'ark-gardener-job-title', jobSubject(job)),
            statusBadge(job.status),
          );

          const sub = el('div', 'ark-gardener-job-sub');
          const usage = usageLine(job);
          const time = (job.created_at || '').replace('T', ' ').slice(5, 16);
          sub.append(
            el('span', 'ark-gardener-job-kind', job.kind === 'plan' ? '规划' : '整理'),
            el('span', '', `· ${time}` + (usage ? ` · ${usage}` : '')),
          );
          row.append(top, sub);
          row.onclick = () => { picked = job.id; renderJobs(); renderReport(); renderPlan(); };
          wrapper.append(row);

          if (canRerun(job)) {
            const errBar = el('div', 'ark-gardener-job-error-bar');
            errBar.append(el('span', 'ark-gardener-job-reason', job.error || ''));
            errBar.append(rerunButton(job));
            wrapper.append(errBar);
          }
          jobList.append(wrapper);
        }
      }

      /** The 重跑 button of one dead run: submit the same input again, then re-read the list. */
      function rerunButton(job, label = '重跑', className = 'ark-gardener-rerun') {
        const button = btn(className, label);
        button.title = '用相同的输入再跑一次';
        button.onclick = async event => {
          event.stopPropagation();
          button.disabled = true;
          problem.textContent = '';
          try {
            const accepted = await ctx.request(`/jobs/${encodeURIComponent(job.id)}/rerun`, {
              method: 'POST',
              headers: JSON_HEADERS,
            });
            if (disposed) return;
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

      function detailHeader(job) {
        const headBox = el('div', 'ark-gardener-detail-head');
        const titleRow = el('div', 'ark-gardener-detail-title-row');
        titleRow.append(
          el('h3', 'ark-gardener-detail-title', jobSubject(job)),
          statusBadge(job.status),
        );
        const meta = el('div', 'ark-gardener-detail-meta');
        meta.append(
          el('span', '', job.kind === 'plan' ? '智能规划' : '知识整理'),
          el('span', '', materialLine(job)),
          el('span', '', (job.created_at || '').replace('T', ' ').slice(0, 16)),
        );
        const usage = usageLine(job);
        if (usage) meta.append(el('span', '', usage));
        headBox.append(titleRow, meta);
        return headBox;
      }

      function noteRow(path, sources, badge) {
        const wrap = el('div', 'ark-gardener-note');
        const nHead = el('div', 'ark-gardener-note-head');
        if (badge) nHead.append(el('span', 'ark-gardener-note-tag', badge));
        const open = btn('ark-gardener-note-path', path);
        open.title = '在 Obsidian 中打开';
        open.onclick = () => ctx.openNote(path);
        nHead.append(open);
        wrap.append(nHead);

        if (sources && sources.length) {
          const list = el('div', 'ark-gardener-note-sources');
          for (const source of sources) {
            const chip = btn('ark-gardener-src', source);
            chip.title = '在 Obsidian 中打开来源';
            chip.onclick = () => ctx.openNote(source);
            list.append(chip);
          }
          wrap.append(list);
        }
        return wrap;
      }

      function renderReport() {
        reportSection.replaceChildren();
        if (!picked) {
          reportSection.hidden = false;
          reportSection.append(el('p', 'ark-gardener-empty', '从左侧选择一个作业，查看整理报告或规划主题簇。'));
          return;
        }
        const job = jobs.find(item => item.id === picked);
        if (!job) {
          reportSection.hidden = false;
          reportSection.append(el('p', 'ark-gardener-empty', '这个作业已不在列表里。'));
          return;
        }
        if (job.kind === 'plan') {
          reportSection.hidden = true;
          return;
        }
        reportSection.hidden = false;
        reportSection.append(detailHeader(job));

        if (job.status === 'queued' || job.status === 'running') {
          reportSection.append(el('p', 'ark-gardener-progress',
            job.status === 'queued'
              ? '作业已排队，轮到时开始整理。'
              : '正在整理，写入会在完成后合成一个可撤销快照。'));
          return;
        }
        if (job.status === 'failed' || job.status === 'interrupted') {
          reportSection.append(el('p', 'ark-gardener-failed', job.error || '作业失败，没有原因记录。'));
          if (job.result_text) reportSection.append(el('pre', 'ark-gardener-raw', job.result_text));
          const actions = el('div', 'ark-gardener-cluster-actions');
          actions.append(rerunButton(job, '用相同输入重跑', 'ark-gardener-btn ark-gardener-run'));
          reportSection.append(actions);
          return;
        }
        if (!job.report_is_valid || !job.report) {
          reportSection.append(renderInvalidReport(job));
          return;
        }

        const created = job.report.created || [];
        const modified = job.report.modified || [];
        const notesBlock = el('div', 'ark-gardener-block');
        notesBlock.append(el('h4', 'ark-gardener-group-head', `产出笔记 · ${created.length + modified.length} 篇`));
        if (!created.length && !modified.length) {
          notesBlock.append(el('p', 'ark-gardener-empty', '这次整理没有写入任何笔记。'));
        } else {
          const list = el('div', 'ark-gardener-note-list');
          for (const note of created) list.append(noteRow(note.path, note.sources || [], '新建'));
          for (const note of modified) list.append(noteRow(note.path, note.sources || [], '修改'));
          notesBlock.append(list);
        }
        reportSection.append(notesBlock, renderDeletions(job));
      }

      /* ------------------------------------------------- ticket 05: deletions -- */
      function renderInvalidReport(job) {
        const wrap = el('div', 'ark-gardener-invalid-report');
        wrap.append(el('p', 'ark-gardener-invalid', INVALID_SENTENCE));
        if (job.result_text) wrap.append(el('pre', 'ark-gardener-raw', job.result_text));
        return wrap;
      }

      function renderDeletions(job) {
        const wrap = el('div', 'ark-gardener-deletions');
        const rows = job.report && Array.isArray(job.report.deletions) ? job.report.deletions : [];
        const executed = job.execution !== null && job.execution !== undefined;

        const paths = rows.map(row => row.path);
        if (executed) {
          tickedDeletions.delete(job.id);
        } else {
          const kept = new Set([...(tickedDeletions.get(job.id) || new Set())].filter(path => paths.includes(path)));
          if (kept.size) tickedDeletions.set(job.id, kept);
          else tickedDeletions.delete(job.id);
        }
        const ticked = () => tickedDeletions.get(job.id) || new Set();

        const delHead = el('div', 'ark-gardener-block-head');
        delHead.append(el('h4', 'ark-gardener-group-head', `删除建议 · ${rows.length} 条`));
        if (!executed && rows.length > 0) {
          const allChecked = rows.every(r => ticked().has(r.path));
          const toggleAll = btn('ark-gardener-link-toggle', allChecked ? '取消全选' : '全选');
          toggleAll.onclick = () => {
            const next = new Set();
            if (!allChecked) rows.forEach(r => next.add(r.path));
            if (next.size) tickedDeletions.set(job.id, next);
            else tickedDeletions.delete(job.id);
            renderReport();
          };
          delHead.append(toggleAll);
        }
        wrap.append(delHead);

        if (!rows.length) {
          wrap.append(el('p', 'ark-gardener-empty', '这次整理没有删除建议。'));
          return wrap;
        }

        const list = el('div', 'ark-gardener-deletion-list');
        const boxes = new Map();
        for (const row of rows) {
          const entryNode = el('div', 'ark-gardener-deletion');
          if (executed) {
            const tag = el('span', `ark-gardener-outcome${row.outcome === '已删除' ? ' deleted' : ''}`, row.outcome || '未选');
            entryNode.append(tag);
          } else {
            const box = el('input', 'ark-gardener-deletion-pick');
            box.type = 'checkbox';
            box.checked = ticked().has(row.path);
            box.setAttribute('aria-label', `删除 ${row.path}`);
            box.dataset.path = row.path;
            boxes.set(row.path, box);
            entryNode.append(box);
          }
          const body = el('div', 'ark-gardener-deletion-body');
          const top = el('div', 'ark-gardener-deletion-top');
          const open = btn('ark-gardener-note-path', row.path);
          open.title = '在 Obsidian 中打开被删除的来源';
          open.onclick = () => ctx.openNote(row.path);
          const absorber = btn('ark-gardener-absorber', `→ 并入 ${row.absorbed_by}`);
          absorber.title = '在 Obsidian 中打开吸收它的成熟笔记';
          absorber.onclick = () => ctx.openNote(row.absorbed_by);
          top.append(open, absorber);
          body.append(top, el('p', 'ark-gardener-deletion-reason', row.reason));
          entryNode.append(body);
          list.append(entryNode);
        }
        wrap.append(list);

        if (executed) {
          wrap.append(el('p', 'ark-gardener-hint', '这次执行已经记录，重复点执行不会再次删除。'));
          return wrap;
        }

        const actions = el('div', 'ark-gardener-actions');
        const chosenPaths = () => paths.filter(path => ticked().has(path));
        const summary = el('span', 'ark-gardener-decision-summary');
        const runBtn = btn('ark-gardener-btn ark-gardener-delete-run', '执行删除');
        const delProblem = el('p', 'ark-gardener-problem');
        const sync = () => {
          const count = chosenPaths().length;
          runBtn.disabled = count === 0;
          runBtn.textContent = count ? `执行删除 (${count})` : '执行删除';
          summary.textContent = count
            ? `已勾选 ${count} 篇，执行后将生成单一可撤销快照`
            : '勾选要清理的来源笔记，删除始终由你决定';
        };
        for (const [path, box] of boxes) {
          box.onchange = () => {
            const next = new Set(ticked());
            if (box.checked) next.add(path);
            else next.delete(path);
            if (next.size) tickedDeletions.set(job.id, next);
            else tickedDeletions.delete(job.id);
            sync();
          };
        }
        sync();
        runBtn.onclick = () => {
          const selected = chosenPaths();
          if (!selected.length) return;
          runBtn.disabled = true;
          delProblem.textContent = '';
          ctx.request('/delete', {
            method: 'POST',
            headers: JSON_HEADERS,
            body: JSON.stringify({ job: job.id, selected }),
          }).then(() => {
            if (!disposed) void load();
          }).catch(error => {
            if (!disposed) {
              delProblem.textContent = `执行失败：${error.message}`;
              runBtn.disabled = false;
            }
          });
        };
        actions.append(summary, runBtn, delProblem);
        wrap.append(actions);
        return wrap;
      }

      /* ------------------------------------------------------- ticket 06: plan -- */
      function visiblePlan() {
        const current = picked ? jobs.find(item => item.id === picked) : null;
        if (current && current.kind === 'plan') return current;
        return null;
      }

      function clusterKey(jobId, index) {
        return `${jobId}:${index}`;
      }

      function clusterNotes(job, cluster, index) {
        const key = clusterKey(job.id, index);
        const dropped = clusterDrops.get(key) || new Set();
        const added = clusterAdds.get(key) || [];
        const kept = (cluster.notes || []).filter(path => !dropped.has(path));
        for (const path of added) if (!kept.includes(path)) kept.push(path);
        return kept;
      }

      function notePick(path, checked, onToggle) {
        const row = el('div', 'ark-gardener-source');
        const box = el('input');
        box.type = 'checkbox';
        box.checked = checked;
        box.onchange = () => onToggle(box.checked);
        const label = el('label', 'ark-gardener-source-label');
        label.append(el('span', 'ark-gardener-source-path', path));
        label.onclick = () => { box.click(); };
        const open = btn('ark-gardener-source-pick', '打开');
        open.title = '在 Obsidian 中打开';
        open.onclick = () => ctx.openNote(path);
        row.append(box, label, open);
        return row;
      }

      function renderCluster(job, cluster, index) {
        const key = clusterKey(job.id, index);
        const wrap = el('article', 'ark-gardener-cluster');
        wrap.dataset.cluster = String(index);

        const drawn = clusterNotes(job, cluster, index);
        const cHead = el('div', 'ark-gardener-cluster-head');
        cHead.append(
          el('span', 'ark-gardener-cluster-idx', String(index + 1).padStart(2, '0')),
          el('h4', 'ark-gardener-cluster-name', cluster.name),
          el('span', 'ark-gardener-cluster-count', `${drawn.length} 篇`),
        );
        wrap.append(cHead, el('p', 'ark-gardener-cluster-desc', cluster.description));

        const list = el('div', 'ark-gardener-sources');
        for (const path of drawn) {
          list.append(notePick(path, !(clusterDrops.get(key) || new Set()).has(path), checked => {
            const dropped = clusterDrops.get(key) || new Set();
            if (checked) dropped.delete(path);
            else dropped.add(path);
            clusterDrops.set(key, dropped);
            const added = (clusterAdds.get(key) || []).filter(item => item !== path);
            clusterAdds.set(key, added);
            renderPlan();
          }));
        }
        if (!drawn.length) {
          list.append(el('p', 'ark-gardener-empty', '这一簇已经没有笔记了，可在下方补充路径或丢弃。'));
        }
        wrap.append(list);

        const addRow = el('div', 'ark-gardener-cluster-add-row');
        const addInput = el('input', 'ark-gardener-input ark-gardener-input-sm');
        addInput.type = 'text';
        addInput.placeholder = '补充一篇笔记的路径';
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
        const keep = btn('ark-gardener-btn ark-gardener-cluster-keep', '确认并开始整理');
        keep.onclick = () => { void confirmCluster(job, cluster, index, keep); };
        const drop = btn('ark-gardener-btn ark-gardener-ghost ark-gardener-cluster-drop', '丢弃');
        drop.onclick = () => { discarded.add(key); renderPlan(); };
        const clusterProblem = el('p', 'ark-gardener-problem ark-gardener-cluster-problem');
        row.append(keep, drop, clusterProblem);
        wrap.append(row);
        return wrap;
      }

      async function confirmCluster(job, cluster, index, button) {
        const key = clusterKey(job.id, index);
        const paths = clusterNotes(job, cluster, index);
        const clusterProblem = clustersBox.querySelector(
          `.ark-gardener-cluster[data-cluster="${index}"] .ark-gardener-cluster-problem`,
        );
        if (!paths.length) {
          if (clusterProblem) clusterProblem.textContent = '这一簇没有勾选任何笔记。';
          return;
        }
        button.disabled = true;
        if (clusterProblem) clusterProblem.textContent = '';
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
          discarded.add(key);
          await load();
        } catch (error) {
          if (!disposed && clusterProblem) clusterProblem.textContent = `提交失败：${error.message}`;
        } finally {
          if (!disposed) button.disabled = false;
        }
      }

      function renderPlan() {
        clustersBox.replaceChildren();
        const prevHead = planSection.querySelector('.ark-gardener-detail-head');
        if (prevHead) prevHead.remove();
        const prevState = planSection.querySelectorAll(':scope > p, :scope > pre, :scope > .ark-gardener-cluster-actions');
        for (const n of prevState) n.remove();

        const job = visiblePlan();
        if (!job) {
          planSection.hidden = true;
          return;
        }
        planSection.hidden = false;
        planSection.insertBefore(detailHeader(job), clustersBox);

        if (job.status === 'queued' || job.status === 'running') {
          clustersBox.append(el('p', 'ark-gardener-progress',
            job.status === 'queued'
              ? '规划已排队，轮到时开始。'
              : '正在读元数据、分组，规划不写任何笔记。'));
          return;
        }
        if (job.status === 'failed' || job.status === 'interrupted') {
          clustersBox.append(el('p', 'ark-gardener-failed', job.error || '作业失败，没有原因记录。'));
          if (job.result_text) clustersBox.append(el('pre', 'ark-gardener-raw', job.result_text));
          const actions = el('div', 'ark-gardener-cluster-actions');
          actions.append(rerunButton(job, '用相同输入重跑', 'ark-gardener-btn ark-gardener-run'));
          clustersBox.append(actions);
          return;
        }
        if (!job.plan_is_valid) {
          clustersBox.append(el('p', 'ark-gardener-invalid', '规划格式无效，没有可确认的主题簇'));
          if (job.result_text) clustersBox.append(el('pre', 'ark-gardener-raw', job.result_text));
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
        for (const b of [run, runTag, runPaths]) b.disabled = true;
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
          if (!disposed) problem.textContent = `提交失败：${error.message}`;
        } finally {
          if (!disposed) for (const b of [run, runTag, runPaths]) b.disabled = false;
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
          if (!disposed) problem.textContent = `规划提交失败：${error.message}`;
        } finally {
          if (!disposed) for (const button of buttons) button.disabled = false;
        }
      }

      toggleComposer.onclick = () => { composerOpen = !composerOpen; renderEntryPanels(); };
      synTab.onclick = () => { mode = 'synthesize'; renderEntryPanels(); };
      planTab.onclick = () => { mode = 'plan'; renderEntryPanels(); };
      mergeToggle.onclick = () => { mergeOpen = !mergeOpen; renderEntryPanels(); };
      pathsSearch.oninput = () => { candidateFilter = pathsSearch.value; renderCandidates(); };

      run.onclick = () => { void submit(); };
      runTag.onclick = () => { void submit(); };
      runPaths.onclick = () => { void submit(); };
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

      function revealJob(jobId) {
        revealTarget = null;
        picked = jobId;
        const job = jobs.find(item => item.id === jobId);
        renderJobs();
        if (job) {
          renderReport();
          renderPlan();
        }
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
        if (view.onReveal === revealJob) view.onReveal = null;
        if (pollTimer) clearTimeout(pollTimer);
        pollTimer = null;
        toggleComposer.onclick = null;
        synTab.onclick = null;
        planTab.onclick = null;
        mergeToggle.onclick = null;
        pathsSearch.oninput = null;
        run.onclick = null;
        runTag.onclick = null;
        runPaths.onclick = null;
        refresh.onclick = null;
        pathsLoad.onclick = null;
        planRun.onclick = null;
        planVault.onclick = null;
        planInput.onkeydown = null;
        for (const input of [folderInput, tagInput, targetInput]) input.onkeydown = null;
        for (const button of Object.values(entryButtons)) button.onclick = null;
        for (const button of Object.values(filterButtons)) button.onclick = null;
        container.classList.remove('ark-gardener-view');
      };
    },
  };

  return ctx.registerView(view);
}
