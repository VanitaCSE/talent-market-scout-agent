"""Conservative post-fetch relevance checks for requested role and location."""

import re

from app.quality.models import QualityFlag
from app.schemas.job import JobPosting
from app.utils.location import infer_country_code, normalize_explicit_country
from app.utils.roles import get_safe_title_variants

_SENIORITY_TOKENS: frozenset[str] = frozenset(
    {
        "senior",
        "sr",
        "junior",
        "jr",
        "lead",
        "principal",
        "staff",
        "associate",
        "intern",
        "internship",
        "trainee",
        "entry",
        "level",
        "mid",
        "executive",
        "i",
        "ii",
        "iii",
        "iv",
    }
)

_STOP_WORDS: frozenset[str] = frozenset(
    {"and", "or", "for", "of", "the", "a", "an", "in", "on", "to", "with", "at"}
)

_STEM_REPLACEMENTS: tuple[tuple[str, str], ...] = (
    ("analytics", "analy"),
    ("analyst", "analy"),
    ("engineering", "engin"),
    ("engineer", "engin"),
    ("development", "develop"),
    ("developer", "develop"),
    ("scientist", "scien"),
    ("science", "scien"),
    ("management", "manag"),
    ("manager", "manag"),
    ("marketing", "market"),
    ("recruiting", "recruit"),
    ("recruiter", "recruit"),
    ("designing", "design"),
    ("designer", "design"),
    ("accounting", "account"),
    ("accountant", "account"),
    ("nursing", "nurs"),
    ("nurse", "nurs"),
    ("driving", "driv"),
    ("driver", "driv"),
)

_ROLE_FAMILY_SYNONYMS: dict[str, set[str]] = {
    "data analyst": {
        "data analyst",
        "business data analyst",
        "reporting analyst",
        "bi analyst",
        "business intelligence analyst",
        "analytics analyst",
        "analytics specialist",
        "product data analyst",
        "marketing data analyst",
        "operations data analyst",
        "quantitative analyst",
        "mis analyst",
        "analytics engineer",
        "data analytics",
    },
    "backend engineer": {
        "backend engineer",
        "backend developer",
        "back end engineer",
        "back end developer",
        "server side engineer",
        "api engineer",
        "api developer",
        "platform engineer",
        "python backend engineer",
        "python developer",
    },
    "frontend engineer": {
        "frontend engineer",
        "frontend developer",
        "front end engineer",
        "front end developer",
        "ui engineer",
        "ui developer",
        "react developer",
        "web developer",
    },
    "full stack engineer": {
        "full stack engineer",
        "full stack developer",
        "fullstack engineer",
        "fullstack developer",
    },
    "software engineer": {
        "software engineer",
        "software developer",
        "application developer",
        "systems engineer",
        "backend engineer",
        "backend developer",
        "frontend engineer",
        "frontend developer",
        "full stack engineer",
        "full stack developer",
        "python developer",
        "java developer",
        "programmer",
    },
    "data engineer": {
        "data engineer",
        "analytics engineer",
        "etl developer",
        "pipeline engineer",
        "big data engineer",
        "data platform engineer",
    },
    "devops engineer": {
        "devops engineer",
        "site reliability engineer",
        "sre",
        "platform engineer",
        "cloud engineer",
        "infrastructure engineer",
    },
    "machine learning engineer": {
        "machine learning engineer",
        "ml engineer",
        "applied ai engineer",
        "ai engineer",
        "deep learning engineer",
    },
    "ai engineer": {
        "ai engineer",
        "applied ai engineer",
        "generative ai engineer",
        "genai engineer",
        "machine learning engineer",
        "ml engineer",
        "llm engineer",
        "nlp engineer",
    },
    "data analytics engineer": {
        "data analytics engineer",
        "analytics engineer",
        "data engineer",
        "bi engineer",
        "business intelligence engineer",
        "data and analytics engineer",
    },
    "data scientist": {
        "data scientist",
        "applied scientist",
        "decision scientist",
        "machine learning scientist",
    },
}

_DATA_ANALYST_SUPPORT_TERMS: frozenset[str] = frozenset(
    {
        "data",
        "sql",
        "bi",
        "business intelligence",
        "reporting",
        "tableau",
        "power bi",
        "excel",
        "analytics",
        "insights",
        "metrics",
        "dashboard",
    }
)

