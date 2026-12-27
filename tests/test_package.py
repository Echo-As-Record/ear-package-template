"""离线检查源码交付声明；实际安装目录与预热由 live.py 验收。"""

import hashlib
import os
import platform
import socket
import subprocess
import tarfile
import tempfile
import tomllib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = tomllib.loads((ROOT / "package.toml").read_text(encoding="utf-8"))


class PackageTest(unittest.TestCase):
    def test_source_selection(self):
        files = MANIFEST["package"]["files"]
        self.assertCountEqual(
            files,
            [
                "launch",
                "modules/",
                "vendor/",
                "pyproject.toml",
                "uv.lock",
                ".python-version",
                "LICENSE",
            ],
        )
        for name in files:
            with self.subTest(name=name):
                path = ROOT / name
                self.assertEqual(path.resolve(strict=True), path)
                if name.endswith("/"):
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
                self.assertTrue((ROOT / entry).is_file())
                self.assertEqual(module["startup_timeout_ms"], 300000)
                self.assertEqual(module["protocol"], "1.0")
                self.assertIs(module.get("pipe", False), module["id"] == "text_count")
                self.assertNotIn("extensions", module)
                self.assertFalse(module.get("allow_additional_requires"))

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
if [[ " $* " = *' --group processor '* ]]; then echo sdk; else echo stdlib; fi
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
        for name, flags, group in (
            ("text_count", "-IB", b"sdk"),
            ("daylist", "-ISB", b"stdlib"),
        ):
            entry = f"modules/{name}/main.py"
            for args in (["--prewarm"], []):
                probe = subprocess.run(
                    [ROOT / "launch", *args, entry],
                    cwd=root,
                    env={"TENON_MODULE_CACHE": str(cache), "TEST_FD": str(fd)},
                    pass_fds=(fd,),
                    input=b"initialize\n",
                    capture_output=True,
                    timeout=5,
                    check=True,
                )
                self.assertEqual(
                    probe.stdout,
                    b"" if args else f"{flags} {entry} initialize\n".encode(),
                )
                self.assertEqual(probe.stderr.strip(), group)

    def test_sdk_locked_only_for_processor(self):
        python = (ROOT / ".python-version").read_text(encoding="ascii").strip()
        self.assertEqual(python, "3.14.8")
        config = tomllib.loads((ROOT / "pyproject.toml").read_text())
        project = config["project"]
        lock = tomllib.loads((ROOT / "uv.lock").read_text())
        self.assertEqual(project["requires-python"], "==" + python)
        self.assertEqual(lock["requires-python"], project["requires-python"])
        self.assertEqual(project["dependencies"], [])
        self.assertEqual(project["version"], MANIFEST["package"]["version"])
        local, sdk = lock["package"]
        self.assertEqual(local["name"], project["name"])
        self.assertEqual(local["version"], project["version"])
        self.assertEqual(local["source"], {"virtual": "."})
        self.assertEqual(sdk["name"], "tenon-module-sdk")
        self.assertEqual(
            config["dependency-groups"]["processor"],
            [f"tenon-module-sdk=={sdk['version']}"],
        )
        source = config["tool"]["uv"]["sources"][sdk["name"]]
        rev = source["rev"]
        self.assertRegex(rev, "^[0-9a-f]{40}$")
        self.assertEqual(source["subdirectory"], "sdk/python")
        self.assertEqual(
            sdk["source"]["git"],
            f"{source['git']}?subdirectory=sdk%2Fpython&rev={rev}#{rev}",
        )
