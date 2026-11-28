"""`ark.toml` loading."""

import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from ark_core.init import read_token
from ark_core.paths import PathGuardError, resolve_in_vault

DEFAULT_LISTEN = "127.0.0.1:8650"
DEFAULT_TRACE = "summary"
TRACE_MODES = ("off", "summary", "full")
# Measured on a real vault: a mean trace is 38KB (p50 25KB, max 225KB) and the busiest day held
# 22 turns, so 500 traces is about three weeks of the heaviest usage at ~19MB - enough to look
# back through a regression without the directory growing without bound.
DEFAULT_TRACE_KEEP_LAST = 500
# A collect extension that has not answered its handshake by then is reported as timed out and
# skipped, so a hung child cannot hold the service's start. Generous enough for a cold import of
# the Bilibili client on a slow machine.
DEFAULT_EXTENSION_START_TIMEOUT = 60.0


class ExcludeDirs(tuple):
    """The `[core] ai_exclude` directory prefixes, compared the way a vault path is written.

    A prefix selects a directory and everything under it, and nothing whose name merely starts
    with the same characters: `私人` excludes `私人/日记.md` but not `私人档案.md`. Comparison is
    case-insensitive and separator-normalized, because the same directory arrives spelled `私人\\`
    on one machine and `私人/` on another, and Windows cannot tell `RAW` from `raw` either.
    """

    def __new__(cls, prefixes: tuple[str, ...] = ()):
        return super().__new__(cls, prefixes)

    def matches(self, path: str) -> bool:
        """Whether a vault-relative note path falls under any excluded directory."""
        candidate = _normalize(path)
        return any(candidate == prefix or candidate.startswith(prefix + "/") for prefix in self)

    def __bool__(self) -> bool:
        return len(self) > 0


def _normalize(path: str) -> str:
    """A path in the one spelling prefixes are compared in."""
    return path.strip().strip("/").replace("\\", "/").casefold()


def parse_exclude(value: object, path: Path) -> ExcludeDirs:
    """Validate `[core] ai_exclude` into prefixes, refusing what cannot be a vault directory.

    Each entry must be a non-empty string naming a directory inside the vault. An absolute path,
    an escape (`..`), a hidden segment or Ark's own `ark/` / `ark.toml` is refused at load time,
    where the message can name the entry, rather than silently excluding nothing at run time.
    """
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise ConfigError(
            f'{path}: [core] ai_exclude must be a list of vault-relative directory prefixes, '
            f'e.g. ["私人", "日记/账本"]'
        )
    prefixes: list[str] = []
    for item in value:
        stripped = item.strip()
        if not stripped:
            raise ConfigError(f"{path}: [core] ai_exclude entries must not be empty")
        parts = [part for part in _normalize(stripped).split("/") if part]
        if stripped.startswith(("/", "\\")) or ":" in stripped.split("/")[0]:
            raise ConfigError(f"{path}: [core] ai_exclude entry must be vault-relative, got {item!r}")
        if not parts or ".." in parts or any(part.startswith(".") for part in parts):
            raise ConfigError(
                f"{path}: [core] ai_exclude entry must name a directory inside the vault, "
                f"never Ark's own state or a parent, got {item!r}"
            )
        if parts[0] == "ark" or parts[0] == "ark.toml":
            raise ConfigError(
                f"{path}: [core] ai_exclude cannot cover Ark's own state directory, got {item!r}"
            )
        prefix = "/".join(parts)
        if prefix not in prefixes:
            prefixes.append(prefix)
    return ExcludeDirs(tuple(prefixes))


@dataclass(frozen=True)
class ModelFallback:
    """One entry of `[model] fallbacks`: a model the serving tier may hand the step to.

    `api_base` is None when the fallback is a bare model name served from the
    chat model's own endpoint. The failover itself is a later ticket; loading
    and validating the list belongs to the config, so a bad entry is refused
    here where the message can name it.
    """

    model: str
    api_base: str | None = None


