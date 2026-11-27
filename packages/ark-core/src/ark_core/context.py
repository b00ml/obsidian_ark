"""Two-layer context: the standing layer `resume` carries, and the on-demand layer `recall`.

The standing layer holds only `confirmed` memory plus the chosen thread checkpoint, then the
enabled plugins' `context.md` files within whatever budget is left; `inferred` entries reach
a host only through `recall`, marked as unconfirmed. Token counts are estimated from
characters (no tokenizer): a CJK character is 1 token, anything else 4 characters per token.
The estimate decides truncation only, never billing.
"""

import math
import re
from typing import Any, Callable

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from ark_core import contract
from ark_core.config import Config
from ark_core.index import Index
from ark_core.memory import MemoryIndex, _parse

CJK = re.compile("[　-ヿ㐀-䶿一-鿿가-힯＀-￯]")
INFERRED_MARK = "[推测，未确认]"
CANDIDATES = 50  # hits fetched per side before the budget cuts them


class ContextSources:
    """The enabled plugins' context files, provided by the serving host.

    Core never loads plugin code or understands task state: it calls the provider at resume
    time, reads the named files and budgets them like any standing-layer text.
    """

    def __init__(self):
        self._provider: Callable[[], list[tuple[str, str]]] | None = None

    def set(self, provider: Callable[[], list[tuple[str, str]]] | None) -> None:
        self._provider = provider

    def entries(self) -> list[tuple[str, str]]:
        return list(self._provider()) if self._provider else []


def estimate_tokens(text: str) -> int:
    cjk = len(CJK.findall(text))
    return cjk + math.ceil((len(text) - cjk) / 4)


def truncate(text: str, tokens: int) -> str:
    """The longest prefix of `text` that, ending in an ellipsis, fits `tokens`; `text` itself if it already fits."""
    if estimate_tokens(text) <= tokens:
        return text
    cut = len(text)
    while cut > 0 and estimate_tokens(text[:cut].rstrip() + "…") > tokens:
        cut -= 1
    return text[:cut].rstrip() + "…"


def _fit(items: list[tuple[str, str]], budget: int) -> tuple[list[str], bool]:
    """Keep leading (head, body) items within `budget` tokens.

    The first item that does not fit has its body cut and ends the list. A head is never cut:
    an item whose head alone does not fit is dropped.
    """
    kept, left = [], budget
    for head, body in items:
        cost = estimate_tokens(head + body)
        if cost <= left:
            kept.append(head + body)
            left -= cost
            continue
        room = left - estimate_tokens(head)
        if room > 0:
            kept.append(head + truncate(body, room))
        return kept, True
    return kept, False


def with_memory(config: Config, resumed: dict[str, Any], budget: int,
                plugin_entries: list[tuple[str, str]]) -> dict[str, Any]:
    """Add the confirmed memory to a `resume` result, fitted to `budget`: memory is cut first, the
    checkpoint second, and enabled plugins' context files get whatever is left, in enable order."""
    if budget < 1:
        raise ToolError(f"budget must be at least 1, got {budget}")
    hits = MemoryIndex(config.vault).search("", "confirmed", None, 10_000)
    entries = [{"id": h["id"], "kind": h["kind"], "text": _parse(h["content"])[1]} for h in hits]
    state = resumed.get("state")
    pending = resumed.get("pending") or []
    candidates = resumed.get("candidates") or []
    sections = list(state.items()) if state else []
    patches = [(p, name, text) for p, update in enumerate(pending) for name, text in update["state_patch"].items()]
    thread_texts = [text for _, text in sections] + [text for _, _, text in patches]
    candidate_costs = [estimate_tokens(c["slug"] + c["title"]) for c in candidates]
    thread_cost = sum(map(estimate_tokens, thread_texts)) + sum(candidate_costs)
    cut: list[str] = []

    texts, memory_cut = _fit([("", e["text"]) for e in entries], max(0, budget - thread_cost))
    if memory_cut:
        cut.append("memory")
    kept = [{**e, "text": t} for e, t in zip(entries, texts)]
    thread_cut = thread_cost > budget
    fitted: list[str] = []
    shown = 0
    if thread_cut:
        # The checkpoint side: the thread list (only present without a chosen thread) first, then the state and pending updates in order.
        shown, left = 0, budget
        while shown < len(candidates) and candidate_costs[shown] <= left:
            left -= candidate_costs[shown]
            shown += 1
        candidates = candidates[:shown]
        fitted, _ = _fit([("", text) for text in thread_texts], left)
        fitted += [""] * (len(thread_texts) - len(fitted))
        if state:
            state = {name: fitted[i] for i, (name, _) in enumerate(sections)}
        rest = iter(fitted[len(sections):])
        pending = [{**update, "state_patch": dict.fromkeys(update["state_patch"])} for update in pending]
        for p, name, _ in patches:
            pending[p]["state_patch"][name] = next(rest)
        cut.append("thread")
    if thread_cut:
        used = (sum(map(estimate_tokens, texts)) + sum(map(estimate_tokens, fitted))
                + sum(candidate_costs[:shown]))
    else:
        used = (sum(map(estimate_tokens, texts)) + thread_cost)
    plugins: list[dict[str, str]] = []
    plugin_cut = False
    if plugin_entries:
        contexts = []
        for name, rel in plugin_entries:
            try:
                contexts.append((name, (config.vault / rel).read_text(encoding="utf-8")))
            except OSError:
                continue  # vanished between listing and reading
        plugin_texts, plugin_cut = _fit([(f"[{name}]\n", text) for name, text in contexts],
                                        max(0, budget - used))
        plugins = [{"name": name, "text": t} for (name, _), t in zip(contexts, plugin_texts)]
        if plugin_cut:
            cut.append("plugins")
    return {**resumed, "state": state, "pending": pending, "candidates": candidates, "memory": kept,
            "plugins": plugins, "truncated": cut}


