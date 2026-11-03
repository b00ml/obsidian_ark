import { JSDOM } from 'jsdom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { linkifyNotePaths, mayContainNotePath } from '../markdownRender';

const dom = new JSDOM('<!doctype html><html><body></body></html>');
const doc = dom.window.document;

function block(html: string): HTMLElement {
  const el = doc.createElement('div');
  el.innerHTML = html;
  doc.body.appendChild(el);
  return el;
}

beforeEach(() => {
  doc.body.replaceChildren();
});

describe('mayContainNotePath', () => {
  it('gates the vault scan on the extension', () => {
    expect(mayContainNotePath('见 [[日记/2026-01-01.md]]')).toBe(true);
    expect(mayContainNotePath('见 [[日记/2026-01-01]]')).toBe(false);
    expect(mayContainNotePath('')).toBe(false);
  });
});

describe('linkifyNotePaths', () => {
  const files = ['日记/2026-01-01.md', 'Projects/Ark.md'];

  it('turns a rendered path into a link and opens it on click', () => {
    const root = block('<p>详见 日记/2026-01-01.md 的记录。</p>');
    const onOpen = vi.fn();

    expect(linkifyNotePaths(root, files, onOpen)).toBe(1);

    const link = root.querySelector('a.ark-note-link')!;
    expect(link.textContent).toBe('日记/2026-01-01.md');
    // Surrounding prose survives the rewrite.
    expect(root.textContent).toBe('详见 日记/2026-01-01.md 的记录。');

    link.dispatchEvent(new dom.window.MouseEvent('click', { bubbles: true, cancelable: true }));
    expect(onOpen).toHaveBeenCalledWith('日记/2026-01-01.md');
  });

  it('keeps rendered markdown intact around the prose it rewrites', () => {
    const root = block('<h2>标题</h2><p><strong>粗体</strong> 与 Projects/Ark.md</p><ul><li>条目</li></ul>');

    linkifyNotePaths(root, files, vi.fn());

    expect(root.querySelector('h2')?.textContent).toBe('标题');
    expect(root.querySelector('strong')?.textContent).toBe('粗体');
    expect(root.querySelectorAll('li')).toHaveLength(1);
    expect(root.querySelectorAll('a.ark-note-link')).toHaveLength(1);
  });

  it('leaves paths inside code literal', () => {
    const root = block('<p>例子：<code>日记/2026-01-01.md</code></p><pre>Projects/Ark.md</pre>');

    expect(linkifyNotePaths(root, files, vi.fn())).toBe(0);
    expect(root.querySelectorAll('a')).toHaveLength(0);
    expect(root.textContent).toBe('例子：日记/2026-01-01.mdProjects/Ark.md');
  });

  it('does not nest a link inside an existing one', () => {
    const root = block('<p><a href="x">日记/2026-01-01.md</a></p>');
    expect(linkifyNotePaths(root, files, vi.fn())).toBe(0);
    expect(root.querySelectorAll('a')).toHaveLength(1);
  });

  it('links several paths in one block', () => {
    const root = block('<p>日记/2026-01-01.md 与 Projects/Ark.md 都相关</p>');
    expect(linkifyNotePaths(root, files, vi.fn())).toBe(2);
    expect(root.querySelectorAll('a.ark-note-link')).toHaveLength(2);
  });

  it('short-circuits when the vault has no notes', () => {
    const root = block('<p>日记/2026-01-01.md</p>');
    expect(linkifyNotePaths(root, [], vi.fn())).toBe(0);
    expect(root.querySelectorAll('a')).toHaveLength(0);
  });

  it('is a no-op for text without a path', () => {
    const root = block('<p>没有路径</p>');
    expect(linkifyNotePaths(root, files, vi.fn())).toBe(0);
    expect(root.textContent).toBe('没有路径');
  });
});
