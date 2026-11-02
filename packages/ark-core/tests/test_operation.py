"""Tests for operation-tracked writes (ticket 04)."""

import asyncio
from pathlib import Path

import pytest

from ark_core.inprocess import connect_inprocess


@pytest.fixture
def vault(tmp_path):
    """A git-backed vault with one note."""
    v = tmp_path / "vault"
    (v / "test.md").parent.mkdir(parents=True, exist_ok=True)
    (v / "test.md").write_text("# Test\n\nOriginal content.\n", encoding="utf-8")

    import subprocess
    def _git(*args):
        subprocess.run(
            ["git", "-c", "user.name=test", "-c", "user.email=test@example.com", *args],
            cwd=v, check=True, capture_output=True,
        )
    _git("init", "-q")
    _git("add", "-A")
    _git("commit", "-q", "-m", "initial")

    # Create minimal ark.toml
    (v / "ark.toml").write_text(
        f'vault = "{v.as_posix()}"\n\n[core]\n',
        encoding="utf-8",
    )
    return v


def test_write_with_operation_id_defers_commit(vault: Path):
    """Write with operation ID executes but does not commit immediately."""

    async def run():
        async with connect_inprocess(vault) as session:
            # Write with operation ID
            result = await session.call_tool(
                "write",
                {"path": "test.md", "content": "# Test\n\nModified by agent.\n", "mode": "overwrite"},
                meta={"ark/operation": "op-001"}
            )
            assert not result.is_error

            # File should be modified
            assert (vault / "test.md").read_text() == "# Test\n\nModified by agent.\n"

            # But no commit should exist yet
            import subprocess
            log = subprocess.run(
                ["git", "log", "--oneline", "--all"],
                cwd=vault, capture_output=True, text=True, check=True
            )
            commits = [line for line in log.stdout.strip().split('\n') if line]
            assert len(commits) == 1  # Only the initial commit
            assert "initial" in commits[0]

    asyncio.run(run())
