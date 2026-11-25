"""Offline retrieval benchmark: Recall@5, MRR@5 and the two-character term hit rate.

The search rewrite has to be judged against a number, not a feeling, and the number has to
exist *before* the rewrite. This runs a set of real queries against a real `ark serve` on a
versioned synthetic vault, through the same ``search`` tool every host calls — so it measures
the ranking a user actually gets, and it keeps measuring it if the index internals change.

No model, no provider key: retrieval is deterministic, so the benchmark runs in any checkout.

    python evals/retrieval.py                                  # the shipped synthetic vault
    python evals/retrieval.py --vault E:\\path\\to\\vault         # a real vault (read-only)
    python evals/retrieval.py --out baseline.json --k 5

The exit code is 0 for a completed measurement whatever the scores are: quality is an
acceptance metric the maintainer records and compares, not a gate that fails a laptop. Exit 2
means the measurement could not be taken (no vault, server did not start, malformed case set).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import fingerprint  # noqa: E402

#: What a case is asking retrieval to prove.
#: - ``two_char``: a bare CJK term of two characters, the trigram index's blind spot.
#: - ``multi_word``: several words trying to be specific, where one modifier is a decoy.
#: - ``cross_note``: a theme carried by several notes, of which one is the entry point.
KINDS = ("two_char", "multi_word", "cross_note")

DEFAULT_K = 5
DEFAULT_SET = HERE / "retrieval" / "cases.jsonl"
DEFAULT_FIXTURE = HERE / "retrieval" / "fixture"
CJK = "\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff"
CJK_RUN = __import__("re").compile(f"[{CJK}]+")


class SetFormatError(ValueError):
    """A case file or fixture does not follow the documented shape."""


# --- metrics ------------------------------------------------------------------------------


def _ranks(rows: list) -> list[int | None]:
    return [rank if isinstance(rank, int) and rank >= 1 else None for rank in rows]


def recall_at(ranks: list, k: int = DEFAULT_K) -> float:
    """Share of queries whose target is among the first ``k`` results."""
    ranks = _ranks(ranks)
    if not ranks:
        return 0.0
    return sum(1 for rank in ranks if rank is not None and rank <= k) / len(ranks)


def mrr_at(ranks: list, k: int = DEFAULT_K) -> float:
    """Mean reciprocal rank over *all* queries: a miss scores 0 and pulls the mean down."""
    ranks = _ranks(ranks)
    if not ranks:
        return 0.0
    total = sum(1.0 / rank if rank is not None and rank <= k else 0.0 for rank in ranks)
    return total / len(ranks)


def two_char_terms(query: str) -> list[str]:
    """The two-character CJK terms a query asks the index to see.

    A query's CJK run of length n yields its adjacent bigrams. These are exactly the tokens
    the current trigram index cannot serve, so naming them separately is what turns "search
    got worse" into "short terms regressed again".
    """
    found: list[str] = []
    for run in CJK_RUN.findall(query):
        for start in range(len(run) - 1):
            term = run[start : start + 2]
            if term not in found:
                found.append(term)
    return found


def two_char_hit_rate(rows: list[dict]) -> float | None:
    """Share of term-bearing queries whose target was found; ``None`` when none had a term.

    ``None`` is not zero: a set with no short-term queries has nothing to say about short
    terms, and reporting 0 would read as a total failure of something never tested.
    """
    bearing = [row for row in rows if row.get("two_char_terms")]
    if not bearing:
        return None
    return sum(1 for row in bearing if row["two_char_hit"]) / len(bearing)


# --- the case set -------------------------------------------------------------------------


def _read_jsonl(path: Path) -> list[tuple[int, dict]]:
    rows = []
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError as e:
            raise SetFormatError(f"{path.name}:{number}: not valid JSON ({e.msg})") from None
        if not isinstance(row, dict):
            raise SetFormatError(f"{path.name}:{number}: each line must be a JSON object")
        rows.append((number, row))
    return rows


def _text(row: dict, field: str, where: str) -> str:
    value = row.get(field)
    if not isinstance(value, str) or not value.strip():
        raise SetFormatError(f"{where}: {field} must be a non-empty string")
    return value


def load_cases(path: Path) -> list[dict]:
    """Read and validate a case set. Every case names one query and one target note."""
    cases, seen = [], set()
    for number, row in _read_jsonl(path):
        where = f"{path.name}:{number}"
        case_id = _text(row, "id", where)
        _text(row, "query", where)
        _text(row, "target", where)
        _text(row, "rationale", where)
        kind = _text(row, "kind", where)
        if kind not in KINDS:
            raise SetFormatError(f"{where}: kind must be one of {', '.join(KINDS)}")
        if case_id in seen:
            raise SetFormatError(f"{where}: duplicate id '{case_id}'")
        seen.add(case_id)
        cases.append({"id": case_id, "query": row["query"], "target": row["target"],
                      "kind": kind, "rationale": row["rationale"]})
    return cases


def load_fixture(root: Path) -> dict[str, str]:
    """The synthetic vault a benchmark runs on: vault-relative path -> note text."""
    root = Path(root)
    if not root.is_dir():
        raise SetFormatError(f"{root} is not a fixture directory")
    return {path.relative_to(root).as_posix(): path.read_text(encoding="utf-8")
            for path in sorted(root.rglob("*.md"))}


def fixture_version(fixture: dict[str, str]) -> str:
    """One digest over the whole vault, so a changed fixture cannot pass as the same dataset."""
    import hashlib

    joined = "\n".join(f"{rel}\0{fixture[rel]}" for rel in sorted(fixture))
    return hashlib.sha256(joined.encode("utf-8")).hexdigest()


# --- scoring ------------------------------------------------------------------------------


def score_case(case: dict, results: list[str]) -> dict:
    """One query's outcome: where the target ranked, or how far past the cutoff it sat."""
    paths = [str(path) for path in results]
    found_at = paths.index(case["target"]) + 1 if case["target"] in paths else None
    hit = found_at is not None and found_at <= DEFAULT_K
    terms = two_char_terms(case["query"])
    return {
        "id": case["id"],
        "kind": case["kind"],
        "query": case["query"],
        "target": case["target"],
        "results": paths,
        "rank": found_at if hit else None,
        "found_at": found_at,
        "hit": hit,
        "two_char_terms": terms,
        "two_char_hit": hit,
    }


