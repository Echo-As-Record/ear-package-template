#!/usr/bin/env -S python3 -ISB
"""单模块、单槽、短任务示例：Python 3.11+ 标准库，不导入 Ear 或 Tenon SDK。"""

import asyncio
import hashlib
import json
import re
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PACKAGE_ROOT = ROOT if (ROOT / "package.toml").is_file() else ROOT.parent
MANIFEST = tomllib.loads((PACKAGE_ROOT / "package.toml").read_text(encoding="utf-8"))
PACKAGE = MANIFEST["package"]
ENTRY = "./" + Path(__file__).resolve().relative_to(PACKAGE_ROOT).as_posix()
(MODULE,) = (m for m in MANIFEST["modules"] if m["command"] == [ENTRY])
ID = f"{PACKAGE['namespace']}.{PACKAGE['id']}.{MODULE['id']}"
CORE, CONTEXT = "ear.core.main", "ear.task_context"
FRAME_LIMIT = 1024 * 1024

# 从这里改业务。describe 不携带模块身份、票据或用户信息。
MAX_INPUT = 128 * 1024  # 示例业务限额，非传输层分块大小。
DESCRIPTION = {
    "inputs": [
        {"type": "text_note", "unformatted": True, "media_types": ["text/plain"]}
    ],
    "outputs": [{"type": "character_count", "evidence": "computed"}],
    "formats": [],
}


def process(data: bytes, source: dict) -> list[dict]:
    text = data.decode("utf-8")
    if not text:
        return []  # 正常处理但没有产出；仍须随 complete 提交完整输入回执。
    return [
        {
            "type": "character_count",
            "evidence": "computed",
            "started_at": source["started_at"],
            "ended_at": source["ended_at"],
            "content": f"字符数：{len(text)}",
        }
    ]


class Interrupted(Exception):
    """结果未知或绑定失效：不重放，不自动改投。"""


def send(**fields):
    # 只有事件循环写 stdout；每条控制消息写完立刻刷新。
    frame = json.dumps({"jsonrpc": "2.0", **fields}, allow_nan=False).encode() + b"\n"
    if len(frame) > FRAME_LIMIT:
        raise ValueError("oversized frame")
    sys.stdout.buffer.write(frame)
    sys.stdout.buffer.flush()


def rpc_error(key, code):
    send(id=key, error={"code": code, "message": "request rejected"})


def invalid_number(_):
    raise ValueError("non-finite number")


def unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate key")
    return obj


async def read_frame(reader):
    line = await reader.readline()
    if not line.endswith(b"\n") or len(line) > FRAME_LIMIT or b"\r" in line:
        raise ValueError("invalid transport frame")
    frame = json.loads(
        line.decode("utf-8"), object_pairs_hook=unique, parse_constant=invalid_number
    )
    if not isinstance(frame, dict) or frame.get("jsonrpc") != "2.0":
        raise ValueError("invalid envelope")
    if "id" in frame and (
        type(frame["id"]) is not int or not 1 <= frame["id"] <= 2**53 - 1
    ):
        raise ValueError("invalid id")
    if "method" in frame:
        if (
            not isinstance(frame["method"], str)
            or not isinstance(frame.get("params"), dict)
            or "result" in frame
            or "error" in frame
        ):
            raise ValueError("invalid request")
    elif "id" not in frame or ("result" in frame) == ("error" in frame):
        raise ValueError("invalid reply")
    return frame


async def read_source(channel, size):
    if (
        set(channel) != {"endpoint", "key", "size"}
        or type(channel["size"]) is not int
        or channel["size"] != size
        or not re.fullmatch(r"ear-task-[0-9a-f]{32}", channel["endpoint"])
        or not re.fullmatch(r"[0-9a-f]{64}", channel["key"])
    ):
        raise Interrupted
    async with asyncio.timeout(5):
        reader, writer = await asyncio.open_unix_connection("\0" + channel["endpoint"])
        try:
            writer.write(bytes.fromhex(channel["key"]))
            await writer.drain()
            data = await reader.readexactly(size)
            if await reader.read(1):
                raise Interrupted
            return data
        finally:
            writer.close()
            await writer.wait_closed()


