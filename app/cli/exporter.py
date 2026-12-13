"""Safe JSON and Markdown report exporter with collision protection."""

from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
import re
from typing import Literal

from app.briefing.renderer import render_brief_json, render_brief_markdown
from app.schemas.output import TalentMarketBrief

ExportFormat = Literal["json", "markdown", "both", "none"]


class ReportExportError(Exception):
    """Raised when exported report files cannot be safely written."""


@dataclass(frozen=True)
class ExportResult:
    """Paths written by export_brief_reports."""

    json_path: Path | None = None
    markdown_path: Path | None = None

    def as_str_list(self) -> list[str]:
        paths: list[str] = []
        if self.json_path is not None:
            paths.append(str(self.json_path))
        if self.markdown_path is not None:
            paths.append(str(self.markdown_path))
        return paths


def sanitize_filename_part(value: str, fallback: str = "report") -> str:
    """Convert arbitrary role/location text into a filesystem-safe lowercase slug."""
    cleaned = re.sub(r"[^a-zA-Z0-9]+", "_", value.strip().lower()).strip("_")
    return cleaned[:48] if cleaned else fallback


def _unique_path(directory: Path, stem: str, ext: str) -> Path:
    """Return a non-colliding file path without overwriting existing files."""
    candidate = directory / f"{stem}.{ext}"
    if not candidate.exists():
        return candidate
    counter = 2
    while True:
        alt = directory / f"{stem}_v{counter}.{ext}"
        if not alt.exists():
            return alt
        counter += 1


def _write_exclusive_utf8(path: Path, content: str) -> None:
    """Create a new UTF-8 file atomically (`x` mode) to prevent accidental overwrites."""
    with path.open("x", encoding="utf-8") as handle:
        handle.write(content)


def export_brief_reports(
    brief: TalentMarketBrief,
    output_dir: str | Path,
    run_id: str,
    export_format: ExportFormat = "both",
    timestamp: datetime | None = None,
) -> ExportResult:
    """Write validated JSON and/or Markdown reports into output_dir safely."""
    if export_format == "none":
        return ExportResult()

    target_dir = Path(output_dir)
    try:
        target_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise ReportExportError(
            f"Unable to create output directory '{target_dir}': {exc}"
        ) from exc

    ts = (timestamp or datetime.now(timezone.utc)).strftime("%Y%m%dT%H%M%SZ")
    role_slug = sanitize_filename_part(brief.metadata.requested_role, fallback="role")
    loc_slug = sanitize_filename_part(brief.metadata.requested_location, fallback="location")
    short_run = sanitize_filename_part(run_id, fallback="run")[:16]
    base_stem = f"brief_{role_slug}_{loc_slug}_{ts}_{short_run}"

    json_path: Path | None = None
    markdown_path: Path | None = None

    try:
        if export_format in {"json", "both"}:
            json_path = _unique_path(target_dir, base_stem, "json")
            _write_exclusive_utf8(json_path, render_brief_json(brief))

        if export_format in {"markdown", "both"}:
            markdown_path = _unique_path(target_dir, base_stem, "md")
            _write_exclusive_utf8(markdown_path, render_brief_markdown(brief))
    except OSError as exc:
        raise ReportExportError(
            f"Failed writing report file under '{target_dir}': {exc}"
        ) from exc

    return ExportResult(json_path=json_path, markdown_path=markdown_path)
