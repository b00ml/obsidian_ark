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


def test_discovers_skills_from_all_three_locations(tmp_path):
    """Skills are discovered from installation, vault, and user home directories."""
    # Arrange: create skills in all three locations
    install_dir = tmp_path / "install"
    (install_dir / "skills" / "skill-a" ).mkdir(parents=True)
    (install_dir / "skills" / "skill-a" / "SKILL.md").write_text("""---
name: skill-a
description: From installation
---
Content A
""")

    vault = tmp_path / "vault"
    (vault / ".agents" / "skills" / "skill-b").mkdir(parents=True)
    (vault / ".agents" / "skills" / "skill-b" / "SKILL.md").write_text("""---
name: skill-b
description: From vault
---
Content B
""")

    user_home = tmp_path / "home"
    (user_home / ".agents" / "skills" / "skill-c").mkdir(parents=True)
    (user_home / ".agents" / "skills" / "skill-c" / "SKILL.md").write_text("""---
name: skill-c
description: From user home
---
Content C
""")

    # Act
    from ark_agent.skills import discover_skills
    skills = discover_skills(install_dir, vault, user_home)

    # Assert: found all three skills
    assert len(skills) == 3
    skill_names = {s["name"] for s in skills}
    assert skill_names == {"skill-a", "skill-b", "skill-c"}


def test_same_name_skills_first_wins(tmp_path):
    """When skills have the same name, the first found (by search order) wins."""
    # Arrange: create same-named skill in all three locations
    install_dir = tmp_path / "install"
    (install_dir / "skills" / "duplicate").mkdir(parents=True)
    (install_dir / "skills" / "duplicate" / "SKILL.md").write_text("""---
name: duplicate
description: From installation (should win)
---
Installation content
""")

    vault = tmp_path / "vault"
    (vault / ".agents" / "skills" / "duplicate").mkdir(parents=True)
    (vault / ".agents" / "skills" / "duplicate" / "SKILL.md").write_text("""---
name: duplicate
description: From vault (should be skipped)
---
Vault content
""")

    user_home = tmp_path / "home"
    (user_home / ".agents" / "skills" / "duplicate").mkdir(parents=True)
    (user_home / ".agents" / "skills" / "duplicate" / "SKILL.md").write_text("""---
name: duplicate
description: From user home (should be skipped)
---
User home content
""")

    # Act
    from ark_agent.skills import discover_skills
    skills = discover_skills(install_dir, vault, user_home)

    # Assert: only one skill, from installation
    assert len(skills) == 1
    assert skills[0]["name"] == "duplicate"
    assert skills[0]["description"] == "From installation (should win)"


