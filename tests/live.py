"""可选端到端验收。只接收可信工具路径，始终创建临时实例和合成账号。"""

import argparse
import hashlib
import http.client
import json
import os
import re
import secrets
import socket
import subprocess
import sys
import tempfile
import time
import tomllib
import uuid
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
API = "/api/dev0-3"
GRANTS = API + "/users/me/module-grants"
CORE = "eupho.core.main"
APP = "example.blank.main"
DEFAULT = {
    "runtime": "1.0",
    "size": 300,
    "sha256": "f023263ce643a3669c8f9fb2c3c85a433715618ca2690be1cf566617d03701d0",
}


def run(*args, cwd=None, timeout=45):
    return subprocess.check_output(args, cwd=cwd, timeout=timeout, text=True).strip()


def until(probe, timeout=20):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if result := probe():
            return result
        time.sleep(0.1)
    raise TimeoutError("等待合成验收条件超时")


class Client:
    def __init__(self, port):
        self.port = port
        self.headers = {}

    def request(self, method, path, body=None, status=200, *, archive=False):
        headers = self.headers.copy()
        if body is not None:
            body = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=6)
        try:
            conn.request(method, path, body, headers)
            reply = conn.getresponse()
            if reply.status != status:
                raise RuntimeError(f"{method} {path}: HTTP {reply.status}，预期 {status}")
            if archive:
                assert reply.headers.get_content_type() == "application/zip"
                assert reply.headers["Content-Length"] == str(DEFAULT["size"])
                assert reply.headers["X-Content-Type-Options"] == "nosniff"
                return reply.read()
            if status != 204:
                return json.loads(reply.read())
        finally:
            conn.close()

    def login(self, account):
        session = self.request(
            "POST", API + "/auth/login", account | {"device_id": str(uuid.uuid7())}
        )
        self.headers = {"Authorization": "Bearer " + session["access_token"]}
        return session["user"]

    def entry(self):
        modules = self.request("GET", API + "/modules")["modules"]
        if not modules:
            return None  # 等待 Core 与实际 App 绑定并完成准入。
        (entry,) = modules
        assert entry["id"] == APP and entry["role"] == "app"
        assert re.fullmatch("[0-9a-f]{64}", entry["app_revision"])
        assert entry["frontend"] == {"default": DEFAULT}
        assert entry["exports"] == {} and "ui" not in entry
        assert entry["requested_permissions"] == entry["granted_permissions"] == []
        assert entry["egress_scopes"] == entry["granted_scopes"] == []
        assert not entry.get("has_settings")
        return entry


def exercise(client):
    account = {"username": "alpha", "password": secrets.token_hex(16)}
    client.request("POST", API + "/auth/register", account, 201)
    client.login(account)
    entry = until(client.entry)
    revision = entry["app_revision"]
    path = f"{API}/modules/{APP}/frontends/{revision}/default"
    assert entry["enabled"] is False and client.request("GET", GRANTS)["grants"] == []
    client.request("GET", path, status=403)
    enabled = client.request(
        "PUT",
        f"{GRANTS}/{APP}",
        {
            "base_policy_revision": entry["policy_revision"],
            "enabled": True,
            "granted_permissions": [],
            "granted_scope_ids": [],
        },
    )
    assert enabled["enabled"] is True and enabled["granted_permissions"] == []
    data = client.request("GET", path, archive=True)
    assert len(data) == DEFAULT["size"]
    assert hashlib.sha256(data).hexdigest() == DEFAULT["sha256"]
    denied = client.request(
        "POST",
        API + "/app-calls",
        {"app_id": APP, "app_revision": revision, "method": "probe", "arguments": {}},
        status=404,
    )
    assert denied["type"].endswith("/method-not-exported")
    (grant,) = client.request("GET", GRANTS)["grants"]
    assert grant["id"] == APP
    client.request(
        "DELETE",
        f"{GRANTS}/{APP}?base_policy_revision={grant['policy_revision']}",
        status=204,
    )
    client.request("GET", path, status=403)


def installed_package(runtime, prefix):
    # 临时空实例中每个包只有一个已安装版本，不从工作树执行。
    (installed,) = (p for p in (runtime / "packages" / prefix).iterdir() if p.is_dir())
    return installed


def verify_delivery(installed, package):
    expected = {Path("package.toml"), *map(Path, package["files"])}
    actual = {p.relative_to(installed) for p in installed.rglob("*") if p.is_file()}
    assert actual == expected, actual ^ expected
    for path in expected:
        assert (installed / path).read_bytes() == (ROOT / path).read_bytes(), path


def prewarm(runtime, installed, identity, launcher, *, https_proxy=None):
    cache = runtime / "cache" / identity
    cache.mkdir(mode=0o700, parents=True, exist_ok=True)
    env = {"TENON_MODULE_CACHE": str(cache)}
    if https_proxy:
        env["HTTPS_PROXY"] = https_proxy
    # 仅在预热子进程内复用显式指定的受信 SDK 检出。
    if local := os.environ.get("TENON_TEST_SOURCE"):
        source = Path(local).resolve(strict=True)
        project = tomllib.loads((installed / "pyproject.toml").read_text())
        sdk = project["tool"]["uv"]["sources"]["tenon-module-sdk"]
        if run("git", "-C", source, "rev-parse", "HEAD") != sdk["rev"]:
            raise ValueError("本地 Tenon 提交与 SDK 锁不一致")
        env.update(
            GIT_CONFIG_COUNT="1",
            GIT_CONFIG_KEY_0=f"url.{source.as_uri()}.insteadOf",
            GIT_CONFIG_VALUE_0=sdk["git"],
        )

    output = subprocess.check_output(
        [launcher, "--prewarm"],
        cwd=installed,
        env=env,
        stdin=subprocess.DEVNULL,
        timeout=300,
    )
    assert not output, "预热不得占用协议 stdout"
    assert any(cache.iterdir()), identity
    return cache


