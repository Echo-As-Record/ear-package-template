#!/usr/bin/env -S python3 -ISB
"""标准库 App 入口。仅处理短调用；应用业务见 daylist.py。"""

import json
import os
import sqlite3
import sys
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


def invoke(db, description, params):
    # caller 由 Tenon 填入。subject 由 Core 选择，input 才是用户提交的业务参数。
    caller, args = params.get("caller"), params.get("arguments")
    if (
        params.get("service") != "ear.app"
        or params.get("version") != "2.0"
        or not isinstance(caller, dict)
        or caller.get("module") != CORE
        or not isinstance(caller.get("instance"), str)
        or not caller["instance"].strip()
    ):
        raise Problem("permission-denied")
    if params.get("method") == "describe" and args == {}:
        return description
    (export,) = description["exports"]
    if (
        params.get("method") != "call"
        or not isinstance(args, dict)
        or set(args) != {"subject", "input", "service", "version", "method"}
        or args["service"] != export["service"]
        or args["version"] != export["version"]
        or not isinstance(args["method"], str)
        or args["method"] not in export["slots"]
    ):
        raise Problem("invalid-input")
    slot = export["slots"][args["method"]]
    body = execute(db, args["subject"], slot, args["input"])
    return {"status": 200, "body": body}


def run(db, incoming):
    description = describe()
    send(id=incoming, result={})
    send(id=1, method="tenon.ready", params={})
    ready = False
    while True:
        msg = read()
        key, method = msg.get("id"), msg.get("method")
        if method is None:
            if ready or key != 1 or msg.get("result") != {}:
                raise ValueError("unexpected reply")
            ready = True
            continue
        if key is None:  # 短事务串行完成，不为通知创建工作或回复。
            continue
        if key <= incoming:
            raise ValueError("reused request id")
        incoming = key
        if method == "tenon.shutdown":
            return key
        if method != "tenon.invoke":
            send(id=key, error={"code": -32601, "message": "unknown method"})
        elif not ready:
            reject(key, "permission-denied")
        else:
            try:
                result = invoke(db, description, msg["params"])
            except Problem as exc:
                reject(key, str(exc))
            except sqlite3.Error:
                reject(key, "interrupted")
            except UnicodeError:
                reject(key, "invalid-input")
            else:
                send(id=key, result=result)


def main():
    os.umask(0o077)
    root = ROOT if (ROOT / "package.toml").is_file() else ROOT.parent
    manifest = tomllib.loads((root / "package.toml").read_text(encoding="utf-8"))
    package = manifest["package"]
    entry = "./" + Path(__file__).resolve().relative_to(root).as_posix()
    (module,) = (m for m in manifest["modules"] if m["command"] == [entry])
    name = f"{package['namespace']}.{package['id']}.{module['id']}"
    init = read()
    params = init["params"]
    if (
        init["method"] != "tenon.initialize"
        or "id" not in init
        or params["protocol"] != "1.0"
        or params["module"] != {"id": name, "version": module["version"]}
        or params["config"] != {}
        or params.get("dependencies", []) != []
    ):
        raise ValueError("wrong module or protocol")
    data = Path(params["resources"]["data"])
    if not data.is_absolute() or not data.is_dir():
        raise ValueError("expected private module storage")
    with closing(open_store(data / "daylist.sqlite3")) as db:
        shutdown = run(db, init["id"])
    send(id=shutdown, result={})


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, TypeError, LookupError, RecursionError, sqlite3.Error):
        sys.exit("应用启动或通信失败，请检查包、私有目录和服务许可。")
