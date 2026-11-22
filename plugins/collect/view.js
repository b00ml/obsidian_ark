// Standalone ES module served only while this trusted Ark plugin is enabled.
// Every color, font, radius and spacing value comes from the Ark shell tokens
// (--ark-*) so the page follows the user's Obsidian theme; no collect rules live
// in the shell's styles.css (same contract as plugins/tasks/view.js).
//
// Layout follows the accepted prototype (three regions): a navigation sidebar
// (views / categories / tag cloud / sources), the central list region (capture
// bar above, page head, toolbar, status tabs, rows or cards) and the detail
// panel on the right. All behavior contracts (filters, selection, lifecycle,
// retry, metadata edits) are unchanged - only the DOM shape moved.

const VIEW_CSS = `
/* Token discipline: colors, radii, spacing, fonts and motion all come from --ark-*.
   The px values below are layout dimensions only (grid tracks, control widths, icon
   boxes, breakpoints) - the documented layout exemption, commented where they cluster. */
.ark-collect-view{display:flex;flex-direction:column;gap:var(--ark-space-3);color:var(--ark-text);font-size:var(--ark-text-base)}
/* issue 08: the view is its own query container - an Obsidian panel is not the window,
   so the narrow breakpoints key off the panel's real width, not a media query */
.ark-collect-view{container-type:inline-size}
.ark-collect-view :focus-visible{outline:2px solid var(--ark-accent)}
/* the empty-shell fix: author display values beat the UA [hidden] rule, so the
   closed manage panel used to render as a visible empty box - this restores it */
.ark-collect-view [hidden]{display:none!important}

/* ------- capture bar (submit flow) ------- */
.ark-collect-capture{display:flex;align-items:center;gap:var(--ark-space-2);flex-wrap:wrap;border:1px solid var(--ark-border);border-radius:var(--ark-radius-lg);background:var(--ark-bg-sunken);padding:var(--ark-space-2) var(--ark-space-3)}
.ark-collect-capture-label{color:var(--ark-text-muted);font-size:var(--ark-text-xs);white-space:nowrap}
.ark-collect-capture-wrap{display:flex;align-items:center;gap:var(--ark-space-2);flex:1;min-width:200px;border:1px solid var(--ark-border);border-radius:var(--ark-radius);background:var(--ark-bg);padding:var(--ark-space-1) var(--ark-space-2)}
.ark-collect-capture-wrap:focus-within{border-color:var(--ark-accent);box-shadow:0 0 0 2px color-mix(in srgb,var(--ark-accent) 25%,transparent)}
.ark-collect-capture-wrap :focus-visible{outline:none}
.ark-collect-capture-mark{color:var(--ark-accent)}
.ark-collect-url{flex:1;min-width:120px;border:0;outline:none;background:transparent;color:var(--ark-text);font-family:var(--ark-font-mono);font-size:var(--ark-text-sm)}
.ark-collect-url::placeholder{color:var(--ark-text-faint)}
.ark-collect-input-title{width:170px;border:1px solid var(--ark-border);border-radius:var(--ark-radius);background:var(--ark-bg);color:var(--ark-text);padding:var(--ark-space-1) var(--ark-space-2);font:inherit;font-size:var(--ark-text-sm)}
.ark-collect-input-title:focus{outline:none;border-color:var(--ark-accent)}
/* issue 09: the note-template select rides the shared .ark-collect-select styling; only
   its capture-bar width is local (layout exemption, one control width) */
.ark-collect-template{max-width:170px}
.ark-collect-btn{border:1px solid var(--ark-border);background:var(--ark-bg-sunken);color:var(--ark-text);border-radius:var(--ark-radius);padding:var(--ark-space-1) var(--ark-space-3);font-size:var(--ark-text-base);font-family:var(--ark-font);cursor:pointer;transition:all var(--ark-motion)}
.ark-collect-btn:hover{border-color:var(--ark-text-faint)}
.ark-collect-btn:disabled{opacity:.6;cursor:default}
.ark-collect-btn:disabled:hover{border-color:var(--ark-border)}
.ark-collect-btn-primary{background:var(--ark-accent);border-color:var(--ark-accent);color:var(--ark-accent-text);font-weight:600;white-space:nowrap}
.ark-collect-btn-primary:hover{background:color-mix(in srgb,var(--ark-accent) 85%,var(--ark-text))}
.ark-collect-hint{margin:0;color:var(--ark-text-faint);font-size:var(--ark-text-xs)}

/* feedback lines: problem (red) and notice (located record) are mutually exclusive */
.ark-collect-problem{margin:0;color:var(--ark-danger);font-size:var(--ark-text-sm)}
.ark-collect-notice{margin:0;color:var(--ark-ok);font-size:var(--ark-text-sm)}
.ark-collect-problem:empty,.ark-collect-notice:empty,.ark-collect-problems:empty{display:none}
.ark-collect-problems{display:flex;flex-direction:column;gap:var(--ark-space-1);margin:0}
.ark-collect-problems p{margin:0;color:var(--ark-warn);font-size:var(--ark-text-xs)}

/* ------- three-region workspace: sidebar | main | detail ------- */
/* layout exemption: the three grid tracks (nav column / fluid list / detail column)
   are explicit widths, like the tasks board's grid tracks */
.ark-collect-workspace{display:grid;grid-template-columns:minmax(180px,210px) minmax(0,1fr) minmax(280px,340px);gap:var(--ark-space-3);align-items:start}

/* sidebar */
.ark-collect-sidebar{display:flex;flex-direction:column;gap:var(--ark-space-4);min-width:0;border:1px solid var(--ark-border);border-radius:var(--ark-radius-lg);background:var(--ark-bg-sunken);padding:var(--ark-space-3)}
.ark-collect-side-group{display:flex;flex-direction:column;gap:var(--ark-space-1);min-width:0}
.ark-collect-side-heading{display:flex;align-items:center;justify-content:space-between;gap:var(--ark-space-1);color:var(--ark-text-faint);font-size:var(--ark-text-xs);font-weight:600;padding:0 var(--ark-space-2);margin-bottom:var(--ark-space-1)}
.ark-collect-side-link{display:flex;align-items:center;gap:var(--ark-space-2);width:100%;min-height:30px;border:0;background:none;color:var(--ark-text-muted);border-radius:var(--ark-radius);padding:var(--ark-space-1) var(--ark-space-2);font-size:var(--ark-text-sm);font-family:var(--ark-font);cursor:pointer;text-align:left}
.ark-collect-side-link:hover{background:var(--ark-bg);color:var(--ark-text)}
.ark-collect-side-link.active{background:color-mix(in srgb,var(--ark-accent) 14%,transparent);color:var(--ark-accent);font-weight:600}
.ark-collect-side-icon{width:1.1em;flex:none;text-align:center;color:var(--ark-text-faint)}
.ark-collect-side-link.active .ark-collect-side-icon{color:var(--ark-accent)}
.ark-collect-side-count{margin-left:auto;color:var(--ark-text-faint);font-size:var(--ark-text-xs);font-weight:400}
.ark-collect-manage-btn{border:0;background:none;color:var(--ark-accent);font-size:var(--ark-text-xs);font-family:var(--ark-font);cursor:pointer;padding:var(--ark-space-1) var(--ark-space-2)}
.ark-collect-manage-btn:hover{text-decoration:underline}
.ark-collect-dot{width:8px;height:8px;border-radius:50%;flex:none;background:var(--ark-text-faint)}
.ark-collect-dot-a{background:var(--ark-accent)}
.ark-collect-dot-b{background:var(--ark-ok)}
.ark-collect-dot-c{background:var(--ark-warn)}
.ark-collect-dot-d{background:var(--ark-danger)}
.ark-collect-side-chip-row{display:flex;flex-wrap:wrap;gap:var(--ark-space-1);padding:0 var(--ark-space-2)}
.ark-collect-side-chip{border:1px solid var(--ark-border);border-radius:var(--ark-radius-sm);background:var(--ark-bg);color:var(--ark-text-muted);padding:2px var(--ark-space-2);font-size:var(--ark-text-xs);font-family:var(--ark-font);cursor:pointer}
.ark-collect-side-chip:hover{border-color:var(--ark-text-faint);color:var(--ark-text)}
.ark-collect-side-chip.active{border-color:color-mix(in srgb,var(--ark-accent) 55%,transparent);background:color-mix(in srgb,var(--ark-accent) 12%,transparent);color:var(--ark-accent)}

/* issue 06 category management: an inline panel inside the sidebar's category group
   (no overlay - position:fixed inside the view container is a jsdom blind spot) */
.ark-collect-category-manage{display:flex;flex-direction:column;gap:var(--ark-space-2);border:1px solid var(--ark-border);border-radius:var(--ark-radius);background:var(--ark-bg);padding:var(--ark-space-2);margin-top:var(--ark-space-1)}
.ark-collect-category-rows{display:flex;flex-direction:column;gap:var(--ark-space-1)}
.ark-collect-category-row{display:flex;align-items:center;gap:var(--ark-space-1)}
.ark-collect-category-name{flex:1;overflow-wrap:anywhere;font-size:var(--ark-text-sm)}
.ark-collect-new-category{display:flex;gap:var(--ark-space-1)}
.ark-collect-category-new-input,.ark-collect-category-rename-input{flex:1;min-width:90px;background:var(--ark-bg);color:var(--ark-text);border:1px solid var(--ark-border);border-radius:var(--ark-radius);padding:var(--ark-space-1) var(--ark-space-2);font:inherit;font-size:var(--ark-text-sm)}
.ark-collect-category-new-input:focus,.ark-collect-category-rename-input:focus{outline:none;border-color:var(--ark-accent)}

/* central list region */
.ark-collect-main{display:flex;flex-direction:column;gap:var(--ark-space-3);min-width:0}
.ark-collect-title-line{display:flex;align-items:baseline;gap:var(--ark-space-2)}
.ark-collect-page-title{font-size:var(--ark-text-md);font-weight:600;margin:0;min-width:0}
.ark-collect-page-subtitle{margin:0;color:var(--ark-text-faint);font-size:var(--ark-text-xs)}
.ark-collect-result-total{margin-left:auto;color:var(--ark-text-muted);font-size:var(--ark-text-xs);white-space:nowrap}
.ark-collect-toolbar{display:flex;align-items:center;gap:var(--ark-space-2);flex-wrap:wrap}
.ark-collect-search-wrap{display:flex;align-items:center;gap:var(--ark-space-1);flex:1;min-width:150px;border:1px solid var(--ark-border);border-radius:var(--ark-radius);background:var(--ark-bg);padding:var(--ark-space-1) var(--ark-space-2);color:var(--ark-text-faint)}
.ark-collect-search-wrap:focus-within{border-color:var(--ark-accent)}
.ark-collect-search-wrap :focus-visible{outline:none}
.ark-collect-search{flex:1;min-width:60px;border:0;outline:none;background:transparent;color:var(--ark-text);font:inherit;font-size:var(--ark-text-sm)}
.ark-collect-select{border:1px solid var(--ark-border);background:var(--ark-bg);color:var(--ark-text);border-radius:var(--ark-radius);padding:var(--ark-space-1) var(--ark-space-2);font:inherit;font-size:var(--ark-text-sm);cursor:pointer}

/* issue 08: the list/cards switch - a two-button segmented group beside the sort select */
.ark-collect-view-toggle{display:inline-flex;border:1px solid var(--ark-border);border-radius:var(--ark-radius);overflow:hidden}
.ark-collect-view-toggle .ark-collect-btn{border:0;border-radius:0;background:var(--ark-bg);padding:var(--ark-space-1) var(--ark-space-2)}
.ark-collect-view-toggle .ark-collect-btn + .ark-collect-btn{border-left:1px solid var(--ark-border)}
.ark-collect-btn-mode-active{background:var(--ark-bg-sunken);color:var(--ark-accent);font-weight:600}

/* status tabs mirror the sidebar's view group (the status five); the two lifecycle
   anchors ride the same row only where the sidebar is hidden (container query below) */
.ark-collect-tabs{display:flex;align-items:center;gap:var(--ark-space-3);border-bottom:1px solid var(--ark-border);overflow-x:auto;min-height:34px}
.ark-collect-tab{position:relative;border:0;background:none;color:var(--ark-text-muted);font-size:var(--ark-text-sm);font-family:var(--ark-font);padding:var(--ark-space-2) 2px;cursor:pointer;white-space:nowrap}
.ark-collect-tab:hover{color:var(--ark-text)}
.ark-collect-tab.active{color:var(--ark-accent);font-weight:600}
.ark-collect-tab.active::after{content:"";position:absolute;left:0;right:0;bottom:-1px;height:2px;background:var(--ark-accent)}
.ark-collect-tab-lifecycle{display:none}

/* entry list */
.ark-collect-list{display:flex;flex-direction:column;gap:var(--ark-space-1);min-width:0}
/* layout exemption: the card grid track (prototype auto-fill min width) */
.ark-collect-list.ark-collect-list-cards{display:grid;grid-template-columns:repeat(auto-fill,minmax(215px,1fr));gap:var(--ark-space-2)}
.ark-collect-empty,.ark-collect-loading{margin:0;color:var(--ark-text-faint);padding:var(--ark-space-4) var(--ark-space-2)}
.ark-collect-nomatch{margin:0;color:var(--ark-warn);padding:var(--ark-space-4) var(--ark-space-2)}

/* issue 08 list mode: one dense row per entry - source mark, title, meta line, the
   organizing chips, the status dot and the row actions. The selection highlight is
   the same .ark-collect-card-selected class the cards use. */
.ark-collect-row{display:grid;grid-template-columns:minmax(0,1fr) auto minmax(0,34%) auto auto;gap:var(--ark-space-2);align-items:center;border-bottom:1px solid var(--ark-border-soft);padding:var(--ark-space-2) var(--ark-space-1);cursor:pointer;min-width:0}
.ark-collect-row:focus-visible{outline:2px solid var(--ark-accent);outline-offset:-2px}
.ark-collect-row-main{display:flex;align-items:flex-start;gap:var(--ark-space-2);min-width:0}
.ark-collect-source-mark{width:26px;height:26px;flex:none;display:grid;place-items:center;border-radius:var(--ark-radius);font-size:var(--ark-text-xs);font-weight:700}
.ark-collect-source-bili{background:color-mix(in srgb,var(--ark-danger) 14%,transparent);color:var(--ark-danger)}
.ark-collect-source-article{background:color-mix(in srgb,var(--ark-accent) 12%,transparent);color:var(--ark-accent)}
.ark-collect-row-copy{display:flex;flex-direction:column;gap:2px;min-width:0}
.ark-collect-row-title{font-weight:600;font-size:var(--ark-text-sm);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.ark-collect-row-time{color:var(--ark-text-faint);font-size:var(--ark-text-xs);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.ark-collect-row-cat,.ark-collect-row-status{min-width:0}
.ark-collect-row-tags{display:flex;gap:var(--ark-space-1);flex-wrap:wrap;overflow:hidden;max-height:32px;min-width:0}
.ark-collect-row-actions{display:flex;justify-content:flex-end;gap:var(--ark-space-1)}
.ark-collect-row-action{border:1px solid var(--ark-border);border-radius:var(--ark-radius-sm);background:var(--ark-bg);color:var(--ark-text-muted);padding:2px var(--ark-space-2);font-size:var(--ark-text-xs);font-family:var(--ark-font);cursor:pointer;white-space:nowrap;flex:none}
.ark-collect-row-action:hover{border-color:var(--ark-text-faint);color:var(--ark-text)}
.ark-collect-row-action:disabled{opacity:.6;cursor:default}

/* status readout: colored dot + label (prototype form, replaces status badges) */
.ark-collect-entry-status{display:inline-flex;align-items:center;gap:var(--ark-space-1);font-size:var(--ark-text-xs);white-space:nowrap;color:var(--ark-text-muted)}
.ark-collect-status-dot{width:6px;height:6px;border-radius:50%;background:var(--ark-text-faint);flex:none}
.ark-collect-entry-status.pending{color:var(--ark-warn)}
.ark-collect-entry-status.pending .ark-collect-status-dot{background:var(--ark-warn)}
.ark-collect-entry-status.processing{color:var(--ark-accent)}
.ark-collect-entry-status.processing .ark-collect-status-dot{background:var(--ark-accent)}
.ark-collect-entry-status.success{color:var(--ark-ok)}
.ark-collect-entry-status.success .ark-collect-status-dot{background:var(--ark-ok)}
.ark-collect-entry-status.failed{color:var(--ark-danger)}
.ark-collect-entry-status.failed .ark-collect-status-dot{background:var(--ark-danger)}

/* organizing chips: category (accent tint) and plain tags */
.ark-collect-badge{display:inline-flex;align-items:center;max-width:100%;overflow:hidden;border:0;border-radius:var(--ark-radius-sm);padding:1px var(--ark-space-2);font-size:var(--ark-text-xs);background:var(--ark-bg);color:var(--ark-text-muted);white-space:nowrap;text-overflow:ellipsis}
.ark-collect-badge-category{background:color-mix(in srgb,var(--ark-accent) 12%,transparent);color:var(--ark-accent);font-weight:600}
.ark-collect-badge-uncategorized{background:var(--ark-bg-sunken);color:var(--ark-text-faint)}

/* cards mode: header (source mark + title + meta), body excerpt, footer chips,
   controls bottom-right (prototype cards form) */
.ark-collect-card{border:1px solid var(--ark-border);border-radius:var(--ark-radius);background:var(--ark-bg);display:flex;flex-direction:column;min-width:0;cursor:pointer;overflow:hidden}
.ark-collect-card:focus-visible{outline:2px solid var(--ark-accent);outline-offset:-2px}
.ark-collect-card-head{display:flex;align-items:flex-start;gap:var(--ark-space-2);padding:var(--ark-space-2);border-bottom:1px solid var(--ark-border-soft);background:var(--ark-bg-sunken);min-width:0}
.ark-collect-card-headcopy{display:flex;flex-direction:column;gap:2px;min-width:0;flex:1}
.ark-collect-card-title{font-weight:600;font-size:var(--ark-text-sm);margin:0;min-width:0;overflow-wrap:anywhere}
.ark-collect-card-time{color:var(--ark-text-faint);font-size:var(--ark-text-xs);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.ark-collect-card-body{display:flex;flex-direction:column;gap:var(--ark-space-2);padding:var(--ark-space-2);flex:1;min-width:0}
.ark-collect-card-summary{margin:0;color:var(--ark-text-muted);font-size:var(--ark-text-sm)}
/* long failure/wait reasons clamp to four lines in rows and cards - the detail panel
   keeps the full text (jsdom asserts textContent, so the clamp is visual-only) */
.ark-collect-card-error,.ark-collect-card-pending{display:-webkit-box;-webkit-box-orient:vertical;-webkit-line-clamp:4;line-clamp:4;overflow:hidden}
.ark-collect-card-error{margin:0;color:var(--ark-danger);font-size:var(--ark-text-sm);word-break:break-word}
.ark-collect-card-pending{margin:0;color:var(--ark-warn);font-size:var(--ark-text-sm);word-break:break-word}
.ark-collect-card-footer{display:flex;align-items:center;gap:var(--ark-space-1);flex-wrap:wrap}
.ark-collect-card-footer .ark-collect-entry-status{margin-left:auto}
.ark-collect-card-actions{display:flex;justify-content:flex-end;align-items:center;gap:var(--ark-space-1);flex-wrap:wrap;padding:0 var(--ark-space-2) var(--ark-space-2)}
.ark-collect-card-link{color:var(--ark-accent);font-size:var(--ark-text-xs);white-space:nowrap}
.ark-collect-card-missing{color:var(--ark-text-faint);font-size:var(--ark-text-xs)}

/* the shared selection highlight: tinted ground plus an inset accent bar on rows,
   an accent border on cards (one class, both renderers) */
.ark-collect-card-selected{border-color:var(--ark-accent);background:color-mix(in srgb,var(--ark-accent) 7%,transparent);box-shadow:inset 2px 0 0 var(--ark-accent)}

/* ------- detail panel ------- */
.ark-collect-detail{position:sticky;top:0;border:1px solid var(--ark-border);border-radius:var(--ark-radius-lg);background:var(--ark-bg);padding:var(--ark-space-3);display:flex;flex-direction:column;gap:var(--ark-space-2);min-width:0}
.ark-collect-detail-empty{margin:0;color:var(--ark-text-faint)}
/* the narrow detail layer's close affordance: display:none in the multi-column
   layout, where the detail is a permanent column with nothing to close (flipped by
   the container query below) */
.ark-collect-detail-close{display:none}
.ark-collect-detail-head{display:flex;align-items:center;gap:var(--ark-space-2);flex-wrap:wrap}
.ark-collect-detail-when{color:var(--ark-text-muted);font-size:var(--ark-text-xs)}
.ark-collect-detail-grow{flex:1}
.ark-collect-detail-action{border:1px solid var(--ark-border);border-radius:var(--ark-radius-sm);background:var(--ark-bg);color:var(--ark-text-muted);padding:var(--ark-space-1) var(--ark-space-2);font-size:var(--ark-text-xs);font-family:var(--ark-font);cursor:pointer;white-space:nowrap}
.ark-collect-detail-action:hover{border-color:var(--ark-text-faint);color:var(--ark-text)}
.ark-collect-detail-action.ark-collect-action-discard{color:var(--ark-danger)}
.ark-collect-detail-action:disabled{opacity:.6;cursor:default}
.ark-collect-detail-source{display:flex;align-items:center;gap:var(--ark-space-2);min-width:0;color:var(--ark-text-muted);font-size:var(--ark-text-xs)}
.ark-collect-detail-source .ark-collect-source-mark{width:23px;height:23px}
.ark-collect-detail-host{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.ark-collect-detail-title{font-size:var(--ark-text-md);font-weight:600;margin:0;overflow-wrap:anywhere}
.ark-collect-detail-url{color:var(--ark-accent);font-size:var(--ark-text-xs);overflow-wrap:anywhere}
.ark-collect-detail-meta{display:flex;align-items:center;gap:var(--ark-space-2);flex-wrap:wrap;padding-bottom:var(--ark-space-2);border-bottom:1px solid var(--ark-border-soft);color:var(--ark-text-muted);font-size:var(--ark-text-xs)}
.ark-collect-detail-summary-heading{margin:0;color:var(--ark-text);font-size:var(--ark-text-sm);font-weight:600}
.ark-collect-detail-summary{margin:0;color:var(--ark-text);font-size:var(--ark-text-sm)}
/* the failed/waiting readouts are tinted boxes like the prototype's error/processing boxes */
.ark-collect-detail-error{margin:0;color:var(--ark-danger);font-size:var(--ark-text-sm);word-break:break-word;border:1px solid color-mix(in srgb,var(--ark-danger) 30%,transparent);background:color-mix(in srgb,var(--ark-danger) 7%,transparent);border-radius:var(--ark-radius);padding:var(--ark-space-2) var(--ark-space-3)}
.ark-collect-detail-pending{margin:0;color:var(--ark-warn);font-size:var(--ark-text-sm);word-break:break-word;border:1px solid color-mix(in srgb,var(--ark-warn) 30%,transparent);background:color-mix(in srgb,var(--ark-warn) 7%,transparent);border-radius:var(--ark-radius);padding:var(--ark-space-2) var(--ark-space-3)}
.ark-collect-detail-note{display:flex;align-items:center;gap:var(--ark-space-2);flex-wrap:wrap}
.ark-collect-detail-note-path{font-family:var(--ark-font-mono);font-size:var(--ark-text-xs);color:var(--ark-text-faint);word-break:break-all}

/* issue 06 organizing editor in the detail panel: one category select, tag chips with
   per-tag remove buttons and an add-input; bound at creation time like every other row */
.ark-collect-detail-organize{display:flex;flex-direction:column;gap:var(--ark-space-2);border-top:1px solid var(--ark-border-soft);padding-top:var(--ark-space-2)}
.ark-collect-detail-category-row,.ark-collect-detail-tags-row{display:flex;align-items:center;gap:var(--ark-space-2);flex-wrap:wrap}
.ark-collect-detail-field-label{color:var(--ark-text-faint);font-size:var(--ark-text-xs);flex:none;width:3em}
.ark-collect-detail-tags{display:flex;gap:var(--ark-space-1);flex-wrap:wrap;flex:1;min-width:0}
.ark-collect-detail-tag{display:inline-flex;align-items:center;gap:2px;border:1px solid var(--ark-border);border-radius:var(--ark-radius-pill);padding:0 var(--ark-space-2);font-size:var(--ark-text-xs);color:var(--ark-text-muted);background:var(--ark-bg-sunken);white-space:nowrap}
.ark-collect-tag-remove{border:0;background:none;color:var(--ark-text-faint);cursor:pointer;padding:0;font-size:var(--ark-text-sm);line-height:1}
.ark-collect-tag-remove:hover{color:var(--ark-danger)}
.ark-collect-tag-input{width:110px;background:var(--ark-bg);color:var(--ark-text);border:1px solid var(--ark-border);border-radius:var(--ark-radius);padding:var(--ark-space-1) var(--ark-space-2);font:inherit;font-size:var(--ark-text-sm)}
.ark-collect-tag-input:focus{outline:none;border-color:var(--ark-accent)}

/* ------- narrow container (issue 08) ------- */
/* The regions collapse on container queries - an Obsidian panel can be narrow inside
   a wide window, so breakpoints key off the container's real width, not media queries.
   Below 900px the sidebar hides and the tab row carries view switching (the two
   lifecycle anchors join the tabs there). Below 640px the body is one column and the
   detail becomes a closeable layer over the list region: the flag class on the view
   root (set by user selection, cleared by the close button or Escape) swaps the list
   region and the detail in place. The layer stays in flow on purpose - no
   position:fixed, so no transform-ancestor or overflow-clip blind spot. jsdom
   computes neither container queries nor layout: tests assert classes and structure,
   the visual breakpoints are verified on a real host (spec Testing Decisions). */
@container (max-width:900px){
  .ark-collect-workspace{grid-template-columns:minmax(0,1fr) minmax(240px,300px)}
  .ark-collect-sidebar{display:none}
  .ark-collect-tab-lifecycle{display:inline-flex}
}
@container (max-width:640px){
  .ark-collect-workspace{grid-template-columns:minmax(0,1fr)}
  .ark-collect-detail{display:none}
  .ark-collect-detail-open .ark-collect-detail{display:flex}
  .ark-collect-detail-open .ark-collect-main{display:none}
  .ark-collect-detail-close{display:inline-flex}
  /* prototype mobile form: the row regroups instead of scattering */
  .ark-collect-row{grid-template-columns:minmax(0,1fr) auto}
  .ark-collect-row-main{grid-column:1;grid-row:1/3}
  .ark-collect-row-cat{grid-column:2;grid-row:1;justify-self:end}
  .ark-collect-row-status{grid-column:2;grid-row:2;justify-self:end}
  .ark-collect-row-tags{display:none}
  .ark-collect-row-actions{grid-column:1/3;grid-row:3}
}
`;

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function btn(className, text) {
  const node = el('button', className, text);
  node.type = 'button';
  return node;
}

