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

from typing import Any

META_KEY = "ark"
READ = "read"
VAULT_WRITE = "vault_write"
EXTERNAL_WRITE = "external_write"
SIDE_EFFECTS = (READ, VAULT_WRITE, EXTERNAL_WRITE)
CORE = "core"


def contract(side_effect: str, group: str) -> dict[str, Any]:
    """The `_meta` payload a trusted registry publishes for one tool."""
    if side_effect not in SIDE_EFFECTS:
        raise ValueError(f"side_effect must be one of {', '.join(SIDE_EFFECTS)}, got {side_effect!r}")
    if not group:
        raise ValueError("a tool contract needs a group")
    return {META_KEY: {"side_effect": side_effect, "group": group}}


def parse(meta: Any) -> dict[str, str] | None:
    """The declared `(side_effect, group)` of a tool's `_meta`, or None when it declares none.

    A payload that is malformed or names an unknown side effect reads as "no contract", so a
    caller treats the tool conservatively instead of trusting half of a declaration.
    """
    if not isinstance(meta, dict):
        return None
    declared = meta.get(META_KEY)
    if not isinstance(declared, dict):
        return None
    side_effect, group = declared.get("side_effect"), declared.get("group")
    if side_effect not in SIDE_EFFECTS or not isinstance(group, str) or not group:
        return None
    return {"side_effect": side_effect, "group": group}
