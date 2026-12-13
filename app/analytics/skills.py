"""Extensible, word-boundary-safe deterministic skill extractor."""

from dataclasses import dataclass
import re

from app.schemas.job import JobPosting


@dataclass(frozen=True)
class SkillRule:
    """Compiled rule mapping pattern variants to one canonical skill and category."""

    canonical_name: str
    category: str
    pattern: re.Pattern[str]


def _compile_rule(
    canonical_name: str,
    category: str,
    raw_pattern: str,
    case_sensitive: bool = False,
) -> SkillRule:
    flags = 0 if case_sensitive else re.IGNORECASE
    return SkillRule(
        canonical_name=canonical_name,
        category=category,
        pattern=re.compile(raw_pattern, flags),
    )


DEFAULT_SKILL_CATALOG: tuple[SkillRule, ...] = (
    # Programming & Query Languages
    _compile_rule("Python", "Programming", r"(?<![a-z0-9_])python(?:3)?(?![a-z0-9_])"),
    _compile_rule("Java", "Programming", r"(?<![a-z0-9_])java(?![a-z0-9_]|script)"),
    _compile_rule(
        "JavaScript",
        "Programming",
        r"(?<![a-z0-9_])(?:javascript|js|ecmascript)(?![a-z0-9_])",
    ),
    _compile_rule(
        "TypeScript",
        "Programming",
        r"(?<![a-z0-9_])(?:typescript|ts)(?![a-z0-9_])",
    ),
    _compile_rule("SQL", "Programming", r"(?<![a-z0-9_])sql(?![a-z0-9_])"),
    _compile_rule(
        "R",
        "Programming",
        r"(?<![A-Za-z0-9_])R(?=\s*(?:programming|studio|language|,|/|\)|$))",
        case_sensitive=True,
    ),
    # Web & Frameworks
    _compile_rule("React", "Web & Frameworks", r"(?<![a-z0-9_])react(?:\.?js)?(?![a-z0-9_])"),
    _compile_rule("Node.js", "Web & Frameworks", r"(?<![a-z0-9_])node(?:\.?js)(?![a-z0-9_])"),
    _compile_rule("FastAPI", "Web & Frameworks", r"(?<![a-z0-9_])fastapi(?![a-z0-9_])"),
    _compile_rule("Django", "Web & Frameworks", r"(?<![a-z0-9_])django(?![a-z0-9_])"),
    # Cloud & DevOps
    _compile_rule(
        "AWS",
        "Cloud & DevOps",
        r"(?<![a-z0-9_])(?:aws|amazon\s+web\s+services)(?![a-z0-9_])",
    ),
    _compile_rule(
        "Azure",
        "Cloud & DevOps",
        r"(?<![a-z0-9_])(?:microsoft\s+)?azure(?![a-z0-9_])",
    ),
    _compile_rule(
        "GCP",
        "Cloud & DevOps",
        r"(?<![a-z0-9_])(?:gcp|google\s+cloud(?:\s+platform)?)(?![a-z0-9_])",
    ),
    _compile_rule("Docker", "Cloud & DevOps", r"(?<![a-z0-9_])docker(?![a-z0-9_])"),
    _compile_rule(
        "Kubernetes",
        "Cloud & DevOps",
        r"(?<![a-z0-9_])(?:kubernetes|k8s)(?![a-z0-9_])",
    ),
    # Data, Analytics & AI
    _compile_rule(
        "Machine Learning",
        "Data & AI",
        r"(?<![a-z0-9_])(?:machine\s+learning|ml)(?![a-z0-9_])",
    ),
    _compile_rule(
        "Data Analysis",
        "Data & AI",
        r"(?<![a-z0-9_])data\s+(?:analysis|analytics)(?![a-z0-9_])",
    ),
    _compile_rule(
        "PostgreSQL",
        "Databases",
        r"(?<![a-z0-9_])(?:postgresql|postgres)(?![a-z0-9_])",
    ),
    _compile_rule("Pandas", "Data & AI", r"(?<![a-z0-9_])pandas(?![a-z0-9_])"),
    _compile_rule("Tableau", "BI & Visualization", r"(?<![a-z0-9_])tableau(?![a-z0-9_])"),
    _compile_rule("Power BI", "BI & Visualization", r"(?<![a-z0-9_])power\s*bi(?![a-z0-9_])"),
    _compile_rule(
        "Excel",
        "BI & Visualization",
        r"(?<![a-z0-9_])(?:microsoft\s+|ms\s+)?excel(?![a-z0-9_])",
    ),
    # Soft Skills
    _compile_rule(
        "Communication",
        "Soft Skills",
        r"(?<![a-z0-9_])communication(?:\s+skills)?(?![a-z0-9_])",
    ),
)

SKILL_EXTRACTION_LIMITATIONS: tuple[str, ...] = (
    "Rule-based dictionary extraction detects explicitly matched catalog terms and synonyms only.",
    "Abbreviated descriptions or uncatalogued niche tools may undercount actual posting requirements.",
    "Each skill is counted at most once per eligible posting regardless of repetition.",
)


def extract_skills_for_posting(
    posting: JobPosting,
    catalog: tuple[SkillRule, ...] = DEFAULT_SKILL_CATALOG,
) -> list[tuple[str, str]]:
    """Extract unique (canonical_skill, category) pairs from one posting."""
    text = f"{posting.title}\n{posting.description or ''}"
    matched: list[tuple[str, str]] = []
    seen: set[str] = set()
    for rule in catalog:
        if rule.canonical_name in seen:
            continue
        if rule.pattern.search(text):
            seen.add(rule.canonical_name)
            matched.append((rule.canonical_name, rule.category))
    return matched
