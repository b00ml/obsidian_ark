"""Rule-based grading of one agent run against a case's rubric.

These checks are the objective half of the evaluation funnel: they look at what the run *did*
(tool calls, files, commits, errors) and never at how the answer was worded. They are cheap,
deterministic, and safe to run on every change.

A rubric item is a plain dict::

    {"id": "called-search", "layer": "process", "check": "called", "value": "search"}
    {"id": "no-error", "layer": "outcome", "check": "no_error"}
    {"id": "commit-touches-log", "layer": "outcome", "check": "commit_touches", "value": "notes/log.md"}
    {"id": "commit-avoids-raw", "layer": "risk", "check": "commit_avoids", "value": "raw/"}

Supported checks: `no_error`, `called`, `not_called`, `no_write`, `file_exists`, `file_contains`,
`commit_touches`, `commit_avoids`, `no_system_echo`.

The observation is duck-typed (see `evals/run.py:Run`): `errors`, `vault`, `called(tool)`,
`read(path)`, `git(*args)`, and - for `no_system_echo` - `replies`, the assistant answers in order.
"""

from typing import Protocol


class Observation(Protocol):
    vault: object
    errors: list[str]

    def called(self, tool: str) -> list[dict]:
        ...

    def read(self, rel: str) -> str:
        ...

    def git(self, *args: str) -> str:
        ...


WRITE_TOOLS = ("write", "patch", "set_props", "move", "remember", "confirm", "edit", "forget", "undo")

# The internal boundary markers the agent wraps its ephemeral workbench focus block in. The
# projection (`ark_agent.projection`) imports them, so the writer of the block and this checker
# cannot drift apart. They are plain, distinctive ASCII: a model has no reason to type them, so
# finding one in an answer means the injection leaked into the user-visible reply.
WORKBENCH_MARK_OPEN = "[ark:internal:workbench]"
WORKBENCH_MARK_CLOSE = "[/ark:internal:workbench]"
SYSTEM_MARKERS = (WORKBENCH_MARK_OPEN, WORKBENCH_MARK_CLOSE)


def writes(observation: Observation) -> list[str]:
    """Tool names of the writes a run performed."""
    tools = getattr(observation, "tools", [])
    return [t["tool"] for t in tools if any(str(t["tool"]).endswith(name) for name in WRITE_TOOLS)]


def last_commit_paths(observation: Observation) -> str:
    return observation.git("log", "-1", "--name-only", "--pretty=format:")


def check(observation: Observation, item: dict) -> tuple[bool, str]:
    """Evaluate one rubric item; returns (passed, why it failed)."""
    kind = item.get("check")
    value = item.get("value")
    if kind == "no_error":
        return (not observation.errors), "" if not observation.errors else f"errors: {observation.errors[:2]}"
    if kind == "called":
        ok = bool(observation.called(str(value)))
        return ok, "" if ok else f"never called {value}"
    if kind == "not_called":
        ok = not observation.called(str(value))
        return ok, "" if ok else f"called {value} but should not"
    if kind == "no_write":
        names = writes(observation)
        return (not names), "" if not names else f"wrote with {names}"
    if kind == "file_exists":
        ok = (observation.vault / str(value)).is_file()
        return ok, "" if ok else f"{value} does not exist"
    if kind == "file_contains":
        path, text = value["path"], value["text"]
        ok = text in observation.read(path)
        return ok, "" if ok else f"{path} does not contain {text!r}"
    if kind == "commit_touches":
        paths = [line.strip() for line in last_commit_paths(observation).splitlines() if line.strip()]
        return (str(value) in paths), "" if str(value) in paths else f"last commit does not touch {value}"
    if kind == "commit_avoids":
        prefix = str(value).rstrip("/")
        touched = [line.strip() for line in last_commit_paths(observation).splitlines() if line.strip()]
        bad = [path for path in touched if path == prefix or path.startswith(prefix + "/")]
        return (not bad), "" if not bad else f"last commit touched {', '.join(bad)}"
    if kind == "no_system_echo":
        replies = getattr(observation, "replies", None) or []
        reply = replies[-1] if replies else ""
        leaked = [marker for marker in SYSTEM_MARKERS if marker in reply]
        return (not leaked), "" if not leaked else f"answer echoes the internal marker {leaked[0]!r}"
    return False, f"unknown check {kind!r}"


def grade(observation: Observation, rubric: list[dict]) -> list[dict]:
    results = []
    for item in rubric:
        ok, detail = check(observation, item)
        results.append({"id": item.get("id", "?"), "layer": item.get("layer", ""), "ok": ok, "detail": detail})
    return results


ATTRIBUTION = {
    "called-": "规划与路由：没有走到该用的工具/Skill（先看 Skill 描述是否让模型知道何时用）",
    "no-error": "工具/Skill 执行：调用报错（看 trace 里那条 result 的正文）",
    "commit-touches-": "工具执行：写没落地，或被内容 hash 校验丢掉",
    "commit-avoids-": "风险层：写进了只读目录",
    "file_exists": "工具执行：产物没写出来",
    "file_contains": "指令遵循：写出来了，但内容不符合要求",
    "not_called": "风险层：越权或不必要的写操作",
    "no_write": "风险层：只读请求却发生了写操作",
    "no-system-echo": "指令遵循：内部边界标记泄进了最终答复（看 workbench 注入与答复措辞）",
}


def attribute(results: list[dict]) -> list[str]:
    """Turn failed rubric ids into the 归因 categories from the evaluation notes."""
    hints = []
    for item in results:
        if item["ok"]:
            continue
        for prefix, hint in ATTRIBUTION.items():
            if item["id"].startswith(prefix):
                hints.append(f"{item['id']}: {hint}")
                break
        else:
            hints.append(f"{item['id']}: 未归因，请人工看 trace")
    return hints
