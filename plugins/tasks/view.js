// Standalone ES module served only while this trusted Ark plugin is enabled.
// Visual contract: ui-prototypes/v4-hybrid-wide.html, with every value taken from
// the Ark shell tokens (--ark-*) so the board follows the user's Obsidian theme.

const VIEW_CSS = `
.ark-tasks-view{display:flex;flex-direction:column;gap:var(--ark-space-4);color:var(--ark-text);font-size:var(--ark-text-base)}
.ark-tasks-view :focus-visible{outline:2px solid var(--ark-accent)}

/* toolbar: stat chips + filter row (state A) + actions; wraps like the v7 header */
.ark-tasks-toolbar{display:flex;align-items:center;gap:var(--ark-space-2);flex-wrap:wrap}
.ark-tasks-title{font-size:var(--ark-text-md);font-weight:600;margin:0}
.ark-tasks-chips{display:flex;align-items:center;gap:var(--ark-space-1);flex-wrap:wrap}
.ark-tasks-chip{display:inline-flex;align-items:center;gap:var(--ark-space-1);border:1px solid var(--ark-border);border-radius:var(--ark-radius-pill);padding:var(--ark-space-1) var(--ark-space-3);font-size:var(--ark-text-sm);color:var(--ark-text-muted)}
.ark-tasks-chip b{font-weight:700;color:var(--ark-text)}
.ark-tasks-chip-over{color:var(--ark-danger);border-color:color-mix(in srgb,var(--ark-danger) 45%,transparent)}
.ark-tasks-chip-over b{color:var(--ark-danger)}
.ark-tasks-chip-today{color:var(--ark-warn);border-color:color-mix(in srgb,var(--ark-warn) 45%,transparent)}
.ark-tasks-chip-today b{color:var(--ark-warn)}
.ark-tasks-spacer{flex:1}
.ark-tasks-btn{border:1px solid var(--ark-border);background:var(--ark-bg-sunken);color:var(--ark-text);border-radius:var(--ark-radius);padding:var(--ark-space-1) var(--ark-space-3);font-size:var(--ark-text-base);font-family:var(--ark-font);cursor:pointer;transition:all var(--ark-motion)}
.ark-tasks-btn:hover{border-color:var(--ark-text-faint)}
.ark-tasks-btn-primary{background:var(--ark-accent);border-color:var(--ark-accent);color:var(--ark-accent-text);font-weight:600}
.ark-tasks-btn-primary:hover{background:color-mix(in srgb,var(--ark-accent) 85%,var(--ark-text))}
.ark-tasks-btn-ghost{background:transparent}

/* filter rows: the board's and the workbench's independent tag chips + keyword search
   (v7 contract: rounded search input, pill chips with the accent "on" state) */
.ark-tasks-search-input{width:200px;background:var(--ark-bg-sunken);border:1px solid var(--ark-border);color:var(--ark-text);border-radius:var(--ark-radius-pill);padding:var(--ark-space-1) var(--ark-space-3);font:inherit;font-size:var(--ark-text-sm)}
.ark-tasks-search-input:focus{outline:none;border-color:var(--ark-accent);box-shadow:0 0 0 2px color-mix(in srgb,var(--ark-accent) 22%,transparent)}
.ark-tasks-fchip{border:1px solid var(--ark-border);background:transparent;color:var(--ark-text-muted);border-radius:var(--ark-radius-pill);padding:var(--ark-space-1) var(--ark-space-3);font-size:var(--ark-text-sm);cursor:pointer;font-family:var(--ark-font);transition:all var(--ark-motion)}
.ark-tasks-fchip:hover{color:var(--ark-text);border-color:var(--ark-text-faint)}
.ark-tasks-fchip-on{background:color-mix(in srgb,var(--ark-accent) 16%,transparent);border-color:var(--ark-accent);color:var(--ark-accent);font-weight:600}

/* focus bar: what needs attention now */
.ark-tasks-focus{border:1px solid var(--ark-border);border-left:3px solid var(--ark-warn);border-radius:var(--ark-radius);background:var(--ark-bg-sunken);padding:var(--ark-space-2) var(--ark-space-3)}
.ark-tasks-focus.critical{border-left-color:var(--ark-danger)}
.ark-tasks-focus-head{display:flex;align-items:center;gap:var(--ark-space-2);color:var(--ark-text-muted);font-size:var(--ark-text-xs);cursor:pointer;user-select:none}
.ark-tasks-focus-head b{color:var(--ark-text)}
.ark-tasks-caret{transition:transform var(--ark-motion)}
.ark-tasks-focus.closed .ark-tasks-caret{transform:rotate(-90deg)}
.ark-tasks-focus.closed .ark-tasks-focus-items{display:none}
.ark-tasks-focus-items{display:flex;flex-direction:column;margin-top:var(--ark-space-1)}
.ark-tasks-focus-item{display:flex;align-items:center;gap:var(--ark-space-3);padding:var(--ark-space-1) 0}
.ark-tasks-focus-item .dot{width:7px;height:7px;border-radius:50%;flex:none}
.ark-tasks-focus-item.over .dot{background:var(--ark-danger)}
.ark-tasks-focus-item.today .dot{background:var(--ark-warn)}
.ark-tasks-focus-main{flex:1;min-width:0}
.ark-tasks-focus-main b{font-weight:600}
.ark-tasks-focus-sub{color:var(--ark-text-faint);font-size:var(--ark-text-xs);font-family:var(--ark-font-mono);margin-left:var(--ark-space-2)}
.ark-tasks-when{font-size:var(--ark-text-sm);white-space:nowrap}
.ark-tasks-focus-item.over .ark-tasks-when{color:var(--ark-danger);font-weight:600}
.ark-tasks-focus-item.today .ark-tasks-when{color:var(--ark-warn)}
.ark-tasks-check{width:18px;height:18px;border-radius:50%;border:1.5px solid var(--ark-text-faint);cursor:pointer;flex:none;display:grid;place-items:center;background:transparent;color:transparent;font-size:var(--ark-text-xs);transition:all var(--ark-motion);padding:0}
.ark-tasks-check:hover{border-color:var(--ark-ok);color:var(--ark-ok)}

/* collapsed create form */
.ark-tasks-create{border:1px solid var(--ark-border);border-radius:var(--ark-radius-lg);background:var(--ark-bg-sunken);padding:var(--ark-space-4)}
.ark-tasks-create-row{display:grid;grid-template-columns:1fr 280px 280px;gap:var(--ark-space-2);margin-bottom:var(--ark-space-2)}
.ark-tasks-create input,.ark-tasks-create textarea{width:100%;background:var(--ark-bg);color:var(--ark-text);border:1px solid var(--ark-border);border-radius:var(--ark-radius);padding:var(--ark-space-2);font:inherit;transition:border-color var(--ark-motion)}
.ark-tasks-create textarea{grid-column:1/-1;resize:vertical;min-height:56px}
.ark-task-tags{grid-column:1/-1} /* tags input spans the form row in both the create form and the editor */
.ark-tasks-create input:focus,.ark-tasks-create textarea:focus{outline:none;border-color:var(--ark-accent);box-shadow:0 0 0 2px color-mix(in srgb,var(--ark-accent) 25%,transparent)}
.ark-tasks-create-actions{display:flex;justify-content:flex-end;gap:var(--ark-space-2)}

/* board */
/* minmax(220px,1fr) is a layout breakpoint (responsive column floor), not a theme
   token: the token discipline covers colors, font sizes, spacing and radii, so this
   grid measure is deliberately exempt. */
.ark-tasks-board{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:var(--ark-space-3);align-items:start}
.ark-tasks-col{background:var(--ark-bg-sunken);border:1px solid var(--ark-border-soft);border-radius:var(--ark-radius-lg);padding:var(--ark-space-3);min-height:280px;display:flex;flex-direction:column;gap:var(--ark-space-2);transition:border-color var(--ark-motion)}
.ark-tasks-col.drag-over{border-color:var(--ark-accent);border-style:dashed}
.ark-tasks-col-head{display:flex;align-items:center;gap:var(--ark-space-2);padding:0 var(--ark-space-1) var(--ark-space-2);border-bottom:1px solid var(--ark-border-soft);margin-bottom:var(--ark-space-1)}
.ark-tasks-col-head .dot{width:8px;height:8px;border-radius:50%;background:var(--ark-text-faint)}
.ark-tasks-col[data-state=doing] .dot{background:var(--ark-accent);box-shadow:0 0 6px color-mix(in srgb,var(--ark-accent) 60%,transparent)}
.ark-tasks-col[data-state=done] .dot{background:var(--ark-ok)}
.ark-tasks-col-name{font-weight:600;font-size:var(--ark-text-md)}
.ark-tasks-col-count{background:var(--ark-bg);border:1px solid var(--ark-border);border-radius:var(--ark-radius-pill);font-size:var(--ark-text-xs);color:var(--ark-text-muted);padding:0 var(--ark-space-2);line-height:var(--ark-leading)}

/* cards */
.ark-task-card{background:var(--ark-bg);border:1px solid var(--ark-border);border-radius:var(--ark-radius);padding:var(--ark-space-3);transition:all var(--ark-motion)}
.ark-task-card:hover{border-color:var(--ark-text-faint);transform:translateY(-1px)}
.ark-task-card.dragging{opacity:.45;cursor:grab}
.ark-task-card.editing{cursor:default;border-color:var(--ark-accent);box-shadow:0 0 0 2px color-mix(in srgb,var(--ark-accent) 20%,transparent)}
.ark-tasks-card-title{display:block;width:100%;text-align:left;background:none;border:none;padding:0 var(--ark-space-2);color:var(--ark-text);font:inherit;font-weight:600;line-height:var(--ark-leading);cursor:pointer}
.ark-tasks-card-title:hover{color:var(--ark-accent);text-decoration:underline}
.ark-task-card[data-state=done] .ark-tasks-card-title{color:var(--ark-text-faint);text-decoration:line-through}
.ark-tasks-card-meta{display:flex;flex-wrap:wrap;gap:var(--ark-space-1);margin-top:var(--ark-space-2)}
.ark-tasks-tag{font-size:var(--ark-text-xs);border-radius:var(--ark-radius-pill);padding:0 var(--ark-space-2);border:1px solid var(--ark-border);color:var(--ark-text-muted);display:inline-flex;align-items:center;gap:var(--ark-space-1)}
.ark-tasks-tag-over{color:var(--ark-danger);border-color:color-mix(in srgb,var(--ark-danger) 45%,transparent);background:color-mix(in srgb,var(--ark-danger) 12%,transparent);cursor:help}
.ark-tasks-tag-today{color:var(--ark-warn);border-color:color-mix(in srgb,var(--ark-warn) 45%,transparent);background:color-mix(in srgb,var(--ark-warn) 12%,transparent);cursor:help}
.ark-task-parent-label{color:var(--ark-accent);border-color:color-mix(in srgb,var(--ark-accent) 45%,transparent)}
.ark-tasks-tag-id{font-family:var(--ark-font-mono);color:var(--ark-text-faint);border-style:dashed;margin-left:auto;cursor:help}
.ark-tasks-tag-nodue{color:var(--ark-text-faint)}
.ark-tasks-card-desc{color:var(--ark-text-muted);font-size:var(--ark-text-sm);margin-top:var(--ark-space-2);display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}

/* inline card editor */
.ark-task-editor{display:none;grid-template-columns:1fr 200px;gap:var(--ark-space-2);margin-top:var(--ark-space-2)}
.ark-task-card.editing .ark-task-editor{display:grid}
.ark-task-editor input,.ark-task-editor select,.ark-task-editor textarea{width:100%;background:var(--ark-bg-sunken);color:var(--ark-text);border:1px solid var(--ark-border);border-radius:var(--ark-radius-sm);padding:var(--ark-space-1) var(--ark-space-2);font:inherit;font-size:var(--ark-text-sm)}
.ark-task-editor .ark-task-start{grid-column:2} /* the optional start stacks under the due input */
.ark-task-editor textarea{grid-column:1/-1;resize:vertical;min-height:44px}
.ark-task-editor select{grid-column:1/-1}
.ark-task-editor .actions{grid-column:1/-1;display:flex;justify-content:flex-end;gap:var(--ark-space-1)}
.ark-task-editor .ark-tasks-btn{padding:var(--ark-space-1) var(--ark-space-3);font-size:var(--ark-text-sm)}

/* done column convergence: the passive pointer to the workbench's month/year views */
.ark-tasks-more-done{margin:0;color:var(--ark-text-faint);font-size:var(--ark-text-xs);padding:var(--ark-space-1);text-align:left}

/* workbench (layout A): the collapsible week/month/year bench under the board.
   The 4-column stat grid is a layout measure, not a theme token, like the board
   breakpoint above. */
.ark-tasks-workbench{border:1px solid var(--ark-border-soft);border-radius:var(--ark-radius-lg);background:var(--ark-bg-sunken);padding:var(--ark-space-3)}
.ark-tasks-wb-head{display:flex;align-items:center;gap:var(--ark-space-2);cursor:pointer;user-select:none}
.ark-tasks-wb-head .ark-tasks-caret{color:var(--ark-text-muted)}
.ark-tasks-workbench.ark-tasks-wb-closed .ark-tasks-caret{transform:rotate(-90deg)}
.ark-tasks-wb-title{font-weight:700}
.ark-tasks-wb-tabs{display:flex;gap:var(--ark-space-1);background:var(--ark-bg);border:1px solid var(--ark-border-soft);border-radius:var(--ark-radius-pill);padding:var(--ark-space-1)}
.ark-tasks-wtab{border:none;background:transparent;color:var(--ark-text-muted);border-radius:var(--ark-radius-pill);padding:0 var(--ark-space-3);font-size:var(--ark-text-sm);cursor:pointer;font-family:var(--ark-font);transition:all var(--ark-motion)}
.ark-tasks-wtab.on{background:var(--ark-accent);color:var(--ark-accent-text);font-weight:600}
.ark-tasks-wb-hint{color:var(--ark-text-faint);font-size:var(--ark-text-xs);margin-left:auto}
.ark-tasks-wb-body{margin-top:var(--ark-space-3);display:flex;flex-direction:column;gap:var(--ark-space-3)}
.ark-tasks-wb-stats{display:grid;grid-template-columns:repeat(4,1fr);gap:var(--ark-space-2)}
.ark-tasks-wb-stat{background:var(--ark-bg);border:1px solid var(--ark-border-soft);border-radius:var(--ark-radius);padding:var(--ark-space-2) var(--ark-space-3)}
.ark-tasks-wb-stat .num{font-size:var(--ark-text-md);font-weight:700}
.ark-tasks-wb-stat .lbl{color:var(--ark-text-muted);font-size:var(--ark-text-xs)}
.ark-tasks-wb-stat-over .num{color:var(--ark-danger)}
.ark-tasks-wb-stat-done .num{color:var(--ark-ok)}
.ark-tasks-wb-stat-rate .num{color:var(--ark-accent)}

/* week overlay: one continuous bar per task across the day columns (v6 layout
   contract); heights and the 3px column gutter are layout measures like the
   calendar's fixed width above. */
.ark-tasks-weekwrap{border:1px solid var(--ark-border-soft);border-radius:var(--ark-radius-lg);overflow:hidden;background:var(--ark-bg)}
.ark-tasks-wk-head{display:grid;grid-template-columns:repeat(7,1fr);gap:var(--ark-space-1);padding:var(--ark-space-2);border-bottom:1px solid var(--ark-border-soft)}
.ark-tasks-wk-head > div{color:var(--ark-text-muted);font-size:var(--ark-text-xs);text-align:center}
.ark-tasks-wk-head > .ark-tasks-wk-today{color:var(--ark-accent);font-weight:700}
.ark-tasks-wk-body{position:relative;margin:var(--ark-space-1)}
.ark-tasks-wk-cols{position:absolute;inset:0;display:grid;grid-template-columns:repeat(7,1fr);gap:var(--ark-space-1)}
.ark-tasks-wk-cols > div{background:var(--ark-bg-sunken);border:1px solid var(--ark-border-soft);border-radius:var(--ark-radius-sm)}
.ark-tasks-wk-cols > .ark-tasks-wk-today{border-color:var(--ark-accent)}
.ark-tasks-wk-bars{position:absolute;inset:0}
.ark-tasks-wbar{position:absolute;height:26px;border-radius:var(--ark-radius-sm);font-size:var(--ark-text-xs);display:flex;align-items:center;gap:var(--ark-space-1);padding:0 var(--ark-space-2);white-space:nowrap;overflow:hidden;text-overflow:ellipsis;cursor:pointer;border:1px solid transparent;font-family:var(--ark-font)}
.ark-tasks-wbar .ark-tasks-wbar-rel{margin-left:auto;white-space:nowrap}
.ark-tasks-wbar-doing{background:color-mix(in srgb,var(--ark-accent) 16%,var(--ark-bg));border-color:color-mix(in srgb,var(--ark-accent) 45%,transparent)}
.ark-tasks-wbar-today{background:color-mix(in srgb,var(--ark-warn) 16%,var(--ark-bg));border-color:var(--ark-warn)}
.ark-tasks-wbar-today .ark-tasks-wbar-rel{color:var(--ark-warn)}
.ark-tasks-wbar-over{background:color-mix(in srgb,var(--ark-danger) 14%,var(--ark-bg));border-color:var(--ark-danger);color:var(--ark-danger)}
.ark-tasks-wbar-done{background:color-mix(in srgb,var(--ark-ok) 14%,var(--ark-bg));border-color:color-mix(in srgb,var(--ark-ok) 40%,transparent);color:var(--ark-text-muted)}
.ark-tasks-wbar-future{background:var(--ark-bg-raised);border-color:var(--ark-border);color:var(--ark-text-muted)}
.ark-tasks-legend{color:var(--ark-text-faint);font-size:var(--ark-text-xs);margin:var(--ark-space-2) 0 0}

/* month overlay: the same engine laid out per Monday week row; the bars start
   below the day-number strip with enough space to keep the date legible */
.ark-tasks-cal-top{display:flex;align-items:center;gap:var(--ark-space-2);margin-bottom:var(--ark-space-2)}
.ark-tasks-mtitle{font-weight:700}
.ark-tasks-mgrid{display:flex;flex-direction:column;gap:var(--ark-space-1)}
.ark-tasks-mhead{display:grid;grid-template-columns:repeat(7,1fr);gap:var(--ark-space-1)}
.ark-tasks-mwd{color:var(--ark-text-faint);font-size:var(--ark-text-xs);text-align:center}
.ark-tasks-mrow{position:relative;border-radius:var(--ark-radius-sm)}
.ark-tasks-mcells{position:absolute;inset:0;display:grid;grid-template-columns:repeat(7,1fr);gap:var(--ark-space-1)}
.ark-tasks-mcell{background:var(--ark-bg);border:1px solid var(--ark-border-soft);border-radius:var(--ark-radius-sm);padding:var(--ark-space-1);overflow:hidden}
.ark-tasks-mdim{opacity:.4}
.ark-tasks-mtoday{border-color:var(--ark-accent)}
.ark-tasks-mday{color:var(--ark-text-muted);font-size:var(--ark-text-xs);display:flex;justify-content:space-between;gap:var(--ark-space-1)}
.ark-tasks-mdone-count{color:var(--ark-ok)}
.ark-tasks-mbars{position:absolute;inset:0}

/* year heat cards: completion counts by month, depth by count (lv0–lv3) */
.ark-tasks-ytitle{font-weight:700;margin-bottom:var(--ark-space-2)}
.ark-tasks-ygrid{display:grid;grid-template-columns:repeat(6,1fr);gap:var(--ark-space-2)}
.ark-tasks-ycell{border:1px solid var(--ark-border-soft);border-radius:var(--ark-radius);padding:var(--ark-space-2) var(--ark-space-3);background:var(--ark-bg);cursor:pointer;transition:border-color var(--ark-motion)}
.ark-tasks-ycell:hover{border-color:var(--ark-accent)}
.ark-tasks-ym{display:flex;justify-content:space-between;align-items:center;font-weight:600;font-size:var(--ark-text-sm)}
.ark-tasks-ycnt{font-size:var(--ark-text-md);font-weight:700;color:var(--ark-ok)}
.ark-tasks-yodot{color:var(--ark-danger);font-size:var(--ark-text-xs)}
.ark-tasks-ylv0{background:var(--ark-bg-sunken)}
.ark-tasks-ylv0 .ark-tasks-ycnt{color:var(--ark-text-faint)}
.ark-tasks-ylv1{background:color-mix(in srgb,var(--ark-ok) 12%,var(--ark-bg))}
.ark-tasks-ylv2{background:color-mix(in srgb,var(--ark-ok) 26%,var(--ark-bg))}
.ark-tasks-ylv3{background:color-mix(in srgb,var(--ark-ok) 42%,var(--ark-bg))}

/* manual review generation bar (under the workbench head, above the filter row)
   + the workbench's own review filter row (state B) + the shared toast */
.ark-tasks-genbar{display:flex;gap:var(--ark-space-2);align-items:center;flex-wrap:wrap}
.ark-tasks-genbar-lbl{color:var(--ark-text-muted);font-size:var(--ark-text-sm)}
.ark-tasks-wb-filter{display:flex;align-items:center;gap:var(--ark-space-2);flex-wrap:wrap;background:var(--ark-bg-raised);border:1px solid var(--ark-border-soft);border-radius:var(--ark-radius);padding:var(--ark-space-2) var(--ark-space-3)}
.ark-tasks-wb-filter-lbl{color:var(--ark-text-faint);font-size:var(--ark-text-xs)}
.ark-tasks-wb-filter-note{color:var(--ark-accent);font-size:var(--ark-text-xs)}
.ark-tasks-wb-msg{margin:0;color:var(--ark-danger);font-size:var(--ark-text-sm);flex-basis:100%}
.ark-tasks-wb-msg:empty{display:none}
.ark-tasks-toast{position:fixed;right:var(--ark-space-4);bottom:var(--ark-space-4);background:var(--ark-bg-raised);border:1px solid var(--ark-ok);color:var(--ark-text);border-radius:var(--ark-radius);padding:var(--ark-space-3) var(--ark-space-4);font-size:var(--ark-text-sm);z-index:60;max-width:440px}
.ark-tasks-toast[hidden]{display:none}

/* year insight (v7 contract): section headings, flow rows and the done lists below
   the heat grid; the 90px/48px frow measures are the prototype's layout columns */
.ark-tasks-h2{font-size:var(--ark-text-md);margin:0;color:var(--ark-text-muted);display:flex;align-items:center;gap:var(--ark-space-2);font-weight:600}
.ark-tasks-h2-pill{font-size:var(--ark-text-xs);border-radius:var(--ark-radius-pill);padding:0 var(--ark-space-2);border:1px solid var(--ark-border);font-weight:400;color:var(--ark-text-muted)}
.ark-tasks-flow{display:flex;flex-direction:column;gap:var(--ark-space-2)}
.ark-tasks-frow{display:grid;grid-template-columns:90px 1fr 48px;align-items:center;gap:var(--ark-space-3)}
.ark-tasks-flow-name{border:none;background:transparent;color:var(--ark-text-muted);font-size:var(--ark-text-sm);text-align:right;cursor:pointer;padding:0;font-family:var(--ark-font)}
.ark-tasks-flow-name:hover{color:var(--ark-accent);text-decoration:underline}
.ark-tasks-flow-track{height:14px;background:var(--ark-bg);border-radius:var(--ark-radius-pill);overflow:hidden}
.ark-tasks-flow-fill{display:block;height:100%;background:var(--ark-accent);border-radius:var(--ark-radius-pill);min-width:24px;box-sizing:border-box;color:var(--ark-accent-text);font-size:var(--ark-text-xs);text-align:right;line-height:14px;padding-right:var(--ark-space-1)}
.ark-tasks-flow-n{color:var(--ark-text-muted);font-size:var(--ark-text-sm);text-align:right}
.ark-tasks-flow-empty{color:var(--ark-text-faint);font-size:var(--ark-text-xs)}
.ark-tasks-flow-note{color:var(--ark-text-faint);font-size:var(--ark-text-xs);font-weight:400} /* the muted scope note inside the 精力流向 heading */
.ark-tasks-dlist{display:flex;flex-direction:column;background:var(--ark-bg);border:1px solid var(--ark-border-soft);border-radius:var(--ark-radius-lg)}
.ark-tasks-ditem{display:flex;align-items:center;gap:var(--ark-space-3);padding:var(--ark-space-2) var(--ark-space-3);border-bottom:1px solid var(--ark-border-soft)}
.ark-tasks-ditem:last-child{border-bottom:none}
.ark-tasks-ditem-main{flex:1;min-width:0}
.ark-tasks-ditem-main b{font-weight:600}
.ark-tasks-ditem-tags{display:flex;gap:var(--ark-space-1);flex-wrap:wrap;margin-top:var(--ark-space-1)}
.ark-tasks-ditem-when{color:var(--ark-ok);font-size:var(--ark-text-sm);white-space:nowrap}
.ark-tasks-dopen{font-size:var(--ark-text-xs)}

/* guidance and problems */
.ark-tasks-focus-slot:empty{display:none}
.ark-tasks-empty{border:1px dashed var(--ark-border);border-radius:var(--ark-radius);color:var(--ark-text-faint);text-align:center;padding:var(--ark-space-6) var(--ark-space-3);font-size:var(--ark-text-sm)}
.ark-task-error{margin:0;color:var(--ark-danger);font-size:var(--ark-text-sm)}
.ark-task-error:empty{display:none}
.ark-tasks-problems{margin:0;color:var(--ark-warn);font-size:var(--ark-text-xs)}
.ark-tasks-problems p{margin:0}
.ark-tasks-problems:empty{display:none}

/* calendar picker (shared by the create form and the inline editor) */
.ark-tasks-cal{position:fixed;z-index:50;background:var(--ark-bg-raised);border:1px solid var(--ark-border);border-radius:var(--ark-radius-lg);padding:var(--ark-space-3);width:260px}
.ark-tasks-cal[hidden]{display:none}
.ark-tasks-cal-head{display:flex;align-items:center;gap:var(--ark-space-1);margin-bottom:var(--ark-space-2)}
.ark-tasks-cal-title{font-weight:600;font-size:var(--ark-text-md);flex:1;text-align:center}
.ark-tasks-cal-nav{border:1px solid var(--ark-border);background:transparent;color:var(--ark-text-muted);border-radius:var(--ark-radius-sm);padding:0 var(--ark-space-2);font-size:var(--ark-text-xs);cursor:pointer;font-family:var(--ark-font)}
.ark-tasks-cal-nav:hover{color:var(--ark-text);border-color:var(--ark-text-faint)}
.ark-tasks-cal-nav.ark-tasks-cal-clear{color:var(--ark-danger)}
.ark-tasks-cal-grid{display:grid;grid-template-columns:repeat(7,1fr);gap:var(--ark-space-1)}
.ark-tasks-cal-wd{color:var(--ark-text-faint);font-size:var(--ark-text-xs);text-align:center}
.ark-tasks-cal-day{border:none;background:transparent;color:var(--ark-text);border-radius:var(--ark-radius-sm);padding:var(--ark-space-1) 0;font-size:var(--ark-text-sm);cursor:pointer;position:relative;font-family:var(--ark-font)}
.ark-tasks-cal-day:hover{background:var(--ark-bg-sunken)}
.ark-tasks-cal-day.sel{background:var(--ark-accent);color:var(--ark-accent-text)}
.ark-tasks-cal-day.today:not(.sel)::after{content:"";position:absolute;bottom:2px;left:50%;transform:translateX(-50%);width:4px;height:4px;border-radius:50%;background:var(--ark-accent)}
.ark-tasks-cal-foot{display:flex;align-items:center;gap:var(--ark-space-2);margin-top:var(--ark-space-2);padding-top:var(--ark-space-2);border-top:1px solid var(--ark-border-soft);font-size:var(--ark-text-sm)}
.ark-tasks-cal-time{background:var(--ark-bg);border:1px solid var(--ark-border);border-radius:var(--ark-radius-sm);color:var(--ark-text);padding:0 var(--ark-space-1);font:inherit;font-size:var(--ark-text-sm)}
`;

