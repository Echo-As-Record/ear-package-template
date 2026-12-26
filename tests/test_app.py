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


def invoke(method, args):
    return {
        "service": "ear.app",
        "version": "2.0",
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
        self.assertEqual(
            (module["version"], doc["package"]["version"]), ("0.2.0", "0.2.0")
        )
        self.assertEqual(module["provides"], {"ear.app": ["2.0"]})
        self.assertNotIn("requires", module)
        self.assertFalse(module.get("allow_additional_requires"))
        self.module = {
            "id": ".".join(
                (doc["package"]["namespace"], doc["package"]["id"], module["id"])
            ),
            "version": module["version"],
        }
        self.out = out
        await self.start()

    async def start(self):
        self.proc = await asyncio.create_subprocess_exec(
            self.out / "main.py",
            cwd=self.data.parent,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        self.addAsyncCleanup(self.cleanup, self.proc)
        self.send(
            id=1,
            method="tenon.initialize",
            params={
                "module": self.module,
                "instance": "app1",
                "protocol": "1.0",
                "config": {},
                "resources": {"data": str(self.data)},
                "dependencies": [],
            },
        )
        self.assertEqual((await self.read())["result"], {})
        self.assertEqual(
            await self.read(),
            {"jsonrpc": "2.0", "id": 1, "method": "tenon.ready", "params": {}},
        )
        self.send(id=1, result={})
        self.next_id = 2
        description = await self.request(invoke("describe", {}))
        self.assertEqual(
            set(description),
            {"pages", "exports", "requested_permissions", "egress_scopes"},
        )
        self.assertEqual(description["requested_permissions"], [])
        self.assertEqual(description["egress_scopes"], [])
        self.assertEqual(
            description["pages"],
            {"default": json.loads((self.out / "page.json").read_bytes())},
        )
        self.calls = description["pages"]["default"]["calls"]
        (export,) = description["exports"]
        self.assertEqual(
            export["slots"], {c["method"]: slot for slot, c in self.calls.items()}
        )
        self.assertEqual(set(export["methods"]), set(export["slots"]))

    def send(self, **msg):
        self.proc.stdin.write(json.dumps({"jsonrpc": "2.0", **msg}).encode() + b"\n")

    async def read(self):
        return json.loads(await asyncio.wait_for(self.proc.stdout.readline(), 3))

    async def cleanup(self, proc):
        if proc.returncode is None:
            proc.kill()
        await asyncio.wait_for(proc.wait(), 3)
        proc.stdin.close()
        self.assertEqual(await proc.stderr.read(), b"")

    async def stop(self):
        self.send(id=self.next_id, method="tenon.shutdown", params={"timeout_ms": 3000})
        self.assertEqual(
            await self.read(), {"jsonrpc": "2.0", "id": self.next_id, "result": {}}
        )
        self.assertEqual(await asyncio.wait_for(self.proc.wait(), 3), 0)
        self.assertEqual(await self.proc.stdout.read(), b"")

    async def request(self, params, error=None):
        key = self.next_id
        self.next_id += 1
        self.send(id=key, method="tenon.invoke", params=params)
        reply = await self.read()
        # 第一个且唯一的输出就是本次应答，不能先向宿主反调任何服务。
        self.assertNotIn("method", reply)
        self.assertEqual(reply["id"], key)
        if error:
            self.assertEqual(
                reply["error"],
                {"code": -32020, "message": "request failed", "data": {"type": error}},
            )
            return None
        return reply["result"]

    def call(self, slot, args, subject="alpha"):
        route = self.calls[slot]
        return invoke(
            "call",
            {
                "subject": subject,
                "input": args,
                **{k: route[k] for k in ("service", "version", "method")},
            },
        )

    async def test_only_current_core_and_exported_route(self):
        valid = self.call("save", create())
        for bad in (
            {"version": "1.0"},
            {"version": "2.1"},
            {"service": "other.app"},
            {"caller": {"module": "lab.other.main", "instance": "one"}},
            {"caller": {"module": "ear.core.main", "instance": None}},
            {"caller": {"module": "ear.core.main", "instance": " "}},
            {"caller": {}},
            {"caller": None},
        ):
            with self.subTest(change=bad):
                await self.request(valid | bad, "permission-denied")
                await self.request(invoke("describe", {}) | bad, "permission-denied")
        for bad in (
            invoke("describe", {"subject": "alpha"}),
            invoke("resolve", {}),
            invoke("call", {"user_context": "old"}),
            invoke("call", []),
            valid | {"method": "put"},
        ):
            await self.request(bad, "invalid-input")
        args = valid["arguments"]
        for key in args:
            await self.request(
                invoke("call", {k: v for k, v in args.items() if k != key}),
                "invalid-input",
            )
        for change in (
            {"user_context": "old"},
            {"settings": {"by_type": True}},
            {"user_id": 42},
            {"service": "ear.app"},
            {"version": "9.0"},
            {"method": "internal"},
            {"method": []},
            {"subject": ""},
            {"subject": " "},
            {"subject": None},
            {"subject": 2},
            {"subject": "a\0b"},
            {"subject": "x" * 129},
            {"input": create() | {"subject": "beta"}},
            {"input": []},
        ):
            with self.subTest(change=change):
                await self.request(invoke("call", args | change), "invalid-input")
        self.assertEqual(
            await self.request(self.call("load", {"date": DAY})),
            {"status": 200, "body": {"sheet": None}},
        )
        await self.stop()

    async def test_no_callback_same_ids_different_subjects_and_clean_restart(self):
        draft = create()
        saved = await self.request(self.call("save", draft))
        self.assertEqual(saved["status"], 200)
        self.assertEqual(saved["body"]["items"], draft["items"])
        self.assertNotIn("subject", saved["body"])
        self.assertEqual(
            (await self.request(self.call("load", {"date": DAY}, "beta")))["body"],
            {"sheet": None},
        )
        private = await self.request(self.call("save", draft | {"items": []}, "beta"))
        self.assertNotEqual(private["body"]["revision"], saved["body"]["revision"])
        await self.request(self.call("save", draft | {"items": []}), "request-conflict")
        await self.stop()
        await self.start()
        self.assertEqual(await self.request(self.call("save", draft)), saved)
        for subject, expected in (("alpha", saved), ("beta", private)):
            loaded = await self.request(self.call("load", {"date": DAY}, subject))
            self.assertEqual(
                loaded, {"status": 200, "body": {"sheet": expected["body"]}}
            )
        await self.stop()
