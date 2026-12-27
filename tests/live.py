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
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from threading import Barrier

ROOT = Path(__file__).resolve().parents[1]
API = "/api/dev0-2"
GRANTS = API + "/users/me/module-grants"
CORE = "eupho.core.main"


def run(*args, cwd=None, timeout=45):
    return subprocess.check_output(args, cwd=cwd, timeout=timeout, text=True).strip()


def until(probe, timeout=20):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if result := probe():
            return result
        time.sleep(0.1)
    raise TimeoutError("等待合成验收条件超时")


@contextmanager
def database(root):
    # 私有父目录；只挂载空的套接字子目录，不映射网络端口、不接受外部 DSN。
    folder = root / "pg"
    folder.mkdir()
    folder.chmod(0o777)
    container = run(
        "docker",
        "run",
        "--rm",
        "-d",
        "--network=none",
        "--mount",
        f"type=bind,src={folder},dst=/test",
        "-e",
        "POSTGRES_HOST_AUTH_METHOD=trust",
        "-e",
        "POSTGRES_DB=package_test",
        "postgres:17-alpine",
        "-c",
        "listen_addresses=",
        "-c",
        "unix_socket_directories=/var/run/postgresql,/test",
        "-c",
        "cluster_name=eupho_integration",
    )
    try:

        def ready():
            # 初始化阶段还会运行临时数据库，等容器的 PID 1 切到正式进程。
            processes = run("docker", "top", container, "-eo", "pid,comm").splitlines()
            if (
                len(processes) < 2
                or processes[1].split()[-1] != "postgres"
                or not (folder / ".s.PGSQL.5432").is_socket()
            ):
                return False
            probe = subprocess.run(
                [
                    "docker",
                    "exec",
                    container,
                    "psql",
                    "-h",
                    "/test",
                    "-U",
                    "postgres",
                    "-d",
                    "package_test",
                    "-Atc",
                    "SHOW cluster_name",
                ],
                capture_output=True,
                text=True,
                check=False,
                timeout=5,
            )
            return probe.returncode == 0 and probe.stdout.strip() == "eupho_integration"

        until(ready, timeout=45)
        yield f"dbname=package_test host={folder} port=5432 user=postgres"
    finally:
        stopped = subprocess.run(
            ["docker", "stop", container], capture_output=True, timeout=30, check=False
        )
        if stopped.returncode and sys.exception() is None:
            raise RuntimeError("临时容器未能正常停止，请核对：" + container)


class Client:
    def __init__(self, port):
        self.port = port
        self.headers = {}

    def request(self, method, path, body=None, status=200, mime="application/json"):
        if isinstance(body, dict):
            body = json.dumps(body).encode()
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=6)
        try:
            conn.request(method, path, body, self.headers | {"Content-Type": mime})
            reply = conn.getresponse()
            data = reply.read()
            expected = status if isinstance(status, tuple) else (status,)
            if reply.status not in expected:
                raise RuntimeError(
                    f"{method} {path.partition('?')[0]}: HTTP {reply.status}，预期 {status}"
                )
            value = None if reply.status == 204 else json.loads(data)
            return (reply.status, value) if isinstance(status, tuple) else value
        finally:
            conn.close()

    def login(self, name, *, second_device=None):
        account = {"username": name, "password": secrets.token_hex(16)}
        self.request("POST", API + "/auth/register", account, 201)

        def sign_in(client):
            session = client.request(
                "POST", API + "/auth/login", account | {"device_id": str(uuid.uuid7())}
            )
            client.headers = {"Authorization": "Bearer " + session["access_token"]}
            return session["user"]["id"]

        user = sign_in(self)
        if second_device is not None:
            second_user = sign_in(second_device)
            assert second_user == user and self.headers != second_device.headers

    def entry(self, identity):
        modules = self.request("GET", API + "/modules")["modules"]
        return next((m for m in modules if m["id"] == identity), None)

    def revoke(self, grant):
        self.request(
            "DELETE",
            f"{GRANTS}/{grant['id']}?base_policy_revision={grant['policy_revision']}",
            status=204,
        )

    def upload(
        self,
        data,
        kind="text_note",
        *,
        started_at="2026-12-20T12:00:00Z",
        ended_at=None,
    ):
        raw = str(uuid.uuid7())
        meta = {
            "id": raw,
            "type": kind,
            "format": None,
            "media_type": "text/plain",
            "file_name": "sample.txt",
            "capture_device_id": str(uuid.uuid7()),
            "started_at": started_at,
            "ended_at": ended_at,
            "timezone": "UTC",
            "source_type": None,
            "source_id": None,
            "capture_note": None,
            "file_size_bytes": len(data),
            "sha256": hashlib.sha256(data).hexdigest(),
        }
        boundary = secrets.token_hex(16)
        body = (
            (
                f'--{boundary}\r\nContent-Disposition: form-data; name="metadata"\r\n\r\n{json.dumps(meta)}\r\n'
                f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="sample.txt"\r\nContent-Type: text/plain\r\n\r\n'
            ).encode()
            + data
            + f"\r\n--{boundary}--\r\n".encode()
        )
        for status in (201, 200):
            receipt = self.request(
                "PUT",
                f"{API}/raw-data/{raw}",
                body,
                status,
                "multipart/form-data; boundary=" + boundary,
            )
            assert receipt["sha256"] == meta["sha256"]
        return raw