_LOCATION_ALIAS_GROUPS: tuple[frozenset[str], ...] = (
    frozenset({"bengaluru", "bangalore", "blr"}),
    frozenset({"mumbai", "bombay"}),
    frozenset({"gurugram", "gurgaon"}),
    frozenset({"delhi", "new delhi", "ncr", "delhi ncr"}),
    frozenset({"kolkata", "calcutta"}),
    frozenset({"chennai", "madras"}),
    frozenset({"hyderabad", "hyd"}),
    frozenset({"texas", "tx"}),
    frozenset({"california", "ca"}),
    frozenset({"new york", "ny", "nyc"}),
    frozenset({"washington", "wa"}),
    frozenset({"united states", "usa", "us", "u.s.", "u.s.a."}),
    frozenset({"united kingdom", "uk", "gb", "great britain", "england"}),
    frozenset({"india", "in"}),
)

_REGION_SUB_LOCATIONS: dict[str, frozenset[str]] = {
    "texas": frozenset(
        {"austin", "dallas", "houston", "san antonio", "fort worth", "plano", "irving", "frisco", "tx"}
    ),
    "california": frozenset(
        {"san francisco", "san jose", "los angeles", "san diego", "palo alto", "sunnyvale", "ca"}
    ),
    "karnataka": frozenset({"bengaluru", "bangalore", "mysuru", "mysore", "mangaluru"}),
    "maharashtra": frozenset({"mumbai", "pune", "nagpur", "thane", "navi mumbai"}),
    "tamil nadu": frozenset({"chennai", "coimbatore", "madurai"}),
    "telangana": frozenset({"hyderabad", "secunderabad", "warangal"}),
}


_SOFTWARE_DOMAIN_TOKENS: frozenset[str] = frozenset(
    {
        "softwar",
        "backend",
        "back",
        "frontend",
        "front",
        "full",
        "fullstack",
        "web",
        "app",
        "applic",
        "application",
        "systems",
        "platform",
        "api",
        "server",
        "python",
        "java",
        "javascript",
        "typescript",
        "node",
        "nodejs",
        "react",
        "angular",
        "vue",
        "golang",
        "go",
        "rust",
        "dotnet",
        "cloud",
        "mobile",
        "android",
        "ios",
        "distributed",
        "microservices",
        "ui",
        "sde",
        "swe",
    }
)


def _normalize_phrase(text: str) -> str:
    cleaned = re.sub(r"[-_/&,]+", " ", text.lower())
    return re.sub(r"\s+", " ", cleaned).strip()


def _stem_token(token: str) -> str:
    for suffix, replacement in _STEM_REPLACEMENTS:
        if token == suffix or token.startswith(suffix):
            return replacement
    return token


def _core_stems(text: str) -> set[str]:
    tokens = _normalize_phrase(text).split()
    stems: set[str] = set()
    for tok in tokens:
        if tok in _STOP_WORDS or tok in _SENIORITY_TOKENS:
            continue
        stems.add(_stem_token(tok))
    return stems


def _strip_seniority(role_norm: str) -> str:
    parts = [t for t in role_norm.split() if t not in _SENIORITY_TOKENS]
    return " ".join(parts).strip()


