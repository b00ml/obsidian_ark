import { spawnSync } from 'node:child_process';
import { readFileSync } from 'node:fs';
import { JSDOM } from 'jsdom';
import { afterEach, expect, it, vi } from 'vitest';
import { PluginViews } from '../pluginViews';
import { saveResult } from './fixtures/result';

const dom = new JSDOM('<!doctype html><html><body></body></html>');
vi.stubGlobal('document', dom.window.document);
/** The view's mount disposer: the shell owns it in production, the tests call it here. */
let disposeMount: (() => void) | null = null;
afterEach(() => {
  disposeMount?.();
  disposeMount = null;
  dom.window.document.body.replaceChildren();
  vi.useRealTimers();
});

const asset = readFileSync(new URL('../../../../plugins/tasks/view.js', import.meta.url), 'utf8');
const parityFixture = JSON.parse(readFileSync(new URL(
  '../../../ark-agent/tests/fixtures/review_query_parity.json', import.meta.url), 'utf8'));
const runtimeParitySource = String.raw`
import json, sys
fixture = json.load(sys.stdin)
fold, whitespace = {}, []
for codepoint in range(sys.maxunicode + 1):
    char = chr(codepoint)
    folded = char.casefold()
    if folded != char:
        fold[char] = folded
    if char.isspace():
        whitespace.append(char)
cases = [{'name': 'omitted', 'query': ''}, *fixture['queries']]
expected = {}
for case in cases:
    needle = case['query'].strip().casefold()
    expected[case['name']] = [task['id'] for task in fixture['tasks']
                              if not needle or needle in (task['title'] + task['body']).casefold()]
print(json.dumps({'unicode': {'fold': fold, 'whitespace': ''.join(whitespace)},
                  'expected': expected}, ensure_ascii=False, separators=(',', ':')))
`;
const python = spawnSync(process.env.PYTHON ?? 'python', ['-X', 'utf8', '-c', runtimeParitySource], {
  input: JSON.stringify(parityFixture), encoding: 'utf8', env: { ...process.env, PYTHONUTF8: '1' },
});
if (python.status !== 0) throw new Error(`Python Unicode parity fixture failed: ${python.stderr}`);
const runtimeParity = JSON.parse(python.stdout) as {
  unicode: { fold: Record<string, string>; whitespace: string };
  expected: Record<string, string[]>;
};
const servedAsset = `const KEYWORD_UNICODE = ${JSON.stringify(runtimeParity.unicode)};\n${asset}`;
const pad = (n: number) => String(n).padStart(2, '0');
/** The same offset spelling the calendar uses: derived from the machine zone. */
function localOffset(): string {
  const tz = new Date().getTimezoneOffset();
  const sign = tz <= 0 ? '+' : '-';
  const at = Math.abs(tz);
  return sign + pad(Math.floor(at / 60)) + ':' + pad(at % 60);
}

function harness(handler: (url: string, init?: RequestInit) => Promise<Response>) {
  const openNote = vi.fn();
  const fetcher = vi.fn(async (url: string, init?: RequestInit) => {
    if (url.endsWith('/v1/plugins')) return new Response(JSON.stringify({ plugins: [
      { name: 'tasks', state: 'enabled', version: '0.1.0', error: null, trusted: true, view: '/v1/plugins/tasks/assets/view.js' },
    ] }));
    if (url.endsWith('/assets/view.js')) return new Response(servedAsset);
    return await handler(url, init);
  });
  const views = new PluginViews(() => ({ serverUrl: 'http://localhost:8650', token: 'secret' }), openNote,
    fetcher, source => import(/* @vite-ignore */ 'data:text/javascript;base64,' + Buffer.from(source).toString('base64')));
  return { views, openNote, fetcher };
}

async function mounted(h: ReturnType<typeof harness>, awaitText = 'Existing task'): Promise<HTMLElement> {
  await h.views.refresh();
  const container = dom.window.document.createElement('div');
  dom.window.document.body.append(container);
  disposeMount = h.views.views[0]!.mount(container) || null;
  await vi.waitFor(() => expect(container.textContent).toContain(awaitText));
  return container;
}

const initial = { tasks: [{ id: 'one', title: 'Existing task', status: 'doing', due_at: null, body: 'Existing body.',
  created_at: '2026-11-18T09:00:00+08:00', completed_at: null, path: 'Ark 工作区/tasks/one.md' }], problems: [] };

function fill(container: HTMLElement, title: string, dueAt: string, description: string, startAt = ''): HTMLButtonElement {
  (container.querySelector('.ark-tasks-new') as HTMLButtonElement).click(); // the form is collapsed by default
  const input = (selector: string) => container.querySelector(selector) as HTMLInputElement;
  input('input.ark-task-title').value = title;
  input('input.ark-task-start').value = startAt;
  input('input.ark-task-due').value = dueAt;
  (container.querySelector('textarea.ark-task-description') as HTMLTextAreaElement).value = description;
  return [...container.querySelectorAll('button')].find(button => button.classList.contains('ark-task-create'))!;
}

