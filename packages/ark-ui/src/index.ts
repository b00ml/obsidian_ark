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
export {
  ACTION_CONFIRM_APPROVE_LABEL,
  ACTION_CONFIRM_REJECT_LABEL,
  ACTION_CONFIRM_REASON_PLACEHOLDER,
  ActionConfirmBox,
  actionArgumentsText,
  type ActionConfirmAction,
  type ActionConfirmBoxProps,
  type ActionConfirmState,
} from './components/ActionConfirmBox';
export {
  FilterBar,
  type FilterBarGroup,
  type FilterBarProps,
  type FilterBarSegment,
} from './components/FilterBar';
export {
  STATUS_BADGE_TONES,
  StatusBadge,
  type StatusBadgeProps,
  type StatusBadgeTone,
} from './components/StatusBadge';
export {
  EmptyState,
  type EmptyStateProps,
} from './components/EmptyState';

// AnnotationsPanel (Spec 3b): a note's review remarks as a flat list with the `+ 整页` action.
// The tag vocabulary is exported so a host maps stored tags and intent styles through one source,
// and so are the status filter and the undo-step descriptor the host replays backwards.
export {
  ANNOTATION_STATUS_FILTERS,
  ANNOTATION_TAGS,
  ANNOTATION_TAG_LABELS,
  ANNOTATION_UNDO_LIMIT,
  AnnotationsPanel,
  locateTargetOf,
  pushUndoStep,
  type AnnotationAnchorView,
  type AnnotationEdit,
  type AnnotationListScope,
  type AnnotationStatusFilter,
  type AnnotationTag,
  type AnnotationUndoStep,
  type AnnotationView,
  type AnnotationsPanelProps,
  type LocateTarget,
} from './annotations/AnnotationsPanel';
// InlineRewriteDialog (Spec 3b ticket 04): the 微伴写 fast-track rewrite. Its `request` prop is
// the host's own `/v1/creation/inline` call, so this primitive stays free of server knowledge.
export {
  INLINE_REWRITE_ACTIONS,
  INLINE_REWRITE_APPLY_LABEL,
  INLINE_REWRITE_CANCEL_LABEL,
  INLINE_REWRITE_CUSTOM_PLACEHOLDER,
  INLINE_REWRITE_GENERATE_LABEL,
  INLINE_REWRITE_GENERATING_LABEL,
  INLINE_REWRITE_INSERT_LABEL,
  INLINE_REWRITE_TITLE,
  InlineRewriteDialog,
  type InlineRewriteAction,
  type InlineRewriteAsk,
  type InlineRewriteDialogProps,
  type InlineRewriteResult,
} from './components/InlineRewriteDialog';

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
/**
 * The one Preact copy, re-exported for host shells. Every host that needs to mount a primitive
 * imports these through this barrel — never from `preact` directly — so a host package cannot
 * end up with a second Preact instance (a second instance breaks hooks with
 * `Cannot read properties of undefined (reading '__H')` and silently detaches event handlers).
 */
export { h, render } from 'preact';
