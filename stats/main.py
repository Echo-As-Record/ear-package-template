#!/usr/bin/env -S python3 -ISB
"""无 SDK 的只读统计应用。每个业务请求至多有一页在途；换绑或撤权不补交结果。"""

import asyncio
import json
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from counts import SETTINGS, Counts, Problem

CORE = "ear.core.main"
LIMIT = 1024 * 1024


def unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate field")
    return obj


def invalid_number(_):
    raise ValueError("non-finite number")


def describe():
    page = json.loads((ROOT / "page.json").read_bytes(), object_pairs_hook=unique)
    calls = page["calls"]
    ((service, version),) = {
        (route["service"], route["version"]) for route in calls.values()
    }
    slots = {route["method"]: slot for slot, route in calls.items()}
    if set(calls) != {"index", "load"} or len(slots) != 2:
        raise ValueError("expected read-only page")
    export = {
        "service": service,
        "version": version,
        "methods": list(slots),
        "slots": slots,
        "needs": {method: {"permissions": ["records.read"]} for method in slots},
    }
    return {
        "pages": {"default": page},
        "exports": [export],
        "requested_permissions": ["records.read"],
        "egress_scopes": [],
        "settings": SETTINGS,
    }


def send(**fields):
    line = (
        json.dumps(
            {"jsonrpc": "2.0", **fields}, ensure_ascii=False, allow_nan=False
        ).encode()
        + b"\n"
    )
    if len(line) > LIMIT:
        raise ValueError("oversized frame")
    sys.stdout.buffer.write(line)
    sys.stdout.buffer.flush()


def reject(key, kind):
    send(
        id=key,
        error={"code": -32020, "message": "request failed", "data": {"type": kind}},
    )


async def read(reader):
    line = await reader.readline()
    if len(line) > LIMIT or not line.endswith(b"\n") or b"\r" in line:
        raise ValueError("invalid frame")
    msg = json.loads(
        line.decode(), object_pairs_hook=unique, parse_constant=invalid_number
    )
    if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0":
        raise ValueError("invalid envelope")
    if "id" in msg and (type(msg["id"]) is not int or not 1 <= msg["id"] < 2**53):
        raise ValueError("invalid id")
    if "method" in msg:
        if (
            not isinstance(msg["method"], str)
            or not isinstance(msg.get("params"), dict)
            or {"result", "error"} & msg.keys()
        ):
            raise ValueError("invalid request")
    elif "id" not in msg or ("result" in msg) == ("error" in msg):
        raise ValueError("invalid reply")
    return msg


@dataclass
class Query:
    parent: int
    handle: str
    counts: Counts
    deadline: float


