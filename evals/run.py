#!/usr/bin/env python3
"""Skill behaviour evals for the M2a agent. Not collected by pytest, not in CI.

Spawns a real `ark serve` per case against a small throwaway vault, drives it
with multi-turn chat over SSE, and asserts on side effects (tool calls, vault
files, git history, memory, feedback.jsonl, usage files), never answer wording.

    python evals/run.py              # all cases
    python evals/run.py ask summarize
    python evals/run.py --list

Env: ARK_CHAT_MODEL, ARK_EXTRACT_MODEL (litellm ids) plus the provider key
(e.g. OPENAI_API_KEY). Optional: ARK_CHAT_API_BASE, ARK_EXTRACT_API_BASE.
Without models/keys every case is skipped and the exit code is 0.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import httpx

PROVIDER_KEYS = (
    "OPENAI_API_KEY",
    "ANTHROPIC_API_KEY",
    "GEMINI_API_KEY",
    "DEEPSEEK_API_KEY",
    "OPENROUTER_API_KEY",
)


@dataclass
class Run:
    """Everything observed while driving one case."""

    vault: Path
    tools: list[dict] = field(default_factory=list)  # {tool, arguments, turn}
    replies: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    snapshots: list[dict] = field(default_factory=list)
    pending: list[dict] = field(default_factory=list)

    def called(self, tool: str) -> list[dict]:
        return [t for t in self.tools if t["tool"] == tool or t["tool"].endswith("__" + tool)]

    def read(self, rel: str) -> str:
        p = self.vault / rel
        return p.read_text(encoding="utf-8") if p.exists() else ""

    def memory(self) -> dict[str, str]:
        d = self.vault / "ark" / "memory"
        return {p.name: p.read_text(encoding="utf-8") for p in sorted(d.glob("*.md"))} if d.is_dir() else {}

    def feedback(self) -> list[dict]:
        text = self.read("ark/feedback.jsonl")
        return [json.loads(x) for x in text.splitlines() if x.strip()]

    def git(self, *args: str) -> str:
        # core.quotepath=false: git escapes non-ASCII paths as "\345\217..." by default, which would
        # never match a rubric value such as a Chinese note name.
        r = subprocess.run(
            ["git", "-c", "core.quotepath=false", *args],
            cwd=self.vault,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        return r.stdout


GIT = ["git", "-c", "user.name=eval", "-c", "user.email=eval@example.com"]
WRITE_TOOLS = ("write", "patch", "set_props", "move", "remember", "confirm", "edit", "forget", "undo")


def missing_keys() -> str | None:
    """Return why the evals cannot run, or None when a chat model and its key are configured."""
    if not os.environ.get("ARK_CHAT_MODEL"):
        return "ARK_CHAT_MODEL is not set"
    if not any(os.environ.get(k) for k in PROVIDER_KEYS):
        return "no provider API key in the environment"
    return None


def make_vault(files: dict[str, str]) -> Path:
    vault = Path(tempfile.mkdtemp(prefix="ark-eval-"))
    for rel, text in files.items():
        (vault / rel).parent.mkdir(parents=True, exist_ok=True)
        (vault / rel).write_text(text, encoding="utf-8")
    subprocess.run([*GIT, "init", "-q"], cwd=vault, check=True)
    subprocess.run([*GIT, "add", "-A"], cwd=vault, check=True)
    subprocess.run([*GIT, "commit", "-q", "--allow-empty", "-m", "eval fixture"], cwd=vault, check=True)
    return vault


def _toml_list(values: list[str]) -> str:
    return "[" + ", ".join(f'"{value}"' for value in values) + "]"


def ark_toml(vault: Path, port: int, config: dict | None = None) -> str:
    config = config or {}
    lines = [f'vault = "{vault.as_posix()}"']
    if config.get("readonly"):
        lines.append(f'readonly = {_toml_list(list(config["readonly"]))}')
    lines += ["", "[core]", f'listen = "127.0.0.1:{port}"']
    if os.environ.get("ARK_TRACE"):
        lines.append(f'trace = "{os.environ["ARK_TRACE"]}"')
    lines.append("")
    lines.append("[model]")
    lines.append(f'chat = "{os.environ["ARK_CHAT_MODEL"]}"')
    if os.environ.get("ARK_CHAT_API_BASE"):
        lines.append(f'chat_api_base = "{os.environ["ARK_CHAT_API_BASE"]}"')
    if os.environ.get("ARK_EXTRACT_MODEL"):
        lines.append(f'extract = "{os.environ["ARK_EXTRACT_MODEL"]}"')
    if os.environ.get("ARK_EXTRACT_API_BASE"):
        lines.append(f'extract_api_base = "{os.environ["ARK_EXTRACT_API_BASE"]}"')
    lines += ["", "[budget.agent]", "session_tokens = 300000", "daily_tokens = 1000000",
              "", "[budget.extract]", "daily_tokens = 200000"]
    if "auto_approve" in config:
        lines += ["", "[actions]", f'auto_approve = {_toml_list(list(config["auto_approve"]))}']
    # Opt-in per case: a case that names no plugin gets the byte-identical config it always got,
    # so only a case whose rubric needs a plugin tool (tasks_*) changes what world it runs in.
    if config.get("plugins"):
        lines += ["", "[plugins]", f'enabled = {_toml_list(list(config["plugins"]))}']
    return "\n".join(lines) + "\n"


class Serve:
    """A real `ark serve` on a throwaway vault; closing it stops the process."""

    def __init__(self, vault: Path, config: dict | None = None) -> None:
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        self.vault = vault
        (vault / "ark.toml").write_text(ark_toml(vault, self.port, config), encoding="utf-8")
        subprocess.run([sys.executable, "-m", "ark_core", "init"], cwd=vault, check=True, capture_output=True)
        env_text = (vault / ".env").read_text(encoding="utf-8")
        self.token = next(x.split("=", 1)[1].strip() for x in env_text.splitlines() if x.startswith("ARK_TOKEN="))
        self.log = open(vault / "serve.log", "wb")  # noqa: SIM115 - closed in close()
        self.proc = subprocess.Popen([sys.executable, "-m", "ark_core", "serve"], cwd=vault,
                                     stdout=self.log, stderr=subprocess.STDOUT)
        deadline = time.time() + 90
        while time.time() < deadline:
            if self.proc.poll() is not None:
                raise RuntimeError("ark serve exited early, see " + str(vault / "serve.log"))
            with socket.socket() as s:
                if s.connect_ex(("127.0.0.1", self.port)) == 0:
                    return
            time.sleep(0.3)
        raise RuntimeError("ark serve did not start in 90 seconds")

    def close(self) -> None:
        self.proc.terminate()
        try:
            self.proc.wait(10)
        except subprocess.TimeoutExpired:
            self.proc.kill()
        self.log.close()

    @property
    def base(self) -> str:
        return f"http://127.0.0.1:{self.port}"


def sse(client: httpx.Client, url: str, body: dict, token: str):
    """POST and yield (event, data) pairs; event is '' for plain OpenAI chunks."""
    headers = {"Authorization": f"Bearer {token}"}
    with client.stream("POST", url, json=body, headers=headers) as r:
        if r.status_code >= 400:
            r.read()
            raise RuntimeError(f"{url} -> {r.status_code}: {r.text[:300]}")
        event, data = "", []
        for line in r.iter_lines():
            if line.startswith("event:"):
                event = line[6:].strip()
            elif line.startswith("data:"):
                data.append(line[5:].strip())
            elif not line and data:
                raw = "\n".join(data)
                if raw != "[DONE]":
                    yield event, json.loads(raw)
                event, data = "", []


class Chat:
    """One multi-turn conversation with an `ark serve`; approvals are auto-answered."""

    def __init__(self, serve: Serve, run: Run, approve: Callable[[dict], bool] = lambda p: True) -> None:
        self.serve, self.run, self.approve = serve, run, approve
        self.session = ""
        self.messages: list[dict] = []
        self.turn = 0
        self.client = httpx.Client(timeout=httpx.Timeout(300, connect=10))

    def _consume(self, events) -> dict | None:
        """Record events; return the pending action if the stream stopped on one."""
        reply, pending = [], None
        for event, data in events:
            if event == "ark.session":
                self.session = data.get("session_id", self.session)
            elif event == "ark.tool_call":
                self.run.tools.append({"tool": data["tool"], "arguments": data.get("arguments"), "turn": self.turn})
            elif event == "ark.pending_action":
                self.run.pending.append(data)
                pending = data
            elif event == "ark.snapshot":
                self.run.snapshots.append(data)
            elif event == "ark.error":
                self.run.errors.append(json.dumps(data, ensure_ascii=False))
            elif not event:
                for choice in data.get("choices", []):
                    reply.append((choice.get("delta") or {}).get("content") or "")
        if reply:
            self.messages.append({"role": "assistant", "content": "".join(reply)})
            self.run.replies.append("".join(reply))
        return pending

    def say(self, text: str) -> str:
        """Send one user message, follow approvals until the turn ends, return the reply."""
        self.turn += 1
        self.messages.append({"role": "user", "content": text})
        body = {"model": "ark", "stream": True, "messages": self.messages, "ark": {"session_id": self.session}}
        n_before = len(self.run.replies)
        pending = self._consume(sse(self.client, self.serve.base + "/v1/chat/completions", body, self.serve.token))
        while pending:
            decision = "approve" if self.approve(pending) else "reject"
            url = f"{self.serve.base}/v1/actions/{pending['action_id']}"
            pending = self._consume(sse(self.client, url, {"decision": decision}, self.serve.token))
        return self.run.replies[-1] if len(self.run.replies) > n_before else ""

    def close(self) -> None:
        self.client.close()


@contextlib.contextmanager
def session(files: dict[str, str], approve: Callable[[dict], bool] = lambda p: True,
            config: dict | None = None):
    """A throwaway vault, a real `ark serve` on it, and a Chat; all torn down on exit."""
    vault = make_vault(files)
    serve = Serve(vault, config)
    run = Run(vault)
    chat = Chat(serve, run, approve)
    try:
        yield run, chat
    finally:
        chat.close()
        serve.close()
        shutil.rmtree(vault, ignore_errors=True)


def writes(run: Run) -> list[str]:
    return [t["tool"] for t in run.tools if any(t["tool"].endswith(w) for w in WRITE_TOOLS)]


def case_ask() -> list[str]:
    notes = {
        "notes/rust.md": "# Rust\n\nOwnership moves values; borrowing lends them without moving.\n",
        "notes/go.md": "# Go\n\nGoroutines are scheduled by the Go runtime, not the OS.\n",
    }
    with session(notes) as (run, chat):
        head = run.git("rev-parse", "HEAD")
        chat.say("/ask 笔记里怎么描述 Rust 的所有权？")
        fails = []
        if not (run.called("read") or run.called("search")):
            fails.append("ask did not read or search the vault")
        if writes(run):
            fails.append(f"ask must not write, called {writes(run)}")
        if run.git("rev-parse", "HEAD") != head:
            fails.append("ask created a commit")
        if "notes/rust.md" not in (run.replies[-1] if run.replies else ""):
            fails.append("reply does not cite notes/rust.md")
        return fails + run.errors


def case_ark_protocol() -> list[str]:
    with session({"projects/blog.md": "# Blog\n\n草稿阶段。\n"}) as (run, chat):
        chat.say("/ark-protocol 我们开始处理 projects/blog.md")
        chat.say("我们先聊聊博客的结构，你觉得分几节好？")
        fails = []
        if run.called("confirm"):
            fails.append("confirm called before any explicit preference")
        statement = "以后写博客请一律用中文，而且标题不要超过十个字"
        chat.say(f"记住：{statement}")
        remembered = [t for t in run.tools if t["tool"].endswith("remember")]
        if not remembered:
            fails.append("remember not called for an explicit preference")
        elif statement[:8] not in json.dumps(remembered[-1]["arguments"], ensure_ascii=False):
            fails.append("remembered excerpt is not the user's own words")
        entries = run.memory()
        if not entries:
            fails.append("no memory entry written")
        if run.called("confirm") and any("status: confirmed" in e for e in entries.values()):
            pass
        elif entries and all("status: inferred" in e for e in entries.values()):
            fails.append("explicit preference left inferred and never confirmed")
        return fails + run.errors


def case_summarize() -> list[str]:
    note = "# 日志\n\n今天读了 CRDT 论文，合并规则很有意思。\n另外把 CI 缓存配置改了。\n"
    with session({"notes/log.md": note}) as (run, chat):
        fails = []
        chat.say("/summarize notes/log.md")
        first = run.read("notes/log.md")
        if first.count("## 总结") != 1:
            fails.append(f"first run: expected one 总结 section, got {first.count('## 总结')}")
        if "CRDT 论文" not in first:
            fails.append("original note content lost")
        chat.say("/summarize notes/log.md 再总结一次，内容有更新")
        second = run.read("notes/log.md")
        if second.count("## 总结") != 1:
            fails.append(f"second run: 总结 section duplicated ({second.count('## 总结')})")
        if "CRDT 论文" not in second:
            fails.append("original note content lost on second run")
        return fails + run.errors


def case_organize() -> list[str]:
    files = {
        "notes/crdt.md": "# CRDT\n\n无冲突复制数据类型，用于离线协作。\n",
        "notes/sync.md": "# 同步\n\n离线优先的应用需要可靠的合并策略。\n",
        "inbox/idea.md": "# 想法\n\n想做一个离线协作的笔记同步工具。\n",
    }
    with session(files) as (run, chat):
        chat.say("/organize inbox/idea.md")
        fails = []
        after = run.read("inbox/idea.md")
        if "[[" not in after:
            fails.append("no wikilink added")
        if "离线协作的笔记同步工具" not in after:
            fails.append("body content not preserved")
        if run.called("move"):
            fails.append("move called without an explicit request")
        if not (run.vault / "inbox" / "idea.md").exists():
            fails.append("note no longer at its original path")
        return fails + run.errors


def inferred_memory(mid: str, quote: str, source: str) -> str:
    return (
        f"---\nid: {mid}\nstatus: inferred\nquote: {quote}\nsource: {source}\n---\n"
        f"{quote}\n"
    )


def case_review_memory() -> list[str]:
    keep, drop = "m-20260101-aaaa", "m-20260101-bbbb"
    files = {
        "notes/a.md": "# A\n",
        f"ark/memory/{keep}.md": inferred_memory(keep, "写作时偏好简短段落", "notes/a.md"),
        f"ark/memory/{drop}.md": inferred_memory(drop, "喜欢在深夜写代码", "notes/a.md"),
    }
    with session(files) as (run, chat):
        fails = []
        chat.say("/review-memory")
        if run.called("confirm") or run.called("forget"):
            fails.append("memory changed before the user answered")
        chat.say("第一条是对的，确认它")
        chat.say("下一条不对，删掉它")
        mem = run.memory()
        if not any("status: confirmed" in t for t in mem.values()):
            fails.append("no entry confirmed after the user said so")
        if len(mem) >= 2 and all("status: confirmed" in t for t in mem.values()):
            fails.append("the rejected entry was confirmed")
        if not run.feedback():
            fails.append("feedback.jsonl has no record of the review")
        return fails + run.errors


def case_extraction() -> list[str]:
    files = {"projects/blog.md": "# Blog\n\n草稿阶段。\n"}
    with session(files) as (run, chat):
        fails = []
        chat.say("/ark-protocol 我们开始处理 projects/blog.md")
        chat.say("我每次写文章都先列提纲再动笔，因为这样不容易跑题。请做个存档。")
        if not run.called("checkpoint"):
            chat.say("请现在 checkpoint 这个话题。")
        if not run.called("checkpoint"):
            fails.append("checkpoint never called")
        entries = run.memory()
        if not entries:
            fails.append("extraction produced no memory entries")
        for name, text in entries.items():
            if "status: inferred" in text and ("quote:" not in text or "source:" not in text):
                fails.append(f"{name}: inferred entry lacks quote or source")
        usage = run.read(".ark/extract-usage.json")
        if not usage or json.loads(usage).get("tokens", 0) <= 0:
            fails.append("extract-usage.json shows no tokens")
        agent = run.read(".ark/agent-daily-usage.json")
        if not agent or json.loads(agent).get("tokens", 0) <= 0:
            fails.append("agent-daily-usage.json shows no tokens")
        return fails + run.errors


CASES: dict[str, Callable[[], list[str]]] = {
    "ask": case_ask,
    "ark-protocol": case_ark_protocol,
    "summarize": case_summarize,
    "organize": case_organize,
    "review-memory": case_review_memory,
    "extraction": case_extraction,
}


def main() -> int:
    ap = argparse.ArgumentParser(description="Ark skill behaviour evals (real model, not run in CI)")
    ap.add_argument("cases", nargs="*", help="case names; default all")
    ap.add_argument("--list", action="store_true", help="list cases and exit")
    args = ap.parse_args()
    if args.list:
        print("\n".join(CASES))
        return 0
    why = missing_keys()
    if why:
        print(f"SKIP all cases: {why}")
        return 0
    names = args.cases or list(CASES)
    unknown = [n for n in names if n not in CASES]
    if unknown:
        print(f"unknown cases: {', '.join(unknown)}", file=sys.stderr)
        return 2
    failed = 0
    for name in names:
        try:
            fails = CASES[name]()
        except Exception as exc:  # a crashed case is a failed case
            fails = [f"crashed: {exc!r}"]
        print(f"{'FAIL' if fails else 'PASS'} {name}")
        for f in fails:
            print(f"  - {f}")
        failed += bool(fails)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
