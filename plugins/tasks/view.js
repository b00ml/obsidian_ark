// Standalone ES module served only while this trusted Ark plugin is enabled.
export function setup(ctx) {
  return ctx.registerView({
    id: 'board', label: '任务', icon: 'list-checks',
    mount(container) {
      const heading = document.createElement('h2');
      heading.textContent = '任务';
      const refresh = document.createElement('button');
      refresh.textContent = '刷新任务';
      const title = document.createElement('input');
      title.className = 'ark-task-title';
      title.placeholder = '任务标题';
      const due = document.createElement('input');
      due.className = 'ark-task-due';
      due.placeholder = '截止时间（可选，含 UTC 偏移，如 2026-11-20T09:00:00+08:00）';
      const description = document.createElement('textarea');
      description.className = 'ark-task-description';
      description.placeholder = '描述（可选）';
      const create = document.createElement('button');
      create.type = 'button';
      create.className = 'ark-task-create';
      create.textContent = '新建任务';
      const problem = document.createElement('p');
      problem.className = 'ark-task-error';
      const editor = document.createElement('div');
      editor.className = 'ark-task-editor';
      editor.hidden = true;
      const body = document.createElement('div');
      body.className = 'ark-tasks-board';
      body.style.display = 'grid';
      body.style.gridTemplateColumns = 'repeat(auto-fit, minmax(180px, 1fr))';
      body.style.gap = '12px';
      container.append(heading, refresh, title, due, description, create, problem, editor, body);
      let disposed = false;
      let dragging = null; // the card currently dragged; jsdom and drag events carry no payload
      let editing = null; // the task loaded into the editor
      let tasks = [];

      const editorTitle = document.createElement('input');
      editorTitle.className = 'ark-task-title';
      editorTitle.placeholder = '任务标题';
      const editorDue = document.createElement('input');
      editorDue.className = 'ark-task-due';
      editorDue.placeholder = '截止时间（含 UTC 偏移，留空清除）';
      const editorParent = document.createElement('select');
      editorParent.className = 'ark-task-parent';
      const editorDescription = document.createElement('textarea');
      editorDescription.className = 'ark-task-description';
      editorDescription.placeholder = '描述';
      const save = document.createElement('button');
      save.type = 'button';
      save.className = 'ark-task-save';
      save.textContent = '保存修改';
      const cancel = document.createElement('button');
      cancel.type = 'button';
      cancel.className = 'ark-task-cancel';
      cancel.textContent = '取消';
      editor.append(editorTitle, editorDue, editorParent, editorDescription, save, cancel);

      function openEditor(task) {
        editing = task;
        editorTitle.value = task.title;
        editorDue.value = task.due_at || '';
        editorDescription.value = task.body || '';
        editorParent.replaceChildren(...tasks.filter(other => other.id !== task.id).map(other => {
          const option = document.createElement('option');
          option.value = other.id;
          option.textContent = other.title;
          return option;
        }), (() => {
          const none = document.createElement('option');
          none.value = '';
          none.textContent = '无父任务';
          return none;
        })());
        editorParent.value = tasks.some(other => other.id === task.parent) ? task.parent : '';
        editor.hidden = false;
      }

      async function load() {
        try {
          const result = await ctx.request('/tasks');
          if (disposed) return;
          tasks = result.tasks;
          body.replaceChildren();
          const labels = { todo: '待办', doing: '进行中', done: '已完成' };
          for (const status of ['todo', 'doing', 'done']) {
            const column = document.createElement('section');
            column.dataset.status = status;
            const columnTitle = document.createElement('h3');
            columnTitle.textContent = labels[status];
            column.append(columnTitle);
            column.ondragover = event => event.preventDefault();
            column.ondrop = async event => {
              event.preventDefault();
              const task = dragging;
              dragging = null;
              if (!task || task.status === status) return;
              problem.textContent = '';
              try {
                await ctx.request('/tasks', {
                  method: 'PATCH',
                  headers: { 'Content-Type': 'application/json' },
                  body: JSON.stringify({ id: task.id, status }),
                });
                await load();
              } catch (error) {
                if (!disposed) {
                  problem.textContent = `任务更新失败：${error.message}`;
                  await load(); // the file is authoritative: show it, never a stale card
                }
              }
            };
            for (const task of tasks.filter(task => task.status === status)) {
              const card = document.createElement('div');
              card.className = 'ark-task-card';
              card.draggable = true;
              card.style.whiteSpace = 'normal';
              card.style.textAlign = 'left';
              const open = document.createElement('button');
              open.type = 'button';
              open.style.display = 'block';
              open.style.width = '100%';
              open.textContent = task.title + (task.due_at ? ' · ' + task.due_at : '');
              open.onclick = () => ctx.openNote(task.path);
              const edit = document.createElement('button');
              edit.type = 'button';
              edit.className = 'ark-task-edit';
              edit.textContent = '编辑';
              edit.onclick = () => openEditor(task);
              card.ondragstart = event => {
                dragging = task;
                event.dataTransfer?.setData('text/plain', task.id);
              };
              card.append(open, edit);
              const parentTask = tasks.find(other => other.id === task.parent);
              if (parentTask) {
                const from = document.createElement('p');
                from.className = 'ark-task-parent-label';
                from.textContent = '↳ ' + parentTask.title;
                card.append(from);
              }
              column.append(card);
            }
            body.append(column);
          }
          for (const issue of result.problems) {
            const note = document.createElement('p');
            note.style.gridColumn = '1 / -1';
            note.textContent = `${issue.path}: ${issue.error}`;
            body.append(note);
          }
        } catch (error) {
          if (!disposed) body.textContent = `任务读取失败：${error.message}`;
        }
      }

      create.onclick = async () => {
        problem.textContent = '';
        try {
          await ctx.request('/tasks', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
              title: title.value,
              due_at: due.value || null,
              description: description.value || null,
            }),
          });
          title.value = '';
          due.value = '';
          description.value = '';
          await load();
        } catch (error) {
          if (!disposed) problem.textContent = `任务创建失败：${error.message}`;
        }
      };

      save.onclick = async () => {
        if (!editing) return;
        problem.textContent = '';
        try {
          await ctx.request('/tasks', {
            method: 'PATCH',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
              id: editing.id,
              title: editorTitle.value,
              due_at: editorDue.value || null,
              parent: editorParent.value || null,
              description: editorDescription.value,
            }),
          });
          editing = null;
          editor.hidden = true;
          await load();
        } catch (error) {
          if (!disposed) problem.textContent = `任务更新失败：${error.message}`; // the editor stays open with the entered values
        }
      };
      cancel.onclick = () => {
        editing = null;
        editor.hidden = true;
        problem.textContent = '';
      };
      refresh.onclick = load;
      void load();
      return () => {
        disposed = true;
        refresh.onclick = null;
        create.onclick = null;
        save.onclick = null;
        cancel.onclick = null;
      };
    },
  });
}