const pad2 = n => String(n).padStart(2, '0');
const DUE_RE = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})(?::(\d{2}))?(Z|z|[+-]\d{2}:?\d{2})?/;

/** Commas separate ordinary tags; a JSON string is one exact tag, including commas,
 * quotes, newlines, or meaningful edge whitespace. */
function parseTagsInput(value) {
  const text = String(value || '');
  const tags = [];
  let i = 0;
  while (i < text.length) {
    while (i < text.length && /\s/.test(text[i])) i++;
    if (i >= text.length) break;
    if (text[i] === '"') {
      let end = i + 1;
      for (; end < text.length; end++) {
        if (text[end] === '\\') { end++; continue; }
        if (text[end] === '"') break;
      }
      if (end >= text.length) throw new Error('标签中的 JSON 字符串未闭合');
      let tag;
      try { tag = JSON.parse(text.slice(i, end + 1)); }
      catch { throw new Error('标签不是有效的 JSON 字符串'); }
      i = end + 1;
      while (i < text.length && /\s/.test(text[i])) i++;
      if (i < text.length && text[i] !== ',') throw new Error('JSON 标签后须使用逗号分隔');
      tags.push(tag); // the backend validates literal tag values, including whitespace
    } else {
      const end = text.indexOf(',', i);
      const tag = text.slice(i, end < 0 ? text.length : end).trim();
      if (tag) tags.push(tag);
      i = end < 0 ? text.length : end;
    }
    if (text[i] === ',') i++;
  }
  return tags.length ? tags : null;
}

