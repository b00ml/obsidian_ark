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
.ark-collect-btn-primary{background:var(--ark-accent);border-color:var(--ark-accent);color:var(--ark-accent-text);font-weight:600}
.ark-collect-btn-primary:hover{background:color-mix(in srgb,var(--ark-accent) 85%,var(--ark-text))}
.ark-collect-hint{margin:0;color:var(--ark-text-faint);font-size:var(--ark-text-xs)}

/* feedback lines: problem (red) and notice (located record) are mutually exclusive */
.ark-collect-problem{margin:0;color:var(--ark-danger);font-size:var(--ark-text-sm)}
.ark-collect-notice{margin:0;color:var(--ark-ok);font-size:var(--ark-text-sm)}
.ark-collect-problem:empty,.ark-collect-notice:empty{display:none}

/* entry list */
.ark-collect-list{display:flex;flex-direction:column;gap:var(--ark-space-2)}
.ark-collect-empty,.ark-collect-loading{margin:0;color:var(--ark-text-faint)}
.ark-collect-card{border:1px solid var(--ark-border);border-radius:var(--ark-radius);padding:var(--ark-space-3);background:var(--ark-bg);display:flex;flex-direction:column;gap:var(--ark-space-2)}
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
.ark-collect-card-actions{display:flex;align-items:center;gap:var(--ark-space-2);flex-wrap:wrap}
.ark-collect-card-link{color:var(--ark-accent);font-size:var(--ark-text-sm)}
.ark-collect-card-missing{color:var(--ark-text-faint);font-size:var(--ark-text-sm)}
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

const STATUS_LABELS = { pending: '待处理', processing: '处理中', success: '成功', failed: '失败' };
const SOURCE_LABELS = { article: '网页', bili: 'B 站' };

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
      const list = el('div', 'ark-collect-list');
      list.replaceChildren(el('p', 'ark-collect-loading', '正在读取采集列表…'));

      container.append(style, toolbar, form, problem, notice, problemsBox, list);

      let disposed = false;
      let entries = [];

      function renderList() {
        if (!entries.length) {
          list.replaceChildren(el('p', 'ark-collect-empty', '没有采集条目。粘贴一个网页文章链接开始采集。'));
          return;
        }
        list.replaceChildren(...entries.map(entry => {
          const card = el('article', 'ark-collect-card');
          const head = el('div', 'ark-collect-card-head');
          head.append(el('h3', 'ark-collect-card-title', entry.title),
            badge(entry.status, STATUS_LABELS[entry.status] || entry.status),
            badge(null, SOURCE_LABELS[entry.source] || entry.source),
            el('span', 'ark-collect-card-time', formatTime(entry.created_at)));
          card.append(head, el('p', 'ark-collect-card-url', entry.url));
          if (entry.status === 'failed' && entry.error) {
            // the service's concrete reason, never a fabricated summary
            card.append(el('p', 'ark-collect-card-error', `失败原因：${entry.error}`));
          } else if (entry.status === 'success') {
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
        problemsBox.replaceChildren(...(result.problems || []).map(issue => el('p', null, `${issue.path}：${issue.error}`)));
        renderList();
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
            notice.textContent = `已存在相同来源的采集条目，已定位到原记录（${status}）` +
              (located.status === 'pending' ? '，尚未生成摘要' : '');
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

      void load();
      return () => {
        disposed = true;
        submitBtn.onclick = null;
        form.onkeydown = null;
      };
    },
  });
}
