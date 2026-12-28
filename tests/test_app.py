"""用合成 Host 帧、真实 SDK 子进程和 Linux 管道验证空应用。"""

import array
import hashlib
import io
import json
import os
import select
import socket
import subprocess
import sys
import tomllib
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CALLER = {"module": "eupho.core.main", "instance": "core-1"}
SERVICE = {"caller": CALLER, "service": "eupho.app", "version": "3.0"}
REQUEST = {"entry": "default", "pipe_id": "synthetic"}
DEFAULT = {
    "runtime": "1.0",
    "size": 300,
    "sha256": "f023263ce643a3669c8f9fb2c3c85a433715618ca2690be1cf566617d03701d0",
}


class AppTest(unittest.TestCase):
    def send(self, **frame):
        data = json.dumps({"jsonrpc": "2.0", **frame}).encode() + b"\n"
        self.process.stdin.write(data)

    def receive(self):
        self.assertTrue(select.select([self.process.stdout], [], [], 5)[0], "RPC timeout")
        frame = json.loads(self.process.stdout.readline())
        self.assertEqual(frame.pop("jsonrpc"), "2.0")
        return frame

    def setUp(self):
        self.channel, child = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        self.addCleanup(self.channel.close)
        with child:
            fd = child.fileno()
            self.process = subprocess.Popen(
                [sys.executable, "-IB", "-W", "error", "main.py"],
                cwd=ROOT,
                env={},
                pass_fds=(fd,),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                bufsize=0,
            )
        self.addCleanup(self.cleanup_process)
        (module,) = tomllib.loads((ROOT / "package.toml").read_text())["modules"]
        self.key = 1
        self.send(
            id=1,
            method="tenon.initialize",
            params={
                "module": {"id": "example.blank.main", "version": module["version"]},
                "protocol": "1.0",
                "pipe": {"version": "1.0", "fd": fd},
                "instance": "app-1",
                "config": {},
                "resources": {},
                "dependencies": [],
            },
        )
        self.assertEqual(self.receive(), {"id": 1, "result": {}})
        ready = self.receive()
        self.assertEqual(ready["method"], "tenon.ready")
        self.assertEqual(ready["params"], {})
        self.send(id=ready["id"], result={})

    def cleanup_process(self):
        if self.process.poll() is None:
            self.process.kill()
        self.process.communicate(timeout=5)

    def tearDown(self):
        self.send(id=self.key + 1, method="tenon.shutdown", params={})
        self.assertEqual(self.receive(), {"id": self.key + 1, "result": {}})
        self.assertEqual(self.process.wait(timeout=5), 0)
        self.assertEqual(self.process.stdout.read(), b"")
        self.assertEqual(self.process.stderr.read(), b"")

    def invoke(self, method, args, **overrides):
        self.key += 1
        params = SERVICE | {"method": method, "arguments": args, "timeout_ms": 5000}
        self.send(id=self.key, method="tenon.invoke", params=params | overrides)
        return self.receive()

    def rejected(self, reply, kind):
        self.assertEqual(reply["id"], self.key)
        self.assertEqual(reply["error"]["code"], -32020)
        self.assertEqual(reply["error"]["data"], {"type": kind})

    def deliver(self, *, backpressure=False, **overrides):
        request = self.invoke("get_frontend", REQUEST)
        self.assertEqual(request["method"], "tenon.pipe.accept")
        self.assertEqual(request["params"], {"pipe_id": REQUEST["pipe_id"]})
        reader, writer = os.pipe2(os.O_NONBLOCK | os.O_CLOEXEC)
        self.addCleanup(os.close, reader)
        with os.fdopen(writer, "wb"):
            if backpressure:
                # 写端已满，若应用等到写完再回执，下面的 receive 就会超时。
                filler = b"x" * os.fpathconf(writer, "PC_PIPE_BUF")
                filled = 0
                while True:
                    try:
                        filled += os.write(writer, filler)
                    except BlockingIOError:
                        break
            self.channel.sendmsg(
                [request["id"].to_bytes(8, "big")],
                [(socket.SOL_SOCKET, socket.SCM_RIGHTS, array.array("i", [writer]))],
            )
            if not backpressure:
                with self.assertRaises(BlockingIOError):
                    os.read(reader, 1)  # 单独收到描述符还不能交付。
        metadata = SERVICE | request["params"] | {"direction": "receive"}
        self.send(id=request["id"], result=metadata | overrides)
        reply = self.receive()
        if backpressure:
            self.assertEqual(os.read(reader, filled), b"x" * filled)
        chunks = []
        while True:
            self.assertTrue(select.select([reader], [], [], 5)[0], "missing data or EOF")
            chunk = os.read(reader, 4096)
            if not chunk:
                return reply, b"".join(chunks)
            chunks.append(chunk)

    def test_archive_and_stable_description(self):
        description = {"frontend": {"default": DEFAULT}, "exports": {}}
        self.assertEqual(self.invoke("describe", {})["result"], description)
        reply, data = self.deliver()
        self.assertEqual(reply, {"id": self.key, "result": {"accepted": True}})
        self.assertEqual(len(data), DEFAULT["size"])
        self.assertEqual(hashlib.sha256(data).hexdigest(), DEFAULT["sha256"])
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            self.assertEqual(archive.namelist(), ["boot.js", "index.html"])
            self.assertEqual(archive.read("boot.js"), b"window.eupho.ready();\n")
            self.assertEqual(
                archive.read("index.html"),
                b'<!doctype html><meta charset="utf-8"><script src="./boot.js"></script>',
            )
        self.assertEqual(self.invoke("describe", {})["result"], description)

    def test_accept_before_waiting_for_room(self):
        reply, data = self.deliver(backpressure=True)
        self.assertEqual(reply, {"id": self.key, "result": {"accepted": True}})
        self.assertEqual(hashlib.sha256(data).hexdigest(), DEFAULT["sha256"])

    def test_no_business_or_implicit_methods(self):
        for name in ("probe", "hello", "index", "load", "get_frontend"):
            args = {"subject": "synthetic", "method": name, "input": {}}
            self.rejected(self.invoke("call", args), "method-not-exported")
        self.rejected(self.invoke("describe", REQUEST), "invalid-request")
        self.rejected(self.invoke("unknown", {}), "invalid-request")

    def test_identity_and_request_validation_before_accept(self):
        for change in (
            {"caller": CALLER | {"module": "other.main.app"}},
            {"caller": CALLER | {"instance": " "}},
            {"service": "other.app"},
            {"version": "2.0"},
        ):
            for method in ("get_frontend", "describe", "call"):
                self.rejected(self.invoke(method, REQUEST, **change), "permission-denied")
        for args in (
            {}, REQUEST | {"entry": "phone"}, REQUEST | {"pipe_id": 1},
            REQUEST | {"pipe_id": ""}, REQUEST | {"caller": CALLER},
        ):
            self.rejected(self.invoke("get_frontend", args), "invalid-request")

    def test_mismatched_pipe_is_closed_without_writing(self):
        for change in (
            {"caller": CALLER | {"instance": "core-2"}},
            {"direction": "send"},
            {"pipe_id": "other"},
            {"service": "other.app"},
            {"version": "2.0"},
        ):
            reply, data = self.deliver(**change)
            self.rejected(reply, "invalid-pipe")
            self.assertEqual(data, b"")
