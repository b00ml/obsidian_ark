"""One service-owned Ark plugin host. Disabled plugins are declaration-only."""

import asyncio
import functools
import importlib.util
import inspect
import json
import os
import re
import sys
import tomllib
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable

import yaml
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from starlette.responses import FileResponse, JSONResponse, Response

from ark_core import contract, history
from ark_core.identity import code_identity
from ark_core.thinking import strip_think_blocks
from ark_core.inprocess import connect_inprocess
from ark_core.paths import PathGuardError, resolve_in_vault
from ark_agent.contracts import JobRerunResponse
from ark_agent.jobs import JobClient
from ark_agent.scheduling import Scheduler
ARK_PLUGIN_VERSION = "0.1"
TRUST_NOTICE = "Enabled plugins run with Ark's process permissions; only enable reviewed code."
SETTINGS_NOTE = "settings.md"
CONTEXT_NOTE = "context.md"
NOTIFICATIONS_NOTE = "notifications.md"
SCHEDULE_NOTE = "scheduler.md"
SETTING_TYPES = ("string", "number", "boolean")


def _tool_error_message(name, text):
    """The tool's own failure text: the SDK reports an anticipated failure as
    `Error executing tool <name>: <text>`; that wrapper is stable, and a plugin caller
    wants what the tool itself said, so the exact prefix comes off."""
    prefix = f"Error executing tool {name}: "
    return text[len(prefix):] if text.startswith(prefix) else text


@functools.cache
def _tasks_keyword_preamble():
    """Runtime Unicode data for the built-in Tasks asset, cached per process."""
    folds, whitespace = {}, []
    for char in map(chr, range(sys.maxunicode + 1)):
        folded = char.casefold()
        if folded != char:
            folds[char] = folded
        if char.isspace():
            whitespace.append(char)
    data = json.dumps({"fold": folds, "whitespace": "".join(whitespace)}, separators=(",", ":"))
    return f"const KEYWORD_UNICODE = {data};\n".encode("utf-8")



@dataclass
class Plugin:
    name: str
    directory: Path
    version: str = ""
    backend: str | None = None
    frontend: str | None = None
    assets: tuple[str, ...] = ()
    #: What this plugin's whole tool group can do, as its `[disclosure]` declared it. Optional:
    #: a plugin that declares none is still disclosed, it just says less about itself.
    disclosure: dict | None = None
    state: str = "disabled"
    error: str | None = None
    settings_declared: bool = False
    context_declared: bool = False
    notifications_declared: bool = False
    disposers: list[Callable] = field(default_factory=list)

    def status(self):
        return {"name": self.name, "version": self.version, "state": self.state, "error": self.error,
                "trusted": True, "settings": self.settings_declared,
                "notifications": self.notifications_declared,
                "view": f"/v1/plugins/{self.name}/assets/{self.frontend}"
                if self.state == "enabled" and self.frontend else None}


def _declared_file(directory: Path, value: str) -> Path:
    target = (directory / value).resolve()
    if not target.is_relative_to(directory.resolve()) or not target.is_file():
        raise ValueError(f"missing or unsafe declared file: {value}")
    return target


def _declaration(key, spec):
    """Validate one declared setting: exactly a type, a matching default and a description."""
    if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]*", key):
        raise ValueError(f"setting name must match [A-Za-z][A-Za-z0-9_-]*: {key!r}")
    if not isinstance(spec, dict) or set(spec) != {"type", "default", "description"}:
        raise ValueError(f"setting {key!r} declares exactly type, default and description")
    if spec["type"] not in SETTING_TYPES:
        raise ValueError(f"setting {key!r} type must be one of {', '.join(SETTING_TYPES)}")
    if not isinstance(spec["description"], str) or not spec["description"].strip():
        raise ValueError(f"setting {key!r} description must be nonempty text")
    declaration = {"key": key, "type": spec["type"], "default": spec["default"],
                   "description": spec["description"]}
    try:
        declaration["default"] = _typed(declaration, spec["default"])
    except ValueError:
        raise ValueError(f"setting {key!r} default does not match its type {spec['type']}") from None
    return declaration


def _typed(declaration, value):
    """The value for a declared setting, refused unless it matches the declared type."""
    if declaration["type"] == "boolean":
        valid = isinstance(value, bool)
    elif declaration["type"] == "number":
        valid = isinstance(value, (int, float)) and not isinstance(value, bool)
    else:
        valid = isinstance(value, str)
    if not valid:
        raise ValueError(f"{declaration['key']} must be {declaration['type']}")
    return value


def _matches(declaration, value):
    """Whether a note's stored value can be used for the declared setting as-is."""
    try:
        _typed(declaration, value)
    except ValueError:
        return False
    return True


