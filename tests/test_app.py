"""应用的离线契约、私有存储与独立成品进程。不需要安装 SDK、Tenon 或 Core。"""

import asyncio
import importlib.util
import json
import sqlite3
import subprocess
import sys
import tempfile
import tomllib
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
PACK = [sys.executable, "-ISB", ROOT / "tools/pack.py", "--app"]
spec = importlib.util.spec_from_file_location("example_app", ROOT / "app/main.py")
app = importlib.util.module_from_spec(spec)
spec.loader.exec_module(app)
DAY = "2026-12-25"


def uid(n):
    return f"019b0000-0000-7000-8000-{n:012d}"


def create():
    return {
        "date": DAY,
        "id": uid(1),
        "base_revision": None,
        "items": [
            {"id": uid(2), "text": "纸笔"},
            {"id": uid(3), "text": "地图\n留在包里"},
        ],
        "request_id": uid(4),
    }


class Sheets(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.db = self.enterContext(closing(app.open_store(self.root / "app.sqlite3")))

    def call(self, slot, args, subject="alpha"):
        return app.execute(self.db, subject, slot, args)

    def test_order_is_preserved_and_requests_do_not_cross_subjects(self):
        first = create()
        saved = self.call("save", first)
        update = first | {
            "items": first["items"][::-1],
            "base_revision": saved["revision"],
            "request_id": uid(5),
        }
        second = self.call("save", update)
        self.assertEqual(second["items"], update["items"])
        with self.assertRaisesRegex(app.Problem, "revision-conflict"):
            self.call("save", update | {"request_id": uid(6)})
        with self.assertRaisesRegex(app.Problem, "request-conflict"):
            self.call("save", update | {"request_id": uid(4)})
        self.assertEqual(self.call("load", {"date": DAY}, "beta"), {"sheet": None})
        self.call("save", first | {"items": []}, "beta")
        self.assertEqual(self.call("load", {"date": DAY}, "beta")["sheet"]["items"], [])
        self.assertEqual(self.call("load", {"date": DAY})["sheet"], second)

    def test_delete_and_replay_survive_reopen_without_resurrection(self):
        first = create()
        saved = self.call("save", first)
        delete = {
            "date": DAY,
            "id": uid(1),
            "base_revision": saved["revision"],
            "request_id": uid(10),
        }
        with self.assertRaisesRegex(app.Problem, "revision-conflict"):
            self.call("delete", delete | {"base_revision": "stale"})
        self.assertEqual(self.call("delete", delete), {"deleted": True})
        self.db.close()
        self.db = self.enterContext(closing(app.open_store(self.root / "app.sqlite3")))
        self.assertEqual(self.call("save", first), saved)
        self.assertEqual(self.call("delete", delete), {"deleted": True})
        self.assertIsNone(self.call("load", {"date": DAY})["sheet"])
        self.assertEqual(
            self.call("index", {"start_date": DAY, "end_date": "2026-12-26"}),
            {"days": []},
        )
        receipts = self.db.execute("SELECT result FROM receipts").fetchall()
        self.assertNotIn("纸笔", str(receipts))

    def test_receipt_and_document_rollback_together(self):
        self.db.execute(
            "CREATE TRIGGER stop BEFORE INSERT ON receipts BEGIN SELECT RAISE(ABORT, 'stop'); END"
        )
        with self.assertRaises(sqlite3.IntegrityError):
            self.call("save", create())
        self.assertEqual(self.call("load", {"date": DAY}), {"sheet": None})
        self.assertEqual(
            self.db.execute("SELECT count(*) FROM receipts").fetchone(), (0,)
        )

    def test_no_silent_coercion_or_unknown_fields(self):
        row = create()["items"][0]
        for change in (
            {"date": "2026-02-29"},
            {"date": "20261225"},
            {"id": uid(2)},
            {"request_id": "bad"},
            {"subject": "beta"},
            {"items": [row, row]},
            {"items": [row | {"extra": 1}]},
            {"items": [row | {"text": "\t"}]},
            {"items": [row | {"text": "x" * 513}]},
            {"items": [row | {"text": "\0"}]},
            {"items": [row | {"text": False}]},
        ):
            with (
                self.subTest(change=change),
                self.assertRaisesRegex(app.Problem, "invalid-input"),
            ):
                self.call("save", create() | change)
        self.assertEqual(self.call("load", {"date": DAY}), {"sheet": None})

    def test_same_document_cannot_migrate_to_another_day(self):
        self.call("save", create())
        with self.assertRaisesRegex(app.Problem, "revision-conflict"):
            self.call("save", create() | {"date": "2026-12-26", "request_id": uid(5)})

    def test_timeout_sweeps_abandoned_callbacks(self):
        peer = app.App(self.db)
        peer.binding = "live"
        peer.ready = True
        peer.pending = {n: (n + 100, 0.0) for n in range(2, 34)}
        peer.outgoing = 33
        with patch.object(app, "send") as send:
            peer.invoke(150, invoke("call", {"user_context": "synthetic"}))
        self.assertEqual(list(peer.pending), [34])
        self.assertEqual(send.call_args.kwargs["params"]["parent_id"], 150)


def invoke(method, args):
    return {
        "service": "ear.app",
        "version": "1.0",
        "method": method,
        "arguments": args,
        "caller": {"module": "ear.core.main", "instance": "one"},
        "timeout_ms": 6000,
    }


class AppWire(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        out = root / "out"
        self.data = root / "private"
        self.data.mkdir()
        await asyncio.to_thread(
            subprocess.run, [*PACK, out], check=True, capture_output=True
        )
        self.assertNotEqual(
            (
                await asyncio.to_thread(
                    subprocess.run, [*PACK, out], check=False, capture_output=True
                )
            ).returncode,
            0,
        )
        self.assertEqual(
            {f.name for f in out.iterdir()},
            {"package.toml", "main.py", "page.json", "daylist.py"},
        )
        doc = tomllib.loads((out / "package.toml").read_text())
        (module,) = doc["modules"]
        name = ".".join(
            (doc["package"]["namespace"], doc["package"]["id"], module["id"])
        )
        self.proc = await asyncio.create_subprocess_exec(
            out / "main.py",
            cwd=root,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        self.addAsyncCleanup(self.cleanup)
        self.view = {
            "service": "ear.context",
            "revision": 1,
            "version": "2.0",
            "bindings": [{"id": "ctx", "provider": "ear.core.main", "version": "2.0"}],
        }
        self.send(
            id=1,
            method="tenon.initialize",
            params={
                "module": {"id": name, "version": module["version"]},
                "instance": "app1",
                "protocol": "1.0",
                "config": {},
                "resources": {"data": str(self.data)},
                "dependencies": [self.view],
            },
        )
        self.assertEqual((await self.read())["result"], {})
        self.assertEqual((await self.read())["method"], "tenon.ready")
        self.send(id=1, result={})
        self.send(id=2, method="tenon.invoke", params=invoke("describe", {}))
        description = (await self.read())["result"]
        self.assertEqual(description["requested_permissions"], [])
        self.assertEqual(
            description["pages"]["default"],
            json.loads((out / "page.json").read_bytes()),
        )
        self.calls = description["pages"]["default"]["calls"]

    def send(self, **msg):
        self.proc.stdin.write(json.dumps({"jsonrpc": "2.0", **msg}).encode() + b"\n")

    async def read(self):
        return json.loads(await asyncio.wait_for(self.proc.stdout.readline(), 3))

    async def cleanup(self):
        if self.proc.returncode is None:
            self.proc.kill()
        await asyncio.wait_for(self.proc.wait(), 3)
        self.assertEqual(await self.proc.stderr.read(), b"")

    async def resolve(self, key):
        args = {"user_context": "opaque"}
        self.send(id=key, method="tenon.invoke", params=invoke("call", args))
        frame = await self.read()
        self.assertEqual(frame["method"], "tenon.call")
        self.assertEqual(
            frame["params"],
            {
                "arguments": args,
                "binding": "ctx",
                "parent_id": key,
                "method": "resolve",
                "timeout_ms": 5000,
            },
        )
        return frame["id"]

    def answer(self, child, slot, args):
        route = self.calls[slot]
        self.send(
            id=child,
            result={
                "subject": uid(90),
                "input": args,
                **{k: route[k] for k in ("service", "version", "method")},
            },
        )

    async def test_gate_and_late_replies(self):
        self.send(
            id=3,
            method="tenon.invoke",
            params=invoke("call", {"user_context": "fake"})
            | {"caller": {"module": "lab.fake.main", "instance": "one"}},
        )
        self.assertEqual(
            (await self.read())["error"]["data"]["type"], "permission-denied"
        )
        self.send(
            id=4,
            method="tenon.invoke",
            params=invoke("call", {"user_context": "fake", "subject": uid(90)}),
        )
        self.assertEqual((await self.read())["error"]["data"]["type"], "invalid-input")
        child = await self.resolve(5)
        self.send(method="tenon.cancel", params={"id": 5})
        self.assertEqual((await self.read())["params"], {"id": child})
        self.answer(child, "save", create())
        child = await self.resolve(6)
        self.send(
            method="tenon.services_changed",
            params=self.view | {"revision": 2, "bindings": []},
        )
        self.assertEqual((await self.read())["params"], {"id": child})
        self.assertEqual((await self.read())["error"]["data"]["type"], "interrupted")
        self.send(method="tenon.services_changed", params=self.view | {"revision": 3})
        self.answer(child, "save", create())
        self.answer(await self.resolve(7), "load", {"date": DAY})
        self.assertEqual(
            (await self.read())["result"], {"status": 200, "body": {"sheet": None}}
        )
        self.send(id=8, method="tenon.shutdown", params={"timeout_ms": 3000})
        self.assertEqual((await self.read())["result"], {})
        self.assertEqual(await asyncio.wait_for(self.proc.wait(), 3), 0)
