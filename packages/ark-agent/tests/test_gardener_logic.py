"""The gardener's job view, as pure logic: what a poll costs, and what a report may show.

`GET /v1/plugins/gardener/jobs` re-renders **every** job on every poll, and the workbench polls
it while anything is queued or running. The expensive branch is the one for a terminal job whose
`result` slot the finish callback has not filled yet: it parses the raw answer and then filters
every deletion suggestion through Core's `read` (one call per candidate). With many jobs in a
vault that is O(jobs x candidates) reads per poll, on a 15-second cycle, forever - for jobs that
will themselves never change, because a terminal record's `result` is the callback's job.

So the fallback is bounded: it applies only while the report could still become stored - i.e. to
a terminal job whose delivery is not yet claimed - and a job whose callback has already run (or
whose plugin is not loaded, so no callback is owed) answers from `result` alone. The assertions
here count `read` calls against a fake context, which is the only way to see the cost: the HTTP
seam cannot distinguish "answered from the record" from "recomputed the same answer".

Public behaviour that must not change: a terminal job with a usable report still shows its
suggestions when that report really was filtered (the callback path), and a missing/failed report
still shows the pinned sentence. These are covered end-to-end in `test_gardener_serve.py`; this
file pins the cost and the short-circuit.
"""

import importlib.util
from pathlib import Path

import pytest

SPEC = importlib.util.spec_from_file_location(
    "gardener_backend", Path(__file__).resolve().parents[3] / "plugins" / "gardener" / "backend.py")
backend = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(backend)


@pytest.fixture(autouse=True)
def _clean_report_memo():
    """The filter memo is process-global by design, so each test starts from an empty one.

    Not a test-only seam: `_FILTERED` is the module's own state, and clearing it is the same shape
    a process restart gives the plugin. Without this a job id reused across tests would be served
    another test's derivation, which would hide exactly the keying bug the tests below exist for.
    """
    backend._FILTERED.clear()
    yield
    backend._FILTERED.clear()

MATURE = "整理/甲乙.md"

#: A report as the *parser* answers it: `_deletions` adds `outcome: None`, which the page reads as
#: "not decided yet". The fixtures below go through `job_view`, so they must carry that shape -
#: hand-writing the pre-parse shape here would hide a producer gap.
REPORT = {
    "created": [{"path": MATURE, "sources": ["笔记/甲.md", "笔记/乙.md"]}],
    "modified": [],
    "deletions": [
        {"path": "笔记/甲.md", "absorbed_by": MATURE, "reason": "已被吸收", "outcome": None},
        {"path": "笔记/乙.md", "absorbed_by": MATURE, "reason": "已被吸收", "outcome": None},
    ],
}

#: What the model writes in its fence: the same three keys, with no `outcome` (it is not the
#: model's field). `parse_report` is what adds it.
FENCED_REPORT = {
    "created": REPORT["created"],
    "modified": [],
    "deletions": [
        {key: value for key, value in row.items() if key != "outcome"}
        for row in REPORT["deletions"]
    ],
}


class CountingCtx:
    """The smallest `ctx` `job_view` needs, counting the Core `read`s it causes.

    `read` is the expensive call in the fallback (`_may_delete` opens one note per suggestion),
    so it is the observable. `fails` answers a missing note the way Core does - a `ValueError`.
    """

    def __init__(self, *, readonly=(), ai_exclude=(), fails=()):
        self.reads = []
        self.readonly = list(readonly)
        self.ai_exclude = _Dirs(ai_exclude)
        self._fails = set(fails)
        self.vault = _Vault()

    async def call_tool(self, name, arguments):
        assert name == "read", name  # the fallback must not reach for anything else
        path = arguments["path"]
        self.reads.append(path)
        if path in self._fails:
            raise ValueError(f"note not found: {path}")
        return "---\n---\n\n# note\n\nbody\n"


class _Vault:
    """The one `ctx.vault` call `job_view` makes: reading a job's execution record note."""

    def __init__(self):
        self.written = {}

    async def read(self, path):
        if path not in self.written:
            raise ValueError(f"no such note: {path}")
        return self.written[path]


class _Dirs:
    """Stand-in for `ark_core.config.ExcludeDirs`' one method `_may_delete` uses."""

    def __init__(self, prefixes=()):
        self._prefixes = [str(prefix).strip().strip("/\\") for prefix in prefixes]

    def matches(self, path):
        return any(path == prefix or path.startswith(f"{prefix}/") for prefix in self._prefixes)


def record(*, status="succeeded", result=None, kind="synthesize", job_id="job-1",
           ended_at="2026-12-01T00:00:02+08:00"):
    """One job record as the engine writes it, with the report text the model answered."""
    return {
        "id": job_id,
        "plugin": "gardener",
        "kind": kind,
        "input": {"prompt": "整理", "entry": "paths", "folder": "整理/",
                  "material": None, "target": None,
                  "sources": [{"path": "笔记/甲.md", "content_hash": "a"},
                              {"path": "笔记/乙.md", "content_hash": "b"}]},
        "exclude_tools": ["delete"],
        "allow_tools": None,
        "status": status,
        "created_at": "2026-12-01T00:00:00+08:00",
        "started_at": "2026-12-01T00:00:01+08:00",
        "ended_at": ended_at,
        "result_text": "",
        "result": result,
        "error": None,
        "commit": "abc1234",
        "usage": {"input": 10, "output": 5},
        "session_id": f"job-{job_id}",
    }


