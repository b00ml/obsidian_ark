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
      const body = document.createElement('div');
      body.className = 'ark-tasks-board';
      body.style.display = 'grid';
      body.style.gridTemplateColumns = 'repeat(auto-fit, minmax(180px, 1fr))';
      body.style.gap = '12px';
      container.append(heading, refresh, title, due, description, create, problem, body);
      let disposed = false;
      async function load() {
        try {
          const result = await ctx.request('/tasks');
          if (disposed) return;
          body.replaceChildren();
          const labels = { todo: '待办', doing: '进行中', done: '已完成' };
          for (const status of ['todo', 'doing', 'done']) {
            const column = document.createElement('section');
            const columnTitle = document.createElement('h3');
            columnTitle.textContent = labels[status];
            column.append(columnTitle);
            for (const task of result.tasks.filter(task => task.status === status)) {
              const card = document.createElement('button');
              card.type = 'button';
              card.style.display = 'block';
              card.style.width = '100%';
              card.style.whiteSpace = 'normal';
              card.style.textAlign = 'left';
              card.textContent = task.title + (task.due_at ? ' · ' + task.due_at : '');
              card.onclick = () => ctx.openNote(task.path);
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
      refresh.onclick = load;
      void load();
      return () => {
        disposed = true;
        refresh.onclick = null;
        create.onclick = null;
      };
    },
  });
}
