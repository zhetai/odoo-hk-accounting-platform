from __future__ import annotations

import json
import re
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKIP_DIRS = {".git", "node_modules", ".wrangler", "backups", "logs"}
SECRET_PATTERNS = [
    re.compile(r"ghp_[A-Za-z0-9]{36}"),
    re.compile(r"github_pat_[A-Za-z0-9_]{80,}"),
    re.compile(r"dns_cloudflare_api_token\s*=\s*[^\s#]+"),
    re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
]


def iter_files():
    for path in ROOT.rglob("*"):
        if not path.is_file():
            continue
        if any(part in SKIP_DIRS for part in path.parts):
            continue
        if path.name == ".env":
            continue
        yield path


class StaticAssetTests(unittest.TestCase):
    def test_xml_files_are_well_formed(self) -> None:
        xml_files = [path for path in iter_files() if path.suffix == ".xml"]
        self.assertGreaterEqual(len(xml_files), 1)
        for path in xml_files:
            with self.subTest(path=path):
                ET.parse(path)

    def test_json_files_are_valid(self) -> None:
        json_files = [path for path in iter_files() if path.suffix == ".json"]
        self.assertGreaterEqual(len(json_files), 2)
        for path in json_files:
            with self.subTest(path=path):
                json.loads(path.read_text(encoding="utf-8"))

    def test_no_secret_material_is_committed(self) -> None:
        failures = []
        for path in iter_files():
            if path.name.startswith("test_") and path.suffix == ".py":
                continue
            try:
                text = path.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                continue
            for pattern in SECRET_PATTERNS:
                if pattern.search(text):
                    failures.append(f"{path.relative_to(ROOT)} matched {pattern.pattern}")
        self.assertEqual(failures, [], "\n".join(failures))

    def test_shell_and_template_files_use_lf_endings(self) -> None:
        targets = [
            path
            for path in iter_files()
            if path.suffix in {".sh", ".template", ".conf", ".yml", ".toml"}
        ]
        for path in targets:
            with self.subTest(path=path):
                self.assertNotIn(b"\r\n", path.read_bytes())

    def test_environment_example_only_contains_placeholders(self) -> None:
        text = (ROOT / ".env.example").read_text(encoding="utf-8")
        self.assertIn("POSTGRES_PASSWORD=replace_with", text)
        self.assertIn("ODOO_ADMIN_PASSWD=replace_with", text)


if __name__ == "__main__":
    unittest.main()
