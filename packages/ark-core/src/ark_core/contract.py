"""The authoritative tool contract: what a tool may do, and which group it belongs to.

The trusted registry is the only source of truth: Core's own tools, the known-extension
registry in `ark_core.extensions`, and the Ark plugin registration API (`ctx.tools`). Each
of them stamps every tool it publishes with its `side_effect` and `group` in the MCP tool's
`_meta.ark`, so one registry answer drives confirmation, read-only concurrency and tool
group disclosure.

`side_effect` is exactly one of:

- `read`: reads vault or outside data, writes nothing, safe to repeat.
- `vault_write`: writes the vault; undoable through the operation's Git snapshot.
- `external_write`: changes something outside the vault (an outside service, or a stateful
  job started on this machine), or the effect is unknown.

`group` names where the tool comes from: `core`, `ext:<name>` (a built-in collect extension)
or `plugin:<name>` (an Ark plugin). The agent adds `mcp:<server>` for user-configured
external MCP servers, whose self-declared metadata is never trusted.
"""

from __future__ import annotations

import re
from typing import Any

META_KEY = "ark"
READ = "read"
VAULT_WRITE = "vault_write"
EXTERNAL_WRITE = "external_write"
SIDE_EFFECTS = (READ, VAULT_WRITE, EXTERNAL_WRITE)
CORE = "core"
#: The keys a group-level disclosure may carry, all optional except `capability`.
#: `on_demand` is the publisher saying "this group must never mount by default, not even on a
#: vault small enough that nothing is hidden" — the choice belongs to whoever publishes the
#: tools, so the agent never has to know a publisher by name.
DISCLOSURE_KEYS = ("capability", "keywords", "patterns", "on_demand")


def declaration(value: Any) -> dict[str, Any]:
    """One group-level disclosure, validated and normalised, or a `ValueError` naming the problem.

    A disclosure is what the model reads to decide whether a hidden tool group is worth opening:
    one sentence, the words that should pre-mount it, and optionally the text shapes that should.
    It is declared by the trusted side only (the extension registry, a plugin manifest) — an
    external `mcp.json` server's own metadata is never passed through here.
    """
    if not isinstance(value, dict):
        raise ValueError(f"disclosure must be a table, got {type(value).__name__}")
    unknown = set(value) - set(DISCLOSURE_KEYS)
    if unknown:
        raise ValueError(f"disclosure declares unknown key(s): {', '.join(sorted(unknown))}")
    capability = value.get("capability")
    if not isinstance(capability, str) or not capability.strip():
        raise ValueError("disclosure.capability must be nonempty text")
    keywords = _strings(value.get("keywords"), "disclosure.keywords", required=True)
    patterns = _strings(value.get("patterns"), "disclosure.patterns", required=False)
    for pattern in patterns:
        try:
            re.compile(pattern)
        except re.error as error:
            raise ValueError(f"disclosure.patterns has an illegal regex {pattern!r}: {error}") from None
    on_demand = value.get("on_demand", False)
    if not isinstance(on_demand, bool):
        raise ValueError("disclosure.on_demand must be a boolean")
    return {"capability": capability.strip(), "keywords": keywords, "patterns": patterns,
            "on_demand": on_demand}


def _strings(value: Any, name: str, *, required: bool) -> tuple[str, ...]:
    """A list of nonempty strings, kept in declaration order; an absent optional list is empty.

    A tuple is accepted too: a declaration read back from a normalized one is the same declaration.
    """
    if value is None and not required:
        return ()
    if not isinstance(value, (list, tuple)):
        raise ValueError(f"{name} must be a list of strings")
    if required and not value:
        raise ValueError(f"{name} must not be empty")
    for item in value:
        if not isinstance(item, str) or not item.strip():
            raise ValueError(f"{name} must hold nonempty strings")
    return tuple(item.strip() for item in value)


def contract(side_effect: str, group: str, *, disclosure: Any = None) -> dict[str, Any]:
    """The `_meta` payload a trusted registry publishes for one tool.

    `disclosure` is optional and carries what the whole group can do. Every tool of a group
    publishes the same group-level declaration, so a host that sees any one of them knows it.
    """
    if side_effect not in SIDE_EFFECTS:
        raise ValueError(f"side_effect must be one of {', '.join(SIDE_EFFECTS)}, got {side_effect!r}")
    if not group:
        raise ValueError("a tool contract needs a group")
    declared: dict[str, Any] = {META_KEY: {"side_effect": side_effect, "group": group}}
    if disclosure is not None:
        declared[META_KEY]["disclosure"] = declaration(disclosure)
    return declared


def parse(meta: Any) -> dict[str, Any] | None:
    """The declared `(side_effect, group)` of a tool's `_meta`, plus its `disclosure` if it made one.

    A payload that is malformed or names an unknown side effect reads as "no contract", so a
    caller treats the tool conservatively instead of trusting half of a declaration. A
    `disclosure` that does not validate does the same: half a declaration is never handed on.
    """
    if not isinstance(meta, dict):
        return None
    declared = meta.get(META_KEY)
    if not isinstance(declared, dict):
        return None
    side_effect, group = declared.get("side_effect"), declared.get("group")
    if side_effect not in SIDE_EFFECTS or not isinstance(group, str) or not group:
        return None
    parsed: dict[str, Any] = {"side_effect": side_effect, "group": group}
    if "disclosure" in declared:
        try:
            parsed["disclosure"] = declaration(declared["disclosure"])
        except ValueError:
            return None
    return parsed
