/**
 * `定位` and host-rename migration, decided without an editor.
 *
 * Spec 3b ticket 03: what the editor should do for a drifted remark versus a live one, and which
 * `vault.on('rename')` events carry annotations at all. Both are plain functions over plain
 * values, so this file pins the rules jsdom can check; the editor call itself is asserted
 * against a recording stub, and the real scroll/select behaviour stays a real-vault acceptance
 * item (`docs/testing.md` jsdom blind spots).
 */

import { JSDOM } from 'jsdom';
import { describe, expect, it, vi } from 'vitest';
import type { AnnotationView } from '../../../ark-ui/src/index';
import { editorTargetOf, normalizeVaultPath, renameMigration } from '../annotationLocate';
import { moveEditorTo, type MarkdownEditorView } from '../annotationsView';

const dom = new JSDOM('<!doctype html><html><body></body></html>');
vi.stubGlobal('document', dom.window.document);
vi.stubGlobal('window', dom.window);

const SELECTION: AnnotationView = {
  id: 'a-1',
  note_path: '笔记/长文.md',
  scope: 'selection',
  tag: 'delete',
  status: 'open',
  anchor: {
    exact: '需要删减的句子。',
    prefix: '',
    suffix: '',
    heading: '小节',
    line_hint: [7, 7],
    base_hash: 'abc',
  },
  comment: '这句是废话，删掉。',
  created_at: 'c',
  updated_at: 'u',
  line_range: [7, 7],
  drifted: false,
};

/** A recording stand-in for the one editor surface `定位` touches. */
function fakeEditor(lines: string[] = []): {
  view: MarkdownEditorView;
  cursors: Array<{ line: number; ch: number }>;
  scrolls: Array<{ from: { line: number; ch: number }; to: { line: number; ch: number } }>;
} {
  const cursors: Array<{ line: number; ch: number }> = [];
  const scrolls: Array<{ from: { line: number; ch: number }; to: { line: number; ch: number } }> = [];
  const view: MarkdownEditorView = {
    file: { path: '笔记/长文.md' },
    editor: {
      setCursor(pos) { cursors.push(pos); },
      scrollIntoView(range) { scrolls.push(range); },
      getLine(line) { return lines[line] ?? ''; },
    },
  };
  return { view, cursors, scrolls };
}

describe('editorTargetOf', () => {
  it('selects the passage of a live remark', () => {
    expect(editorTargetOf(SELECTION)).toEqual({ start: 7, end: 7, kind: 'passage' });
  });

  it('sends a drifted remark to its section without pretending it is the passage', () => {
    expect(editorTargetOf({ ...SELECTION, line_range: [5, 5], drifted: true })).toEqual({
      start: 5,
      end: 5,
      kind: 'section',
    });
  });

  it('has no target for a page remark or an unplaced range', () => {
    expect(editorTargetOf({ ...SELECTION, scope: 'page', anchor: null, line_range: null })).toBeNull();
    expect(editorTargetOf({ ...SELECTION, line_range: null })).toBeNull();
  });
});

describe('moveEditorTo', () => {
  it('scrolls to the passage and puts the cursor on it', () => {
    const { view, cursors, scrolls } = fakeEditor(['# 长文', '', '一', '', '二', '', '需要删减的句子。']);

    moveEditorTo(view, { start: 7, end: 7, kind: 'passage' });

    // 1-based on the wire, 0-based in the editor: line 7 is index 6.
    expect(cursors).toEqual([{ line: 6, ch: 0 }]);
    expect(scrolls).toHaveLength(1);
    expect(scrolls[0].from.line).toBe(6);
    expect(scrolls[0].to.line).toBe(6);
    expect(scrolls[0].to.ch).toBe('需要删减的句子。'.length);
  });

  it('only scrolls for a drifted remark: the fallback lines are not the annotated sentence', () => {
    const { view, cursors, scrolls } = fakeEditor(['# 长文', '', '一', '', '## 小节']);

    moveEditorTo(view, { start: 5, end: 5, kind: 'section' });

    expect(cursors).toEqual([]);
    expect(scrolls).toHaveLength(1);
    expect(scrolls[0].from.line).toBe(4);
  });

  it('spans a multi-line passage from its first line to the end of its last', () => {
    const { view, cursors, scrolls } = fakeEditor(['一', '二', '三', '四']);

    moveEditorTo(view, { start: 2, end: 3, kind: 'passage' });

    expect(cursors[0]).toEqual({ line: 1, ch: 0 });
    expect(scrolls[0].to).toEqual({ line: 2, ch: 1 });
  });
});

describe('renameMigration', () => {
  const note = { path: '归档/长文.md', extension: 'md' };

  it('carries a note that really moved', () => {
    expect(renameMigration(note, '笔记/长文.md')).toEqual({
      fromPath: '笔记/长文.md',
      toPath: '归档/长文.md',
    });
  });

  it('ignores folders, attachments and case-only renames', () => {
    expect(renameMigration({ path: '归档', extension: null }, '笔记')).toBeNull();
    expect(renameMigration({ path: '归档/图.png', extension: 'png' }, '笔记/图.png')).toBeNull();
    expect(renameMigration(note, '归档/长文.md')).toBeNull();
  });

  it('ignores an event without a usable old path', () => {
    expect(renameMigration(note, '')).toBeNull();
    expect(renameMigration(note, null)).toBeNull();
    expect(renameMigration(null, '笔记/长文.md')).toBeNull();
  });

  it('normalizes the separators the two sides may arrive with', () => {
    expect(renameMigration({ path: './归档/长文.md' }, '笔记\\长文.md')).toEqual({
      fromPath: '笔记/长文.md',
      toPath: '归档/长文.md',
    });
  });

  it('normalizes a path the same way the server hashes it', () => {
    expect(normalizeVaultPath('笔记\\长文.md')).toBe('笔记/长文.md');
    expect(normalizeVaultPath('./笔记//长文.md')).toBe('笔记/长文.md');
    expect(normalizeVaultPath('/笔记/长文.md')).toBe('笔记/长文.md');
  });
});
