"""Docs hold no ASCII control characters (a Windows path like E:\vibe_coding written through a
non-raw Python string turns \v into one and silently corrupts the file)."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


def test_docs_contain_no_control_characters():
    files = [
        ROOT / "README.md",
        ROOT / "INSTALL-FOR-AGENT.md",
        ROOT / "GLOSSARY.md",
        *ROOT.glob("Publish_docs/**/*.md"),
        *ROOT.glob("docs/**/*.md"),
        *ROOT.glob("examples/**/*.md"),
        *ROOT.glob("skills/**/*.md"),
    ]
    bad = [str(f.relative_to(ROOT)) for f in files if f.exists() and CONTROL.search(f.read_text(encoding="utf-8"))]
    assert not bad, f"control characters in {bad}"