def _frontmatter_props(text):
    """Top-level frontmatter of a note as a dict; anything else reads as no properties."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}
    end = next((i for i, line in enumerate(lines[1:], 1) if line.strip() == "---"), None)
    if end is None:
        return {}
    props = yaml.safe_load("\n".join(lines[1:end]))
    return props if isinstance(props, dict) else {}


def notification_records(result):
    """The producer's current notifications, refused unless every record is well shaped:
    exactly an `id` (stable identity for dedup and confirmation), a `body` (display text)
    and a `path` (the openable location, or null when there is nothing to open)."""
    if not isinstance(result, list):
        raise ValueError("the notifications callback must answer with a list of records")
    records, seen = [], set()
    for item in result:
        if not isinstance(item, dict) or set(item) != {"id", "body", "path"}:
            raise ValueError("every notification record is exactly id, body and path")
        if not isinstance(item["id"], str) or not item["id"]:
            raise ValueError("notification id must be nonempty text")
        if not isinstance(item["body"], str) or not item["body"]:
            raise ValueError("notification body must be nonempty text")
        if item["path"] is not None and (not isinstance(item["path"], str) or not item["path"]):
            raise ValueError("notification path must be a vault path or null")
        if item["id"] in seen:
            raise ValueError(f"duplicate notification id: {item['id']}")
        seen.add(item["id"])
        records.append({"id": item["id"], "body": item["body"], "path": item["path"]})
    return records


def channel_records(raw):
    """The records a persisted channel note still parses to; anything hand-damaged reads as
    gone, so what the channel serves and merges always comes from what still parses. The
    first of duplicate ids wins."""
    keep, seen = [], set()
    for record in raw if isinstance(raw, list) else []:
        if (isinstance(record, dict) and set(record) == {"id", "body", "path", "state"}
                and isinstance(record["id"], str) and record["id"]
                and isinstance(record["body"], str) and record["body"]
                and (record["path"] is None or (isinstance(record["path"], str) and record["path"]))
                and record["state"] in ("pending", "confirmed")
                and record["id"] not in seen):
            seen.add(record["id"])
            keep.append(record)
    return keep


def merge_notifications(stored, wanted):
    """The notification channel's one state rule: a pending record survives only while the
    producer still asserts it (the current state no longer supports the others) and its
    body and path follow the producer's current answer, so hand-edited task files show up
    instead of a stale stored text; a confirmed record stays retired whatever is asserted
    again - one confirmation covers its identity forever - and a never-stored id becomes
    pending. Both sides are well formed (`channel_records` / `notification_records`).
    Sorted by id, so an unchanged state compares equal and writes nothing."""
    asserted = {record["id"]: record for record in wanted}
    known = {record["id"] for record in stored}
    merged = [record if record["state"] == "confirmed"
              else {**asserted[record["id"]], "state": "pending"}
              for record in stored
              if record["state"] == "confirmed"
              or (record["state"] == "pending" and record["id"] in asserted)]
    merged += [{"id": record["id"], "body": record["body"], "path": record["path"], "state": "pending"}
               for record in wanted if record["id"] not in known]
    return sorted(merged, key=lambda record: record["id"])


def _channel_note(records):
    """The persisted channel state: one note's frontmatter, nothing else."""
    body = yaml.safe_dump({"notifications": records}, sort_keys=False, allow_unicode=True)
    return f"---\n{body}---\n"


def discover(config) -> list[Plugin]:
    """Read declarations only, including disabled ones; never import plugin code."""
    roots = (Path(__file__).resolve().parents[4] / "plugins", Path.home() / ".ark" / "plugins")
    found: dict[str, Plugin] = {}
    for root in roots:
        for manifest in sorted(root.glob("*/ark-plugin.toml")):
            plugin = Plugin(manifest.parent.name, manifest.parent)
            try:
                data = tomllib.loads(manifest.read_text(encoding="utf-8"))
                name = data["name"]
                if name != plugin.name or not re.fullmatch(r"[a-z][a-z0-9_-]*", name):
                    raise ValueError("manifest name must match its directory and use lowercase letters, digits, - or _")
                plugin.version = data["version"]
                if not isinstance(plugin.version, str) or not re.fullmatch(r"\d+\.\d+\.\d+", plugin.version):
                    raise ValueError("version must be major.minor.patch")
                if data["requires_ark"] != ARK_PLUGIN_VERSION:
                    raise ValueError(f"requires_ark must be {ARK_PLUGIN_VERSION!r}")
                plugin.backend, plugin.frontend = data.get("backend"), data.get("frontend")
                if any(value is not None and (not isinstance(value, str) or not value)
                       for value in (plugin.backend, plugin.frontend)):
                    raise ValueError("backend and frontend entries must be nonempty file paths")
                if not plugin.backend and not plugin.frontend:
                    raise ValueError("declare a backend or frontend entry")
                if plugin.backend:
                    filename, separator, entry = plugin.backend.partition(":")
                    if not separator or entry != "setup":
                        raise ValueError("backend must be a Python file followed by :setup")
                    _declared_file(plugin.directory, filename)
                assets = data.get("assets", [])
                if not isinstance(assets, list) or not all(isinstance(a, str) for a in assets):
                    raise ValueError("assets must be a list of file paths")
                plugin.assets = tuple(dict.fromkeys([*assets, *([plugin.frontend] if plugin.frontend else [])]))
                for asset in plugin.assets:
                    _declared_file(plugin.directory, asset)
                # The optional `[disclosure]` table: what this plugin's group can do, the words
                # and text shapes that should pre-mount it. Validated here, at discovery, so an
                # illegal regex is a manifest error for this plugin rather than a crash later.
                if "disclosure" in data:
                    plugin.disclosure = contract.declaration(data["disclosure"])
            except (KeyError, ValueError, TypeError, OSError, tomllib.TOMLDecodeError) as e:
                plugin.state, plugin.error = "error", str(e)
            if plugin.name in found:
                found[plugin.name].state, found[plugin.name].error = "error", "duplicate plugin name"
            else:
                found[plugin.name] = plugin
    for name in config.plugins_enabled:
        if name not in found:
            found[name] = Plugin(name, Path(), state="error", error="enabled plugin not found")
    return list(found.values())