def check_role_relevance(
    posting: JobPosting,
    target_role: str | None = None,
    title_variants: list[str] | None = None,
) -> list[QualityFlag]:
    """Conservatively verify posting title/text relates to the requested role."""
    if not target_role or not target_role.strip():
        return []

    raw_title = (posting.title or "").strip()
    if not raw_title:
        # Missing title metadata is handled by content checks; do not classify as off-role solely for missing text.
        return []

    title_norm = _normalize_phrase(raw_title)
    desc_norm = _normalize_phrase(posting.description or "")
    target_norm = _normalize_phrase(target_role)
    core_target_norm = _strip_seniority(target_norm) or target_norm

    accepted_phrases: set[str] = {target_norm, core_target_norm}
    for v in title_variants or []:
        vn = _normalize_phrase(v)
        if vn:
            accepted_phrases.add(vn)
            sv = _strip_seniority(vn)
            if sv:
                accepted_phrases.add(sv)
    for v in get_safe_title_variants(target_role):
        vn = _normalize_phrase(v)
        if vn:
            accepted_phrases.add(vn)
    for base, fam in _ROLE_FAMILY_SYNONYMS.items():
        if base in target_norm or core_target_norm == base:
            accepted_phrases.update(fam)

    for phrase in accepted_phrases:
        if phrase and re.search(rf"\b{re.escape(phrase)}\b", title_norm):
            return []

    target_stems = _core_stems(target_norm)
    title_stems = _core_stems(raw_title)

    # Multi-word "analyst" roles (e.g. "Data Analyst"): allow analyst + data/BI domain clues
    if "analy" in target_stems and "analy" in title_stems:
        if target_stems & (title_stems - {"analy"}):
            return []
        combined = f"{title_norm} {desc_norm}"
        if any(re.search(rf"\b{re.escape(term)}\b", combined) for term in _DATA_ANALYST_SUPPORT_TERMS):
            return []

    # Engineering / developer roles: require matching domain (or software-specific discipline)
    tech_role_stems = {"engin", "develop", "programm", "architect"}
    if target_stems & tech_role_stems and title_stems & tech_role_stems:
        target_domain = target_stems - tech_role_stems
        title_domain = title_stems - tech_role_stems
        if not target_domain:
            return []
        if target_domain & title_domain:
            return []
        if "softwar" in target_domain:
            if title_domain & _SOFTWARE_DOMAIN_TOKENS:
                return []
            if not title_domain and (title_stems & {"develop", "programm"}):
                return []

    # General conservative stem overlap: require matching primary domain/function tokens
    overlap = target_stems & title_stems
    if len(target_stems) <= 1 and overlap:
        return []
    if len(target_stems) >= 2 and overlap:
        # Either all target core stems match OR at least 2 core stems match
        if target_stems.issubset(title_stems) or len(overlap) >= 2:
            return []
        # Single distinctive token overlap when title also pairs with target phrase in description
        if any(re.search(rf"\b{re.escape(phrase)}\b", desc_norm) for phrase in accepted_phrases):
            return []

    # Generic titles ("Specialist", "Consultant", etc.) whose description explicitly targets the role
    generic_only_title = title_stems <= {"specialist", "consultant", "coordinator", "member", "technic"}
    if generic_only_title and desc_norm:
        if any(re.search(rf"\b{re.escape(phrase)}\b", desc_norm) for phrase in accepted_phrases):
            return []

    return [
        QualityFlag(
            code="IRRELEVANT_ROLE",
            category="relevance",
            severity="INFO",
            score_delta=0,
            message=(
                f"Posting title '{posting.title}' appears unrelated to requested role '{target_role}'."
            ),
        )
    ]


_COUNTRY_ONLY_TERMS: frozenset[str] = frozenset(
    {
        "india",
        "in",
        "united states",
        "usa",
        "us",
        "u.s.",
        "u.s.a.",
        "united states of america",
        "united kingdom",
        "uk",
        "gb",
        "great britain",
        "england",
        "canada",
        "ca",
        "australia",
        "au",
        "germany",
        "de",
        "france",
        "fr",
        "singapore",
        "sg",
        "netherlands",
        "nl",
    }
)


def _expand_location_terms(location_str: str) -> set[str]:
    norm = _normalize_phrase(location_str)
    parts = [_normalize_phrase(p) for p in re.split(r"[,;/]+", location_str.lower())]
    city_or_region_parts = [p for p in parts if p and p not in _COUNTRY_ONLY_TERMS]
    # If the entire target is a country (e.g. "India"), retain it; otherwise keep city/state specificity.
    seed_parts = city_or_region_parts or [p for p in parts if p]

    terms: set[str] = set(seed_parts)
    if not city_or_region_parts:
        terms.add(norm)

    expanded = set(terms)
    for term in list(terms):
        for group in _LOCATION_ALIAS_GROUPS:
            if term in group:
                expanded.update(group)
        if term in _REGION_SUB_LOCATIONS:
            expanded.update(_REGION_SUB_LOCATIONS[term])
        for tok in term.split():
            if tok in _STOP_WORDS or (tok in _COUNTRY_ONLY_TERMS and bool(city_or_region_parts)):
                continue
            if len(tok) >= 3 or tok in {"tx", "ca", "ny", "wa"}:
                for group in _LOCATION_ALIAS_GROUPS:
                    if tok in group:
                        expanded.update(group)
                if tok in _REGION_SUB_LOCATIONS:
                    expanded.update(_REGION_SUB_LOCATIONS[tok])
                expanded.add(tok)
    if city_or_region_parts:
        expanded -= _COUNTRY_ONLY_TERMS
    return {t for t in expanded if t and t not in _STOP_WORDS}