def fenced(report) -> str:
    import json
    return ("已整理。\n\n```gardener-report\n"
            + json.dumps(report, ensure_ascii=False) + "\n```\n")


def asyncio_run(coroutine):
    import asyncio
    return asyncio.run(coroutine)


# --- the answer itself is unchanged -------------------------------------------------------------


def test_a_job_whose_callback_already_stored_the_report_costs_no_reads():
    """The `result` slot is the callback's filtered answer, so the view must not refilter it.

    This is the normal terminal state: the engine writes the terminal record, then the finish
    callback fills `result`. Once it has, every poll for the rest of the vault's life must be a
    record read, not a vault scan.
    """
    ctx = CountingCtx()
    job = record(result=REPORT)

    view = asyncio_run(backend.job_view(ctx, job))

    assert ctx.reads == []
    assert view["report"] == REPORT
    assert view["report_is_valid"] is True


def test_a_terminal_job_with_an_unfiltered_report_is_still_parsed_and_filtered():
    """The other half of the two-path rule: before the callback runs, the view recomputes.

    A poll can land in the window between the terminal write and the callback, and showing
    "报告格式无效" for a perfectly good report there would be a lie. So the fallback is kept -
    it is memoized, not removed.
    """
    ctx = CountingCtx()
    job = record(job_id="job-unstored")
    job["result_text"] = fenced(FENCED_REPORT)

    view = asyncio_run(backend.job_view(ctx, job))

    # Reads are in the order the report lists its suggestions.
    assert ctx.reads == ["笔记/甲.md", "笔记/乙.md"]
    assert view["report"] == REPORT
    assert view["report_is_valid"] is True


def test_a_repeated_poll_of_the_same_unstored_report_costs_no_second_read():
    """The poll cost, which is the whole point of the memo.

    `GET /jobs` re-renders every job on a 15 s cycle while anything is queued, and the fallback
    branch does one Core `read` per deletion suggestion. On a vault with many junction jobs that
    is O(jobs x candidates) reads per poll, forever, so the derivation is memoized by
    `(job id, the exact answer text)`: the first poll pays, the rest are a dict lookup.
    """
    ctx = CountingCtx()
    job = record(job_id="job-repeat")
    job["result_text"] = fenced(FENCED_REPORT)

    first = asyncio_run(backend.job_view(ctx, job))
    after_first = len(ctx.reads)
    second = asyncio_run(backend.job_view(ctx, job))
    third = asyncio_run(backend.job_view(ctx, job))

    assert after_first == 2, ctx.reads  # one read per suggestion, the first time only
    assert len(ctx.reads) == after_first, f"a poll re-read the vault: {ctx.reads}"
    # And the memoized answer is the same answer, not a different one.
    assert first["report"] == second["report"] == third["report"] == REPORT


def test_a_changed_answer_is_a_new_derivation_not_a_stale_answer():
    """The memo's key includes the answer text, so a rewritten report cannot serve the old one.

    This is what makes it a memo rather than a cache with an invalidation problem: there is no
    event to miss, because a different text is a different key.
    """
    ctx = CountingCtx()
    job = record(job_id="job-changed")
    job["result_text"] = fenced(FENCED_REPORT)
    asyncio_run(backend.job_view(ctx, job))
    reads_after_first = len(ctx.reads)

    narrowed = {**FENCED_REPORT, "deletions": [FENCED_REPORT["deletions"][0]]}
    job["result_text"] = fenced(narrowed)
    view = asyncio_run(backend.job_view(ctx, job))

    assert len(ctx.reads) > reads_after_first
    assert [row["path"] for row in view["report"]["deletions"]] == ["笔记/甲.md"]


def test_the_fallback_drops_the_suggestions_the_vault_refuses():
    """It is the same filter, so its three refusals still apply on the fallback path."""
    ctx = CountingCtx(readonly=["raw"], fails=["笔记/乙.md"])
    job = record(job_id="job-refusals")
    job["result_text"] = fenced({**FENCED_REPORT, "deletions": [
        {"path": "笔记/甲.md", "absorbed_by": MATURE, "reason": "已被吸收"},
        {"path": "笔记/乙.md", "absorbed_by": MATURE, "reason": "不存在"},
        {"path": "raw/原始.md", "absorbed_by": MATURE, "reason": "只读目录"},
        {"path": "私人/日记.md", "absorbed_by": MATURE, "reason": "ai_exclude"},
    ]})
    ctx.ai_exclude = _Dirs(["私人"])

    view = asyncio_run(backend.job_view(ctx, job))

    assert [row["path"] for row in view["report"]["deletions"]] == ["笔记/甲.md"]


def test_an_unusable_report_still_shows_no_report_and_no_suggestion():
    """A job whose answer has no fence is "report invalid", not an empty report."""
    ctx = CountingCtx()
    job = record()
    job["result_text"] = "我整理了一下，但忘了附报告。"

    view = asyncio_run(backend.job_view(ctx, job))

    assert view["report"] is None
    assert view["report_is_valid"] is False
    assert ctx.reads == []  # nothing to filter, so nothing was read


def test_a_plan_job_never_enters_the_report_path():
    """`plan_facts` answers first, so a plan costs no reads at all."""
    ctx = CountingCtx()
    job = record(kind="plan")
    job["input"] = {"prompt": "规划", "scope": "vault", "text": None, "candidates": []}
    job["result_text"] = "```gardener-plan\n{\"clusters\": []}\n```\n"

    view = asyncio_run(backend.job_view(ctx, job))

    assert ctx.reads == []
    assert view["report"] is None
