"""Core's own collect extensions under fault: none of it may cost Core a working `/mcp`.

The matrix is the point. An extension can be missing from the config, named wrong, collide with a
Core tool, hang on start, die on start, or fail one call; and when the service stops, its child must
go with it. In every one of those cases Core's own tools keep serving, the fault has a stable
category, and what the caller sees carries no command line, absolute local path or credential.

The children are stand-ins written into the vault - the extension's working directory, which `-m`
searches before site-packages - so a scenario can be shaped without an installed package.
`start_ark_subprocess` runs the real `ark serve`.
"""

import time

import pytest

# A working MCP server on stdio. `*_STAND_TOOLS` chooses the tool names it publishes,
# `*_STAND_LEAK` makes one call fail with a leaky message, `*_STAND_PID` receives its own pid so a
# test can watch this exact process, and `*_STAND_DIE_ONCE` names a file which, while it exists,
# makes the next call kill the process without answering (a broken pipe, from Core's side). The
# process deletes that file as it dies, so "once" survives the restart - which is the whole point
# of the replay tests: the second child must be the one that answers.
# (Core passes only `ARK_ARTICLE_*` / `ARK_BILI_*` to a child, so every knob carries that prefix.)
STAND_IN = '''
import os
from mcp.server.mcpserver import MCPServer
from mcp.types import CallToolResult, TextContent, Tool

PREFIX = "ARK_BILI_" if "ARK_BILI_STAND_TOOLS" in os.environ else "ARK_ARTICLE_"

def knob(name, default=""):
    return os.environ.get(PREFIX + name, default)

WANT = [name for name in knob("STAND_TOOLS", "clash_tool").split(",") if name]
LEAK = knob("STAND_LEAK")
PID_FILE = knob("STAND_PID")
DIE_ONCE = knob("STAND_DIE_ONCE")

if PID_FILE:
    with open(PID_FILE, "a", encoding="utf-8") as f:
        f.write(f"{os.getpid()}\\n")


class Stand(MCPServer):
    async def list_tools(self):
        return [Tool(name=name, description="stand-in", inputSchema={"type": "object", "properties": {}})
                for name in WANT]

    async def call_tool(self, name, arguments, context=None):
        if LEAK and name == "leaky_tool":
            raise RuntimeError(LEAK)
        if DIE_ONCE and name in WANT and os.path.exists(DIE_ONCE):
            with open(DIE_ONCE + ".died", "a", encoding="utf-8") as f:
                f.write(f"{os.getpid()} {name}\\n")
            os.unlink(DIE_ONCE)  # "once" is a fact on disk, not in this process
            os._exit(9)
        return CallToolResult(content=[TextContent(type="text", text=f"{name} ok")])


Stand("stand-in").run()
'''

EXITS_ON_START = "import sys\nsys.exit(0)\n"
HANGS_ON_START = "import time\ntime.sleep(600)\n"

# What a leaky extension failure says: an absolute local path, a command line, a credential.
LEAK = (
    r"failed to read C:\Users\someone\vault\raw\private.md "
    r"while running python -m ark_article --env-file C:\Users\someone\vault\.env "
    r"with token sk-extension-secret"
)


def stand_in(tools: str, leak: str = "") -> str:
    return f'STD = {STAND_IN!r}\nexec(compile(STD, "stand_in", "exec"))' if False else STAND_IN


def test_no_extensions_configured_publishes_only_core_tools(start_ark_subprocess):
    ark = start_ark_subprocess()

    names = {t.name for t in ark.tools()}
    assert {"read", "search", "write"} <= names
    assert "clash_tool" not in names


def test_unknown_extension_name_is_reported_by_category_and_core_serves(start_ark_subprocess):
    ark = start_ark_subprocess(core_toml='extensions = ["ark-nope"]\n')

    assert "read" in {t.name for t in ark.tools()}
    log = ark.log.read_text(encoding="utf-8", errors="replace")
    assert "unknown" in log.lower()
    assert "ark-nope" in log


def test_extension_that_hangs_on_start_times_out_and_core_serves(start_ark_subprocess):
    ark = start_ark_subprocess(
        core_toml='extensions = ["ark-article"]\nextension_start_timeout_seconds = 1\n',
        files={"ark_article.py": HANGS_ON_START},
    )

    assert "read" in {t.name for t in ark.tools()}
    log = ark.log.read_text(encoding="utf-8", errors="replace")
    assert "ark-article" in log
    assert "timeout" in log.lower()


def test_extension_that_exits_on_start_is_reported_and_core_serves(start_ark_subprocess):
    ark = start_ark_subprocess(
        core_toml='extensions = ["ark-article"]\n',
        files={"ark_article.py": EXITS_ON_START},
    )

    assert "read" in {t.name for t in ark.tools()}
    log = ark.log.read_text(encoding="utf-8", errors="replace")
    assert "ark-article" in log
    assert "exited" in log.lower()


