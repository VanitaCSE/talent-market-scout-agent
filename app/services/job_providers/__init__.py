"""Provider-agnostic job search interfaces and concrete provider clients."""

from app.services.job_providers.adzuna import AdzunaJobProvider
from app.services.job_providers.base import (
    JobProvider,
    JobProviderAuthError,
    JobProviderBadRequestError,
    JobProviderConfigError,
    JobProviderError,
    JobProviderRateLimitError,
    JobProviderTransientError,
    JobSearchQuery,
    JobSearchResult,
)

__all__ = [
    "AdzunaJobProvider",
    "JobProvider",
    "JobProviderAuthError",
    "JobProviderBadRequestError",
    "JobProviderConfigError",
    "JobProviderError",
    "JobProviderRateLimitError",
    "JobProviderTransientError",
    "JobSearchQuery",
    "JobSearchResult",
]
