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

async function mounted(views: PluginViews): Promise<HTMLElement> {
  await views.refresh();
  const container = dom.window.document.createElement('div');
  dom.window.document.body.append(container);
  views.views[0]!.mount(container);
  await vi.waitFor(() => expect(container.textContent).toContain('Existing task'));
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
  expect(container.querySelectorAll('.ark-tasks-board button').length).toBe(initial.tasks.length);
  views.dispose();
  expect(saveResult('tasks-view-create-error', { errorShown: true, inputKept: true, noFakeCard: true }))
    .toEqual({ errorShown: true, inputKept: true, noFakeCard: true });
});
