/**
 * ark-ui — host-agnostic Ark UI primitives.
 *
 * Rules for everything exported from this package (see root DESIGN.md):
 *  - zero `obsidian` imports and zero Node-only runtime APIs, so the same module runs in the
 *    Obsidian plugin and the standalone `/app` shell;
 *  - every visual decision comes from the shared `--ark-*` tokens in `tokens.css`;
 *  - a primitive missing here gets added here first — consumers never hand-roll one in place.
 *
 * Later tickets add primitives as `src/<primitive>/<primitive>.ts` modules re-exported here.
 */
export {
  ACCENT_PALETTE,
  ARK_THEME_ATTRIBUTE,
  DEFAULT_THEME_PRESET,
  THEME_PRESETS,
  applyTheme,
  normalizeAccent,
  normalizePreset,
  normalizeTheme,
  type ArkTheme,
  type ArkThemePreset,
} from './theme/theme';

// SplitDiffView (ticket 03): side-by-side diff with CJK+Latin word-level highlights and the
// shared request-generation race guard. New primitives keep appending dedicated blocks here.
export {
  mountSplitDiffView,
  SplitDiffView,
  type SplitDiffLayout,
  type SplitDiffLoadData,
  type SplitDiffViewProps,
} from './splitDiff/SplitDiffView';
export {
  type DiffCell,
  type DiffFile,
  type DiffFileStatus,
  type DiffHunk,
  type DiffRow,
  parseUnifiedDiff,
} from './splitDiff/diffModel';
export { diffStructuredFiles, type SplitDiffFileInput } from './splitDiff/structuredDiff';
export {
  createGenerationGuard,
  type GenerationGuard,
} from './splitDiff/generationGuard';
export {
  diffWords,
  tokenizeWords,
  type WordSegment,
} from './splitDiff/wordDiff';