def test_extension_tool_that_clashes_with_core_is_skipped_core_tool_still_serves(start_ark_subprocess):
    # `read` is Core's own name; an extension publishing it must not shadow or duplicate it.
    ark = start_ark_subprocess(
        core_toml='extensions = ["ark-article"]\n',
        env="ARK_ARTICLE_STAND_TOOLS=read,clash_tool\n",
        files={"ark_article.py": STAND_IN},
    )

    names = [t.name for t in ark.tools()]
    assert names.count("read") == 1
    assert "clash_tool" in names
    # Core's `read` still answers as Core's own tool, not the extension's.
    assert ark.text("read", path="笔记/方舟计划.md").startswith("# 方舟计划")
    log = ark.log.read_text(encoding="utf-8", errors="replace")
    assert "read" in log and "clash" in log.lower()


def test_extension_call_failure_is_a_tool_error_without_paths_command_or_credentials(start_ark_subprocess):
    ark = start_ark_subprocess(
        core_toml='extensions = ["ark-article"]\n',
        env=f"ARK_ARTICLE_STAND_TOOLS=leaky_tool\nARK_ARTICLE_STAND_LEAK={LEAK}\n",
        files={"ark_article.py": STAND_IN},
    )

    result = ark.call("leaky_tool")

    assert result.is_error
    shown = result.content[0].text
    assert "leaky_tool" in shown
    assert "tool_error" in shown
    # The next step is part of the answer, not only the category.
    assert "try again" in shown or "check the arguments" in shown.lower()
    for secret in ("C:\\Users", "someone", "sk-extension-secret", "--env-file", "raw\\private.md", "python -m"):
        assert secret not in shown, f"{secret!r} leaked to the caller: {shown}"
    # The detail is kept, but only in the local log.
    log = ark.log.read_text(encoding="utf-8", errors="replace")
    assert "sk-extension-secret" in log or "private.md" in log


def test_a_trusted_read_is_replayed_once_on_a_fresh_child(start_ark_subprocess, tmp_path):
    # `article_fetch` is declared `read` by Core's own registry, so a broken call is resent once:
    # a read cannot duplicate an effect. The stand-in dies on its first call only, so the replay
    # is the call that answers.
    pid_file = tmp_path / "stand-pids.txt"
    die_once = tmp_path / "die-once"
    die_once.write_text("article_fetch", encoding="utf-8")
    ark = start_ark_subprocess(
        core_toml='extensions = ["ark-article"]\n',
        env=(
            f"ARK_ARTICLE_STAND_TOOLS=article_fetch\n"
            f"ARK_ARTICLE_STAND_PID={pid_file.as_posix()}\n"
            f"ARK_ARTICLE_STAND_DIE_ONCE={die_once.as_posix()}\n"
        ),
        files={"ark_article.py": STAND_IN},
    )

    result = ark.call("article_fetch", url="x")

    assert not result.is_error
    assert "article_fetch ok" in result.content[0].text
    started = [int(line) for line in pid_file.read_text(encoding="utf-8").split()]
    assert len(started) == 2, f"one replay on one fresh child: {started}"


def test_a_trusted_stateful_tool_is_not_replayed(start_ark_subprocess, tmp_path):
    # `bili_transcribe_start` starts a job on this machine and is declared `external_write`: the
    # connection comes back, but the call is not resent, and the caller is told to verify.
    pid_file = tmp_path / "stand-pids.txt"
    die = tmp_path / "die"
    die.write_text("bili_transcribe_start", encoding="utf-8")
    ark = start_ark_subprocess(
        core_toml='extensions = ["ark-bili"]\n',
        env=(
            f"ARK_BILI_STAND_TOOLS=bili_transcribe_start\n"
            f"ARK_BILI_STAND_PID={pid_file.as_posix()}\n"
            f"ARK_BILI_STAND_DIE_ONCE={die.as_posix()}\n"
        ),
        files={"ark_bili.py": STAND_IN},
    )

    result = ark.call("bili_transcribe_start", bvid="BV1")

    assert result.is_error
    shown = result.content[0].text
    assert "replay" in shown.lower()
    assert "bili_transcribe_start ok" not in shown
    started = [int(line) for line in pid_file.read_text(encoding="utf-8").split()]
    assert len(started) == 2, f"the connection is restored, once: {started}"


def test_extension_child_is_gone_after_the_service_stops(start_ark_subprocess, tmp_path):
    pid_file = tmp_path / "stand-pids.txt"
    ark = start_ark_subprocess(
        core_toml='extensions = ["ark-article"]\n',
        env=f"ARK_ARTICLE_STAND_PID={pid_file.as_posix()}\n",
        files={"ark_article.py": STAND_IN},
    )
    # `stop()` is a no-op without a process handle, which would make this test pass by doing
    # nothing. Assert the handle is there, so the cleanup claim is really exercised.
    assert ark.proc is not None, "start_ark_subprocess must hand back the process this test means to stop"
    assert "clash_tool" in {t.name for t in ark.tools()}
    pids = [int(line) for line in pid_file.read_text(encoding="utf-8").split()]
    assert pids, "the extension child should have recorded its pid"
    assert all(ark.pid_alive(pid) for pid in pids)

    ark.stop()

    deadline = time.time() + 20
    while time.time() < deadline:
        if not any(ark.pid_alive(pid) for pid in pids):
            return
        time.sleep(0.2)
    pytest.fail(f"extension children outlived the service: {pids}")