def build_report(rows: list[dict], dataset_version: str | None, run: dict, k: int = DEFAULT_K) -> dict:
    """The report a run leaves behind: metrics, per-kind breakdown, misses, and the fingerprint.

    ``dataset_version`` is written here rather than trusted from ``run``: the caller may hand
    over a partial fingerprint (a test, a caller that only knows the code version), and a
    report without the dataset it scored is not comparable with the next one.
    """
    ranks = [row["rank"] if row["hit"] else (row["found_at"] or None) for row in rows]
    by_kind = {}
    for kind in KINDS:
        of_kind = [row for row in rows if row["kind"] == kind]
        if not of_kind:
            continue
        by_kind[kind] = {
            "queries": len(of_kind),
            "recall@5": recall_at([row["rank"] for row in of_kind], k),
            "mrr@5": mrr_at([row["rank"] for row in of_kind], k),
        }
    return {
        "run": {**run, "dataset_version": dataset_version},
        "k": k,
        "metrics": {
            "queries": len(rows),
            "recall@5": recall_at(ranks, k),
            "mrr@5": mrr_at(ranks, k),
            "two_char_hit_rate": two_char_hit_rate(rows),
        },
        "by_kind": by_kind,
        "misses": [
            {"id": row["id"], "query": row["query"], "target": row["target"], "found_at": row["found_at"]}
            for row in rows
            if not row["hit"]
        ],
    }


# --- running it against a real server ------------------------------------------------------


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _hits(answer) -> list[dict]:
    """The hit dicts of one `search` answer.

    The MCP layer also serialises a single-element result as a bare JSON object rather than an
    array, so reading ``content[0].text`` alone silently yields zero hits and every case looks
    like a total retrieval failure. ``structured_content`` is the contract the host consumes;
    the text form is the fallback for a server that does not attach it.
    """
    structured = getattr(answer, "structured_content", None) or {}
    hits = structured.get("result") if isinstance(structured, dict) else None
    if hits is None:
        text = answer.content[0].text if answer.content else "[]"
        try:
            hits = json.loads(text)
        except json.JSONDecodeError:
            hits = []
    if isinstance(hits, dict):
        hits = [hits]
    return [hit for hit in hits if isinstance(hit, dict)]


def _git(vault: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-c", "user.name=eval", "-c", "user.email=eval@example.com", *args],
        cwd=vault, check=True, capture_output=True,
    )


def prepare_vault(root: Path, fixture: dict[str, str]) -> Path:
    """Write the fixture into ``root`` as a git vault with Core's init files."""
    for rel, text in fixture.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
    (root / "ark.toml").write_text(
        f'vault = "{root.as_posix()}"\n\n[core]\nlisten = "127.0.0.1:{_free_port()}"\n', encoding="utf-8"
    )
    _git(root, "init", "-q")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "--allow-empty", "-m", "retrieval fixture")
    subprocess.run([sys.executable, "-m", "ark_core", "init"], cwd=root, check=True, capture_output=True)
    return root


def _read_token(vault: Path) -> str:
    for line in (vault / ".env").read_text(encoding="utf-8").splitlines():
        key, _, value = line.partition("=")
        if key == "ARK_TOKEN":
            return value
    raise RuntimeError(f"{vault / '.env'} has no ARK_TOKEN")


def _listen(vault: Path) -> tuple[str, int]:
    import tomllib

    data = tomllib.loads((vault / "ark.toml").read_text(encoding="utf-8"))
    host, _, port = str(data["core"]["listen"]).rpartition(":")
    return host, int(port)