class PluginVault:
    """Guarded reads and writes inside this plugin's own data directory."""

    def __init__(self, server, name):
        self.server = server
        self.name = name
        self.root = f"{server.config.data_dir}/{name}"

    def _own(self, path: str) -> str:
        """Vault-relative target for `path`; it must stay inside this plugin's directory."""
        root = resolve_in_vault(self.server.config.vault, self.root)
        try:
            target = resolve_in_vault(self.server.config.vault, f"{self.root}/{path}")
        except PathGuardError as e:
            raise ValueError(str(e)) from None
        if not target.is_relative_to(root):
            raise ValueError(f"plugins may only write inside their own data directory: {path}")
        return target.relative_to(self.server.config.vault.resolve()).as_posix()

    def paths(self):
        directory = resolve_in_vault(self.server.config.vault, self.root)
        return [p.relative_to(self.server.config.vault).as_posix() for p in sorted(directory.rglob("*.md"))
                if not any(part.startswith(".") for part in p.relative_to(directory).parts)]

    def relative(self, path):
        """This plugin's own path for a vault-relative `path` inside its directory."""
        try:
            resolved = resolve_in_vault(self.server.config.vault, path)
        except PathGuardError as e:
            raise ValueError(str(e)) from None
        root = resolve_in_vault(self.server.config.vault, self.root)
        if not resolved.is_relative_to(root):
            raise ValueError(f"not inside this plugin's data directory: {path}")
        return resolved.relative_to(root).as_posix()

    async def read(self, path):
        """Read one Markdown note here; `path` is relative to this plugin's directory."""
        rel = self._own(path)
        async with connect_inprocess(self.server) as client:
            result = await client.call_tool("read", {"path": rel})
        if result.is_error:
            raise ValueError(result.content[0].text)
        return result.content[0].text

    async def _commit(self, tool, path, arguments):
        """Run one Core write tool on a path inside this plugin's directory, within the active operation."""
        op_id = history.get_operation_id()
        if not op_id:
            raise ValueError("plugin vault writes run inside a plugin operation, not bare")
        rel = self._own(path)
        async with connect_inprocess(self.server) as client:
            result = await client.call_tool(
                tool, {"host": f"plugin:{self.name}", **arguments, "path": rel},
                meta={"ark/operation": op_id},
            )
        if result.is_error:
            raise ValueError(result.content[0].text)
        return rel

    async def write(self, path, content, mode="create"):
        """Create or overwrite one Markdown note here, within the active operation."""
        return await self._commit("write", path, {"content": content, "mode": mode})

    async def set_props(self, path, props):
        """Set frontmatter keys of one note here; other keys and the body are kept."""
        return await self._commit("set_props", path, {"props": props})


class PluginLLM:
    """One budget-managed model call for plugins, on the service-wide usage tracker.

    It shares the chat model configuration and the serve-composed `UsageTracker` without
    running the Agent loop: the caller gets the reply text and the spend is recorded here.
    """

    def __init__(self, config, tracker, plugin_name):
        self.config, self.tracker, self.plugin_name = config, tracker, plugin_name

    def _session(self) -> str:
        """A standalone plugin request counts as its own session scope; chat turns join theirs."""
        chat = history.get_session_id()
        if chat:
            return chat
        operation = history.get_operation_id() or ""
        return f"plugin:{self.plugin_name}:{operation[:8]}"

    async def complete(self, system: str, prompt: str) -> str:
        session = self._session()
        if not self.config.chat_model:
            raise ValueError("no chat model configured: plugin model calls are refused")
        allowed, reason = self.tracker.check_budget(
            session, self.config.agent_session_tokens, self.config.agent_daily_tokens
        )
        if not allowed:
            raise ValueError(reason)
        import litellm  # keeps no-model startup free of LiteLLM's remote model-price fetch

        try:
            response = await litellm.acompletion(
                model=self.config.chat_model,
                messages=[{"role": "system", "content": system}, {"role": "user", "content": prompt}],
                stream=False,
                api_base=self.config.chat_api_base,
                api_key=None,
                # Only tests shorten the timeout, to avoid waiting 60 seconds for a hung fake model.
                timeout=float(os.environ.get("ARK_PLUGIN_LLM_TIMEOUT_SECONDS", "60")),
            )
        except Exception as e:
            raise ValueError(f"model error: {e}") from e
        usage = response.get("usage") or {}
        self.tracker.add_tokens(session, (usage.get("prompt_tokens") or 0) + (usage.get("completion_tokens") or 0))
        content = response.choices[0].message.content
        if not content:
            raise ValueError("model error: empty response")
        # Plugins get clean text: a reasoning model's `<think>` monologue is the model's
        # thinking, not the answer a plugin asked for (see `ark_core.thinking`).
        return strip_think_blocks(content)


