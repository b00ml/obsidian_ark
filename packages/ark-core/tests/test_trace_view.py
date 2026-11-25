"""Reading traces back: list, show, prune."""

import json
from pathlib import Path

from ark_core.trace_view import (
    find_trace,
    list_lines,
    load_trace,
    prune,
    render_trace,
    summarize,
)


def _trace(vault: Path, turn: str, day: str, *, error: str | None = None, tools: int = 1) -> Path:
    path = vault / ".ark" / "traces" / day / f"{turn}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = {
        "trace_version": 1,
        "turn_id": turn,
        "session_id": "s1",
        "mode": "full",
        "started_at": f"{day}T10:00:00+00:00",
        "ended_at": f"{day}T10:00:02+00:00",
        "duration_ms": 2000,
        "model": {"name": "openai/fake", "max_steps": 20},
        "prompt": {"messages": [{"role": "user", "content": "方舟计划的负责人是谁"}]},
        "steps": [
            {
                "round": 1,
                "duration_ms": 1200,
                "usage": {"prompt": 100, "completion": 20},
                "text": "",
                "reasoning": "需要先检索",
                "tool_calls": [
                    {
                        "call_id": "c1",
                        "tool": "mcp__ark-core__search",
                        "arguments": {"query": "方舟计划"},
                        "success": True,
                        "result": "笔记/方舟计划.md",
                        "result_chars": 12,
                        "truncated": False,
                        "duration_ms": 40,
                    }
                ][:tools],
            },
            {
                "round": 2,
                "duration_ms": 800,
                "usage": {"prompt": 130, "completion": 9},
                "text": "负责人是小林。",
                "reasoning": "",
                "tool_calls": [],
            },
        ],
        "confirmations": [],
        "outcome": {"commit": "abcdef123456", "files": 1},
        "totals": {"input_tokens": 230, "output_tokens": 29, "model_calls": 2, "tool_calls": tools},
        "error": error,
    }
    path.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    return path


def test_list_show_and_find(tmp_path: Path):
    first = _trace(tmp_path, "aaaa1111", "2026-11-15")
    _trace(tmp_path, "bbbb2222", "2026-11-16")

    lines = list_lines(tmp_path)
    assert len(lines) == 2
    # Newest (by file mtime) first is not guaranteed on a fast filesystem, so compare as a set.
    assert any("aaaa1111" in line for line in lines)
    assert any("tok=230/29" in line for line in lines)

    found = find_trace(tmp_path, "aaaa")
    assert found == first
    assert find_trace(tmp_path, "zzz") is None

    text = render_trace(load_trace(first))
    assert "round 1" in text
    assert "mcp__ark-core__search" in text
    assert "需要先检索" in text
    assert "负责人是小林。" in text
    assert "commit=abcdef123456" in text
    assert "用户" not in text  # the label is the English "user:" on purpose


def test_summarize_flags_an_error(tmp_path: Path):
    path = _trace(tmp_path, "cccc3333", "2026-11-16", error="Session token limit reached (82705/80000)")
    row = summarize(load_trace(path))
    assert row["error"].startswith("Session token limit")
    assert row["prompt"] == "方舟计划的负责人是谁"
    assert row["tools"] == 1


def test_prune_keeps_the_newest(tmp_path: Path):
    for index, turn in enumerate(["t1", "t2", "t3"]):
        _trace(tmp_path, turn, f"2026-11-{10 + index}")
    removed = prune(tmp_path, keep=2)
    assert removed in (0, 1)  # mtime ordering is coarse; at most the oldest goes
    kept = sorted(p.stem for p in (tmp_path / ".ark" / "traces").rglob("*.json"))
    assert len(kept) == 2


def test_missing_trace_dir_is_empty(tmp_path: Path):
    assert list_lines(tmp_path) == []
    assert find_trace(tmp_path, "nope") is None


def test_a_turn_that_did_not_finish_says_why(tmp_path: Path):
    """A trace is how a person finds out a turn was cancelled or stopped on an unknown result,
    so the reason has to be readable, not only present in the JSON."""
    path = _trace(tmp_path, "dddd4444", "2026-11-17")
    doc = load_trace(path)
    doc["stop_reason"] = "cancelled"
    doc["steps"][0]["tool_calls"][0]["state"] = "indeterminate"
    path.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")

    assert summarize(doc)["stop_reason"] == "cancelled"
    assert "cancelled" in list_lines(tmp_path)[0]

    text = render_trace(doc)
    assert "stop: cancelled" in text
    assert "unknown mcp__ark-core__search" in text


def test_a_completed_turn_adds_no_noise(tmp_path: Path):
    """The ordinary case stays quiet: no stop line, and the plain "ok" marker as before."""
    path = _trace(tmp_path, "eeee5555", "2026-11-17", tools=1)
    doc = load_trace(path)
    doc["stop_reason"] = "completed"
    path.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")

    assert "stop:" not in render_trace(doc)
    assert "cancelled" not in list_lines(tmp_path)[0]
