// Standalone ES module served only while this trusted Ark plugin is enabled.
export function setup(ctx) {
  return ctx.registerView({
    id: 'board', label: '任务', icon: 'list-checks',
    mount(container) {
      const heading = document.createElement('h2');
      heading.textContent = '任务';
      const refresh = document.createElement('button');
      refresh.textContent = '刷新任务';
      const body = document.createElement('div');
      body.className = 'ark-tasks-board';
      body.style.display = 'grid';
      body.style.gridTemplateColumns = 'repeat(auto-fit, minmax(180px, 1fr))';
      body.style.gap = '12px';
      container.append(heading, refresh, body);
      let disposed = false;
      async function load() {
        try {
          const result = await ctx.request('/tasks');
          if (disposed) return;
          body.replaceChildren();
          const labels = { todo: '待办', doing: '进行中', done: '已完成' };
          for (const status of ['todo', 'doing', 'done']) {
            const column = document.createElement('section');
            const title = document.createElement('h3');
            title.textContent = labels[status];
            column.append(title);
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
          for (const problem of result.problems) {
            const error = document.createElement('p');
            error.style.gridColumn = '1 / -1';
            error.textContent = `${problem.path}: ${problem.error}`;
            body.append(error);
          }
        } catch (error) {
          if (!disposed) body.textContent = `任务读取失败：${error.message}`;
        }
      }
      refresh.onclick = load;
      void load();
      return () => { disposed = true; refresh.onclick = null; };
    },
  });
}
