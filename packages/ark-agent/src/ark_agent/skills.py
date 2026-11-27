"""Skill discovery and loading."""
from pathlib import Path
import yaml


def declared_toolsets(frontmatter: dict) -> list[str]:
    """The tool groups a Skill declares it needs, from `metadata.ark_toolsets`.

    The Agent Skills format allows only string-valued keys under `metadata`, so the declaration is
    one comma-separated string: `metadata: {ark_toolsets: "ext:ark-bili, plugin:tasks"}`. Nothing
    here is authoritative about which tools a group holds — that comes from the registry's
    `_meta.ark` — so a malformed declaration is dropped instead of failing the Skill's discovery:
    losing a Skill because its optional hint is wrong would be worse than disclosing one group late.
    """
    metadata = frontmatter.get("metadata")
    if not isinstance(metadata, dict):
        return []
    declared = metadata.get("ark_toolsets")
    if not isinstance(declared, str):
        return []
    return [part.strip() for part in declared.split(",") if part.strip()]


def discover_skills(install_dir: Path, vault: Path, user_home: Path) -> list[dict]:
    """Discover skills from installation, vault, and user home directories.

    Skills are discovered in this order with first-found-wins for duplicate names:
    1. Installation skills/ directory
    2. Vault .agents/skills/ directory
    3. User home ~/.agents/skills/ directory

    Skills missing 'name' or 'description' in frontmatter are skipped.
    """
    skills = []
    seen_names = set()

    # Search order: installation, vault, user home
    search_dirs = [
        install_dir / "skills",
        vault / ".agents" / "skills",
        user_home / ".agents" / "skills",
    ]

    for search_dir in search_dirs:
        if not search_dir.exists():
            continue

        # Each skill is a directory with SKILL.md
        for skill_dir in search_dir.iterdir():
            if not skill_dir.is_dir():
                continue

            skill_file = skill_dir / "SKILL.md"
            if not skill_file.exists():
                continue

            try:
                content = skill_file.read_text(encoding="utf-8")
                # Parse frontmatter
                if not content.startswith("---\n"):
                    continue

                end_idx = content.index("\n---\n", 4)
                frontmatter_text = content[4:end_idx]
                frontmatter = yaml.safe_load(frontmatter_text)

                # Validate required fields
                if not frontmatter or "name" not in frontmatter or "description" not in frontmatter:
                    continue

                skill_name = frontmatter["name"]

                # Skip if already seen
                if skill_name in seen_names:
                    continue

                seen_names.add(skill_name)
                skills.append({
                    "name": skill_name,
                    "description": frontmatter["description"],
                    "path": skill_file,
                    "toolsets": declared_toolsets(frontmatter),
                })

            except (ValueError, yaml.YAMLError):
                continue

    return skills


def toolsets_of(name: str, skills: list[dict]) -> list[str]:
    """The groups the named Skill declares, or [] when it is unknown or declares none."""
    for skill in skills:
        if skill["name"] == name:
            return list(skill.get("toolsets") or [])
    return []


def load_skill(name: str, skills: list[dict]) -> str:
    """Load the full content of a skill by name.

    Args:
        name: Skill name to load
        skills: List of discovered skills from discover_skills()

    Returns:
        Full skill content including frontmatter

    Raises:
        ValueError: If skill name is not found
    """
    for skill in skills:
        if skill["name"] == name:
            return skill["path"].read_text(encoding="utf-8")

    raise ValueError(f"Unknown skill: {name}")

