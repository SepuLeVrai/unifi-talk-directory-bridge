import unittest
from pathlib import Path


class RepositoryStyleTests(unittest.TestCase):
    def test_no_em_dash_in_project_text(self):
        root = Path(__file__).resolve().parents[1]
        paths = [root / "README.md", root / "AGENTS.md", root / "compose.yaml",
                 root / "Dockerfile", root / "LICENSE", root / ".env.example"]
        for folder in ("bridge", "docs", "tests", ".github/workflows"):
            paths.extend(p for p in (root / folder).rglob("*")
                         if p.is_file() and p.suffix in (".py", ".md", ".yaml", ".yml", ".js", ".css", ".html"))
        for path in paths:
            with self.subTest(path=path.relative_to(root)):
                self.assertNotIn(chr(0x2014), path.read_text(encoding="utf-8"))
