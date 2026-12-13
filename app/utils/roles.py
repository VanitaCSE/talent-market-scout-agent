"""Shared role-title synonym helpers without creating package import cycles."""

# Strictly meaning-preserving synonym variants; never alters core discipline or seniority.
SAFE_TITLE_VARIANTS: dict[str, list[str]] = {
    "data analyst": ["Business Data Analyst", "Reporting Analyst"],
    "backend engineer": ["Backend Developer", "Server-Side Engineer"],
    "python backend engineer": ["Python Developer", "Backend Python Engineer"],
    "frontend engineer": ["Frontend Developer", "UI Engineer"],
    "full stack engineer": ["Full Stack Developer"],
    "software engineer": ["Software Developer"],
    "devops engineer": ["Site Reliability Engineer", "Platform Engineer"],
    "data engineer": ["Analytics Engineer", "ETL Developer"],
    "machine learning engineer": ["ML Engineer", "Applied AI Engineer"],
}


def get_safe_title_variants(role: str) -> list[str]:
    """Return meaning-preserving synonyms for a role without changing seniority or discipline."""
    lowered = role.strip().lower()
    for base_role, variants in SAFE_TITLE_VARIANTS.items():
        if lowered == base_role:
            return variants
        if lowered.endswith(" " + base_role):
            prefix = role[: len(role) - len(base_role)].strip()
            return [f"{prefix} {v}" for v in variants]
    return []
