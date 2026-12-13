"""Foundation verification tests for workspace layout, imports, and safety hygiene."""

import importlib
import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parent.parent


class TestFoundation(unittest.TestCase):
    """Verify the Prompt 1 project foundation without external dependencies."""

    def test_python_version_supported(self) -> None:
        self.assertGreaterEqual(sys.version_info[:2], (3, 11))

    def test_required_directories_exist(self) -> None:
        expected_dirs = [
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
        for rel_dir in expected_dirs:
            with self.subTest(directory=rel_dir):
                self.assertTrue((ROOT / rel_dir).is_dir())

    def test_required_files_exist(self) -> None:
        expected_files = [
            "README.md",
            "requirements.txt",
            ".env.example",
            ".gitignore",
            "samples/sample_requests.json",
            "scripts/check_env.py",
            "docs/ARCHITECTURE.md",
            "docs/IMPLEMENTATION_TRACKER.md",
            "docs/LEARNING_NOTES.md",
        ]
        for rel_file in expected_files:
            with self.subTest(file=rel_file):
                self.assertTrue((ROOT / rel_file).is_file())

    def test_app_packages_importable(self) -> None:
        packages = [
            "app",
            "app.config",
            "app.graph",
            "app.nodes",
            "app.tools",
            "app.schemas",
            "app.services",
            "app.analysis",
            "app.utils",
        ]
        for pkg in packages:
            with self.subTest(package=pkg):
                module = importlib.import_module(pkg)
                self.assertIsNotNone(module)

    def test_gitignore_protects_secrets_and_pdfs(self) -> None:
        gitignore_text = (ROOT / ".gitignore").read_text(encoding="utf-8")
        self.assertIn(".env", gitignore_text)
        self.assertIn("*.pdf", gitignore_text)
        self.assertEqual(list(ROOT.rglob("*.pdf")), [])

    def test_sample_requests_valid_json(self) -> None:
        raw = (ROOT / "samples/sample_requests.json").read_text(encoding="utf-8")
        data = json.loads(raw)
        self.assertIn("samples", data)
        self.assertGreaterEqual(len(data["samples"]), 3)


if __name__ == "__main__":
    unittest.main()
