// Standalone ES module served only while this trusted Ark plugin is enabled.
// Every color, font, radius and spacing value comes from the Ark shell tokens
// (--ark-*) so the page follows the user's Obsidian theme; no collect rules live
// in the shell's styles.css (same contract as plugins/tasks/view.js).

const VIEW_CSS = `
.ark-collect-view{display:flex;flex-direction:column;gap:var(--ark-space-4);color:var(--ark-text);font-size:var(--ark-text-base)}
.ark-collect-view :focus-visible{outline:2px solid var(--ark-accent)}

.ark-collect-toolbar{display:flex;align-items:center;gap:var(--ark-space-2);flex-wrap:wrap}
.ark-collect-title{font-size:var(--ark-text-md);font-weight:600;margin:0}

/* submit form: one link plus an optional title; Enter submits like the tasks form */
.ark-collect-form{display:flex;flex-direction:column;gap:var(--ark-space-2);border:1px solid var(--ark-border);border-radius:var(--ark-radius-lg);background:var(--ark-bg-sunken);padding:var(--ark-space-4)}
.ark-collect-form-row{display:flex;gap:var(--ark-space-2);flex-wrap:wrap}
.ark-collect-url{flex:1;min-width:240px;background:var(--ark-bg);color:var(--ark-text);border:1px solid var(--ark-border);border-radius:var(--ark-radius);padding:var(--ark-space-2);font:inherit;font-family:var(--ark-font-mono);font-size:var(--ark-text-sm)}
.ark-collect-input-title{width:220px;background:var(--ark-bg);color:var(--ark-text);border:1px solid var(--ark-border);border-radius:var(--ark-radius);padding:var(--ark-space-2);font:inherit;font-size:var(--ark-text-sm)}
.ark-collect-url:focus,.ark-collect-input-title:focus{outline:none;border-color:var(--ark-accent);box-shadow:0 0 0 2px color-mix(in srgb,var(--ark-accent) 25%,transparent)}
.ark-collect-actions{display:flex;justify-content:flex-end;gap:var(--ark-space-2)}
.ark-collect-btn{border:1px solid var(--ark-border);background:var(--ark-bg-sunken);color:var(--ark-text);border-radius:var(--ark-radius);padding:var(--ark-space-1) var(--ark-space-3);font-size:var(--ark-text-base);font-family:var(--ark-font);cursor:pointer;transition:all var(--ark-motion)}
.ark-collect-btn:hover{border-color:var(--ark-text-faint)}
.ark-collect-btn:disabled{opacity:.6;cursor:default}
.ark-collect-btn:disabled:hover{border-color:var(--ark-border)}
.ark-collect-btn-primary{background:var(--ark-accent);border-color:var(--ark-accent);color:var(--ark-accent-text);font-weight:600}
.ark-collect-btn-primary:hover{background:color-mix(in srgb,var(--ark-accent) 85%,var(--ark-text))}
.ark-collect-hint{margin:0;color:var(--ark-text-faint);font-size:var(--ark-text-xs)}

/* feedback lines: problem (red) and notice (located record) are mutually exclusive */
.ark-collect-problem{margin:0;color:var(--ark-danger);font-size:var(--ark-text-sm)}
.ark-collect-notice{margin:0;color:var(--ark-ok);font-size:var(--ark-text-sm)}
.ark-collect-problem:empty,.ark-collect-notice:empty{display:none}

/* filter row: search plus the select filters share one wrapping row; selects dress
   like buttons so the toolbar reads as one control group */
.ark-collect-filters{display:flex;align-items:center;gap:var(--ark-space-2);flex-wrap:wrap}
.ark-collect-search{flex:1;min-width:180px;background:var(--ark-bg);color:var(--ark-text);border:1px solid var(--ark-border);border-radius:var(--ark-radius);padding:var(--ark-space-1) var(--ark-space-2);font:inherit;font-size:var(--ark-text-sm)}
.ark-collect-search:focus{outline:none;border-color:var(--ark-accent);box-shadow:0 0 0 2px color-mix(in srgb,var(--ark-accent) 25%,transparent)}
.ark-collect-select{border:1px solid var(--ark-border);background:var(--ark-bg);color:var(--ark-text);border-radius:var(--ark-radius);padding:var(--ark-space-1) var(--ark-space-2);font:inherit;font-size:var(--ark-text-sm);cursor:pointer}

/* entry list */
.ark-collect-list{display:flex;flex-direction:column;gap:var(--ark-space-2)}
.ark-collect-empty,.ark-collect-loading{margin:0;color:var(--ark-text-faint)}
.ark-collect-nomatch{margin:0;color:var(--ark-warn)}

/* two-column workspace: list (with its filters) left, detail right. Column widths are
   an explicit layout exemption, like the tasks board's grid tracks. The detail sticks
   to the scroll container's top so it stays readable while the list scrolls. */
.ark-collect-body{display:grid;grid-template-columns:minmax(0,1fr) minmax(280px,380px);gap:var(--ark-space-4);align-items:start}
.ark-collect-main{display:flex;flex-direction:column;gap:var(--ark-space-3);min-width:0}
.ark-collect-detail{position:sticky;top:0;border:1px solid var(--ark-border);border-radius:var(--ark-radius-lg);background:var(--ark-bg-sunken);padding:var(--ark-space-4);display:flex;flex-direction:column;gap:var(--ark-space-2);min-width:0}
.ark-collect-detail-empty{margin:0;color:var(--ark-text-faint)}
.ark-collect-detail-meta{display:flex;align-items:center;gap:var(--ark-space-2);flex-wrap:wrap}
.ark-collect-detail-time{color:var(--ark-text-faint);font-size:var(--ark-text-xs);margin-left:auto}
.ark-collect-detail-title{font-size:var(--ark-text-md);font-weight:600;margin:0;overflow-wrap:anywhere}
.ark-collect-detail-url{color:var(--ark-accent);font-size:var(--ark-text-sm);overflow-wrap:anywhere}
.ark-collect-detail-summary-heading{margin:0;color:var(--ark-text-faint);font-size:var(--ark-text-xs)}
.ark-collect-detail-summary{margin:0;color:var(--ark-text);font-size:var(--ark-text-sm)}
.ark-collect-detail-error{margin:0;color:var(--ark-danger);font-size:var(--ark-text-sm);word-break:break-word}
.ark-collect-detail-pending{margin:0;color:var(--ark-warn);font-size:var(--ark-text-sm);word-break:break-word}
.ark-collect-detail-note{display:flex;align-items:center;gap:var(--ark-space-2);flex-wrap:wrap}
.ark-collect-detail-note-path{font-family:var(--ark-font-mono);font-size:var(--ark-text-xs);color:var(--ark-text-faint);word-break:break-all}
.ark-collect-card{border:1px solid var(--ark-border);border-radius:var(--ark-radius);padding:var(--ark-space-3);background:var(--ark-bg);display:flex;flex-direction:column;gap:var(--ark-space-2);cursor:pointer}
.ark-collect-card:focus-visible{outline:2px solid var(--ark-accent)}
.ark-collect-card-selected{border-color:var(--ark-accent);box-shadow:0 0 0 1px var(--ark-accent)}
.ark-collect-card-head{display:flex;align-items:center;gap:var(--ark-space-2);flex-wrap:wrap}
.ark-collect-card-title{font-weight:600;font-size:var(--ark-text-base);margin:0}
.ark-collect-card-time{color:var(--ark-text-faint);font-size:var(--ark-text-xs);margin-left:auto}
.ark-collect-badge{font-size:var(--ark-text-xs);border-radius:var(--ark-radius-pill);padding:0 var(--ark-space-2);border:1px solid var(--ark-border);color:var(--ark-text-muted);display:inline-flex;align-items:center}
.ark-collect-badge-pending{color:var(--ark-warn);border-color:color-mix(in srgb,var(--ark-warn) 45%,transparent);background:color-mix(in srgb,var(--ark-warn) 12%,transparent)}
.ark-collect-badge-processing{color:var(--ark-accent);border-color:color-mix(in srgb,var(--ark-accent) 45%,transparent)}
.ark-collect-badge-success{color:var(--ark-ok);border-color:color-mix(in srgb,var(--ark-ok) 45%,transparent)}
.ark-collect-badge-failed{color:var(--ark-danger);border-color:color-mix(in srgb,var(--ark-danger) 45%,transparent)}
.ark-collect-card-url{font-family:var(--ark-font-mono);font-size:var(--ark-text-xs);color:var(--ark-text-faint);word-break:break-all;margin:0}
.ark-collect-card-summary{margin:0;color:var(--ark-text);font-size:var(--ark-text-sm)}
.ark-collect-card-error{margin:0;color:var(--ark-danger);font-size:var(--ark-text-sm);word-break:break-word}
.ark-collect-card-pending{margin:0;color:var(--ark-warn);font-size:var(--ark-text-sm);word-break:break-word}
.ark-collect-card-actions{display:flex;align-items:center;gap:var(--ark-space-2);flex-wrap:wrap}
.ark-collect-card-link{color:var(--ark-accent);font-size:var(--ark-text-sm)}
.ark-collect-card-missing{color:var(--ark-text-faint);font-size:var(--ark-text-sm)}
/* lifecycle actions close the detail panel, mirroring the card action row */
.ark-collect-detail-actions{display:flex;align-items:center;gap:var(--ark-space-2);flex-wrap:wrap;border-top:1px solid var(--ark-border);padding-top:var(--ark-space-2)}
.ark-collect-problems{display:flex;flex-direction:column;gap:var(--ark-space-1)}
.ark-collect-problems p{margin:0;color:var(--ark-warn);font-size:var(--ark-text-xs)}
`;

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

