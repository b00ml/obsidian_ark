/**
 * Recognize vault-relative note paths in text and mark them as clickable.
 */

/**
 * Given a text and a list of existing file paths, return an array of segments
 * where each segment is either `{text: string}` or `{text: string, path: string}`.
 * The latter represents a clickable note link.
 */
export interface TextSegment {
  text: string;
  path?: string;
}

/**
 * Match vault-relative paths in text against existing files.
 * Recognizes paths with spaces and Chinese characters.
 */
export function recognizeNotePaths(
  text: string,
  existingFiles: string[]
): TextSegment[] {
  if (!text || existingFiles.length === 0) {
    return [{ text }];
  }

  // Sort by length descending to match longer paths first
  const sortedFiles = [...existingFiles].sort((a, b) => b.length - a.length);

  const segments: TextSegment[] = [];
  let remaining = text;

  while (remaining) {
    let matched = false;

    for (const file of sortedFiles) {
      const idx = remaining.indexOf(file);
      if (idx !== -1) {
        // Add text before the match
        if (idx > 0) {
          segments.push({ text: remaining.slice(0, idx) });
        }
        // Add the matched path as a link
        segments.push({ text: file, path: file });
        remaining = remaining.slice(idx + file.length);
        matched = true;
        break;
      }
    }

    if (!matched) {
      // No more matches, add the rest
      segments.push({ text: remaining });
      break;
    }
  }

  return segments;
}