@dataclass(frozen=True)
class Config:
    vault: Path
    readonly: tuple[str, ...]
    host: str
    port: int
    token: str | None = None
    allowed_hosts: tuple[str, ...] = ()
    extensions: tuple[str, ...] = ()
    extension_start_timeout_seconds: float = DEFAULT_EXTENSION_START_TIMEOUT
    extract_model: str | None = None
    extract_api_base: str | None = None
    extract_daily_tokens: int | None = None
    chat_model: str | None = None
    chat_api_base: str | None = None
    fast_model: str | None = None
    fast_api_base: str | None = None
    deep_model: str | None = None
    deep_api_base: str | None = None
    #: `[model] fallbacks`, in the order the caller would try them.
    model_fallbacks: tuple[ModelFallback, ...] = ()
    #: `[model] context_window`: the model's window, for the water-level decisions built on it.
    model_context_window: int | None = None
    #: `[model] deep_reasoning_effort`, passed upstream only when the deep tier actually serves.
    deep_reasoning_effort: str | None = None
    agent_session_tokens: int | None = None
    agent_daily_tokens: int | None = None
    auto_approve: tuple[str, ...] = ()
    trace_mode: str = DEFAULT_TRACE
    plugins_enabled: tuple[str, ...] = ()
    data_dir: str = "Ark 工作区"
    agent_standing_budget: int | None = None
    agent_tool_disclosure_threshold: int | None = None
    agent_keep_recent_steps: int | None = None
    agent_fold_char_threshold: int | None = None
    agent_max_tool_result_chars: int | None = None
    core_trace_keep_last: int = DEFAULT_TRACE_KEEP_LAST
    agent_tool_timeout_seconds: float | None = None
    agent_max_steps: int | None = None
    agent_empty_search_threshold: int | None = None
    #: `[agent] compact_threshold_ratio`: how full the model's window may get before the early
    #: turns are compressed; unset means the agent's own default.
    agent_compact_threshold_ratio: float | None = None
    #: Vault-relative directory prefixes whose notes the AI must never discover (`[core] ai_exclude`).
    ai_exclude: ExcludeDirs = field(default_factory=ExcludeDirs)


class ConfigError(Exception):
    """`ark.toml` is missing or unusable; the message says what to fix."""


def _parse_fallbacks(value: object, path: Path) -> tuple[ModelFallback, ...]:
    """`[model] fallbacks`: model names or `{model, api_base?}` tables, in order."""
    if not isinstance(value, list):
        raise ConfigError(f"{path}: [model] fallbacks must be a list of model names or {{model, api_base}} tables")
    entries: list[ModelFallback] = []
    for item in value:
        if isinstance(item, str):
            if not item.strip():
                raise ConfigError(f"{path}: [model] fallbacks entries must not be empty")
            entries.append(ModelFallback(model=item))
            continue
        if not isinstance(item, dict):
            raise ConfigError(
                f"{path}: [model] fallbacks entry must be a model name or a {{model, api_base}} table, got {item!r}"
            )
        name = item.get("model")
        api_base = item.get("api_base")
        if not isinstance(name, str) or not name.strip():
            raise ConfigError(
                f"{path}: [model] fallbacks entry must be a model name or a {{model, api_base}} table, got {item!r}"
            )
        if api_base is not None and not isinstance(api_base, str):
            raise ConfigError(f"{path}: [model] fallbacks entry's api_base must be a string, got {api_base!r}")
        entries.append(ModelFallback(model=name, api_base=api_base))
    return tuple(entries)


def _positive(table: dict, key: str, path: Path, table_name: str) -> int | None:
    """A positive whole number from `table[key]`, or None when the key is absent.

    `bool` is rejected even though it is an `int` subclass: `keep_recent_steps = true` reads
    like a setting but would mean "1".
    """
    value = table.get(key)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ConfigError(f"{path}: {table_name} {key} must be a positive whole number, got {value!r}")
    return value