class Module:
    """刻意只支持一个服务、一个必要依赖和一次在途调用；不是通用 RPC 库。"""

    def __init__(self):
        self.binding = None
        self.revision = -1
        self.outgoing = 0
        self.pending = None
        self.job = None
        self.ready = False

    def refresh(self, view):
        if view["service"] != CONTEXT or view["revision"] <= self.revision:
            return
        self.revision = view["revision"]
        self.binding = next(
            (
                item["id"]
                for item in view["bindings"]
                if item["provider"] == CORE and item["version"].startswith("3.")
            ),
            None,
        )

    async def request(self, method, params):
        if self.outgoing >= 2**53 - 1:
            raise Interrupted
        self.outgoing += 1
        self.pending = asyncio.get_running_loop().create_future()
        try:
            send(id=self.outgoing, method=method, params=params)
            async with asyncio.timeout(6):
                reply = await self.pending
        except (TimeoutError, asyncio.CancelledError):
            send(method="tenon.cancel", params={"id": self.outgoing})
            raise
        finally:
            self.pending = None
        if "error" in reply or not isinstance(reply.get("result"), dict):
            raise Interrupted
        return reply["result"]

    async def start(self, handle, source, binding):
        async def call(method, args):
            if not binding or self.binding != binding:
                raise Interrupted
            result = await self.request(
                "tenon.call",
                {
                    "binding": binding,
                    "method": method,
                    "arguments": args,
                    "timeout_ms": 5000,
                },
            )
            if self.binding != binding:
                raise Interrupted
            if method in ("emit", "complete") and (
                set(result) != {"received"} or result["received"] is not True
            ):
                raise Interrupted
            return result

        try:
            auth = {"handle": handle}
            size = source["file_size_bytes"]

            async def reject(reason, message):
                await call("reject", auth | {"reason": reason, "message": message})

            if (
                source["type"] != "text_note"
                or source["format"] is not None
                or source["media_type"] != "text/plain"
            ):
                await reject("invalid-input", "仅支持无格式的纯文本笔记。")
                return
            if size > MAX_INPUT:
                await reject("input-too-large", "文本超过 128 KiB 上限。")
                return
            data = b""
            if size:
                channel = await call("open", auth)
                data = await read_source(channel, size)
            try:
                records = process(data, source)
            except UnicodeDecodeError:
                await reject("invalid-input", "文本不是有效的 UTF-8。")
                return
            except Exception:  # noqa: BLE001
                # 业务函数可替换，异常不出模块。通信结果未知时不补发另一种终态。
                await call("fail", auth | {"reason": "processor-failed"})
                return
            if len(records) > 4096:
                await call("fail", auth | {"reason": "invalid-result"})
                return
            # 每次只交付一条。任何一条未获明确回执都要停下，不补发、不提交。
            for record in records:
                await call("emit", auth | {"record": record})
            await call(
                "complete",
                auth | {"size": len(data), "sha256": hashlib.sha256(data).hexdigest()},
            )
        except (Interrupted, OSError, EOFError, KeyError, TypeError, ValueError):
            # 已确认接手，通信中断不补发第二种终态。
            return

    def invoke(self, key, params):
        args, caller = params.get("arguments"), params.get("caller")
        if (
            params.get("service") != "ear.processor"
            or params.get("version") != "2.0"
            or not isinstance(caller, dict)
            or caller.get("module") != CORE
            or not isinstance(caller.get("instance"), str)
            or not caller["instance"].strip()
            or not isinstance(args, dict)
        ):
            rpc_error(key, -32602)
        elif not self.ready or not self.binding:
            rpc_error(key, -32008)
        elif params["method"] == "describe" and not args:
            send(id=key, result=DESCRIPTION)
        elif (
            params["method"] != "start"
            or set(args) != {"handle", "input"}
            or not isinstance(args["handle"], str)
            or not args["handle"]
            or not isinstance(args["input"], dict)
            or set(args["input"])
            != {
                "type",
                "format",
                "media_type",
                "started_at",
                "ended_at",
                "timezone",
                "file_size_bytes",
            }
            or type(args["input"]["file_size_bytes"]) is not int
            or args["input"]["file_size_bytes"] < 0
        ):
            rpc_error(key, -32602)
        elif self.job and not self.job.done():
            rpc_error(key, -32006)
        else:
            # 先确认接手。随后的读取和提交是独立调用，不再嵌套在 start 中。
            send(id=key, result={"accepted": True})
            self.job = asyncio.create_task(
                self.start(args["handle"], args["input"], self.binding)
            )

    async def run(self, reader):
        init = await read_frame(reader)
        params = init["params"]
        if (
            init["method"] != "tenon.initialize"
            or params["protocol"] != "1.0"
            or params["module"] != {"id": ID, "version": MODULE["version"]}
            or params["config"]
        ):
            raise ValueError("unexpected initialization")
        (view,) = params["dependencies"]
        self.refresh(view)
        if not self.binding:
            raise ValueError("missing Core binding")
        incoming = init["id"]
        send(id=incoming, result={})
        self.outgoing = 1
        send(id=1, method="tenon.ready", params={})
        try:
            while True:
                msg = await read_frame(reader)
                method, key = msg.get("method"), msg.get("id")
                if method is None:  # 响应编号与反向请求编号分开管理。
                    if not self.ready:
                        if key != 1 or msg.get("result") != {}:
                            raise Interrupted
                        self.ready = True
                    elif (
                        key == self.outgoing
                        and self.pending
                        and not self.pending.done()
                    ):
                        self.pending.set_result(msg)
                        await asyncio.sleep(
                            0
                        )  # 先让已完成的工作释放单槽，再读下一条请求。
                elif key is None:
                    if method == "tenon.services_changed":
                        self.refresh(msg["params"])
                else:
                    if type(key) is not int or not incoming < key <= 2**53 - 1:
                        raise ValueError("invalid request id")
                    incoming = key
                    if method == "tenon.shutdown":
                        break
                    if method == "tenon.invoke":
                        self.invoke(key, msg["params"])
                    else:
                        rpc_error(key, -32601)
        finally:
            if self.job:
                self.job.cancel()
                await asyncio.gather(self.job, return_exceptions=True)
        send(id=incoming, result={})


async def main():
    reader = asyncio.StreamReader(limit=FRAME_LIMIT)
    loop = asyncio.get_running_loop()
    transport, _ = await loop.connect_read_pipe(
        lambda: asyncio.StreamReaderProtocol(reader), sys.stdin.buffer
    )
    try:
        await Module().run(reader)
    finally:
        transport.close()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (
        Interrupted,
        OSError,
        EOFError,
        KeyError,
        ValueError,
        TypeError,
        RecursionError,
    ):
        # 不回显原件、协议帧、凭据或私有路径。
        sys.exit("模块启动或通信失败，请检查绑定、权限和版本")
