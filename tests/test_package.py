"""离线检查源码交付声明；实际安装目录与预热由 live.py 验收。"""

import hashlib
import os
import platform
import runpy
import socket
import subprocess
import tarfile
import tempfile
import tomllib
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = tomllib.loads((ROOT / "package.toml").read_text(encoding="utf-8"))


class PackageTest(unittest.TestCase):
    def test_source_selection(self):
        files = MANIFEST["package"]["files"]
        self.assertCountEqual(
            files,
            [
                "launch", "main.py", "web/boot.js", "web/index.html",
                "pyproject.toml", "uv.lock", ".python-version", "LICENSE",
                "vendor/README.md", "vendor/LICENSE-APACHE", "vendor/LICENSE-MIT",
                *(
                    name
                    for arch in ("x86_64", "aarch64")
                    for name in (
                        f"vendor/uv-{arch}-unknown-linux-musl.tar.gz",
                        f"vendor/{arch}.archive.sha256",
                        f"vendor/{arch}.binary.sha256",
                    )
                ),
            ],
        )
        for name in files:
            with self.subTest(name=name):
                path = ROOT / name
                self.assertEqual(path.resolve(strict=True), path)
                self.assertTrue(path.is_file())

    def test_module_command(self):
        self.assertEqual(MANIFEST["manifest_version"], 1)
        self.assertTrue(os.access(ROOT / "launch", os.X_OK))
        package = MANIFEST["package"]
        (module,) = MANIFEST["modules"]
        self.assertEqual(
            f"{package['namespace']}.{package['id']}.{module['id']}", "example.blank.main"
        )
        self.assertEqual(module["command"], ["./launch"])
        self.assertEqual(module["startup_timeout_ms"], 300000)
        self.assertEqual(module["protocol"], "1.0")
        self.assertIs(module["pipe"], True)
        self.assertEqual(module["provides"], {"eupho.app": ["3.0"]})
        self.assertNotIn("extensions", module)
        self.assertFalse(module.get("requires"))
        self.assertFalse(module.get("allow_additional_requires"))

    def test_live_rejects_incompatible_core_before_install(self):
        check = runpy.run_path(str(ROOT / "tests/live.py"))["check"]
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (root / "package.toml").write_text(
            '[[modules]]\n[[modules.requires]]\nservice = "eupho.app"\nversion = "2.0"\n'
        )
        with self.assertRaisesRegex(ValueError, "eupho.app 3.0"):
            check(root, SimpleNamespace(eupho=root))
        self.assertFalse((root / "runtime").exists())

    def test_vendored_uv_archives_and_executables(self):
        vendor = ROOT / "vendor"
        for name in ("README.md", "LICENSE-APACHE", "LICENSE-MIT"):
            self.assertTrue((vendor / name).is_file(), name)
        for arch in ("x86_64", "aarch64"):
            with self.subTest(arch=arch):
                base = f"uv-{arch}-unknown-linux-musl"
                archive = vendor / f"{base}.tar.gz"
                compressed = vendor / f"{arch}.archive.sha256"
                binary = vendor / f"{arch}.binary.sha256"
                with archive.open("rb") as stream:
                    digest = hashlib.file_digest(stream, "sha256").hexdigest()
                self.assertEqual(compressed.read_text().split(), [digest, archive.name])
                with (
                    tarfile.open(archive, "r:gz") as tar,
                    tar.extractfile(f"{base}/uv") as stream,
                ):
                    digest = hashlib.file_digest(stream, "sha256").hexdigest()
                self.assertEqual(
                    binary.read_text().split(), [digest, f"uv-0.13.6-{arch}"]
                )

    def test_launch_requires_a_private_absolute_cache(self):
        for env in ({}, {"TENON_MODULE_CACHE": "."}):
            with self.subTest(env=env):
                probe = subprocess.run(
                    ["./launch", "--prewarm"],
                    cwd=ROOT,
                    env=env,
                    check=False,
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    timeout=5,
                )
                self.assertNotEqual(probe.returncode, 0)
                self.assertEqual(probe.stdout, b"")

    def test_launch_isolates_preparation_and_preserves_pipe_for_exec(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        cache = root / "module cache"
        (cache / "venv/bin").mkdir(parents=True)
        (root / "vendor").mkdir()
        arch = platform.machine()
        uv = cache / f"uv-0.13.6-{arch}"
        uv.write_text("""#!/bin/bash
set -eu
[[ ! -S /proc/self/fd/$TEST_FD ]] || exit 3
if read -r line; then exit 4; fi
[[ " $* " = *' --offline '* ]] || exit 5
[[ "$*" = 'sync --locked --no-dev --no-install-project --python 3.14.8 --offline' ]]
echo sync
""")
        uv.chmod(0o700)
        (root / f"vendor/{arch}.binary.sha256").write_text(
            f"{hashlib.sha256(uv.read_bytes()).hexdigest()}  {uv.name}\n"
        )
        python = cache / "venv/bin/python"
        python.write_text("""#!/bin/bash
set -eu
[[ -S /proc/self/fd/$TEST_FD ]] || exit 6
read -r line
printf '%s %s %s\\n' "$1" "$2" "$line"
""")
        python.chmod(0o700)
        host, channel = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        self.addCleanup(host.close)
        self.addCleanup(channel.close)
        fd = channel.fileno()
        for args in (["--prewarm"], []):
            probe = subprocess.run(
                [ROOT / "launch", *args],
                cwd=root,
                env={"TENON_MODULE_CACHE": str(cache), "TEST_FD": str(fd)},
                pass_fds=(fd,),
                input=b"initialize\n",
                capture_output=True,
                timeout=5,
                check=True,
            )
            self.assertEqual(probe.stdout, b"" if args else b"-IB main.py initialize\n")
            self.assertEqual(probe.stderr.strip(), b"sync")

    def test_sdk_locked_for_app(self):
        python = (ROOT / ".python-version").read_text(encoding="ascii").strip()
        self.assertEqual(python, "3.14.8")
        config = tomllib.loads((ROOT / "pyproject.toml").read_text())
        project = config["project"]
        lock = tomllib.loads((ROOT / "uv.lock").read_text())
        self.assertEqual(project["requires-python"], "==" + python)
        self.assertEqual(lock["requires-python"], project["requires-python"])
        self.assertNotIn("dependency-groups", config)
        self.assertEqual(project["version"], MANIFEST["package"]["version"])
        local, sdk = lock["package"]
        self.assertEqual(local["name"], project["name"])
        self.assertEqual(local["version"], project["version"])
        self.assertEqual(local["source"], {"virtual": "."})
        self.assertEqual(sdk["name"], "tenon-module-sdk")
        self.assertEqual(
            project["dependencies"],
            [f"tenon-module-sdk=={sdk['version']}"],
        )
        source = config["tool"]["uv"]["sources"][sdk["name"]]
        rev = source["rev"]
        self.assertEqual(local["dependencies"], [{"name": sdk["name"]}])
        self.assertEqual(rev, "96370915c357f82a95ceff36e7044dec2296bc99")
        self.assertEqual(source["git"], "https://github.com/eupho-project/tenon-host.git")
        self.assertEqual(source["subdirectory"], "sdk/python")
        self.assertEqual(
            sdk["source"]["git"],
            f"{source['git']}?subdirectory=sdk%2Fpython&rev={rev}#{rev}",
        )
