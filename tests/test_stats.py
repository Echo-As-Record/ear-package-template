"""模拟宿主和合成记录，启动真实统计成品及三个组合入口。"""

import asyncio
import json
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DAY = "2026-12-20"
ROW = {
    "started_at": DAY + "T23:50:00.000000Z",
    "ended_at": "2026-12-21T00:20:00.000000Z",
    "type": "base",
    "content": "合成私有正文",
}
CORE = "ear.core.main"


def invoke(method, args):
    return {
        "service": "ear.app",
        "version": "2.0",
        "caller": {"module": CORE, "instance": "core"},
        "method": method,
        "arguments": args,
        "timeout_ms": 5000,
    }


def call(handle="a", *, by_type=False, method="read", args=None):
    return invoke(
        "call",
        {
            "subject": "subject-" + handle,
            "user_context": handle,
            "input": {"date": DAY} if args is None else args,
            "service": "example.record_count",
            "version": "1.0",
            "method": method,
            "settings": {"by_type": by_type},
        },
    )


def view(service, revision=1, binding="core-binding"):
    return {
        "service": service,
        "version": "3.0",
        "revision": revision,
        "bindings": [
            {"provider": "other.fake.main", "version": "3.0", "id": "wrong"},
            {"provider": CORE, "version": "2.0", "id": "old"},
            {"provider": CORE, "version": "3.0", "id": binding},
        ],
    }


