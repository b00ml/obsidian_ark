import { readFileSync } from 'node:fs';
import { JSDOM } from 'jsdom';
import { afterEach, expect, it, vi } from 'vitest';
import { PluginViews } from '../pluginViews';
import { saveResult } from './fixtures/result';

const dom = new JSDOM('<!doctype html><html><body></body></html>');
vi.stubGlobal('document', dom.window.document);
afterEach(() => dom.window.document.body.replaceChildren());

const asset = readFileSync(new URL('../../../../plugins/tasks/view.js', import.meta.url), 'utf8');
const initial = { tasks: [{ id: 'one', title: 'Existing task', status: 'doing', due_at: null, path: 'Ark 工作区/tasks/one.md' }], problems: [] };

function harness(handler: (url: string, init?: RequestInit) => Promise<Response>) {
  const fetcher = vi.fn(async (url: string, init?: RequestInit) => {
    if (url.endsWith('/v1/plugins')) return new Response(JSON.stringify({ plugins: [
      { name: 'tasks', state: 'enabled', version: '0.1.0', error: null, trusted: true, view: '/v1/plugins/tasks/assets/view.js' },
    ] }));
    if (url.endsWith('/assets/view.js')) return new Response(asset);
    return await handler(url, init);
  });
  const views = new PluginViews(() => ({ serverUrl: 'http://localhost:8650', token: 'secret' }), vi.fn(),
    fetcher, source => import(/* @vite-ignore */ 'data:text/javascript;base64,' + Buffer.from(source).toString('base64')));
  return views;
}

async function mounted(views: PluginViews, awaitText = 'Existing task'): Promise<HTMLElement> {
  await views.refresh();
  const container = dom.window.document.createElement('div');
  dom.window.document.body.append(container);
  views.views[0]!.mount(container);
  await vi.waitFor(() => expect(container.textContent).toContain(awaitText));
  return container;
}

function fill(container: HTMLElement, title: string, dueAt: string, description: string): HTMLButtonElement {
  const input = (selector: string) => container.querySelector(selector) as HTMLInputElement;
  input('input.ark-task-title').value = title;
  input('input.ark-task-due').value = dueAt;
  (container.querySelector('textarea.ark-task-description') as HTMLTextAreaElement).value = description;
  return [...container.querySelectorAll('button')].find(button => button.className === 'ark-task-create')!;
}

it('creates a task from the board form through the plugin API and shows it after refresh', async () => {
  let created: { body: string; method: string } | null = null;
  const views = harness(async (url, init) => {
    if (url.endsWith('/tasks') && init?.method === 'POST') {
      created = { body: String(init.body), method: init.method };
      return new Response(JSON.stringify({ id: 'new', title: 'Form task', status: 'todo', due_at: null, path: 'Ark 工作区/tasks/new.md' }));
    }
    if (url.endsWith('/tasks')) {
      const tasks = created
        ? [...initial.tasks, { id: 'new', title: 'Form task', status: 'todo', due_at: null, path: 'Ark 工作区/tasks/new.md' }]
        : initial.tasks;
      return new Response(JSON.stringify({ tasks, problems: [] }));
    }
    throw Error(url);
  });
  const container = await mounted(views);
  const submit = fill(container, 'Form task', '2026-11-20T09:00:00+08:00', 'From the form.');
  submit.click();
  await vi.waitFor(() => expect(container.textContent).toContain('Form task'));
  expect(created).not.toBeNull();
  expect(created!.method).toBe('POST');
  expect(JSON.parse(created!.body)).toEqual({ title: 'Form task', due_at: '2026-11-20T09:00:00+08:00', description: 'From the form.' });
  expect((container.querySelector('input.ark-task-title') as HTMLInputElement).value).toBe('');
  expect(container.textContent).not.toContain('任务创建失败');
  views.dispose();
  expect(saveResult('tasks-view-create', { postedMethod: created!.method, formCleared: true })).toEqual({ postedMethod: 'POST', formCleared: true });
});

it('keeps the entered task and shows the error when the creation fails', async () => {
  const views = harness(async (url, init) => {
    if (url.endsWith('/tasks') && init?.method === 'POST') return new Response(JSON.stringify({ error: 'due_at must include a UTC offset' }), { status: 400 });
    if (url.endsWith('/tasks')) return new Response(JSON.stringify(initial));
    throw Error(url);
  });
  const container = await mounted(views);
  const submit = fill(container, 'Broken task', '2026-11-20T09:00:00', 'No offset.');
  submit.click();
  await vi.waitFor(() => expect(container.textContent).toContain('due_at must include a UTC offset'));
  expect((container.querySelector('input.ark-task-title') as HTMLInputElement).value).toBe('Broken task');
  expect(container.textContent).not.toContain('Form task');
  expect(container.querySelectorAll('.ark-tasks-board .ark-task-card').length).toBe(initial.tasks.length);
  views.dispose();
  expect(saveResult('tasks-view-create-error', { errorShown: true, inputKept: true, noFakeCard: true }))
    .toEqual({ errorShown: true, inputKept: true, noFakeCard: true });
});

