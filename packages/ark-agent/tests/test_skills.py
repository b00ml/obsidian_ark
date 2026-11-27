"""Test skill discovery and loading."""
import pytest

from ark_agent.skills import discover_skills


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


def test_skips_skills_with_bad_frontmatter(tmp_path):
    """Skills missing name or description in frontmatter are skipped."""
    install_dir = tmp_path / "install"
    skills_dir = install_dir / "skills"
    skills_dir.mkdir(parents=True)

    # Missing name
    (skills_dir / "no-name").mkdir()
    (skills_dir / "no-name" / "SKILL.md").write_text("""---
description: Has description but no name
---
Content
""")

    # Missing description
    (skills_dir / "no-desc").mkdir()
    (skills_dir / "no-desc" / "SKILL.md").write_text("""---
name: no-desc
---
Content
""")

    # No frontmatter at all
    (skills_dir / "no-frontmatter").mkdir()
    (skills_dir / "no-frontmatter" / "SKILL.md").write_text("""# No Frontmatter

Just content.
""")

    # Valid skill for comparison
    (skills_dir / "valid").mkdir()
    (skills_dir / "valid" / "SKILL.md").write_text("""---
name: valid
description: A valid skill
---
Content
""")

    vault = tmp_path / "vault"
    vault.mkdir()
    user_home = tmp_path / "home"
    user_home.mkdir()

    # Act
    from ark_agent.skills import discover_skills
    skills = discover_skills(install_dir, vault, user_home)

    # Assert: only the valid skill was discovered
    assert len(skills) == 1
    assert skills[0]["name"] == "valid"


def test_load_skill_returns_full_content(tmp_path):
    """ark_load_skill returns the full skill content for a known skill."""
    # Arrange: create a skill and discover it
    install_dir = tmp_path / "install"
    (install_dir / "skills" / "test-skill").mkdir(parents=True)
    skill_content = """---
name: test-skill
description: A test skill
---

# Test Skill

This is the full content of the skill.
It should be returned by ark_load_skill.
"""
    (install_dir / "skills" / "test-skill" / "SKILL.md").write_text(skill_content)

    vault = tmp_path / "vault"
    vault.mkdir()
    user_home = tmp_path / "home"
    user_home.mkdir()

    from ark_agent.skills import discover_skills, load_skill

    skills = discover_skills(install_dir, vault, user_home)

    # Act: load the skill
    content = load_skill("test-skill", skills)

    # Assert: returns full content
    assert content == skill_content


def test_load_skill_unknown_name_returns_error(tmp_path):
    """ark_load_skill returns an error for unknown skill names."""
    install_dir = tmp_path / "install"
    vault = tmp_path / "vault"
    vault.mkdir()
    user_home = tmp_path / "home"
    user_home.mkdir()

    from ark_agent.skills import discover_skills, load_skill

    skills = discover_skills(install_dir, vault, user_home)

    # Act & Assert: loading unknown skill raises error
    with pytest.raises(ValueError, match="Unknown skill"):
        load_skill("unknown-skill", skills)


def test_default_install_dir_holds_the_built_in_skills():
    """The agent's default skills root is the directory that actually contains `skills/`.

    It used to be a fixed number of `parent` hops from `agent.py`, which resolved to
    `main/packages` — a directory with no `skills/` — so no built-in Skill was ever discovered and
    the agent improvised its answer instead of loading the Skill that says how to do the task.
    """
    from ark_agent.agent import _skills_root

    root = _skills_root()

    assert (root / "skills").is_dir()
    names = {p.name for p in (root / "skills").iterdir() if (p / "SKILL.md").is_file()}
    assert {"ark-protocol", "organize", "review-memory", "summarize"} <= names


def test_a_skill_may_declare_the_tool_groups_it_needs(tmp_path):
    """`metadata.ark_toolsets` is the Agent Skills-compatible string form: comma-separated names."""
    install_dir = tmp_path / "install"
    write_skill(install_dir, "collector", extra=(
        "metadata:\n  ark_toolsets: ext:ark-article, plugin:collect\n"))

    skills = discover_skills(install_dir, tmp_path / "vault", tmp_path / "home")

    assert skills[0]["toolsets"] == ["ext:ark-article", "plugin:collect"]


def test_a_skill_without_the_metadata_declares_no_groups(tmp_path):
    install_dir = tmp_path / "install"
    write_skill(install_dir, "plain")

    skills = discover_skills(install_dir, tmp_path / "vault", tmp_path / "home")

    assert skills[0]["toolsets"] == []


def test_the_declared_groups_survive_whatever_spacing_or_nesting_the_author_wrote(tmp_path):
    install_dir = tmp_path / "install"
    write_skill(install_dir, "spaced", extra=(
        "metadata:\n  other: kept\n  ark_toolsets: \"  ext:ark-bili ,, plugin:tasks \"\n"))

    skills = discover_skills(install_dir, tmp_path / "vault", tmp_path / "home")

    assert skills[0]["toolsets"] == ["ext:ark-bili", "plugin:tasks"]


def test_a_malformed_toolset_declaration_is_ignored_rather_than_fatal(tmp_path):
    install_dir = tmp_path / "install"
    write_skill(install_dir, "odd", extra="metadata:\n  ark_toolsets: [ext:ark-bili, 3]\n")

    skills = discover_skills(install_dir, tmp_path / "vault", tmp_path / "home")

    assert skills[0]["name"] == "odd" and skills[0]["toolsets"] == []


def write_skill(install_dir, name: str, extra: str = "") -> None:
    directory = install_dir / "skills" / name
    directory.mkdir(parents=True)
    (directory / "SKILL.md").write_text(
        f"---\nname: {name}\ndescription: A {name} skill\n{extra}---\n\nBODY OF {name}\n",
        encoding="utf-8",
    )





