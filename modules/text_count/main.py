"""文本处理器的单槽短任务入口。控制帧和 Pipe 端点均由 Tenon SDK 交付。"""

import asyncio
import hashlib
import sys
import tomllib
from contextlib import suppress
from pathlib import Path

from tenon_sdk import RpcError, ServiceError, Session

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from processor import DESCRIPTION, Rejected, check_input, process

PACKAGE_ROOT = ROOT.parents[1]
MANIFEST = tomllib.loads((PACKAGE_ROOT / "package.toml").read_text(encoding="utf-8"))
PACKAGE = MANIFEST["package"]
ENTRY = Path(__file__).resolve().relative_to(PACKAGE_ROOT).as_posix()
(MODULE,) = (m for m in MANIFEST["modules"] if m["command"] == ["./launch", ENTRY])
ID = f"{PACKAGE['namespace']}.{PACKAGE['id']}.{MODULE['id']}"
CORE, CONTEXT = "eupho.core.main", "eupho.task_context"
READ_TIMEOUT = 5


class Interrupted(Exception):
    """结果未知或绑定失效：不重放，不自动改投。"""


COMMUNICATION_ERRORS = (Interrupted, RpcError, OSError, EOFError, TypeError, ValueError)


class Module:
    def __init__(self, peer):
        self.peer = peer
        self.job = None
        self.binding = None

    def current(self):
        return self.peer.select(CONTEXT, CORE, "4.0")

    async def initialize(self, config):
        if config or not self.current():
            raise ValueError("unexpected config or missing Core binding")

    async def watch(self):
        # 已交付的 Pipe 不会随绑定自动关闭；换绑时也要打断阻塞中的读取。
        while True:
            await self.peer.changed.wait()
            self.peer.changed.clear()
            if self.job and not self.job.done() and self.current() != self.binding:
                self.job.cancel()

    async def close(self):
        if self.job:
            self.job.cancel()
            await asyncio.gather(self.job, return_exceptions=True)

    async def read_source(self, binding, call, size):
        # 业务层已限制到 128 KiB；按实收块计算回执，读满后仍需核对 EOF。
        data = bytearray()
        digest = hashlib.sha256()
        if size:
            accepted = False
            pipe = await self.peer.create_pipe(binding, "receive")
            try:
                with pipe:
                    reply = await call("open", pipe_id=pipe.pipe_id)
                    if (
                        set(reply) != {"size"}
                        or type(reply["size"]) is not int
                        or reply["size"] != size
                    ):
                        raise Interrupted
                    accepted = True
                    async with asyncio.timeout(READ_TIMEOUT):
                        while chunk := await pipe.read(
                            min(65536, size - len(data) + 1)
                        ):
                            if len(data) + len(chunk) > size:
                                raise Interrupted
                            digest.update(chunk)
                            data.extend(chunk)
                        if len(data) != size:
                            raise Interrupted
            finally:
                if not accepted:
                    # 先关闭本端，再尽力撤回未领取的另一端。回执丢失也绝不重开。
                    with suppress(*COMMUNICATION_ERRORS):
                        async with asyncio.timeout(0.5):
                            await self.peer.cancel_pipe(pipe.pipe_id)
        return bytes(data), digest.hexdigest()

    async def start(self, handle, source, binding):
        async def call(method, **args):
            if self.current() != binding:
                raise Interrupted
            result = await self.peer.call(
                binding, method, {"handle": handle, **args}, timeout_ms=5000
            )
            if self.current() != binding or not isinstance(result, dict):
                raise Interrupted
            if method in ("emit", "complete", "reject") and (
                set(result) != {"received"} or result["received"] is not True
            ):
                raise Interrupted
            return result

        try:
            if self.current() != binding:
                return
            try:
                check_input(source)
                try:
                    data, digest = await self.read_source(
                        binding, call, source["file_size_bytes"]
                    )
                except COMMUNICATION_ERRORS:
                    # 未发过终态；只通过原绑定报告读取失败。
                    await call("fail", reason="interrupted")
                    return
                try:
                    records = process(data, source)
                except Rejected:
                    raise
                except Exception:  # noqa: BLE001
                    await call("fail", reason="processor-failed")
                    return
            except Rejected as exc:
                reason, message = exc.args
                await call("reject", reason=reason, message=message)
                return
            if len(records) > 4096:
                await call("fail", reason="invalid-result")
                return
            for record in records:
                await call("emit", record=record)
            await call("complete", size=len(data), sha256=digest)
        except COMMUNICATION_ERRORS:
            # 已确认接手，通信中断不重放候选、不补发第二种终态。
            return

    async def invoke(self, key, params):
        args, caller = params.get("arguments"), params.get("caller")
        if (
            params.get("service") != "eupho.processor"
            or params.get("version") != "2.0"
            or not isinstance(caller, dict)
            or caller.get("module") != CORE
            or not isinstance(caller.get("instance"), str)
            or not caller["instance"].strip()
            or not isinstance(args, dict)
        ):
            raise ServiceError("invalid-request")
        binding = self.current()
        if not binding:
            raise ServiceError("unavailable")
        if params.get("method") == "describe" and not args:
            return DESCRIPTION
        if (
            params.get("method") != "start"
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
            raise ServiceError("invalid-request")
        if self.job and not self.job.done():
            raise ServiceError("busy")
        # 立即返回接手回执。后续工作独立运行，不携带 start 的 parent_id。
        self.binding = binding
        self.job = asyncio.create_task(
            self.start(args["handle"], args["input"], binding)
        )
        return {"accepted": True}


async def main():
    peer = await Session.stdio()
    module = Module(peer)
    await peer.run(
        ID,
        MODULE["version"],
        module.initialize,
        module.invoke,
        module.watch,
        module.close,
    )


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (*COMMUNICATION_ERRORS, KeyError, RecursionError):
        # 不回显原件、协议帧、凭据或私有路径。
        sys.exit("模块启动或通信失败，请检查绑定、权限和版本")
