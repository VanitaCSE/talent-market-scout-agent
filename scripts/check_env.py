"""Check Python version, repository layout, and configuration hygiene."""

from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

REQUIRED_DIRS = [
    "app",
    "app/config",
    "app/graph",
    "app/nodes",
    "app/tools",
    "app/schemas",
    "app/services",
    "app/analysis",
    "app/utils",
    "samples",
    "tests",
    "docs",
    "scripts",
]

REQUIRED_FILES = [
    "README.md",
    "requirements.txt",
    ".env.example",
    ".gitignore",
    "docs/ARCHITECTURE.md",
    "docs/IMPLEMENTATION_TRACKER.md",
    "docs/LEARNING_NOTES.md",
]


def main() -> int:
    """Run local environment and repository foundation diagnostics."""
    print(f"Workspace root: {ROOT}")
    print(f"Python version: {sys.version.split()[0]}")

    ok = True
    if sys.version_info < (3, 11):
        print("FAIL: Python 3.11+ is required.")
        ok = False

    for rel_dir in REQUIRED_DIRS:
        if not (ROOT / rel_dir).is_dir():
            print(f"FAIL: Missing directory: {rel_dir}")
            ok = False

    for rel_file in REQUIRED_FILES:
        if not (ROOT / rel_file).is_file():
            print(f"FAIL: Missing file: {rel_file}")
            ok = False

    pdf_files = list(ROOT.rglob("*.pdf"))
    if pdf_files:
        print(f"WARN: Found PDF file(s) in workspace: {[p.name for p in pdf_files]}")
        ok = False

    if (ROOT / ".env").exists():
        print("INFO: Local .env file detected (ensure it remains ignored by Git).")
        try:
            from app.config.settings import load_settings

            cfg = load_settings(ROOT / ".env")
            print(f"INFO: Configured LLM_PROVIDER={cfg.llm_provider}")
            print(f"INFO: Adzuna credentials configured: {cfg.has_adzuna_credentials()}")
            print(f"INFO: Groq credentials configured: {cfg.has_groq_credentials()}")
            print(f"INFO: Gemini credentials configured: {cfg.has_google_credentials()}")
            print(f"INFO: OpenAI credentials configured: {cfg.has_openai_credentials()}")
        except Exception as exc:
            print(f"WARN: Could not inspect .env configuration status: {exc}")
    else:
        print("INFO: No .env file yet (expected during foundation phase; copy .env.example when ready).")

    print("Environment check:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