def exercise(client, identity):
    client.login("alpha")

    def task(raw):
        page = client.request(
            "GET", f"{API}/processing?raw_data_id={raw}&processor={identity}&limit=1"
        )
        assert page["next_cursor"] is None
        return page["items"][0] if page["items"] else None

    def done(raw):
        current = task(raw)
        return (
            current
            if current
            and current["status"] in {"succeeded", "failed", "cancelled", "rejected"}
            else None
        )

    def results(c, batch):
        return c.request("GET", API + "/records?processing_id=" + batch)["items"]

    module = until(lambda: client.entry(identity))
    assert (
        module["granted_inputs"] == [] and client.request("GET", GRANTS)["grants"] == []
    )
    assert "has_settings" not in module
    before = client.upload(b"before")
    assert task(before) is None
    approved = client.request(
        "PUT",
        f"{GRANTS}/{identity}",
        {"base_policy_revision": module["policy_revision"], "confirm_inputs": True},
    )
    assert approved["granted_inputs"]
    assert task(before) is None and task(client.upload(b"other", kind="other")) is None
    raw = client.upload("你好，Eupho".encode())
    job = until(lambda: done(raw))
    assert job["status"] == "succeeded" and job["attempts"] == job["result_count"] == 1
    (row,) = results(client, job["id"])
    assert row["raw_data_id"] == raw and row["producer"] == identity
    assert (row["type"], row["evidence"], row["content"]) == (
        "character_count",
        "computed",
        "字符数：8",
    )
    print(f"{identity} → {row['content']}，同 ID 重传未产生第二条记录。", flush=True)
    other = Client(client.port)
    other.login("beta")
    assert other.request("GET", GRANTS)["grants"] == []
    assert results(other, job["id"]) == []
    other.request("GET", API + "/processing/" + job["id"], status=404)
    empty = client.upload(b"")
    zero = until(lambda: done(empty))
    assert zero["status"] == "succeeded" and zero["result_count"] == 0
    assert results(client, zero["id"]) == []
    for data, reason in (
        (b"\xff", "invalid-input"),
        (b"a" * 131073, "input-too-large"),
    ):
        bad = client.upload(data)
        rejected = until(lambda raw_id=bad: done(raw_id))
        assert rejected["status"] == "rejected" and rejected["attempts"] == 1
        assert rejected["failure"] is None and rejected["result_count"] is None
        assert (
            rejected["rejection"]["reason"] == reason
            and rejected["rejection"]["message"].strip()
        )
        assert results(client, rejected["id"]) == []
        other.request("GET", API + "/processing/" + rejected["id"], status=404)
    # 撤销使用本人授权列表的修订，不能复用在线模块的表单修订。
    (grant,) = client.request("GET", GRANTS)["grants"]
    assert (
        grant["id"] == identity
        and grant["granted_inputs"] == approved["granted_inputs"]
    )
    client.revoke(grant)
    assert (
        client.request("GET", GRANTS)["grants"] == []
        and client.entry(identity)["granted_inputs"] == []
    )
    assert task(client.upload(b"off")) is None and results(client, job["id"]) == [row]
    print("默认停用、不补扫、输入筛选、零条成功、打回、账号隔离和撤权后历史回读通过。")


DAY = "2026-12-31"


def app_entry(client, identity, *, stats=False):
    entry = until(lambda: client.entry(identity))
    assert entry["role"] == "app" and re.fullmatch(
        "[0-9a-f]{64}", entry["app_revision"]
    )
    assert "availability" not in entry and "granted_scope_ids" not in entry
    assert entry["egress_scopes"] == entry["granted_scopes"] == []
    if stats:
        assert entry["has_settings"] is True and entry["requested_permissions"] == [
            "records.read"
        ]
    else:
        assert "has_settings" not in entry
        assert entry["requested_permissions"] == entry["granted_permissions"] == []
    return entry