const dragged = { tasks: [{ id: 'one', title: 'Existing task', status: 'doing', due_at: null, parent: null, path: 'Ark 工作区/tasks/one.md' }], problems: [] };

function column(container: HTMLElement, status: string): HTMLElement {
  return container.querySelector(`.ark-tasks-board section[data-status="${status}"]`) as HTMLElement;
}

function dragCard(container: HTMLElement, to: string): void {
  const card = container.querySelector('.ark-task-card') as HTMLElement;
  card.dispatchEvent(new dom.window.Event('dragstart'));
  column(container, to).dispatchEvent(new dom.window.Event('drop'));
}

it('moves a card to another column by dragging and shows the saved status afterwards', async () => {
  let patched: { body: string; method: string } | null = null;
  const views = harness(async (url, init) => {
    if (url.endsWith('/tasks') && init?.method === 'PATCH') {
      patched = { body: String(init.body), method: init.method };
      return new Response(JSON.stringify({ id: 'one', title: 'Existing task', status: 'todo', due_at: null, parent: null, path: 'Ark 工作区/tasks/one.md' }));
    }
    if (url.endsWith('/tasks')) {
      const status = patched ? 'todo' : 'doing';
      return new Response(JSON.stringify({ tasks: [{ ...dragged.tasks[0], status }], problems: [] }));
    }
    throw Error(url);
  });
  const container = await mounted(views);
  expect(column(container, 'doing').textContent).toContain('Existing task');
  dragCard(container, 'todo');
  await vi.waitFor(() => expect(patched).not.toBeNull());
  expect(patched!.method).toBe('PATCH');
  expect(JSON.parse(patched!.body)).toEqual({ id: 'one', status: 'todo' });
  await vi.waitFor(() => expect(column(container, 'todo').textContent).toContain('Existing task'));
  expect(column(container, 'doing').textContent).not.toContain('Existing task');
  expect(container.textContent).not.toContain('任务更新失败');
  views.dispose();
  expect(saveResult('tasks-view-drag', { patchedMethod: patched!.method, savedStatusShown: true }))
    .toEqual({ patchedMethod: 'PATCH', savedStatusShown: true });
});

it('restores the authoritative column and shows the error when a drag update fails', async () => {
  const views = harness(async (url, init) => {
    if (url.endsWith('/tasks') && init?.method === 'PATCH') return new Response(JSON.stringify({ error: 'task does not exist: one' }), { status: 400 });
    if (url.endsWith('/tasks')) return new Response(JSON.stringify(dragged));
    throw Error(url);
  });
  const container = await mounted(views);
  dragCard(container, 'done');
  await vi.waitFor(() => expect(container.textContent).toContain('任务更新失败'));
  expect(container.textContent).toContain('task does not exist: one');
  await vi.waitFor(() => expect(column(container, 'done').textContent).not.toContain('Existing task'));
  expect(column(container, 'doing').textContent).toContain('Existing task');
  views.dispose();
  expect(saveResult('tasks-view-drag-error', { errorShown: true, cardRestored: true }))
    .toEqual({ errorShown: true, cardRestored: true });
});

const family = { tasks: [
  { id: 'p', title: 'Parent task', status: 'todo', due_at: null, parent: null, path: 'Ark 工作区/tasks/p.md' },
  { id: 'c', title: 'Child task', status: 'doing', due_at: '2026-11-20T09:00:00+08:00', parent: null, path: 'Ark 工作区/tasks/c.md' },
], problems: [] };

