"""Deployment-safe LangGraph checkpointer lifecycle for MemorySaver and PostgreSQL."""

from contextlib import AbstractContextManager
from types import TracebackType
from typing import Literal

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import MemorySaver

from app.config.settings import Settings, get_settings

CheckpointerBackend = Literal["postgres", "memory"]


class CheckpointerConfigError(Exception):
    """Raised when durable checkpoint persistence is required or misconfigured."""


def create_memory_checkpointer() -> MemorySaver:
    """Create an in-memory LangGraph checkpointer for local testing/fallback."""
    return MemorySaver()


def _normalize_postgres_dsn(dsn: str) -> str:
    cleaned = dsn.strip()
    if cleaned.startswith("postgres://"):
        cleaned = "postgresql://" + cleaned[len("postgres://") :]
    if not cleaned.startswith("postgresql://"):
        raise CheckpointerConfigError(
            "DATABASE_URL must use a 'postgresql://' or 'postgres://' scheme."
        )
    return cleaned


class CheckpointerManager(AbstractContextManager["CheckpointerManager"]):
    """Manages startup/shutdown for PostgresSaver (or MemorySaver locally)."""

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings or get_settings()
        self._pool: object | None = None
        self._checkpointer: BaseCheckpointSaver | None = None
        self._backend: CheckpointerBackend = "memory"

    @property
    def backend(self) -> CheckpointerBackend:
        return self._backend

    @property
    def checkpointer(self) -> BaseCheckpointSaver:
        if self._checkpointer is None:
            raise CheckpointerConfigError("CheckpointerManager has not been started.")
        return self._checkpointer

    def startup(self) -> BaseCheckpointSaver:
        """Initialize PostgresSaver when DATABASE_URL is set, or MemorySaver safely."""
        if self._checkpointer is not None:
            return self._checkpointer

        dsn = self._settings.get_postgres_dsn()
        if dsn:
            normalized = _normalize_postgres_dsn(dsn)
            try:
                from langgraph.checkpoint.postgres import PostgresSaver
                from psycopg_pool import ConnectionPool
            except ImportError as exc:
                raise CheckpointerConfigError(
                    "PostgreSQL checkpoint dependencies are missing. Install "
                    "'langgraph-checkpoint-postgres', 'psycopg[binary]', and 'psycopg-pool'."
                ) from exc

            try:
                pool = ConnectionPool(
                    conninfo=normalized,
                    max_size=10,
                    kwargs={"autocommit": True, "prepare_threshold": 0},
                    open=True,
                )
                saver = PostgresSaver(conn=pool)
                saver.setup()
            except Exception as exc:
                if "pool" in locals() and pool is not None:
                    pool.close()
                raise CheckpointerConfigError(
                    f"Failed to initialize PostgreSQL checkpointer ({type(exc).__name__})."
                ) from exc

            self._pool = pool
            self._checkpointer = saver
            self._backend = "postgres"
            return saver

        if self._settings.require_durable_checkpointer:
            raise CheckpointerConfigError(
                "REQUIRE_DURABLE_CHECKPOINTER=true but DATABASE_URL is not configured; "
                "refusing silent MemorySaver fallback."
            )

        self._checkpointer = create_memory_checkpointer()
        self._backend = "memory"
        return self._checkpointer

    def shutdown(self) -> None:
        """Cleanly close any open PostgreSQL connection pool."""
        if self._pool is not None and hasattr(self._pool, "close"):
            self._pool.close()
        self._pool = None
        self._checkpointer = None

    def __enter__(self) -> "CheckpointerManager":
        self.startup()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        self.shutdown()