function badge(className, text) {
  return el('span', 'ark-collect-badge' + (className ? ` ark-collect-badge-${className}` : ''), text);
}

function option(label, value) {
  // document.createElement, not the Option constructor: the module must not rely on
  // globals beyond `document` (jsdom loads it without window-level constructors)
  const node = document.createElement('option');
  node.value = value;
  node.textContent = label;
  return node;
}

const STATUS_LABELS = { pending: '待处理', processing: '处理中', success: '成功', failed: '失败' };
const SOURCE_LABELS = { article: '网页', bili: 'B 站' };
// issue 07: the lifecycle is the entry's own frontmatter key, answered on every record;
// the main list is the active view and archived/discarded get their own views
const LIFECYCLE_LABELS = { active: '主列表', archived: '已归档', discarded: '已丢弃' };

function formatTime(value) {
  const moment = new Date(value);
  return Number.isNaN(moment.getTime()) ? String(value) : moment.toLocaleString();
}

export function setup(ctx) {
  return ctx.registerView({
    id: 'list', label: '采集', icon: 'library',
    mount(container) {
      const style = el('style');
      style.textContent = VIEW_CSS;
      container.classList.add('ark-collect-view');

      const toolbar = el('div', 'ark-collect-toolbar');
      toolbar.append(el('h2', 'ark-collect-title', '采集列表'));

      /* submit form: the link is the only required input; a title is optional and the
         service derives one from the link when it is left blank */
      const form = el('div', 'ark-collect-form');
      const formRow = el('div', 'ark-collect-form-row');
      const urlInput = document.createElement('input');
      urlInput.className = 'ark-collect-url';
      urlInput.placeholder = '粘贴网页文章链接';
      urlInput.type = 'url';
      const titleInput = document.createElement('input');
      titleInput.className = 'ark-collect-input-title';
      titleInput.placeholder = '标题（可选，默认取自链接）';
      formRow.append(urlInput, titleInput);
      const actions = el('div', 'ark-collect-actions');
      const submitBtn = el('button', 'ark-collect-btn ark-collect-btn-primary ark-collect-submit', '提交链接');
      submitBtn.type = 'button';
      actions.append(submitBtn);
      form.append(formRow, actions, el('p', 'ark-collect-hint', '提交后立即采集：取回正文并生成一篇摘要笔记；B 站视频采集即将支持。'));

      const problem = el('p', 'ark-collect-problem');
      const notice = el('p', 'ark-collect-notice');
      const problemsBox = el('div', 'ark-collect-problems');

      /* filter row: the lifecycle select leads as the view switch (spec story 8 puts
         已归档/已丢弃 in the same breath as 所有条目 - views, not filter values), the query
         matches title/url/source, the selects narrow source and status, all combinable
         (AND); sorting switches between collection time and title */
      const filterRow = el('div', 'ark-collect-filters');
      const lifecycleSelect = document.createElement('select');
      lifecycleSelect.className = 'ark-collect-select ark-collect-lifecycle';
      lifecycleSelect.setAttribute('aria-label', '切换生命周期视图');
      for (const [value, label] of Object.entries(LIFECYCLE_LABELS)) {
        lifecycleSelect.append(option(label, value));
      }
      const searchInput = document.createElement('input');
      searchInput.className = 'ark-collect-search';
      searchInput.type = 'search';
      searchInput.placeholder = '搜索标题、来源或链接';
      searchInput.setAttribute('aria-label', '搜索采集条目');
      const sourceSelect = document.createElement('select');
      sourceSelect.className = 'ark-collect-select ark-collect-filter-source';
      sourceSelect.setAttribute('aria-label', '按来源筛选');
      for (const [value, label] of [['all', '全部来源'], ['article', '网页'], ['bili', 'B 站']]) {
        sourceSelect.append(option(label, value));
      }
      const statusSelect = document.createElement('select');
      statusSelect.className = 'ark-collect-select ark-collect-filter-status';
      statusSelect.setAttribute('aria-label', '按处理状态筛选');
      for (const [value, label] of [['all', '全部状态'], ...Object.entries(STATUS_LABELS)]) {
        statusSelect.append(option(label, value));
      }
      const sortSelect = document.createElement('select');
      sortSelect.className = 'ark-collect-select ark-collect-sort';
      sortSelect.setAttribute('aria-label', '排序方式');
      sortSelect.append(option('最新采集在前', 'newest'), option('按标题', 'title'));
      filterRow.append(lifecycleSelect, searchInput, sourceSelect, statusSelect, sortSelect);

      const list = el('div', 'ark-collect-list');
      list.replaceChildren(el('p', 'ark-collect-loading', '正在读取采集列表…'));
      const main = el('div', 'ark-collect-main');
      main.append(filterRow, list);
      const detail = el('aside', 'ark-collect-detail');
      detail.setAttribute('aria-label', '条目详情');
      const body = el('div', 'ark-collect-body');
      body.append(main, detail);

      container.append(style, toolbar, form, problem, notice, problemsBox, body);

      let disposed = false;
      let entries = [];
      // the single source of truth for what the user sees: presentation modes (issue 08's
      // list/cards switch) read the same filters and selection instead of owning copies
      const filters = { query: '', source: 'all', status: 'all', sort: 'newest' };
      // the lifecycle view is a sibling of the filters, not one of them: it decides which
      // part of the library is on the table, while search/source/status keep applying
      // inside every view; a stale service answer without the key still reads as active
      let lifecycleView = 'active';
      const lifecycleOf = entry => entry.lifecycle || 'active';
      let loaded = false;
      let selectedId = null;
      // issue 04: the one retry currently in flight, if any - the flight state is this
      // view's own (the PATCH answer is already terminal), and a second click while it
      // holds an id is a no-op instead of a second request
      let retryingId = null;

      function visibleEntries() {
        const query = filters.query.trim().toLowerCase();
        const list = entries.filter(entry => {
          if (lifecycleOf(entry) !== lifecycleView) return false;
          if (filters.source !== 'all' && entry.source !== filters.source) return false;
          if (filters.status !== 'all' && entry.status !== filters.status) return false;
          if (query) {
            // one haystack per entry: joining with newlines keeps a query from
            // spanning two fields and matching a title tail plus a url head
            const hay = [entry.title, entry.url, entry.source, SOURCE_LABELS[entry.source] || '']
              .join('\n').toLowerCase();
            if (!hay.includes(query)) return false;
          }
          return true;
        });
        return sortEntries(list);
      }

      function sortEntries(list) {
        const stamp = entry => {
          const time = new Date(entry.created_at);
          return Number.isNaN(time.getTime()) ? 0 : time.getTime();
        };
        if (filters.sort === 'title') {
          return list.sort((a, b) => String(a.title).localeCompare(String(b.title))
            || String(a.id).localeCompare(String(b.id)));
        }
        // newest collection time first, whatever order the service listed them in;
        // ties fall back to the id so the order is stable
        return list.sort((a, b) => stamp(b) - stamp(a) || String(a.id).localeCompare(String(b.id)));
      }

      function renderList(visible) {
        if (!entries.length) {
          // the empty library: the service answered and simply has nothing yet
          list.replaceChildren(el('p', 'ark-collect-empty', '没有采集条目。粘贴一个网页文章链接开始采集。'));
          return;
        }
        if (!entries.some(entry => lifecycleOf(entry) === lifecycleView)) {
          // the library has entries but this view's lifecycle has none: an active main
          // list may be fully archived or discarded, so say where to look
          const copy = lifecycleView === 'active'
            ? '主列表没有待整理的采集条目，已归档或已丢弃的条目可在对应视图找回。'
            : `没有${LIFECYCLE_LABELS[lifecycleView]}的采集条目。`;
          list.replaceChildren(el('p', 'ark-collect-empty', copy));
          return;
        }
        if (!visible.length) {
          // entries exist but none survives the current search/filters - a different
          // state from the empty library above, and from a read error below
          const reason = filters.query.trim()
            ? `没有匹配「${filters.query.trim()}」的条目`
            : '没有匹配当前筛选条件的条目';
          list.replaceChildren(el('p', 'ark-collect-nomatch', `${reason}，调整搜索或筛选条件再试。`));
          return;
        }
        list.replaceChildren(...visible.map(entry => {
          const card = el('article', 'ark-collect-card');
          if (entry.id === selectedId) card.classList.add('ark-collect-card-selected');
          // selecting a card is bound at creation time (the jsdom-safe form), and the
          // card's own buttons and links keep working without changing the selection
          card.tabIndex = 0;
          card.setAttribute('aria-label', entry.title);
          const select = () => {
            selectedId = entry.id;
            render();
          };
          card.onclick = event => {
            if (event.target && event.target.closest && event.target.closest('button, a')) return;
            select();
          };
          card.onkeydown = event => {
            if ((event.key === 'Enter' || event.key === ' ') && event.target === card) {
              event.preventDefault();
              select();
            }
          };
          const head = el('div', 'ark-collect-card-head');
          head.append(el('h3', 'ark-collect-card-title', entry.title),
            badge(entry.status, STATUS_LABELS[entry.status] || entry.status),
            badge(null, SOURCE_LABELS[entry.source] || entry.source),
            el('span', 'ark-collect-card-time', formatTime(entry.created_at)));
          card.append(head, el('p', 'ark-collect-card-url', entry.url));
          if (entry.status === 'failed' && entry.error) {
            // the service's concrete reason, never a fabricated summary
            card.append(el('p', 'ark-collect-card-error', `失败原因：${entry.error}`));
          } else if (entry.status === 'pending' && entry.error) {
            // an async wait (a started local transcription): the service's own message
            // says what is going on; the card claims neither a summary nor a note
            card.append(el('p', 'ark-collect-card-pending', entry.error));
          }
          if (entry.status === 'failed' || entry.status === 'pending') {
            // issue 04: the explicit retry, on the card for both failed and waiting records
            const actions = el('div', 'ark-collect-card-actions');
            actions.append(retryButton(entry));
            card.append(actions);
          }
          if (entry.status === 'success') {
            if (entry.summary) card.append(el('p', 'ark-collect-card-summary', entry.summary));
            const actions = el('div', 'ark-collect-card-actions');
            if (entry.note_path) {
              const open = btn('ark-collect-btn ark-collect-note-btn', '打开笔记');
              open.onclick = () => ctx.openNote(entry.note_path);
              actions.append(open);
            } else {
              // a success record whose note is gone keeps the entry and says so
              actions.append(el('span', 'ark-collect-card-missing', '摘要笔记缺失，无法打开'));
            }
            const link = document.createElement('a');
            link.className = 'ark-collect-card-link';
            link.href = entry.url; // the source's canonical link, served by the record
            link.target = '_blank';
            link.rel = 'noreferrer';
            link.textContent = '打开原文';
            actions.append(link);
            card.append(actions);
          }
          return card;
        }));
      }

      /* detail panel: always the entry the user can see selected; with no visible entry
         it says so instead of showing a stale record */
      function renderDetail(visible) {
        const entry = visible.find(item => item.id === selectedId) || null;
        if (!entry) {
          detail.replaceChildren(el('p', 'ark-collect-detail-empty', '没有选中的采集条目。在左侧选择一条，查看来源、状态与摘要。'));
          return;
        }
        const meta = el('div', 'ark-collect-detail-meta');
        meta.append(badge(entry.status, STATUS_LABELS[entry.status] || entry.status),
          badge(null, SOURCE_LABELS[entry.source] || entry.source),
          el('span', 'ark-collect-detail-time', `采集于 ${formatTime(entry.created_at)}`));
        if (lifecycleOf(entry) !== 'active') {
          // the lifecycle badge names the state the record sits in, next to the status
          meta.append(badge(null, LIFECYCLE_LABELS[lifecycleOf(entry)] || lifecycleOf(entry)));
        }
        const link = document.createElement('a');
        link.className = 'ark-collect-detail-url';
        link.href = entry.url;
        link.target = '_blank';
        link.rel = 'noreferrer';
        link.textContent = '打开原文 ↗';
        detail.replaceChildren(meta, el('h3', 'ark-collect-detail-title', entry.title), link);
        if (entry.status === 'failed' && entry.error) {
          // the service's concrete reason; a failed record never shows a summary here
          detail.append(el('p', 'ark-collect-detail-error', `失败原因：${entry.error}`));
        } else if (entry.status === 'pending' && entry.error) {
          // an async wait: the service's message verbatim, still no summary and no note
          detail.append(el('p', 'ark-collect-detail-pending', entry.error));
        } else if (entry.status === 'success') {
          if (entry.summary) {
            detail.append(el('p', 'ark-collect-detail-summary-heading', '摘要'),
              el('p', 'ark-collect-detail-summary', entry.summary));
          }
          const noteRow = el('div', 'ark-collect-detail-note');
          if (entry.note_path) {
            const open = btn('ark-collect-btn ark-collect-note-btn', '打开笔记');
            open.onclick = () => ctx.openNote(entry.note_path);
            noteRow.append(open, el('span', 'ark-collect-detail-note-path', entry.note_path));
          } else {
            // a success record whose note is gone keeps the entry and says so
            noteRow.append(el('span', 'ark-collect-card-missing', '摘要笔记缺失，无法打开'));
          }
          detail.append(noteRow);
        }
        detail.append(lifecycleActions(entry));
      }

      /* the retry button for a failed or waiting record: one PATCH re-runs the source's
         own pipeline on the original entry, the answer is terminal, and while this id's
         retry is in flight the button disables itself into 重试中… instead of faking a
         local state change; a success entry needs no retry and gets none */
      function retryButton(entry) {
        const flying = entry.id === retryingId;
        const node = btn('ark-collect-btn ark-collect-retry-btn', flying ? '重试中…' : '重试');
        node.disabled = flying || Boolean(retryingId);
        node.onclick = () => retryEntry(entry.id);
        return node;
      }

      /* lifecycle actions close the panel: an active entry can be archived or discarded,
         an archived or discarded one can only be restored - restoring is the explicit
         undo, and neither state ever offers a delete (that is out of scope by design) */
      function lifecycleActions(entry) {
        const row = el('div', 'ark-collect-detail-actions');
        const busy = entry.id === retryingId;
        const act = (action, label, className) => {
          const node = btn(`ark-collect-btn ark-collect-action-${className}`, label);
          node.onclick = () => changeLifecycle(entry.id, action);
          node.disabled = busy; // one request at a time touches the same record
          return node;
        };
        if (entry.status === 'failed' || entry.status === 'pending') {
          row.append(retryButton(entry));
        }
        if (lifecycleOf(entry) === 'active') {
          row.append(act('archive', '归档', 'archive'), act('discard', '丢弃', 'discard'));
        } else {
          row.append(act('restore', '恢复', 'restore'));
        }
        return row;
      }

      async function retryEntry(id) {
        if (disposed || retryingId) return;
        problem.textContent = '';
        notice.textContent = '';
        retryingId = id;
        render(); // the flight state, before anything is claimed of the user's data
        try {
          const result = await ctx.request('/entries', {
            method: 'PATCH',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ id, action: 'retry' }),
          });
          if (disposed) return;
          retryingId = null;
          if (result && result.transcribing) {
            // the recorded transcription job is still running: nothing changed, the
            // answer says so, and the pending record stays exactly as the service keeps it
            notice.textContent = '本地转写仍在进行，完成后再来重试生成摘要。';
          }
          await load(); // the service's terminal answer is what the view shows
        } catch (error) {
          // a refused or failed request keeps the record as it was and shows the reason
          if (!disposed) problem.textContent = `重试失败：${error.message}`;
        } finally {
          if (disposed) return;
          retryingId = null;
          render();
        }
      }

      async function changeLifecycle(id, action) {
        if (disposed) return;
        problem.textContent = '';
        const labels = { archive: '归档', discard: '丢弃', restore: '恢复' };
        try {
          // one PATCH moves the one frontmatter key; nothing is mutated locally, so a
          // failed request leaves the record exactly where it was
          await ctx.request('/entries', {
            method: 'PATCH',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ id, action }),
          });
          if (disposed) return;
          await load(); // the service's persisted answer is what the view shows
        } catch (error) {
          if (!disposed) problem.textContent = `${labels[action]}失败：${error.message}`;
        }
      }

      function render() {
        const visible = visibleEntries();
        if (!loaded) return; // still loading (or a failed read): keep the placeholder
        // selection semantics: keep the selected entry while it stays visible, otherwise
        // move to the first visible one, or none when the visible set is empty
        if (!visible.some(entry => entry.id === selectedId)) {
          selectedId = visible.length ? visible[0].id : null;
        }
        renderList(visible);
        renderDetail(visible);
      }

      async function load() {
        let result;
        try {
          result = await ctx.request('/entries');
        } catch (error) {
          // a failed reload keeps whatever is already on screen; the reason stays visible
          if (!disposed) problem.textContent = `采集列表读取失败：${error.message}`;
          return;
        }
        if (disposed) return;
        problem.textContent = '';
        entries = result.entries || [];
        loaded = true;
        problemsBox.replaceChildren(...(result.problems || []).map(issue => el('p', null, `${issue.path}：${issue.error}`)));
        render();
      }

      async function submit() {
        if (disposed || submitBtn.disabled) return;
        problem.textContent = '';
        notice.textContent = '';
        // one POST runs the whole pipeline (fetch, summarize, note write), so the button
        // says so instead of looking idle
        submitBtn.disabled = true;
        submitBtn.textContent = '采集中…';
        try {
          // every key always rides: null means "no title", like the tasks form
          const result = await ctx.request('/entries', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ url: urlInput.value, title: titleInput.value || null }),
          });
          if (disposed) return;
          urlInput.value = '';
          titleInput.value = '';
          if (result.created === false) {
            // located, not created: state exactly what exists and that no summary is there yet
            const located = result.entry || {};
            const status = STATUS_LABELS[located.status] || located.status || '';
            const lifecycle = lifecycleOf(located);
            let message = `已存在相同来源的采集条目，已定位到原记录（${status}）` +
              (located.status === 'pending' ? '，尚未生成摘要' : '');
            if (loaded && located.id) {
              // the spec's promise: a record outside the main list is shown in its own
              // lifecycle view - switch there and select it; restoring stays an explicit
              // action and is never triggered by a resubmission
              let switched = false;
              if (lifecycle !== lifecycleView) {
                lifecycleView = lifecycle;
                lifecycleSelect.value = lifecycle;
                switched = true;
              }
              if (!visibleEntries().some(entry => entry.id === located.id)) {
                // still hidden inside its view: clear exactly the obstructing filters,
                // as before, so the record is visible again
                filters.query = '';
                filters.source = 'all';
                filters.status = 'all';
                searchInput.value = '';
                sourceSelect.value = 'all';
                statusSelect.value = 'all';
                message += switched ? `，已切换到${LIFECYCLE_LABELS[lifecycle]}视图并清除搜索与筛选条件`
                  : '，已清除搜索与筛选条件';
              } else if (switched) {
                message += `，已切换到${LIFECYCLE_LABELS[lifecycle]}视图`;
              }
              if (switched && lifecycle !== 'active') message += '（未恢复）';
              selectedId = located.id;
            }
            notice.textContent = message;
          } else if (result.entry && result.entry.id) {
            selectedId = result.entry.id; // a fresh record is what the user came to see
          }
          await load();
        } catch (error) {
          if (!disposed) problem.textContent = `提交失败：${error.message}`; // the entered values stay
        } finally {
          if (!disposed) {
            submitBtn.disabled = false;
            submitBtn.textContent = '提交链接';
          }
        }
      }

      submitBtn.onclick = submit;
      form.onkeydown = event => {
        if (event.key === 'Enter' && event.target && event.target.tagName === 'INPUT') {
          event.preventDefault();
          submit();
        }
      };
      searchInput.oninput = () => {
        filters.query = searchInput.value;
        render();
      };
      lifecycleSelect.onchange = () => {
        lifecycleView = lifecycleSelect.value;
        render();
      };
      sourceSelect.onchange = () => {
        filters.source = sourceSelect.value;
        render();
      };
      statusSelect.onchange = () => {
        filters.status = statusSelect.value;
        render();
      };
      sortSelect.onchange = () => {
        filters.sort = sortSelect.value;
        render();
      };

      void load();
      return () => {
        disposed = true;
        submitBtn.onclick = null;
        form.onkeydown = null;
        lifecycleSelect.onchange = null;
        searchInput.oninput = null;
        sourceSelect.onchange = null;
        statusSelect.onchange = null;
        sortSelect.onchange = null;
      };
    },
  });
}
