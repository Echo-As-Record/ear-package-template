"""离线检查源码交付声明；实际安装目录与预热由 live.py 验收。"""

import hashlib
import os
import subprocess
import tarfile
import tomllib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = tomllib.loads((ROOT / "package.toml").read_text(encoding="utf-8"))


class PackageTest(unittest.TestCase):
    def test_only_runtime_files_are_selected(self):
        expected = {
            "launch",
            "vendor/",
            "pyproject.toml",
            "uv.lock",
            ".python-version",
            "LICENSE",
            "modules/text_count/main.py",
            "modules/text_count/processor.py",
            "modules/daylist/main.py",
            "modules/daylist/daylist.py",
            "modules/daylist/page.json",
            "modules/record_count/main.py",
            "modules/record_count/counts.py",
            "modules/record_count/page.json",
        }
        self.assertCountEqual(MANIFEST["package"]["files"], expected)
        for name in expected:
            with self.subTest(name=name):
                path = ROOT / name
                self.assertEqual(path.resolve(strict=True), path)
                if name == "vendor/":
                    self.assertTrue(path.is_dir() and any(path.iterdir()))
                else:
                    self.assertTrue(path.is_file())

    def test_module_commands(self):
        self.assertEqual(MANIFEST["manifest_version"], 1)
        self.assertTrue(os.access(ROOT / "launch", os.X_OK))
        modules = MANIFEST["modules"]
        self.assertCountEqual(
            [m["id"] for m in modules], ["text_count", "daylist", "record_count"]
        )
        for module in modules:
            with self.subTest(module=module["id"]):
                entry = f"modules/{module['id']}/main.py"
                self.assertEqual(module["command"], ["./launch", entry])
                self.assertIn(entry, MANIFEST["package"]["files"])
                self.assertEqual(module["startup_timeout_ms"], 300000)
                self.assertEqual(module["protocol"], "1.0")
                self.assertNotIn("extensions", module)
                self.assertFalse(module.get("allow_additional_requires"))

    def test_vendored_uv_archives_and_executables(self):
        vendor = ROOT / "vendor"
        expected = {"README.md", "LICENSE-APACHE", "LICENSE-MIT"}
        for arch in ("x86_64", "aarch64"):
            with self.subTest(arch=arch):
                base = f"uv-{arch}-unknown-linux-musl"
                archive = vendor / f"{base}.tar.gz"
                compressed = vendor / f"{arch}.archive.sha256"
                binary = vendor / f"{arch}.binary.sha256"
                expected.update({archive.name, compressed.name, binary.name})
                with archive.open("rb") as stream:
                    digest = hashlib.file_digest(stream, "sha256").hexdigest()
                self.assertEqual(compressed.read_text().split(), [digest, archive.name])
                with tarfile.open(archive, "r:gz") as tar:
                    with tar.extractfile(f"{base}/uv") as stream:
                        digest = hashlib.file_digest(stream, "sha256").hexdigest()
                self.assertEqual(
                    binary.read_text().split(), [digest, f"uv-0.13.6-{arch}"]
                )
        self.assertEqual({p.name for p in vendor.iterdir()}, expected)

    def test_launch_requires_a_private_absolute_cache(self):
        for env in ({}, {"TENON_MODULE_CACHE": "."}):
            with self.subTest(env=env):
                probe = subprocess.run(
                    ["./launch", "--prewarm"],
                    cwd=ROOT,
                    env=env,
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    timeout=5,
                )
                self.assertNotEqual(probe.returncode, 0)
                self.assertEqual(probe.stdout, b"")

    def test_standard_library_only_project(self):
        python = (ROOT / ".python-version").read_text(encoding="ascii").strip()
        self.assertEqual(python, "3.14.8")
        project = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]
        lock = tomllib.loads((ROOT / "uv.lock").read_text())
        self.assertEqual(project["requires-python"], "==" + python)
        self.assertEqual(lock["requires-python"], project["requires-python"])
        self.assertEqual(project["dependencies"], [])
        (local,) = lock["package"]
        self.assertEqual(local["name"], project["name"])
        self.assertEqual(local["version"], project["version"])
        self.assertEqual(local["source"], {"virtual": "."})