function badge(className, text) {
  return el('span', 'ark-collect-badge' + (className ? ` ark-collect-badge-${className}` : ''), text);
}

function option(label, value) {
  // document.createElement, not the Option constructor: the module must not rely on
  // globals beyond `document` (jsdom loads it without window-level constructors)
  const node = document.createElement('option');
  node.value = value;
  node.textContent = label;
  return node;
}

const STATUS_LABELS = { pending: '待处理', processing: '处理中', success: '成功', failed: '失败' };
const SOURCE_LABELS = { article: '网页', bili: 'B 站' };
/* issue 09: the transcription wait's polled states - a pending entry's recorded job
   reads 转写中 while it runs; once the text is in (state done) the view resumes the
   summary generation on its own (one automatic retry per job id) and the entry reads
   正在生成摘要 until the terminal answer lands; failed and lost read as plain 待处理
   again - the data status stays `pending` for counts and filters either way */
const JOB_BADGE_LABELS = { running: '转写中', done: '待重试' };
const RESUMING_LABEL = '正在生成摘要';
/* issue 09: the capture bar's note-template default - what an entry generates with
   unless the user picks another template from the service's list */
const DEFAULT_TEMPLATE = '简要摘要';
// issue 07: the lifecycle is the entry's own frontmatter key, answered on every record;
// the main list is the active view and archived/discarded get their own views
const LIFECYCLE_LABELS = { active: '主列表', archived: '已归档', discarded: '已丢弃' };
/* the sidebar's view group: one choice = one lifecycle+status view. The main list is
   every active entry; the middle four are active with one status; archived/discarded
   are the whole lifecycle. Counts are computed from the loaded entries. */