def app_access(client, entry, enabled, *, read=False):
    permissions = ["records.read"] if read else []
    updated = client.request(
        "PUT",
        f"{GRANTS}/{entry['id']}",
        {
            "base_policy_revision": entry["policy_revision"],
            "enabled": enabled,
            "granted_permissions": permissions,
            "granted_scope_ids": [],
        },
    )
    assert (
        updated["enabled"] is enabled and updated["granted_permissions"] == permissions
    )
    return updated


def page_path(entry):
    return f"{API}/modules/{entry['id']}/resources/{entry['app_revision']}/default"


class Page:
    """每台设备读取自己的目录和页面；按页面映射构造业务调用，不拼接逻辑服务名。"""

    def __init__(self, client, identity, *, stats=False):
        self.client = client
        self.entry = app_entry(client, identity, stats=stats)
        assert self.entry["enabled"]
        page = client.request("GET", page_path(self.entry))
        self.calls = page["calls"]
        if stats:
            assert set(self.calls) == {"index", "load"} and page["actions"] == []
            assert page["requires"] == ["dated_list", "readonly_list"]
            assert page["content"][0]["content"][0]["bind"] == "data.load.sheet.items"
        else:
            assert set(self.calls) == {"index", "load", "save", "delete"}
        assert page["document"]["source"] == "data.load.sheet"
        assert page["document"]["list_field"] == "items"

    def call(self, slot, values, *, request_id=None, status=200):
        route = self.calls[slot]
        args = {key: values[path] for key, path in route["arguments"].items()}
        if slot in ("save", "delete"):
            args["request_id"] = request_id or str(uuid.uuid7())
        envelope = {
            "app_id": self.entry["id"],
            "app_revision": self.entry["app_revision"],
            "service": route["service"],
            "version": route["version"],
            "method": route["method"],
            "arguments": args,
        }
        return self.client.request("POST", API + "/app-calls", envelope, status)

    def index(self, start="2026-12-01", end="2027-01-01", *, status=200):
        return self.call(
            "index", {"view.start_date": start, "view.end_date": end}, status=status
        )

    def load(self, date=DAY, *, status=200):
        return self.call("load", {"view.date": date}, status=status)


class DayList(Page):
    def save(self, draft, *, request_id=None, status=200):
        return self.call(
            "save",
            {
                "view.date": draft["date"],
                "draft.id": draft["id"],
                "draft.base_revision": draft.get("revision"),
                "draft.list": draft["items"],
            },
            request_id=request_id,
            status=status,
        )

    def delete(self, sheet, *, request_id=None, status=200):
        return self.call(
            "delete",
            {
                "view.date": sheet["date"],
                "data.id": sheet["id"],
                "data.revision": sheet["revision"],
            },
            request_id=request_id,
            status=status,
        )


def new_sheet(text):
    return {
        "date": DAY,
        "id": str(uuid.uuid7()),
        "items": [{"id": str(uuid.uuid7()), "text": text}],
    }


def edited(sheet, text):
    (item,) = sheet["items"]
    return sheet | {"items": [item | {"text": text}]}


def concurrent_edits(first, second, sheet):
    # 真正同时发起两次 HTTP 请求，不预设哪个设备先到达应用。
    start = Barrier(2, timeout=5)
    drafts = [edited(sheet, "设备一提交"), edited(sheet, "设备二提交")]

    def submit(device, draft):
        start.wait()
        return device.save(draft, status=(200, 409))

    with ThreadPoolExecutor(max_workers=2) as pool:
        replies = list(pool.map(submit, (first, second), drafts))
    assert sorted(code for code, _ in replies) == [200, 409]
    index = 0 if replies[0][0] == 200 else 1
    winner = replies[index][1]
    assert replies[1 - index][1]["type"].endswith("/revision-conflict")
    assert winner["items"] == drafts[index]["items"]
    assert winner["id"] == sheet["id"] and winner["revision"] != sheet["revision"]
    assert first.load() == second.load() == {"sheet": winner}
    return winner


