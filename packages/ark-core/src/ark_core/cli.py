"""The `ark` command line."""

import argparse
import asyncio
import sys
from pathlib import Path

from ark_core.config import ConfigError, load_config
from ark_core.init import init_vault, load_env, read_token
from ark_core.lock import InstanceLockedError
from ark_core.server import serve
from ark_core.session_store import delete as delete_session
from ark_core.session_store import list_sessions, load
from ark_core.session_store import prune as prune_sessions
from ark_core.trace_view import find_trace, list_lines, load_trace, prune, render_trace


def _sessions(args) -> None:
    """`ark sessions list | show | rm | prune` against the vault's .ark/sessions."""
    if args.session_command == "list":
        rows = list_sessions(args.vault, args.limit)
        if not rows:
            print("no sessions yet")
            return
        for row in rows:
            print(f"{row['session_id'][:8]}  {row['updated_at'][:16]}  {row['turns']:>2} 轮  "
                  f"{row['tokens']:>7} tok  {row['title'] or '（未命名）'}")
        return
    if args.session_command == "show":
        record = load(args.vault, args.session_id)
        if record is None:
            sys.exit(f"ark sessions: no session {args.session_id!r} in {args.vault}")
        for turn in record.get("turns") or []:
            print(f"── {turn.get('at', '')}  {turn.get('turn_id', '')[:8]}")
            print(f"用户：{turn.get('user', '')}")
            answer = turn.get("assistant") or "（没有回答）"
            print(f"回答：{answer}")
        return
    if args.session_command == "rm":
        if not delete_session(args.vault, args.session_id):
            sys.exit(f"ark sessions: no session {args.session_id!r} in {args.vault}")
        print(f"removed session {args.session_id}")
        return
    removed = prune_sessions(args.vault, args.keep)
    print(f"pruned {removed} session(s), kept {args.keep}")


def _trace(args) -> None:
    """`ark trace list | show | prune` against the vault's .ark/traces."""
    if args.trace_command == "list":
        lines = list_lines(args.vault, args.limit)
        print("\n".join(lines) if lines else "no traces yet")
        return
    if args.trace_command == "show":
        path = find_trace(args.vault, args.turn_id)
        if path is None:
            sys.exit(f"ark trace: no trace for turn {args.turn_id!r} in {args.vault}")
        print(render_trace(load_trace(path)))
        return
    removed = prune(args.vault, args.keep)
    print(f"pruned {removed} trace(s), kept {args.keep}")