class App:
    def __init__(self):
        self.description = describe()
        self.ready = False
        self.binding = None
        self.revision = -1
        self.outgoing = 1
        self.pending = {}

    def cancel(self, child, *, reply=True):
        query = self.pending.pop(child)
        send(method="tenon.cancel", params={"id": child})
        if reply:
            reject(query.parent, "interrupted")

    def refresh(self, view):
        if view["service"] != "ear.context" or view["revision"] <= self.revision:
            return
        self.revision = view["revision"]
        choices = [
            b["id"]
            for b in view["bindings"]
            if b["provider"] == CORE and b["version"].startswith("3.")
        ]
        binding = choices[0] if len(choices) == 1 else None
        if binding != self.binding:
            for child in list(self.pending):
                self.cancel(child)
            self.binding = binding

    def fetch(self, query):
        remaining = int((query.deadline - asyncio.get_running_loop().time()) * 1000)
        if remaining <= 0 or not self.binding:
            raise Problem("interrupted")
        self.outgoing += 1
        self.pending[self.outgoing] = query
        send(
            id=self.outgoing,
            method="tenon.call",
            params={
                "binding": self.binding,
                "method": "read_records",
                "parent_id": query.parent,
                "arguments": {
                    "user_context": query.handle,
                    "filter": query.counts.query,
                },
                "timeout_ms": min(remaining, 5000),
            },
        )

    def invoke(self, key, params):
        caller, args = params.get("caller"), params.get("arguments")
        if (
            not self.ready
            or not self.binding
            or params.get("service") != "ear.app"
            or params.get("version") != "2.0"
            or not isinstance(caller, dict)
            or caller.get("module") != CORE
            or not isinstance(caller.get("instance"), str)
            or not caller["instance"].strip()
        ):
            raise Problem("permission-denied")
        if params.get("method") == "describe" and args == {}:
            return send(id=key, result=self.description)
        (export,) = self.description["exports"]
        if (
            params.get("method") != "call"
            or not isinstance(args, dict)
            or set(args)
            != {
                "subject",
                "input",
                "service",
                "version",
                "method",
                "settings",
                "user_context",
            }
            or args["service"] != export["service"]
            or args["version"] != export["version"]
            or not isinstance(args["method"], str)
            or args["method"] not in export["slots"]
            or not isinstance(args["subject"], str)
            or not args["subject"].strip()
            or not isinstance(args["user_context"], str)
            or not args["user_context"].strip()
        ):
            raise Problem("permission-denied")
        if (
            type(params.get("timeout_ms")) is not int
            or not 0 < params["timeout_ms"] < 2**53
        ):
            raise Problem("invalid-input")
        if len(self.pending) >= 8:
            raise Problem("overloaded")
        counts = Counts(
            export["slots"][args["method"]], args["input"], args["settings"]
        )
        deadline = asyncio.get_running_loop().time() + min(
            9, params["timeout_ms"] / 1000
        )
        self.fetch(Query(key, args["user_context"], counts, deadline))

    def reply(self, msg):
        if msg["id"] == 1 and not self.ready:
            if msg.get("result") != {}:
                raise ValueError("not ready")
            self.ready = True
            return
        query = self.pending.pop(msg["id"], None)
        if not query:
            return
        if asyncio.get_running_loop().time() >= query.deadline:
            return reject(query.parent, "interrupted")
        if "error" in msg:
            error = msg["error"]
            data = error.get("data") if isinstance(error, dict) else None
            kind = data.get("type") if isinstance(data, dict) else None
            return reject(
                query.parent,
                "permission-denied" if kind == "permission-denied" else "interrupted",
            )
        try:
            body = query.counts.consume(msg["result"])
            if body is None:
                self.fetch(query)
            else:
                send(id=query.parent, result={"status": 200, "body": body})
        except Problem as exc:
            reject(query.parent, str(exc))

    async def run(self, reader):
        root = ROOT if (ROOT / "package.toml").is_file() else ROOT.parent
        manifest = tomllib.loads((root / "package.toml").read_text(encoding="utf-8"))
        package = manifest["package"]
        entry = "./" + Path(__file__).resolve().relative_to(root).as_posix()
        (module,) = (m for m in manifest["modules"] if m["command"] == [entry])
        name = f"{package['namespace']}.{package['id']}.{module['id']}"
        init = await read(reader)
        params, incoming = init["params"], init["id"]
        if (
            init["method"] != "tenon.initialize"
            or params["protocol"] != "1.0"
            or params["module"] != {"id": name, "version": module["version"]}
            or params["config"] != {}
        ):
            raise ValueError("wrong initialization")
        (view,) = params["dependencies"]
        self.refresh(view)
        if not self.binding:
            raise ValueError("missing Core")
        send(id=incoming, result={})
        send(id=1, method="tenon.ready", params={})
        while True:
            now = asyncio.get_running_loop().time()
            for child in list(self.pending):
                if self.pending[child].deadline <= now:
                    self.cancel(child)
            deadline = min((q.deadline for q in self.pending.values()), default=None)
            try:
                async with asyncio.timeout_at(deadline):
                    msg = await read(reader)
            except TimeoutError:
                continue
            key, method = msg.get("id"), msg.get("method")
            if method is None:
                self.reply(msg)
            elif key is None:
                if method == "tenon.services_changed":
                    self.refresh(msg["params"])
                elif method == "tenon.cancel":
                    for child in list(self.pending):
                        if self.pending[child].parent == msg["params"]["id"]:
                            self.cancel(child, reply=False)
            elif key <= incoming:
                raise ValueError("reused request id")
            else:
                incoming = key
                if method == "tenon.shutdown":
                    for child in list(self.pending):
                        self.cancel(child, reply=False)
                    send(id=key, result={})
                    return
                if method == "tenon.invoke":
                    try:
                        self.invoke(key, msg["params"])
                    except Problem as exc:
                        reject(key, str(exc))
                else:
                    send(id=key, error={"code": -32601, "message": "unknown method"})
            del msg  # 不将上一页原文留到下一次等待。


async def main():
    reader = asyncio.StreamReader(limit=LIMIT)
    transport, _ = await asyncio.get_running_loop().connect_read_pipe(
        lambda: asyncio.StreamReaderProtocol(reader), sys.stdin.buffer
    )
    try:
        await App().run(reader)
    finally:
        transport.close()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (OSError, ValueError, TypeError, LookupError, RecursionError):
        sys.exit("统计应用启动或通信失败，请检查契约和服务许可。")
