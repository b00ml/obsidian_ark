"""Regenerate persona.md from the Skill sources.

    python examples/astrbot/build_persona.py

persona.md is the bodies (frontmatter stripped) of the Skills below, joined by one blank line.
The Skills are the only source; edit them, then run this script.
"""

import re
from pathlib import Path

HERE = Path(__file__).resolve().parent
SKILLS = HERE.parents[1] / "skills"
ORDER = ("ark-protocol", "ask", "collect", "summarize", "organize", "review-memory")


def skill_body(name: str) -> str:
    text = (SKILLS / name / "SKILL.md").read_text(encoding="utf-8")
    match = re.match(r"---\n.*?\n---\n(.*)\Z", text, re.DOTALL)
    if not match:
        raise SystemExit(f"skills/{name}/SKILL.md has no frontmatter")
    return match.group(1).strip()


def build_persona() -> str:
    return "\n\n".join(skill_body(name) for name in ORDER) + "\n"


if __name__ == "__main__":
    (HERE / "persona.md").write_text(build_persona(), encoding="utf-8", newline="\n")