def exercise_app(client, second, other, identity):
    client.login("listalpha", second_device=second)
    other.login("listbeta")
    initial = app_entry(client, identity)
    assert not initial["enabled"] and not app_entry(other, identity)["enabled"]
    assert client.request("GET", GRANTS)["grants"] == []
    client.request("GET", page_path(initial), status=403)
    app_access(client, initial, True)
    first = DayList(client, identity)
    peer = DayList(second, identity)
    assert first.load() == peer.load() == {"sheet": None}
    assert first.index() == {"days": []}

    draft = new_sheet("合成清单")
    request_id = str(uuid.uuid7())
    created = first.save(draft, request_id=request_id)
    assert set(created) == {
        "id",
        "date",
        "revision",
        "created_at",
        "updated_at",
        "items",
    }
    assert all(created[key] == value for key, value in draft.items())
    assert created["revision"] and created["created_at"] and created["updated_at"]
    assert peer.load() == {"sheet": created}
    assert peer.save(draft, request_id=request_id) == created
    conflict = first.save(edited(draft, "不同参数"), request_id=request_id, status=409)
    assert conflict["type"].endswith("/request-conflict")
    assert first.index() == peer.index(start=DAY) == {"days": [DAY]}
    assert first.index(end=DAY) == {"days": []}
    first.index(end="2027-01-02", status=422)

    # 两台设备都持有初版。第二台先保存，第一台不能拿过期草稿覆盖它。
    update = edited(created, "第二台设备已编辑")
    changed = peer.save(update)
    assert changed["items"] == update["items"] and changed["id"] == created["id"]
    assert changed["revision"] != created["revision"]
    assert changed["created_at"] == created["created_at"]
    stale = first.save(edited(created, "旧草稿"), status=409)
    assert stale["type"].endswith("/revision-conflict")
    assert first.load() == {"sheet": changed}
    winner = concurrent_edits(first, peer, changed)

    # 第二个账号在相同日期写入独立清单，不能看到或覆盖第一个账号的内容。
    assert other.request("GET", GRANTS)["grants"] == []
    app_access(other, app_entry(other, identity), True)
    beta = DayList(other, identity)
    assert beta.load() == {"sheet": None} and beta.index() == {"days": []}
    # 故意复用文档、条目和请求 ID，验证隔离来自 Core 的 subject，而非 ID 恰好不同。
    private = beta.save(edited(draft, "另一个账号的清单"), request_id=request_id)
    assert private["items"][0]["text"] == "另一个账号的清单"
    assert private["revision"] != created["revision"]
    assert first.load() == peer.load() == {"sheet": winner}
    print(
        f"{identity}：双设备互读、写入重放、并发修订冲突和双账号隔离通过。", flush=True
    )

    off = app_access(second, app_entry(second, identity), False)
    assert first.load(status=403)["type"].endswith("/module-disabled")
    app_access(client, off, True)
    assert peer.load() == {"sheet": winner}
    (grant,) = second.request("GET", GRANTS)["grants"]
    assert grant["role"] == "app" and grant["id"] == identity and grant["enabled"]
    second.revoke(grant)
    assert client.request("GET", GRANTS)["grants"] == []
    assert not app_entry(client, identity)["enabled"]
    assert first.load(status=403)["type"].endswith("/module-disabled")
    assert beta.load() == {"sheet": private}
    return first, winner, private, draft, request_id, created, beta.entry


def check_restart(client, second, other, identity, saved):
    old, winner, private, draft, first_request, created, beta_before = saved
    current = app_entry(client, identity)
    assert current["app_revision"] == old.entry["app_revision"]
    assert (
        app_entry(other, identity)["policy_revision"] != beta_before["policy_revision"]
    )
    other.request(
        "PUT",
        f"{GRANTS}/{identity}",
        {
            "base_policy_revision": beta_before["policy_revision"],
            "enabled": False,
            "granted_permissions": [],
        },
        status=409,
    )
    assert not current["enabled"] and second.request("GET", GRANTS)["grants"] == []
    app_access(client, current, True)
    assert old.load() == {"sheet": winner}
    first = DayList(client, identity)
    peer = DayList(second, identity)
    beta = DayList(other, identity)
    assert first.load() == peer.load() == {"sheet": winner}
    assert beta.load() == {"sheet": private}
    assert first.save(draft, request_id=first_request) == created
    assert peer.load() == {"sheet": winner}
    request_id = str(uuid.uuid7())
    assert peer.delete(winner, request_id=request_id) == {"deleted": True}
    assert first.delete(winner, request_id=request_id) == {"deleted": True}
    assert first.load() == peer.load() == {"sheet": None}
    assert first.index() == {"days": []}
    assert beta.load() == {"sheet": private} and beta.index() == {"days": [DAY]}
    print(
        "eupho.app 2.0 单向调用：停用、撤权、重启换绑、私有数据回读与删除重放通过。",
        flush=True,
    )