def load_config(path: Path) -> Config:
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ConfigError(f"no config at {path}; run `ark init` in the vault first") from None
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as e:
        raise ConfigError(f"cannot read {path}: {e}") from e
    core = data.get("core", {})
    listen = core.get("listen", DEFAULT_LISTEN)
    host, _, port = str(listen).rpartition(":")
    if not host or not port.isdecimal() or not 0 < int(port) < 65536:
        raise ConfigError(f"{path}: [core] listen must look like 127.0.0.1:8650, got {listen!r}")
    if not isinstance(data.get("vault"), str):
        raise ConfigError(f'{path}: set `vault = "."` (the vault directory, relative to this file)')
    vault = (path.parent / data["vault"]).resolve()
    model = data.get("model", {})
    budget = data.get("budget", {})
    extract_daily = budget.get("extract", {}).get("daily_tokens")
    if extract_daily is not None and (isinstance(extract_daily, bool) or not isinstance(extract_daily, int) or extract_daily < 1):
        raise ConfigError(f"{path}: [budget.extract] daily_tokens must be a positive whole number, got {extract_daily!r}")
    agent_budget = budget.get("agent", {})
    agent_session = agent_budget.get("session_tokens")
    agent_daily = agent_budget.get("daily_tokens")
    if agent_session is not None and (isinstance(agent_session, bool) or not isinstance(agent_session, int) or agent_session < 1):
        raise ConfigError(f"{path}: [budget.agent] session_tokens must be a positive whole number, got {agent_session!r}")
    if agent_daily is not None and (isinstance(agent_daily, bool) or not isinstance(agent_daily, int) or agent_daily < 1):
        raise ConfigError(f"{path}: [budget.agent] daily_tokens must be a positive whole number, got {agent_daily!r}")
    for key in ("extract", "extract_api_base", "chat", "chat_api_base", "fast", "fast_api_base", "deep", "deep_api_base", "deep_reasoning_effort"):
        if key in model and not isinstance(model[key], str):
            raise ConfigError(f"{path}: [model] {key} must be a string")
    fallbacks = _parse_fallbacks(model.get("fallbacks", []), path)
    context_window = _positive(model, "context_window", path, "[model]")
    extensions = core.get("extensions", [])
    if not isinstance(extensions, list) or not all(isinstance(x, str) for x in extensions):
        raise ConfigError(f'{path}: [core] extensions must be a list of names, e.g. ["ark-bili", "ark-article"]')
    ai_exclude = parse_exclude(core.get("ai_exclude", []), path)
    start_timeout = core.get("extension_start_timeout_seconds", DEFAULT_EXTENSION_START_TIMEOUT)
    if isinstance(start_timeout, bool) or not isinstance(start_timeout, (int, float)) or start_timeout <= 0:
        raise ConfigError(
            f"{path}: [core] extension_start_timeout_seconds must be a positive number of seconds, "
            f"got {start_timeout!r}"
        )
    auto_approve = data.get("actions", {}).get("auto_approve", [])
    if not isinstance(auto_approve, list) or not all(isinstance(x, str) for x in auto_approve):
        raise ConfigError(f'{path}: [actions] auto_approve must be a list of tool name patterns, e.g. ["mcp__obsidian__read_*"]')
    trace_mode = core.get("trace", DEFAULT_TRACE)
    if trace_mode not in TRACE_MODES:
        raise ConfigError(f"{path}: [core] trace must be one of {', '.join(TRACE_MODES)}, got {trace_mode!r}")
    plugins = data.get("plugins", {})
    if not isinstance(plugins, dict):
        raise ConfigError(f"{path}: plugins must be a table")
    enabled = plugins.get("enabled", [])
    if not isinstance(enabled, list) or not all(isinstance(name, str) and name for name in enabled):
        raise ConfigError(f"{path}: [plugins] enabled must be a list of plugin names")
    data_dir = plugins.get("data_dir", "Ark 工作区")
    agent = data.get("agent", {})
    if not isinstance(agent, dict):
        raise ConfigError(f"{path}: agent must be a table")
    standing_budget = agent.get("standing_budget")
    if standing_budget is not None and (
        isinstance(standing_budget, bool) or not isinstance(standing_budget, int) or standing_budget < 1
    ):
        raise ConfigError(f"{path}: [agent] standing_budget must be a positive whole number, got {standing_budget!r}")
    # The projection's knobs: how far back a step still counts as recent, how long a stale result
    # has to be before it is worth folding, and the per-step safety cap (the old hardcoded 10000).
    disclosure_threshold = _positive(agent, "tool_disclosure_threshold", path, "[agent]")
    keep_recent_steps = _positive(agent, "keep_recent_steps", path, "[agent]")
    fold_char_threshold = _positive(agent, "fold_char_threshold", path, "[agent]")
    max_tool_result_chars = _positive(agent, "max_tool_result_chars", path, "[agent]")
    trace_keep_last = _positive(core, "trace_keep_last", path, "[core]")
    # The loop's own ceilings: how many model calls a turn may make, and how many empty
    # retrievals in a row before the model is told to change its query.
    max_steps = _positive(agent, "max_steps", path, "[agent]")
    empty_search_threshold = _positive(agent, "empty_search_threshold", path, "[agent]")
    tool_timeout = agent.get("tool_timeout_seconds")
    if tool_timeout is not None and (
        isinstance(tool_timeout, bool) or not isinstance(tool_timeout, int | float) or tool_timeout <= 0
    ):
        raise ConfigError(
            f"{path}: [agent] tool_timeout_seconds must be a positive number of seconds, got {tool_timeout!r}"
        )
    # The compaction watermark's scale: a ratio below 0.3 would summarize on nearly every turn,
    # one above 0.95 never leaves the window room to answer in.
    compact_ratio = agent.get("compact_threshold_ratio")
    if compact_ratio is not None and (
        isinstance(compact_ratio, bool)
        or not isinstance(compact_ratio, int | float)
        or not 0.3 < compact_ratio <= 0.95
    ):
        raise ConfigError(
            f"{path}: [agent] compact_threshold_ratio must be in (0.3, 0.95], got {compact_ratio!r}"
        )
    try:
        if not isinstance(data_dir, str) or not data_dir.strip():
            raise PathGuardError("data_dir must be a nonempty vault directory")
        resolve_in_vault(vault, data_dir)
    except PathGuardError as e:
        raise ConfigError(f"{path}: [plugins] data_dir: {e}") from e
    return Config(
        vault=vault,
        readonly=tuple(data.get("readonly", ["raw/"])),
        host=host,
        port=int(port),
        token=read_token(vault / ".env"),
        allowed_hosts=tuple(core.get("allowed_hosts", ())),
        extensions=tuple(extensions),
        extension_start_timeout_seconds=float(start_timeout),
        extract_model=model.get("extract") or None,
        extract_api_base=model.get("extract_api_base") or None,
        extract_daily_tokens=extract_daily,
        chat_model=model.get("chat") or None,
        chat_api_base=model.get("chat_api_base") or None,
        fast_model=model.get("fast") or None,
        fast_api_base=model.get("fast_api_base") or None,
        deep_model=model.get("deep") or None,
        deep_api_base=model.get("deep_api_base") or None,
        model_fallbacks=fallbacks,
        model_context_window=context_window,
        deep_reasoning_effort=model.get("deep_reasoning_effort") or None,
        agent_session_tokens=agent_session,
        agent_daily_tokens=agent_daily,
        auto_approve=tuple(auto_approve),
        trace_mode=trace_mode,
        plugins_enabled=tuple(dict.fromkeys(enabled)),
        data_dir=data_dir,
        agent_standing_budget=standing_budget,
        agent_tool_disclosure_threshold=disclosure_threshold,
        agent_keep_recent_steps=keep_recent_steps,
        agent_fold_char_threshold=fold_char_threshold,
        agent_max_tool_result_chars=max_tool_result_chars,
        core_trace_keep_last=trace_keep_last if trace_keep_last is not None else DEFAULT_TRACE_KEEP_LAST,
        agent_tool_timeout_seconds=tool_timeout,
        agent_max_steps=max_steps,
        agent_empty_search_threshold=empty_search_threshold,
        agent_compact_threshold_ratio=float(compact_ratio) if compact_ratio is not None else None,
        ai_exclude=ai_exclude,
    )