def init_core(tenon, port):
    runtime = tenon[-1]
    installed = installed_package(runtime, CORE.rpartition(".")[0])
    # 只有受信 Core 的依赖预热可使用管理员的 HTTPS 代理。
    prewarm(
        runtime, installed, CORE, "./run", https_proxy=os.environ.get("HTTPS_PROXY")
    )
    data = runtime / "data" / CORE
    assert not any(data.iterdir())
    config = runtime / "config" / f"{CORE}.toml"
    server = f'[server]\nhost="127.0.0.1"\nport={port}\n'
    owner = {"username": "fixture_owner", "password": secrets.token_hex(16)}
    with config.open("x") as stream:
        config.chmod(0o600)
        stream.write(server + "[initial_admin]\n")
        for key, value in owner.items():
            stream.write(f"{key}={json.dumps(value)}\n")
    run(*tenon, "enable", CORE)
    with running(tenon, port) as instance:
        client = Client(port)
        assert client.login(owner)["is_admin"] is True
        path = API + "/admin/settings"
        settings = client.request("GET", path)
        assert settings["registration_enabled"] is False
        updated = client.request("PUT", path, settings | {"registration_enabled": True})
        assert updated["registration_enabled"] is True
        client.request("POST", API + "/auth/logout", status=204)
    config.write_text(server)
    run(*tenon, "disable", CORE)
    return instance


def check(root, args):
    runtime = root / "runtime"
    doc = tomllib.loads((ROOT / "package.toml").read_text(encoding="utf-8"))
    package = doc["package"]
    (module,) = doc["modules"]
    prefix = f"{package['namespace']}.{package['id']}"
    assert f"{prefix}.{module['id']}" == APP
    assert module["provides"] == {"eupho.app": ["3.0"]} and module["pipe"] is True
    core = tomllib.loads((args.eupho / "package.toml").read_text(encoding="utf-8"))
    (provider,) = core["modules"]
    if not any(
        item["service"] == "eupho.app" and item["version"] == "3.0"
        for item in provider.get("requires", [])
    ):
        raise ValueError("需要消费 eupho.app 3.0 的 Core，不能使用旧版 Server")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    tenon = [args.tenon, "--root", runtime]

    def manage(*params):
        return run(*tenon, *params)

    for source in (args.eupho, ROOT):
        inspection = manage("inspect", source)
        (fingerprint,) = re.findall(
            r"^fingerprint=(sha256-v1:[0-9a-f]{64})$", inspection, re.MULTILINE
        )
        manage("install", source, "--approve", "--expected-fingerprint", fingerprint)

    instance = init_core(tenon, port)
    installed = installed_package(runtime, prefix)
    verify_delivery(installed, package)
    prewarm(runtime, installed, APP, *module["command"])
    manage("grant", CORE, "consume", "eupho.app")
    manage("grant", APP, "provide", "eupho.app")
    manage("enable", CORE)
    manage("enable", APP)
    with running(tenon, port, instance):
        exercise(Client(port))
    assert not any((runtime / "data" / APP).iterdir()), "空应用不得写业务数据"
    print(f"{APP}：单应用准入、启用、300 字节 ZIP、拒绝未导出方法、撤销通过。")


@contextmanager
def running(tenon, port, instance=None):
    # 重启时也要先用不带任何账号凭据的探针核对实例。
    marker = tenon[-1] / "data" / CORE / "originals/.eupho-instance"
    probe = Client(port)
    with subprocess.Popen(
        [*tenon, "run"], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, text=True
    ) as host:

        def ready():
            if host.poll() is not None:
                raise RuntimeError("Tenon 提前退出")
            if not marker.is_file():
                return False
            try:
                info = probe.request("GET", "/info")
            except ConnectionError, TimeoutError:
                return False
            # 发送凭据前，用临时目录内的实例标记核对回环服务。
            current = marker.read_text(encoding="ascii").strip()
            assert uuid.UUID(current).version == 7
            assert instance is None or current == instance
            assert info["instance_id"] == current and info["mode"] == "normal"
            assert API.removeprefix("/api/") in info["api_versions"]
            return current

        try:
            yield until(ready, timeout=45)
        finally:
            if host.poll() is None:
                try:
                    host.communicate("stop\n", timeout=30)
                except subprocess.TimeoutExpired:
                    host.kill()
                    host.wait()
                    raise
        assert host.returncode == 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--eupho", required=True, type=Path, help="受信 Eupho Server 源码根目录"
    )
    parser.add_argument("--tenon", required=True, type=Path, help="受信 Tenon 二进制")
    args = parser.parse_args()
    if not __debug__ or sys.version_info < (3, 14) or os.getuid() == 0:
        parser.error("此验收工具要求非 root、Python 3.14+，且不关闭断言")
    args.eupho = args.eupho.resolve(strict=True)
    args.tenon = args.tenon.resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="eupho-template-", dir="/tmp") as temp:
        root = Path(temp)
        check(root, args)