class _ScheduleProgress:
    """One registration's durable handled-through moment under the Git-ignored `.ark/` tree.

    A cursor is runtime bookkeeping, not a user note: it must survive a restart without
    creating a vault snapshot. Existing `scheduler.md` values are imported once when no
    runtime cursor exists; after import the Markdown file is never read or written again.
    """

    def __init__(self, ctx, id):
        self.ctx, self.id = ctx, id
        self.vault = ctx.host.server.config.vault

    def _state_path(self):
        return self.vault / ".ark" / "schedules" / f"{self.ctx.plugin.name}.json"

    def _legacy_path(self):
        return resolve_in_vault(self.vault, f"{self.ctx.vault.root}/{SCHEDULE_NOTE}")

    @staticmethod
    def _moment(value):
        if isinstance(value, datetime):
            moment = value
        elif isinstance(value, str):
            try:
                moment = datetime.fromisoformat(value)
            except ValueError:
                return None
        else:
            return None
        return moment if moment.tzinfo and moment.utcoffset() is not None else None

    async def load(self):
        """Load runtime progress, or import this registration's old Markdown cursor."""
        path = self._state_path()
        if path.exists():
            state = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(state, dict):
                raise ValueError(f"invalid schedule state: {path}")
            if self.id in state:
                stored = self._moment(state[self.id])
                if stored is None:
                    raise ValueError(f"invalid schedule cursor for {self.id!r}: {path}")
                return stored

        # One-time migration preserves a pending catch-up window during upgrade. The old
        # note remains user-owned/tracked as-is, but this process never updates it.
        legacy = self._legacy_path()
        if legacy.is_file():
            value = _frontmatter_props(await self.ctx.vault.read(SCHEDULE_NOTE)).get(self.id)
            stored = self._moment(value)
            if stored is not None:
                await self.save(stored)
                return stored
        return None

    async def save(self, moment):
        """Atomically replace this plugin's runtime cursor file, never a vault note."""
        async with self.ctx.progress_lock:
            path = self._state_path()
            path.parent.mkdir(parents=True, exist_ok=True)
            state = {}
            if path.exists():
                state = json.loads(path.read_text(encoding="utf-8"))
                if not isinstance(state, dict):
                    raise ValueError(f"invalid schedule state: {path}")
            state[self.id] = moment.isoformat()
            temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
            try:
                with temporary.open("x", encoding="utf-8", newline="\n") as stream:
                    json.dump(state, stream, ensure_ascii=False, sort_keys=True)
                    stream.write("\n")
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(temporary, path)
            finally:
                temporary.unlink(missing_ok=True)


