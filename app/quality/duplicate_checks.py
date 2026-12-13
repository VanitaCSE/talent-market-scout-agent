"""Multi-signal duplicate detection preserving original records and cross-provider links."""

from dataclasses import dataclass
import hashlib
import re
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from app.quality.models import DuplicateGroup
from app.schemas.job import JobPosting

_TRACKING_PARAMS = frozenset(
    {
        "utm_source",
        "utm_medium",
        "utm_campaign",
        "utm_term",
        "utm_content",
        "fbclid",
        "gclid",
        "mc_cid",
        "mc_eid",
    }
)
_NON_ALNUM_RE = re.compile(r"[^a-z0-9\s]+")
_WHITESPACE_RE = re.compile(r"\s+")


def canonicalize_url(url: str | None) -> str | None:
    """Normalize a URL for comparison by stripping tracking parameters and fragments."""
    if not url:
        return None
    parsed = urlparse(url.strip())
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return None
    filtered_query = [
        (k, v)
        for k, v in parse_qsl(parsed.query, keep_blank_values=False)
        if k.lower() not in _TRACKING_PARAMS
    ]
    cleaned_path = parsed.path.rstrip("/") or "/"
    return urlunparse(
        (
            parsed.scheme.lower(),
            parsed.netloc.lower(),
            cleaned_path,
            "",
            urlencode(sorted(filtered_query)),
            "",
        )
    )


def normalize_text(value: str | None) -> str:
    """Lowercase and collapse punctuation/whitespace for deterministic matching."""
    if not value:
        return ""
    stripped = _NON_ALNUM_RE.sub(" ", value.lower())
    return _WHITESPACE_RE.sub(" ", stripped).strip()


def description_fingerprint(description: str | None) -> str | None:
    """Return a SHA-256 hex digest of substantial normalized descriptions."""
    norm = normalize_text(description)
    if len(norm) < 40:
        return None
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()


def description_jaccard(desc_a: str | None, desc_b: str | None) -> float | None:
    """Compute token-level Jaccard similarity when both descriptions are substantial."""
    norm_a = normalize_text(desc_a)
    norm_b = normalize_text(desc_b)
    if len(norm_a) < 40 or len(norm_b) < 40:
        return None
    tokens_a = set(norm_a.split())
    tokens_b = set(norm_b.split())
    if not tokens_a or not tokens_b:
        return None
    return len(tokens_a & tokens_b) / len(tokens_a | tokens_b)


def posting_identifier(posting: JobPosting, index: int) -> str:
    """Return a stable identifier for a posting within a batch."""
    return f"{posting.source}:{posting.source_job_id}#{index}"


def _canonical_priority_key(index: int, posting: JobPosting) -> tuple[int, int, int, int, int]:
    """Choose the richest posting (preferring disclosed salary, description depth, valid URL, date, earliest seen)."""
    return (
        1 if posting.salary_is_disclosed else 0,
        len(posting.description or ""),
        1 if posting.job_url is not None else 0,
        1 if posting.posted_at is not None else 0,
        -index,
    )


@dataclass(frozen=True)
class DuplicateDetectionResult:
    """Mapping of duplicate posting indices to group metadata."""

    duplicate_map: dict[int, str]
    reasons: dict[int, str]
    groups: list[DuplicateGroup]


def detect_duplicates(postings: list[JobPosting]) -> DuplicateDetectionResult:
    """Detect exact, same-provider, and cross-provider duplicates without deleting records.

    Guardrails:
    - Two vacancies at different companies or different locations are never merged by title alone.
    - Two vacancies at the same company, title, and location with substantially distinct
      descriptions (Jaccard < 0.80) are preserved as distinct openings.
    """
    n = len(postings)
    parent = list(range(n))
    edge_reasons: dict[tuple[int, int], str] = {}

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: int, b: int, reason: str) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra
            edge_reasons[(min(a, b), max(a, b))] = reason

    url_index: dict[str, int] = {}
    provider_id_index: dict[tuple[str, str], int] = {}
    composite_buckets: dict[tuple[str, str, str], list[int]] = {}

    for idx, posting in enumerate(postings):
        raw_prov_id = posting.source_job_id.strip()
        if raw_prov_id and not raw_prov_id.startswith("missing-id-"):
            prov_key = (posting.source.lower(), raw_prov_id)
            if prov_key in provider_id_index:
                union(provider_id_index[prov_key], idx, "Exact provider + source_job_id match")
            else:
                provider_id_index[prov_key] = idx

        canon_url = canonicalize_url(
            str(posting.job_url) if posting.job_url is not None else posting.raw_job_url
        )
        if canon_url:
            if canon_url in url_index:
                union(url_index[canon_url], idx, "Exact canonical job URL match")
            else:
                url_index[canon_url] = idx

        norm_title = normalize_text(posting.title)
        norm_company = normalize_text(posting.company)
        norm_location = normalize_text(posting.city or posting.location)

        # Require both title and company to avoid merging unrelated companies hiring same role.
        if norm_title and norm_company:
            bucket_key = (norm_title, norm_company, norm_location)
            for prev_idx in composite_buckets.get(bucket_key, []):
                prev = postings[prev_idx]
                fp_prev = description_fingerprint(prev.description)
                fp_curr = description_fingerprint(posting.description)

                if fp_prev and fp_curr:
                    if fp_prev == fp_curr:
                        union(
                            prev_idx,
                            idx,
                            "Matching normalized title, company, location, and description fingerprint",
                        )
                    else:
                        sim = description_jaccard(prev.description, posting.description)
                        if sim is not None and sim >= 0.80:
                            union(
                                prev_idx,
                                idx,
                                f"Matching title, company, location with high description similarity ({sim:.2f})",
                            )
                elif not (prev.description or "").strip() and not (posting.description or "").strip():
                    # If both omit descriptions, only merge across providers (avoid collapsing
                    # distinct IDs from the same provider that simply have brief stubs).
                    if prev.source.lower() != posting.source.lower():
                        union(
                            prev_idx,
                            idx,
                            "Cross-provider match on normalized title, company, and location",
                        )

            composite_buckets.setdefault(bucket_key, []).append(idx)

    clusters: dict[int, list[int]] = {}
    for idx in range(n):
        root = find(idx)
        clusters.setdefault(root, []).append(idx)

    duplicate_map: dict[int, str] = {}
    reasons: dict[int, str] = {}
    groups: list[DuplicateGroup] = []
    group_counter = 0

    for members in clusters.values():
        if len(members) < 2:
            continue
        group_counter += 1
        group_id = f"dup-{group_counter}"
        canonical_idx = max(members, key=lambda i: _canonical_priority_key(i, postings[i]))
        member_ids = [posting_identifier(postings[i], i) for i in members]
        canonical_id = posting_identifier(postings[canonical_idx], canonical_idx)

        group_reason = "Duplicate posting cluster"
        for (a, b), rsn in edge_reasons.items():
            if a in members and b in members:
                group_reason = rsn
                break

        groups.append(
            DuplicateGroup(
                group_id=group_id,
                canonical_posting_id=canonical_id,
                member_posting_ids=member_ids,
                match_reason=group_reason,
            )
        )

        for m_idx in members:
            if m_idx != canonical_idx:
                duplicate_map[m_idx] = group_id
                reasons[m_idx] = f"{group_reason} (canonical: {canonical_id})"

    return DuplicateDetectionResult(
        duplicate_map=duplicate_map,
        reasons=reasons,
        groups=groups,
    )
