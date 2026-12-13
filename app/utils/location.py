"""Shared location and country-code normalization helpers."""

import re

_COUNTRY_HINTS: dict[str, str] = {
    "india": "in",
    "uk": "gb",
    "united kingdom": "gb",
    "england": "gb",
    "usa": "us",
    "united states": "us",
    "us": "us",
    "canada": "ca",
    "australia": "au",
    "germany": "de",
    "france": "fr",
    "singapore": "sg",
    "netherlands": "nl",
}


def infer_country_code(location: str | None, explicit_country: str | None = None) -> str:
    """Infer a 2-letter Adzuna-compatible country code from location text."""
    if explicit_country and len(explicit_country.strip()) == 2:
        cleaned = explicit_country.strip().lower()
        return "gb" if cleaned == "uk" else cleaned
    if location:
        lowered = location.lower()
        for keyword, code in _COUNTRY_HINTS.items():
            if re.search(rf"\b{re.escape(keyword)}\b", lowered):
                return code
        for city_hint in (
            "bengaluru",
            "bangalore",
            "mumbai",
            "delhi",
            "hyderabad",
            "pune",
            "chennai",
        ):
            if city_hint in lowered:
                return "in"
    return "in"
