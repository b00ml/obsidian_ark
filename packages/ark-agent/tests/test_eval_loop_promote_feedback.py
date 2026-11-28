"""The offline promotion of a thumbs-down record into a regression case, without a key.

`evals/loop.py` lives outside the pytest tree, so its CLI entry is driven as a subprocess
against a hand-written trace and sidecar: no model, no serve, and — via `--out` — no write
into the repository's own `evals/cases/`. The boundary the ticket guards is the one between
the runtime packages and this script: nothing under `packages/*/src` may import `evals`,
which the last test pins.
"""

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
LOOP = ROOT / "evals" / "loop.py"

NOTE = "笔记/来源.md"
NOTE_TEXT = "# 来源\n\n结论 A 的原始出处。\n"


def run_cli(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(LOOP), *args],
        cwd=ROOT, capture_output=True, text=True, encoding="utf-8",
    )


def make_vault(tmp_path: Path) -> Path:
    vault = tmp_path / "vault"
    vault.mkdir()
    note = vault / NOTE
    note.parent.mkdir(parents=True, exist_ok=True)
    note.write_text(NOTE_TEXT, encoding="utf-8", newline="\n")
    return vault


def write_trace(vault: Path, turn_id: str, user: str) -> Path:
    doc = {
        "trace_version": 1,
        "turn_id": turn_id,
        "session_id": "sess-1",
        "mode": "summary",
        "started_at": "2026-11-28T09:00:00+00:00",
        "ended_at": "2026-11-28T09:00:05+00:00",
        "duration_ms": 5000,
        "model": {"name": "openai/fake", "max_steps": 20},
        "prompt": {"messages": [{"role": "user", "content": user}]},
        "steps": [
            {
                "round": 1,
                "tool_calls": [
                    {"call_id": "c1", "tool": "mcp__ark-core__read", "arguments": {"path": NOTE}}
                ],
            }
        ],
        "confirmations": [],
        "outcome": {"commit": None},
        "totals": {"input_tokens": 0, "output_tokens": 0, "model_calls": 1, "tool_calls": 1},
        "stop_reason": "completed",
        "error": None,
    }
    path = vault / ".ark" / "traces" / "2026-11-28" / f"{turn_id}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def append_feedback(vault: Path, turn_id: str, rating: str, **extra) -> None:
    record = {
        "turn_id": turn_id,
        "rating": rating,
        "category": None,
        "reason": None,
        "session_id": None,
        "recorded_at": "2026-11-28T09:01:00+00:00",
        "trace_path": None,
        **extra,
    }
    sidecar = vault / ".ark" / "turn-feedback.jsonl"
    sidecar.parent.mkdir(parents=True, exist_ok=True)
    with sidecar.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(record, ensure_ascii=False) + "\n")


def test_promote_feedback_by_turn_id_writes_a_case_with_the_complaint(tmp_path):
    vault = make_vault(tmp_path)
    turn_id = "11111111-1111-4111-8111-111111111111"
    write_trace(vault, turn_id, "来源笔记里结论 A 的依据是什么")
    append_feedback(
        vault, turn_id, "down",
        category="事实错误", reason="结论 A 与笔记不符",
        trace_path=".ark/traces/2026-11-28/{}.json".format(turn_id),
    )
    out = tmp_path / "cases"

    result = run_cli("promote-feedback", turn_id, "--vault", str(vault), "--out", str(out))

    assert result.returncode == 0, result.stderr
    # The command names where the case went: inside --out, never the repository's cases/.
    assert result.stdout.strip().startswith(f"wrote {out}")
    cases = list(out.glob("*.json"))
    assert len(cases) == 1
    case = json.loads(cases[0].read_text(encoding="utf-8"))
    assert case["turns"] == ["来源笔记里结论 A 的依据是什么"]
    assert case["source"]["turn_id"] == turn_id
    assert case["source"]["feedback"] == {
        "rating": "down", "category": "事实错误", "reason": "结论 A 与笔记不符",
    }
    assert case["notes"].startswith("用户点踩反馈")
    checks = {item["check"] for item in case["rubric"]}
    assert "no_error" in checks and "called" in checks
    assert case["fixture"][NOTE] == NOTE_TEXT  # the rerun sees the world the turn saw


def test_promote_feedback_without_an_id_takes_the_newest_thumbs_down(tmp_path):
    vault = make_vault(tmp_path)
    older = "22222222-2222-4222-8222-222222222222"
    newest_down = "33333333-3333-4333-8333-333333333333"
    thumbs_up = "44444444-4444-4444-8444-444444444444"
    write_trace(vault, older, "第一轮")
    write_trace(vault, newest_down, "第二轮")
    # A thumbs-up is not a bug report: it never promotes, even when it is the newest record.
    append_feedback(vault, older, "down")
    append_feedback(vault, newest_down, "down", reason="最新的一条点踩")
    append_feedback(vault, thumbs_up, "up")
    out = tmp_path / "cases"

    result = run_cli("promote-feedback", "--vault", str(vault), "--out", str(out))

    assert result.returncode == 0, result.stderr
    cases = list(out.glob("*.json"))
    assert len(cases) == 1
    case = json.loads(cases[0].read_text(encoding="utf-8"))
    assert case["source"]["turn_id"] == newest_down
    assert case["source"]["feedback"]["reason"] == "最新的一条点踩"


def test_promote_feedback_names_why_nothing_promoted(tmp_path):
    vault = make_vault(tmp_path)

    missing_file = run_cli("promote-feedback", "--vault", str(vault), "--out", str(tmp_path / "a"))
    assert missing_file.returncode != 0
    assert "turn-feedback" in missing_file.stderr

    append_feedback(vault, "55555555-5555-4555-8555-555555555555", "up")
    only_up = run_cli("promote-feedback", "--vault", str(vault), "--out", str(tmp_path / "b"))
    assert only_up.returncode != 0
    assert "no thumbs-down record" in only_up.stderr

    unknown = run_cli(
        "promote-feedback", "66666666-6666-4666-8666-666666666666",
        "--vault", str(vault), "--out", str(tmp_path / "c"),
    )
    assert unknown.returncode != 0
    assert "no turn-feedback record" in unknown.stderr


def test_runtime_packages_never_import_the_evals_script():
    """The promotion entry lives in `evals/`; the runtime must not lean on it."""
    offenders: list[str] = []
    for src in sorted((ROOT / "packages").glob("*/src/**/*.py")):
        text = src.read_text(encoding="utf-8")
        for line in text.splitlines():
            stripped = line.strip()
            if stripped.startswith(("import evals", "from evals")):
                offenders.append(f"{src}: {stripped}")
    assert offenders == []
