"""Test skill discovery and loading."""
from pathlib import Path
import pytest


def test_discovers_skills_from_installation(tmp_path):
    """Skill discovery finds skills in the installation skills/ directory."""
    # Arrange: create installation skills directory with one skill
    install_dir = tmp_path / "install"
    skills_dir = install_dir / "skills" / "test-skill"
    skills_dir.mkdir(parents=True)

    skill_file = skills_dir / "SKILL.md"
    skill_file.write_text("""---
name: test-skill
description: A test skill
---

# Test Skill

This is test content.
""")

    vault = tmp_path / "vault"
    vault.mkdir()

    user_home = tmp_path / "home"
    user_home.mkdir()

    # Act: discover skills
    from ark_agent.skills import discover_skills
    skills = discover_skills(install_dir, vault, user_home)

    # Assert: found the installation skill
    assert len(skills) == 1
    assert skills[0]["name"] == "test-skill"
    assert skills[0]["description"] == "A test skill"