def exercise_stats(client, identity, processor=None):
    """同一账号跨设备改设置。不同账号、应用和处理器的授权互不替代。"""
    peer, other = Client(client.port), Client(client.port)
    client.login("statsalpha", second_device=peer)
    other.login("statsbeta")
    initial = app_entry(client, identity, stats=True)
    assert not initial["enabled"] and not initial["granted_permissions"]
    settings_path = f"{API}/users/me/module-settings/{identity}"
    before = client.request("GET", settings_path)
    assert before["id"] == identity and before["settings"] == {"by_type": False}
    assert before["settings_schema"]["properties"]["by_type"]["default"] is False
    assert (
        other.request("GET", settings_path)["settings_revision"]
        != before["settings_revision"]
    )
    change = {
        "base_settings_revision": before["settings_revision"],
        "settings": {"by_type": True},
    }
    client.request(
        "PUT", settings_path, change | {"settings": {"by_type": 1}}, status=422
    )
    enabled = app_access(client, initial, True)
    page = Page(client, identity, stats=True)
    stamp = "2026-12-20"
    denied = page.load(stamp, status=403)
    assert denied["permission_request"]["missing_permissions"] == ["records.read"]
    assert page.index(status=403)["type"].endswith("/permission-denied")
    granted = app_access(client, enabled, True, read=True)
    assert granted["app_revision"] == initial["app_revision"]
    assert page.index() == {"days": []}
    # 一天 21 条，强制翻页。最后一条跨午夜，只在开始日计一次。
    for _ in range(20):
        client.upload(b"synthetic, not returned", kind="sample")
    client.upload(
        b"cross-day",
        kind="sample",
        started_at=stamp + "T23:50:00Z",
        ended_at="2026-12-21T00:20:00Z",
    )
    assert page.index() == {"days": [stamp]}

    def rows(date, total, **counts):
        items = [{"id": "total", "text": f"记录总数：{total}"}]
        items.extend(
            {"id": f"type-{key}", "text": f"{key}：{value}"}
            for key, value in counts.items()
        )
        return {"sheet": {"date": date, "items": items}}

    assert page.load(stamp) == rows(stamp, 21)
    assert page.load("2026-12-21") == rows("2026-12-21", 0)
    changed = peer.request("PUT", settings_path, change)
    assert changed["settings_revision"] != before["settings_revision"]
    client.request("PUT", settings_path, change, status=409)
    assert client.request("GET", settings_path)["settings"] == {"by_type": True}
    assert page.load(stamp) == rows(stamp, 21, base=21)
    assert other.request("GET", settings_path)["settings"] == {"by_type": False}
    app_access(other, app_entry(other, identity, stats=True), True, read=True)
    beta = Page(other, identity, stats=True)
    assert beta.index() == {"days": []}
    other.upload(b"beta", kind="sample")
    assert beta.load(stamp) == rows(stamp, 1)
    assert page.load(stamp) == rows(stamp, 21, base=21)
    if processor:
        proc = until(lambda: client.entry(processor))
        assert not proc["granted_inputs"]
        client.request(
            "PUT",
            f"{GRANTS}/{processor}",
            {"base_policy_revision": proc["policy_revision"], "confirm_inputs": True},
        )
        raw = client.upload(b"new text")
        path = f"{API}/processing?raw_data_id={raw}&processor={processor}&limit=1"
        until(lambda: client.request("GET", path)["items"][0]["status"] == "succeeded")
        assert page.load(stamp) == rows(stamp, 23, base=22, character_count=1)
    # 先仅撤回 records.read，再彻底撤销，核对两种 403 的区别。
    current = app_entry(client, identity, stats=True)
    assert current["policy_revision"] == granted["policy_revision"]
    app_access(client, current, True)
    assert page.load(stamp, status=403)["type"].endswith("/permission-denied")
    grant = next(
        g for g in peer.request("GET", GRANTS)["grants"] if g["id"] == identity
    )
    peer.revoke(grant)
    assert page.load(stamp, status=403)["type"].endswith("/module-disabled")
    assert client.request("GET", settings_path)["settings"] == {"by_type": True}
    assert beta.load(stamp) == rows(stamp, 1)
    print(f"{identity}：分页、跨日、双设备设置、账号隔离和两级撤权通过。", flush=True)


