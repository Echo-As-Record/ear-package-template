"""检查实际交付目录，不在打包工具中重复实现 Tenon 的契约校验。"""

import os
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PACK = [sys.executable, "-ISB", ROOT / "tools/pack.py"]


class PackageTest(unittest.TestCase):
    def setUp(self):
        self.out = Path(self.enterContext(tempfile.TemporaryDirectory())) / "成品"
        subprocess.run([*PACK, self.out], check=True)

    def test_only_declared_runtime_files(self):
        manifest = self.out / "package.toml"
        self.assertEqual(manifest.read_bytes(), (ROOT / "package.toml").read_bytes())
        doc = tomllib.loads(manifest.read_text(encoding="utf-8"))
        self.assertEqual(doc["manifest_version"], 1)
        self.assertTrue(doc["modules"])
        folders = set()
        for module in doc["modules"]:
            self.assertEqual(module["protocol"], "1.0")
            self.assertNotIn("extensions", module)
            self.assertFalse(module.get("allow_additional_requires"))
            (command,) = module["command"]
            entry = self.out / command
            self.assertTrue(os.access(entry, os.X_OK))
            self.assertNotIn(entry.parent, folders)
            folders.add(entry.parent)
        self.assertEqual(set(self.out.iterdir()), {manifest, self.out / "modules"})
        self.assertEqual(set((self.out / "modules").iterdir()), folders)
        for folder in folders:
            source = ROOT / folder.relative_to(self.out)
            for file in folder.iterdir():
                self.assertTrue(file.suffix == ".py" or file.name == "page.json")
                self.assertEqual(file.read_bytes(), (source / file.name).read_bytes())

    def test_refuse_existing_output(self):
        result = subprocess.run([*PACK, self.out], check=False, capture_output=True)
        self.assertNotEqual(result.returncode, 0)
