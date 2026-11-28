"""The shared `<think>` block sanitizer for reasoning-model output.

DeepSeek-R1, QwQ and friends sometimes wrap their inner monologue in
`<think>...</think>` right in the reply text. Anything that then parses the
reply — memory extraction's JSON, the checkpoint organiser's JSON, a plugin's
`ctx.llm` text, later compaction — would choke or file the monologue as if it
were the user's knowledge. This module is the one purge they all share; it
lives in Core so the agent layer and Core's own consumers depend on the same
implementation, never two.

Two entry points over one scanner, so they can never disagree:

- `strip_think_blocks(text)`: the whole reply at once.
- `ThinkStreamFilter`: the same logic fed the reply as it streams in
  (`feed` per delta, `finish` at the end of the stream).

Rules: tags are case-insensitive; bodies may span lines; blocks may repeat;
an unclosed `<think>` at the end of the reply is cut off with everything
after it, but the business text before it is always kept. A stray `</think>`
with no open block is noise and is dropped too. Everything else passes
through byte for byte — the function removes blocks, it never reformats the
remaining text (callers already strip() before parsing).
"""

OPEN_TAG = "<think>"
CLOSE_TAG = "</think>"


class ThinkStreamFilter:
    """Incremental `<think>` scrubber: feed it deltas, keep what it returns.

    `feed` returns the business text that may safely be shown or parsed so
    far; a partial tag at a chunk boundary is held back until the next delta
    settles it. `finish` flushes that hold-back; if the stream ended inside a
    think block, everything still held is dropped — an unclosed block's body
    is thinking, not answer. `drain_think` hands out the monologue the
    scanner separated, so a streaming consumer can pass it along its own
    reasoning channel without a second scanner.
    """

    _TEXT, _THINK = 0, 1

    def __init__(self) -> None:
        self._state = self._TEXT
        self._pending = ""  # text held back because it may be the start of a tag
        self._think: list[str] = []  # the monologue, for whoever wants it

    def feed(self, chunk: str) -> str:
        """One delta in, the business text that may be emitted out."""
        if not chunk:
            return ""
        out: list[str] = []
        for char in chunk:
            if self._state == self._TEXT:
                self._text_char(char, out)
            else:
                self._think_char(char)
        return "".join(out)

    def finish(self) -> str:
        """The stream is over: flush what is definitely business text, drop an open block."""
        held, self._pending = self._pending, ""
        if self._state == self._THINK:
            if held:
                self._think.append(held)  # a partial close tag inside an unclosed block is monologue
            return ""
        return held

    def drain_think(self) -> str:
        """The monologue collected since the last drain; the buffer empties."""
        drained, self._think = "".join(self._think), []
        return drained

    # ------------------------------------------------------------------ internals

    def _text_char(self, char: str, out: list[str]) -> None:
        candidate = self._pending + char
        lowered = candidate.lower()
        if lowered == OPEN_TAG:
            self._state = self._THINK
            self._pending = ""
            return
        if lowered == CLOSE_TAG:
            self._pending = ""  # a stray close is noise; stay in text
            return
        if OPEN_TAG.startswith(lowered) or CLOSE_TAG.startswith(lowered):
            self._pending = candidate  # may still become a tag; hold it back
            return
        out.append(self._pending)
        self._pending = char if char == "<" else ""
        if char != "<":
            out.append(char)

    def _think_char(self, char: str) -> None:
        candidate = self._pending + char
        lowered = candidate.lower()
        if lowered == CLOSE_TAG:
            self._state = self._TEXT
            self._pending = ""
            return
        if CLOSE_TAG.startswith(lowered):
            self._pending = candidate
            return
        if self._pending:  # a partial close tag that never completed: monologue after all
            self._think.append(self._pending)
        if char != "<":
            self._think.append(char)
        self._pending = char if char == "<" else ""  # everything else is think content


def strip_think_blocks(text: str) -> str:
    """One reply, whole: the `<think>` blocks removed, the rest verbatim."""
    scrubber = ThinkStreamFilter()
    return scrubber.feed(text) + scrubber.finish()