class PluginContext:
    def __init__(self, host, plugin):
        self.host, self.plugin = host, plugin
        self.vault = PluginVault(host.server, plugin.name)
        self.llm = PluginLLM(host.server.config, host.usage_tracker, plugin.name)
        self.clock = host.scheduler.clock
        # This plugin's jobs, and only this plugin's: the client stamps and checks the name, so
        # a plugin never passes it and can never read another plugin's job id (ADR 0007).
        self.jobs = JobClient(host.jobs, plugin.name)
        # one plugin, one cursor file: its saves (anchors and handled-through) go one at a time
        self.progress_lock = asyncio.Lock()

    @property
    def readonly(self):
        """The vault's read-only directory prefixes, as `[core] readonly` spells them.

        A plugin that must decide *before* acting whether a path is writable - the gardener drops
        a deletion suggestion under a read-only directory instead of failing the whole batch -
        has no way to ask by trying: the only probe for "may I write here" is a write. So the
        policy is readable here.

        Note the two config lists are stored differently: `[core] ai_exclude` is normalised at
        load time (`ark_core.config.parse_exclude`), `[core] readonly` is kept verbatim - so
        `raw/` still has its trailing slash. A caller comparing prefixes with `ExcludeDirs` must
        normalise this one first; `ai_exclude` is already in the spelling `matches` compares.
        """
        return self.host.server.config.readonly

    @property
    def ai_exclude(self):
        """The vault's AI-invisible directory prefixes (`[core] ai_exclude`)."""
        return self.host.server.config.ai_exclude

    def _retain(self, disposer):
        self.plugin.disposers.append(disposer)
        return disposer

    async def startup(self, callback, *, summary):
        """Run setup's initial vault writes in a plugin operation before registering jobs."""
        return await self._scoped(callback, summary)()

    def _scoped(self, callback, summary):
        """Run one plugin entry as its own `plugin:<name>` operation unless a chat turn owns one.

        In a chat turn the writes join the turn's existing operation and the turn commits them.
        A direct call (plugin HTTP or an external MCP tool call) commits its writes as one
        snapshot when the call ends; a refusal keeps what was already written and says so.
        """
        @functools.wraps(callback)
        async def scoped(*arguments, **keywords):
            if history.get_operation_id() is not None:
                try:
                    result = callback(*arguments, **keywords)
                    return await result if inspect.isawaitable(result) else result
                except ValueError as error:
                    raise ToolError(str(error)) from error
            vault = self.host.server.config.vault
            op_id = str(uuid.uuid4())
            with history.operation_scope(vault, op_id, host=f"plugin:{self.plugin.name}"):
                try:
                    result = callback(*arguments, **keywords)
                    result = await result if inspect.isawaitable(result) else result
                except ValueError as error:
                    finished = history.finish_operation(vault, op_id, summary)
                    if finished["commit"]:
                        raise ToolError(
                            f"{error}; {finished['files']} file(s) written before the failure were committed "
                            f"as snapshot {finished['commit'][:8]} and can be undone, not rolled back"
                        ) from error
                    raise ToolError(str(error)) from error
                except Exception:
                    history.finish_operation(vault, op_id, summary)  # a crash still keeps its writes for undo
                    raise
                history.finish_operation(vault, op_id, summary)
                return result
        return scoped

    def tools(self, name, callback, *, description, side_effect):
        """Register one MCP tool under this plugin's name, with its authoritative side effect.

        `side_effect` is `read`, `vault_write` or `external_write` and is what the host makes
        its confirmation decision from; there is no default, because a plugin that does not
        say what its tool does would otherwise be trusted by omission.
        """
        tool_name = f"{self.plugin.name}_{name}"
        if tool_name in self.host.taken:
            raise ValueError(f"tool name conflict: {tool_name}")
        if side_effect not in contract.SIDE_EFFECTS:
            raise ValueError(
                f"tool {tool_name} must declare side_effect as one of "
                f"{', '.join(contract.SIDE_EFFECTS)}, got {side_effect!r}"
            )
        self.host.server.add_tool(
            self._scoped(callback, tool_name), name=tool_name, description=description,
            annotations=ToolAnnotations(read_only_hint=side_effect == contract.READ),
            meta=contract.contract(side_effect, f"plugin:{self.plugin.name}",
                                   disclosure=self.plugin.disclosure),
        )
        self.host.taken.add(tool_name)

        def dispose():
            if tool_name in self.host.taken:
                self.host.server.remove_tool(tool_name)
                self.host.taken.remove(tool_name)
        return self._retain(dispose)

    def http(self, path, callback, *, method="GET"):
        if not path.startswith("/") or ".." in path.split("/") or path.startswith("/assets"):
            raise ValueError("plugin route must be an absolute path outside /assets")
        key = (self.plugin.name, method.upper(), path)
        if key in self.host.routes:
            raise ValueError(f"HTTP route conflict: {path}")
        self.host.routes[key] = self._scoped(callback, f"{method.upper()} {path}")
        return self._retain(lambda: self.host.routes.pop(key, None))

    async def call_tool(self, name, arguments):
        """Call one tool of the serving registry - a Core tool or a loaded extension's tool -
        inside the calling operation, and return the tool's text result.

        This is the public seam for capabilities beyond this plugin's own data directory:
        the collect plugin fetches an article through the `ark-article` extension and writes
        its summary note outside `<data_dir>/collect/` through the Core `write` tool, both
        via this one method. Writes through a Core write tool join the calling operation
        like `ctx.vault` writes do (the operation id rides the in-process call's metadata);
        extension tools take no context. A failed call - unknown tool, tool error - raises
        a ValueError carrying the tool's own message instead of inventing a result: the
        SDK's stable `Error executing tool <name>: ` wrapper around an anticipated failure
        is stripped, so the caller sees what the tool itself said.

        Every text part is returned, joined by newlines - the same text the model itself
        reads, because `Agent._format_tool_result` joins them the same way. This matters for
        the list-returning Core tools: the SDK gives a list result one text part per row, so
        reading only the first part silently answered a vault query with one note (and raised
        `IndexError` for an empty answer). A plugin that needs the rows parses the joined
        text with `json.JSONDecoder.raw_decode` in a loop; a single-part tool is unchanged.
        """
        if not isinstance(name, str) or not name:
            raise ValueError("call_tool needs a nonempty tool name")
        if not isinstance(arguments, dict):
            raise ValueError("call_tool arguments must be a JSON object")
        op_id = history.get_operation_id()
        if not op_id:
            raise ValueError("plugin tool calls run inside a plugin operation, not bare")
        if name not in {tool.name for tool in await self.host.server.list_tools()}:
            raise ValueError(f"unknown tool: {name}")
        async with connect_inprocess(self.host.server) as client:
            result = await client.call_tool(name, arguments, meta={"ark/operation": op_id})
        text = "\n".join(
            part.text for part in (result.content or []) if isinstance(getattr(part, "text", None), str)
        )
        if result.is_error:
            raise ValueError(_tool_error_message(name, text))
        return text

    def schedule(self, id, expression, callback, *, timezone="UTC", catch_up=False):
        """Register one cron job for this plugin; the returned disposer stops it.

        The job runs inside its own `plugin:<name>` operation unless a chat turn owns one.
        At most one run per registration at a time - a trigger arriving while a run is in
        flight is skipped, not queued - and the first fire is the next matching time after
        registration, never a replay. A failed run is reported in the service log and the
        next trigger still runs.

        With `catch_up` the job also survives downtime: the handled-through moment lives in
        the Git-ignored `.ark/schedules/<plugin>.json` runtime state, with a one-time import
        from existing `scheduler.md` notes. A fresh registration anchors at registration
        time; after a restart one run merges every trigger missed since. Every successful
        run persists its handled-through moment; a graceful stop also settles the exit
        moment unless a run of this registration failed (a failed run settles nothing, so
        the stored moment stays behind the unhandled window). A hard kill replays that
        window once; external side effects are at-least-once, never claimed exactly-once.
        """
        if not callable(callback):
            raise ValueError("schedule callback must be callable")
        progress = _ScheduleProgress(self, id) if catch_up else None

        scoped_callback = self._scoped(callback, f"scheduled {id}")

        async def run():
            # Commit the plugin operation before advancing the external cursor. A crash
            # between these two durable writes may replay idempotent work, never skip it.
            await scoped_callback()
            if progress is not None:
                await progress.save(self.clock())

        return self._retain(self.host.scheduler.register(
            f"{self.plugin.name}:{id}", expression, run,
            timezone=timezone, progress=progress))

    async def context(self, content):
        """Publish this plugin's `context.md` in its own data directory; Core's `resume`
        carries enabled plugins' context files in the standing layer.

        Identical content writes nothing, so a scan or request whose context did not move
        leaves no snapshot. Inside a chat turn or a scheduled run the write joins that
        operation; a bare call (plugin startup) opens its own `plugin:<name>` operation.
        """
        if not isinstance(content, str) or not content.strip():
            raise ValueError("context content must be nonempty text")
        vault, name = self.vault, self.plugin.name
        rel = vault._own(CONTEXT_NOTE)  # the note's vault-relative path, as returned
        self.plugin.context_declared = True

        async def publish():
            path = resolve_in_vault(self.host.server.config.vault, f"{vault.root}/{CONTEXT_NOTE}")
            if path.is_file() and await vault.read(CONTEXT_NOTE) == content:
                return rel  # unchanged: no write, no snapshot
            await vault.write(CONTEXT_NOTE, content, mode="overwrite")
            return rel

        return await self._scoped(publish, f"{name} context")()

    def settings(self, declarations):
        """Declare this plugin's settings once; the host serves GET/PUT /v1/plugins/<name>/settings.

        Values live in the frontmatter of this plugin's own settings note, written through
        Core inside the calling operation, so they are plain Markdown, attributed to
        `plugin:<name>` and undoable like any other plugin write. Reading without the note
        answers every declared key with its default; a note value of the wrong type reads
        as the default too.
        """
        if self.plugin.settings_declared:
            raise ValueError("settings can be declared once per plugin")
        if not isinstance(declarations, dict) or not declarations:
            raise ValueError("settings() takes a nonempty {name: declaration} object")
        declared = {key: _declaration(key, spec) for key, spec in declarations.items()}
        self.plugin.settings_declared = True
        vault = self.vault
        note_path = f"{vault.root}/{SETTINGS_NOTE}"
        note_rel = vault._own(SETTINGS_NOTE)  # the settings note's vault-relative path

        async def state():
            note = None
            props = {}
            if resolve_in_vault(self.host.server.config.vault, note_path).is_file():
                note = note_rel
                props = _frontmatter_props(await vault.read(SETTINGS_NOTE))
            values = {d["key"]: props[d["key"]] if _matches(d, props.get(d["key"])) else d["default"]
                      for d in declared.values()}
            return {"settings": values, "declarations": list(declared.values()), "note": note}

        async def read_settings(request):
            return await state()

        async def save_settings(request):
            try:
                data = await request.json()
            except ValueError:
                raise ValueError("request body must be JSON") from None
            if not isinstance(data, dict):
                raise ValueError("request body must be a JSON object")
            updates = {}
            for key, value in data.items():
                if key not in declared:
                    raise ValueError(f"unknown setting: {key}")
                updates[key] = _typed(declared[key], value)
            existing = None
            if resolve_in_vault(self.host.server.config.vault, note_path).is_file():
                existing = await vault.read(SETTINGS_NOTE)
            props = _frontmatter_props(existing) if existing is not None else {}
            if all(props.get(key) == value for key, value in updates.items()):
                return await state()  # nothing would change, so no write and no snapshot
            if existing is None:
                body = yaml.safe_dump(updates, sort_keys=False, allow_unicode=True)
                await vault.write(SETTINGS_NOTE, f"---\n{body}---\n")
            else:
                await vault.set_props(SETTINGS_NOTE, updates)
            return await state()

        self.http("/settings", read_settings)
        self.http("/settings", save_settings, method="PUT")

    async def notify(self, current):
        """Deliver this plugin's notifications to Obsidian, the only first-version channel.

        `current` is this plugin's async callback answering with the notifications that
        should be in front of the user right now (`notification_records` shape). Calling
        notify runs one delivery round, so the producing plugin drives it from its own scan:
        ids the callback newly asserts become pending, pending ids it no longer asserts are
        invalidated (the current files no longer support them), and confirmed ids stay
        retired - one confirmation covers a stable identity forever, so an unchanged scan
        writes nothing. The pending/confirmed state persists in this plugin's own
        notifications.md as plain Markdown, attributed and undoable like every plugin write;
        a record without a confirmation stays pending and is never recorded as delivered.

        The first call also serves the receiving protocol under the existing Bearer and
        Host/Origin rules: GET /v1/plugins/<name>/notifications answers the pending records
        that still hold at fetch time - the callback is asked again, so the current files
        decide what may be delivered - and POST confirms one id, which keeps the receipt in
        the same note so a service restart or receiver reconnect does not re-deliver it.
        """
        if not callable(current):
            raise ValueError("notify takes the plugin's current-notifications callback")
        name, vault = self.plugin.name, self.vault
        note_path = resolve_in_vault(self.host.server.config.vault, f"{vault.root}/{NOTIFICATIONS_NOTE}")

        async def stored():
            """The persisted records of this plugin's channel note."""
            if not note_path.is_file():
                return []
            raw = _frontmatter_props(await vault.read(NOTIFICATIONS_NOTE)).get("notifications")
            return channel_records(raw)

        async def fetch_pending(request):
            """The pending records that still hold at fetch time, answered with the
            producer's current body and path: the callback is asked again, so the current
            files decide both what may be delivered and what it says."""
            fresh = {record["id"]: record for record in notification_records(await current())}
            pending = sorted((fresh[record["id"]] for record in await stored()
                              if record["state"] == "pending" and record["id"] in fresh),
                             key=lambda record: record["id"])
            return {"notifications": [{key: record[key] for key in ("id", "body", "path")}
                                      for record in pending]}

        async def confirm(request):
            try:
                data = await request.json()
            except ValueError:
                raise ValueError("request body must be JSON") from None
            if not isinstance(data, dict) or not isinstance(data.get("id"), str) or not data["id"]:
                raise ValueError("confirm needs the notification id")
            records = await stored()
            record = next((r for r in records if r["id"] == data["id"]), None)
            if record is None:
                raise ValueError(f"unknown notification: {data['id']}")
            if record["state"] == "confirmed":
                return {"id": record["id"], "state": "confirmed"}  # already retired: no write
            await vault.write(NOTIFICATIONS_NOTE, _channel_note(
                [{**r, "state": "confirmed"} if r is record else r for r in records]),
                mode="overwrite")
            return {"id": record["id"], "state": "confirmed"}

        if not self.plugin.notifications_declared:
            self.plugin.notifications_declared = True
            self.http("/notifications", fetch_pending)
            self.http("/notifications", confirm, method="POST")

        async def round():
            old = await stored()
            merged = merge_notifications(old, notification_records(await current()))
            if merged == old:
                return  # nothing moved: no write, no snapshot
            await vault.write(NOTIFICATIONS_NOTE, _channel_note(merged), mode="overwrite")

        return await self._scoped(round, f"{name} notifications")()


