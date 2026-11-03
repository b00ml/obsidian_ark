/**
 * Turning vault paths in already-rendered text into clickable links.
 *
 * Kept free of the `obsidian` import so it can be tested against a real DOM.
 */

import { recognizeNotePaths } from './notePath';

/**
 * Cheap gate before the O(files) path scan.
 *
 * Vaults hold thousands of notes and `recognizeNotePaths` tests every one against the text, so a
 * block with no path in it must not start that work.
 */
export function mayContainNotePath(text: string): boolean {
  return text.includes('.md');
}

/**
 * Replace vault paths inside the text nodes of `root` with clickable links.
 *
 * Walks text nodes rather than the raw string so it can run on the output of Obsidian's markdown
 * renderer: markdown stays rendered and only the prose between elements is rewritten. Code blocks,
 * existing links and embeds are skipped, so a path quoted inside code stays literal.
 *
 * Returns the number of links created.
 */
export function linkifyNotePaths(
  root: HTMLElement,
  files: string[],
  onOpen: (path: string) => void,
): number {
  if (files.length === 0) return 0;

  const doc = root.ownerDocument;
  const targets: Text[] = [];
  // 4 is NodeFilter.SHOW_TEXT. The constant lives on the window in a browser but is not always
  // present where these run, and the numeric value is what the DOM actually accepts.
  const walker = doc.createTreeWalker(root, 4);
  for (let node = walker.nextNode(); node !== null; node = walker.nextNode()) {
    const text = node as Text;
    if (!mayContainNotePath(text.data)) continue;
    const parent = text.parentElement;
    if (parent !== null && parent.closest('code, pre, a') !== null) continue;
    targets.push(text);
  }

  let links = 0;
  for (const node of targets) {
    const segments = recognizeNotePaths(node.data, files);
    if (!segments.some((segment) => segment.path !== undefined)) continue;

    const fragment = doc.createDocumentFragment();
    for (const segment of segments) {
      if (segment.path === undefined) {
        fragment.appendChild(doc.createTextNode(segment.text));
        continue;
      }
      const link = doc.createElement('a');
      link.className = 'ark-note-link';
      link.textContent = segment.text;
      const path = segment.path;
      link.addEventListener('click', (event) => {
        event.preventDefault();
        onOpen(path);
      });
      fragment.appendChild(link);
      links += 1;
    }
    node.replaceWith(fragment);
  }
  return links;
}
