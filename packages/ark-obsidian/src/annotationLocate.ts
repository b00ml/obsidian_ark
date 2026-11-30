/**
 * Where `定位` scrolls to, and what a rename means for the annotations of the file it moved.
 *
 * Both answers are decided here, as plain functions over plain values, so the shell keeps only
 * the editor and HTTP calls and jsdom can check the rules without an editor. That split is the
 * same one `workbenchFocus.ts` uses for the composer's focus: the wire shape and the decision
 * are testable, the Obsidian object is not.
 */

import type { AnnotationView } from '../../ark-ui/src/index';
import { locateTargetOf, type LocateTarget } from '../../ark-ui/src/index';

/** What the editor must do for one `定位` click; `null` means there is nothing to go to. */
export interface EditorTarget {
  /** 1-based, inclusive. */
  start: number;
  end: number;
  /** `passage` selects the exact lines; `section` only brings them into view. */
  kind: LocateTarget['kind'];
}

/**
 * The editor target for one annotation, or null when it has none.
 *
 * A drifted remark's range is its section's heading (or line 1), which the server already
 * computed: it is where the user should *read*, but the passage it referred to is gone, so the
 * editor must not select those lines as if they were the original sentence. A live remark
 * selects exactly its passage. A page remark points at nothing.
 */
export function editorTargetOf(annotation: AnnotationView): EditorTarget | null {
  const target = locateTargetOf(annotation);
  if (target === null) return null;
  return { start: target.start, end: target.end, kind: target.kind };
}

/** A rename the vault reported: the old vault-relative path and the new one. */
export interface NoteRename {
  fromPath: string;
  toPath: string;
}

/**
 * The migration a `vault.on('rename')` event calls for, or null when it calls for none.
 *
 * Obsidian fires `rename` for folders and attachments as well as notes, and for notes whose
 * path did not actually change (a case-only rename on Windows, say). Only a `.md` file that
 * really moved has annotations to carry, and a no-op call would be a request per event for
 * nothing. Paths are compared normalised, because Obsidian reports them with `/` on every OS
 * while a user's own text may have come from either.
 */
export function renameMigration(
  file: { path: string; extension?: string | null } | null | undefined,
  oldPath: string | null | undefined,
): NoteRename | null {
  if (file === null || file === undefined) return null;
  const toPath = normalizeVaultPath(file.path);
  const fromPath = normalizeVaultPath(oldPath ?? '');
  if (fromPath === '' || toPath === '') return null;
  if (fromPath === toPath) return null;
  const extension = (file.extension ?? toPath.split('.').pop() ?? '').toLowerCase();
  if (extension !== 'md') return null;
  return { fromPath, toPath };
}

/** A vault-relative path in the one spelling the server hashes and compares. */
export function normalizeVaultPath(path: string): string {
  let rel = String(path ?? '').trim().replace(/\\/g, '/');
  while (rel.startsWith('./')) rel = rel.slice(2);
  return rel.replace(/\/{2,}/g, '/').replace(/^\/+|\/+$/g, '');
}
