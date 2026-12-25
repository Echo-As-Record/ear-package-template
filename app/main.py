#!/usr/bin/env -S python3 -ISB
"""标准库 App 入口。仅处理短调用；应用业务见 daylist.py。"""

import json
import os
import sqlite3
import sys
import time
import tomllib
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))  # -I 不搜索工作目录，只加入经过审批的包目录。
from daylist import Problem, encode, execute, open_store

CORE = "ear.core.main"
LIMIT = 1024 * 1024


def unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate field")
    return obj


def invalid_number(_):
    raise ValueError("invalid number")


def decode(data):
    return json.loads(
        data.decode("utf-8"), object_pairs_hook=unique, parse_constant=invalid_number
    )


def describe():
    # 页面、导出表和路由共用一份映射。逻辑方法名可以改，标准服务名不能改。
    page = decode((ROOT / "page.json").read_bytes())
    calls = page["calls"]
    if set(calls) != {"index", "load", "save", "delete"}:
        raise ValueError("unexpected slots")
    ((service, version),) = {(c["service"], c["version"]) for c in calls.values()}
    slots = {call["method"]: slot for slot, call in calls.items()}
    if len(slots) != len(calls):
        raise ValueError("ambiguous method")
    export = {
        "service": service,
        "version": version,
        "methods": list(slots),
        "slots": slots,
    }
    return {
        "pages": {"default": page},
        "exports": [export],
        "requested_permissions": [],
        "egress_scopes": [],
    }


def read():
    data = sys.stdin.buffer.readline(LIMIT + 1)
    if len(data) > LIMIT or not data.endswith(b"\n") or b"\r" in data:
        raise ValueError("invalid frame")
    msg = decode(data)
    if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0":
        raise ValueError("invalid version")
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


def send(**fields):
    line = encode({"jsonrpc": "2.0", **fields}).encode() + b"\n"
    if len(line) > LIMIT:
        raise ValueError("oversized frame")
    sys.stdout.buffer.write(line)
    sys.stdout.buffer.flush()


def reject(key, kind):
    send(
        id=key,
        error={"code": -32020, "message": "request failed", "data": {"type": kind}},
    )


class App:
    def __init__(self, db):
        self.db = db
        self.description = describe()
        self.revision = -1
        self.binding = None
        self.outgoing = 1  # 1 留给 tenon.ready；宿主请求与模块请求独立编号。
        self.ready = False
        self.pending = {}

    def refresh(self, view):
        if view["service"] != "ear.context" or view["revision"] <= self.revision:
            return
        self.revision = view["revision"]
        bindings = [
            b["id"]
            for b in view["bindings"]
            if b["provider"] == CORE and b["version"].startswith("2.")
        ]
        binding = bindings[0] if len(bindings) == 1 else None
        if binding != self.binding:
            # 即使稍后恢复原绑定，旧响应也不能复活。
            for child, (parent, _) in self.pending.items():
                send(method="tenon.cancel", params={"id": child})
                reject(parent, "interrupted")
            self.pending.clear()
            self.binding = binding

    def invoke(self, key, params):
        caller, args = params["caller"], params["arguments"]
        if (
            not self.ready
            or not self.binding
            or params["service"] != "ear.app"
            or params["version"] != "1.0"
            or caller["module"] != CORE
            or not isinstance(caller["instance"], str)
            or not caller["instance"]
        ):
            return reject(key, "permission-denied")
        if params["method"] == "describe" and args == {}:
            return send(id=key, result=self.description)
        if (
            params["method"] != "call"
            or not isinstance(args, dict)
            or set(args) != {"user_context"}
            or not isinstance(args["user_context"], str)
            or not args["user_context"]
        ):
            return reject(key, "invalid-input")
        for child, (parent, deadline) in list(self.pending.items()):
            if time.monotonic() >= deadline:
                del self.pending[child]
                send(method="tenon.cancel", params={"id": child})
                reject(parent, "interrupted")
        if len(self.pending) >= 32:
            return reject(key, "overloaded")
        # 异步等待反向调用。只保留父请求编号与截止时间，不缓存账号或句柄。
        timeout = min(5000, params["timeout_ms"])
        self.outgoing += 1
        self.pending[self.outgoing] = (key, time.monotonic() + timeout / 1000)
        send(
            id=self.outgoing,
            method="tenon.call",
            params={
                "binding": self.binding,
                "method": "resolve",
                "arguments": args,
                "parent_id": key,
                "timeout_ms": timeout,
            },
        )

    def reply(self, msg):
        if msg["id"] == 1 and not self.ready:
            if msg.get("result") != {}:
                raise ValueError("not ready")
            self.ready = True
            return
        pair = self.pending.pop(msg["id"], None)
        if not pair:
            return  # 迟到、取消或重复回复。
        key, deadline = pair
        if time.monotonic() >= deadline:
            return reject(key, "interrupted")
        value = msg.get("result")
        if not isinstance(value, dict) or set(value) != {
            "service",
            "version",
            "method",
            "subject",
            "input",
        }:
            return reject(key, "permission-denied")
        (export,) = self.description["exports"]
        if (
            value["service"] != export["service"]
            or value["version"] != export["version"]
            or not isinstance(value["method"], str)
            or value["method"] not in export["slots"]
        ):
            return reject(key, "permission-denied")
        try:
            body = execute(
                self.db,
                value["subject"],
                export["slots"][value["method"]],
                value["input"],
            )
        except Problem as exc:
            return reject(key, str(exc))
        except sqlite3.Error:
            return reject(key, "interrupted")
        except UnicodeError:
            return reject(key, "invalid-input")
        send(id=key, result={"status": 200, "body": body})

    def run(self, init):
        incoming = init["id"]
        (view,) = init["params"]["dependencies"]
        self.refresh(view)
        if not self.binding:
            raise ValueError("missing Core")
        send(id=incoming, result={})
        send(id=1, method="tenon.ready", params={})
        while True:
            msg = read()
            key, method = msg.get("id"), msg.get("method")
            if method is None:
                self.reply(msg)
            elif key is None:
                if method == "tenon.services_changed":
                    self.refresh(msg["params"])
                elif method == "tenon.cancel":
                    for child, (parent, _) in list(self.pending.items()):
                        if parent == msg["params"]["id"]:
                            del self.pending[child]
                            send(method="tenon.cancel", params={"id": child})
            elif key <= incoming:
                raise ValueError("reused request id")
            else:
                incoming = key
                if method == "tenon.shutdown":
                    return key
                if method == "tenon.invoke":
                    self.invoke(key, msg["params"])
                else:
                    send(id=key, error={"code": -32601, "message": "unknown method"})


def main():
    os.umask(0o077)
    manifest = tomllib.loads((ROOT / "package.toml").read_text(encoding="utf-8"))
    package = manifest["package"]
    (module,) = manifest["modules"]
    name = f"{package['namespace']}.{package['id']}.{module['id']}"
    init = read()
    params = init["params"]
    if (
        init["method"] != "tenon.initialize"
        or "id" not in init
        or params["protocol"] != "1.0"
        or params["module"] != {"id": name, "version": module["version"]}
        or params["config"] != {}
    ):
        raise ValueError("wrong module or protocol")
    data = Path(params["resources"]["data"])
    if not data.is_absolute() or not data.is_dir():
        raise ValueError("expected private module storage")
    with closing(open_store(data / "daylist.sqlite3")) as db:
        shutdown = App(db).run(init)
    send(id=shutdown, result={})


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, TypeError, LookupError, RecursionError, sqlite3.Error):
        sys.exit("应用启动或通信失败，请检查包、私有目录和服务许可。")