class Serve:
    """A real `ark serve` on the benchmark vault, torn down when the run ends."""

    def __init__(self, vault: Path):
        self.vault = vault
        self.host, self.port = _listen(vault)
        self.token = _read_token(vault)
        self.url = f"http://{self.host}:{self.port}/mcp"
        self.log_path = vault / ".ark" / "retrieval-serve.log"
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        self._log = self.log_path.open("wb")  # noqa: SIM115 - closed in close()
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "ark_core", "serve"],
            cwd=vault, stdout=self._log, stderr=subprocess.STDOUT,
        )
        self._wait_until_listening()

    def _wait_until_listening(self) -> None:
        deadline = time.monotonic() + 120
        while time.monotonic() < deadline:
            if self.proc.poll() is not None:
                raise RuntimeError(self.log_path.read_text(encoding="utf-8", errors="replace"))
            with socket.socket() as sock:
                sock.settimeout(0.2)
                if sock.connect_ex((self.host, self.port)) == 0:
                    return
            time.sleep(0.1)
        raise RuntimeError("ark serve did not start listening in time")

    def search_many(self, queries: list[str], limit: int) -> list[list[str]]:
        return asyncio.run(self._search_many(queries, limit))

    async def _search_many(self, queries: list[str], limit: int) -> list[list[str]]:
        import httpx2
        from mcp import Client
        from mcp.client.streamable_http import streamable_http_client

        results: list[list[str]] = []
        async with httpx2.AsyncClient(headers={"Authorization": f"Bearer {self.token}"}) as http:
            async with Client(streamable_http_client(self.url, http_client=http)) as client:
                for query in queries:
                    answer = await client.call_tool("search", {"query": query, "limit": limit})
                    results.append([hit["path"] for hit in _hits(answer) if "path" in hit])
        return results

    def close(self) -> None:
        self.proc.terminate()
        try:
            self.proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            self.proc.kill()
        self._log.close()


def run(vault: Path, cases: list[dict], dataset_version: str, limit: int) -> dict:
    """Ask the running Core one query per case, then score the answers."""
    serve = Serve(vault)
    try:
        answers = serve.search_many([case["query"] for case in cases], limit)
    finally:
        serve.close()
    rows = [score_case(case, answer) for case, answer in zip(cases, answers)]
    return build_report(rows, dataset_version, fingerprint.run_fingerprint(corpus=dataset_version))


def _print_report(report: dict) -> None:
    metrics = report["metrics"]
    print(f"queries: {metrics['queries']}")
    print(f"Recall@{report['k']}: {metrics['recall@5']:.3f}")
    print(f"MRR@{report['k']}:    {metrics['mrr@5']:.3f}")
    rate = metrics["two_char_hit_rate"]
    print(f"two-char hit rate: {'n/a' if rate is None else f'{rate:.3f}'}")
    for kind, numbers in report["by_kind"].items():
        print(f"  {kind:<11} {numbers['queries']:>3} q  recall {numbers['recall@5']:.3f}  mrr {numbers['mrr@5']:.3f}")
    if report["misses"]:
        print(f"misses ({len(report['misses'])}):")
        for miss in report["misses"]:
            where = "not returned" if miss["found_at"] is None else f"rank {miss['found_at']}"
            print(f"  - {miss['id']}: {miss['query']!r} -> {miss['target']} ({where})")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Offline retrieval baseline (no model needed)")
    parser.add_argument("--vault", type=Path, default=None,
                        help="measure a real vault (read-only); default: the shipped synthetic fixture")
    parser.add_argument("--cases", type=Path, default=DEFAULT_SET, help="the query set (JSONL)")
    parser.add_argument("--fixture", type=Path, default=DEFAULT_FIXTURE,
                        help="the synthetic vault used when --vault is not given")
    parser.add_argument("--k", type=int, default=DEFAULT_K, help="the cutoff the metrics report")
    parser.add_argument("--out", type=Path, default=None, help="write the report here as JSON")
    args = parser.parse_args(argv)

    if args.k < 1:
        print("retrieval: --k must be at least 1", file=sys.stderr)
        return 2
    try:
        cases = load_cases(args.cases)
    except (SetFormatError, OSError) as e:
        print(f"retrieval: {e}", file=sys.stderr)
        return 2
    if not cases:
        print(f"retrieval: {args.cases} has no cases", file=sys.stderr)
        return 2

    scratch = None
    try:
        if args.vault is not None:
            vault = args.vault
            if not vault.is_dir() or not (vault / "ark.toml").is_file():
                print(f"retrieval: {vault} is not an Ark vault (no ark.toml there)", file=sys.stderr)
                return 2
            dataset_version = fingerprint.dataset_version(args.cases) or ""
        else:
            try:
                fixture = load_fixture(args.fixture)
            except (SetFormatError, OSError) as e:
                print(f"retrieval: {e}", file=sys.stderr)
                return 2
            dataset_version = fixture_version(fixture)
            scratch = Path(tempfile.mkdtemp(prefix="ark-retrieval-"))
            vault = prepare_vault(scratch / "vault", fixture)
        report = run(vault, cases, dataset_version, max(args.k, DEFAULT_K))
    except Exception as e:  # a benchmark that cannot run is exit 2, never a silent pass
        print(f"retrieval: {e}", file=sys.stderr)
        return 2
    finally:
        if scratch is not None:
            shutil.rmtree(scratch, ignore_errors=True)

    _print_report(report)
    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"-> {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
