"""Shared location, country-code, and default-currency normalization helpers."""

import re

_EXPLICIT_COUNTRY_ALIASES: dict[str, str] = {
    "in": "in",
    "india": "in",
    "us": "us",
    "usa": "us",
    "u.s.": "us",
    "u.s.a.": "us",
    "united states": "us",
    "united states of america": "us",
    "gb": "gb",
    "uk": "gb",
    "united kingdom": "gb",
    "england": "gb",
    "great britain": "gb",
    "ca": "ca",
    "canada": "ca",
    "au": "au",
    "australia": "au",
    "de": "de",
    "germany": "de",
    "fr": "fr",
    "france": "fr",
    "sg": "sg",
    "singapore": "sg",
    "nl": "nl",
    "netherlands": "nl",
}

CURRENCY_BY_COUNTRY: dict[str, str] = {
    "in": "INR",
    "gb": "GBP",
    "us": "USD",
    "ca": "CAD",
    "au": "AUD",
    "sg": "SGD",
    "de": "EUR",
    "fr": "EUR",
    "nl": "EUR",
}

_COUNTRY_HINTS: dict[str, str] = {
    "india": "in",
    "uk": "gb",
    "united kingdom": "gb",
    "england": "gb",
    "usa": "us",
    "u.s.": "us",
    "united states": "us",
    "us": "us",
    "canada": "ca",
    "australia": "au",
    "germany": "de",
    "france": "fr",
    "singapore": "sg",
    "netherlands": "nl",
}

_REGION_CITY_HINTS: dict[str, tuple[str, ...]] = {
    "in": (
        "bengaluru",
        "bangalore",
        "mumbai",
        "delhi",
        "new delhi",
        "hyderabad",
        "pune",
        "chennai",
        "noida",
        "gurugram",
        "gurgaon",
        "kolkata",
        "karnataka",
        "maharashtra",
        "tamil nadu",
        "telangana",
    ),
    "us": (
        "texas",
        "california",
        "new york",
        "florida",
        "illinois",
        "washington",
        "massachusetts",
        "colorado",
        "georgia",
        "north carolina",
        "virginia",
        "arizona",
        "oregon",
        "idaho",
        "pennsylvania",
        "ohio",
        "michigan",
        "austin",
        "dallas",
        "houston",
        "san francisco",
        "seattle",
        "chicago",
        "boston",
        "atlanta",
        "denver",
        "boise",
        "los angeles",
        "san diego",
        "miami",
        "phoenix",
    ),
    "gb": ("london", "manchester", "birmingham", "edinburgh"),
    "ca": ("toronto", "vancouver", "montreal", "ottawa"),
    "au": ("sydney", "melbourne", "brisbane"),
    "de": ("berlin", "munich", "frankfurt"),
    "fr": ("paris", "lyon"),
    "nl": ("amsterdam", "rotterdam"),
}

_US_STATE_ABBREV_RE = re.compile(
    r",\s*(?:AL|AK|AZ|AR|CA|CO|CT|DE|FL|GA|HI|ID|IL|IN|IA|KS|KY|LA|ME|MD|MA|MI|MN|MS|MO|MT|NE|NV|NH|NJ|NM|NY|NC|ND|OH|OK|OR|PA|RI|SC|SD|TN|TX|UT|VT|VA|WA|WV|WI|WY)\b"
)


def normalize_explicit_country(explicit_country: str | None) -> str | None:
    """Normalize an explicitly supplied country name or 2-letter ISO code."""
    if not explicit_country:
        return None
    cleaned = re.sub(r"\s+", " ", explicit_country.strip().lower())
    if not cleaned:
        return None
    if cleaned in _EXPLICIT_COUNTRY_ALIASES:
        return _EXPLICIT_COUNTRY_ALIASES[cleaned]
    if len(cleaned) == 2 and cleaned.isalpha():
        return "gb" if cleaned == "uk" else cleaned
    return None


def currency_for_country(country_code: str | None) -> str | None:
    """Return the standard ISO currency for a normalized 2-letter country code."""
    if not country_code:
        return None
    return CURRENCY_BY_COUNTRY.get(country_code.strip().lower())


def infer_country_code(location: str | None, explicit_country: str | None = None) -> str | None:
    """Resolve explicit country first, or infer from unambiguous location hints without guessing."""
    normalized_explicit = normalize_explicit_country(explicit_country)
    if normalized_explicit:
        return normalized_explicit

    if location:
        lowered = location.lower()
        for keyword, code in _COUNTRY_HINTS.items():
            if re.search(rf"\b{re.escape(keyword)}\b", lowered):
                return code
        if _US_STATE_ABBREV_RE.search(location):
            return "us"
        for code, hints in _REGION_CITY_HINTS.items():
            for hint in hints:
                if re.search(rf"\b{re.escape(hint)}\b", lowered):
                    return code
    return None