def check_location_consistency(
    posting: JobPosting,
    target_location: str | None = None,
    target_country: str | None = None,
) -> list[QualityFlag]:
    """Check geographic consistency when posting location metadata is present."""
    loc_parts = [posting.city, posting.location, posting.country]
    raw_loc_text = " ".join(p.strip() for p in loc_parts if p and p.strip())
    if not raw_loc_text:
        # Missing optional location metadata must NOT reject the posting.
        return []

    explicit_posting_cc = normalize_explicit_country(posting.country)
    inferred_posting_cc = explicit_posting_cc or infer_country_code(raw_loc_text)
    target_cc = normalize_explicit_country(target_country) or infer_country_code(target_location)

    # Explicit country metadata conflict always fails
    if target_cc and explicit_posting_cc and target_cc != explicit_posting_cc:
        return [
            QualityFlag(
                code="LOCATION_MISMATCH",
                category="relevance",
                severity="INFO",
                score_delta=0,
                message=(
                    f"Posting location '{posting.location or posting.country or raw_loc_text}' "
                    f"(country={explicit_posting_cc}) conflicts with target country '{target_cc}'."
                ),
            )
        ]

    posting_loc_norm = _normalize_phrase(raw_loc_text)

    if target_location and target_location.strip():
        target_norm = _normalize_phrase(target_location)
        if target_norm in {"remote", "anywhere", "global", "work from home"}:
            if target_cc and inferred_posting_cc and target_cc != inferred_posting_cc:
                return [
                    QualityFlag(
                        code="LOCATION_MISMATCH",
                        category="relevance",
                        severity="INFO",
                        score_delta=0,
                        message=(
                            f"Posting location '{posting.location or raw_loc_text}' "
                            f"(country={inferred_posting_cc}) conflicts with target country '{target_cc}'."
                        ),
                    )
                ]
            return []

        target_terms = _expand_location_terms(target_location)
        for term in target_terms:
            if re.search(rf"\b{re.escape(term)}\b", posting_loc_norm):
                return []

    # Inferred country conflict when requested location text itself did not match directly
    if target_cc and inferred_posting_cc and target_cc != inferred_posting_cc:
        return [
            QualityFlag(
                code="LOCATION_MISMATCH",
                category="relevance",
                severity="INFO",
                score_delta=0,
                message=(
                    f"Posting location '{posting.location or posting.country or raw_loc_text}' "
                    f"(country={inferred_posting_cc}) conflicts with target country '{target_cc}'."
                ),
            )
        ]

    if not target_location or not target_location.strip():
        return []

    # Country-only postings (no specific conflicting city) or non-conflicting remote roles remain eligible.
    emp_text = (posting.employment_type or "").lower()
    title_text = (posting.title or "").lower()
    is_remote_posting = bool(
        re.search(r"\bremote\b", posting_loc_norm)
        or re.search(r"\bremote\b", emp_text)
        or re.search(r"\bremote\b", title_text)
    )
    if is_remote_posting and (inferred_posting_cc is None or target_cc is None or inferred_posting_cc == target_cc):
        return []

    if not posting.city and inferred_posting_cc and target_cc and inferred_posting_cc == target_cc:
        # Country-level location only (e.g. "India" or "United States") without a conflicting city.
        return []

    return [
        QualityFlag(
            code="LOCATION_MISMATCH",
            category="relevance",
            severity="INFO",
            score_delta=0,
            message=(
                f"Posting location '{posting.location or posting.city or raw_loc_text}' "
                f"does not match requested location '{target_location}'."
            ),
        )
    ]


def check_relevance(
    posting: JobPosting,
    target_role: str | None = None,
    title_variants: list[str] | None = None,
    target_location: str | None = None,
    target_country: str | None = None,
) -> list[QualityFlag]:
    """Run conservative role-relevance and location-consistency checks."""
    flags: list[QualityFlag] = []
    flags.extend(
        check_role_relevance(
            posting=posting,
            target_role=target_role,
            title_variants=title_variants,
        )
    )
    flags.extend(
        check_location_consistency(
            posting=posting,
            target_location=target_location,
            target_country=target_country,
        )
    )
    return flags
