"""仅用标准库测试作者包。宿主与单连接原件流使用合成替身。"""

import asyncio
import hashlib
import importlib.util
import json
import os
import secrets
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock

ROOT = Path(__file__).resolve().parents[1]
PACK = [sys.executable, "-ISB", ROOT / "tools/pack.py"]


def source(size):
    return {
        "file_size_bytes": size,
        "started_at": "2026-12-20T12:00:00Z",
        "ended_at": None,
        "type": "text_note",
        "format": None,
        "media_type": "text/plain",
        "timezone": "UTC",
    }


class PackageTest(unittest.TestCase):
    def test_runtime_files_and_no_overwrite(self):
        with tempfile.TemporaryDirectory() as tmp:
            package = Path(tmp) / "新目录"
            subprocess.run([*PACK, package], check=True, stdout=subprocess.DEVNULL)
            self.assertEqual(
                {p.name for p in package.iterdir()},
                {"main.py", "processor.py", "package.toml"},
            )
            self.assertTrue(os.access(package / "main.py", os.X_OK))
            self.assertEqual(
                (package / "main.py").read_bytes(), (ROOT / "main.py").read_bytes()
            )
            result = subprocess.run([*PACK, package], capture_output=True, check=False)
            self.assertNotEqual(result.returncode, 0)
            doc = tomllib.loads((package / "package.toml").read_text(encoding="utf-8"))
            (module,) = doc["modules"]
            self.assertEqual(doc["manifest_version"], 1)
            self.assertEqual(module["protocol"], "1.0")
            self.assertNotIn("extensions", module)
            self.assertEqual(module["provides"], {"ear.processor": ["2.0"]})
            self.assertEqual(
                module["requires"],
                [{"service": "ear.task_context", "version": "3.0", "optional": False}],
            )


class BusinessFailureTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        spec = importlib.util.spec_from_file_location("text_count_main", ROOT / "main.py")
        impl = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(impl)
        self.impl = impl

    async def test_calculation_error_is_not_a_rejection_or_zero_results(self):
        impl = self.impl
        impl.process = Mock(side_effect=RuntimeError("private diagnostics"))
        module = impl.Module()
        module.binding = "b1"
        module.request = AsyncMock(return_value={})
        await module.start("attempt-1", source(0), "b1")
        (fail,) = module.request.await_args_list
        self.assertEqual(fail.args[1]["method"], "fail")
        self.assertEqual(
            fail.args[1]["arguments"],
            {"handle": "attempt-1", "reason": "processor-failed"},
        )

    async def test_emit_waits_for_each_ack_and_never_replays_or_commits_on_error(self):
        rows = [{"content": "一"}, {"content": "二"}]
        self.impl.process = Mock(return_value=rows)
        for failure in (
            {},
            {"received": 1},
            {"received": False},
            {"received": True, "extra": 1},
            self.impl.Interrupted(),
        ):
            with self.subTest(error=failure):
                module = self.impl.Module()
                module.binding = "b1"
                module.request = AsyncMock(side_effect=[{"received": True}, failure])
                await module.start("h", source(0), "b1")
                calls = [c.args[1] for c in module.request.await_args_list]
                self.assertEqual([c["method"] for c in calls], ["emit", "emit"])
                self.assertEqual(
                    [c["arguments"] for c in calls],
                    [{"handle": "h", "record": r} for r in rows],
                )

    async def test_record_limit_does_not_publish_a_prefix(self):
        module = self.impl.Module()
        module.binding = "b1"
        module.request = AsyncMock(return_value={})
        self.impl.process = Mock(return_value=[{"n": 1}] * 4097)
        await module.start("h", source(0), "b1")
        (failure,) = module.request.await_args_list
        self.assertEqual(failure.args[1]["method"], "fail")
        self.assertEqual(
            failure.args[1]["arguments"], {"handle": "h", "reason": "invalid-result"}
        )

    async def test_multiple_records_finish_once_with_only_input_receipt(self):
        module = self.impl.Module()
        module.binding = "b1"
        self.impl.process = Mock(return_value=[{"n": 1}, {"n": 2}])
        module.request = AsyncMock(
            side_effect=[
                {"received": True},
                {"received": True},
                self.impl.Interrupted(),
            ]
        )
        await module.start("h", source(0), "b1")
        calls = [c.args[1] for c in module.request.await_args_list]
        self.assertEqual([c["method"] for c in calls], ["emit", "emit", "complete"])
        self.assertEqual(
            calls[-1]["arguments"],
            {"handle": "h", "size": 0, "sha256": hashlib.sha256(b"").hexdigest()},
        )


class WireTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.package = self.temp / "out"
        await asyncio.to_thread(
            subprocess.run, [*PACK, self.package], check=True, stdout=subprocess.DEVNULL
        )
        doc = tomllib.loads((self.package / "package.toml").read_text(encoding="utf-8"))
        (module,) = doc["modules"]
        self.identity = ".".join(
            [doc["package"]["namespace"], doc["package"]["id"], module["id"]]
        )
        self.proc = await asyncio.create_subprocess_exec(
            self.package / "main.py",
            cwd=self.temp,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            stdin=asyncio.subprocess.PIPE,
        )
        self.addAsyncCleanup(self.cleanup)
        self.view = {
            "service": "ear.task_context",
            "version": "3.0",
            "revision": 1,
            "bindings": [
                {"id": "wrong", "provider": "other.app.main", "version": "3.0"},
                {"id": "old", "provider": "ear.core.main", "version": "2.0"},
                {"id": "b1", "provider": "ear.core.main", "version": "3.0"},
            ],
        }
        self.send(
            id=1,
            method="tenon.initialize",
            params={
                "module": {"id": self.identity, "version": module["version"]},
                "instance": "instance",
                "protocol": "1.0",
                "config": {},
                "resources": {},
                "dependencies": [self.view],
            },
        )
        self.assertEqual((await self.read())["result"], {})
        ready = await self.read()
        self.assertEqual((ready["method"], ready["id"]), ("tenon.ready", 1))
        self.send(id=1, result={})
        self.args = {
            "service": "ear.processor",
            "version": "2.0",
            "method": "start",
            "arguments": {"handle": "attempt-1", "input": source(1)},
            "caller": {"module": "ear.core.main", "instance": "core-1"},
            "timeout_ms": 7000,
        }

    def send(self, **message):
        self.proc.stdin.write(
            json.dumps({"jsonrpc": "2.0", **message}).encode() + b"\n"
        )

    async def read(self):
        data = await asyncio.wait_for(self.proc.stdout.readline(), 3)
        self.assertTrue(data.endswith(b"\n"))
        frame = json.loads(data)
        self.assertEqual(frame["jsonrpc"], "2.0")
        return frame

    async def cleanup(self):
        if self.proc.returncode is None:
            self.proc.kill()
        await asyncio.wait_for(self.proc.wait(), 3)
        self.proc.stdin.close()
        self.assertEqual(await self.proc.stderr.read(), b"")

    async def stop(self):
        self.send(
            id=100,
            method="tenon.shutdown",
            params={"reason": "disabled", "timeout_ms": 5000},
        )
        self.assertEqual(await self.read(), {"jsonrpc": "2.0", "id": 100, "result": {}})
        self.assertEqual(await asyncio.wait_for(self.proc.wait(), 3), 0)

    async def call(self, method):
        frame = await self.read()
        self.assertEqual(frame["method"], "tenon.call")
        params = frame["params"]
        self.assertEqual((params["method"], params["binding"]), (method, "b1"))
        self.assertNotIn("parent_id", params)
        self.assertEqual(params["arguments"]["handle"], "attempt-1")
        return frame["id"], params

    async def start(self, size, **metadata):
        self.send(
            id=2,
            method="tenon.invoke",
            params=self.args
            | {"arguments": {"handle": "attempt-1", "input": source(size) | metadata}},
        )
        ack = await self.read()
        self.assertEqual((ack["id"], ack["result"]), (2, {"accepted": True}))

    async def deliver(self, data, terminal="complete"):
        await self.start(len(data))
        key, params = await self.call("open")
        self.assertEqual(params["arguments"], {"handle": "attempt-1"})
        endpoint = "ear-task-" + secrets.token_hex(16)
        token = secrets.token_bytes(32)

        async def serve(reader, writer):
            try:
                if await reader.readexactly(32) == token:
                    writer.write(data)
                    await writer.drain()
            finally:
                writer.close()
                await writer.wait_closed()

        async with await asyncio.start_unix_server(serve, "\0" + endpoint):
            self.send(
                id=key,
                result={"endpoint": endpoint, "size": len(data), "key": token.hex()},
            )
            if terminal == "complete":
                emitted, request = await self.call("emit")
                self.assertEqual(set(request["arguments"]), {"handle", "record"})
                self.send(id=emitted, result={"received": True})
            reply, body = await self.call(terminal)
            self.send(id=reply, result={"received": True})
            if terminal == "complete":
                self.assertEqual(set(body["arguments"]), {"handle", "size", "sha256"})
                return request["arguments"]["record"], body["arguments"]
            return body["arguments"]

    async def test_describe_is_strict_and_needs_no_ticket(self):
        describe = self.args | {"method": "describe", "arguments": {}}
        self.send(id=2, method="tenon.invoke", params=describe)
        self.assertEqual(
            (await self.read())["result"],
            {
                "inputs": [
                    {
                        "type": "text_note",
                        "unformatted": True,
                        "media_types": ["text/plain"],
                    }
                ],
                "outputs": [{"type": "character_count", "evidence": "computed"}],
                "formats": [],
            },
        )
        for key, invalid in enumerate(
            (
                {"arguments": {"ticket": "unexpected"}},
                {"arguments": []},
                {"caller": {"module": "other.app.main", "instance": "other"}},
                {"service": "other.processor"},
                {"version": "1.0"},
            ),
            3,
        ):
            self.send(id=key, method="tenon.invoke", params=describe | invalid)
            self.assertEqual((await self.read())["error"]["code"], -32602)
        await self.stop()

    async def test_unicode_count_and_single_source(self):
        data = "你好，Ear".encode()
        row, result = await self.deliver(data)
        self.assertEqual(result["sha256"], hashlib.sha256(data).hexdigest())
        self.assertEqual(result["size"], len(data))
        self.assertEqual(
            row,
            {
                "started_at": source(0)["started_at"],
                "ended_at": None,
                "type": "character_count",
                "evidence": "computed",
                "content": "字符数：6",
            },
        )
        await self.stop()

    async def test_empty_success_has_receipt_and_no_stream(self):
        await self.start(0)
        reply, body = await self.call("complete")
        self.assertEqual(
            body["arguments"],
            {
                "handle": "attempt-1",
                "size": 0,
                "sha256": hashlib.sha256(b"").hexdigest(),
            },
        )
        self.send(id=reply, result={"received": True})
        await self.stop()

    async def test_invalid_utf8_is_rejected_without_echo(self):
        self.assertEqual(
            await self.deliver(b"private sample\xff", "reject"),
            {
                "handle": "attempt-1",
                "reason": "invalid-input",
                "message": "文本不是有效的 UTF-8。",
            },
        )
        await self.stop()

    async def test_oversize_rejected_before_read(self):
        await self.start(131073)
        reply, body = await self.call("reject")
        self.assertEqual(
            body["arguments"],
            {
                "handle": "attempt-1",
                "reason": "input-too-large",
                "message": "文本超过 128 KiB 上限。",
            },
        )
        self.send(id=reply, result={})
        await self.stop()

    async def test_unsupported_metadata_rejected_before_read(self):
        await self.start(10, format="other.note.v1")
        reply, body = await self.call("reject")
        self.assertEqual(
            body["arguments"],
            {
                "handle": "attempt-1",
                "reason": "invalid-input",
                "message": "仅支持无格式的纯文本笔记。",
            },
        )
        self.send(id=reply, result={})
        await self.stop()

    async def test_reject_forged_target_and_extra_source(self):
        for key, change in enumerate(
            (
                {"caller": {"module": "other.app.main", "instance": "x"}},
                {"arguments": {"ticket": "old"}},
                {"arguments": {"handle": "h", "input": source(1), "settings": {}}},
                {
                    "arguments": {
                        "handle": "x",
                        "input": source(0) | {"raw_data_id": "foreign"},
                    }
                },
                {"arguments": {"handle": "x", "input": source(True)}},
                {"method": "other"},
                {"version": "1.0"},
            ),
            2,
        ):
            self.send(id=key, method="tenon.invoke", params=self.args | change)
            reply = await self.read()
            self.assertEqual(reply["id"], key)
            self.assertEqual(reply["error"]["code"], -32602)
        await self.stop()

    async def test_rebinding_never_redirects_accepted_call(self):
        await self.start(1)
        key, _ = await self.call("open")
        self.send(
            method="tenon.services_changed",
            params=self.view | {"revision": 2, "bindings": []},
        )
        self.send(method="tenon.services_changed", params=self.view)
        self.send(id=key, result={})
        self.send(id=3, method="tenon.invoke", params=self.args)
        self.assertEqual((await self.read())["error"]["code"], -32008)
        await self.stop()

    async def test_shutdown_with_pending_call(self):
        await self.start(1)
        key, _ = await self.call("open")
        self.send(id=3, method="tenon.shutdown", params={})
        cancel = await self.read()
        self.assertEqual(
            (cancel["method"], cancel["params"]), ("tenon.cancel", {"id": key})
        )
        self.assertEqual((await self.read())["id"], 3)
        self.assertEqual(await asyncio.wait_for(self.proc.wait(), 3), 0)