class PluginHost:
    def __init__(self, server, usage_tracker, context_sources, *, clock=None, jobs):
        self.server = server
        self.usage_tracker = usage_tracker
        self.scheduler = Scheduler() if clock is None else Scheduler(clock=clock, sleep=clock.sleep)
        self.context_sources = context_sources
        # The service's one job engine (ADR 0007): `ctx.jobs` is only a view onto it. The runtime
        # owns it, because it is the same object `/v1/jobs` reads and the one the service stops.
        self.jobs = jobs
        self.plugins = discover(server.config)
        self.routes = {}
        self.taken = set()

    async def start(self):
        self.taken = {tool.name for tool in await self.server.list_tools()}
        for plugin in self.plugins:
            if plugin.state == "error" or plugin.name not in self.server.config.plugins_enabled:
                continue
            try:
                if plugin.backend:
                    filename, _, _ = plugin.backend.partition(":")
                    module_name = f"ark_plugin_{plugin.name}"
                    spec = importlib.util.spec_from_file_location(module_name, _declared_file(plugin.directory, filename))
                    module = importlib.util.module_from_spec(spec)
                    sys.modules[module_name] = module
                    plugin.disposers.append(lambda name=module_name: sys.modules.pop(name, None))
                    spec.loader.exec_module(module)
                    result = module.setup(PluginContext(self, plugin))
                    if inspect.isawaitable(result):
                        result = await result
                    if callable(result):
                        plugin.disposers.append(result)
                plugin.state = "enabled"
            except Exception as e:
                plugin.state, plugin.error = "error", str(e)
                await self._dispose(plugin)
                plugin.settings_declared = False  # the failed setup's registration is undone
                plugin.context_declared = False
                plugin.notifications_declared = False
        self.context_sources.set(self._context_entries)

    def report_startup(self):
        """One plain startup line: what was discovered, what runs, what failed to load.

        `ark serve` is a foreground process whose stdout is its service log; the same
        facts are otherwise only served on /v1/plugins, `ark plugins` and the settings
        page, none of which a headless start reads. The line ends with the code identity
        (the git short hash of the source tree, `unknown` when it cannot be determined):
        two retro incidents were misdiagnosed because a long-lived process outlived its
        deployment and nothing said which code it ran.
        """
        enabled = [p.name for p in self.plugins if p.state == "enabled"]
        failed = [f"{p.name} ({p.error})" for p in self.plugins if p.state == "error"]
        print(f"plugins: discovered {len(self.plugins)} {[p.name for p in self.plugins]}, "
              f"enabled {enabled}, failed {failed}, code {code_identity()}", flush=True)

    def _context_entries(self):
        """Vault-relative context files of enabled plugins that publish one, in enable order.

        The `[plugins] enabled` list is the order users see and the order the standing
        layer truncates in, so walk it directly: discovery order follows where a plugin
        directory sits (repo plugins before `~/.ark/plugins`), not how it is enabled.
        Enabled names that failed to load or do not exist are skipped in place, keeping
        the remaining order stable.
        """
        by_name = {plugin.name: plugin for plugin in self.plugins}
        entries = []
        for name in self.server.config.plugins_enabled:
            plugin = by_name.get(name)
            if plugin is None or plugin.state != "enabled" or not plugin.context_declared:
                continue
            path = resolve_in_vault(self.server.config.vault,
                                    f"{self.server.config.data_dir}/{plugin.name}/{CONTEXT_NOTE}")
            if path.is_file():
                entries.append((plugin.name,
                                path.relative_to(self.server.config.vault).as_posix()))
        return entries

    async def _dispose(self, plugin):
        while plugin.disposers:
            disposer = plugin.disposers.pop()
            try:
                result = disposer()
                if inspect.isawaitable(result):
                    await result
            except Exception as e:
                plugin.error = f"{plugin.error or ''}; cleanup: {e}"

    async def stop(self):
        # Jobs first: a queued job must be stopped before the tools it would call are disposed,
        # and a running one must not keep using a plugin whose registrations are already gone.
        if self.jobs is not None:
            await self.jobs.drain()
        await self.scheduler.drain()  # stop new triggers first, then let runs finish
        self.context_sources.set(None)
        for plugin in reversed(self.plugins):
            await self._dispose(plugin)

    def router(self):
        from fastapi import APIRouter, Request
        router = APIRouter(prefix="/v1/plugins")

        @router.get("")
        async def statuses():
            return {"plugins": [p.status() for p in self.plugins], "trust_notice": TRUST_NOTICE}

        @router.get("/{name}/assets/{asset:path}")
        async def asset(name: str, asset: str):
            plugin = next((p for p in self.plugins if p.name == name and p.state == "enabled"), None)
            if plugin is None or asset not in plugin.assets:
                return JSONResponse({"error": "asset not found"}, status_code=404)
            try:
                path = _declared_file(plugin.directory, asset)
            except ValueError:
                return JSONResponse({"error": "asset not found"}, status_code=404)
            if plugin.name == "tasks" and asset == plugin.frontend:
                preamble = await asyncio.to_thread(_tasks_keyword_preamble)
                source = await asyncio.to_thread(path.read_bytes)
                return Response(preamble + source, media_type="text/javascript", headers={"Cache-Control": "no-store"})
            return FileResponse(path, headers={"Cache-Control": "no-store"})

        @router.post("/{name}/jobs/{job_id}/rerun", response_model=JobRerunResponse)
        async def rerun(name: str, job_id: str):
            """Rerun one of *this* plugin's failed or interrupted jobs.

            Rerunning is a state-changing plugin action, so it belongs here and not under
            `/v1/jobs`, which stays the read-only record surface (ADR 0007). It is declared
            before the catch-all dispatch below, and it is the host's own route rather than a
            `ctx.http` registration, because those are literal paths and cannot carry `{job_id}`.

            The ownership check is the job client's, the same one every other plugin read goes
            through: another plugin's id answers `unknown job: <id>` (404-shaped knowledge, never
            "not allowed"), a `succeeded` or unfinished job answers the stated reason, and both
            are 400 with the reason in `error`.
            """
            if self.jobs is None:
                return JSONResponse({"error": "background jobs are not available"}, status_code=404)
            if name not in {p.name for p in self.plugins if p.state == "enabled"}:
                return JSONResponse({"error": "plugin route not found"}, status_code=404)
            try:
                return {"id": JobClient(self.jobs, name).rerun(job_id)}
            except ValueError as e:
                return JSONResponse({"error": str(e)}, status_code=400)

        @router.api_route("/{name}/{path:path}", methods=["GET", "POST", "DELETE", "PATCH", "PUT"])
        async def dispatch(name: str, path: str, request: Request):
            callback = self.routes.get((name, request.method, "/" + path))
            if callback is None:
                return JSONResponse({"error": "plugin route not found"}, status_code=404)
            try:
                result = callback(request)
                return await result if inspect.isawaitable(result) else result
            except (ValueError, ToolError) as e:
                return JSONResponse({"error": str(e)}, status_code=400)
        return router
