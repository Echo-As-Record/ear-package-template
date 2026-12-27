"""合成任务：SDK 管道读写和控制帧分开验证，端点交付留给真实宿主。"""

import asyncio
import hashlib
import importlib.util
import json
import os
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest.mock import Mock, call, patch

from tenon_sdk import Pipe, RpcError, ServiceError, Session

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "text_count_main", ROOT / "modules/text_count/main.py"
)
impl = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(impl)
ACK = {"received": True}
AUTH = {"handle": "attempt-1"}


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


def start(size):
    return {
        "service": "eupho.processor",
        "version": "2.0",
        "method": "start",
        "arguments": AUTH | {"input": source(size)},
        "caller": {"module": "eupho.core.main", "instance": "core-1"},
        "timeout_ms": 7000,
    }


class ProcessorTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.peer = Mock(spec=Session)
        self.peer.select.return_value = "b1"
        self.peer.changed = asyncio.Event()
        self.module = impl.Module(self.peer)
        self.addAsyncCleanup(self.module.close)

    async def run_task(self, size):
        self.assertEqual(await self.module.invoke(2, start(size)), {"accepted": True})
        await asyncio.wait_for(self.module.job, 2)

    def calls(self):
        return [(c.args[1], c.args[2]) for c in self.peer.call.await_args_list]

    def endpoint(self, *blocks):
        pipe = Mock(spec=Pipe, pipe_id="pipe-1")
        pipe.close.return_value = None
        pipe.__enter__ = Mock(return_value=pipe)
        pipe.__exit__ = Mock(side_effect=lambda *_: pipe.close())
        pipe.read.side_effect = blocks
        self.peer.create_pipe.return_value = pipe
        return pipe

    async def test_unicode_count_across_blocks_and_pipe_backpressure(self):
        data = b"a" * 65535 + "你".encode() + b"b" * 65534
        reader, writer = os.pipe2(os.O_NONBLOCK | os.O_CLOEXEC)
        with Pipe("pipe-1", reader, False) as rx, Pipe("pipe-1", writer, True) as tx:
            self.peer.create_pipe.return_value = rx
            self.peer.call.side_effect = [{"size": len(data)}, ACK, ACK]

            async def send():
                await tx.write(data)
                tx.close()

            await asyncio.wait_for(asyncio.gather(self.run_task(len(data)), send()), 3)
            with self.assertRaises(ValueError):
                await rx.read(1)  # 处理器已关闭读取端。
        self.peer.create_pipe.assert_awaited_once_with("b1", "receive")
        self.peer.cancel_pipe.assert_not_awaited()
        self.assertEqual(
            self.peer.call.await_args_list,
            [
                call("b1", "open", AUTH | {"pipe_id": "pipe-1"}, timeout_ms=5000),
                call(
                    "b1",
                    "emit",
                    AUTH
                    | {
                        "record": {
                            "started_at": source(0)["started_at"],
                            "ended_at": None,
                            "type": "character_count",
                            "evidence": "computed",
                            "content": "字符数：131070",
                        }
                    },
                    timeout_ms=5000,
                ),
                call(
                    "b1",
                    "complete",
                    AUTH
                    | {"size": len(data), "sha256": hashlib.sha256(data).hexdigest()},
                    timeout_ms=5000,
                ),
            ],
        )

    async def test_open_receipt_required_before_read_no_retry_or_fallback(self):
        for bad in (
            None,
            [],
            {},
            {"size": True},
            {"size": 1.0},
            {"size": 2},
            {"size": 1, "extra": "unexpected"},
            RpcError(-32004),
            TimeoutError(),
        ):
            with self.subTest(bad=bad):
                self.peer.reset_mock()
                pipe = self.endpoint(b"x", b"")
                self.peer.call.side_effect = [bad, {}]
                self.peer.cancel_pipe.side_effect = RpcError(-32002)
                await self.run_task(1)
                self.peer.create_pipe.assert_awaited_once_with("b1", "receive")
                self.peer.cancel_pipe.assert_awaited_once_with("pipe-1")
                pipe.read.assert_not_awaited()
                pipe.close.assert_called_once()
                self.assertEqual(
                    self.calls(),
                    [
                        ("open", AUTH | {"pipe_id": "pipe-1"}),
                        ("fail", AUTH | {"reason": "interrupted"}),
                    ],
                )

    async def test_invalid_or_truncated_stream_never_publishes(self):
        for blocks in ((b"",), (b"x", b"y"), (b"xy",), (OSError(),)):
            with self.subTest(blocks=blocks):
                self.peer.reset_mock()
                pipe = self.endpoint(*blocks)
                self.peer.call.side_effect = [{"size": 1}, {}]
                await self.run_task(1)
                pipe.close.assert_called_once()
                self.peer.cancel_pipe.assert_not_awaited()
                self.peer.create_pipe.assert_awaited_once()
                self.assertEqual([m for m, _ in self.calls()], ["open", "fail"])

    async def test_eof_timeout_even_after_expected_byte_count(self):
        pipe = self.endpoint()

        async def read(size):
            if pipe.read.await_count == 1:
                return b"x"
            await asyncio.Event().wait()

        pipe.read.side_effect = read
        self.peer.call.side_effect = [{"size": 1}, {}]
        with patch.object(impl, "READ_TIMEOUT", 0.02):
            await self.run_task(1)
        self.assertEqual(pipe.read.await_args_list[-1], call(1))
        pipe.close.assert_called_once()
        self.peer.cancel_pipe.assert_not_awaited()
        self.assertEqual([m for m, _ in self.calls()], ["open", "fail"])

    async def test_shutdown_cancels_open_and_withdraws_unconfirmed_pipe(self):
        opened = asyncio.Event()

        async def stall(*args, **kwargs):
            opened.set()
            await asyncio.Event().wait()

        pipe = self.endpoint()
        self.peer.call.side_effect = stall
        await self.module.invoke(2, start(1))
        await asyncio.wait_for(opened.wait(), 1)
        with self.assertRaises(ServiceError) as error:
            await self.module.invoke(3, start(1))
        self.assertEqual(error.exception.kind, "busy")
        await self.module.close()
        self.assertTrue(self.module.job.cancelled())
        pipe.close.assert_called_once()
        pipe.read.assert_not_awaited()
        self.peer.cancel_pipe.assert_awaited_once_with("pipe-1")
        self.peer.call.assert_awaited_once()

    async def test_rebinding_interrupts_pending_read_and_never_redirects(self):
        reading = asyncio.Event()

        async def stall(size):
            reading.set()
            await asyncio.Event().wait()

        pipe = self.endpoint()
        pipe.read.side_effect = stall
        self.peer.call.return_value = {"size": 1}
        watch = asyncio.create_task(self.module.watch())
        try:
            await self.module.invoke(2, start(1))
            await asyncio.wait_for(reading.wait(), 1)
            self.peer.select.return_value = "b2"
            self.peer.changed.set()
            with self.assertRaises(asyncio.CancelledError):
                await asyncio.wait_for(self.module.job, 1)
        finally:
            watch.cancel()
            await asyncio.gather(watch, return_exceptions=True)
        pipe.close.assert_called_once()
        self.peer.cancel_pipe.assert_not_awaited()
        self.peer.call.assert_awaited_once()

    async def test_invalid_utf8_is_rejected_without_echo(self):
        data = b"private sample\xff"
        self.endpoint(data, b"")
        self.peer.call.side_effect = [{"size": len(data)}, ACK]
        await self.run_task(len(data))
        self.assertEqual(
            self.calls(),
            [
                ("open", AUTH | {"pipe_id": "pipe-1"}),
                (
                    "reject",
                    AUTH
                    | {"reason": "invalid-input", "message": "文本不是有效的 UTF-8。"},
                ),
            ],
        )

    async def test_calculation_error_is_not_a_rejection_or_zero_results(self):
        self.peer.call.return_value = {}
        with patch.object(
            impl, "process", side_effect=RuntimeError("private diagnostics")
        ):
            await self.run_task(0)
        self.assertEqual(
            self.calls(), [("fail", AUTH | {"reason": "processor-failed"})]
        )
        self.peer.create_pipe.assert_not_awaited()

    async def test_emit_waits_for_each_ack_and_never_replays_or_commits_on_error(self):
        rows = [{"content": "一"}, {"content": "二"}]
        for failure in (
            {},
            {"received": 1},
            {"received": False},
            ACK | {"extra": 1},
            RpcError(-32004),
        ):
            with (
                self.subTest(error=failure),
                patch.object(impl, "process", return_value=rows),
            ):
                self.peer.reset_mock()
                self.peer.call.side_effect = [ACK, failure]
                await self.run_task(0)
                self.assertEqual(
                    self.calls(), [("emit", AUTH | {"record": r}) for r in rows]
                )

    async def test_record_limit_does_not_publish_a_prefix(self):
        self.peer.call.return_value = {}
        with patch.object(impl, "process", return_value=[{"n": 1}] * 4097):
            await self.run_task(0)
        self.assertEqual(self.calls(), [("fail", AUTH | {"reason": "invalid-result"})])

    async def test_multiple_records_finish_once_with_only_input_receipt(self):
        self.peer.call.side_effect = [ACK, ACK, RpcError(-32004)]
        with patch.object(impl, "process", return_value=[{"n": 1}, {"n": 2}]):
            await self.run_task(0)
        self.assertEqual([m for m, _ in self.calls()], ["emit", "emit", "complete"])
        self.assertEqual(
            self.calls()[-1][1],
            AUTH | {"size": 0, "sha256": hashlib.sha256(b"").hexdigest()},
        )


class WireTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        doc = tomllib.loads((ROOT / "package.toml").read_text(encoding="utf-8"))
        module = next(m for m in doc["modules"] if m["id"] == "text_count")
        self.assertEqual(module["provides"], {"eupho.processor": ["2.0"]})
        self.assertEqual(
            module["requires"],
            [{"service": "eupho.task_context", "version": "4.0", "optional": False}],
        )
        self.identity = ".".join(
            [doc["package"]["namespace"], doc["package"]["id"], module["id"]]
        )
        self.proc = await asyncio.create_subprocess_exec(
            sys.executable,
            "-IB",
            ROOT / module["command"][1],
            cwd=ROOT,
            env={"TENON_MODULE_CACHE": str(root)},
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            stdin=asyncio.subprocess.PIPE,
        )
        self.addAsyncCleanup(self.cleanup)
        self.view = {
            "service": "eupho.task_context",
            "version": "4.0",
            "revision": 1,
            "bindings": [
                {"id": "wrong", "provider": "other.app.main", "version": "4.0"},
                {"id": "b1", "provider": "eupho.core.main", "version": "4.0"},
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

    async def first_call(self, size, method, **metadata):
        params = start(size)
        params["arguments"]["input"].update(metadata)
        self.send(id=2, method="tenon.invoke", params=params)
        self.assertEqual(
            await self.read(), {"jsonrpc": "2.0", "id": 2, "result": {"accepted": True}}
        )
        frame = await self.read()
        self.assertEqual(frame["method"], "tenon.call")
        params = frame["params"]
        self.assertEqual((params["method"], params["binding"]), (method, "b1"))
        self.assertNotIn("parent_id", params)
        return frame["id"], params["arguments"]

    async def test_describe_is_strict_and_needs_no_ticket(self):
        describe = start(1) | {"method": "describe", "arguments": {}}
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
            self.assertEqual(
                (await self.read())["error"]["data"]["type"], "invalid-request"
            )
        await self.stop()

    async def test_empty_success_has_receipt_and_no_stream(self):
        reply, args = await self.first_call(0, "complete")
        self.assertEqual(
            args, AUTH | {"size": 0, "sha256": hashlib.sha256(b"").hexdigest()}
        )
        self.send(id=reply, result=ACK)
        await self.stop()

    async def test_missing_pipe_never_falls_back(self):
        reply, args = await self.first_call(1, "fail")
        self.assertEqual(args, AUTH | {"reason": "interrupted"})
        self.send(id=reply, result={})
        await self.stop()

    async def test_oversize_rejected_before_read(self):
        reply, args = await self.first_call(131073, "reject")
        self.assertEqual(
            args,
            AUTH | {"reason": "input-too-large", "message": "文本超过 128 KiB 上限。"},
        )
        self.send(id=reply, result=ACK)
        await self.stop()

    async def test_unsupported_metadata_rejected_before_read(self):
        reply, args = await self.first_call(10, "reject", format="other.note.v1")
        self.assertEqual(
            args,
            AUTH | {"reason": "invalid-input", "message": "仅支持无格式的纯文本笔记。"},
        )
        self.send(id=reply, result=ACK)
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
            self.send(id=key, method="tenon.invoke", params=start(1) | change)
            reply = await self.read()
            self.assertEqual(reply["id"], key)
            self.assertEqual(reply["error"]["data"]["type"], "invalid-request")
        await self.stop()

    async def test_old_core_and_stale_snapshot_never_used(self):
        old = {"id": "old", "provider": "eupho.core.main", "version": "3.0"}
        self.send(
            method="tenon.services_changed",
            params=self.view | {"revision": 2, "bindings": [old]},
        )
        self.send(method="tenon.services_changed", params=self.view)
        self.send(id=3, method="tenon.invoke", params=start(1))
        self.assertEqual((await self.read())["error"]["data"]["type"], "unavailable")
        await self.stop()

    async def test_shutdown_with_pending_call(self):
        await self.first_call(0, "complete")
        await self.stop()