class Wire(unittest.IsolatedAsyncioTestCase):
    async def pack(self, mode):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.out = root / "out"
        await asyncio.to_thread(
            subprocess.run,
            [sys.executable, "-ISB", ROOT / "tools/pack.py", mode, self.out],
            capture_output=True,
            check=True,
            timeout=5,
        )
        return tomllib.loads((self.out / "package.toml").read_text())

    async def start(self, identity, module):
        self.data = self.out.parent / module["id"]
        self.data.mkdir()
        self.proc = await asyncio.create_subprocess_exec(
            self.out / module["command"][0],
            cwd=self.data,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        self.addAsyncCleanup(self.cleanup, self.proc)
        self.send(
            id=1,
            method="tenon.initialize",
            params={
                "protocol": "1.0",
                "config": {},
                "module": {"id": identity, "version": module["version"]},
                "instance": "demo",
                "resources": {"data": str(self.data)},
                "dependencies": [
                    view(r["service"]) for r in module.get("requires", [])
                ],
            },
        )
        self.assertEqual((await self.read())["result"], {})
        self.assertEqual((await self.read())["method"], "tenon.ready")
        self.send(id=1, result={})
        self.send(
            id=2,
            method="tenon.invoke",
            params=invoke("describe", {}) | {"service": next(iter(module["provides"]))},
        )
        return (await self.read())["result"]

    async def cleanup(self, proc):
        if proc.returncode is None:
            proc.kill()
        await asyncio.wait_for(proc.wait(), 3)
        proc.stdin.close()
        self.assertEqual(await proc.stderr.read(), b"")

    def send(self, **fields):
        self.proc.stdin.write(json.dumps({"jsonrpc": "2.0", **fields}).encode() + b"\n")

    async def read(self):
        line = await asyncio.wait_for(self.proc.stdout.readline(), 3)
        self.assertNotIn("合成私有正文", line.decode())
        return json.loads(line)

    async def stop(self):
        self.send(id=100, method="tenon.shutdown", params={})
        self.assertEqual(await self.read(), {"jsonrpc": "2.0", "id": 100, "result": {}})
        self.assertEqual(await asyncio.wait_for(self.proc.wait(), 3), 0)


class BundleTest(Wire):
    async def test_all_three_entrypoints_reuse_sources_but_not_module_ids(self):
        doc = await self.pack("--bundle")
        self.assertEqual(
            (doc["package"]["namespace"], doc["package"]["id"]), ("example", "samples")
        )
        roots = {
            "text_count": ROOT,
            "daylist": ROOT / "app",
            "record_count": ROOT / "stats",
        }
        self.assertEqual({m["id"] for m in doc["modules"]}, set(roots))
        self.assertEqual({p.name for p in self.out.iterdir()}, {*roots, "package.toml"})
        for module in doc["modules"]:
            key = module["id"]
            root = roots[key]
            (original,) = tomllib.loads((root / "package.toml").read_text())["modules"]
            self.assertEqual(
                module, original | {"id": key, "command": [f"./{key}/main.py"]}
            )
            for file in (self.out / key).iterdir():
                self.assertEqual(file.read_bytes(), (root / file.name).read_bytes())
            desc = await self.start("example.samples." + key, module)
            self.assertEqual("settings" in desc, key == "record_count")
            self.assertEqual("inputs" in desc, key == "text_count")
            await self.stop()


class StatsTest(Wire):
    async def asyncSetUp(self):
        doc = await self.pack("--stats")
        (module,) = doc["modules"]
        self.assertEqual(
            module["requires"],
            [{"service": "ear.context", "version": "3.0", "optional": False}],
        )
        self.assertEqual(module["provides"], {"ear.app": ["2.0"]})
        desc = await self.start("example.record_count.main", module)
        self.assertEqual(desc["requested_permissions"], ["records.read"])
        self.assertEqual(desc["egress_scopes"], [])
        page = desc["pages"]["default"]
        self.assertEqual(page["requires"], ["dated_list", "readonly_list"])
        self.assertEqual(set(page["calls"]), {"index", "load"})
        self.assertEqual(page["actions"], [])
        (export,) = desc["exports"]
        self.assertEqual(export["slots"], {"days": "index", "read": "load"})
        self.assertEqual(
            export["needs"],
            {m: {"permissions": ["records.read"]} for m in ("days", "read")},
        )
        self.assertIs(desc["settings"]["properties"]["by_type"]["default"], False)
        self.assertIs(desc["settings"]["additionalProperties"], False)

    async def page(self, parent, handle, cursor=None):
        frame = await self.read()
        self.assertEqual(frame["method"], "tenon.call")
        params = frame["params"]
        self.assertEqual(
            (params["parent_id"], params["method"], params["binding"]),
            (parent, "read_records", "core-binding"),
        )
        args = params["arguments"]
        self.assertEqual(set(args), {"user_context", "filter"})
        self.assertEqual(args["user_context"], handle)
        query = args["filter"]
        self.assertEqual(query.get("cursor"), cursor)
        self.assertEqual((query["time_match"], query["limit"]), ("starts_in", 20))
        return frame["id"], query

    async def test_interleaved_settings_and_pagination_are_per_call(self):
        self.send(id=3, method="tenon.invoke", params=call("a", by_type=True))
        left, query = await self.page(3, "a")
        self.assertEqual(
            (query["start"], query["end"]), (DAY + "T00:00:00Z", "2026-12-21T00:00:00Z")
        )
        self.send(id=4, method="tenon.invoke", params=call("b"))
        right, _ = await self.page(4, "b")
        self.send(id=left, result={"items": [ROW] * 20, "next_cursor": "cursor-1"})
        last, query2 = await self.page(3, "a", "cursor-1")
        self.assertEqual(query2, query | {"cursor": "cursor-1"})
        self.send(id=right, result={"items": [ROW], "next_cursor": None})
        reply = await self.read()
        self.assertEqual(reply["id"], 4)
        self.assertEqual(
            reply["result"],
            {
                "status": 200,
                "body": {
                    "sheet": {
                        "date": DAY,
                        "items": [{"id": "total", "text": "记录总数：1"}],
                    }
                },
            },
        )
        self.send(
            id=last, result={"items": [ROW | {"type": "speech"}], "next_cursor": None}
        )
        reply = await self.read()
        self.assertEqual(reply["id"], 3)
        self.assertEqual(
            reply["result"]["body"]["sheet"]["items"],
            [
                {"id": "total", "text": "记录总数：21"},
                {"id": "type-base", "text": "base：20"},
                {"id": "type-speech", "text": "speech：1"},
            ],
        )
        await self.stop()
        self.assertEqual(list(self.data.iterdir()), [])

    async def test_index_uses_start_day_and_empty_is_valid(self):
        self.send(
            id=3,
            method="tenon.invoke",
            params=call(
                method="days", args={"start_date": DAY, "end_date": "2026-12-23"}
            ),
        )
        child, _ = await self.page(3, "a")
        self.send(
            id=child,
            result={
                "items": [ROW | {"started_at": "2026-12-22T11:00:00Z"}, ROW, ROW],
                "next_cursor": None,
            },
        )
        self.assertEqual(
            (await self.read())["result"]["body"], {"days": [DAY, "2026-12-22"]}
        )
        self.send(id=4, method="tenon.invoke", params=call())
        child, _ = await self.page(4, "a")
        self.send(id=child, result={"items": [], "next_cursor": None})
        self.assertEqual(
            (await self.read())["result"]["body"]["sheet"]["items"],
            [{"id": "total", "text": "记录总数：0"}],
        )
        await self.stop()

    async def test_denial_and_bad_last_page_never_publish_partial_counts(self):
        for parent, (fields, kind) in enumerate(
            (
                (
                    {
                        "error": {
                            "code": -32020,
                            "message": "no",
                            "data": {"type": "permission-denied"},
                        }
                    },
                    "permission-denied",
                ),
                (
                    {"result": {"items": [ROW], "next_cursor": "repeat"}},
                    "invalid-result",
                ),
                ({"result": {"items": [ROW]}}, "invalid-result"),
                (
                    {
                        "result": {
                            "items": [ROW | {"started_at": "2026-12-21T00:00:00Z"}],
                            "next_cursor": None,
                        }
                    },
                    "invalid-result",
                ),
            ),
            3,
        ):
            self.send(id=parent, method="tenon.invoke", params=call())
            child, _ = await self.page(parent, "a")
            self.send(id=child, result={"items": [ROW], "next_cursor": "repeat"})
            child, _ = await self.page(parent, "a", "repeat")
            self.send(id=child, **fields)
            response = await self.read()
            self.assertNotIn("result", response)
            self.assertEqual(response["error"]["data"]["type"], kind)
        await self.stop()

    async def test_forged_or_malformed_calls_never_reach_core(self):
        base = call()
        for n, change in enumerate(
            (
                {"caller": {"module": "other.core.main", "instance": "a"}},
                {"version": "1.0"},
                {
                    "arguments": {
                        k: v
                        for k, v in base["arguments"].items()
                        if k != "user_context"
                    }
                },
                {
                    "arguments": {
                        k: v for k, v in base["arguments"].items() if k != "settings"
                    }
                },
                *(
                    {"arguments": base["arguments"] | patch}
                    for patch in (
                        {"settings": {"by_type": 1}},
                        {"settings": {"by_type": True, "unknown": 1}},
                        {"user_context": ""},
                        {"input": {"date": DAY, "user_id": 12}},
                        {"input": {"date": "2026-02-29"}},
                        {"method": "put"},
                        {"service": "other.name"},
                    )
                ),
            ),
            3,
        ):
            self.send(id=n, method="tenon.invoke", params=base | change)
            reply = await self.read()
            self.assertEqual(reply["id"], n)
            self.assertIn("error", reply)
        await self.stop()

    async def test_callback_deadline_discards_unfinished_query(self):
        self.send(id=3, method="tenon.invoke", params=call() | {"timeout_ms": 250})
        child, _ = await self.page(3, "a")
        cancel = await self.read()
        self.assertEqual(
            (cancel["method"], cancel["params"]), ("tenon.cancel", {"id": child})
        )
        self.assertEqual((await self.read())["error"]["data"]["type"], "interrupted")
        self.send(id=child, result={"items": [ROW], "next_cursor": None})
        await self.stop()

    async def test_cancel_rebind_and_late_replies(self):
        self.send(id=3, method="tenon.invoke", params=call())
        child, _ = await self.page(3, "a")
        self.send(method="tenon.cancel", params={"id": 3})
        self.assertEqual((await self.read())["params"], {"id": child})
        self.send(id=child, result={"items": [ROW], "next_cursor": None})
        self.send(id=4, method="tenon.invoke", params=call())
        child, _ = await self.page(4, "a")
        self.send(method="tenon.services_changed", params=view("ear.context", 2, "new"))
        self.assertEqual((await self.read())["params"], {"id": child})
        self.assertEqual((await self.read())["error"]["data"]["type"], "interrupted")
        self.send(id=child, result={"items": [ROW], "next_cursor": None})
        await self.stop()
