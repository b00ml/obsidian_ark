"""One service-owned Ark plugin host. Disabled plugins are declaration-only."""

import functools
import importlib.util
import inspect
import os
import re
import sys
import tomllib
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from starlette.responses import FileResponse, JSONResponse

from ark_core import history
from ark_core.inprocess import connect_inprocess
from ark_core.paths import PathGuardError, resolve_in_vault

ARK_PLUGIN_VERSION = "0.1"
TRUST_NOTICE = "Enabled plugins run with Ark's process permissions; only enable reviewed code."


@dataclass
class Plugin:
    name: str
    directory: Path
    version: str = ""
    backend: str | None = None
    frontend: str | None = None
    assets: tuple[str, ...] = ()
    state: str = "disabled"
    error: str | None = None
    disposers: list[Callable] = field(default_factory=list)

    def status(self):
        return {"name": self.name, "version": self.version, "state": self.state, "error": self.error,
                "trusted": True, "view": f"/v1/plugins/{self.name}/assets/{self.frontend}"
                if self.state == "enabled" and self.frontend else None}


def _declared_file(directory: Path, value: str) -> Path:
    target = (directory / value).resolve()
    if not target.is_relative_to(directory.resolve()) or not target.is_file():
        raise ValueError(f"missing or unsafe declared file: {value}")
    return target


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

    async def read(self, path):
        async with connect_inprocess(self.server) as client:
            result = await client.call_tool("read", {"path": path})
        if result.is_error:
            raise ValueError(result.content[0].text)
        return result.content[0].text

    async def write(self, path, content):
        """Create one Markdown note inside this plugin's directory, within the active operation."""
        op_id = history.get_operation_id()
        if not op_id:
            raise ValueError("plugin vault writes run inside a plugin operation, not bare")
        rel = self._own(path)
        async with connect_inprocess(self.server) as client:
            result = await client.call_tool(
                "write", {"path": rel, "content": content, "mode": "create", "host": f"plugin:{self.name}"},
                meta={"ark/operation": op_id},
            )
        if result.is_error:
            raise ValueError(result.content[0].text)
        return rel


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
        if self.config.agent_session_tokens is None and self.config.agent_daily_tokens is None:
            raise ValueError("no [budget.agent] configured: plugin model calls are refused")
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
        return content


class PluginContext:
    def __init__(self, host, plugin):
        self.host, self.plugin = host, plugin
        self.vault = PluginVault(host.server, plugin.name)
        self.llm = PluginLLM(host.server.config, host.usage_tracker, plugin.name)

    def _retain(self, disposer):
        self.plugin.disposers.append(disposer)
        return disposer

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

    def tools(self, name, callback, *, description, readonly=False):
        tool_name = f"{self.plugin.name}_{name}"
        if tool_name in self.host.taken:
            raise ValueError(f"tool name conflict: {tool_name}")
        self.host.server.add_tool(self._scoped(callback, tool_name), name=tool_name, description=description,
                                  annotations=ToolAnnotations(read_only_hint=readonly))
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


class PluginHost:
    def __init__(self, server, usage_tracker):
        self.server = server
        self.usage_tracker = usage_tracker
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
                return FileResponse(_declared_file(plugin.directory, asset))
            except ValueError:
                return JSONResponse({"error": "asset not found"}, status_code=404)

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