it('edits title, due time, parent and description from the card editor', async () => {
  let patched: { body: string; method: string } | null = null;
  const views = harness(async (url, init) => {
    if (url.endsWith('/tasks') && init?.method === 'PATCH') {
      patched = { body: String(init.body), method: init.method };
      return new Response(JSON.stringify({ id: 'c', title: 'Renamed child', status: 'doing', due_at: '2026-11-25T18:00:00+08:00', parent: 'p', path: 'Ark 工作区/tasks/c.md' }));
    }
    if (url.endsWith('/tasks')) return new Response(JSON.stringify(family));
    throw Error(url);
  });
  const container = await mounted(views, 'Child task');
  const cards = [...container.querySelectorAll('.ark-task-card')];
  (cards[1].querySelector('.ark-task-edit') as HTMLButtonElement).click();
  const editor = () => container.querySelector('.ark-task-editor') as HTMLElement;
  await vi.waitFor(() => expect(editor().hidden).toBe(false));
  expect((editor().querySelector('input.ark-task-title') as HTMLInputElement).value).toBe('Child task');
  expect((editor().querySelector('input.ark-task-due') as HTMLInputElement).value).toBe('2026-11-20T09:00:00+08:00');
  const options = [...editor().querySelectorAll('select.ark-task-parent option')].map(o => (o as HTMLOptionElement).value);
  expect(options).toContain('p');
  expect(options).not.toContain('c');
  (editor().querySelector('input.ark-task-title') as HTMLInputElement).value = 'Renamed child';
  (editor().querySelector('input.ark-task-due') as HTMLInputElement).value = '2026-11-25T18:00:00+08:00';
  (editor().querySelector('select.ark-task-parent') as HTMLSelectElement).value = 'p';
  (editor().querySelector('textarea.ark-task-description') as HTMLTextAreaElement).value = 'New body.';
  (editor().querySelector('button.ark-task-save') as HTMLButtonElement).click();
  await vi.waitFor(() => expect(patched).not.toBeNull());
  expect(patched!.method).toBe('PATCH');
  expect(JSON.parse(patched!.body)).toEqual({
    id: 'c', title: 'Renamed child', due_at: '2026-11-25T18:00:00+08:00',
    parent: 'p', description: 'New body.',
  });
  await vi.waitFor(() => expect(editor().hidden).toBe(true));
  expect(container.textContent).not.toContain('任务更新失败');
  views.dispose();
  expect(saveResult('tasks-view-edit', { patchedFields: Object.keys(JSON.parse(patched!.body)).sort(), editorClosed: true }))
    .toEqual({ patchedFields: ['description', 'due_at', 'id', 'parent', 'title'], editorClosed: true });
});

it('keeps the editor open with the entered values when the update fails', async () => {
  const views = harness(async (url, init) => {
    if (url.endsWith('/tasks') && init?.method === 'PATCH') return new Response(JSON.stringify({ error: 'due_at must include a UTC offset' }), { status: 400 });
    if (url.endsWith('/tasks')) return new Response(JSON.stringify(family));
    throw Error(url);
  });
  const container = await mounted(views, 'Child task');
  const cards = [...container.querySelectorAll('.ark-task-card')];
  (cards[1].querySelector('.ark-task-edit') as HTMLButtonElement).click();
  const editor = () => container.querySelector('.ark-task-editor') as HTMLElement;
  await vi.waitFor(() => expect(editor().hidden).toBe(false));
  (editor().querySelector('input.ark-task-due') as HTMLInputElement).value = '2026-11-25T18:00:00';
  (editor().querySelector('button.ark-task-save') as HTMLButtonElement).click();
  await vi.waitFor(() => expect(container.textContent).toContain('任务更新失败'));
  expect(container.textContent).toContain('due_at must include a UTC offset');
  expect(editor().hidden).toBe(false);
  expect((editor().querySelector('input.ark-task-title') as HTMLInputElement).value).toBe('Child task');
  expect((editor().querySelector('input.ark-task-due') as HTMLInputElement).value).toBe('2026-11-25T18:00:00');
  views.dispose();
  expect(saveResult('tasks-view-edit-error', { errorShown: true, inputKept: true, editorOpen: true }))
    .toEqual({ errorShown: true, inputKept: true, editorOpen: true });
});

it('shows the parent relation on the child card after a split', async () => {
  const split = { tasks: [
    { id: 'p', title: 'Parent task', status: 'doing', due_at: null, parent: null, path: 'Ark 工作区/tasks/p.md' },
    { id: 'c1', title: 'Child task', status: 'todo', due_at: null, parent: 'p', path: 'Ark 工作区/tasks/c1.md' },
  ], problems: [] };
  const views = harness(async url => {
    if (url.endsWith('/tasks')) return new Response(JSON.stringify(split));
    throw Error(url);
  });
  const container = await mounted(views, 'Child task');
  const cards = [...container.querySelectorAll('.ark-task-card')];
  expect(cards).toHaveLength(2);
  // exactly one relation label, on the child card; the parent card carries none
  const labels = [...container.querySelectorAll('.ark-task-parent-label')] as HTMLElement[];
  expect(labels).toHaveLength(1);
  expect(labels[0].textContent).toBe('↳ Parent task');
  const childCard = cards.find(card => card.textContent!.includes('Child task'))!;
  expect(childCard.querySelector('.ark-task-parent-label')).not.toBeNull();
  views.dispose();
  expect(saveResult('tasks-view-parent-relation', { childShowsParent: true, parentShowsNone: true }))
    .toEqual({ childShowsParent: true, parentShowsNone: true });
});
