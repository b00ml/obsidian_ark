// Standalone ES module served only while this trusted Ark plugin is enabled.
// Every color, font, radius and spacing value comes from the Ark shell tokens
// (--ark-*) so the page follows the user's Obsidian theme; no collect rules live
// in the shell's styles.css (same contract as plugins/tasks/view.js).

const VIEW_CSS = `
.ark-collect-view{display:flex;flex-direction:column;gap:var(--ark-space-4);color:var(--ark-text);font-size:var(--ark-text-base)}
/* issue 08: the view is its own query container - an Obsidian panel is not the window,
   so the narrow breakpoint keys off the panel's real width, not a media query */
.ark-collect-view{container-type:inline-size}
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

/* issue 08: the list/cards switch - a two-button segmented group beside the sort select */
.ark-collect-view-toggle{display:inline-flex;border:1px solid var(--ark-border);border-radius:var(--ark-radius);overflow:hidden}
.ark-collect-view-toggle .ark-collect-btn{border:0;border-radius:0;background:var(--ark-bg);padding:var(--ark-space-1) var(--ark-space-2)}
.ark-collect-view-toggle .ark-collect-btn + .ark-collect-btn{border-left:1px solid var(--ark-border)}
.ark-collect-btn-mode-active{background:var(--ark-bg-sunken);color:var(--ark-accent);font-weight:600}

/* issue 08 list mode: one dense row per entry - title, status, source, time and the
   organizing badges. The selection highlight is the same .ark-collect-card-selected
   class the cards use, so the selection reads identically in both modes. */
.ark-collect-row{display:flex;align-items:center;gap:var(--ark-space-2);flex-wrap:wrap;border:1px solid var(--ark-border);border-radius:var(--ark-radius);padding:var(--ark-space-2) var(--ark-space-3);background:var(--ark-bg);cursor:pointer;min-width:0}
.ark-collect-row:focus-visible{outline:2px solid var(--ark-accent)}
.ark-collect-row-title{font-weight:600;font-size:var(--ark-text-sm);margin:0;min-width:0;flex:1 1 auto;overflow-wrap:anywhere}
.ark-collect-row-time{color:var(--ark-text-faint);font-size:var(--ark-text-xs);margin-left:auto}

/* issue 06 category management: an inline panel under the filter row (no overlay -
   position:fixed inside the view container is a jsdom blind spot), one row per category */
.ark-collect-category-manage{display:flex;flex-direction:column;gap:var(--ark-space-2);border:1px solid var(--ark-border);border-radius:var(--ark-radius);background:var(--ark-bg);padding:var(--ark-space-3)}
.ark-collect-category-rows{display:flex;flex-direction:column;gap:var(--ark-space-1)}
.ark-collect-category-row{display:flex;align-items:center;gap:var(--ark-space-2)}
.ark-collect-category-name{flex:1;overflow-wrap:anywhere}
.ark-collect-new-category{display:flex;gap:var(--ark-space-2)}
.ark-collect-category-new-input,.ark-collect-category-rename-input{flex:1;min-width:120px;background:var(--ark-bg);color:var(--ark-text);border:1px solid var(--ark-border);border-radius:var(--ark-radius);padding:var(--ark-space-1) var(--ark-space-2);font:inherit;font-size:var(--ark-text-sm)}
.ark-collect-category-new-input:focus,.ark-collect-category-rename-input:focus{outline:none;border-color:var(--ark-accent)}

/* issue 06 organizing editor in the detail panel: one category select, tag chips with
   per-tag remove buttons and an add-input; bound at creation time like every other row */
.ark-collect-detail-organize{display:flex;flex-direction:column;gap:var(--ark-space-2);border-top:1px solid var(--ark-border);padding-top:var(--ark-space-2)}
.ark-collect-detail-category-row,.ark-collect-detail-tags-row{display:flex;align-items:center;gap:var(--ark-space-2);flex-wrap:wrap}
.ark-collect-detail-field-label{color:var(--ark-text-faint);font-size:var(--ark-text-xs)}
.ark-collect-detail-tags{display:flex;gap:var(--ark-space-1);flex-wrap:wrap;flex:1;min-width:0}
.ark-collect-detail-tag{display:inline-flex;align-items:center;gap:2px;border:1px solid var(--ark-border);border-radius:var(--ark-radius-pill);padding:0 var(--ark-space-2);font-size:var(--ark-text-xs);color:var(--ark-text-muted)}
.ark-collect-tag-remove{border:0;background:none;color:var(--ark-text-faint);cursor:pointer;padding:0;font-size:var(--ark-text-sm);line-height:1}
.ark-collect-tag-remove:hover{color:var(--ark-danger)}
.ark-collect-tag-input{width:110px;background:var(--ark-bg);color:var(--ark-text);border:1px solid var(--ark-border);border-radius:var(--ark-radius);padding:var(--ark-space-1) var(--ark-space-2);font:inherit;font-size:var(--ark-text-sm)}
.ark-collect-tag-input:focus{outline:none;border-color:var(--ark-accent)}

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
/* the narrow detail layer's close affordance: display:none in the two-column layout,
   where the detail is a permanent column with nothing to close (flipped by the
   container query below) */
.ark-collect-detail-close{display:none}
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
.ark-collect-badge{font-size:var(--ark-text-xs);border-radius:var(--ark-radius-pill);padding:0 var(--ark-space-2);border:1px solid var(--ark-border);color:var(--ark-text-muted);display:inline-flex;align-items:center;overflow-wrap:anywhere}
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

/* ------- narrow container (issue 08) ------- */
/* The two-column body collapses to one column when the view container itself is
   narrow - an Obsidian panel can be narrow inside a wide window, so the breakpoint
   keys off the container's real width, not a media query. The detail column becomes
   a closeable layer over the list region: the flag class on the view root (set by
   user selection, cleared by the close button or Escape) swaps the list region and
   the detail in place. The layer stays in flow on purpose - no position:fixed, so
   no transform-ancestor or overflow-clip blind spot. jsdom computes neither
   container queries nor layout: tests assert classes and structure, the visual
   breakpoints are verified on a real host (spec Testing Decisions). */
@container (max-width:719px){
  .ark-collect-body{grid-template-columns:minmax(0,1fr)}
  .ark-collect-detail{display:none}
  .ark-collect-detail-open .ark-collect-detail{display:flex}
  .ark-collect-detail-open .ark-collect-main{display:none}
  .ark-collect-detail-close{display:inline-flex}
}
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
      // issue 06: the category filter's no-filter value is the empty string - the value
      // space must not collide with a real category name, because `all` itself is a
      // legal category: picking it filters to that category, 「所有分类」 filters to none
      const categorySelect = document.createElement('select');
      categorySelect.className = 'ark-collect-select ark-collect-filter-category';
      categorySelect.setAttribute('aria-label', '按分类筛选');
      categorySelect.append(option('所有分类', ''));
      const tagInput = document.createElement('input');
      tagInput.className = 'ark-collect-search ark-collect-filter-tag';
      tagInput.type = 'search';
      tagInput.placeholder = '按标签筛选（逗号分隔）';
      tagInput.setAttribute('aria-label', '按标签筛选采集条目');
      const sortSelect = document.createElement('select');
      sortSelect.className = 'ark-collect-select ark-collect-sort';
      sortSelect.setAttribute('aria-label', '排序方式');
      sortSelect.append(option('最新采集在前', 'newest'), option('按标题', 'title'));
      /* issue 08: the list/cards presentation switch. Both renderers read the same
         filters and selection - this control only picks the renderer, so it never
         touches the filter state (the buttons' pressed state syncs in render) */
      const modeGroup = el('div', 'ark-collect-view-toggle');
      modeGroup.setAttribute('role', 'group');
      modeGroup.setAttribute('aria-label', '浏览布局');
      const listModeBtn = btn('ark-collect-btn ark-collect-mode-list', '列表');
      listModeBtn.setAttribute('aria-pressed', 'false');
      const cardsModeBtn = btn('ark-collect-btn ark-collect-mode-cards', '卡片');
      cardsModeBtn.setAttribute('aria-pressed', 'true');
      modeGroup.append(listModeBtn, cardsModeBtn);
      const manageBtn = btn('ark-collect-btn ark-collect-manage-btn', '管理分类');
      filterRow.append(lifecycleSelect, searchInput, sourceSelect, statusSelect, categorySelect,
        tagInput, sortSelect, modeGroup, manageBtn);

      // the inline management panel for the category vocabulary itself
      const managePanel = el('div', 'ark-collect-category-manage');
      managePanel.hidden = true;

      const list = el('div', 'ark-collect-list');
      list.replaceChildren(el('p', 'ark-collect-loading', '正在读取采集列表…'));
      const main = el('div', 'ark-collect-main');
      main.append(filterRow, managePanel, list);
      const detail = el('aside', 'ark-collect-detail');
      detail.setAttribute('aria-label', '条目详情');
      // tabindex=-1: the detail region is a script-focus target (user selections hand
      // focus to it), not a Tab-stop; in the narrow layout, closing the layer sets
      // display:none on this aside, which makes the same focus call a safe no-op
      detail.tabIndex = -1;
      const body = el('div', 'ark-collect-body');
      body.append(main, detail);

      container.append(style, toolbar, form, problem, notice, problemsBox, body);

      let disposed = false;
      let entries = [];
      // the single source of truth for what the user sees: presentation modes (issue 08's
      // list/cards switch) read the same filters and selection instead of owning copies
      const filters = { query: '', source: 'all', status: 'all', category: '', tag: '', sort: 'newest' };
      // issue 08: which renderer the list uses - a presentation fact, not a filter, so
      // switching never touches filters or selectedId (cards keep the pre-08 behavior)
      let viewMode = 'cards';
      // issue 08: whether the narrow layout shows the detail as a closeable layer. The
      // flag rides a class on the view root; the wide layout's CSS ignores it, so user
      // selections can always set it and stay harmless in the two-column layout.
      // Deliberately not position:fixed: the layer is the in-flow detail region, which
      // keeps it clear of the fixed-overlay/transform-ancestor blind spot.
      let detailOpen = false;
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
      // issue 06: the category vocabulary the service keeps in its own reserved note, the
      // management panel's visibility, and the typed drafts a refused request must keep
      let categories = [];
      let manageOpen = false;
      let renamingCategory = null;
      let renamingDraft = null;
      let createDraft = '';
      let tagDraft = '';
      let tagDraftOwner = null;

      // every typed tag (comma separated) must be on the entry, case-insensitively;
      // tags are a free-form vocabulary, so the input filters live with the search
      const wantedTags = () => filters.tag.split(/[,，]/)
        .map(tag => tag.trim().toLowerCase()).filter(Boolean);

      function visibleEntries() {
        const query = filters.query.trim().toLowerCase();
        const tagWants = wantedTags();
        const list = entries.filter(entry => {
          if (lifecycleOf(entry) !== lifecycleView) return false;
          if (filters.source !== 'all' && entry.source !== filters.source) return false;
          if (filters.status !== 'all' && entry.status !== filters.status) return false;
          // the category filter compares the stored reference by name; an entry without
          // the key never matches a real category, whatever the name is (even `all`)
          if (filters.category && entry.category !== filters.category) return false;
          if (tagWants.length) {
            const tags = (entry.tags || []).map(tag => String(tag).toLowerCase());
            if (!tagWants.every(want => tags.includes(want))) return false;
          }
          if (query) {
            // one haystack per entry: joining with newlines keeps a query from
            // spanning two fields and matching a title tail plus a url head
            const hay = [entry.title, entry.url, entry.source, SOURCE_LABELS[entry.source] || '',
              entry.category || ''].concat(entry.tags || []).join('\n').toLowerCase();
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
        // issue 08: the two renderers are siblings over the same visible set and the
        // same selection - only the DOM shape differs
        list.replaceChildren(...visible.map(viewMode === 'list' ? renderRow : renderCard));
      }

      /* issue 08 list mode: one dense row per entry (title, status, source, time and the
         organizing badges). Same data source and selection semantics as the cards: the
         row is selectable by click or keyboard, its buttons keep working without
         changing the selection, and the selected row carries the shared highlight. */
      function renderRow(entry) {
        const row = el('article', 'ark-collect-row');
        if (entry.id === selectedId) row.classList.add('ark-collect-card-selected');
        row.tabIndex = 0;
        row.setAttribute('aria-label', entry.title);
        // the entry id rides the DOM so focus and scroll can find the selected node
        // after a re-render (mode switch, layer close)
        row.dataset.entryId = entry.id;
        const select = () => selectEntry(entry.id);
        row.onclick = event => {
          if (event.target && event.target.closest && event.target.closest('button, a')) return;
          select();
        };
        row.onkeydown = event => {
          if ((event.key === 'Enter' || event.key === ' ') && event.target === row) {
            event.preventDefault();
            select();
          }
        };
        row.append(el('span', 'ark-collect-row-title', entry.title),
          badge(entry.status, STATUS_LABELS[entry.status] || entry.status),
          badge(null, SOURCE_LABELS[entry.source] || entry.source));
        if (entry.category) row.append(badge('category', entry.category));
        for (const tag of entry.tags || []) row.append(badge('tag', `#${tag}`));
        row.append(el('span', 'ark-collect-row-time', formatTime(entry.created_at)));
        if (entry.status === 'failed' || entry.status === 'pending') {
          // issue 04's explicit retry rides the dense row too, same button as the cards
          row.append(retryButton(entry));
        }
        return row;
      }

      function renderCard(entry) {
        const card = el('article', 'ark-collect-card');
        if (entry.id === selectedId) card.classList.add('ark-collect-card-selected');
        // selecting a card is bound at creation time (the jsdom-safe form), and the
        // card's own buttons and links keep working without changing the selection
        card.tabIndex = 0;
        card.setAttribute('aria-label', entry.title);
        // same handle as the list rows: focus and scroll find the selected node by id
        card.dataset.entryId = entry.id;
        const select = () => selectEntry(entry.id);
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
        // the organizing metadata rides the card too (spec story 7): the category by
        // its name, each tag prefixed so a tag is never mistaken for a category
        const metaBadges = [];
        if (entry.category) metaBadges.push(badge('category', entry.category));
        for (const tag of entry.tags || []) metaBadges.push(badge('tag', `#${tag}`));
        head.append(el('h3', 'ark-collect-card-title', entry.title),
          badge(entry.status, STATUS_LABELS[entry.status] || entry.status),
          badge(null, SOURCE_LABELS[entry.source] || entry.source),
          ...metaBadges,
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
      }

      /* user-initiated selection: moves the selection and, in the narrow layout, opens
         the detail layer (the wide layout renders the class harmless). Focus moves to
         the detail region itself (tabindex=-1), so the keyboard path starts at the top
         of the detail and Tab reaches its controls; in the narrow layout's closed
         state the aside is display:none and the same call is a safe no-op.
         Programmatic selections (initial load, locate, filter fallback) never open it. */
      function selectEntry(id) {
        selectedId = id;
        detailOpen = true;
        render();
        detail.focus();
      }

      /* closing the narrow detail layer returns to the list: the flag clears, focus
         goes back to the selected entry's own row (the element that opened the layer)
         and the row is brought back into view, so the reader lands where they left
         off. jsdom has neither focus scrolling nor layout - the scroll half is
         verified on the real host; the focus half is asserted by the tests. */
      function closeDetail() {
        if (!detailOpen) return;
        detailOpen = false;
        render();
        if (!selectedId) return;
        const node = list.querySelector(`[data-entry-id="${selectedId}"]`);
        if (!node) return;
        node.focus();
        if (typeof node.scrollIntoView === 'function') node.scrollIntoView({ block: 'nearest' });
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
        // issue 08: the close affordance for the narrow layout's detail layer (Escape
        // works too). display:none in the two-column layout, where the detail is a
        // permanent column and has nothing to close.
        const closeBtn = btn('ark-collect-btn ark-collect-detail-close', '关闭详情');
        closeBtn.setAttribute('aria-label', '关闭详情');
        closeBtn.onclick = () => closeDetail();
        meta.append(badge(entry.status, STATUS_LABELS[entry.status] || entry.status),
          badge(null, SOURCE_LABELS[entry.source] || entry.source),
          el('span', 'ark-collect-detail-time', `采集于 ${formatTime(entry.created_at)}`),
          closeBtn);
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
        detail.append(organizeEditor(entry), lifecycleActions(entry));
      }

      /* issue 06: the organizing editor - one category select (未分类 is the empty
         value, a category named `all` is an ordinary option) and the tag chips, each
         with its own remove button, plus an add input. Every control sends exactly the
         key it edits; a refused request re-renders the editor from the unchanged local
         state, so a fake saved value is never shown. Inputs are bound at creation time
         (the jsdom-safe form), and the typed draft survives a re-render. */
      function organizeEditor(entry) {
        const box = el('div', 'ark-collect-detail-organize');
        const catRow = el('div', 'ark-collect-detail-category-row');
        const select = document.createElement('select');
        select.className = 'ark-collect-select ark-collect-detail-category';
        select.setAttribute('aria-label', '选择条目分类');
        // a dangling reference (a hand-edited file) still shows as the stored value
        const names = entry.category && !categories.includes(entry.category)
          ? [...categories, entry.category] : categories;
        select.replaceChildren(option('未分类', ''), ...names.map(name => option(name, name)));
        select.value = entry.category || '';
        select.onchange = () => setMeta(entry.id, { category: select.value || null }, '分类保存');
        catRow.append(el('span', 'ark-collect-detail-field-label', '分类'), select);
        const tagsRow = el('div', 'ark-collect-detail-tags-row');
        const tagList = el('div', 'ark-collect-detail-tags');
        for (const tag of entry.tags || []) {
          const chip = el('span', 'ark-collect-detail-tag');
          // the label sits in its own span so the chip's text stays the tag alone
          const remove = btn('ark-collect-tag-remove', '×');
          remove.setAttribute('aria-label', `移除标签 ${tag}`);
          remove.onclick = () => setMeta(entry.id,
            { tags: (entry.tags || []).filter(item => item !== tag) }, '标签保存');
          chip.append(el('span', 'ark-collect-detail-tag-label', tag), remove);
          tagList.append(chip);
        }
        if (tagDraftOwner !== entry.id) {
          tagDraft = '';
          tagDraftOwner = entry.id;
        }
        const addInput = document.createElement('input');
        addInput.className = 'ark-collect-tag-input';
        addInput.placeholder = '添加标签';
        addInput.setAttribute('aria-label', '添加标签');
        addInput.value = tagDraft;
        addInput.oninput = () => { tagDraft = addInput.value; };
        const add = () => {
          const value = addInput.value.trim();
          if (!value) return;
          // dedup keep-order, same rule the service applies; adding an existing tag is
          // an honest no-op request rather than a fake duplicate chip. The draft stays
          // until set_meta answers: a refused request rebuilds the input with it.
          setMeta(entry.id, { tags: [...new Set([...(entry.tags || []), value])] }, '标签保存');
          addInput.value = '';
        };
        const addBtn = btn('ark-collect-btn ark-collect-tag-add', '添加');
        addBtn.onclick = add;
        addInput.onkeydown = event => {
          if (event.key === 'Enter') {
            event.preventDefault();
            add();
          }
        };
        tagsRow.append(el('span', 'ark-collect-detail-field-label', '标签'), tagList, addInput, addBtn);
        box.append(catRow, tagsRow);
        return box;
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

      /* issue 06: the metadata edit and the category vocabulary management. Every
         mutation follows the same shape - nothing is mutated locally before the answer,
         the service's persisted state is what the view shows, and a refusal keeps the
         stored values plus the user's typed draft with the reason in the problem line. */
      async function setMeta(id, changes, label) {
        if (disposed) return;
        problem.textContent = '';
        notice.textContent = '';
        try {
          await ctx.request('/entries', {
            method: 'PATCH',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ id, action: 'set_meta', ...changes }),
          });
          if (disposed) return;
          tagDraft = ''; // the add input is rebuilt empty on the next render
          await load(); // the service's persisted answer is what the view shows
        } catch (error) {
          if (!disposed) {
            problem.textContent = `${label}失败：${error.message}`;
            render(); // rebuild the editor from the unchanged local state: no fake save
          }
        }
      }

      async function loadCategories() {
        let result;
        try {
          result = await ctx.request('/categories');
        } catch (error) {
          // a refused or failed read keeps whatever categories are already loaded; the
          // reason stays visible while the entries go on rendering
          if (!disposed) problem.textContent = `分类读取失败：${error.message}`;
          return;
        }
        if (disposed) return;
        categories = result.categories || [];
        render();
      }

      async function createCategory(value) {
        if (disposed) return;
        problem.textContent = '';
        notice.textContent = '';
        try {
          const result = await ctx.request('/categories', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ name: value }),
          });
          if (disposed) return;
          categories = result.categories || [];
          createDraft = '';
          notice.textContent = `已创建分类「${String(value).trim()}」`;
          render();
        } catch (error) {
          // the typed name stays in the draft; the panel keeps the input
          if (!disposed) problem.textContent = `分类创建失败：${error.message}`;
        }
      }

      async function renameCategory(from, value) {
        if (disposed) return;
        problem.textContent = '';
        notice.textContent = '';
        try {
          const result = await ctx.request('/categories', {
            method: 'PATCH',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ from, to: value }),
          });
          if (disposed) return;
          categories = result.categories || [];
          // the rename moved the references server-side: the current filter follows the
          // same category under its new name instead of suddenly matching nothing
          if (filters.category === from) filters.category = value;
          renamingCategory = null;
          renamingDraft = null;
          notice.textContent = `已将分类「${from}」改名为「${String(value).trim()}」，相关条目已同步`;
          render();
          await load(); // the entries' rewritten references are what the view shows
        } catch (error) {
          if (!disposed) problem.textContent = `分类改名失败：${error.message}`;
        }
      }

      async function deleteCategory(name) {
        if (disposed) return;
        problem.textContent = '';
        notice.textContent = '';
        try {
          const result = await ctx.request('/categories', {
            method: 'DELETE',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ name }),
          });
          if (disposed) return;
          categories = result.categories || [];
          let message = `已删除分类「${name}」，其下条目已变为未分类`;
          if (filters.category === name) {
            filters.category = ''; // a deleted category filters nothing anymore
            message += '，已回到所有分类';
          }
          notice.textContent = message;
          render();
          await load(); // the entries' cleared references are what the view shows
        } catch (error) {
          if (!disposed) problem.textContent = `分类删除失败：${error.message}`;
        }
      }

      /* the category definitions note is the single source for both filter options and
         the management panel; the no-filter value is '' and can never collide with the
         legal category name `all` */
      function renderCategoryFilterOptions() {
        const current = filters.category;
        categorySelect.replaceChildren(option('所有分类', ''),
          ...categories.map(name => option(name, name)));
        categorySelect.value = categories.includes(current) ? current : '';
        filters.category = categorySelect.value;
      }

      function renderManage() {
        managePanel.hidden = !manageOpen;
        if (!manageOpen) {
          managePanel.replaceChildren();
          return;
        }
        const rows = el('div', 'ark-collect-category-rows');
        for (const name of categories) {
          const row = el('div', 'ark-collect-category-row');
          if (name === renamingCategory) {
            const input = document.createElement('input');
            input.className = 'ark-collect-category-rename-input';
            input.setAttribute('aria-label', '新的分类名');
            input.value = renamingDraft ?? name;
            input.oninput = () => { renamingDraft = input.value; };
            const save = () => renameCategory(name, input.value);
            const saveBtn = btn('ark-collect-btn ark-collect-category-save', '保存');
            saveBtn.onclick = save;
            const cancelBtn = btn('ark-collect-btn ark-collect-category-cancel', '取消');
            cancelBtn.onclick = () => {
              renamingCategory = null;
              renamingDraft = null;
              renderManage();
            };
            input.onkeydown = event => {
              if (event.key === 'Enter') {
                event.preventDefault();
                save();
              }
            };
            row.append(input, saveBtn, cancelBtn);
          } else {
            row.append(el('span', 'ark-collect-category-name', name));
            const renameBtn = btn('ark-collect-btn ark-collect-category-rename', '改名');
            renameBtn.onclick = () => {
              renamingCategory = name;
              renamingDraft = null;
              renderManage();
            };
            const deleteBtn = btn('ark-collect-btn ark-collect-category-delete', '删除');
            deleteBtn.onclick = () => deleteCategory(name);
            row.append(renameBtn, deleteBtn);
          }
          rows.append(row);
        }
        const createRow = el('div', 'ark-collect-new-category');
        const createInput = document.createElement('input');
        createInput.className = 'ark-collect-category-new-input';
        createInput.placeholder = '新分类名称';
        createInput.setAttribute('aria-label', '新分类名称');
        createInput.value = createDraft;
        createInput.oninput = () => { createDraft = createInput.value; };
        const submitCreate = () => createCategory(createInput.value);
        const createBtn = btn('ark-collect-btn ark-collect-btn-primary ark-collect-category-create', '新建分类');
        createBtn.onclick = submitCreate;
        createInput.onkeydown = event => {
          if (event.key === 'Enter') {
            event.preventDefault();
            submitCreate();
          }
        };
        createRow.append(createInput, createBtn);
        managePanel.replaceChildren(rows, createRow,
          el('p', 'ark-collect-hint', '分类与标签只作用于采集条目；删除分类后，其下条目变为未分类。'));
      }

      /* issue 08: the pressed state of the two mode buttons mirrors the current
         renderer; the group is static DOM, only the attributes sync */
      function renderModeToggle() {
        listModeBtn.setAttribute('aria-pressed', String(viewMode === 'list'));
        cardsModeBtn.setAttribute('aria-pressed', String(viewMode === 'cards'));
        listModeBtn.classList.toggle('ark-collect-btn-mode-active', viewMode === 'list');
        cardsModeBtn.classList.toggle('ark-collect-btn-mode-active', viewMode === 'cards');
      }

      /* the layer flag lives as a class on the view root; the narrow layout's container
         query turns it into the visible detail layer, the wide layout ignores it */
      function syncDetailLayer() {
        container.classList.toggle('ark-collect-detail-open', detailOpen);
      }

      function render() {
        // the vocabulary-driven controls rebuild on every render so the options and the
        // panel always reflect the loaded categories (and a refused request's drafts)
        renderCategoryFilterOptions();
        renderManage();
        renderModeToggle();
        const visible = visibleEntries();
        if (!loaded) return syncDetailLayer(); // still loading (or a failed read): keep the placeholder
        // selection semantics: keep the selected entry while it stays visible, otherwise
        // move to the first visible one, or none when the visible set is empty
        if (!visible.some(entry => entry.id === selectedId)) {
          selectedId = visible.length ? visible[0].id : null;
          if (!selectedId) detailOpen = false; // nothing left to show: the layer closes with it
        }
        renderList(visible);
        renderDetail(visible);
        syncDetailLayer();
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
                // as before, so the record is visible again (the category/tag filters
                // are part of that, and the selects re-derive on the next render)
                filters.query = '';
                filters.source = 'all';
                filters.status = 'all';
                filters.category = '';
                filters.tag = '';
                searchInput.value = '';
                sourceSelect.value = 'all';
                statusSelect.value = 'all';
                tagInput.value = '';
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
      // issue 08: Escape closes the detail layer with the same focus return as the
      // close button; document-level like the tasks view's own keys, removed on dispose
      const onKeydown = event => {
        if (event.key === 'Escape' && detailOpen) closeDetail();
      };
      document.addEventListener('keydown', onKeydown);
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
      categorySelect.onchange = () => {
        filters.category = categorySelect.value;
        render();
      };
      tagInput.oninput = () => {
        filters.tag = tagInput.value;
        render();
      };
      sortSelect.onchange = () => {
        filters.sort = sortSelect.value;
        render();
      };
      /* issue 08: a mode switch re-renders with the same state, then brings the
         selected entry back into view so a density change does not lose the reader's
         place (jsdom has no scrollIntoView and no layout - the scroll half is
         verified on the real host, the state half by the tests) */
      const setViewMode = mode => {
        if (viewMode === mode) return;
        viewMode = mode;
        render();
        if (!selectedId) return;
        const node = list.querySelector(`[data-entry-id="${selectedId}"]`);
        if (node && typeof node.scrollIntoView === 'function') node.scrollIntoView({ block: 'nearest' });
      };
      listModeBtn.onclick = () => setViewMode('list');
      cardsModeBtn.onclick = () => setViewMode('cards');
      manageBtn.onclick = () => {
        manageOpen = !manageOpen;
        render();
      };

      // the vocabulary and the library load together; a failed categories read never
      // blocks the entries from rendering (its reason shows in the problem line)
      void (async () => {
        await loadCategories();
        await load();
      })();
      return () => {
        disposed = true;
        // the layer flag is a class on the shell-owned container: the disposer reclaims it
        container.classList.remove('ark-collect-detail-open');
        submitBtn.onclick = null;
        form.onkeydown = null;
        lifecycleSelect.onchange = null;
        searchInput.oninput = null;
        sourceSelect.onchange = null;
        statusSelect.onchange = null;
        categorySelect.onchange = null;
        tagInput.oninput = null;
        sortSelect.onchange = null;
        listModeBtn.onclick = null;
        cardsModeBtn.onclick = null;
        manageBtn.onclick = null;
        document.removeEventListener('keydown', onKeydown);
      };
    },
  });
}