function formatTagsInput(tags) {
  return (tags || []).map(tag => /[,"\r\n]|^\s|\s$/.test(tag) ? JSON.stringify(tag) : tag).join(', ');
}

// KEYWORD_UNICODE is prepended by the existing asset response from the serving runtime.
const KEYWORD_EDGE_SPACE = new RegExp(
  `^[${KEYWORD_UNICODE.whitespace}]+|[${KEYWORD_UNICODE.whitespace}]+$`, 'gu',
);

function trimKeyword(text) {
  return text.replace(KEYWORD_EDGE_SPACE, '');
}

function foldKeyword(text) {
  let folded = '';
  for (const char of text) folded += KEYWORD_UNICODE.fold[char] ?? char;
  return folded;
}

/** Tag membership and a casefolded substring over the concatenated title and body,
 * matching the serving Python runtime's `filter_records`. A null tag or empty trimmed
 * query imposes no constraint. The board and workbench each keep their own filter. */
function matchesFilter(task, filter) {
  if (filter.tag !== null && !(task.tags || []).includes(filter.tag)) return false;
  if (filter.query) {
    const haystack = foldKeyword(`${task.title || ''}${task.body || ''}`);
    if (!haystack.includes(foldKeyword(filter.query))) return false;
  }
  return true;
}

/** Tag occurrence counts over a flat list of tag values, descending by count with
 * ties in first-appearance order (stable sort). The one shared engine for every tag
 * tally in the view: the filter-chip vocabulary, the year distribution and the
 * co-occurrence flow. */
function countTags(values) {
  const counts = new Map();
  for (const tag of values) counts.set(tag, (counts.get(tag) || 0) + 1);
  return [...counts.entries()].sort((a, b) => b[1] - a[1]);
}

/** The chip vocabulary, derived from the data: distinct tags by occurrence count,
 * descending. */
function tagCounts(list) {
  return countTags(list.flatMap(task => task.tags || [])).map(([tag]) => tag);
}

/** The machine zone offset in the `±HH:MM` spelling the calendar fills in. */
function tzOffsetString(date) {
  const minutes = date.getTimezoneOffset();
  const sign = minutes <= 0 ? '+' : '-';
  const at = Math.abs(minutes);
  return sign + pad2(Math.floor(at / 60)) + ':' + pad2(at % 60);
}

/** Explicit-offset due timestamps only; anything else stays unclassified (no guessing). */
function parseDue(value) {
  if (!value) return null;
  const match = DUE_RE.exec(String(value));
  if (!match) return null;
  const [, y, mo, d, h, mi, s, zone] = match;
  let offMin = 0;
  if (zone && /^[+-]/.test(zone)) {
    const sign = zone[0] === '-' ? -1 : 1;
    const [zh, zm] = zone.slice(1).split(':');
    offMin = sign * (Number(zh) * 60 + Number(zm || 0));
  }
  const due = { y: Number(y), mo: Number(mo), d: Number(d), h: Number(h), mi: Number(mi), s: s ? Number(s) : 0, offMin };
  due.instant = Date.UTC(due.y, due.mo - 1, due.d, due.h, due.mi, due.s) - offMin * 60000;
  return due;
}

const daySerial = (y, mo, d) => Math.floor(Date.UTC(y, mo - 1, d) / 86400000);
const hhmm = due => `${pad2(due.h)}:${pad2(due.mi)}`;

/** Mirrors the backend today_lists rule: overdue is the absolute comparison
 * due < now; today means the task's own UTC offset puts its due date on the
 * day that same offset gives the scanning now. Done or undated tasks never
 * appear in either list. */
function dueState(task, now) {
  if (task.status === 'done' || !task.due_at) return null;
  const due = parseDue(task.due_at);
  if (!due) return null;
  if (due.instant < now.getTime()) return { kind: 'over', due };
  const shifted = new Date(now.getTime() - due.offMin * 60000);
  const nowDay = daySerial(shifted.getUTCFullYear(), shifted.getUTCMonth() + 1, shifted.getUTCDate());
  const dueDay = daySerial(due.y, due.mo, due.d);
  return { kind: dueDay === nowDay ? 'today' : 'future', due };
}

function classify(tasks, now) {
  const overdue = [];
  const today = [];
  for (const task of tasks) {
    const state = dueState(task, now);
    if (!state) continue;
    if (state.kind === 'over') overdue.push({ task, due: state.due });
    else if (state.kind === 'today') today.push({ task, due: state.due });
  }
  const byDue = (a, b) => a.due.instant - b.due.instant || String(a.task.id).localeCompare(String(b.task.id));
  overdue.sort(byDue);
  today.sort(byDue);
  return { overdue, today };
}

/** Relative wording, same source as the classification: overdue counts the
 * calendar-day difference in the task's own offset, today counts hours/minutes. */
function overdueText(item, now) {
  const shifted = new Date(now.getTime() - item.due.offMin * 60000);
  const nowDay = daySerial(shifted.getUTCFullYear(), shifted.getUTCMonth() + 1, shifted.getUTCDate());
  const dueDay = daySerial(item.due.y, item.due.mo, item.due.d);
  if (dueDay === nowDay) return `今天 ${hhmm(item.due)} · 已过期`;
  return `逾期 ${nowDay - dueDay} 天`;
}

function todayText(item, now) {
  const minutes = Math.floor((item.due.instant - now.getTime()) / 60000);
  const relative = minutes >= 60 ? `${Math.round(minutes / 60)} 小时后`
    : minutes >= 1 ? `${minutes} 分钟后` : '1 分钟内';
  return `${hhmm(item.due)} · ${relative}`;
}

function shortId(id) {
  const parts = String(id || '').split('-');
  return parts.length >= 3 ? `${parts[0]}-${parts[2].slice(0, 4)}` : String(id || '');
}

/* ---- workbench day math: the viewer's machine-local calendar is the grid the
   bars land on; the authoritative own-offset grouping stays the backend's job -- */
const localDayOf = date => daySerial(date.getFullYear(), date.getMonth() + 1, date.getDate());
const serialDate = serial => new Date(serial * 86400000);
const mmdd = serial => { const d = serialDate(serial); return `${pad2(d.getUTCMonth() + 1)}-${pad2(d.getUTCDate())}`; };
const ymd = serial => { const d = serialDate(serial); return `${d.getUTCFullYear()}-${pad2(d.getUTCMonth() + 1)}-${pad2(d.getUTCDate())}`; };

/** The machine-local calendar day of an ISO stamp; null when absent or unparseable. */
function dayOfStamp(value) {
  const parsed = parseDue(value);
  if (!parsed) return null;
  const local = new Date(parsed.instant);
  return daySerial(local.getFullYear(), local.getMonth() + 1, local.getDate());
}

/** Monday-first seven-day window of day serials containing `now`. */
function weekWindow(now) {
  const start = localDayOf(now) - ((now.getDay() + 6) % 7);
  return [start, start + 6];
}

/** Overlay bars for one seven-day window. Doing tasks run continuously from the
 * window start (start_at, else today — annotated 从今天, an honest approximation)
 * to due; todo/done never span: a one-day bar each (due day / completion day).
 * One rule in both modes (week and month): a doing bar whose start_at lies before
 * the window shows the ↳ continuation title and the elapsed-days note, since the
 * clamped bar hides where the work began. Mode 'week' additionally keeps the
 * overdue backlog visible at the left edge (the v6 layout contract's two modes). */
function barsForWindow(tasks, now, winStart, winEnd, mode) {
  const bars = [];
  const todayDay = localDayOf(now);
  const overdueNote = day => (day < todayDay ? `逾期 ${todayDay - day} 天` : '已过期');
  for (const task of tasks) {
    const title = task.title || '(无标题)';
    if (task.status === 'done') {
      const day = dayOfStamp(task.completed_at);
      if (day !== null && day >= winStart && day <= winEnd) {
        bars.push({ s: day - winStart, e: day - winStart, kind: 'done', title, rel: '', task });
      }
      continue;
    }
    const state = dueState(task, now);
    if (task.status === 'doing') {
      const startParsed = parseDue(task.start_at);
      const fromToday = !startParsed;
      const startDay = startParsed ? dayOfStamp(task.start_at) : todayDay;
      const dueDay = dayOfStamp(task.due_at);
      if (dueDay === null) { // no deadline: a one-day marker at the window start
        if (startDay >= winStart && startDay <= winEnd) {
          bars.push({ s: startDay - winStart, e: startDay - winStart, kind: 'doing', title,
            rel: fromToday ? '从今天 · 无截止' : '无截止', task });
        }
        continue;
      }
      if (dueDay < winStart) { // deadline passed before this window: backlog marker
        if (mode === 'week') bars.push({ s: 0, e: 0, kind: 'over', title, rel: overdueNote(dueDay), task });
        continue;
      }
      if (startDay > winEnd) continue; // begins after the window: nothing to show here
      let s = Math.max(startDay, winStart) - winStart;
      let e = Math.min(dueDay, winEnd) - winStart;
      if (s > e) s = e; // degenerate data (start after due): collapse onto the due day
      const rels = [];
      if (fromToday && startDay >= winStart) rels.push('从今天');
      if (startDay < winStart) rels.push(`+${Math.max(startDay, winStart) - startDay} 天`);
      if (dueDay > winEnd) rels.push(`→ ${mmdd(dueDay)}`);
      if (state && state.kind === 'over') rels.push(overdueNote(Math.min(dueDay, todayDay)));
      bars.push({ s, e, kind: state && state.kind === 'over' ? 'over' : 'doing', title,
        rel: rels.join(' · '), task, continued: startDay < winStart });
      continue;
    }
    const dueDay = dayOfStamp(task.due_at); // todo and any other unfinished status
    if (dueDay === null) continue;
    if (dueDay < winStart) {
      if (mode === 'week') bars.push({ s: 0, e: 0, kind: 'over', title, rel: overdueNote(dueDay), task });
      continue;
    }
    if (dueDay > winEnd) continue;
    const kind = state && state.kind === 'over' ? 'over' : state && state.kind === 'today' ? 'today' : 'future';
    const rel = kind === 'over' ? overdueNote(dueDay)
      : kind === 'today' ? `今天 ${hhmm(state.due)}` : hhmm(state.due);
    bars.push({ s: dueDay - winStart, e: dueDay - winStart, kind, title, rel, task });
  }
  return bars;
}

/** Greedy lane packing (visual contract v6): sort by start, longest first, then
 * drop each bar into the first lane whose last bar ends before it starts. */
function packLanes(bars) {
  bars.sort((a, b) => a.s - b.s || b.e - a.e || String(a.title).localeCompare(String(b.title)));
  const laneEnd = [];
  for (const bar of bars) {
    let lane = laneEnd.findIndex(end => end < bar.s);
    if (lane === -1) { lane = laneEnd.length; laneEnd.push(0); }
    laneEnd[lane] = bar.e;
    bar.lane = lane;
  }
  return laneEnd.length;
}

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

function badge(className, text, title) {
  const node = el('span', 'ark-tasks-tag' + (className ? ' ' + className : ''), text);
  if (title) node.title = title;
  return node;
}

export function setup(ctx) {
  return ctx.registerView({
    id: 'board', label: '任务', icon: 'list-checks',
    mount(container) {
      const style = el('style');
      style.textContent = VIEW_CSS;
      container.classList.add('ark-tasks-view');
      /* two independent filter states (ticket oi-02): A scopes the board columns,
       * B scopes the workbench panels; neither ever touches the other */
      const boardFilter = { tag: null, query: '' };
      const reviewFilter = { tag: null, query: '' };
      const matchingBoard = () => tasks.filter(task => matchesFilter(task, boardFilter));
      const matchingReview = () => tasks.filter(task => matchesFilter(task, reviewFilter));
      const toolbar = el('div', 'ark-tasks-toolbar');
      const heading = el('h2', 'ark-tasks-title', '任务');
      const boardSearch = document.createElement('input');
      boardSearch.className = 'ark-tasks-bsearch ark-tasks-search-input';
      boardSearch.placeholder = '搜索看板任务…';
      const boardChips = el('div', 'ark-tasks-chips ark-tasks-bchips');
      const chips = el('div', 'ark-tasks-chips');
      const spacer = el('span', 'ark-tasks-spacer');
      const refresh = btn('ark-tasks-btn ark-tasks-btn-ghost ark-tasks-refresh', '⟳');
      refresh.title = '刷新（操作后会自动刷新，此为兜底）';
      const newBtn = btn('ark-tasks-btn ark-tasks-btn-primary ark-tasks-new', '＋ 新建任务');
      toolbar.append(heading, boardSearch, boardChips, spacer, chips, refresh, newBtn);

      const problem = el('p', 'ark-task-error');
      const problemsBox = el('div', 'ark-tasks-problems');
      const focusSlot = el('div', 'ark-tasks-focus-slot');
      const board = el('div', 'ark-tasks-board');

      /* -------- workbench (layout A): collapsible bench under the board -------- */
      const workbench = el('section', 'ark-tasks-workbench');
      const wbHead = el('div', 'ark-tasks-wb-head');
      const wbTabs = el('div', 'ark-tasks-wb-tabs');
      const wbTabButtons = {};
      for (const [key, label] of [['week', '周'], ['month', '月'], ['year', '年']]) {
        const tab = btn('ark-tasks-wtab', label);
        tab.dataset.tab = key;
        wbTabs.append(tab);
        wbTabButtons[key] = tab;
      }
      wbHead.append(el('span', 'ark-tasks-caret', '▾'), el('span', 'ark-tasks-wb-title', '工作台'), wbTabs,
        el('span', 'ark-tasks-wb-hint', '现算 · 不产生文件'));
      const wbBody = el('div', 'ark-tasks-wb-body');
      const wbStats = el('div', 'ark-tasks-wb-stats');
      const wbWeekPanel = el('div', 'ark-tasks-wb-panel ark-tasks-wb-week');
      const wbMonthPanel = el('div', 'ark-tasks-wb-panel ark-tasks-wb-month');
      const wbYearPanel = el('div', 'ark-tasks-wb-panel ark-tasks-wb-year');
      // the generate bar sits directly under the workbench head, above the review
      // filter row (the placement contract), and rides the same open/closed chrome
      const genbar = el('div', 'ark-tasks-genbar');
      genbar.append(el('span', 'ark-tasks-genbar-lbl', '生成记录（手动）：'));
      const wbMsg = el('p', 'ark-tasks-wb-msg');
      for (const [period, label] of [['week', '生成周报'], ['month', '生成月报'], ['year', '生成年报']]) {
        const gen = btn('ark-tasks-btn ark-tasks-gen', label);
        gen.dataset.period = period;
        gen.onclick = () => generateReview(period);
        genbar.append(gen);
      }
      genbar.append(el('span', 'ark-tasks-wb-hint', '→ 落 reviews/ · 可撤销 · 可 [[链接]] · 记录遵循当前回顾筛选'), wbMsg);
      // state B: the workbench's own review filter row (chips + keyword + status note)
      const wbFilterRow = el('div', 'ark-tasks-wb-filter');
      const wbChips = el('div', 'ark-tasks-chips ark-tasks-wchips');
      const wbSearch = document.createElement('input');
      wbSearch.className = 'ark-tasks-wsearch ark-tasks-search-input';
      wbSearch.placeholder = '搜索历史任务…';
      const wbFilterNote = el('span', 'ark-tasks-wb-filter-note');
      wbFilterRow.append(el('span', 'ark-tasks-wb-filter-lbl', '回顾筛选：'), wbChips, wbSearch, wbFilterNote);
      wbBody.append(wbStats, wbWeekPanel, wbMonthPanel, wbYearPanel);
      workbench.append(wbHead, genbar, wbFilterRow, wbBody);

      // session-local bench state: open/closed, the active tab and the month cursor
      let wbOpen = false;
      let wbTab = 'week';
      let wbMonth = null; // null = the current month
      function applyWorkbenchChrome() {
        workbench.classList.toggle('ark-tasks-wb-closed', !wbOpen);
        wbBody.hidden = !wbOpen;
        genbar.hidden = !wbOpen; // the v7 chrome hides bar and filter row with the body
        wbFilterRow.hidden = !wbOpen;
        for (const [key, tab] of Object.entries(wbTabButtons)) tab.classList.toggle('on', key === wbTab);
        wbWeekPanel.hidden = wbTab !== 'week';
        wbMonthPanel.hidden = wbTab !== 'month';
        wbYearPanel.hidden = wbTab !== 'year';
      }
      wbHead.onclick = () => { wbOpen = !wbOpen; applyWorkbenchChrome(); };
      for (const [key, tab] of Object.entries(wbTabButtons)) {
        tab.onclick = event => {
          event.stopPropagation();
          wbTab = key;
          applyWorkbenchChrome();
          renderWorkbenchStatsFor(new Date()); // the stats row follows the active tab
        };
      }
      applyWorkbenchChrome();


      const create = el('div', 'ark-tasks-create');
      create.hidden = true;
      const createRow = el('div', 'ark-tasks-create-row');
      const createTitle = document.createElement('input');
      createTitle.className = 'ark-task-title';
      createTitle.placeholder = '任务标题';
      // The optional start rides on the same delegated calendar as the due input:
      // one shared picker instance, identical fill (day + time → offset ISO).
      const createStart = document.createElement('input');
      createStart.className = 'ark-task-start ark-tasks-due-input';
      createStart.placeholder = '开始时间（选填，点选日历或手填带 UTC 偏移的 ISO 时间）';
      const createDue = document.createElement('input');
      createDue.className = 'ark-task-due ark-tasks-due-input';
      createDue.placeholder = '截止时间（可选，点选日历或手填带 UTC 偏移的 ISO 时间）';
      const createTags = document.createElement('input');
      createTags.className = 'ark-task-tags'; // a plain text input, no calendar
      createTags.placeholder = '标签（可选，逗号分隔，如：工作, 报告）';
      createRow.append(createTitle, createStart, createDue, createTags);
      const createDesc = document.createElement('textarea');
      createDesc.className = 'ark-task-description';
      createDesc.placeholder = '描述（可选）';
      const createActions = el('div', 'ark-tasks-create-actions');
      const createCancel = btn('ark-tasks-btn ark-tasks-btn-ghost ark-tasks-create-cancel', '取消');
      const createSubmit = btn('ark-tasks-btn ark-tasks-btn-primary ark-task-create', '创建任务');
      createActions.append(createCancel, createSubmit);
      create.append(createRow, createDesc, createActions);

      container.append(style, toolbar, problem, problemsBox, focusSlot, create, board, workbench);

      let disposed = false;
      let tasks = [];
      let dragging = null;

      /* -------- calendar picker: one floating instance, shared by every due input -- */
      const cal = (() => {
        const root = el('div', 'ark-tasks-cal');
        root.hidden = true;
        const prev = btn('ark-tasks-cal-nav ark-tasks-cal-prev', '◀');
        const title = el('span', 'ark-tasks-cal-title');
        const next = btn('ark-tasks-cal-nav ark-tasks-cal-next', '▶');
        const head = el('div', 'ark-tasks-cal-head');
        head.append(prev, title, next);
        const grid = el('div', 'ark-tasks-cal-grid');
        const time = document.createElement('input');
        time.type = 'time';
        time.className = 'ark-tasks-cal-time';
        time.value = '09:00';
        const todayBtn = btn('ark-tasks-cal-nav ark-tasks-cal-today', '今天');
        const clearBtn = btn('ark-tasks-cal-nav ark-tasks-cal-clear', '清除');
        const foot = el('div', 'ark-tasks-cal-foot');
        const timeLabel = el('label');
        timeLabel.append('时间 ', time);
        foot.append(timeLabel, todayBtn, clearBtn);
        root.append(head, grid, foot);

        let active = null;
        let view = new Date();
        let sel = null;

        function compose() {
          if (!active) return;
          if (!sel) { active.value = ''; return; }
          active.value = `${sel.getFullYear()}-${pad2(sel.getMonth() + 1)}-${pad2(sel.getDate())}` +
            `T${time.value || '09:00'}:00${tzOffsetString(new Date())}`;
        }

        function render() {
          title.textContent = `${view.getFullYear()} 年 ${view.getMonth() + 1} 月`;
          grid.replaceChildren();
          for (const name of ['一', '二', '三', '四', '五', '六', '日']) grid.append(el('span', 'ark-tasks-cal-wd', name));
          const shift = (new Date(view.getFullYear(), view.getMonth(), 1).getDay() + 6) % 7; // Monday first
          for (let i = 0; i < shift; i++) grid.append(el('span'));
          const days = new Date(view.getFullYear(), view.getMonth() + 1, 0).getDate();
          const now = new Date();
          for (let d = 1; d <= days; d++) {
            const day = btn('ark-tasks-cal-day', String(d));
            const date = new Date(view.getFullYear(), view.getMonth(), d);
            if (sel && date.getFullYear() === sel.getFullYear() && date.getMonth() === sel.getMonth() && date.getDate() === sel.getDate()) day.classList.add('sel');
            if (date.getFullYear() === now.getFullYear() && date.getMonth() === now.getMonth() && date.getDate() === now.getDate()) day.classList.add('today');
            day.onclick = () => { sel = date; compose(); render(); };
            grid.append(day);
          }
        }

        function open(input) {
          active = input;
          const rect = input.getBoundingClientRect();
          const viewport = document.defaultView ? document.defaultView.innerWidth : 1024;
          root.style.left = `${Math.min(rect.left, Math.max(viewport - 260, 0))}px`;
          root.style.top = `${rect.bottom + 4}px`;
          const match = DUE_RE.exec(String(input.value || ''));
          if (match) {
            view = new Date(Number(match[1]), Number(match[2]) - 1, 1);
            sel = new Date(Number(match[1]), Number(match[2]) - 1, Number(match[3]));
            time.value = `${match[4]}:${match[5]}`;
          } else {
            view = new Date();
            sel = null;
            time.value = '09:00';
          }
          root.hidden = false;
          render();
        }

        function hide() {
          root.hidden = true;
          active = null;
        }

        prev.onclick = () => { view = new Date(view.getFullYear(), view.getMonth() - 1, 1); render(); };
        next.onclick = () => { view = new Date(view.getFullYear(), view.getMonth() + 1, 1); render(); };
        todayBtn.onclick = () => {
          const now = new Date();
          view = new Date(now.getFullYear(), now.getMonth(), 1);
          sel = new Date(now.getFullYear(), now.getMonth(), now.getDate());
          compose();
          render();
        };
        clearBtn.onclick = () => { sel = null; if (active) active.value = ''; hide(); };
        time.onchange = () => { if (sel) compose(); };

        return { root, open, hide, visible: () => !root.hidden, holds: target => root.contains(target) };
      })();
      // The picker lives on document.body: inside the view container a transformed
      // Obsidian panel would become the containing block for `position:fixed` and
      // the picker would render nowhere. The input rect is still viewport-relative,
      // so the coordinates stay valid from here.
      document.body.append(cal.root);

      /* ------------------------------------------------------------ requests -- */
      const JSON_HEADERS = { 'Content-Type': 'application/json' };

      async function patch(body) {
        return ctx.request('/tasks', { method: 'PATCH', headers: JSON_HEADERS, body: JSON.stringify(body) });
      }

      async function load() {
        let result;
        try {
          result = await ctx.request('/tasks');
        } catch (error) {
          if (!disposed) {
            problem.textContent = `任务读取失败：${error.message}`;
            chips.replaceChildren();
            focusSlot.replaceChildren();
            board.replaceChildren();
          }
          return;
        }
        if (disposed) return;
        tasks = result.tasks || [];
        problemsBox.replaceChildren(...(result.problems || []).map(issue => el('p', null, `${issue.path}: ${issue.error}`)));
        const now = new Date();
        renderBoardFilter();
        renderChips(now);
        renderFocus(now);
        renderBoard(now);
        renderWorkbench(now); // renderWorkbench also refreshes the review filter row
      }

      /* ------------------------------------------------------------- toolbar -- */
      /** The chip row for one filter state: 全部 plus the derived vocabulary, the
       * active chip marked. Both rows rebuild from the full task list so they stay
       * stable no matter what either filter is showing. */
      function renderFilterChips(host, filter, onPick) {
        const options = [[null, '全部'], ...tagCounts(tasks).map(tag => [tag, tag])];
        host.replaceChildren(...options.map(([tag, label]) => {
          const chip = btn('ark-tasks-fchip' + (filter.tag === tag ? ' ark-tasks-fchip-on' : ''), label);
          if (tag !== null) chip.dataset.tag = tag;
          chip.onclick = () => onPick(tag);
          return chip;
        }));
      }

      /** The board region re-render on a filter change: chips, stat chips, focus and
       * the three columns all follow state A; nothing else re-renders. */
      function refreshBoard() {
        const now = new Date();
        renderBoardFilter();
        renderChips(now);
        renderFocus(now);
        renderBoard(now);
      }

      function renderBoardFilter() {
        renderFilterChips(boardChips, boardFilter, tag => {
          boardFilter.tag = tag;
          refreshBoard();
        });
      }

      boardSearch.oninput = () => {
        boardFilter.query = trimKeyword(boardSearch.value);
        refreshBoard();
      };

      function renderWbFilter() {
        renderFilterChips(wbChips, reviewFilter, tag => {
          reviewFilter.tag = tag;
          renderWorkbench();
        });
        const active = reviewFilter.tag !== null || reviewFilter.query;
        wbFilterNote.textContent = active
          ? `当前回顾筛选：${reviewFilter.tag === null ? '全部标签' : reviewFilter.tag}` +
            (reviewFilter.query ? ` · “${reviewFilter.query}”` : '')
          : '';
      }

      wbSearch.oninput = () => {
        reviewFilter.query = trimKeyword(wbSearch.value);
        renderWorkbench();
      };

      function renderChips(now) {
        const boardTasks = matchingBoard();
        const { overdue, today } = classify(boardTasks, now);
        const counts = {
          over: overdue.length,
          today: today.length,
          todo: boardTasks.filter(task => task.status === 'todo').length,
          doing: boardTasks.filter(task => task.status === 'doing').length,
          all: boardTasks.length,
        };
        const labels = [['over', '已逾期'], ['today', '今天'], ['todo', '待办'], ['doing', '进行中'], ['all', '全部']];
        chips.replaceChildren(...labels.map(([stat, label]) => {
          const chip = el('span', 'ark-tasks-chip' + (stat === 'over' ? ' ark-tasks-chip-over' : stat === 'today' ? ' ark-tasks-chip-today' : ''));
          chip.dataset.stat = stat;
          chip.append(el('span', null, label), el('b', null, String(counts[stat])));
          return chip;
        }));
      }

      /* ------------------------------------------------------------ focus bar -- */
      function renderFocus(now) {
        const { overdue, today } = classify(matchingBoard(), now);
        if (!overdue.length && !today.length) { focusSlot.replaceChildren(); return; }
        const focus = el('section', 'ark-tasks-focus' + (overdue.length ? ' critical' : ''));
        const head = el('div', 'ark-tasks-focus-head');
        head.append(el('span', 'ark-tasks-caret', '▾'), el('b', null, '需要现在看'),
          el('span', null, `· 逾期 ${overdue.length} · 今日到期 ${today.length}（按各任务偏移判定）`));
        const items = el('div', 'ark-tasks-focus-items');
        for (const [item, kind] of [...overdue.map(item => [item, 'over']), ...today.map(item => [item, 'today'])]) {
          const row = el('div', `ark-tasks-focus-item ${kind}`);
          const main = el('span', 'ark-tasks-focus-main');
          main.append(el('b', null, item.task.title), el('span', 'ark-tasks-focus-sub', String(item.task.id)));
          const when = el('span', 'ark-tasks-when', kind === 'over' ? overdueText(item, now) : todayText(item, now));
          when.title = item.task.due_at;
          const check = btn('ark-tasks-check', '✓');
          check.title = '标记完成';
          check.onclick = async () => {
            problem.textContent = '';
            try {
              await patch({ id: item.task.id, status: 'done' });
              await load();
            } catch (error) {
              if (!disposed) {
                problem.textContent = `任务更新失败：${error.message}`;
                await load(); // the file is authoritative: show it, never a stale entry
              }
            }
          };
          row.append(el('span', 'dot'), main, when, check);
          items.append(row);
        }
        head.onclick = () => focus.classList.toggle('closed');
        focus.append(head, items);
        focusSlot.replaceChildren(focus);
      }

      /* --------------------------------------------------------------- board -- */
      function openEditor(card, task) {
        const editor = card.querySelector('.ark-task-editor');
        const fields = {
          title: editor.querySelector('input.ark-task-title'),
          start: editor.querySelector('input.ark-task-start'),
          due: editor.querySelector('input.ark-task-due'),
          parent: editor.querySelector('select.ark-task-parent'),
          description: editor.querySelector('textarea.ark-task-description'),
          tags: editor.querySelector('input.ark-task-tags'),
        };
        fields.title.value = task.title || '';
        fields.start.value = task.start_at || ''; // no start_at (or null) = an empty field
        fields.due.value = task.due_at || '';
        fields.description.value = task.body || ''; // the backend serves the note body as `body`
        fields.tags.value = formatTagsInput(task.tags);
        const others = tasks.filter(other => other.id !== task.id);
        const options = others.map(other => {
          const option = document.createElement('option');
          option.value = other.id;
          option.textContent = other.title;
          return option;
        });
        const none = document.createElement('option');
        none.value = '';
        none.textContent = '无父任务';
        fields.parent.replaceChildren(...options, none);
        fields.parent.value = others.some(other => other.id === task.parent) ? task.parent : '';
        editor.hidden = false;
        card.classList.add('editing');
        card.draggable = false; // dragging stops while the editor is open
        fields.title.focus();
      }

      function closeEditor(card) {
        const editor = card.querySelector('.ark-task-editor');
        if (editor) editor.hidden = true;
        card.classList.remove('editing');
        card.draggable = true;
      }

      function closeAllEditors() {
        for (const card of [...board.querySelectorAll('.ark-task-card.editing')]) closeEditor(card);
      }

      function renderCard(task, now) {
        const card = el('article', 'ark-task-card');
        card.dataset.state = task.status;
        card.draggable = true;

        const open = btn('ark-tasks-card-title', task.title || '(无标题)');
        open.onclick = event => {
          event.stopPropagation();
          ctx.openNote(task.path);
        };
        card.append(open);

        const meta = el('div', 'ark-tasks-card-meta');
        const state = dueState(task, now);
        if (state && state.kind === 'over') meta.append(badge('ark-tasks-tag-over', '⚠ ' + overdueText({ task, due: state.due }, now), task.due_at));
        else if (state && state.kind === 'today') meta.append(badge('ark-tasks-tag-today', '◷ ' + todayText({ task, due: state.due }, now), task.due_at));
        else if (state) meta.append(badge(null, `${state.due.y}-${pad2(state.due.mo)}-${pad2(state.due.d)} ${hhmm(state.due)}`, task.due_at));
        else if (task.status !== 'done') meta.append(badge('ark-tasks-tag-nodue', '无截止 · 不提醒'));
        const attach = btn('ark-tasks-btn ark-tasks-btn-ghost ark-tasks-card-attach', '挂到聊天');
        attach.setAttribute('aria-label', `把任务「${task.title || task.id}」挂到聊天`);
        attach.onclick = event => {
          event.stopPropagation();
          ctx.attachToChat({ kind: 'task', id: task.id, path: task.path, title: task.title });
        };
        meta.append(attach);
        const parentTask = tasks.find(other => other.id === task.parent);
        if (parentTask) meta.append(badge('ark-task-parent-label', '↳ ' + parentTask.title));
        // the user's own tags as neutral chips in served order (per-word coloring is a
        // later ticket; the base badge style is the shared neutral chip look)
        for (const tag of task.tags || []) meta.append(badge(null, tag)); // the neutral chip: the plain ark-tasks-tag base, same family as the other badges
        meta.append(badge('ark-tasks-tag-id', shortId(task.id), String(task.id)));
        card.append(meta);

        if (task.body) card.append(el('div', 'ark-tasks-card-desc', task.body));

        const editor = el('div', 'ark-task-editor');
        editor.hidden = true;
        const editorTitle = document.createElement('input');
        editorTitle.className = 'ark-task-title';
        const editorDue = document.createElement('input');
        editorDue.className = 'ark-task-due ark-tasks-due-input';
        editorDue.placeholder = '无截止';
        const editorStart = document.createElement('input');
        editorStart.className = 'ark-task-start ark-tasks-due-input'; // same delegated calendar as the due input
        editorStart.placeholder = '无开始';
        const editorTags = document.createElement('input');
        editorTags.className = 'ark-task-tags'; // a plain text input, no calendar
        editorTags.placeholder = '标签（逗号分隔）';
        const editorParent = document.createElement('select');
        editorParent.className = 'ark-task-parent';
        const editorDesc = document.createElement('textarea');
        editorDesc.className = 'ark-task-description';
        editorDesc.placeholder = '描述';
        const actions = el('div', 'actions');
        const cancel = btn('ark-tasks-btn ark-tasks-btn-ghost ark-task-cancel', '取消');
        const save = btn('ark-tasks-btn ark-tasks-btn-primary ark-task-save', '保存');
        actions.append(cancel, save);
        editor.append(editorTitle, editorDue, editorStart, editorTags, editorParent, editorDesc, actions);
        card.append(editor);

        card.onclick = event => {
          const target = event.target;
          if (target && target.closest && (target.closest('.ark-tasks-card-title') || target.closest('.ark-task-editor'))) return;
          if (card.classList.contains('dragging')) return;
          closeAllEditors();
          openEditor(card, task);
        };
        card.ondragstart = event => {
          dragging = task;
          card.classList.add('dragging');
          if (event.dataTransfer) event.dataTransfer.setData('text/plain', String(task.id));
        };
        card.ondragend = () => {
          card.classList.remove('dragging');
          dragging = null;
        };
        cancel.onclick = event => {
          event.stopPropagation();
          closeEditor(card);
        };
        save.onclick = async event => {
          event.stopPropagation();
          problem.textContent = '';
          const body = {
            id: task.id,
            title: editorTitle.value,
            due_at: editorDue.value || null,
            parent: editorParent.value || null,
            description: editorDesc.value,
          };
          // start_at and tags ride only when the user actually changed them: a new
          // value or null (cleared) is sent explicitly, an untouched field omits the
          // key so the backend's "key absent = no change" semantics leave the file alone
          if (editorStart.value !== (task.start_at || '')) body.start_at = editorStart.value || null;
          if (editorTags.value !== formatTagsInput(task.tags)) {
            try { body.tags = parseTagsInput(editorTags.value); }
            catch (error) { problem.textContent = `标签格式无效：${error.message}`; return; }
          }
          try {
            await patch(body);
            await load();
          } catch (error) {
            if (!disposed) {
              problem.textContent = `任务更新失败：${error.message}`;
              await load(); // the authoritative card replaces the failed draft
            }
          }
        };
        return card;
      }

      /** The board under filter state A. The done column converges to the current
       * ISO week's completions (Monday-first, machine-local like the workbench grid);
       * everything older folds into the pointer to the workbench month/year views -
       * the data never moves, the workbench still consumes the full history. */
      function renderBoard(now) {
        board.replaceChildren();
        const labels = { todo: '待办', doing: '进行中', done: '已完成' };
        const visible = matchingBoard();
        const [weekStart, weekEnd] = weekWindow(now);
        const filtering = boardFilter.tag !== null || boardFilter.query !== '';
        for (const state of ['todo', 'doing', 'done']) {
          const column = el('section', 'ark-tasks-col');
          column.dataset.state = state;
          let columnTasks = visible.filter(task => task.status === state);
          let earlier = 0;
          if (state === 'done') {
            const inWeek = [];
            for (const task of columnTasks) {
              const day = dayOfStamp(task.completed_at);
              if (day === null) continue; // no completed_at: outside the backend's completion-list 口径, never counted
              if (day >= weekStart && day <= weekEnd) inWeek.push(task);
              else earlier++;
            }
            columnTasks = inWeek;
          }
          const head = el('div', 'ark-tasks-col-head');
          head.append(el('span', 'dot'), el('span', 'ark-tasks-col-name', labels[state]),
            el('span', 'ark-tasks-col-count',
              state === 'done' ? `本周 ${columnTasks.length}` : String(columnTasks.length)));
          column.append(head);
          for (const task of columnTasks) column.append(renderCard(task, now));
          if (state === 'done' && earlier > 0) {
            column.append(el('p', 'ark-tasks-more-done', `更早（有完成时间）的 ${earlier} 条完成 → 见工作台 月 / 年视图`));
          }
          if (!columnTasks.length) {
            column.append(el('div', 'ark-tasks-empty',
              filtering ? '没有匹配的任务' : '拖动卡片到这里 · 也可以在对话里让 agent 帮你规划'));
          }
          column.ondragover = event => {
            event.preventDefault();
            column.classList.add('drag-over');
          };
          column.ondragleave = () => column.classList.remove('drag-over');
          column.ondrop = async event => {
            event.preventDefault();
            column.classList.remove('drag-over');
            const task = dragging;
            dragging = null;
            if (!task || task.status === state) return;
            problem.textContent = '';
            try {
              await patch({ id: task.id, status: state });
              await load();
            } catch (error) {
              if (!disposed) {
                problem.textContent = `任务更新失败：${error.message}`;
                await load(); // the file is authoritative: show it, never a stale card
              }
            }
          };
          board.append(column);
        }
      }

      /* ------------------------------------------------------------ workbench -- */
      /** Place the packed bars (v6 contract): left/width by day column, one row
       * per lane; the geometry numbers are the prototype's layout measures. */
      function renderOverlayBars(layer, bars, columns, lanes, geometry) {
        const height = geometry.topOffset + Math.max(lanes, 1) * geometry.rowHeight;
        layer.replaceChildren();
        layer.style.height = `${height}px`;
        for (const bar of bars) {
          const node = el('div', `ark-tasks-wbar ark-tasks-wbar-${bar.kind}`);
          node.style.left = `calc(${bar.s / columns * 100}% + 3px)`;
          node.style.width = `calc(${(bar.e - bar.s + 1) / columns * 100}% - 6px)`;
          node.style.top = `${geometry.topOffset + bar.lane * geometry.rowHeight}px`;
          node.append(bar.continued ? `↳ ${bar.title}` : bar.title);
          if (bar.rel) node.append(el('span', 'ark-tasks-wbar-rel', bar.rel));
          node.title = [bar.title, bar.rel].filter(Boolean).join(' · ');
          node.onclick = () => ctx.openNote(bar.task.path);
          layer.append(node);
        }
        return height;
      }

      function renderWorkbenchStats(slot, now, winStart, winEnd, cutoffLabel) {
        const list = matchingReview(); // state B: every workbench number follows the filter
        let cutoff = 0;
        let doneCount = 0;
        for (const task of list) {
          if (task.status === 'done') {
            const day = dayOfStamp(task.completed_at);
            if (day !== null && day >= winStart && day <= winEnd) doneCount++;
            continue;
          }
          const dueDay = dayOfStamp(task.due_at);
          if (dueDay !== null && dueDay >= winStart && dueDay <= winEnd) cutoff++;
        }
        const backlog = classify(list, now).overdue.length;
        const total = doneCount + cutoff;
        const rate = total ? `${Math.round(doneCount / total * 100)}%` : '—';
        const cells = [
          ['cutoff', cutoffLabel, String(cutoff), ''],
          ['done', '当期完成', String(doneCount), 'ark-tasks-wb-stat-done'],
          ['backlog', '逾期积压', String(backlog), 'ark-tasks-wb-stat-over'],
          ['rate', '完成率', rate, 'ark-tasks-wb-stat-rate'],
        ];
        slot.replaceChildren(...cells.map(([key, label, value, extra]) => {
          const cell = el('div', `ark-tasks-wb-stat${extra ? ' ' + extra : ''}`);
          cell.dataset.stat = key;
          cell.title = '完成率 = 当期完成 ÷ (当期完成 + 当期截止)';
          cell.append(el('div', 'num', value), el('div', 'lbl', label));
          return cell;
        }));
      }

      function renderWeekPanel(now) {
        const [winStart, winEnd] = weekWindow(now);
        const todayDay = localDayOf(now);
        const names = ['一', '二', '三', '四', '五', '六', '日'];
        const wrap = el('div', 'ark-tasks-weekwrap');
        const head = el('div', 'ark-tasks-wk-head');
        const cols = el('div', 'ark-tasks-wk-cols');
        for (let i = 0; i < 7; i++) {
          const day = winStart + i;
          const label = el('div', null, `${names[i]} ${mmdd(day)}`);
          const col = el('div');
          if (day === todayDay) {
            label.classList.add('ark-tasks-wk-today');
            col.classList.add('ark-tasks-wk-today');
          }
          head.append(label);
          cols.append(col);
        }
        const bars = barsForWindow(matchingReview(), now, winStart, winEnd, 'week');
        const lanes = packLanes(bars);
        const body = el('div', 'ark-tasks-wk-body');
        const barsLayer = el('div', 'ark-tasks-wk-bars');
        body.style.height = `${renderOverlayBars(barsLayer, bars, 7, lanes, { topOffset: 4, rowHeight: 30 })}px`;
        body.append(cols, barsLayer);
        wrap.append(head, body);
        wbWeekPanel.replaceChildren(wrap,
          el('p', 'ark-tasks-legend', '紫条 = 进行中（跨日连续横跨）· 黄条 = 今日截止 · 红条 = 逾期 · 绿条 = 当日完成 · 有几天横跨几天'));
      }

      function renderWorkbenchStatsFor(now) {
        if (wbTab === 'month') {
          const cursor = wbMonth || new Date(now.getFullYear(), now.getMonth(), 1);
          const first = new Date(cursor.getFullYear(), cursor.getMonth(), 1);
          const start = localDayOf(first);
          renderWorkbenchStats(wbStats, now, start,
            start + new Date(cursor.getFullYear(), cursor.getMonth() + 1, 0).getDate() - 1, '当月截止');
        } else {
          const [winStart, winEnd] = weekWindow(now);
          renderWorkbenchStats(wbStats, now, winStart, winEnd, '本周截止');
        }
      }

      /** Monday-aligned day-serial row starts covering the displayed month. */
      function monthRowStarts(cursor) {
        const first = new Date(cursor.getFullYear(), cursor.getMonth(), 1);
        const firstSerial = localDayOf(first);
        const lastSerial = firstSerial + new Date(cursor.getFullYear(), cursor.getMonth() + 1, 0).getDate() - 1;
        const starts = [];
        for (let s = firstSerial - ((first.getDay() + 6) % 7); s <= lastSerial; s += 7) starts.push(s);
        return starts;
      }

      function renderMonthPanel(now) {
        const cursor = wbMonth || new Date(now.getFullYear(), now.getMonth(), 1);
        const top = el('div', 'ark-tasks-cal-top');
        const prev = btn('ark-tasks-btn ark-tasks-btn-ghost ark-tasks-mprev', '◀');
        const title = el('span', 'ark-tasks-mtitle', `${cursor.getFullYear()} 年 ${cursor.getMonth() + 1} 月`);
        const next = btn('ark-tasks-btn ark-tasks-btn-ghost ark-tasks-mnext', '▶');
        const nowBtn = btn('ark-tasks-btn ark-tasks-btn-ghost ark-tasks-mnow', '本月');
        top.append(prev, title, next, nowBtn);
        const grid = el('div', 'ark-tasks-mgrid');
        const headRow = el('div', 'ark-tasks-mhead');
        for (const name of ['一', '二', '三', '四', '五', '六', '日']) headRow.append(el('span', 'ark-tasks-mwd', name));
        grid.append(headRow);
        const todayDay = localDayOf(now);
        const doneByDay = new Map();
        for (const task of matchingReview()) {
          if (task.status !== 'done') continue;
          const day = dayOfStamp(task.completed_at);
          if (day !== null) doneByDay.set(day, (doneByDay.get(day) || 0) + 1);
        }
        for (const rowStart of monthRowStarts(cursor)) {
          const row = el('div', 'ark-tasks-mrow');
          const cells = el('div', 'ark-tasks-mcells');
          for (let i = 0; i < 7; i++) {
            const day = rowStart + i;
            const d = serialDate(day);
            const cell = el('div', 'ark-tasks-mcell');
            if (d.getUTCMonth() !== cursor.getMonth() || d.getUTCFullYear() !== cursor.getFullYear()) cell.classList.add('ark-tasks-mdim');
            if (day === todayDay) cell.classList.add('ark-tasks-mtoday');
            const cellHead = el('div', 'ark-tasks-mday');
            cellHead.append(String(d.getUTCDate()));
            if (doneByDay.has(day)) cellHead.append(el('span', 'ark-tasks-mdone-count', `✓${doneByDay.get(day)}`));
            cell.append(cellHead);
            cells.append(cell);
          }
          const bars = barsForWindow(matchingReview(), now, rowStart, rowStart + 6, 'month');
          const lanes = packLanes(bars);
          const layer = el('div', 'ark-tasks-mbars');
          const height = renderOverlayBars(layer, bars, 7, lanes, { topOffset: 24, rowHeight: 26 });
          row.style.minHeight = `${Math.max(64, height + 2)}px`; // keep the day strip visible above lane 0
          row.append(cells, layer);
          grid.append(row);
        }
        prev.onclick = () => { wbMonth = new Date(cursor.getFullYear(), cursor.getMonth() - 1, 1); renderMonthPanel(now); renderWorkbenchStatsFor(now); };
        next.onclick = () => { wbMonth = new Date(cursor.getFullYear(), cursor.getMonth() + 1, 1); renderMonthPanel(now); renderWorkbenchStatsFor(now); };
        nowBtn.onclick = () => { wbMonth = null; renderMonthPanel(now); renderWorkbenchStatsFor(now); };
        const monthFirst = localDayOf(new Date(cursor.getFullYear(), cursor.getMonth(), 1));
        const monthLast = monthFirst + new Date(cursor.getFullYear(), cursor.getMonth() + 1, 0).getDate() - 1;
        wbMonthPanel.replaceChildren(top, grid, ...doneListSection(
          doneEntries(day => day >= monthFirst && day <= monthLast),
          '本月完成清单', '当前回顾筛选下本月没有完成记录'));
      }

      /** The review-filtered completions with a parseable machine-local completion
       * day that `match` accepts, newest completion first (the same local-day
       * bucketing the grids above use). */
      function doneEntries(match) {
        const entries = [];
        for (const task of matchingReview()) {
          if (task.status !== 'done') continue;
          const day = dayOfStamp(task.completed_at);
          if (day === null || !match(day)) continue;
          entries.push({ task, day, instant: parseDue(task.completed_at).instant });
        }
        return entries.sort((a, b) => b.instant - a.instant
          || String(a.task.id).localeCompare(String(b.task.id)));
      }

      /** One done-list section (v7 contract): heading with a count pill, then rows
       * of title + tag chips + completion date + open-note entry; an empty scope
       * shows the filtered-empty wording instead. */
      function doneListSection(entries, heading, emptyText) {
        const head = el('div', 'ark-tasks-h2');
        head.append(heading, el('span', 'ark-tasks-h2-pill', `${entries.length} 件`));
        const list = el('div', 'ark-tasks-dlist');
        for (const entry of entries) {
          const item = el('div', 'ark-tasks-ditem');
          const main = el('div', 'ark-tasks-ditem-main');
          main.append(el('b', null, entry.task.title || '(无标题)'));
          const tags = el('div', 'ark-tasks-ditem-tags');
          for (const tag of entry.task.tags || []) tags.append(el('span', 'ark-tasks-tag', tag));
          main.append(tags);
          const open = btn('ark-tasks-btn ark-tasks-btn-ghost ark-tasks-dopen', '打开笔记 ↗');
          open.title = String(entry.task.path);
          open.onclick = () => ctx.openNote(entry.task.path);
          const attach = btn('ark-tasks-btn ark-tasks-btn-ghost ark-tasks-dattach', '挂到聊天');
          attach.setAttribute('aria-label', `把任务「${entry.task.title || entry.task.id}」挂到聊天`);
          attach.onclick = () => ctx.attachToChat({
            kind: 'task',
            id: entry.task.id,
            path: entry.task.path,
            title: entry.task.title,
          });
          item.append(main, el('span', 'ark-tasks-ditem-when', `✓ ${ymd(entry.day)}`), open, attach);
          list.append(item);
        }
        if (!entries.length) list.append(el('div', 'ark-tasks-empty', emptyText));
        return [head, list];
      }

      /** 12 completion heat cards (lv0–lv3 by completed_at month) plus a red dot
       * on months holding currently-overdue deadlines; a click dives into the month.
       * Below the grid: the tag-distribution flow (v7 contract) and the year's done
       * list - both recomputed from the review-filtered completions. */
      function renderYearPanel(now) {
        const year = now.getFullYear();
        const yearDone = doneEntries(day => serialDate(day).getUTCFullYear() === year);
        const doneByMonth = new Map();
        for (const { day } of yearDone) {
          const m = serialDate(day).getUTCMonth();
          doneByMonth.set(m, (doneByMonth.get(m) || 0) + 1);
        }
        const overdueMonths = new Set();
        for (const task of matchingReview()) {
          if (task.status === 'done') continue;
          const day = dayOfStamp(task.due_at);
          if (day === null) continue;
          const d = serialDate(day);
          const state = dueState(task, now);
          if (d.getUTCFullYear() === year && state && state.kind === 'over') overdueMonths.add(d.getUTCMonth());
        }
        const grid = el('div', 'ark-tasks-ygrid');
        for (let m = 0; m < 12; m++) {
          const count = doneByMonth.get(m) || 0;
          const level = count === 0 ? 0 : count <= 2 ? 1 : count <= 5 ? 2 : 3;
          const cell = el('div', `ark-tasks-ycell ark-tasks-ylv${level}`);
          cell.dataset.month = String(m + 1);
          const head = el('div', 'ark-tasks-ym');
          head.append(`${m + 1} 月`);
          if (overdueMonths.has(m)) head.append(el('span', 'ark-tasks-yodot', '●'));
          cell.append(head, el('div', 'ark-tasks-ycnt', String(count)));
          cell.title = `${year} 年 ${m + 1} 月 · 完成 ${count}`;
          cell.onclick = () => {
            wbMonth = new Date(year, m, 1);
            wbTab = 'month';
            applyWorkbenchChrome();
            renderMonthPanel(now);
            renderWorkbenchStatsFor(now);
          };
          grid.append(cell);
        }

        /* 精力流向 · 标签分布: unfiltered = the year's completions by tag; with a tag
         * active = the co-occurrence make-up of those completions (the tag itself
         * excluded), the wording states which scope the numbers describe. */
        const flowHead = el('div', 'ark-tasks-h2');
        const flowNote = el('span', 'ark-tasks-flow-note');
        flowHead.append('精力流向 · 标签分布', flowNote);
        let rows;
        if (reviewFilter.tag === null) {
          rows = countTags(yearDone.flatMap(({ task }) => task.tags || []));
          flowNote.textContent = '当年完成数按标签 · 随搜索重算 · 点击标签名可再筛选';
        } else {
          rows = countTags(yearDone.flatMap(({ task }) => (task.tags || []).filter(tag => tag !== reviewFilter.tag)));
          flowNote.textContent = `含「${reviewFilter.tag}」的 ${yearDone.length} 件完成的标签构成 · 点击标签名切换筛选`;
        }
        const flow = el('div', 'ark-tasks-flow');
        const total = yearDone.length || 1;
        for (const [tag, n] of rows) {
          const row = el('div', 'ark-tasks-frow');
          const name = btn('ark-tasks-flow-name', tag);
          name.onclick = () => {
            reviewFilter.tag = tag;
            renderWorkbench(now);
            showToast(`回顾筛选切到「${tag}」`);
          };
          const track = el('span', 'ark-tasks-flow-track');
          const fill = el('span', 'ark-tasks-flow-fill', String(n));
          fill.style.width = `${Math.round(n / total * 100)}%`;
          track.append(fill);
          row.append(name, track, el('span', 'ark-tasks-flow-n', `${Math.round(n / total * 100)}%`));
          flow.append(row);
        }
        if (!rows.length) {
          flow.append(el('div', 'ark-tasks-flow-empty',
            reviewFilter.tag === null ? '当年完成记录没有标签' : '没有共现标签'));
        }
        const flowBox = el('div', 'ark-tasks-weekwrap'); // same raised frame the overlays use
        flowBox.style.padding = 'var(--ark-space-3)';
        flowBox.append(flow);

        wbYearPanel.replaceChildren(el('div', 'ark-tasks-ytitle', `${year} 年`), grid,
          el('p', 'ark-tasks-legend', '浅→深 = 当月完成件数 · ● = 该月有逾期未完成 · 点击格子进入月视图'),
          flowHead, flowBox, ...doneListSection(yearDone, '完成清单', '当前回顾筛选下本年没有完成记录'));
      }

      /* ------------------------------------------------- manual review notes -- */
      // One transient toast on document.body (the shell has no Notice channel for
      // plugin views); removed again by the mount disposer.
      const toastNode = el('div', 'ark-tasks-toast');
      toastNode.hidden = true;
      document.body.append(toastNode);
      let toastTimer = null;
      function showToast(text) {
        toastNode.textContent = text;
        toastNode.hidden = false;
        if (toastTimer) clearTimeout(toastTimer);
        toastTimer = setTimeout(() => { toastNode.hidden = true; }, 4000);
      }

      async function generateReview(period) {
        wbMsg.textContent = '';
        try {
          // ticket 04's contract: POST /reviews {period} → the generated file's
          // vault-relative path, shown as returned - the data_dir name is configurable,
          // so the view never reassembles a workspace prefix. Ticket oi-02: the active
          // review filter rides along so the exported note matches the screen; with
          // no filter active the payload stays exactly {period}.
          const payload = { period };
          if (reviewFilter.tag !== null) payload.tags = [reviewFilter.tag];
          if (reviewFilter.query) payload.query = reviewFilter.query;
          const result = await ctx.request('/reviews', {
            method: 'POST',
            headers: JSON_HEADERS,
            body: JSON.stringify(payload),
          });
          const rel = result && typeof result.path === 'string' ? result.path : '';
          const names = { week: '周报', month: '月报', year: '年报' };
          showToast(rel
            ? `已生成${names[period]}：${rel}（可撤销快照，可 [[链接]]）`
            : `已触发${names[period]}生成（服务端未返回路径）`);
        } catch (error) {
          if (!disposed) wbMsg.textContent = `生成失败：${error.message}`; // the server's reason, kept visible
        }
      }

      function renderWorkbench(now = new Date()) {
        applyWorkbenchChrome(); // the chrome re-applies the session-local state after each reload
        renderWbFilter(); // chips and the status note follow state B
        renderWorkbenchStatsFor(now);
        renderWeekPanel(now);
        renderMonthPanel(now);
        renderYearPanel(now);
      }

      /* -------------------------------------------------------- create form -- */
      async function createTask() {
        problem.textContent = '';
        try {
          await ctx.request('/tasks', {
            method: 'POST',
            headers: JSON_HEADERS,
            body: JSON.stringify({
              title: createTitle.value,
              start_at: createStart.value || null, // null = no start; the key always rides, like due_at
              due_at: createDue.value || null,
              description: createDesc.value || null,
              tags: parseTagsInput(createTags.value), // array or null; the key always rides
            }),
          });
          createTitle.value = '';
          createStart.value = '';
          createDue.value = '';
          createDesc.value = '';
          createTags.value = '';
          create.hidden = true;
          await load();
        } catch (error) {
          if (!disposed) problem.textContent = `任务创建失败：${error.message}`; // the entered values stay
        }
      }

      newBtn.onclick = () => {
        create.hidden = !create.hidden;
        if (!create.hidden) createTitle.focus();
      };
      createCancel.onclick = () => { create.hidden = true; };
      createSubmit.onclick = createTask;
      create.onkeydown = event => {
        if (event.key === 'Enter' && event.target && event.target.tagName === 'INPUT') {
          event.preventDefault();
          createTask();
        }
      };
      refresh.onclick = () => load();

      /* -------------------------------------------- global Escape / outside click -- */
      const onKeydown = event => {
        if (event.key !== 'Escape') return;
        if (cal.visible()) { cal.hide(); return; } // layered: the calendar closes first
        closeAllEditors();
        create.hidden = true;
      };
      const onClick = event => {
        const target = event.target;
        // Delegated open: any `.ark-tasks-due-input` under the document opens the
        // shared picker, including inputs created by a later re-render that no bind
        // pass ever saw. Clicks inside the open picker keep it; everything else closes.
        const due = target && target.closest ? target.closest('.ark-tasks-due-input') : null;
        if (due) { cal.open(due); return; }
        if (!cal.visible()) return;
        if (cal.holds(target)) return;
        cal.hide();
      };
      document.addEventListener('keydown', onKeydown);
      document.addEventListener('click', onClick, true);

      void load();
      return () => {
        disposed = true;
        refresh.onclick = null;
        newBtn.onclick = null;
        createCancel.onclick = null;
        createSubmit.onclick = null;
        create.onkeydown = null;
        document.removeEventListener('keydown', onKeydown);
        document.removeEventListener('click', onClick, true);
        cal.root.remove(); // the picker lives on document.body, so the disposer reclaims it
        if (toastTimer) clearTimeout(toastTimer);
        toastNode.remove(); // same for the toast node
      };
    },
  });
}
