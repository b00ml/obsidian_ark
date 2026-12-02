"""Every path parameter of every published tool goes through the path guard.

The tool list comes from the server, so a tool added later is covered automatically.
A tool without a path parameter must be named in `NO_PATH_PARAMS`: a new tool that is
in neither place fails here, which is the prompt to decide how it treats paths.
"""

import subprocess

from test_path_guard_hidden import HIDDEN_READS, HIDDEN_WRITES

PATH_PARAMS = {"path", "src", "dst", "paths"}
#: Path parameters that take a list of `{"path": ...}` items rather than one bare path string.
ITEM_LIST_PARAMS = {"paths"}
NO_PATH_PARAMS = {
    "undo",
    "resume",
    "checkpoint",
    "threads",
    "remember",
    "search_memory",
    "confirm",
    "edit",
    "forget",
    "recall",
    "collect_status",
    "collect_submit",
    "query_notes",  # its `folder` parameter is a directory filter, guarded where it resolves the path
}
VALID_NOTE = {"src": "收件箱.md", "dst": "新位置.md"}


def _value(name: str, path: str) -> object:
    """The argument shape a path parameter takes: a bare path, or one batch item holding it."""
    return [{"path": path}] if name in ITEM_LIST_PARAMS else path


def _fill(schema: dict, hidden_param: str, hidden: str) -> dict:
    """Arguments for one call: the hidden path in one parameter, harmless values elsewhere."""
    args = {}
    for name in schema.get("required", []):
        kind = schema["properties"][name].get("type")
        args[name] = {"string": "x", "object": {}, "array": [], "integer": 1, "boolean": False}.get(kind, "x")
    for name in PATH_PARAMS & schema["properties"].keys():
        args[name] = _value(name, VALID_NOTE.get(name, "收件箱.md"))
    args[hidden_param] = _value(hidden_param, hidden)
    return args


def _state(vault) -> tuple:
    def git(*cmd):
        return subprocess.run(["git", *cmd], cwd=vault, capture_output=True, text=True, encoding="utf-8", check=True).stdout

    files = {name: (vault / name).read_bytes() for name in (".env", "ark.toml", "收件箱.md")}
    return git("status", "--porcelain=v2", "--branch", "-uall"), files


def test_every_path_parameter_refuses_ark_own_files(ark_server):
    vault = ark_server.vault
    (vault / "ark" / "memory").mkdir(parents=True)
    (vault / "ark" / "memory" / "偏好.md").write_text("私有记忆", encoding="utf-8")
    (vault / ".ark").mkdir(exist_ok=True)
    (vault / ".ark" / "core.lock").write_text("lock", encoding="utf-8")

    tools = ark_server.tools()
    unclassified = [
        t.name for t in tools if not PATH_PARAMS & t.input_schema["properties"].keys() and t.name not in NO_PATH_PARAMS
    ]
    assert not unclassified, f"tools with no path parameter must be listed in NO_PATH_PARAMS: {unclassified}"

    before = _state(vault)  # Every refused call must preserve this same HEAD, status and file content.
    leaks = []
    checked = 0
    for tool in tools:
        for param in sorted(PATH_PARAMS & tool.input_schema["properties"].keys()):
            for hidden in dict.fromkeys(HIDDEN_READS + HIDDEN_WRITES):
                result = ark_server.call(tool.name, **_fill(tool.input_schema, param, hidden))
                checked += 1
                text = str(result.content)
                if not result.is_error or ark_server.token in text or "私有记忆" in text:
                    leaks.append(f"{tool.name}({param}={hidden!r})")
                elif _state(vault) != before:
                    leaks.append(f"{tool.name}({param}={hidden!r}) changed the vault")

    assert checked, "no tool with a path parameter was found"
    assert not leaks, "path guard bypassed: " + ", ".join(leaks)