def register(mcp: MCPServer, config: Config) -> None:
    notes = Index(config.vault, config.ai_exclude)
    memories = MemoryIndex(config.vault)

    @mcp.tool(meta=contract.contract(contract.READ, contract.CORE))
    def recall(query: str, budget: int = 4000) -> dict[str, Any]:
        """Remember what the user has already told you, or find the notes that say it.

        Two sources in one answer: long-term memory (preferences, background, standing
        decisions; `inferred` entries are unconfirmed and start with [推测，未确认]) and the
        notes matching the query, with the same field-weighted matching as `search`. Use this
        instead of `search` when the question is about the user rather than their notes, and
        `search` alone when you only need note paths and snippets. Each result names its source
        (memory id or note path) and status; note results carry `related_links`, up to a few
        one-hop link pointers (path, title, direction) for the top hits, and the same `summary`
        and `section` breadcrumb `search` reports — read the section with `read(range=...)`.
        Read-only. The two sides get half the `budget` each (estimated tokens), and one side's
        unused share goes to the other. `truncated` is true when results were cut to fit.
        """
        if not query.strip():
            raise ToolError("query is empty")
        if budget < 1:
            raise ToolError(f"budget must be at least 1, got {budget}")
        found = []
        for h in memories.search(query, None, None, CANDIDATES):
            mark = f"{INFERRED_MARK} " if h["status"] == "inferred" else ""
            found.append({"source": "memory", "id": h["id"], "status": h["status"], "kind": h["kind"], "mark": mark, "text": _parse(h["content"])[1]})
        mentions = [
            {"source": "note", "path": h["path"], "status": "note", "title": h["title"], "mark": "",
             "text": h["snippet"], "summary": h["summary"], "section": h["section"],
             "related_links": h["related_links"]}
            for h in notes.search(query, CANDIDATES)
        ]
        memory_cost = sum(estimate_tokens(r["mark"] + r["text"]) for r in found)
        note_cost = sum(estimate_tokens(r["mark"] + r["text"]) for r in mentions)
        half = budget // 2
        if memory_cost <= half:
            memory_budget, note_budget = memory_cost, budget - memory_cost
        elif note_cost <= budget - half:
            memory_budget, note_budget = budget - note_cost, note_cost
        else:
            memory_budget, note_budget = half, budget - half
        results, cut = [], False
        for rows, share in ((found, memory_budget), (mentions, note_budget)):
            texts, side_cut = _fit([(r["mark"], r["text"]) for r in rows], share)
            results += [{k: v for k, v in r.items() if k != "mark"} | {"text": t} for r, t in zip(rows, texts)]
            cut = cut or side_cut
        return {"results": results, "truncated": cut}