def installed_package(runtime, prefix):
    # 临时空实例中每个包只有一个已安装版本，不从工作树执行。
    (installed,) = (p for p in (runtime / "packages" / prefix).iterdir() if p.is_dir())
    return installed


def verify_delivery(installed, package):
    expected = {Path("package.toml")}
    for name in package["files"]:
        source = ROOT / name
        if source.is_dir():
            expected.update(
                p.relative_to(ROOT) for p in source.rglob("*") if p.is_file()
            )
        else:
            expected.add(Path(name))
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


def init_core(runtime, cfg):
    installed = installed_package(runtime, CORE.rpartition(".")[0])
    # 只有受信 Core 的依赖预热可使用管理员的 HTTPS 代理。
    cache = prewarm(
        runtime, installed, CORE, "./run", https_proxy=os.environ.get("HTTPS_PROXY")
    )
    subprocess.run(
        [
            cache / "venv/bin/python",
            "-EBs",
            "-m",
            "src.eupho_core",
            "--config",
            cfg,
            "--init",
        ],
        cwd=installed,
        env={},
        stdin=subprocess.DEVNULL,
        timeout=45,
        check=True,
    )
    instance = (cfg.parent / "files/.eupho-instance").read_text(encoding="ascii").strip()
    assert str(uuid.UUID(instance)) == instance
    return instance


def check(root, args, dsn):
    runtime = root / "runtime"
    doc = tomllib.loads((ROOT / "package.toml").read_text(encoding="utf-8"))
    package = doc["package"]
    prefix = f"{package['namespace']}.{package['id']}"
    identities = {m["id"]: f"{prefix}.{m['id']}" for m in doc["modules"]}
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    cfg = root / "eupho.toml"
    cfg.write_text(
        f'[server]\nport={port}\n[auth]\nregistration_enabled=true\n[storage]\ndsn={json.dumps(dsn)}\ndirectory="files"\n'
    )
    cfg.chmod(0o600)

    tenon = [args.tenon, "--root", runtime]

    def manage(*params):
        return run(*tenon, *params)

    for source in (args.eupho, ROOT):
        inspection = manage("inspect", source)
        (fingerprint,) = re.findall(
            r"^fingerprint=(sha256-v1:[0-9a-f]{64})$", inspection, re.MULTILINE
        )
        manage("install", source, "--approve", "--expected-fingerprint", fingerprint)

    instance = init_core(runtime, cfg)
    installed = installed_package(runtime, prefix)
    verify_delivery(installed, package)
    # 串行预热各模块冷缓存，不透传测试进程的环境变量。
    for identity in identities.values():
        prewarm(runtime, installed, identity, "./launch")
    (runtime / "config" / f"{CORE}.toml").write_text(
        f"config_path={json.dumps(str(cfg))}\n"
    )
    # 同包不共享许可。对同一个 Core 去重授权，但为每个实际提供者分别开通服务。
    grants = set()
    for module in doc["modules"]:
        identity = identities[module["id"]]
        for service in module["provides"]:
            grants.add((identity, "provide", service))
            grants.add((CORE, "consume", service))
        for required in module.get("requires", []):
            grants.add((CORE, "provide", required["service"]))
            grants.add((identity, "consume", required["service"]))
    for grant in sorted(grants):
        manage("grant", *grant)
    manage("enable", CORE)
    for identity in identities.values():
        manage("enable", identity)
    with running(tenon, port, instance):
        processor = identities.get("text_count")
        if processor:
            exercise(Client(port), processor)
        if "record_count" in identities:
            exercise_stats(Client(port), identities["record_count"], processor)
        if "daylist" not in identities:
            return
        client, second, other = Client(port), Client(port), Client(port)
        saved = exercise_app(client, second, other, identities["daylist"])
    with running(tenon, port, instance):
        check_restart(client, second, other, identities["daylist"], saved)


@contextmanager
def running(tenon, port, instance):
    # 重启时也要先用不带任何账号凭据的探针核对实例。
    probe = Client(port)
    with subprocess.Popen(
        [*tenon, "run"], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, text=True
    ) as host:

        def ready():
            if host.poll() is not None:
                raise RuntimeError("Tenon 提前退出")
            try:
                info = probe.request("GET", "/info")
            except (ConnectionError, TimeoutError):
                return False
            # 即使有端口竞争，也绝不向未经核对的已有服务注册或上传。
            assert info["instance_id"] == instance and info["mode"] == "normal"
            assert API.removeprefix("/api/") in info["api_versions"]
            return True

        try:
            until(ready)
            yield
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
        with database(root) as dsn:
            check(root, args, dsn)