it('creates a task from the collapsed form through the plugin API and shows it after refresh', async () => {
  let created: { body: string; method: string } | null = null;
  const h = harness(async (url, init) => {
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
  const container = await mounted(h);
  const form = () => container.querySelector('.ark-tasks-create') as HTMLElement;
  expect(form().hidden).toBe(true); // collapsed until「＋ 新建任务」
  const submit = fill(container, 'Form task', '2026-11-20T09:00:00+08:00', 'From the form.', '2026-11-19T08:30:00+08:00');
  expect(form().hidden).toBe(false);
  submit.click();
  await vi.waitFor(() => expect(container.textContent).toContain('Form task'));
  expect(created).not.toBeNull();
  expect(created!.method).toBe('POST');
  // start_at rides along like due_at: always present, null means "no start"; tags too
  expect(JSON.parse(created!.body)).toEqual({ title: 'Form task', start_at: '2026-11-19T08:30:00+08:00', due_at: '2026-11-20T09:00:00+08:00', description: 'From the form.', tags: null });
  expect((container.querySelector('input.ark-task-title') as HTMLInputElement).value).toBe('');
  expect(form().hidden).toBe(true);
  expect(container.textContent).not.toContain('任务创建失败');
  h.views.dispose();
  expect(saveResult('tasks-view-create', { postedMethod: created!.method, formCleared: true })).toEqual({ postedMethod: 'POST', formCleared: true });
});

it('keeps the entered task and shows the error when the creation fails', async () => {
  const h = harness(async (url, init) => {
    if (url.endsWith('/tasks') && init?.method === 'POST') return new Response(JSON.stringify({ error: 'due_at must include a UTC offset' }), { status: 400 });
    if (url.endsWith('/tasks')) return new Response(JSON.stringify(initial));
    throw Error(url);
  });
  const container = await mounted(h);
  const submit = fill(container, 'Broken task', '2026-11-20T09:00:00', 'No offset.');
  submit.click();
  await vi.waitFor(() => expect(container.textContent).toContain('due_at must include a UTC offset'));
  expect(container.textContent).toContain('任务创建失败');
  expect((container.querySelector('input.ark-task-title') as HTMLInputElement).value).toBe('Broken task');
  expect(container.querySelectorAll('.ark-tasks-board .ark-task-card').length).toBe(initial.tasks.length);
  h.views.dispose();
  expect(saveResult('tasks-view-create-error', { errorShown: true, inputKept: true, noFakeCard: true }))
    .toEqual({ errorShown: true, inputKept: true, noFakeCard: true });
});

it('submits the create form with Enter and closes it with Escape keeping the values', async () => {
  let created: string | null = null;
  const h = harness(async (url, init) => {
    if (url.endsWith('/tasks') && init?.method === 'POST') {
      created = String(init.body);
      return new Response(JSON.stringify({ id: 'quick', title: 'Quick task', status: 'todo', due_at: null, path: 'q.md' }));
    }
    if (url.endsWith('/tasks')) {
      const tasks = created ? [...initial.tasks, { id: 'quick', title: 'Quick task', status: 'todo', due_at: null, path: 'q.md' }] : initial.tasks;
      return new Response(JSON.stringify({ tasks, problems: [] }));
    }
    throw Error(url);
  });
  const container = await mounted(h);
  (container.querySelector('.ark-tasks-new') as HTMLButtonElement).click();
  const title = container.querySelector('input.ark-task-title') as HTMLInputElement;
  title.value = 'Quick task';
  title.dispatchEvent(new dom.window.KeyboardEvent('keydown', { key: 'Enter', bubbles: true }));
  await vi.waitFor(() => expect(container.textContent).toContain('Quick task'));
  expect(JSON.parse(created!)).toEqual({ title: 'Quick task', start_at: null, due_at: null, description: null, tags: null });

  // Escape closes the form again, keeping what was typed so nothing is lost
  (container.querySelector('.ark-tasks-new') as HTMLButtonElement).click();
  title.value = 'Draft only';
  document.dispatchEvent(new dom.window.KeyboardEvent('keydown', { key: 'Escape' }));
  const form = container.querySelector('.ark-tasks-create') as HTMLElement;
  expect(form.hidden).toBe(true);
  expect((form.querySelector('input.ark-task-title') as HTMLInputElement).value).toBe('Draft only');
  h.views.dispose();
});

const dragged = { tasks: [{ id: 'one', title: 'Existing task', status: 'doing', due_at: null, parent: null, path: 'Ark 工作区/tasks/one.md' }], problems: [] };

it('creates with ordinary or quoted comma-separated tags and sends null for empty input', async () => {
  let created: { body: string; method: string } | null = null;
  const h = harness(async (url, init) => {
    if (url.endsWith('/tasks') && init?.method === 'POST') {
      created = { body: String(init.body), method: init.method };
      return new Response(JSON.stringify({ id: 'tagged', title: 'Tagged task', status: 'todo', due_at: null, tags: ['工作', '报告'], path: 'Ark 工作区/tasks/tagged.md' }));
    }
    if (url.endsWith('/tasks')) return new Response(JSON.stringify(initial));
    throw Error(url);
  });
  const container = await mounted(h);
  (container.querySelector('.ark-tasks-new') as HTMLButtonElement).click();
  const input = (selector: string) => container.querySelector(selector) as HTMLInputElement;
  input('input.ark-task-title').value = 'Tagged task';
  input('input.ark-task-tags').value = String.raw`工作, 报告 ,工作, "North, East", " \"quoted\" ", "line\nbreak"`;
  (container.querySelector('button.ark-task-create') as HTMLButtonElement).click();
  await vi.waitFor(() => expect(created).not.toBeNull());
  // Unquoted tags are trimmed, quoted values are exact, and dedupe stays on the backend.
  expect(JSON.parse(created!.body)).toEqual({ title: 'Tagged task', start_at: null, due_at: null, description: null,
    tags: ['工作', '报告', '工作', 'North, East', ' "quoted" ', 'line\nbreak'] });

  // empty input = null: still present in the payload, mirroring due_at/start_at
  created = null;
  (container.querySelector('.ark-tasks-new') as HTMLButtonElement).click(); // the form closed after the create
  input('input.ark-task-title').value = 'Second task';
  input('input.ark-task-tags').value = '   ';
  (container.querySelector('button.ark-task-create') as HTMLButtonElement).click();
  await vi.waitFor(() => expect(created).not.toBeNull());
  expect(JSON.parse(created!.body)).toEqual({ title: 'Second task', start_at: null, due_at: null, description: null, tags: null });
  h.views.dispose();
  expect(saveResult('tasks-view-create-tags', { listParsed: true, emptyNull: true, alwaysPresent: true }))
    .toEqual({ listParsed: true, emptyNull: true, alwaysPresent: true });
});

function column(container: HTMLElement, state: string): HTMLElement {
  return container.querySelector(`.ark-tasks-board section[data-state="${state}"]`) as HTMLElement;
}

function dragCard(container: HTMLElement, to: string): void {
  const card = container.querySelector('.ark-task-card') as HTMLElement;
  card.dispatchEvent(new dom.window.Event('dragstart'));
  column(container, to).dispatchEvent(new dom.window.Event('drop'));
}

it('moves a card to another column by dragging and shows the saved status afterwards', async () => {
  let patched: { body: string; method: string } | null = null;
  const h = harness(async (url, init) => {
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
  const container = await mounted(h);
  expect(column(container, 'doing').textContent).toContain('Existing task');
  dragCard(container, 'todo');
  await vi.waitFor(() => expect(patched).not.toBeNull());
  expect(patched!.method).toBe('PATCH');
  expect(JSON.parse(patched!.body)).toEqual({ id: 'one', status: 'todo' });
  await vi.waitFor(() => expect(column(container, 'todo').textContent).toContain('Existing task'));
  expect(column(container, 'doing').textContent).not.toContain('Existing task');
  expect(container.textContent).not.toContain('任务更新失败');
  h.views.dispose();
  expect(saveResult('tasks-view-drag', { patchedMethod: patched!.method, savedStatusShown: true }))
    .toEqual({ patchedMethod: 'PATCH', savedStatusShown: true });
});

it('restores the authoritative column and shows the error when a drag update fails', async () => {
  const h = harness(async (url, init) => {
    if (url.endsWith('/tasks') && init?.method === 'PATCH') return new Response(JSON.stringify({ error: 'task does not exist: one' }), { status: 400 });
    if (url.endsWith('/tasks')) return new Response(JSON.stringify(dragged));
    throw Error(url);
  });
  const container = await mounted(h);
  dragCard(container, 'done');
  await vi.waitFor(() => expect(container.textContent).toContain('任务更新失败'));
  expect(container.textContent).toContain('task does not exist: one');
  await vi.waitFor(() => expect(column(container, 'done').textContent).not.toContain('Existing task'));
  expect(column(container, 'doing').textContent).toContain('Existing task');
  h.views.dispose();
  expect(saveResult('tasks-view-drag-error', { errorShown: true, cardRestored: true }))
    .toEqual({ errorShown: true, cardRestored: true });
});

const family = { tasks: [
  { id: 'p', title: 'Parent task', status: 'todo', due_at: null, parent: null, body: 'Parent body.',
    created_at: '2026-11-18T09:00:00+08:00', completed_at: null, path: 'Ark 工作区/tasks/p.md' },
  { id: 'c', title: 'Child task', status: 'doing', due_at: '2026-11-20T09:00:00+08:00', parent: null,
    body: 'Child body.', created_at: '2026-11-18T09:00:00+08:00', completed_at: null, path: 'Ark 工作区/tasks/c.md' },
], problems: [] };

function cardOf(container: HTMLElement, title: string): HTMLElement {
  return [...container.querySelectorAll('.ark-task-card')]
    .find(card => card.textContent!.includes(title)) as HTMLElement;
}

/** A doing task with a real start_at: the cross-day window's true origin. */
const started = { tasks: [
  { id: 's', title: 'Started task', status: 'doing', due_at: '2026-11-25T18:00:00+08:00',
    start_at: '2026-11-18T09:00:00+08:00', parent: null, body: 'Started body.',
    created_at: '2026-11-18T09:00:00+08:00', completed_at: null, path: 'Ark 工作区/tasks/s.md' },
], problems: [] };

it('edits title, due time, parent and description from the inline card editor', async () => {
  let patched: { body: string; method: string } | null = null;
  const h = harness(async (url, init) => {
    if (url.endsWith('/tasks') && init?.method === 'PATCH') {
      patched = { body: String(init.body), method: init.method };
      return new Response(JSON.stringify({ id: 'c', title: 'Renamed child', status: 'doing', due_at: '2026-11-25T18:00:00+08:00', parent: 'p', path: 'Ark 工作区/tasks/c.md' }));
    }
    if (url.endsWith('/tasks')) {
      const saved = patched
        ? family.tasks.map(task => task.id === 'c' ? { ...task, title: 'Renamed child', due_at: '2026-11-25T18:00:00+08:00', parent: 'p' } : task)
        : family.tasks;
      return new Response(JSON.stringify({ tasks: saved, problems: [] }));
    }
    throw Error(url);
  });
  const container = await mounted(h, 'Child task');
  const child = cardOf(container, 'Child task');
  child.click(); // card click = inline edit
  expect(child.classList.contains('editing')).toBe(true);
  expect(child.draggable).toBe(false); // dragging stops while the editor is open
  const editor = () => child.querySelector('.ark-task-editor') as HTMLElement;
  expect(editor().hidden).toBe(false);
  expect((editor().querySelector('input.ark-task-title') as HTMLInputElement).value).toBe('Child task');
  expect((editor().querySelector('input.ark-task-due') as HTMLInputElement).value).toBe('2026-11-20T09:00:00+08:00');
  // the editor refills the description from the note body the backend serves
  expect((editor().querySelector('textarea.ark-task-description') as HTMLTextAreaElement).value).toBe('Child body.');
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
  await vi.waitFor(() => expect(container.textContent).toContain('Renamed child'));
  expect(container.querySelector('.ark-task-card.editing')).toBeNull();
  expect(container.textContent).not.toContain('任务更新失败');
  h.views.dispose();
  expect(saveResult('tasks-view-edit', { patchedFields: Object.keys(JSON.parse(patched!.body)).sort(), editorClosed: true }))
    .toEqual({ patchedFields: ['description', 'due_at', 'id', 'parent', 'title'], editorClosed: true });
});

it('renders the note body as the card description and refills the editor from it', async () => {
  const h = harness(async url => {
    if (url.endsWith('/tasks')) return new Response(JSON.stringify(family));
    throw Error(url);
  });
  const container = await mounted(h, 'Child task');
  // GET /tasks serves the note body as `body`; the card shows it as the description
  const child = cardOf(container, 'Child task');
  const desc = child.querySelector('.ark-tasks-card-desc');
  expect(desc).not.toBeNull();
  expect(desc!.textContent).toBe('Child body.');
  const parent = cardOf(container, 'Parent task');
  expect(parent.querySelector('.ark-tasks-card-desc')!.textContent).toBe('Parent body.');
  // the inline editor refills from the same served field
  child.click();
  expect((child.querySelector('textarea.ark-task-description') as HTMLTextAreaElement).value).toBe('Child body.');
  h.views.dispose();
});

it('reloads the authoritative card and shows the error when a card edit fails', async () => {
  let patches = 0;
  let loads = 0;
  const h = harness(async (url, init) => {
    if (url.endsWith('/tasks') && init?.method === 'PATCH') {
      patches++;
      return new Response(JSON.stringify({ error: 'due_at must include a UTC offset' }), { status: 400 });
    }
    if (url.endsWith('/tasks')) {
      loads++;
      return new Response(JSON.stringify(family));
    }
    throw Error(url);
  });
  const container = await mounted(h, 'Child task');
  const child = cardOf(container, 'Child task');
  child.click();
  const editor = () => child.querySelector('.ark-task-editor') as HTMLElement;
  expect(editor().hidden).toBe(false);
  (editor().querySelector('input.ark-task-title') as HTMLInputElement).value = 'Should not persist';
  (editor().querySelector('input.ark-task-due') as HTMLInputElement).value = '2026-11-25T18:00:00';
  (editor().querySelector('button.ark-task-save') as HTMLButtonElement).click();
  await vi.waitFor(() => expect(container.textContent).toContain('任务更新失败'));
  expect(container.textContent).toContain('due_at must include a UTC offset');
  await vi.waitFor(() => expect(loads).toBeGreaterThan(1)); // the authoritative list is re-read
  expect(container.querySelector('.ark-task-card.editing')).toBeNull(); // the editor does not keep a stale draft
  expect(container.textContent).toContain('Child task');
  expect(container.textContent).not.toContain('Should not persist');
  h.views.dispose();
  expect(saveResult('tasks-view-edit-error', { errorShown: true, authoritativeReload: true, editorClosed: true }))
    .toEqual({ errorShown: true, authoritativeReload: true, editorClosed: true });
});

it('restores the card when the inline editor is cancelled or Escape is pressed', async () => {
  let patches = 0;
  const h = harness(async (url, init) => {
    if (url.endsWith('/tasks') && init?.method === 'PATCH') {
      patches++;
      return new Response(JSON.stringify({ id: 'c', title: 'Renamed child', status: 'doing', due_at: null, parent: null, path: 'Ark 工作区/tasks/c.md' }));
    }
    if (url.endsWith('/tasks')) return new Response(JSON.stringify(family));
    throw Error(url);
  });
  const container = await mounted(h, 'Child task');
  const child = cardOf(container, 'Child task');
  child.click();
  let editor = child.querySelector('.ark-task-editor') as HTMLElement;
  expect(editor.hidden).toBe(false);
  (editor.querySelector('input.ark-task-title') as HTMLInputElement).value = 'Discarded';
  (editor.querySelector('button.ark-task-cancel') as HTMLButtonElement).click();
  expect(editor.hidden).toBe(true);
  expect(child.classList.contains('editing')).toBe(false);
  expect(child.textContent).toContain('Child task');
  expect(patches).toBe(0);

  child.click();
  editor = child.querySelector('.ark-task-editor') as HTMLElement;
  expect(editor.hidden).toBe(false);
  (editor.querySelector('input.ark-task-title') as HTMLInputElement).value = 'Discarded again';
  document.dispatchEvent(new dom.window.KeyboardEvent('keydown', { key: 'Escape' }));
  expect(editor.hidden).toBe(true);
  expect(child.textContent).toContain('Child task');
  expect(patches).toBe(0);
  h.views.dispose();
});

it('shows the parent relation on the child card after a split', async () => {
  const split = { tasks: [
    { id: 'p', title: 'Parent task', status: 'doing', due_at: null, parent: null, path: 'Ark 工作区/tasks/p.md' },
    { id: 'c1', title: 'Child task', status: 'todo', due_at: null, parent: 'p', path: 'Ark 工作区/tasks/c1.md' },
  ], problems: [] };
  const h = harness(async url => {
    if (url.endsWith('/tasks')) return new Response(JSON.stringify(split));
    throw Error(url);
  });
  const container = await mounted(h, 'Child task');
  const cards = [...container.querySelectorAll('.ark-task-card')];
  expect(cards).toHaveLength(2);
  // exactly one relation label, on the child card; the parent card carries none
  const labels = [...container.querySelectorAll('.ark-task-parent-label')] as HTMLElement[];
  expect(labels).toHaveLength(1);
  expect(labels[0].textContent).toBe('↳ Parent task');
  const childCard = cards.find(card => card.textContent!.includes('Child task'))!;
  expect(childCard.querySelector('.ark-task-parent-label')).not.toBeNull();
  h.views.dispose();
  expect(saveResult('tasks-view-parent-relation', { childShowsParent: true, parentShowsNone: true }))
    .toEqual({ childShowsParent: true, parentShowsNone: true });
});

/* --------------------------------------------------------- 统计与聚焦条 -- */

/** Fixture judged against the frozen clock 2026-11-19T18:00 local: two overdue
 * (one of them earlier today), one due later today, one future, one no due, one done. */
function focusFixture(offset: string) {
  return { tasks: [
    { id: 't1', title: 'Overdue task', status: 'todo', due_at: `2026-11-17T09:00:00${offset}`, path: 'p1.md' },
    { id: 't2', title: 'Past-today task', status: 'doing', due_at: `2026-11-19T09:00:00${offset}`, path: 'p2.md' },
    { id: 't3', title: 'Today task', status: 'doing', due_at: `2026-11-19T20:00:00${offset}`, path: 'p3.md' },
    { id: 't4', title: 'Future task', status: 'todo', due_at: `2026-11-25T09:00:00${offset}`, path: 'p4.md' },
    { id: 't5', title: 'No due task', status: 'todo', due_at: null, path: 'p5.md' },
    { id: 't6', title: 'Done task', status: 'done', due_at: `2026-11-16T09:00:00${offset}`, path: 'p6.md' },
  ], problems: [] };
}

const FROZEN_NOW = () => new Date('2026-11-19T18:00:00'); // parsed in the machine zone

function chipCount(container: HTMLElement, stat: string): string {
  const b = container.querySelector(`.ark-tasks-chip[data-stat="${stat}"] b`);
  return b ? b.textContent! : 'missing';
}

it('counts overdue, today, todo, doing and all tasks like tasks_today', async () => {
  vi.useFakeTimers({ now: FROZEN_NOW(), shouldAdvanceTime: true });
  const fixture = focusFixture(localOffset());
  const h = harness(async url => {
    if (url.endsWith('/tasks')) return new Response(JSON.stringify(fixture));
    throw Error(url);
  });
  const container = await mounted(h, 'Overdue task');
  expect(chipCount(container, 'over')).toBe('2'); // unfinished with due before now (earlier days and earlier today)
  expect(chipCount(container, 'today')).toBe('1'); // unfinished due later on today's own-offset calendar day
  expect(chipCount(container, 'todo')).toBe('3');
  expect(chipCount(container, 'doing')).toBe('2');
  expect(chipCount(container, 'all')).toBe('6');
  h.views.dispose();
});

it('renders the focus bar for overdue and due-today tasks with relative times', async () => {
  vi.useFakeTimers({ now: FROZEN_NOW(), shouldAdvanceTime: true });
  const offset = localOffset();
  const h = harness(async url => {
    if (url.endsWith('/tasks')) return new Response(JSON.stringify(focusFixture(offset)));
    throw Error(url);
  });
  const container = await mounted(h, 'Overdue task');
  const focus = container.querySelector('.ark-tasks-focus') as HTMLElement;
  expect(focus).not.toBeNull();
  expect(focus.classList.contains('critical')).toBe(true); // an overdue item makes it critical
  expect(focus.querySelector('.ark-tasks-focus-head')!.textContent).toContain('逾期 2');
  expect(focus.querySelector('.ark-tasks-focus-head')!.textContent).toContain('今日到期 1');
  const items = [...container.querySelectorAll('.ark-tasks-focus-item')];
  expect(items).toHaveLength(3);
  expect(items[0].classList.contains('over')).toBe(true);
  expect(items[0].textContent).toContain('Overdue task');
  expect(items[0].textContent).toContain('逾期 2 天');
  expect(items[0].querySelector('.ark-tasks-when')!.getAttribute('title')).toBe(`2026-11-17T09:00:00${offset}`);
  expect(items[1].textContent).toContain('Past-today task');
  expect(items[1].textContent).toContain('已过期');
  expect(items[2].classList.contains('today')).toBe(true);
  expect(items[2].textContent).toContain('Today task');
  expect(items[2].textContent).toContain('20:00 · 2 小时后');

  const head = focus.querySelector('.ark-tasks-focus-head') as HTMLElement;
  head.click();
  expect(focus.classList.contains('closed')).toBe(true);
  head.click();
  expect(focus.classList.contains('closed')).toBe(false);
  h.views.dispose();
});

it('hides the focus bar when nothing is overdue or due today', async () => {
  // Without this the fixture's "future" due date drifts into the past and the bar appears on its
  // own - which is exactly what happened once the wall clock passed 2026-11-25.
  vi.useFakeTimers({ now: FROZEN_NOW(), shouldAdvanceTime: true });
  const offset = localOffset();
  const calm = { tasks: focusFixture(offset).tasks.filter(t => ['t4', 't5', 't6'].includes(t.id)), problems: [] };
  const h = harness(async url => {
    if (url.endsWith('/tasks')) return new Response(JSON.stringify(calm));
    throw Error(url);
  });
  const container = await mounted(h, 'Future task');
  expect(container.querySelector('.ark-tasks-focus')).toBeNull();
  h.views.dispose();
});

it('marks a focus item done from the check button', async () => {
  vi.useFakeTimers({ now: FROZEN_NOW(), shouldAdvanceTime: true });
  const offset = localOffset();
  let patched: { body: string; method: string } | null = null;
  const h = harness(async (url, init) => {
    if (url.endsWith('/tasks') && init?.method === 'PATCH') {
      patched = { body: String(init.body), method: init.method };
      return new Response(JSON.stringify({ id: 't1', title: 'Overdue task', status: 'done', due_at: `2026-11-17T09:00:00${offset}`, path: 'p1.md' }));
    }
    if (url.endsWith('/tasks')) {
      const tasks = focusFixture(offset).tasks.map(t => patched && t.id === 't1' ? { ...t, status: 'done' } : t);
      return new Response(JSON.stringify({ tasks, problems: [] }));
    }
    throw Error(url);
  });
  const container = await mounted(h, 'Overdue task');
  const check = [...container.querySelectorAll('.ark-tasks-focus-item')]
    .find(item => item.textContent!.includes('Overdue task'))!
    .querySelector('.ark-tasks-check') as HTMLButtonElement;
  check.click();
  await vi.waitFor(() => expect(patched).not.toBeNull());
  expect(patched!.method).toBe('PATCH');
  expect(JSON.parse(patched!.body)).toEqual({ id: 't1', status: 'done' });
  await vi.waitFor(() => expect(container.querySelectorAll('.ark-tasks-focus-item')).toHaveLength(2));
  expect(container.textContent).not.toContain('任务更新失败');
  h.views.dispose();
});

it('shows the error and reloads when marking a focus item done fails', async () => {
  vi.useFakeTimers({ now: FROZEN_NOW(), shouldAdvanceTime: true });
  const offset = localOffset();
  const h = harness(async (url, init) => {
    if (url.endsWith('/tasks') && init?.method === 'PATCH') return new Response(JSON.stringify({ error: 'task does not exist: t1' }), { status: 400 });
    if (url.endsWith('/tasks')) return new Response(JSON.stringify(focusFixture(offset)));
    throw Error(url);
  });
  const container = await mounted(h, 'Overdue task');
  const check = container.querySelector('.ark-tasks-check') as HTMLButtonElement;
  check.click();
  await vi.waitFor(() => expect(container.textContent).toContain('任务更新失败'));
  expect(container.textContent).toContain('task does not exist: t1');
  expect(container.querySelectorAll('.ark-tasks-focus-item')).toHaveLength(3); // authoritative list is shown again
  h.views.dispose();
});

/* --------------------------------- oi-02：本周收敛 + 看板过滤器（独立状态 A） -- */

/** Frozen at Thu 2026-11-19 local: the machine-local ISO week is Mon 11-16 .. Sun 11-22;
 * the completions on 11-10 / 10-05 / 2025-09-09 fall outside it. Tag counts:
 * 工作 x5, 报告 x2, 生活 x1, 阅读 x2 (first appearance: 报告 before 阅读). */
function orgFixture(offset: string) {
  return { tasks: [
    { id: 'b1', title: 'Paper experiments', status: 'doing', due_at: `2026-11-20T18:00:00${offset}`,
      tags: ['工作', '报告'], body: 'draft section two', completed_at: null, path: 'Ark 工作区/tasks/b1.md' },
    { id: 'b2', title: 'Reply reviewers', status: 'todo', due_at: null,
      tags: ['工作'], body: 'two major comments', completed_at: null, path: 'Ark 工作区/tasks/b2.md' },
    { id: 'b3', title: 'Weekend laundry', status: 'todo', due_at: null,
      tags: ['生活'], body: '', completed_at: null, path: 'Ark 工作区/tasks/b3.md' },
    { id: 'd1', title: 'Fetch fix', status: 'done', due_at: null,
      tags: ['工作'], completed_at: `2026-11-18T15:00:00${offset}`, path: 'Ark 工作区/tasks/d1.md' },
    { id: 'd2', title: 'Deploy note', status: 'done', due_at: null,
      tags: ['工作', '报告'], completed_at: `2026-11-16T10:00:00${offset}`, path: 'Ark 工作区/tasks/d2.md' },
    { id: 'd3', title: 'Older fix', status: 'done', due_at: null,
      tags: ['工作'], completed_at: `2026-11-10T09:00:00${offset}`, path: 'Ark 工作区/tasks/d3.md' },
    { id: 'd4', title: 'October reading', status: 'done', due_at: null,
      tags: ['阅读'], completed_at: `2026-10-05T09:00:00${offset}`, path: 'Ark 工作区/tasks/d4.md' },
    { id: 'd5', title: 'Last year reading', status: 'done', due_at: null,
      tags: ['阅读'], completed_at: `2025-09-09T09:00:00${offset}`, path: 'Ark 工作区/tasks/d5.md' },
  ], problems: [] };
}

function boardCards(container: HTMLElement): string[] {
  return [...container.querySelectorAll('.ark-tasks-board .ark-task-card .ark-tasks-card-title')]
    .map(title => title.textContent!);
}

it('matches the shared year-export keyword cases on the board and in the workbench', async () => {
  const fixture = parityFixture as {
    completed_at: string;
    tasks: { id: string; title: string; body: string }[];
    queries: { name: string; query: string }[];
  };
  vi.useFakeTimers({ now: new Date(fixture.completed_at), shouldAdvanceTime: true });
  const pathFor = (id: string) => `Ark 工作区/tasks/${id}.md`;
  const tasks = fixture.tasks.map(task => ({
    ...task, status: 'done', due_at: null, completed_at: fixture.completed_at, path: pathFor(task.id),
  }));
  const h = harness(async (url, init) => {
    if (url.endsWith('/tasks') && (!init?.method || init.method === 'GET')) {
      return new Response(JSON.stringify({ tasks, problems: [] }));
    }
    throw Error(url);
  });
  const container = await mounted(h, tasks[0].title);
  openWeek(container);
  container.querySelector<HTMLButtonElement>('.ark-tasks-wtab[data-tab="year"]')!.click();

  const renderedPaths = (selector: string) => {
    h.openNote.mockClear();
    for (const button of container.querySelectorAll<HTMLButtonElement>(selector)) button.click();
    return h.openNote.mock.calls.map(([path]) => path).sort();
  };
  const requests = h.fetcher.mock.calls.length;
  for (const testCase of [{ name: 'omitted', query: '' }, ...fixture.queries]) {
    for (const [searchSelector, openSelector] of [
      ['.ark-tasks-bsearch', '.ark-tasks-board .ark-tasks-card-title'],
      ['.ark-tasks-wsearch', '.ark-tasks-wb-year .ark-tasks-dopen'],
    ]) {
      const search = container.querySelector<HTMLInputElement>(searchSelector)!;
      search.value = testCase.query;
      search.dispatchEvent(new dom.window.Event('input', { bubbles: true }));
      expect.soft(renderedPaths(openSelector), `${testCase.name} in ${searchSelector}`)
        .toEqual(runtimeParity.expected[testCase.name].map(pathFor).sort());
    }
  }
  expect(h.fetcher).toHaveBeenCalledTimes(requests);
  h.views.dispose();
});

it('keeps only this ISO week\'s completions in the done column and points earlier ones to the workbench', async () => {
  vi.useFakeTimers({ now: FROZEN_NOW(), shouldAdvanceTime: true });
  const offset = localOffset();
  const h = harness(async url => {
    if (url.endsWith('/tasks')) return new Response(JSON.stringify(orgFixture(offset)));
    throw Error(url);
  });
  const container = await mounted(h, 'Paper experiments');
  const doneColumn = () => column(container, 'done');
  // only the two completions inside the machine-local ISO week remain visible
  expect([...doneColumn().querySelectorAll('.ark-task-card .ark-tasks-card-title')].map(t => t.textContent))
    .toEqual(['Fetch fix', 'Deploy note']);
  expect(doneColumn().querySelector('.ark-tasks-col-count')!.textContent).toBe('本周 2');
  // the earlier completions collapse into one pointer to the workbench month/year views
  expect(doneColumn().querySelector('.ark-tasks-more-done')!.textContent)
    .toBe('更早（有完成时间）的 3 条完成 → 见工作台 月 / 年视图');
  // the workbench still consumes the full history: October stays in the year heat
  openWeek(container);
  ([...container.querySelectorAll('.ark-tasks-wtab')]
    .find(t => (t as HTMLElement).dataset.tab === 'year') as HTMLElement).click();
  const yearPanel = container.querySelector('.ark-tasks-wb-year') as HTMLElement;
  const cell10 = [...yearPanel.querySelectorAll('.ark-tasks-ycell')]
    .find(c => (c as HTMLElement).dataset.month === '10')!;
  expect(cell10.textContent).toContain('1');
  // the stat chips keep counting everything; only the columns converge
  expect(chipCount(container, 'all')).toBe('8');
  h.views.dispose();
});

it('keeps completions without completed_at out of the earlier pointer count: no invented date', async () => {
  vi.useFakeTimers({ now: FROZEN_NOW(), shouldAdvanceTime: true });
  const offset = localOffset();
  const h = harness(async url => {
    if (url.endsWith('/tasks')) return new Response(JSON.stringify({ tasks: [
      { id: 'o1', title: 'Open item', status: 'todo', due_at: null, tags: null, completed_at: null, path: 'Ark 工作区/tasks/o1.md' },
      // one dated completion outside the machine-local ISO week
      { id: 'd1', title: 'Fetch fix', status: 'done', due_at: null, tags: null,
        completed_at: `2026-11-10T09:00:00${offset}`, path: 'Ark 工作区/tasks/d1.md' },
      // done without a stamp (hand-stamped or legacy): the backend's completion list
      // 口径 skips it, so the pointer must not silently count it either
      { id: 'd2', title: 'Hand-stamped done', status: 'done', due_at: null, tags: null,
        completed_at: null, path: 'Ark 工作区/tasks/d2.md' },
    ], problems: [] }));
    throw Error(url);
  });
  const container = await mounted(h, 'Open item');
  const doneColumn = () => column(container, 'done');
  // the undated completion stays converged out of the column: no day, no invented date
  expect([...doneColumn().querySelectorAll('.ark-tasks-card-title')].map(t => t.textContent)).toEqual([]);
  // and it is absent from the pointer count, which only honest completions with a
  // completed_at may enter (the backend's completion-list 口径 is the authority)
  expect(doneColumn().querySelector('.ark-tasks-more-done')!.textContent)
    .toBe('更早（有完成时间）的 1 条完成 → 见工作台 月 / 年视图');
  h.views.dispose();
});

it('filters the board with its own tag chips and keyword search, independent of the workbench', async () => {
  vi.useFakeTimers({ now: FROZEN_NOW(), shouldAdvanceTime: true });
  const offset = localOffset();
  const h = harness(async url => {
    if (url.endsWith('/tasks')) return new Response(JSON.stringify(orgFixture(offset)));
    throw Error(url);
  });
  const container = await mounted(h, 'Paper experiments');
  // chips are derived from the served tags, sorted by occurrence with 全部 first
  // (ties keep first-appearance order: 报告 and 阅读 both count 2)
  const chipRow = () => container.querySelector('.ark-tasks-bchips') as HTMLElement;
  const chips = () => [...chipRow().querySelectorAll('.ark-tasks-fchip')] as HTMLElement[];
  expect(chips().map(c => c.textContent)).toEqual(['全部', '工作', '报告', '阅读', '生活']);
  (chips().find(c => c.textContent === '工作') as HTMLElement).click();
  // column-major DOM order; Older fix (completed last week) stays converged into
  // the pointer even under the filter: 4 cards + 更早（有完成时间）的 1 条 = the 5 matches
  expect(boardCards(container)).toEqual(['Reply reviewers', 'Paper experiments', 'Fetch fix', 'Deploy note']);
  expect(chips().find(c => c.textContent === '工作')!.classList.contains('ark-tasks-fchip-on')).toBe(true);
  // the stat chips follow the board scope while it is active
  expect(chipCount(container, 'todo')).toBe('1');
  expect(chipCount(container, 'doing')).toBe('1');
  expect(chipCount(container, 'all')).toBe('5');
  expect(column(container, 'done').querySelector('.ark-tasks-more-done')!.textContent)
    .toBe('更早（有完成时间）的 1 条完成 → 见工作台 月 / 年视图');

  // keyword search over title and body, case-insensitive
  const search = container.querySelector('.ark-tasks-bsearch') as HTMLInputElement;
  const type = (value: string) => { search.value = value; search.dispatchEvent(new dom.window.Event('input', { bubbles: true })); };
  type('PAPER');
  expect(boardCards(container)).toEqual(['Paper experiments']);

  // the workbench ignores the board filter entirely: same stats with the filter on
  openWeek(container);
  const stat = (name: string) =>
    container.querySelector(`.ark-tasks-wb-stat[data-stat="${name}"] .num`)!.textContent;
  expect(stat('done')).toBe('2'); // both this-week completions, board search notwithstanding

  // zero matches show the no-match hint in every column
  (chips().find(c => c.textContent === '全部') as HTMLElement).click();
  type('不存在的词');
  expect(boardCards(container)).toEqual([]);
  const empties = [...container.querySelectorAll('.ark-tasks-col .ark-tasks-empty')] as HTMLElement[];
  expect(empties).toHaveLength(3);
  expect(empties.every(e => e.textContent === '没有匹配的任务')).toBe(true);

  // the search state survives a data reload (it is view state, not form state)
  type('PAPER');
  const taskCalls = () => h.fetcher.mock.calls.filter(([url]) => String(url).endsWith('/tasks')).length;
  (container.querySelector('.ark-tasks-refresh') as HTMLButtonElement).click();
  await vi.waitFor(() => expect(taskCalls()).toBe(2));
  expect(boardCards(container)).toEqual(['Paper experiments']);
  h.views.dispose();
});

/* --------------------------------------------------------- 日历选择器 -- */

it('fills due inputs with an offset timestamp from the calendar and clears it', async () => {
  const h = harness(async url => {
    if (url.endsWith('/tasks')) return new Response(JSON.stringify(family));
    throw Error(url);
  });
  const container = await mounted(h, 'Child task');
  const offset = localOffset();
  const now = new Date();
  const month = `${now.getFullYear()}-${pad(now.getMonth() + 1)}`;
  const cal = () => dom.window.document.querySelector('.ark-tasks-cal') as HTMLElement;

  // the create form's due input opens the shared calendar
  const dueInput = container.querySelector('input.ark-task-due') as HTMLInputElement;
  dueInput.click();
  expect(cal().hidden).toBe(false);
  const day = (n: string) => [...dom.window.document.querySelectorAll('.ark-tasks-cal-day')]
    .find(button => button.textContent === n) as HTMLButtonElement;
  day('15').click();
  expect(dueInput.value).toBe(`${month}-15T09:00:00${offset}`);

  // the picked time is included when another day is chosen
  (dom.window.document.querySelector('.ark-tasks-cal-time') as HTMLInputElement).value = '10:30';
  day('16').click();
  expect(dueInput.value).toBe(`${month}-16T10:30:00${offset}`);

  // today composes the current calendar day
  (dom.window.document.querySelector('.ark-tasks-cal-today') as HTMLButtonElement).click();
  expect(dueInput.value).toBe(`${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}T10:30:00${offset}`);

  // clear empties the field (no due) and closes the calendar
  (dom.window.document.querySelector('.ark-tasks-cal-clear') as HTMLButtonElement).click();
  expect(dueInput.value).toBe('');
  expect(cal().hidden).toBe(true);

  // the inline editor's due input shares the same calendar; it opens on the
  // month of the value it already holds (2026-11 from the family fixture)
  const child = cardOf(container, 'Child task');
  child.click();
  const editorDue = child.querySelector('input.ark-task-due') as HTMLInputElement;
  editorDue.click();
  expect(cal().hidden).toBe(false);
  day('25').click();
  expect(editorDue.value).toBe(`2026-11-25T09:00:00${offset}`);
  h.views.dispose();
});

it('mounts the shared calendar on document.body so a transformed panel cannot hijack the fixed positioning', async () => {
  const h = harness(async url => {
    if (url.endsWith('/tasks')) return new Response(JSON.stringify(family));
    throw Error(url);
  });
  const container = await mounted(h, 'Child task');
  const cal = dom.window.document.querySelector('.ark-tasks-cal') as HTMLElement;
  expect(cal).not.toBeNull();
  // the real defect: appended to the view container, a transformed Obsidian panel
  // becomes the containing block for `position:fixed` and the picker disappears
  expect(cal.parentElement).toBe(dom.window.document.body);
  expect(container.querySelector('.ark-tasks-cal')).toBeNull(); // exactly one instance, outside the view
  disposeMount!(); // what mount added to the document, mount's disposer removes again
  expect(dom.window.document.querySelector('.ark-tasks-cal')).toBeNull();
});

it('opens the calendar for a due input that was created after the last bind pass (event delegation)', async () => {
  const h = harness(async url => {
    if (url.endsWith('/tasks')) return new Response(JSON.stringify(family));
    throw Error(url);
  });
  const container = await mounted(h, 'Child task');
  // a freshly re-rendered editor carries a due input no bind pass ever saw;
  // only delegation on the document can catch it (the second real defect)
  const fresh = document.createElement('input');
  fresh.className = 'ark-task-due ark-tasks-due-input';
  container.querySelector('.ark-tasks-board')!.append(fresh);
  fresh.click();
  const cal = dom.window.document.querySelector('.ark-tasks-cal') as HTMLElement;
  expect(cal).not.toBeNull();
  expect(cal.hidden).toBe(false);
  // the delegated calendar fills the fresh input like any other
  const day = [...dom.window.document.querySelectorAll('.ark-tasks-cal-day')]
    .find(button => button.textContent === '21') as HTMLButtonElement;
  day.click();
  const now = new Date();
  expect(fresh.value).toBe(`${now.getFullYear()}-${pad(now.getMonth() + 1)}-21T09:00:00${localOffset()}`);
});

it('fills start inputs from the same shared calendar as the due inputs', async () => {
  const h = harness(async url => {
    if (url.endsWith('/tasks')) return new Response(JSON.stringify(started));
    throw Error(url);
  });
  const container = await mounted(h, 'Started task');
  const offset = localOffset();
  const now = new Date();
  const month = `${now.getFullYear()}-${pad(now.getMonth() + 1)}`;
  const cal = () => dom.window.document.querySelector('.ark-tasks-cal') as HTMLElement;
  const day = (n: string) => [...dom.window.document.querySelectorAll('.ark-tasks-cal-day')]
    .find(button => button.textContent === n) as HTMLButtonElement;

  // the create form's start input opens the one shared calendar and fills
  // the same offset-ISO spelling as the due input
  (container.querySelector('.ark-tasks-new') as HTMLButtonElement).click();
  const startInput = container.querySelector('input.ark-task-start') as HTMLInputElement;
  startInput.click();
  expect(cal().hidden).toBe(false);
  day('15').click();
  expect(startInput.value).toBe(`${month}-15T09:00:00${offset}`);
  (dom.window.document.querySelector('.ark-tasks-cal-clear') as HTMLButtonElement).click();
  expect(startInput.value).toBe(''); // cleared start = no start
  expect(cal().hidden).toBe(true);

  // the inline editor prefills start_at from the task (null/missing = empty)
  // and its calendar opens on the prefilled value's month
  const card = cardOf(container, 'Started task');
  card.click();
  const editorStart = card.querySelector('input.ark-task-start') as HTMLInputElement;
  expect(editorStart.value).toBe('2026-11-18T09:00:00+08:00');
  editorStart.click();
  expect(cal().hidden).toBe(false);
  day('20').click();
  expect(editorStart.value).toBe(`2026-11-20T09:00:00${offset}`);
  h.views.dispose();
});

it('sends start_at in the editor patch only when it changed: new value, null on clear, key omitted when untouched', async () => {
  let start: string | null = '2026-11-18T09:00:00+08:00';
  let patched: string | null = null;
  const task = () => ({ id: 's', title: 'Started task', status: 'doing',
    due_at: '2026-11-25T18:00:00+08:00', start_at: start, parent: null, body: 'Started body.',
    path: 'Ark 工作区/tasks/s.md' });
  const h = harness(async (url, init) => {
    if (url.endsWith('/tasks') && init?.method === 'PATCH') {
      const body = JSON.parse(String(init.body)) as { start_at?: string | null };
      if (body.start_at !== undefined) start = body.start_at; // the backend writes only an explicit key
      patched = JSON.stringify(body);
      return new Response(JSON.stringify(task()));
    }
    if (url.endsWith('/tasks')) return new Response(JSON.stringify({ tasks: [task()], problems: [] }));
    throw Error(url);
  });
  const container = await mounted(h, 'Started task');
  const saveWith = async (mutate: (start: HTMLInputElement) => void): Promise<Record<string, unknown>> => {
    const card = cardOf(container, 'Started task');
    card.click();
    const editor = card.querySelector('.ark-task-editor') as HTMLElement;
    expect(editor.hidden).toBe(false);
    mutate(editor.querySelector('input.ark-task-start') as HTMLInputElement);
    (editor.querySelector('button.ark-task-save') as HTMLButtonElement).click();
    await vi.waitFor(() => expect(patched).not.toBeNull());
    await vi.waitFor(() => expect(container.querySelector('.ark-task-card.editing')).toBeNull()); // re-rendered from the save
    const payload = JSON.parse(patched!) as Record<string, unknown>;
    patched = null;
    return payload;
  };
  const base = { id: 's', title: 'Started task', due_at: '2026-11-25T18:00:00+08:00', parent: null, description: 'Started body.' };

  // changed: the patch carries the new value
  const changed = await saveWith(input => { input.value = '2026-11-24T08:30:00+08:00'; });
  expect(changed).toEqual({ ...base, start_at: '2026-11-24T08:30:00+08:00' });

  // cleared (calendar "清除" or emptied): the patch carries null to clear
  const cleared = await saveWith(input => { input.value = ''; });
  expect(cleared).toEqual({ ...base, start_at: null });

  // untouched: the key is omitted entirely — the backend's "key absent = no change"
  const untouched = await saveWith(() => {});
  expect('start_at' in untouched).toBe(false);
  expect(untouched).toEqual(base);
  h.views.dispose();
});

it('sends tags in the editor patch only when changed: new list, null on clear, key omitted when untouched', async () => {
  const original = ['North, East', '  "quoted"  ', 'first\r\nsecond', '\uFEFF', '报告'];
  let tags: string[] | null = original;
  let patched: string | null = null;
  const task = () => ({ id: 'g', title: 'Tagged task', status: 'doing',
    due_at: null, tags, parent: null, body: 'Tagged body.', start_at: null, created_at: null,
    completed_at: null, path: 'Ark 工作区/tasks/g.md' });
  const h = harness(async (url, init) => {
    if (url.endsWith('/tasks') && init?.method === 'PATCH') {
      const body = JSON.parse(String(init.body)) as { tags?: string[] | null };
      if (body.tags !== undefined) tags = body.tags; // the backend writes only an explicit key
      patched = JSON.stringify(body);
      return new Response(JSON.stringify(task()));
    }
    if (url.endsWith('/tasks')) return new Response(JSON.stringify({ tasks: [task()], problems: [] }));
    throw Error(url);
  });
  const container = await mounted(h, 'Tagged task');
  const saveWith = async (mutate: (input: HTMLInputElement) => void): Promise<Record<string, unknown>> => {
    const card = cardOf(container, 'Tagged task');
    card.click();
    const editor = card.querySelector('.ark-task-editor') as HTMLElement;
    expect(editor.hidden).toBe(false);
    mutate(editor.querySelector('input.ark-task-tags') as HTMLInputElement);
    (editor.querySelector('button.ark-task-save') as HTMLButtonElement).click();
    await vi.waitFor(() => expect(patched).not.toBeNull());
    await vi.waitFor(() => expect(container.querySelector('.ark-task-card.editing')).toBeNull()); // re-rendered from the save
    const payload = JSON.parse(patched!) as Record<string, unknown>;
    patched = null;
    return payload;
  };
  const base = { id: 'g', title: 'Tagged task', due_at: null, parent: null, description: 'Tagged body.' };
  expect(await saveWith(() => {})).toEqual(base);

  // Append without retyping the tags already in the field. The next GET returns the PATCHed tags.
  const appended = await saveWith(input => { input.value += ', Work'; });
  expect(appended).toEqual({ ...base, tags: [...original, 'Work'] });
  const reloaded = cardOf(container, 'Tagged task');
  const chips = [...reloaded.querySelectorAll('.ark-tasks-card-meta .ark-tasks-tag:not(.ark-tasks-tag-id):not(.ark-tasks-tag-nodue):not(.ark-tasks-tag-over):not(.ark-tasks-tag-today)')];
  expect(chips.map(chip => chip.textContent)).toEqual([...original, 'Work']);

  // Save the reloaded form untouched, then remove just one tag from it.
  expect(await saveWith(() => {})).toEqual(base);
  const removed = await saveWith(input => { input.value = input.value.replace('报告, ', ''); });
  expect(removed).toEqual({ ...base, tags: [...original.slice(0, -1), 'Work'] });

  // An unfinished quoted tag is a local error, not an update or a lost draft.
  const card = cardOf(container, 'Tagged task');
  card.click();
  const editor = card.querySelector('.ark-task-editor') as HTMLElement;
  const input = editor.querySelector('input.ark-task-tags') as HTMLInputElement;
  input.value = '"North, East';
  (editor.querySelector('button.ark-task-save') as HTMLButtonElement).click();
  expect(container.textContent).toContain('标签格式无效');
  expect(patched).toBeNull();
  expect(editor.hidden).toBe(false);
  expect(input.value).toBe('"North, East');
  (editor.querySelector('button.ark-task-cancel') as HTMLButtonElement).click();

  // cleared (emptied): the patch carries null to clear
  const cleared = await saveWith(input => { input.value = ''; });
  expect(cleared).toEqual({ ...base, tags: null });

  h.views.dispose();
  expect(saveResult('tasks-view-edit-tags', { changedList: true, nullClears: true, omittedUntouched: true }))
    .toEqual({ changedList: true, nullClears: true, omittedUntouched: true });
});

it('renders the served tags as neutral chips on the card in served order, none without tags', async () => {
  const tagged = { tasks: [
    { id: 't1', title: 'Tagged card', status: 'todo', due_at: null, tags: ['工作', '报告'], body: '', path: 'Ark 工作区/tasks/t1.md' },
    { id: 't2', title: 'Untagged card', status: 'todo', due_at: null, tags: null, body: '', path: 'Ark 工作区/tasks/t2.md' },
  ], problems: [] };
  const h = harness(async url => {
    if (url.endsWith('/tasks')) return new Response(JSON.stringify(tagged));
    throw Error(url);
  });
  const container = await mounted(h, 'Tagged card');
  // the neutral chip carries the plain ark-tasks-tag base only (no variant class),
  // so :not() over the badge variants counts exactly the tag chips
  const neutralChips = (card: HTMLElement) =>
    [...card.querySelectorAll('.ark-tasks-card-meta .ark-tasks-tag:not(.ark-tasks-tag-id):not(.ark-tasks-tag-nodue):not(.ark-tasks-tag-over):not(.ark-tasks-tag-today)')];
  const chips = neutralChips(cardOf(container, 'Tagged card'));
  expect(chips.map(chip => chip.textContent)).toEqual(['工作', '报告']); // the served order, one chip per tag
  expect(neutralChips(cardOf(container, 'Untagged card')).length).toBe(0);
  h.views.dispose();
  expect(saveResult('tasks-view-card-tags', { chipsInOrder: true, noneWithoutTags: true }))
    .toEqual({ chipsInOrder: true, noneWithoutTags: true });
});

/* ---------------------- 工作台（布局 A）：折叠区 / 周月年 / 生成按钮 ---------------------- */

/** A Thursday; the machine-local week runs Mon 2026-11-16 .. Sun 2026-11-22. */
function wbFixture(offset: string) {
  return { tasks: [
    // spans the whole displayed week and beyond: bar 16→22 with a target-date note
    { id: 'w1', title: 'Writing the paper experiments', status: 'doing', due_at: `2026-11-25T18:00:00${offset}`,
      start_at: `2026-11-16T09:00:00${offset}`, completed_at: null, path: 'Ark 工作区/tasks/w1.md' },
    // no start_at: the honest "from today" window start
    { id: 'w2', title: 'Cleaning the old notes', status: 'doing', due_at: `2026-11-20T18:00:00${offset}`,
      start_at: null, completed_at: null, path: 'Ark 工作区/tasks/w2.md' },
    // started earlier this week, due Friday
    { id: 'w3', title: 'Reviewing the drafts', status: 'doing', due_at: `2026-11-21T12:00:00${offset}`,
      start_at: `2026-11-17T09:00:00${offset}`, completed_at: null, path: 'Ark 工作区/tasks/w3.md' },
    // plain todo, overdue, lands as a single-day red bar
    { id: 'w4', title: 'Overdue reply', status: 'todo', due_at: `2026-11-17T09:00:00${offset}`,
      start_at: null, completed_at: null, path: 'Ark 工作区/tasks/w4.md' },
    // done this week: a green one-day bar on the completion day
    { id: 'w5', title: 'Fixing the fetcher', status: 'done', due_at: `2026-11-15T09:00:00${offset}`,
      start_at: null, completed_at: `2026-11-18T15:00:00${offset}`, path: 'Ark 工作区/tasks/w5.md' },
  ], problems: [] };
}

function workbench(container: HTMLElement): HTMLElement {
  return container.querySelector('.ark-tasks-workbench') as HTMLElement;
}

it('adds a collapsible workbench below the board: collapsed by default, week/month/year tabs, no day tab', async () => {
  let refreshed = false;
  const h = harness(async url => {
    if (url.endsWith('/tasks')) {
      const tasks = refreshed
        ? [...family.tasks, { id: 'r', title: 'Reload marker', status: 'todo', due_at: null, path: 'r.md' }]
        : family.tasks;
      return new Response(JSON.stringify({ tasks, problems: [] }));
    }
    throw Error(url);
  });
  const container = await mounted(h, 'Child task');
  const wb = workbench(container);
  expect(wb).not.toBeNull();
  // layout A: the board stays untouched, the workbench is a section below it
  const children = [...container.children];
  expect(children.indexOf(wb)).toBeGreaterThan(children.indexOf(container.querySelector('.ark-tasks-board') as HTMLElement));
  expect(wb.classList.contains('ark-tasks-wb-closed')).toBe(true); // collapsed by default
  const body = wb.querySelector('.ark-tasks-wb-body') as HTMLElement;
  expect(body.hidden).toBe(true);
  // the header bar toggles it open...
  (wb.querySelector('.ark-tasks-wb-head') as HTMLElement).click();
  expect(wb.classList.contains('ark-tasks-wb-closed')).toBe(false);
  expect(body.hidden).toBe(false);
  // ...and the session-local open state survives a data reload
  refreshed = true;
  (container.querySelector('.ark-tasks-refresh') as HTMLButtonElement).click();
  await vi.waitFor(() => expect(container.textContent).toContain('Reload marker')); // the reload really happened
  const reopened = workbench(container);
  expect(reopened.classList.contains('ark-tasks-wb-closed')).toBe(false);
  expect((reopened.querySelector('.ark-tasks-wb-body') as HTMLElement).hidden).toBe(false);
  // exactly three tabs: the day view is deliberately absent (the focus bar owns "now")
  const tabs = [...reopened.querySelectorAll('.ark-tasks-wtab')].map(t => t.textContent);
  expect(tabs).toEqual(['周', '月', '年']);
  h.views.dispose();
});

function openWeek(container: HTMLElement): void {
  (workbench(container).querySelector('.ark-tasks-wb-head') as HTMLElement).click();
}

function barOf(container: HTMLElement, title: string): HTMLElement {
  return [...container.querySelectorAll('.ark-tasks-wbar')]
    .find(bar => bar.textContent!.includes(title)) as HTMLElement;
}

it('renders the week overlay: continuous doing bars, lane packing and the honest from-today note', async () => {
  vi.useFakeTimers({ now: FROZEN_NOW(), shouldAdvanceTime: true });
  const offset = localOffset();
  const h = harness(async url => {
    if (url.endsWith('/tasks')) return new Response(JSON.stringify(wbFixture(offset)));
    throw Error(url);
  });
  const container = await mounted(h, 'Writing the paper experiments');
  openWeek(container);
  // seven day columns, Monday first, today marked in the head and the background
  const head = [...container.querySelectorAll('.ark-tasks-wk-head > div')] as HTMLElement[];
  expect(head).toHaveLength(7);
  expect(head[3]!.classList.contains('ark-tasks-wk-today')).toBe(true); // Thu 11-19
  expect(head[3]!.textContent).toContain('11-19');
  const cols = [...container.querySelectorAll('.ark-tasks-wk-cols > div')] as HTMLElement[];
  expect(cols).toHaveLength(7);
  expect(cols[3]!.classList.contains('ark-tasks-wk-today')).toBe(true);

  // started Monday: the doing bar spans the whole week and notes the out-of-week target
  const w1 = barOf(container, 'Writing the paper experiments');
  expect(w1.classList.contains('ark-tasks-wbar-doing')).toBe(true);
  expect(w1.style.left).toBe('calc(0% + 3px)'); // the v6 prototype positioning formula
  expect(w1.style.width).toBe('calc(100% - 6px)');
  expect(w1.style.top).toBe('4px'); // lane 0
  expect(w1.textContent).toContain('→ 11-25');
  // the start_at-less doing task starts from today and says so
  const w2 = barOf(container, 'Cleaning the old notes');
  expect(w2.textContent).toContain('从今天');
  expect(w2.style.top).toBe('64px'); // packed into lane 2 behind the longer bars
  // the mid-week doing task takes lane 1
  expect(barOf(container, 'Reviewing the drafts').style.top).toBe('34px');
  // plain todo: one red one-day bar on its due day with the overdue count
  const w4 = barOf(container, 'Overdue reply');
  expect(w4.classList.contains('ark-tasks-wbar-over')).toBe(true);
  expect(w4.textContent).toContain('逾期 2 天');
  expect(w4.style.top).toBe('64px');
  // done: a green one-day bar on the completion day only
  const w5 = barOf(container, 'Fixing the fetcher');
  expect(w5.classList.contains('ark-tasks-wbar-done')).toBe(true);
  expect(w5.style.top).toBe('64px');
  expect(container.querySelectorAll('.ark-tasks-wb-week .ark-tasks-wbar')).toHaveLength(5); // todo/done never span

  // the stats row is computed from the same list response
  const stat = (name: string) =>
    container.querySelector(`.ark-tasks-wb-stat[data-stat="${name}"] .num`)!.textContent;
  expect(stat('cutoff')).toBe('3'); // w2/w3/w4 fall due this week; w1 is due next week
  expect(stat('done')).toBe('1'); // w5 completed this week
  expect(stat('backlog')).toBe('1'); // the overdue backlog
  expect(stat('rate')).toBe('25%'); // 1 done / (1 done + 3 due)
  h.views.dispose();
});

/* ticket 06 end-to-end: a task created with a start_at window (start Tue 11-17,
 * due Fri 11-20) must stretch across the day columns from its real start day —
 * the entry the create form and the editor now feed. */
it('lays a doing bar across the days from start_at to due_at in the week overlay', async () => {
  vi.useFakeTimers({ now: FROZEN_NOW(), shouldAdvanceTime: true });
  const offset = localOffset();
  const h = harness(async url => {
    if (url.endsWith('/tasks')) return new Response(JSON.stringify({ tasks: [
      { id: 'x', title: 'Cross-day stretch', status: 'doing',
        due_at: `2026-11-20T18:00:00${offset}`, start_at: `2026-11-17T09:00:00${offset}`,
        completed_at: null, path: 'Ark 工作区/tasks/x.md' },
    ], problems: [] }));
    throw Error(url);
  });
  const container = await mounted(h, 'Cross-day stretch');
  openWeek(container);
  const bar = barOf(container, 'Cross-day stretch');
  expect(bar.classList.contains('ark-tasks-wbar-doing')).toBe(true);
  // starts on the start_at day (Tuesday, the second of seven columns) and runs
  // through the due day (Friday): 4 of 7 columns wide (1/7 and 4/7 as jsdom
  // serializes the calc percentages)
  expect(bar.style.left).toBe('calc(14.2857% + 3px)');
  expect(bar.style.width).toBe('calc(57.1429% - 6px)');
  expect(bar.textContent).not.toContain('从今天'); // a real start_at needs no honest-approximation note
  h.views.dispose();
});

it('marks a doing bar that started before the week window with the same ↳ continuation the month rows use', async () => {
  vi.useFakeTimers({ now: FROZEN_NOW(), shouldAdvanceTime: true });
  const offset = localOffset();
  const h = harness(async url => {
    if (url.endsWith('/tasks')) return new Response(JSON.stringify({ tasks: [
      // started Thursday 11-12, the displayed week begins Monday 11-16: carried over
      { id: 'c1', title: 'Carried over from last week', status: 'doing',
        due_at: `2026-11-25T18:00:00${offset}`, start_at: `2026-11-12T09:00:00${offset}`,
        completed_at: null, path: 'Ark 工作区/tasks/c1.md' },
    ], problems: [] }));
    throw Error(url);
  });
  const container = await mounted(h, 'Carried over from last week');
  openWeek(container);
  const bar = barOf(container, 'Carried over from last week');
  expect(bar.classList.contains('ark-tasks-wbar-doing')).toBe(true);
  // one rule for both modes: the ↳ title plus the elapsed-days note, as in the month rows
  expect(bar.textContent).toContain('↳ Carried over from last week');
  expect(bar.textContent).toContain('+4 天');
  expect(bar.textContent).toContain('→ 11-25'); // the out-of-window target date still shows
  expect(bar.style.left).toBe('calc(0% + 3px)'); // still clamped to the window start
  h.views.dispose();
});

it('opens the task note when a week bar is clicked', async () => {
  vi.useFakeTimers({ now: FROZEN_NOW(), shouldAdvanceTime: true });
  const offset = localOffset();
  const h = harness(async url => {
    if (url.endsWith('/tasks')) return new Response(JSON.stringify(wbFixture(offset)));
    throw Error(url);
  });
  const container = await mounted(h, 'Writing the paper experiments');
  openWeek(container);
  barOf(container, 'Writing the paper experiments').click();
  expect(h.openNote).toHaveBeenCalledWith('Ark 工作区/tasks/w1.md');
  h.views.dispose();
});

it('renders the month overlay by week rows with ↳ continuations, paging and the today cell', async () => {
  vi.useFakeTimers({ now: FROZEN_NOW(), shouldAdvanceTime: true });
  const offset = localOffset();
  const h = harness(async url => {
    if (url.endsWith('/tasks')) return new Response(JSON.stringify(wbFixture(offset)));
    throw Error(url);
  });
  const container = await mounted(h, 'Writing the paper experiments');
  openWeek(container); // expand
  ([...container.querySelectorAll('.ark-tasks-wtab')]
    .find(t => (t as HTMLElement).dataset.tab === 'month') as HTMLElement).click();
  const panel = () => container.querySelector('.ark-tasks-wb-month') as HTMLElement;
  expect(panel().hidden).toBe(false);
  expect((container.querySelector('.ark-tasks-wb-week') as HTMLElement).hidden).toBe(true); // tabs switch, nothing duplicated
  expect(panel().querySelector('.ark-tasks-mtitle')!.textContent).toBe('2026 年 11 月');

  const rows = [...panel().querySelectorAll('.ark-tasks-mrow')] as HTMLElement[];
  expect(rows).toHaveLength(6); // November 2026 spans Oct 26 .. Dec 6 in Monday rows
  const todayCell = panel().querySelector('.ark-tasks-mcell.ark-tasks-mtoday') as HTMLElement;
  expect(todayCell).not.toBeNull();
  expect(todayCell.querySelector('.ark-tasks-mday')!.textContent).toBe('19');
  expect(panel().querySelectorAll('.ark-tasks-mdim').length).toBeGreaterThan(0); // leading days dimmed
  const cell18 = rows[3]!.querySelectorAll('.ark-tasks-mcell')[2] as HTMLElement; // the 16..22 row, third cell
  expect(cell18.textContent).toContain('✓1'); // w5 completed on the 18th

  // the long doing task fills the 16..22 row completely and notes the target date
  const w1row = rows[3]!.querySelector('.ark-tasks-wbar') as HTMLElement;
  expect(w1row.style.width).toBe('calc(100% - 6px)');
  expect(w1row.style.top).toBe('24px'); // day labels keep a visible gap above the overlay
  expect(w1row.textContent).toContain('→ 11-25');
  // ...and continues into the 23..29 row with the ↳ elapsed-days annotation,
  // ending on the real due day (inside this row, so no target-date note there)
  const continuation = rows[4]!.querySelector('.ark-tasks-wbar') as HTMLElement;
  expect(continuation.textContent).toContain('↳ Writing the paper experiments');
  expect(continuation.textContent).toContain('+7 天');
  expect(continuation.textContent).not.toContain('→');
  // the start_at-less doing task keeps the honest note in the month too
  const monthBars = rows.flatMap(row => [...row.querySelectorAll('.ark-tasks-wbar')]);
  expect(monthBars.some(b => b.textContent!.includes('从今天'))).toBe(true);

  // the stats row follows the displayed month
  const stat = (name: string) =>
    container.querySelector(`.ark-tasks-wb-stat[data-stat="${name}"] .num`)!.textContent;
  expect(stat('cutoff')).toBe('4'); // w1..w4 all fall due in November
  expect(stat('done')).toBe('1');
  expect(stat('rate')).toBe('20%'); // 1 / (1 + 4)

  // paging: next, previous, and back to the current month
  (panel().querySelector('.ark-tasks-mnext') as HTMLButtonElement).click();
  expect(panel().querySelector('.ark-tasks-mtitle')!.textContent).toBe('2026 年 12 月');
  (panel().querySelector('.ark-tasks-mprev') as HTMLButtonElement).click();
  expect(panel().querySelector('.ark-tasks-mtitle')!.textContent).toBe('2026 年 11 月');
  (panel().querySelector('.ark-tasks-mnow') as HTMLButtonElement).click();
  expect(panel().querySelector('.ark-tasks-mtitle')!.textContent).toBe('2026 年 11 月');
  h.views.dispose();
});

it('renders the year heat cards by completed_at month and dives into the month view on click', async () => {
  vi.useFakeTimers({ now: FROZEN_NOW(), shouldAdvanceTime: true });
  const offset = localOffset();
  const yearFixture = { tasks: [
    { id: 'y1', title: 'October one', status: 'done', due_at: null, completed_at: `2026-10-05T10:00:00${offset}`, path: 'y1.md' },
    { id: 'y2', title: 'October two', status: 'done', due_at: null, completed_at: `2026-10-08T10:00:00${offset}`, path: 'y2.md' },
    { id: 'y3', title: 'October three', status: 'done', due_at: null, completed_at: `2026-10-12T10:00:00${offset}`, path: 'y3.md' },
    { id: 'y4', title: 'August one', status: 'done', due_at: null, completed_at: `2026-08-02T10:00:00${offset}`, path: 'y4.md' },
    { id: 'y5', title: 'November done', status: 'done', due_at: null, completed_at: `2026-11-18T15:00:00${offset}`, path: 'y5.md' },
    { id: 'y6', title: 'September overdue', status: 'todo', due_at: `2026-09-15T09:00:00${offset}`, completed_at: null, path: 'y6.md' },
  ], problems: [] };
  const h = harness(async url => {
    if (url.endsWith('/tasks')) return new Response(JSON.stringify(yearFixture));
    throw Error(url);
  });
  const container = await mounted(h, 'October one');
  openWeek(container);
  ([...container.querySelectorAll('.ark-tasks-wtab')]
    .find(t => (t as HTMLElement).dataset.tab === 'year') as HTMLElement).click();
  const panel = () => container.querySelector('.ark-tasks-wb-year') as HTMLElement;
  expect(panel().hidden).toBe(false);
  const cells = [...panel().querySelectorAll('.ark-tasks-ycell')] as HTMLElement[];
  expect(cells).toHaveLength(12); // one card per month
  const cellOf = (month: string) => cells.find(c => c.dataset.month === month)!;
  // depth levels follow the completion counts (lv0 0 / lv1 1-2 / lv2 3-5 / lv3 6+)
  expect(cellOf('10')!.textContent).toContain('3');
  expect(cellOf('10')!.classList.contains('ark-tasks-ylv2')).toBe(true);
  expect(cellOf('8')!.classList.contains('ark-tasks-ylv1')).toBe(true);
  expect(cellOf('11')!.classList.contains('ark-tasks-ylv1')).toBe(true);
  expect(cellOf('1')!.classList.contains('ark-tasks-ylv0')).toBe(true);
  // months holding currently-overdue deadlines carry the red dot
  expect(cellOf('9')!.querySelector('.ark-tasks-yodot')).not.toBeNull();
  expect(cellOf('10')!.querySelector('.ark-tasks-yodot')).toBeNull();
  // a cell click dives into that month of the month tab
  cellOf('10')!.click();
  expect(panel().hidden).toBe(true);
  const monthPanel = container.querySelector('.ark-tasks-wb-month') as HTMLElement;
  expect(monthPanel.hidden).toBe(false);
  expect(monthPanel.querySelector('.ark-tasks-mtitle')!.textContent).toBe('2026 年 10 月');
  // the stats row follows the dive
  const stat = (name: string) =>
    container.querySelector(`.ark-tasks-wb-stat[data-stat="${name}"] .num`)!.textContent;
  expect(stat('done')).toBe('3');
  expect(stat('cutoff')).toBe('0');
  expect(stat('rate')).toBe('100%');
  h.views.dispose();
});

it('posts the period to the reviews route and toasts the returned file path', async () => {
  let posted: { url: string; method: string; body: string } | null = null;
  const h = harness(async (url, init) => {
    if (url.endsWith('/reviews') && init?.method === 'POST') {
      posted = { url, method: init.method, body: String(init.body) };
      // the route's real contract: the note's vault-relative path (the data_dir name
      // is configurable, so the view never reconstructs the prefix)
      return new Response(JSON.stringify({ path: 'Ark 工作区/tasks/reviews/2026-W47.md' }));
    }
    if (url.endsWith('/tasks')) return new Response(JSON.stringify(family));
    throw Error(url);
  });
  const container = await mounted(h, 'Child task');
  openWeek(container);
  const weekBtn = container.querySelector('.ark-tasks-gen[data-period="week"]') as HTMLButtonElement;
  expect(weekBtn).not.toBeNull();
  weekBtn.click();
  await vi.waitFor(() => expect(posted).not.toBeNull());
  expect(posted!.url.endsWith('/v1/plugins/tasks/reviews')).toBe(true);
  expect(posted!.method).toBe('POST');
  expect(JSON.parse(posted!.body)).toEqual({ period: 'week' });
  // the toast carries exactly the returned vault-relative path and the [[link]] hint:
  // no reassembled prefix (that would double the data_dir the server already included)
  await vi.waitFor(() => {
    const toast = dom.window.document.querySelector('.ark-tasks-toast') as HTMLElement;
    expect(toast).not.toBeNull();
    expect(toast.hidden).toBe(false);
    expect(toast.textContent).toBe('已生成周报：Ark 工作区/tasks/reviews/2026-W47.md（可撤销快照，可 [[链接]]）');
  });
  // the generate buttons live in the workbench only; the board area stays clean
  const bench = workbench(container);
  for (const gen of [...container.querySelectorAll('.ark-tasks-gen')]) {
    expect(bench.contains(gen as Node)).toBe(true);
  }
  h.views.dispose();
});

it('shows the server reason when generating a review fails', async () => {
  const h = harness(async (url, init) => {
    if (url.endsWith('/reviews') && init?.method === 'POST') {
      return new Response(JSON.stringify({ error: 'nothing completed this period' }), { status: 400 });
    }
    if (url.endsWith('/tasks')) return new Response(JSON.stringify(family));
    throw Error(url);
  });
  const container = await mounted(h, 'Child task');
  openWeek(container);
  (container.querySelector('.ark-tasks-gen[data-period="month"]') as HTMLButtonElement).click();
  await vi.waitFor(() => expect(container.textContent).toContain('生成失败'));
  expect(container.textContent).toContain('nothing completed this period');
  // no success toast on failure
  expect(((dom.window.document.querySelector('.ark-tasks-toast') as HTMLElement) || { hidden: true }).hidden).toBe(true);
  h.views.dispose();
});



it('opens the task note from the card title and the editor from the card body', async () => {
  const h = harness(async url => {
    if (url.endsWith('/tasks')) return new Response(JSON.stringify(initial));
    throw Error(url);
  });
  const container = await mounted(h);
  const card = container.querySelector('.ark-task-card') as HTMLElement;
  (card.querySelector('.ark-tasks-card-title') as HTMLButtonElement).click();
  expect(h.openNote).toHaveBeenCalledWith('Ark 工作区/tasks/one.md');
  expect(container.querySelector('.ark-task-card.editing')).toBeNull();

  card.click(); // body click edits in place, it does not navigate
  expect(h.openNote).toHaveBeenCalledTimes(1);
  expect(card.classList.contains('editing')).toBe(true);
  h.views.dispose();
});

it('reloads the authoritative list when the refresh button is clicked', async () => {
  let title = 'Existing task';
  const h = harness(async url => {
    if (url.endsWith('/tasks')) {
      return new Response(JSON.stringify({ tasks: [{ id: 'one', title, status: 'doing', due_at: null, path: 'Ark 工作区/tasks/one.md' }], problems: [] }));
    }
    throw Error(url);
  });
  const container = await mounted(h);
  title = 'Edited in Markdown';
  (container.querySelector('.ark-tasks-refresh') as HTMLButtonElement).click();
  await vi.waitFor(() => expect(container.textContent).toContain('Edited in Markdown'));
  h.views.dispose();
});

it('renders file problems from the list response', async () => {
  const broken = { tasks: initial.tasks, problems: [{ path: 'Ark 工作区/tasks/broken.md', error: 'invalid frontmatter' }] };
  const h = harness(async url => {
    if (url.endsWith('/tasks')) return new Response(JSON.stringify(broken));
    throw Error(url);
  });
  const container = await mounted(h);
  expect(container.textContent).toContain('Ark 工作区/tasks/broken.md: invalid frontmatter');
  h.views.dispose();
});

/* ------------------- oi-02：回顾筛选（独立状态 B）/ 精力流向 / 完成清单 / 生成条 -- */

function wchipsOf(container: HTMLElement): HTMLElement[] {
  return [...container.querySelectorAll('.ark-tasks-wb-filter .ark-tasks-fchip')] as HTMLElement[];
}

function pickChip(chips: HTMLElement[], label: string): void {
  (chips.find(c => c.textContent === label) as HTMLElement).click();
}

it('filters by the literal all tag without clearing either tag filter', async () => {
  vi.useFakeTimers({ now: FROZEN_NOW(), shouldAdvanceTime: true });
  const offset = localOffset();
  const tasks = [
    { id: 'literal', title: 'Literal tag', tags: ['all', 'Work'], day: '19' },
    { id: 'other', title: 'Other tag', tags: ['Work'], day: '18' },
    { id: 'untagged', title: 'Untagged', tags: null, day: '17' },
  ].map(({ id, title, tags, day }) => ({ id, title, tags, status: 'done', body: '',
    due_at: null, start_at: null, parent: null, created_at: null,
    completed_at: `2026-11-${day}T10:00:00${offset}`, path: `Ark 工作区/tasks/${id}.md` }));
  const posts: unknown[] = [];
  const h = harness(async (url, init) => {
    if (url.endsWith('/tasks')) return new Response(JSON.stringify({ tasks, problems: [] }));
    if (url.endsWith('/reviews') && init?.method === 'POST') {
      posts.push(JSON.parse(String(init.body)));
      return new Response(JSON.stringify({ path: 'Ark 工作区/tasks/reviews/2026.md' }));
    }
    throw Error(url);
  });
  const container = await mounted(h, 'Literal tag');
  openWeek(container);
  container.querySelector<HTMLElement>('.ark-tasks-wtab[data-tab="year"]')!.click();
  const boardChips = () => [...container.querySelectorAll<HTMLElement>('.ark-tasks-bchips .ark-tasks-fchip')];
  const active = (chips: HTMLElement[]) => chips.filter(c => c.classList.contains('ark-tasks-fchip-on')).map(c => c.textContent);
  const yearTitles = () => [...container.querySelectorAll('.ark-tasks-wb-year .ark-tasks-dlist .ark-tasks-ditem-main b')].map(t => t.textContent);
  const flowNames = () => [...container.querySelectorAll<HTMLElement>('.ark-tasks-wb-year .ark-tasks-flow-name')];
  const generate = () => container.querySelector<HTMLElement>('.ark-tasks-gen[data-period="year"]')!.click();
  const allTitles = ['Literal tag', 'Other tag', 'Untagged'];

  pickChip(boardChips(), 'all');
  const boardMatches = boardCards(container);
  expect(boardMatches).toEqual(['Literal tag']);
  expect(active(boardChips())).toEqual(['all']);
  expect(active(wchipsOf(container))).toEqual(['全部']);
  expect(yearTitles()).toEqual(allTitles);

  pickChip(wchipsOf(container), 'all');
  expect(yearTitles()).toEqual(['Literal tag']);
  expect(active(wchipsOf(container))).toEqual(['all']);
  expect(flowNames().map(n => n.textContent)).toEqual(['Work']);
  pickChip(boardChips(), '全部');
  expect(boardCards(container)).toHaveLength(3);
  expect(active(wchipsOf(container))).toEqual(['all']);

  pickChip(wchipsOf(container), '全部');
  expect(yearTitles()).toEqual(allTitles);
  pickChip(flowNames(), 'all');
  const reviewMatches = yearTitles();
  expect(reviewMatches).toEqual(['Literal tag']);
  expect(active(wchipsOf(container))).toEqual(['all']);
  expect(active(boardChips())).toEqual(['全部']);
  generate();
  await vi.waitFor(() => expect(posts).toEqual([{ period: 'year', tags: ['all'] }]));

  pickChip(wchipsOf(container), '全部');
  expect(yearTitles()).toEqual(allTitles);
  generate();
  await vi.waitFor(() => expect(posts).toEqual([{ period: 'year', tags: ['all'] }, { period: 'year' }]));
  saveResult('tasks-view-literal-all-filter', { boardMatches, reviewMatches, posts });
  h.views.dispose();
});

it('gives the workbench its own review filter row that recomputes every panel', async () => {
  vi.useFakeTimers({ now: FROZEN_NOW(), shouldAdvanceTime: true });
  const offset = localOffset();
  const h = harness(async url => {
    if (url.endsWith('/tasks')) return new Response(JSON.stringify(orgFixture(offset)));
    throw Error(url);
  });
  const container = await mounted(h, 'Paper experiments');
  openWeek(container);
  const filterRow = () => container.querySelector('.ark-tasks-wb-filter') as HTMLElement;
  expect(wchipsOf(container).map(c => c.textContent)).toEqual(['全部', '工作', '报告', '阅读', '生活']);
  const stat = (name: string) =>
    container.querySelector(`.ark-tasks-wb-stat[data-stat="${name}"] .num`)!.textContent;
  expect(stat('done')).toBe('2'); // d1 + d2 completed inside the current week

  pickChip(wchipsOf(container), '阅读');
  expect(stat('done')).toBe('0'); // no 阅读 completion inside the current week
  expect(filterRow().querySelector('.ark-tasks-wb-filter-note')!.textContent).toBe('当前回顾筛选：阅读');
  expect(wchipsOf(container).find(c => c.textContent === '阅读')!.classList.contains('ark-tasks-fchip-on')).toBe(true);
  // the board keeps its own scope: the same visible cards before and after the
  // review filter flipped (three done ones stay converged into the pointer) —
  // the two filters never touch each other
  expect(boardCards(container)).toEqual(['Reply reviewers', 'Weekend laundry', 'Paper experiments', 'Fetch fix', 'Deploy note']);

  // the year heat recomputes under the filter: only the October reading stays
  ([...container.querySelectorAll('.ark-tasks-wtab')]
    .find(t => (t as HTMLElement).dataset.tab === 'year') as HTMLElement).click();
  const cells = () => [...(container.querySelector('.ark-tasks-wb-year') as HTMLElement)
    .querySelectorAll('.ark-tasks-ycell')] as HTMLElement[];
  const cellOf = (month: string) => cells().find(c => c.dataset.month === month)!;
  expect(cellOf('10').textContent).toContain('1');
  expect(cellOf('11').textContent).toContain('0');

  // the keyword search recomputes the same panels and shows in the note
  pickChip(wchipsOf(container), '全部');
  const wsearch = container.querySelector('.ark-tasks-wsearch') as HTMLInputElement;
  wsearch.value = 'laundry';
  wsearch.dispatchEvent(new dom.window.Event('input', { bubbles: true }));
  expect(filterRow().querySelector('.ark-tasks-wb-filter-note')!.textContent)
    .toBe('当前回顾筛选：全部标签 · “laundry”');
  expect(stat('done')).toBe('0'); // Weekend laundry is not done, so nothing counts
  expect(cellOf('10').textContent).toContain('0');

  // clearing the filter restores the unfiltered view and empties the note
  pickChip(wchipsOf(container), '全部');
  wsearch.value = '';
  wsearch.dispatchEvent(new dom.window.Event('input', { bubbles: true }));
  expect(filterRow().querySelector('.ark-tasks-wb-filter-note')!.textContent).toBe('');
  expect(stat('done')).toBe('2');
  expect(cellOf('11').textContent).toContain('3'); // d1/d2/d3 in November
  // the review filter also survives a data reload
  const taskCalls = () => h.fetcher.mock.calls.filter(([url]) => String(url).endsWith('/tasks')).length;
  (container.querySelector('.ark-tasks-refresh') as HTMLButtonElement).click();
  await vi.waitFor(() => expect(taskCalls()).toBe(2));
  expect(stat('done')).toBe('2');
  h.views.dispose();
});

/** Six 2026 completions: 工作 x3 (f1/f2/f3), 报告 x2 (f1/f5), 阅读 x2 (f4/f5),
 * 出差 x1 (f2), 计划 x1 (f6, alone - its co-occurrence is empty). */
function flowFixture(offset: string) {
  return { tasks: [
    { id: 'f1', title: 'One draft', status: 'done', due_at: null, tags: ['工作', '报告'],
      completed_at: `2026-03-05T10:00:00${offset}`, path: 'Ark 工作区/tasks/f1.md' },
    { id: 'f2', title: 'Two trips', status: 'done', due_at: null, tags: ['工作', '出差'],
      completed_at: `2026-05-06T10:00:00${offset}`, path: 'Ark 工作区/tasks/f2.md' },
    { id: 'f3', title: 'Three fixes', status: 'done', due_at: null, tags: ['工作'],
      completed_at: `2026-08-07T10:00:00${offset}`, path: 'Ark 工作区/tasks/f3.md' },
    { id: 'f4', title: 'Four books', status: 'done', due_at: null, tags: ['阅读'],
      completed_at: `2026-09-08T10:00:00${offset}`, path: 'Ark 工作区/tasks/f4.md' },
    { id: 'f5', title: 'Five notes', status: 'done', due_at: null, tags: ['阅读', '报告'],
      completed_at: `2026-11-09T10:00:00${offset}`, path: 'Ark 工作区/tasks/f5.md' },
    { id: 'f6', title: 'Six plans', status: 'done', due_at: null, tags: ['计划'],
      completed_at: `2026-06-06T10:00:00${offset}`, path: 'Ark 工作区/tasks/f6.md' },
  ], problems: [] };
}

it('renders the year tag distribution and drills into co-occurrence with clickable labels', async () => {
  vi.useFakeTimers({ now: FROZEN_NOW(), shouldAdvanceTime: true });
  const offset = localOffset();
  const h = harness(async url => {
    if (url.endsWith('/tasks')) return new Response(JSON.stringify(flowFixture(offset)));
    throw Error(url);
  });
  const container = await mounted(h, 'One draft');
  openWeek(container);
  ([...container.querySelectorAll('.ark-tasks-wtab')]
    .find(t => (t as HTMLElement).dataset.tab === 'year') as HTMLElement).click();
  const panel = () => container.querySelector('.ark-tasks-wb-year') as HTMLElement;
  const rows = () => [...panel().querySelectorAll('.ark-tasks-frow')] as HTMLElement[];
  const names = () => rows().map(r => r.querySelector('.ark-tasks-flow-name')!.textContent);

  // distribution: the year's completions by tag, top first, share in percent
  // (the count order is deterministic; ties keep the newest-first completions' order)
  expect(names()).toEqual(['工作', '阅读', '报告', '计划', '出差']);
  expect(rows()[0].querySelector('.ark-tasks-flow-fill')!.textContent).toBe('3');
  expect((rows()[0].querySelector('.ark-tasks-flow-fill') as HTMLElement).style.width).toBe('50%');
  expect(rows()[0].querySelector('.ark-tasks-flow-n')!.textContent).toBe('50%');
  expect(rows()[4].querySelector('.ark-tasks-flow-n')!.textContent).toBe('17%');
  expect(panel().querySelector('.ark-tasks-flow-note')!.textContent).toContain('当年完成数按标签');

  // filtering 工作 turns the flow into the co-occurrence make-up (no 工作 itself)
  pickChip(wchipsOf(container), '工作');
  expect(names()).toEqual(['出差', '报告']);
  expect(rows()[0].querySelector('.ark-tasks-flow-fill')!.textContent).toBe('1');
  expect(panel().querySelector('.ark-tasks-flow-note')!.textContent)
    .toBe('含「工作」的 3 件完成的标签构成 · 点击标签名切换筛选');

  // clicking a flow label switches the review filter (drill down without the chip row)
  ([...panel().querySelectorAll('.ark-tasks-flow-name')]
    .find(n => n.textContent === '报告') as HTMLElement).click();
  expect(wchipsOf(container).find(c => c.textContent === '报告')!.classList.contains('ark-tasks-fchip-on')).toBe(true);
  expect(names()).toEqual(['阅读', '工作']);
  expect(panel().querySelector('.ark-tasks-flow-note')!.textContent)
    .toBe('含「报告」的 2 件完成的标签构成 · 点击标签名切换筛选');

  // a filter whose completions carry no other tags shows the empty wording
  pickChip(wchipsOf(container), '计划');
  expect(panel().querySelector('.ark-tasks-flow-empty')!.textContent).toBe('没有共现标签');

  // back to 全部: the distribution also recomputes with the keyword search
  pickChip(wchipsOf(container), '全部');
  const wsearch = container.querySelector('.ark-tasks-wsearch') as HTMLInputElement;
  wsearch.value = 'three';
  wsearch.dispatchEvent(new dom.window.Event('input', { bubbles: true }));
  expect(names()).toEqual(['工作']);
  expect(rows()[0].querySelector('.ark-tasks-flow-n')!.textContent).toBe('100%');
  h.views.dispose();
});

it('lists the month and year completions with tags, date and an open entry, following filter and paging', async () => {
  vi.useFakeTimers({ now: FROZEN_NOW(), shouldAdvanceTime: true });
  const offset = localOffset();
  const h = harness(async url => {
    if (url.endsWith('/tasks')) return new Response(JSON.stringify(orgFixture(offset)));
    throw Error(url);
  });
  const container = await mounted(h, 'Paper experiments');
  openWeek(container);
  // both lists live in the DOM at once, so every query scopes to its own panel
  const items = () => [...container.querySelectorAll('.ark-tasks-wb-month .ark-tasks-ditem')] as HTMLElement[];
  const yearItems = () => [...container.querySelectorAll('.ark-tasks-wb-year .ark-tasks-ditem')] as HTMLElement[];
  const titles = () => items().map(i => i.querySelector('b')!.textContent);
  const yearTitles = () => yearItems().map(i => i.querySelector('b')!.textContent);
  const monthPanel = () => container.querySelector('.ark-tasks-wb-month') as HTMLElement;

  ([...container.querySelectorAll('.ark-tasks-wtab')]
    .find(t => (t as HTMLElement).dataset.tab === 'month') as HTMLElement).click();
  // November 2026 newest first: 11-18, 11-16, 11-10
  expect(titles()).toEqual(['Fetch fix', 'Deploy note', 'Older fix']);
  const first = items()[0];
  expect(first.querySelector('.ark-tasks-ditem-when')!.textContent).toBe('✓ 2026-11-18');
  expect([...first.querySelectorAll('.ark-tasks-ditem-tags .ark-tasks-tag')].map(t => t.textContent))
    .toEqual(['工作']);
  (first.querySelector('.ark-tasks-dopen') as HTMLButtonElement).click();
  expect(h.openNote).toHaveBeenCalledWith('Ark 工作区/tasks/d1.md');
  expect(monthPanel().querySelector('.ark-tasks-h2-pill')!.textContent).toBe('3 件');

  // paging to a month without completions shows the filtered-empty state
  (monthPanel().querySelector('.ark-tasks-mnext') as HTMLButtonElement).click();
  expect(monthPanel().querySelector('.ark-tasks-empty')!.textContent)
    .toBe('当前回顾筛选下本月没有完成记录');
  (monthPanel().querySelector('.ark-tasks-mnow') as HTMLButtonElement).click();
  expect(titles()).toHaveLength(3);

  // the month list follows the review filter
  pickChip(wchipsOf(container), '生活');
  expect(titles()).toHaveLength(0);
  expect(monthPanel().querySelector('.ark-tasks-empty')!.textContent)
    .toBe('当前回顾筛选下本月没有完成记录');

  // the year list consumes the full history and follows the filter too
  ([...container.querySelectorAll('.ark-tasks-wtab')]
    .find(t => (t as HTMLElement).dataset.tab === 'year') as HTMLElement).click();
  pickChip(wchipsOf(container), '阅读');
  expect(yearTitles()).toEqual(['October reading']);
  expect(yearItems()[0].querySelector('.ark-tasks-ditem-when')!.textContent).toBe('✓ 2026-10-05');
  pickChip(wchipsOf(container), '全部');
  expect(yearTitles()).toEqual(['Fetch fix', 'Deploy note', 'Older fix', 'October reading']);
  expect(container.querySelector('.ark-tasks-wb-year .ark-tasks-h2-pill')!.textContent).toBe('4 件');
  h.views.dispose();
});

it('places the generate bar under the workbench head above the filter row and sends the review filter', async () => {
  vi.useFakeTimers({ now: FROZEN_NOW(), shouldAdvanceTime: true });
  const offset = localOffset();
  const posts: string[] = [];
  const h = harness(async (url, init) => {
    if (url.endsWith('/reviews') && init?.method === 'POST') {
      posts.push(String(init.body));
      return new Response(JSON.stringify({ path: 'Ark 工作区/tasks/reviews/2026-W47.md' }));
    }
    if (url.endsWith('/tasks')) return new Response(JSON.stringify(orgFixture(offset)));
    throw Error(url);
  });
  const container = await mounted(h, 'Paper experiments');
  openWeek(container);
  const bench = workbench(container);
  // placement contract: head, generate bar, review filter row, body
  const parts = [...bench.children] as HTMLElement[];
  expect(parts.findIndex(n => n.classList.contains('ark-tasks-genbar'))).toBe(1);
  expect(parts.findIndex(n => n.classList.contains('ark-tasks-wb-filter'))).toBe(2);
  expect(parts.findIndex(n => n.classList.contains('ark-tasks-wb-body'))).toBe(3);

  // the payload carries the current review filter
  pickChip(wchipsOf(container), '报告');
  const wsearch = container.querySelector('.ark-tasks-wsearch') as HTMLInputElement;
  wsearch.value = 'review';
  wsearch.dispatchEvent(new dom.window.Event('input', { bubbles: true }));
  (container.querySelector('.ark-tasks-gen[data-period="week"]') as HTMLButtonElement).click();
  await vi.waitFor(() => expect(posts).toHaveLength(1));
  expect(JSON.parse(posts[0])).toEqual({ period: 'week', tags: ['报告'], query: 'review' });

  // with no filter active the payload stays exactly the period: the contract is unchanged
  pickChip(wchipsOf(container), '全部');
  wsearch.value = '';
  wsearch.dispatchEvent(new dom.window.Event('input', { bubbles: true }));
  (container.querySelector('.ark-tasks-gen[data-period="month"]') as HTMLButtonElement).click();
  await vi.waitFor(() => expect(posts).toHaveLength(2));
  expect(JSON.parse(posts[1])).toEqual({ period: 'month' });

  // collapsing the bench hides the generate bar and the filter row with the body
  (bench.querySelector('.ark-tasks-wb-head') as HTMLElement).click();
  expect((bench.querySelector('.ark-tasks-genbar') as HTMLElement).hidden).toBe(true);
  expect((bench.querySelector('.ark-tasks-wb-filter') as HTMLElement).hidden).toBe(true);
  h.views.dispose();
  expect(saveResult('tasks-view-review-filter-gen', { filteredPayload: true, plainPayload: true }))
    .toEqual({ filteredPayload: true, plainPayload: true });
});

/* --------------------------------------------------------- 令牌纪律 -- */

it('uses only --ark-* tokens: no hardcoded colors, font sizes or radii', () => {
  expect(asset).toMatch(/var\(--ark-/); // tokens are actually used
  expect(asset).not.toMatch(/#[0-9a-fA-F]{3,8}/); // no hex colors anywhere
  expect(asset).not.toMatch(/\b(rgba?|hsla?)\(/i); // no rgb/rgba/hsl/hsl literals either
  expect(asset).not.toMatch(/font-size:\s*\d/); // every font size is a --ark-text-* token
  expect(asset).not.toMatch(/border-radius:\s*\d+px/); // radii are --ark-radius-* tokens; 50% is dot geometry
});

it.each([
  ['ark-tasks-fchip', 'padding'],
  ['ark-tasks-flow-fill', 'padding-right'],
  ['ark-tasks-ditem-tags', 'margin-top'],
])('uses Ark spacing tokens for .%s %s', (selector, property) => {
  const rule = asset.match(new RegExp(`\\.${selector}\\s*\\{([^}]*)\\}`));
  const value = rule?.[1]?.match(new RegExp(`(?:^|;)\\s*${property}:([^;]+)`))?.[1]?.trim();
  expect(value).toMatch(/^var\(--ark-space-\d+\)(?:\s+var\(--ark-space-\d+\))*$/);
});

it('mounts a card 挂到聊天 button whose click hands the task to the chat without opening it', async () => {
  const h = harness(async () => new Response(JSON.stringify(initial)));
  const onAttach = vi.fn();
  h.views.onAttachToChat = onAttach;
  await mounted(h);

  const attach = dom.window.document.querySelector('.ark-tasks-card-attach')!;
  (attach as HTMLElement).click();

  expect(onAttach).toHaveBeenCalledTimes(1);
  expect(onAttach).toHaveBeenCalledWith({
    kind: 'task',
    id: 'one',
    path: 'Ark 工作区/tasks/one.md',
    title: 'Existing task',
  });
  expect(h.openNote).not.toHaveBeenCalled();
});