const VIEW_ITEMS = [
  ['all', '全部条目', '▤'],
  ['pending', '待处理', '○'],
  ['processing', '处理中', '◷'],
  ['success', '成功', '✓'],
  ['failed', '失败', '!'],
  ['archived', '已归档', '⌑'],
  ['discarded', '已丢弃', '⌫'],
];
const DOT_CLASSES = ['ark-collect-dot-a', 'ark-collect-dot-b', 'ark-collect-dot-c', 'ark-collect-dot-d'];

function formatTime(value) {
  const moment = new Date(value);
  return Number.isNaN(moment.getTime()) ? String(value) : moment.toLocaleString();
}

function hostOf(url) {
  try {
    return new URL(url).hostname.replace(/^www\./, '');
  } catch (error) {
    return '';
  }
}

function dotClass(name) {
  let hash = 0;
  for (const ch of String(name)) hash = (hash * 31 + ch.codePointAt(0)) >>> 0;
  return DOT_CLASSES[hash % DOT_CLASSES.length];
}

// attribute-selector escaping without reaching for window.CSS (module globals contract)
function attrSel(value) {
  return String(value).replace(/["\\]/g, '\\$1');
}

export function setup(ctx) {
  return ctx.registerView({
    id: 'list', label: '采集', icon: 'library',
    mount(container) {
      const style = el('style');
      style.textContent = VIEW_CSS;
      container.classList.add('ark-collect-view');

      /* ------- capture bar: label + one big link input + the accent submit button;
         the optional title rides along as a small inline input ------- */
      const capture = el('div', 'ark-collect-capture');
      capture.append(el('span', 'ark-collect-capture-label', '粘贴链接'));
      const captureWrap = el('div', 'ark-collect-capture-wrap');
      captureWrap.append(el('span', 'ark-collect-capture-mark', '↗'));
      const urlInput = document.createElement('input');
      urlInput.className = 'ark-collect-url';
      urlInput.placeholder = '粘贴 B 站视频或网页文章链接';
      urlInput.type = 'url';
      urlInput.setAttribute('aria-label', '采集链接');
      captureWrap.append(urlInput);
      const titleInput = document.createElement('input');
      titleInput.className = 'ark-collect-input-title';
      titleInput.placeholder = '标题（可选）';
      titleInput.setAttribute('aria-label', '标题（可选，默认取自链接）');
      /* issue 09: the note-template select - the service's template list (its own
         Vault folder, user editable) lands here; the default is always offered first
         so the control works even when the list read fails */
      const templateSelect = document.createElement('select');
      templateSelect.className = 'ark-collect-select ark-collect-template';
      templateSelect.setAttribute('aria-label', '笔记模板');
      const submitBtn = el('button', 'ark-collect-btn ark-collect-btn-primary ark-collect-submit', '开始采集');
      submitBtn.type = 'button';
      capture.append(captureWrap, titleInput, templateSelect, submitBtn);
      const hint = el('p', 'ark-collect-hint',
        '提交后立即采集：取回正文并按所选笔记模板生成一篇摘要笔记；网页文章与 B 站视频链接都可提交，B 站视频建议用 bilibili.com 直链（分 P 用 ?p= 指定，短链上的 ?p= 不生效）。模板存放在 Vault 的 collect 数据目录「模板/」里，可自行增改。');

      const problem = el('p', 'ark-collect-problem');
      const notice = el('p', 'ark-collect-notice');
      const problemsBox = el('div', 'ark-collect-problems');

      /* ------- sidebar: view group / categories / tag cloud / sources ------- */
      const sidebar = el('aside', 'ark-collect-sidebar');
      sidebar.setAttribute('aria-label', '采集导航');

      const viewGroup = el('div', 'ark-collect-side-group');
      viewGroup.append(el('div', 'ark-collect-side-heading', '采集'));
      const viewButtons = {};
      const viewCountEls = {};
      for (const [id, label, icon] of VIEW_ITEMS) {
        const item = btn('ark-collect-side-link');
        item.dataset.view = id;
        item.append(el('span', 'ark-collect-side-icon', icon), el('span', 'ark-collect-side-label', label));
        const count = el('span', 'ark-collect-side-count', '0');
        item.append(count);
        viewButtons[id] = item;
        viewCountEls[id] = count;
        viewGroup.append(item);
      }

      const catGroup = el('div', 'ark-collect-side-group');
      const catHeading = el('div', 'ark-collect-side-heading');
      catHeading.append(el('span', null, '分类'));
      const manageBtn = btn('ark-collect-manage-btn', '管理');
      manageBtn.setAttribute('aria-label', '管理分类');
      catHeading.append(manageBtn);
      const allCatBtn = btn('ark-collect-side-link ark-collect-side-cat', '所有分类');
      allCatBtn.dataset.category = '';
      allCatBtn.setAttribute('aria-pressed', 'false');
      const catHost = el('div', 'ark-collect-side-group');
      // the inline management panel for the category vocabulary itself (closed by default;
      // [hidden]{display:none!important} keeps the closed state from rendering a box)
      const managePanel = el('div', 'ark-collect-category-manage');
      managePanel.hidden = true;
      catGroup.append(catHeading, allCatBtn, catHost, managePanel);

      const tagGroup = el('div', 'ark-collect-side-group');
      tagGroup.append(el('div', 'ark-collect-side-heading', '常用标签'));
      const tagHost = el('div', 'ark-collect-side-chip-row');

      const sourceGroup = el('div', 'ark-collect-side-group');
      sourceGroup.append(el('div', 'ark-collect-side-heading', '来源'));
      const sourceRow = el('div', 'ark-collect-side-chip-row');
      const sourceButtons = {};
      for (const [value, label] of [['bili', 'B 站'], ['article', '网页']]) {
        const chip = btn('ark-collect-side-chip ark-collect-side-source', label);
        chip.dataset.source = value;
        chip.setAttribute('aria-pressed', 'false');
        sourceButtons[value] = chip;
        sourceRow.append(chip);
      }
      tagGroup.append(tagHost);
      sourceGroup.append(sourceRow);
      sidebar.append(viewGroup, catGroup, tagGroup, sourceGroup);

      /* ------- central list region ------- */
      const main = el('div', 'ark-collect-main');
      const head = el('div', 'ark-collect-main-head');
      const titleLine = el('div', 'ark-collect-title-line');
      const pageTitle = el('h1', 'ark-collect-page-title', '全部条目');
      const resultTotal = el('span', 'ark-collect-result-total', '');
      titleLine.append(pageTitle, resultTotal);
      head.append(titleLine, el('p', 'ark-collect-page-subtitle', '视频和网页内容集中查看与整理'));

      /* toolbar: search + sort + the list/cards switch - the source/status/category/tag
         controls moved into the sidebar, so the row stays one clean group */
      const toolbar = el('div', 'ark-collect-toolbar');
      const searchWrap = el('label', 'ark-collect-search-wrap');
      searchWrap.append(el('span', null, '⌕'));
      const searchInput = document.createElement('input');
      searchInput.className = 'ark-collect-search';
      searchInput.type = 'search';
      searchInput.placeholder = '搜索标题、来源或标签';
      searchInput.setAttribute('aria-label', '搜索采集条目');
      searchWrap.append(searchInput);
      const sortSelect = document.createElement('select');
      sortSelect.className = 'ark-collect-sort';
      sortSelect.setAttribute('aria-label', '排序方式');
      sortSelect.append(option('最新采集在前', 'newest'), option('按标题', 'title'));
      /* issue 08: the list/cards presentation switch. Both renderers read the same
         filters and selection - this control only picks the renderer, so it never
         touches the filter state (the buttons' pressed state syncs in render) */
      const modeGroup = el('div', 'ark-collect-view-toggle');
      modeGroup.setAttribute('role', 'group');
      modeGroup.setAttribute('aria-label', '浏览布局');
      const listModeBtn = btn('ark-collect-btn ark-collect-mode-list', '列表');
      listModeBtn.setAttribute('aria-pressed', 'false');
      const cardsModeBtn = btn('ark-collect-btn ark-collect-mode-cards', '卡片');
      cardsModeBtn.setAttribute('aria-pressed', 'true');
      modeGroup.append(listModeBtn, cardsModeBtn);
      toolbar.append(searchWrap, sortSelect, modeGroup);

      /* status tabs: the status five mirror the sidebar's status views; the two
         lifecycle anchors join the row where the sidebar is hidden (container query) */
      const tabs = el('nav', 'ark-collect-tabs');
      tabs.setAttribute('aria-label', '处理状态');
      const statusTabButtons = {};
      for (const [value, label] of [['all', '全部'], ...Object.entries(STATUS_LABELS)]) {
        const tab = btn('ark-collect-tab', label);
        tab.dataset.status = value;
        tab.setAttribute('aria-pressed', 'false');
        statusTabButtons[value] = tab;
        tabs.append(tab);
      }
      const lifecycleTabButtons = {};
      for (const id of ['archived', 'discarded']) {
        const tab = btn('ark-collect-tab ark-collect-tab-lifecycle', LIFECYCLE_LABELS[id]);
        tab.dataset.view = id;
        tab.setAttribute('aria-pressed', 'false');
        lifecycleTabButtons[id] = tab;
        tabs.append(tab);
      }

      const list = el('div', 'ark-collect-list');
      list.replaceChildren(el('p', 'ark-collect-loading', '正在读取采集列表…'));
      main.append(head, toolbar, tabs, list);

      /* ------- detail panel ------- */
      const detail = el('aside', 'ark-collect-detail');
      detail.setAttribute('aria-label', '条目详情');
      // tabindex=-1: the detail region is a script-focus target (user selections hand
      // focus to it), not a Tab-stop; in the narrow layout, closing the layer sets
      // display:none on this aside, which makes the same focus call a safe no-op
      detail.tabIndex = -1;

      const workspace = el('div', 'ark-collect-workspace');
      workspace.append(sidebar, main, detail);
      container.append(style, capture, hint, problem, notice, problemsBox, workspace);

      let disposed = false;
      let entries = [];
      // the single source of truth for what the user sees: presentation modes (issue 08's
      // list/cards switch) read the same filters and selection instead of owning copies.
      // The status filter is shared by the sidebar's status views and the tab row: both
      // write it, both mirror it (whichever the user operates, the other highlights).
      const filters = { query: '', source: 'all', status: 'all', category: '', tag: '', sort: 'newest' };
      // issue 08: which renderer the list uses - a presentation fact, not a filter, so
      // switching never touches filters or selectedId (cards keep the pre-08 behavior)
      let viewMode = 'cards';
      // issue 08: whether the narrow layout shows the detail as a closeable layer. The
      // flag rides a class on the view root; the wide layout's CSS ignores it, so user
      // selections can always set it and stay harmless in the two-column layout.
      // Deliberately not position:fixed: the layer is the in-flow detail region, which
      // keeps it clear of the fixed-overlay/transform-ancestor blind spot.
      let detailOpen = false;
      // the lifecycle view is a sibling of the filters, not one of them: it decides which
      // part of the library is on the table, while search/source/status keep applying
      // inside every view; a stale service answer without the key still reads as active
      let lifecycleView = 'active';
      const lifecycleOf = entry => entry.lifecycle || 'active';
      let loaded = false;
      let selectedId = null;
      // issue 04: the one retry currently in flight, if any - the flight state is this
      // view's own (the PATCH answer is already terminal), and a second click while it
      // holds an id is a no-op instead of a second request
      let retryingId = null;
      /* the transcription wait's polled side: one 20s timer for the whole view (never
         per entry) asks the read-only status endpoint for every loaded pending entry
         with a recorded job, and the answers land in `jobStates` (id -> {job, state,
         stage, fraction, failure, at}). This is the frontend asking about a job the
         user started, only while the view is mounted; the service itself never polls
         in the background and no request ever waits on the job. */
      let pollTimer = null;
      let polling = false;
      const jobStates = new Map();
      // issue 06: the category vocabulary the service keeps in its own reserved note, the
      // management panel's visibility, and the typed drafts a refused request must keep
      let categories = [];
      let manageOpen = false;
      let renamingCategory = null;
      let renamingDraft = null;
      let createDraft = '';
      let tagDraft = '';
      let tagDraftOwner = null;
      /* issue 09: the service's note templates ({name, description} pairs from its own
         模板/ folder) for the capture bar's select, and the job ids whose summary
         generation this mount already resumed on its own. The set is per-mount on
         purpose: a job the view resumed once must never be resumed again in the same
         session (no auto loop), while reopening the page - the documented resume point
         for a wait that finished while the page was closed - starts a fresh set. */
      let templates = [];
      const autoResumed = new Set();
      // the sidebar control a click came from; the list rebuilds on every render, so the
      // focus is handed back to the rebuilt counterpart (keyboard flow survives)
      let sidebarFocus = null;

      // every active tag chip (AND, case-insensitive) must be on the entry; the chips
      // write the same comma-separated filter the old text input owned
      const wantedTags = () => filters.tag.split(/[,，]/)
        .map(tag => tag.trim().toLowerCase()).filter(Boolean);

      function visibleEntries() {
        const query = filters.query.trim().toLowerCase();
        const tagWants = wantedTags();
        const list = entries.filter(entry => {
          if (lifecycleOf(entry) !== lifecycleView) return false;
          if (filters.source !== 'all' && entry.source !== filters.source) return false;
          if (filters.status !== 'all' && entry.status !== filters.status) return false;
          // the category filter compares the stored reference by name; an entry without
          // the key never matches a real category, whatever the name is (even `all`)
          if (filters.category && entry.category !== filters.category) return false;
          if (tagWants.length) {
            const tags = (entry.tags || []).map(tag => String(tag).toLowerCase());
            if (!tagWants.every(want => tags.includes(want))) return false;
          }
          if (query) {
            // one haystack per entry: joining with newlines keeps a query from
            // spanning two fields and matching a title tail plus a url head
            const hay = [entry.title, entry.url, entry.source, SOURCE_LABELS[entry.source] || '',
              entry.category || ''].concat(entry.tags || []).join('\n').toLowerCase();
            if (!hay.includes(query)) return false;
          }
          return true;
        });
        return sortEntries(list);
      }

      function sortEntries(list) {
        const stamp = entry => {
          const time = new Date(entry.created_at);
          return Number.isNaN(time.getTime()) ? 0 : time.getTime();
        };
        if (filters.sort === 'title') {
          return list.sort((a, b) => String(a.title).localeCompare(String(b.title))
            || String(a.id).localeCompare(String(b.id)));
        }
        // newest collection time first, whatever order the service listed them in;
        // ties fall back to the id so the order is stable
        return list.sort((a, b) => stamp(b) - stamp(a) || String(a.id).localeCompare(String(b.id)));
      }

      /* ------- sidebar rendering: counts are recomputed from the loaded entries on
         every render; the view buttons and source chips are static DOM whose pressed
         state syncs in place, while categories and tags rebuild (they track the
         vocabulary and the entries) ------- */
      function viewActive(id) {
        if (id === 'archived' || id === 'discarded') return lifecycleView === id;
        if (lifecycleView !== 'active') return false;
        return filters.status === (id === 'all' ? 'all' : id);
      }

      function viewCounts() {
        const active = entries.filter(entry => lifecycleOf(entry) === 'active');
        const withStatus = status => active.filter(entry => entry.status === status).length;
        return {
          all: active.length,
          pending: withStatus('pending'),
          processing: withStatus('processing'),
          success: withStatus('success'),
          failed: withStatus('failed'),
          archived: entries.filter(entry => lifecycleOf(entry) === 'archived').length,
          discarded: entries.filter(entry => lifecycleOf(entry) === 'discarded').length,
        };
      }

      // the cloud aggregates every loaded entry's tags by frequency (ties alphabetical),
      // capped like the prototype so the group stays scannable
      function tagCloud() {
        const freq = new Map();
        for (const entry of entries) {
          for (const tag of entry.tags || []) freq.set(tag, (freq.get(tag) || 0) + 1);
        }
        return [...freq.entries()]
          .sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]))
          .slice(0, 9)
          .map(([tag]) => tag);
      }

      function tagActive(tag) {
        return wantedTags().includes(String(tag).toLowerCase());
      }

      function toggleTag(tag) {
        const key = String(tag).toLowerCase();
        const wanted = wantedTags();
        filters.tag = (wanted.includes(key)
          ? wanted.filter(item => item !== key)
          : [...wanted, key]).join(',');
      }

      function updateSidebar() {
        const counts = viewCounts();
        for (const [id] of VIEW_ITEMS) {
          const active = viewActive(id);
          viewButtons[id].classList.toggle('active', active);
          viewButtons[id].setAttribute('aria-current', active ? 'true' : 'false');
          viewCountEls[id].textContent = String(counts[id]);
        }
        allCatBtn.classList.toggle('active', filters.category === '');
        allCatBtn.setAttribute('aria-pressed', String(filters.category === ''));
        catHost.replaceChildren(...categories.map(name => {
          const item = btn('ark-collect-side-link ark-collect-side-cat');
          item.dataset.category = name;
          const dot = el('i', `ark-collect-dot ${dotClass(name)}`);
          dot.setAttribute('aria-hidden', 'true');
          item.append(dot, el('span', 'ark-collect-side-label', name));
          const n = entries.filter(entry => lifecycleOf(entry) === 'active'
            && entry.category === name).length;
          item.append(el('span', 'ark-collect-side-count', String(n)));
          const catActive = filters.category === name;
          item.classList.toggle('active', catActive);
          item.setAttribute('aria-pressed', String(catActive));
          item.onclick = () => {
            sidebarFocus = { kind: 'cat', key: name };
            filters.category = name;
            render();
          };
          return item;
        }));
        tagHost.replaceChildren(...tagCloud().map(tag => {
          const active = tagActive(tag);
          const chip = btn('ark-collect-side-chip ark-collect-side-tag', tag);
          chip.dataset.tag = tag;
          chip.setAttribute('aria-pressed', String(active));
          chip.classList.toggle('active', active);
          chip.onclick = () => {
            sidebarFocus = { kind: 'tag', key: tag };
            toggleTag(tag);
            render();
          };
          return chip;
        }));
        for (const [value, chip] of Object.entries(sourceButtons)) {
          const active = filters.source === value;
          chip.classList.toggle('active', active);
          chip.setAttribute('aria-pressed', String(active));
        }
        renderManage();
      }

      function refocusSidebar() {
        if (!sidebarFocus) return;
        const { kind, key } = sidebarFocus;
        sidebarFocus = null;
        const selector = kind === 'cat'
          ? `.ark-collect-side-cat[data-category="${attrSel(key)}"]`
          : `.ark-collect-side-tag[data-tag="${attrSel(key)}"]`;
        const node = sidebar.querySelector(selector);
        if (node && typeof node.focus === 'function') node.focus();
      }

      /* ------- tabs: mirror the status dimension (and carry the two lifecycle views
         where the sidebar is hidden); neither rebuilds, so focus survives ------- */
      function updateTabs() {
        for (const [value, tab] of Object.entries(statusTabButtons)) {
          // 全部 highlights only on the main list: in the archived/discarded views the
          // lifecycle tab carries the highlight instead (never two at once)
          const active = value === 'all'
            ? filters.status === 'all' && lifecycleView === 'active'
            : filters.status === value;
          tab.classList.toggle('active', active);
          tab.setAttribute('aria-pressed', String(active));
        }
        for (const [id, tab] of Object.entries(lifecycleTabButtons)) {
          const active = lifecycleView === id && filters.status === 'all';
          tab.classList.toggle('active', active);
          tab.setAttribute('aria-pressed', String(active));
        }
      }

      function viewTitle() {
        if (lifecycleView === 'archived' || lifecycleView === 'discarded') {
          return LIFECYCLE_LABELS[lifecycleView];
        }
        return filters.status === 'all' ? '全部条目' : (STATUS_LABELS[filters.status] || filters.status);
      }

      function updatePageHead(visible) {
        pageTitle.textContent = viewTitle();
        resultTotal.textContent = `${visible.length} 条`;
      }

      function renderList(visible) {
        list.classList.toggle('ark-collect-list-cards', viewMode === 'cards');
        if (!entries.length) {
          // the empty library: the service answered and simply has nothing yet
          list.replaceChildren(el('p', 'ark-collect-empty', '没有采集条目。粘贴一个网页文章或 B 站视频链接开始采集。'));
          return;
        }
        if (!entries.some(entry => lifecycleOf(entry) === lifecycleView)) {
          // the library has entries but this view's lifecycle has none: an active main
          // list may be fully archived or discarded, so say where to look
          const copy = lifecycleView === 'active'
            ? '主列表没有待整理的采集条目，已归档或已丢弃的条目可在对应视图找回。'
            : `没有${LIFECYCLE_LABELS[lifecycleView]}的采集条目。`;
          list.replaceChildren(el('p', 'ark-collect-empty', copy));
          return;
        }
        if (lifecycleView === 'active' && filters.status !== 'all'
          && !entries.some(entry => lifecycleOf(entry) === 'active'
            && entry.status === filters.status)) {
          // a status view (待处理/处理中/成功/失败) whose slice of the main list is empty:
          // a view state, distinct from the empty library above and from no-match below
          list.replaceChildren(el('p', 'ark-collect-empty', `没有${STATUS_LABELS[filters.status]}的采集条目。`));
          return;
        }
        if (!visible.length) {
          // entries exist but none survives the current search/filters - a different
          // state from the empty library above, and from a read error below
          const reason = filters.query.trim()
            ? `没有匹配「${filters.query.trim()}」的条目`
            : '没有匹配当前筛选条件的条目';
          list.replaceChildren(el('p', 'ark-collect-nomatch', `${reason}，调整搜索或筛选条件再试。`));
          return;
        }
        // issue 08: the two renderers are siblings over the same visible set and the
        // same selection - only the DOM shape differs
        list.replaceChildren(...visible.map(viewMode === 'list' ? renderRow : renderCard));
      }

      /* issue 08: the two renderers share one selectable-node shape - the selected
         highlight class, click/keyboard selection with its button-and-link guard, and
         the DOM handle the focus/scroll code finds by entry id after a re-render. */
      function selectable(node, entry) {
        if (entry.id === selectedId) node.classList.add('ark-collect-card-selected');
        node.tabIndex = 0;
        node.setAttribute('aria-label', entry.title);
        // the entry id rides the DOM so focus and scroll can find the selected node
        // after a re-render (mode switch, layer close)
        node.dataset.entryId = entry.id;
        const select = () => selectEntry(entry.id);
        node.onclick = event => {
          if (event.target && event.target.closest && event.target.closest('button, a')) return;
          select();
        };
        node.onkeydown = event => {
          if ((event.key === 'Enter' || event.key === ' ') && event.target === node) {
            event.preventDefault();
            select();
          }
        };
        return node;
      }

      function sourceMark(entry) {
        const isBili = entry.source === 'bili';
        const node = el('span', `ark-collect-source-mark ${isBili ? 'ark-collect-source-bili' : 'ark-collect-source-article'}`,
          isBili ? '哔哩' : 'WEB');
        // the glyph is abbreviated, so the accessible name carries the full source
        node.setAttribute('aria-label', SOURCE_LABELS[entry.source] || entry.source);
        return node;
      }

      /* the recorded job's polled state, or null while nothing is known: only a pending
         entry with a recorded job can have one, and a job id that changed (a retry
         restarted the transcription) invalidates the polled state of the old job.
         issue 09: the record may carry `resuming` - this mount has already fired the
         one automatic summary generation for the job and its PATCH is in flight. */
      function transcribeState(entry) {
        if (entry.status !== 'pending' || !entry.transcribe_job) return null;
        const state = jobStates.get(entry.id);
        return state && state.job === entry.transcribe_job ? state : null;
      }

      /* the status readout's label: a polled running job reads 转写中, a finished one
         whose summary this view is generating reads 正在生成摘要, a finished one still
         waiting reads 待重试 (the manual retry stays for a failed resume); failed, lost
         and never-polled pending entries keep the data status */
      function statusText(entry) {
        const job = transcribeState(entry);
        if (job && job.resuming) return RESUMING_LABEL;
        return (job && JOB_BADGE_LABELS[job.state]) || STATUS_LABELS[entry.status] || entry.status;
      }

      /* the wait box's text: the service's static message until the first poll answers,
         then the live progress - running names the stage (plus a percent when the
         extension reports a fraction), done says the automatic summary generation is
         coming (or shows it running), failed and lost explain and point at the retry */
      function waitText(entry) {
        const job = transcribeState(entry);
        if (!job) return entry.error;
        if (job.state === 'running') {
          const percent = typeof job.fraction === 'number' && Number.isFinite(job.fraction)
            ? ` ${Math.round(job.fraction * 100)}%` : '';
          return `转写中：${job.stage || '排队中'}${percent}`;
        }
        if (job.resuming) return `${RESUMING_LABEL}…`;
        if (job.state === 'done') return '转写已完成，正在自动生成摘要；若失败可点「重试」';
        if (job.state === 'failed') return `转写失败：${job.failure || '原因未知'}，可重试`;
        if (job.state === 'lost') return '转写任务已丢失（服务重启过），点「重试」重新开始';
        return entry.error;
      }

      function statusMark(entry) {
        const node = el('span', `ark-collect-entry-status ${entry.status}`, statusText(entry));
        const dot = el('i', 'ark-collect-status-dot');
        dot.setAttribute('aria-hidden', 'true');
        node.prepend(dot);
        return node;
      }

      function categoryChip(entry) {
        const name = entry.category || '';
        const chip = badge(name ? 'category' : null, name || '未分类');
        if (!name) chip.classList.add('ark-collect-badge-uncategorized');
        return chip;
      }

      function tagChips(entry) {
        return (entry.tags || []).map(tag => badge('tag', tag));
      }

      /* the linked summary note's open affordance, shared by the card actions and the
         detail panel: the button through ctx.openNote, or the honest missing-note text
         when a success record's note is gone */
      function noteOpen(entry) {
        if (!entry.note_path) {
          return el('span', 'ark-collect-card-missing', '摘要笔记缺失，无法打开');
        }
        const open = btn('ark-collect-btn ark-collect-note-btn', '打开笔记');
        open.onclick = () => ctx.openNote(entry.note_path);
        return open;
      }

      /* the source anchor is one shape in both places (card action row and detail);
         label and class differ per site, href/target/rel are the same contract */
      function sourceLink(className, label, url) {
        const link = document.createElement('a');
        link.className = className;
        link.href = url;
        link.target = '_blank';
        link.rel = 'noreferrer';
        link.textContent = label;
        return link;
      }

      /* the records a retry reaches: failed and waiting entries in the active lifecycle.
         The backend refuses a retry on an archived or discarded record (restoring is the
         explicit way back), so those views offer no retry button - the row, the card and
         the detail panel all keep quiet; a success entry needs no retry and gets none. */
      const canRetry = entry => (entry.status === 'failed' || entry.status === 'pending')
        && lifecycleOf(entry) === 'active';

      /* the retry button for a failed or waiting record: one PATCH re-runs the source's
         own pipeline on the original entry, the answer is terminal, and while this id's
         retry is in flight the button disables itself into 重试中… instead of faking a
         local state change */
      function retryButton(entry) {
        const flying = entry.id === retryingId;
        const node = btn('ark-collect-btn ark-collect-retry-btn', flying ? '重试中…' : '重试');
        node.disabled = flying || Boolean(retryingId);
        node.onclick = () => retryEntry(entry.id);
        return node;
      }

      /* the row's own lifecycle affordance (归档 on active rows, 恢复 otherwise): the
         class is distinct from the detail panel's .ark-collect-action-* buttons */
      function rowLifecycleButton(entry) {
        const restore = lifecycleOf(entry) !== 'active';
        const node = btn(`ark-collect-row-action ${restore ? 'ark-collect-row-restore' : 'ark-collect-row-archive'}`,
          restore ? '恢复' : '归档');
        node.disabled = Boolean(retryingId);
        node.onclick = () => changeLifecycle(entry.id, restore ? 'restore' : 'archive');
        return node;
      }

      function rowActions(entry) {
        const box = el('span', 'ark-collect-row-actions');
        if (canRetry(entry)) box.append(retryButton(entry));
        box.append(rowLifecycleButton(entry));
        return box;
      }

      /* issue 08 list mode: one dense row per entry (source mark, title, meta line,
         organizing chips, status dot, actions). Same data source and selection
         semantics as the cards: the row is selectable by click or keyboard, its
         buttons keep working without changing the selection, and the selected row
         carries the shared highlight. */
      function renderRow(entry) {
        const row = selectable(el('article', 'ark-collect-row'), entry);
        const mainCell = el('span', 'ark-collect-row-main');
        const copy = el('span', 'ark-collect-row-copy');
        copy.append(el('span', 'ark-collect-row-title', entry.title));
        const host = hostOf(entry.url);
        copy.append(el('span', 'ark-collect-row-time', `${host ? `${host} · ` : ''}${formatTime(entry.created_at)}`));
        mainCell.append(sourceMark(entry), copy);
        const catCell = el('span', 'ark-collect-row-cat');
        catCell.append(categoryChip(entry));
        const tagsCell = el('span', 'ark-collect-row-tags');
        tagsCell.append(...tagChips(entry));
        const statusCell = el('span', 'ark-collect-row-status');
        statusCell.append(statusMark(entry));
        row.append(mainCell, catCell, tagsCell, statusCell, rowActions(entry));
        return row;
      }

      function renderCard(entry) {
        const card = selectable(el('article', 'ark-collect-card'), entry);
        const cardHead = el('div', 'ark-collect-card-head');
        const headCopy = el('div', 'ark-collect-card-headcopy');
        headCopy.append(el('h3', 'ark-collect-card-title', entry.title));
        const host = hostOf(entry.url);
        headCopy.append(el('span', 'ark-collect-card-time', `${host ? `${host} · ` : ''}${formatTime(entry.created_at)}`));
        cardHead.append(sourceMark(entry), headCopy);
        const body = el('div', 'ark-collect-card-body');
        if (entry.status === 'failed' && entry.error) {
          // the service's concrete reason, never a fabricated summary
          body.append(el('p', 'ark-collect-card-error', `失败原因：${entry.error}`));
        } else if (entry.status === 'pending') {
          // an async wait (a started local transcription): the service's own message
          // until the first poll answers, then the live progress; the card claims
          // neither a summary nor a note while the wait lasts
          const wait = waitText(entry);
          if (wait) body.append(el('p', 'ark-collect-card-pending', wait));
        } else if (entry.status === 'success' && entry.summary) {
          body.append(el('p', 'ark-collect-card-summary', entry.summary));
        }
        const footer = el('div', 'ark-collect-card-footer');
        footer.append(categoryChip(entry), ...tagChips(entry), statusMark(entry));
        body.append(footer);
        card.append(cardHead, body);
        const controls = el('div', 'ark-collect-card-actions');
        if (entry.status === 'success') {
          controls.append(noteOpen(entry), sourceLink('ark-collect-card-link', '打开原文', entry.url));
        }
        if (canRetry(entry)) controls.append(retryButton(entry));
        controls.append(rowLifecycleButton(entry));
        card.append(controls);
        return card;
      }

      /* user-initiated selection: moves the selection and, in the narrow layout, opens
         the detail layer (the wide layout renders the class harmless). Focus moves to
         the detail region itself (tabindex=-1), so the keyboard path starts at the top
         of the detail and Tab reaches its controls; in the narrow layout's closed
         state the aside is display:none and the same call is a safe no-op.
         Programmatic selections (initial load, locate, filter fallback) never open it. */
      function selectEntry(id) {
        selectedId = id;
        detailOpen = true;
        render();
        detail.focus();
      }

      /* closing the narrow detail layer returns to the list: the flag clears, focus
         goes back to the selected entry's own row (the element that opened the layer)
         and the row is brought back into view, so the reader lands where they left
         off. jsdom has neither focus scrolling nor layout - the scroll half is
         verified on the real host; the focus half is asserted by the tests. */
      function closeDetail() {
        if (!detailOpen) return;
        detailOpen = false;
        render();
        if (!selectedId) return;
        const node = list.querySelector(`[data-entry-id="${attrSel(selectedId)}"]`);
        if (!node) return;
        node.focus();
        if (typeof node.scrollIntoView === 'function') node.scrollIntoView({ block: 'nearest' });
      }

      /* detail panel: always the entry the user can see selected; with no visible entry
         it says so instead of showing a stale record. Order follows the prototype:
         head (source · time, actions right), source row, title, url, status meta,
         the summary/failed/waiting section, then the organize editor. */
      function renderDetail(visible) {
        const entry = visible.find(item => item.id === selectedId) || null;
        if (!entry) {
          detail.replaceChildren(el('p', 'ark-collect-detail-empty', '没有选中的采集条目。在左侧选择一条，查看来源、状态与摘要。'));
          return;
        }
        const headRow = el('div', 'ark-collect-detail-head');
        headRow.append(el('span', 'ark-collect-detail-when',
          `${SOURCE_LABELS[entry.source] || entry.source} · 采集于 ${formatTime(entry.created_at)}`),
          el('span', 'ark-collect-detail-grow'));
        // issue 08: the close affordance for the narrow layout's detail layer (Escape
        // works too). display:none in the multi-column layout, where the detail is a
        // permanent column and has nothing to close.
        const closeBtn = btn('ark-collect-btn ark-collect-detail-action ark-collect-detail-close', '关闭详情');
        closeBtn.setAttribute('aria-label', '关闭详情');
        closeBtn.onclick = () => closeDetail();
        headRow.append(closeBtn);
        if (canRetry(entry)) headRow.append(retryButton(entry));
        const act = (action, label) => {
          const node = btn(`ark-collect-btn ark-collect-detail-action ark-collect-action-${action}`, label);
          node.onclick = () => changeLifecycle(entry.id, action);
          node.disabled = Boolean(retryingId); // one request at a time touches the same record
          return node;
        };
        if (lifecycleOf(entry) === 'active') {
          headRow.append(act('archive', '归档'), act('discard', '丢弃'));
        } else {
          headRow.append(act('restore', '恢复'));
        }

        const sourceRowNode = el('div', 'ark-collect-detail-source');
        const host = hostOf(entry.url);
        sourceRowNode.append(sourceMark(entry), el('span', 'ark-collect-detail-host', host || entry.url));

        const meta = el('div', 'ark-collect-detail-meta');
        meta.append(el('span', null, statusText(entry)),
          el('span', null, '·'),
          el('span', null, SOURCE_LABELS[entry.source] || entry.source));
        if (lifecycleOf(entry) !== 'active') {
          // the lifecycle badge names the state the record sits in, next to the status
          meta.append(badge(null, LIFECYCLE_LABELS[lifecycleOf(entry)] || lifecycleOf(entry)));
        }

        detail.replaceChildren(headRow, sourceRowNode,
          el('h3', 'ark-collect-detail-title', entry.title),
          sourceLink('ark-collect-detail-url', `${entry.url} ↗`, entry.url),
          meta);
        if (entry.status === 'failed' && entry.error) {
          // the service's concrete reason; a failed record never shows a summary here
          detail.append(el('p', 'ark-collect-detail-error', `失败原因：${entry.error}`));
        } else if (entry.status === 'pending') {
          // an async wait: the service's message until the first poll answers, then the
          // live progress - still no summary and no note while the wait lasts
          const wait = waitText(entry);
          if (wait) detail.append(el('p', 'ark-collect-detail-pending', wait));
        } else if (entry.status === 'success') {
          detail.append(el('p', 'ark-collect-detail-summary-heading', '摘要笔记'));
          if (entry.summary) detail.append(el('p', 'ark-collect-detail-summary', entry.summary));
          const noteRow = el('div', 'ark-collect-detail-note');
          noteRow.append(noteOpen(entry));
          if (entry.note_path) noteRow.append(el('span', 'ark-collect-detail-note-path', entry.note_path));
          detail.append(noteRow);
        }
        detail.append(organizeEditor(entry));
      }

      /* issue 06: the organizing editor - one category select (未分类 is the empty
         value, a category named `all` is an ordinary option) and the tag chips, each
         with its own remove button, plus an add input. Every control sends exactly the
         key it edits; a refused request re-renders the editor from the unchanged local
         state, so a fake saved value is never shown. Inputs are bound at creation time
         (the jsdom-safe form), and the typed draft survives a re-render. */
      function organizeEditor(entry) {
        const box = el('div', 'ark-collect-detail-organize');
        const catRow = el('div', 'ark-collect-detail-category-row');
        const select = document.createElement('select');
        select.className = 'ark-collect-select ark-collect-detail-category';
        select.setAttribute('aria-label', '选择条目分类');
        // a dangling reference (a hand-edited file) still shows as the stored value
        const names = entry.category && !categories.includes(entry.category)
          ? [...categories, entry.category] : categories;
        select.replaceChildren(option('未分类', ''), ...names.map(name => option(name, name)));
        select.value = entry.category || '';
        select.onchange = () => setMeta(entry.id, { category: select.value || null }, '分类保存');
        catRow.append(el('span', 'ark-collect-detail-field-label', '分类'), select);
        const tagsRow = el('div', 'ark-collect-detail-tags-row');
        const tagList = el('div', 'ark-collect-detail-tags');
        for (const tag of entry.tags || []) {
          const chip = el('span', 'ark-collect-detail-tag');
          // the label sits in its own span so the chip's text stays the tag alone
          const remove = btn('ark-collect-tag-remove', '×');
          remove.setAttribute('aria-label', `移除标签 ${tag}`);
          remove.onclick = () => setMeta(entry.id,
            { tags: (entry.tags || []).filter(item => item !== tag) }, '标签保存');
          chip.append(el('span', 'ark-collect-detail-tag-label', tag), remove);
          tagList.append(chip);
        }
        if (tagDraftOwner !== entry.id) {
          tagDraft = '';
          tagDraftOwner = entry.id;
        }
        const addInput = document.createElement('input');
        addInput.className = 'ark-collect-tag-input';
        addInput.placeholder = '添加标签';
        addInput.setAttribute('aria-label', '添加标签');
        addInput.value = tagDraft;
        addInput.oninput = () => { tagDraft = addInput.value; };
        const add = () => {
          const value = addInput.value.trim();
          if (!value) return;
          // dedup keep-order, same rule the service applies; adding an existing tag is
          // an honest no-op request rather than a fake duplicate chip. The draft stays
          // until set_meta answers: a refused request rebuilds the input with it.
          setMeta(entry.id, { tags: [...new Set([...(entry.tags || []), value])] }, '标签保存');
          addInput.value = '';
        };
        const addBtn = btn('ark-collect-btn ark-collect-tag-add', '添加');
        addBtn.onclick = add;
        addInput.onkeydown = event => {
          if (event.key === 'Enter') {
            event.preventDefault();
            add();
          }
        };
        tagsRow.append(el('span', 'ark-collect-detail-field-label', '标签'), tagList, addInput, addBtn);
        box.append(catRow, tagsRow);
        return box;
      }

      async function retryEntry(id) {
        if (disposed || retryingId) return;
        problem.textContent = '';
        notice.textContent = '';
        retryingId = id;
        render(); // the flight state, before anything is claimed of the user's data
        try {
          const result = await ctx.request('/entries', {
            method: 'PATCH',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ id, action: 'retry' }),
          });
          if (disposed) return;
          retryingId = null;
          if (result && result.transcribing) {
            // the recorded transcription job is still running: nothing changed, the
            // answer says so, and the pending record stays exactly as the service keeps it
            notice.textContent = '本地转写仍在进行，完成后再来重试生成摘要。';
          }
          await load(); // the service's terminal answer is what the view shows
        } catch (error) {
          // a refused or failed request keeps the record as it was and shows the reason
          if (!disposed) problem.textContent = `重试失败：${error.message}`;
        } finally {
          if (disposed) return;
          retryingId = null;
          render();
        }
      }

      async function changeLifecycle(id, action) {
        if (disposed) return;
        problem.textContent = '';
        const labels = { archive: '归档', discard: '丢弃', restore: '恢复' };
        try {
          // one PATCH moves the one frontmatter key; nothing is mutated locally, so a
          // failed request leaves the record exactly where it was
          await ctx.request('/entries', {
            method: 'PATCH',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ id, action }),
          });
          if (disposed) return;
          await load(); // the service's persisted answer is what the view shows
        } catch (error) {
          if (!disposed) problem.textContent = `${labels[action]}失败：${error.message}`;
        }
      }

      /* issue 06: the metadata edit and the category vocabulary management. Every
         mutation follows the same shape - nothing is mutated locally before the answer,
         the service's persisted state is what the view shows, and a refusal keeps the
         stored values plus the user's typed draft with the reason in the problem line. */
      async function setMeta(id, changes, label) {
        if (disposed) return;
        problem.textContent = '';
        notice.textContent = '';
        try {
          await ctx.request('/entries', {
            method: 'PATCH',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ id, action: 'set_meta', ...changes }),
          });
          if (disposed) return;
          tagDraft = ''; // the add input is rebuilt empty on the next render
          await load(); // the service's persisted answer is what the view shows
        } catch (error) {
          if (!disposed) {
            problem.textContent = `${label}失败：${error.message}`;
            render(); // rebuild the editor from the unchanged local state: no fake save
          }
        }
      }

      /* issue 09: the capture bar's template select. The options come from the service's
         own 模板/ folder through GET /templates; the default (简要摘要) is always in the
         list first so the control works even when the read fails, and the current
         selection survives a re-render. The select is static DOM with no listener: the
         submit reads its value, exactly like the two text inputs beside it. */
      function renderTemplateSelect() {
        const wanted = templateSelect.value || DEFAULT_TEMPLATE;
        const names = templates.map(item => item.name);
        const items = names.includes(wanted) ? templates : [{ name: wanted }];
        templateSelect.replaceChildren(...items.map(item => option(item.name, item.name)));
        templateSelect.value = wanted;
      }

      async function loadTemplates() {
        let result;
        try {
          result = await ctx.request('/templates');
        } catch (error) {
          // a refused or failed read keeps the default-only dropdown; the reason stays
          // visible while the entries go on rendering (same contract as the categories read)
          if (!disposed) problem.textContent = `模板列表读取失败：${error.message}`;
          return;
        }
        if (disposed) return;
        templates = result.templates || [];
        renderTemplateSelect();
      }

      async function loadCategories() {
        let result;
        try {
          result = await ctx.request('/categories');
        } catch (error) {
          // a refused or failed read keeps whatever categories are already loaded; the
          // reason stays visible while the entries go on rendering
          if (!disposed) problem.textContent = `分类读取失败：${error.message}`;
          return;
        }
        if (disposed) return;
        categories = result.categories || [];
        render();
      }

      async function createCategory(value) {
        if (disposed) return;
        problem.textContent = '';
        notice.textContent = '';
        try {
          const result = await ctx.request('/categories', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ name: value }),
          });
          if (disposed) return;
          categories = result.categories || [];
          createDraft = '';
          notice.textContent = `已创建分类「${String(value).trim()}」`;
          render();
        } catch (error) {
          // the typed name stays in the draft; the panel keeps the input
          if (!disposed) problem.textContent = `分类创建失败：${error.message}`;
        }
      }

      async function renameCategory(from, value) {
        if (disposed) return;
        problem.textContent = '';
        notice.textContent = '';
        try {
          const result = await ctx.request('/categories', {
            method: 'PATCH',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ from, to: value }),
          });
          if (disposed) return;
          categories = result.categories || [];
          // the rename moved the references server-side: the current filter follows the
          // same category under its new name instead of suddenly matching nothing
          if (filters.category === from) filters.category = value;
          renamingCategory = null;
          renamingDraft = null;
          notice.textContent = `已将分类「${from}」改名为「${String(value).trim()}」，相关条目已同步`;
          render();
          await load(); // the entries' rewritten references are what the view shows
        } catch (error) {
          if (!disposed) problem.textContent = `分类改名失败：${error.message}`;
        }
      }

      async function deleteCategory(name) {
        if (disposed) return;
        problem.textContent = '';
        notice.textContent = '';
        try {
          const result = await ctx.request('/categories', {
            method: 'DELETE',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ name }),
          });
          if (disposed) return;
          categories = result.categories || [];
          let message = `已删除分类「${name}」，其下条目已变为未分类`;
          if (filters.category === name) {
            filters.category = ''; // a deleted category filters nothing anymore
            message += '，已回到所有分类';
          }
          notice.textContent = message;
          render();
          await load(); // the entries' cleared references are what the view shows
        } catch (error) {
          if (!disposed) problem.textContent = `分类删除失败：${error.message}`;
        }
      }

      function renderManage() {
        managePanel.hidden = !manageOpen;
        if (!manageOpen) {
          managePanel.replaceChildren();
          return;
        }
        const rows = el('div', 'ark-collect-category-rows');
        for (const name of categories) {
          const row = el('div', 'ark-collect-category-row');
          if (name === renamingCategory) {
            const input = document.createElement('input');
            input.className = 'ark-collect-category-rename-input';
            input.setAttribute('aria-label', '新的分类名');
            input.value = renamingDraft ?? name;
            input.oninput = () => { renamingDraft = input.value; };
            const save = () => renameCategory(name, input.value);
            const saveBtn = btn('ark-collect-btn ark-collect-category-save', '保存');
            saveBtn.onclick = save;
            const cancelBtn = btn('ark-collect-btn ark-collect-category-cancel', '取消');
            cancelBtn.onclick = () => {
              renamingCategory = null;
              renamingDraft = null;
              renderManage();
            };
            input.onkeydown = event => {
              if (event.key === 'Enter') {
                event.preventDefault();
                save();
              }
            };
            row.append(input, saveBtn, cancelBtn);
          } else {
            row.append(el('span', 'ark-collect-category-name', name));
            const renameBtn = btn('ark-collect-btn ark-collect-category-rename', '改名');
            renameBtn.onclick = () => {
              renamingCategory = name;
              renamingDraft = null;
              renderManage();
            };
            const deleteBtn = btn('ark-collect-btn ark-collect-category-delete', '删除');
            deleteBtn.onclick = () => deleteCategory(name);
            row.append(renameBtn, deleteBtn);
          }
          rows.append(row);
        }
        const createRow = el('div', 'ark-collect-new-category');
        const createInput = document.createElement('input');
        createInput.className = 'ark-collect-category-new-input';
        createInput.placeholder = '新分类名称';
        createInput.setAttribute('aria-label', '新分类名称');
        createInput.value = createDraft;
        createInput.oninput = () => { createDraft = createInput.value; };
        const submitCreate = () => createCategory(createInput.value);
        const createBtn = btn('ark-collect-btn ark-collect-btn-primary ark-collect-category-create', '新建分类');
        createBtn.onclick = submitCreate;
        createInput.onkeydown = event => {
          if (event.key === 'Enter') {
            event.preventDefault();
            submitCreate();
          }
        };
        createRow.append(createInput, createBtn);
        managePanel.replaceChildren(rows, createRow,
          el('p', 'ark-collect-hint', '分类与标签只作用于采集条目；删除分类后，其下条目变为未分类。'));
      }

      /* issue 08: the pressed state of the two mode buttons mirrors the current
         renderer; the group is static DOM, only the attributes sync */
      function renderModeToggle() {
        listModeBtn.setAttribute('aria-pressed', String(viewMode === 'list'));
        cardsModeBtn.setAttribute('aria-pressed', String(viewMode === 'cards'));
        listModeBtn.classList.toggle('ark-collect-btn-mode-active', viewMode === 'list');
        cardsModeBtn.classList.toggle('ark-collect-btn-mode-active', viewMode === 'cards');
      }

      /* the layer flag lives as a class on the view root; the narrow layout's container
         query turns it into the visible detail layer, the wide layout ignores it */
      function syncDetailLayer() {
        container.classList.toggle('ark-collect-detail-open', detailOpen);
      }

      function render() {
        // the vocabulary-driven sidebar and the tabs rebuild/sync on every render so
        // counts, chips and highlights always reflect the loaded state
        updateSidebar();
        updateTabs();
        renderModeToggle();
        syncDetailLayer();
        const visible = visibleEntries();
        if (!loaded) return refocusSidebar(); // still loading (or a failed first read): keep the placeholder / error state
        // selection semantics: keep the selected entry while it stays visible, otherwise
        // move to the first visible one, or none when the visible set is empty
        if (!visible.some(entry => entry.id === selectedId)) {
          selectedId = visible.length ? visible[0].id : null;
          if (!selectedId) detailOpen = false; // nothing left to show: the layer closes with it
        }
        renderList(visible);
        renderDetail(visible);
        updatePageHead(visible);
        refocusSidebar();
      }

      /* ---- transcription status polling: the wait must show what it is waiting on ----
         One timer for the whole view asks the read-only status endpoint for every loaded
         pending entry with a recorded job; each answer updates `jobStates` and one
         render. A failed poll (network, a 400) keeps the last shown state and raises no
         error row - this is enhancement data over the service's static wait message,
         never load-bearing. `load()` re-estimates the timer after every successful read,
         so it starts and stops with the entries actually loaded. */

      const POLL_MS = 20000; // a transcription runs for minutes; seconds of lag are fine

      function waitingEntries() {
        return entries.filter(entry => entry.status === 'pending' && entry.transcribe_job);
      }

      /* issue 09: the automatic resume of a finished transcription. The poll seeing
         state done fires exactly one PATCH retry per job id (`autoResumed`) through the
         manual path's own request - the processing gate, the terminal answer and the
         error display are all the manual retry's, so a failed summary lands on the
         entry with its reason and the retry button stays; a refused or broken request
         says so in the problem line like a manual one. A transcription restarted by a
         lost job gets a new job id and its own legal resume later; the same job id is
         never resumed twice by this mount (no done -> retry -> done loop - the retry's
         summarize stage cannot re-enter the transcription wait). */
      function resumeEntry(id, job) {
        const finish = () => {
          if (disposed) return;
          const current = jobStates.get(id);
          if (current && current.job === job && current.resuming) {
            jobStates.set(id, { ...current, resuming: false });
            render();
          }
        };
        void retryEntry(id).finally(finish);
      }

      async function pollTranscribe() {
        if (disposed || polling) return; // one poll round at a time, never overlapping
        const waiting = waitingEntries();
        if (!waiting.length) return;
        polling = true;
        let changed = false;
        try {
          for (const entry of waiting) {
            let result;
            try {
              result = await ctx.request(`/transcribe-status?id=${encodeURIComponent(entry.id)}`);
            } catch (error) {
              continue; // a failed poll keeps the last state; no error row, no noise
            }
            if (disposed) return;
            const job = result && result.job;
            if (!job || typeof job.state !== 'string') continue; // job:null: nothing new
            const previous = jobStates.get(entry.id);
            const next = {
              job: entry.transcribe_job,
              state: job.state,
              stage: job.progress && typeof job.progress.stage === 'string'
                ? job.progress.stage : null,
              fraction: job.progress && typeof job.progress.fraction === 'number'
                ? job.progress.fraction : null,
              failure: typeof job.failure === 'string' && job.failure ? job.failure : null,
              // the in-flight automatic resume rides across poll rounds (a refused or
              // still-claimed PATCH leaves the entry pending until its answer lands)
              resuming: Boolean(previous && previous.resuming && previous.job === next.job),
              at: Date.now(),
            };
            if (next.state === 'done' && !next.resuming && !autoResumed.has(next.job)
              && !retryingId) { // a manual retry in flight is the resume; never two pipelines
              autoResumed.add(next.job);
              next.resuming = true;
              jobStates.set(entry.id, next);
              changed = true;
              resumeEntry(entry.id, next.job); // the PATCH and its load run on their own
              continue;
            }
            if (previous && previous.job === next.job && previous.state === next.state
              && previous.stage === next.stage && previous.fraction === next.fraction
              && previous.failure === next.failure && previous.resuming === next.resuming) {
              continue; // unchanged: no re-render
            }
            jobStates.set(entry.id, next);
            changed = true;
          }
        } finally {
          polling = false;
        }
        if (changed && !disposed) render();
      }

      function syncPolling() {
        const needed = !disposed && waitingEntries().length > 0;
        if (needed && pollTimer === null) {
          pollTimer = setInterval(() => { void pollTranscribe(); }, POLL_MS);
          void pollTranscribe(); // the first answer lands without waiting a full period
        } else if (!needed && pollTimer !== null) {
          clearInterval(pollTimer);
          pollTimer = null;
        }
      }

      async function load() {
        let result;
        try {
          result = await ctx.request('/entries');
        } catch (error) {
          // a failed reload keeps whatever is already on screen; a first read that never
          // answered swaps the loading placeholder for an explicit error state instead of
          // leaving the list stuck on 正在读取采集列表… - the reason stays in the problem line
          if (!disposed) {
            problem.textContent = `采集列表读取失败：${error.message}`;
            if (!loaded) list.replaceChildren(el('p', 'ark-collect-empty', '采集列表读取失败'));
          }
          return;
        }
        if (disposed) return;
        problem.textContent = '';
        entries = result.entries || [];
        loaded = true;
        problemsBox.replaceChildren(...(result.problems || []).map(issue => el('p', null, `${issue.path}：${issue.error}`)));
        render();
        syncPolling(); // the wait timer follows the loaded entries, not the mount moment
      }

      async function submit() {
        if (disposed || submitBtn.disabled) return;
        problem.textContent = '';
        notice.textContent = '';
        // one POST runs the whole pipeline (fetch, summarize, note write), so the button
        // says so instead of looking idle
        submitBtn.disabled = true;
        submitBtn.textContent = '采集中…';
        try {
          // every key always rides: null means "no title", like the tasks form; the
          // template name rides too (issue 09), defaulting to 简要摘要
          const result = await ctx.request('/entries', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
              url: urlInput.value,
              title: titleInput.value || null,
              template: templateSelect.value || DEFAULT_TEMPLATE,
            }),
          });
          if (disposed) return;
          urlInput.value = '';
          titleInput.value = '';
          if (result.created === false) {
            // located, not created: state exactly what exists and that no summary is there yet
            const located = result.entry || {};
            const status = STATUS_LABELS[located.status] || located.status || '';
            const lifecycle = lifecycleOf(located);
            let message = `已存在相同来源的采集条目，已定位到原记录（${status}）` +
              (located.status === 'pending' ? '，尚未生成摘要' : '');
            if (loaded && located.id) {
              // the spec's promise: a record outside the main list is shown in its own
              // lifecycle view - switch there and select it; restoring stays an explicit
              // action and is never triggered by a resubmission
              let switched = false;
              if (lifecycle !== lifecycleView) {
                lifecycleView = lifecycle;
                switched = true;
              }
              if (!visibleEntries().some(entry => entry.id === located.id)) {
                // still hidden inside its view: clear exactly the obstructing filters,
                // as before, so the record is visible again (the category/tag filters
                // are part of that, and the sidebar re-derives on the next render)
                filters.query = '';
                filters.source = 'all';
                filters.status = 'all';
                filters.category = '';
                filters.tag = '';
                searchInput.value = '';
                message += switched ? `，已切换到${LIFECYCLE_LABELS[lifecycle]}视图并清除搜索与筛选条件`
                  : '，已清除搜索与筛选条件';
              } else if (switched) {
                message += `，已切换到${LIFECYCLE_LABELS[lifecycle]}视图`;
              }
              if (switched && lifecycle !== 'active') message += '（未恢复）';
              selectedId = located.id;
            }
            notice.textContent = message;
          } else if (result.entry && result.entry.id) {
            selectedId = result.entry.id; // a fresh record is what the user came to see
          }
          await load();
        } catch (error) {
          if (!disposed) problem.textContent = `提交失败：${error.message}`; // the entered values stay
        } finally {
          if (!disposed) {
            submitBtn.disabled = false;
            submitBtn.textContent = '开始采集';
          }
        }
      }

      /* one sidebar choice = one lifecycle+status view: the main list is every active
         entry, the four status views are active with that status, and 已归档/已丢弃 are
         the whole lifecycle at status 全部 (the tabs subdivide status inside them) */
      function setView(id) {
        if (id === 'archived' || id === 'discarded') {
          lifecycleView = id;
          filters.status = 'all';
        } else {
          lifecycleView = 'active';
          filters.status = id;
        }
        render();
      }

      for (const [id, item] of Object.entries(viewButtons)) {
        item.onclick = () => setView(id);
      }
      allCatBtn.onclick = () => {
        filters.category = '';
        render();
      };
      for (const [value, chip] of Object.entries(sourceButtons)) {
        // the prototype's toggle: an active source chip clicked again returns to 全部来源
        chip.onclick = () => {
          filters.source = filters.source === value ? 'all' : value;
          render();
        };
      }
      for (const [value, tab] of Object.entries(statusTabButtons)) {
        // the tab row is the status dimension inside the current lifecycle: it writes
        // the same filter the sidebar's status views write, and both highlights mirror it
        tab.onclick = () => {
          filters.status = value;
          render();
        };
      }
      for (const [id, tab] of Object.entries(lifecycleTabButtons)) {
        tab.onclick = () => setView(id);
      }

      submitBtn.onclick = submit;
      // issue 08: Escape closes the detail layer with the same focus return as the
      // close button; document-level like the tasks view's own keys, removed on dispose
      const onKeydown = event => {
        if (event.key === 'Escape' && detailOpen) closeDetail();
      };
      document.addEventListener('keydown', onKeydown);
      capture.onkeydown = event => {
        if (event.key === 'Enter' && event.target && event.target.tagName === 'INPUT') {
          event.preventDefault();
          submit();
        }
      };
      searchInput.oninput = () => {
        filters.query = searchInput.value;
        render();
      };
      sortSelect.onchange = () => {
        filters.sort = sortSelect.value;
        render();
      };
      /* issue 08: a mode switch re-renders with the same state, then brings the
         selected entry back into view so a density change does not lose the reader's
         place (jsdom has no scrollIntoView and no layout - the scroll half is
         verified on the real host, the state half by the tests) */
      const setViewMode = mode => {
        if (viewMode === mode) return;
        viewMode = mode;
        render();
        if (!selectedId) return;
        const node = list.querySelector(`[data-entry-id="${attrSel(selectedId)}"]`);
        if (node && typeof node.scrollIntoView === 'function') node.scrollIntoView({ block: 'nearest' });
      };
      listModeBtn.onclick = () => setViewMode('list');
      cardsModeBtn.onclick = () => setViewMode('cards');
      manageBtn.onclick = () => {
        manageOpen = !manageOpen;
        render();
      };

      // the vocabulary and the library load together; a failed templates or categories
      // read never blocks the entries from rendering (its reason shows in the problem line)
      void (async () => {
        renderTemplateSelect(); // the default option exists before any answer lands
        await loadTemplates();
        await loadCategories();
        await load();
      })();
      return () => {
        disposed = true;
        if (pollTimer !== null) { // the wait timer never outlives the view
          clearInterval(pollTimer);
          pollTimer = null;
        }
        // the layer flag is a class on the shell-owned container: the disposer reclaims it
        container.classList.remove('ark-collect-detail-open');
        submitBtn.onclick = null;
        capture.onkeydown = null;
        searchInput.oninput = null;
        sortSelect.onchange = null;
        listModeBtn.onclick = null;
        cardsModeBtn.onclick = null;
        manageBtn.onclick = null;
        for (const item of Object.values(viewButtons)) item.onclick = null;
        for (const tab of Object.values(statusTabButtons)) tab.onclick = null;
        for (const tab of Object.values(lifecycleTabButtons)) tab.onclick = null;
        for (const chip of Object.values(sourceButtons)) chip.onclick = null;
        allCatBtn.onclick = null;
        catHost.replaceChildren();
        tagHost.replaceChildren();
        document.removeEventListener('keydown', onKeydown);
      };
    },
  });
}