def _doctor(args) -> None:
    """`ark doctor`: offline config and vault health; `--probe` verifies each model slot live.

    The offline half answers "is this vault servable at all"; `--probe` answers "would a
    chat/extraction request actually reach its model" by giving every configured slot
    (`chat`, `extract`, `fast`, `deep`, each fallback) the same minimal probe the
    `/v1/models/check` endpoint uses, and printing one actionable hint per failure. The
    vault's `.env` is loaded before probing, exactly as `ark serve` would load it, so the
    keys a real request would carry are the keys the probe carries — and redaction keeps
    them out of every printed line. Exit 1 when anything failed; WARN and SKIP do not.
    """
    failures = 0
    try:
        config = load_config(args.config)
    except ConfigError as e:
        print(f"FAIL  config    {e}")
        sys.exit(1)
    print(f"OK    config    {args.config} (vault: {config.vault})")
    if config.vault.is_dir():
        print(f"OK    vault     {config.vault}")
    else:
        print(f"FAIL  vault     {config.vault} does not exist")
        failures += 1
    env_file = config.vault / ".env"
    if read_token(env_file):
        print("OK    token     ARK_TOKEN is set")
    else:
        print(f"FAIL  token     no ARK_TOKEN in {env_file}: run `ark init`; ark serve refuses to start without one")
        failures += 1
    ark_dir = config.vault / ".ark"
    if ark_dir.is_dir():
        sessions = len(list((ark_dir / "sessions").glob("*.json")))
        traces = len(list(ark_dir.rglob("traces/**/*.json")))
        print(f"OK    state     {ark_dir} ({sessions} sessions, {traces} traces)")
    else:
        print(f"INFO  state     {ark_dir} does not exist yet (created on first run)")
    if config.chat_model:
        print(f"OK    model     chat = {config.chat_model}")
    else:
        print("WARN  model     no [model] chat configured: chat and extraction cannot run")
    if config.agent_session_tokens or config.agent_daily_tokens:
        print("OK    budget    [budget.agent] is set")
    else:
        print("WARN  budget    no [budget.agent]: the chat endpoint refuses requests until one is set")
    for tier, model in (("fast", config.fast_model), ("deep", config.deep_model)):
        if model:
            print(f"INFO  model     {tier} = {model}")
    if config.model_fallbacks:
        print("INFO  model     fallbacks = " + ", ".join(entry.model for entry in config.model_fallbacks))

    if not args.probe:
        sys.exit(1 if failures else 0)

    load_env(env_file)  # the keys serve would load; the probe carries what a chat request would
    from ark_core.probe import probe_model

    targets = [
        ("chat", config.chat_model, config.chat_api_base),
        ("extract", config.extract_model, config.extract_api_base or config.chat_api_base),
        ("fast", config.fast_model, config.fast_api_base or config.chat_api_base),
        ("deep", config.deep_model, config.deep_api_base or config.chat_api_base),
    ] + [
        (f"fallback[{index}]", entry.model, entry.api_base or config.chat_api_base)
        for index, entry in enumerate(config.model_fallbacks)
    ]

    async def probe_all():
        return [await probe_model(model, api_base) if model else None for _, model, api_base in targets]

    for (label, _, _), result in zip(targets, asyncio.run(probe_all())):
        if result is None:
            print(f"SKIP  {label:<14}not configured, nothing to probe")
        elif result.ok:
            print(f"OK    {label:<14}{result.model}  {result.latency_ms}ms  {result.message}")
        else:
            print(f"FAIL  {label:<14}{result.model}  {result.category}  {result.latency_ms}ms  {result.message}")
            print(f"      hint: {result.hint}")
            failures += 1
    sys.exit(1 if failures else 0)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="ark")
    sub = parser.add_subparsers(dest="command", required=True)
    serve_parser = sub.add_parser("serve", help="run the Core in the foreground")
    serve_parser.add_argument("--config", type=Path, default=Path("ark.toml"))
    plugins_parser = sub.add_parser("plugins", help="list discovered trusted Ark plugins")
    plugins_parser.add_argument("--config", type=Path, default=Path("ark.toml"))
    doctor_parser = sub.add_parser("doctor", help="check vault config health; --probe also verifies model connectivity")
    doctor_parser.add_argument("--config", type=Path, default=Path("ark.toml"))
    doctor_parser.add_argument(
        "--probe", action="store_true", help="also give every configured model slot one minimal live call"
    )
    sub.add_parser("init", help="prepare the current directory as a vault")
    trace_parser = sub.add_parser("trace", help="inspect the traces an agent turn left behind")
    trace_sub = trace_parser.add_subparsers(dest="trace_command", required=True)
    list_parser = trace_sub.add_parser("list", help="recent turns, newest first")
    list_parser.add_argument("--vault", type=Path, default=Path("."))
    list_parser.add_argument("--limit", type=int, default=20)
    show_parser = trace_sub.add_parser("show", help="one turn's timeline")
    show_parser.add_argument("turn_id", help="turn id, or a unique prefix")
    show_parser.add_argument("--vault", type=Path, default=Path("."))
    prune_parser = trace_sub.add_parser("prune", help="delete all but the newest traces")
    prune_parser.add_argument("--keep", type=int, default=200)
    prune_parser.add_argument("--vault", type=Path, default=Path("."))
    sessions_parser = sub.add_parser("sessions", help="inspect the conversations saved in this vault")
    sessions_sub = sessions_parser.add_subparsers(dest="session_command", required=True)
    sessions_list = sessions_sub.add_parser("list", help="recent sessions, newest first")
    sessions_list.add_argument("--vault", type=Path, default=Path("."))
    sessions_list.add_argument("--limit", type=int, default=20)
    sessions_show = sessions_sub.add_parser("show", help="what was said in one session")
    sessions_show.add_argument("session_id")
    sessions_show.add_argument("--vault", type=Path, default=Path("."))
    sessions_rm = sessions_sub.add_parser("rm", help="delete a session file, keeping its traces")
    sessions_rm.add_argument("session_id")
    sessions_rm.add_argument("--vault", type=Path, default=Path("."))
    sessions_prune = sessions_sub.add_parser("prune", help="delete all but the newest sessions")
    sessions_prune.add_argument("--keep", type=int, default=200)
    sessions_prune.add_argument("--vault", type=Path, default=Path("."))
    inspect_parser = sub.add_parser(
        "inspect", help="probe a running service the way a host does: tools, one call, the SSE stream")
    inspect_sub = inspect_parser.add_subparsers(dest="inspect_command", required=True)
    inspect_tools = inspect_sub.add_parser("tools", help="published tools with their trusted contract")
    inspect_tools.add_argument("--vault", type=Path, default=Path("."))
    inspect_call = inspect_sub.add_parser("call", help="call one tool; prints the result and _meta")
    inspect_call.add_argument("tool", help="tool name as the service publishes it, e.g. read")
    inspect_call.add_argument("arguments", nargs="*", help="key=value pairs; values read as JSON")
    inspect_call.add_argument("--vault", type=Path, default=Path("."))
    inspect_stream = inspect_sub.add_parser("stream", help="one turn's SSE skeleton")
    inspect_stream.add_argument("prompt", help="what to say to the agent")
    inspect_stream.add_argument("--session", default=None, help="reuse a session id")
    inspect_stream.add_argument("--vault", type=Path, default=Path("."))
    args = parser.parse_args(argv)
    if args.command == "init":
        init_vault(Path.cwd())
        return
    if args.command == "inspect":
        from ark_core import inspect_cli

        if args.inspect_command == "tools":
            inspect_cli.show_tools(args.vault)
        elif args.inspect_command == "call":
            inspect_cli.call_tool(args.vault, args.tool, args.arguments)
        else:
            inspect_cli.show_stream(args.vault, args.prompt, args.session)
        return
    if args.command == "trace":
        _trace(args)
        return
    if args.command == "doctor":
        _doctor(args)
        return
    if args.command == "sessions":
        _sessions(args)
        return
    try:
        if args.command == "plugins":
            try:
                from ark_agent.plugins import TRUST_NOTICE, discover
            except ImportError:
                # ark-agent not installed (same combination as serve's /v1/*): say so
                sys.exit("ark plugins: the ark-agent package is not installed: install ark-agent to list plugins")
            config = load_config(args.config)
            print(TRUST_NOTICE)
            for plugin in discover(config):
                state = plugin.state if plugin.error else ("configured (restart required)" if plugin.name in config.plugins_enabled else "disabled")
                print(f"{plugin.name}\t{plugin.version}\t{state}\t{plugin.error or ''}")
            return
        serve(load_config(args.config))
    except (ConfigError, InstanceLockedError) as e:
        sys.exit(f"ark: {e}")
