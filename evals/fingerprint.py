"""The experiment fingerprint: which code, which model, which config, which dataset.

One report is only comparable with another when both carry the same four facts, so every
entry point in ``evals/`` records them through this module instead of inventing its own
field names. Stdlib only, like the rest of ``evals/``: the gate has to run in a bare
checkout without the workspace installed.

The provider *keys* are named, never read. A report is archived and pasted into issues, and
a leaked key there is the one mistake this module must make impossible.
"""

from __future__ import annotations

import functools
import hashlib
import os
import subprocess
from pathlib import Path
from typing import Mapping

ROOT = Path(__file__).resolve().parent.parent
UNKNOWN = "unknown"
NONE = "none"

#: Provider keys an eval run may authenticate with. Only their presence is recorded.
PROVIDER_KEYS = (
    "ANTHROPIC_API_KEY",
    "DEEPSEEK_API_KEY",
    "GEMINI_API_KEY",
    "OPENAI_API_KEY",
    "OPENROUTER_API_KEY",
)

#: Model knobs whose *effective* value changes what a run means.
MODEL_ENV = (
    ("chat", "ARK_CHAT_MODEL"),
    ("chat_api_base", "ARK_CHAT_API_BASE"),
    ("extract", "ARK_EXTRACT_MODEL"),
    ("extract_api_base", "ARK_EXTRACT_API_BASE"),
)


@functools.lru_cache(maxsize=None)
def code_version(root: Path = ROOT) -> str:
    """The short commit hash of the checkout ``root`` lives in, or ``unknown``.

    Identity is observability: a copied tree, a tarball or a missing git binary must not
    break the report, it must only stop the run from claiming to be a specific commit.

    Cached per checkout because a commit cannot change underneath a running process. One
    report used to answer "unknown" while the test asserting against it re-ran ``git``
    successfully — under a loaded test suite the subprocess can lose its 10-second race,
    and the report then failed to carry the fingerprint it was built for. One answer per
    checkout makes every reader of the identity agree, and spares the suite the spawn.
    """
    try:
        result = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=root,
            capture_output=True,
            text=True, encoding="utf-8",
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return UNKNOWN
    short = result.stdout.strip()
    if result.returncode != 0 or not short:
        return UNKNOWN
    return short


def config_snapshot(env: Mapping[str, str] | None = None) -> dict:
    """The effective model configuration, with provider key names but never their values."""
    env = os.environ if env is None else env
    return {
        "model": {name: env.get(variable) or None for name, variable in MODEL_ENV},
        "providers": sorted(key for key in PROVIDER_KEYS if env.get(key)),
    }


def model_label(env: Mapping[str, str] | None = None) -> str:
    """The chat model a report was produced with, or ``none`` when nothing was configured."""
    env = os.environ if env is None else env
    return env.get("ARK_CHAT_MODEL") or NONE


def dataset_version(path: Path | None = None, *, corpus: str | None = None) -> str | None:
    """Content hash of a dataset, so an edited case set cannot pass as the same set.

    ``path`` may be a dataset file or a directory of case files (the promoted cases are one
    JSON file each; the dataset is the set, hashed as a whole in name order so mtimes and
    directory listing order cannot change the answer). ``corpus`` passes a digest already
    computed over a directory of notes (a vault has no single file to hash).

    ``None`` means the suite scores no dataset at all — the handwritten cases work on
    throwaway vaults — which is different from an empty dataset, which still has a hash.
    """
    if corpus is not None:
        return corpus
    if path is None:
        return None
    root = Path(path)
    if root.is_dir():
        digest = hashlib.sha256()
        for member in sorted(p for p in root.rglob("*") if p.is_file()):
            digest.update(member.relative_to(root).as_posix().encode("utf-8") + b"\0")
            digest.update(member.read_bytes())
        return digest.hexdigest()
    if not root.is_file():
        return None
    return hashlib.sha256(root.read_bytes()).hexdigest()


def run_fingerprint(
    dataset: Path | None = None,
    env: Mapping[str, str] | None = None,
    corpus: str | None = None,
) -> dict:
    """The four fields every report records, in one place."""
    env = os.environ if env is None else env
    return {
        "ark_version": code_version(),
        "model": model_label(env),
        "config_snapshot": config_snapshot(env),
        "dataset_version": dataset_version(dataset, corpus=corpus),
    }
