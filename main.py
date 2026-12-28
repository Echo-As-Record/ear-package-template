"""单入口空应用：向 Core 交付同一份 Web 归档，不导出业务方法。"""

import asyncio
import hashlib
import io
import sys
import tomllib
import zipfile
from pathlib import Path

from tenon_sdk import RpcError, ServiceError, Session

ROOT = Path(__file__).resolve().parent
SERVICE, VERSION = "eupho.app", "3.0"


def frontend(files):
    # 只打包清单明确交付的 Web 文件。时间、权限、次序不依赖工作树。
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for path in sorted(files):
            if path.startswith("web/"):
                info = zipfile.ZipInfo(path.removeprefix("web/"))
                info.create_system = 3
                info.external_attr = 0o100644 << 16
                archive.writestr(info, (ROOT / path).read_bytes())
    return buffer.getvalue()


class App:
    def __init__(self, peer, archive):
        self.peer = peer
        self.archive = archive
        self.writers = set()
        self.description = {
            "frontend": {
                "default": {
                    "runtime": "1.0",
                    "size": len(archive),
                    "sha256": hashlib.sha256(archive).hexdigest(),
                }
            },
            "exports": {},
        }

    async def start(self, config):
        if config:
            raise ValueError("unexpected config")

    async def invoke(self, key, params):
        caller = params.get("caller")
        if (
            params.get("service") != SERVICE
            or params.get("version") != VERSION
            or not isinstance(caller, dict)
            or caller.get("module") != "eupho.core.main"
            or not isinstance(caller.get("instance"), str)
            or not caller["instance"].strip()
        ):
            raise ServiceError("permission-denied")

        method, args = params.get("method"), params.get("arguments")
        if method == "describe" and args == {}:
            return self.description
        if method == "call":
            raise ServiceError("method-not-exported")
        if (
            method != "get_frontend"
            or not isinstance(args, dict)
            or set(args) != {"entry", "pipe_id"}
            or args["entry"] != "default"
            or not isinstance(args["pipe_id"], str)
            or not args["pipe_id"].strip()
        ):
            raise ServiceError("invalid-request")
        try:
            # 方向相对创建者 Core；SDK 同时核对调用实例、服务、版本及写端。
            pipe = await self.peer.accept_pipe(
                args["pipe_id"], caller=caller, service=SERVICE, version=VERSION,
                direction="receive",
            )
        except (RpcError, OSError, ValueError):
            raise ServiceError("invalid-pipe") from None

        # 固定版 SDK 在同一个任务中执行 handler 和发送回执。即使 stdout
        # 有背压，也必须等回执任务成功结束才开始写；取消或停机时只关闭。
        def after_reply(reply):
            if reply.cancelled() or reply.exception() or self.peer.stopping.is_set():
                pipe.close()
                return
            writer = asyncio.create_task(self.write(pipe))
            self.writers.add(writer)
            writer.add_done_callback(self.writers.discard)
            writer.add_done_callback(lambda _: pipe.close())

        asyncio.current_task().add_done_callback(after_reply)
        return {"accepted": True}

    async def write(self, pipe):
        try:
            async with asyncio.timeout(5):
                await pipe.write(self.archive)
        except OSError:
            # 超时或对端关闭：不重试，也不追加第二次 RPC 回执。
            pass

    async def close(self):
        for writer in self.writers:
            writer.cancel()
        await asyncio.gather(*self.writers, return_exceptions=True)


async def main():
    manifest = tomllib.loads((ROOT / "package.toml").read_text(encoding="utf-8"))
    package = manifest["package"]
    (module,) = manifest["modules"]
    identity = f"{package['namespace']}.{package['id']}.{module['id']}"
    archive = frontend(package["files"])
    peer = await Session.stdio()
    app = App(peer, archive)
    await peer.run(identity, module["version"], app.start, app.invoke, close=app.close)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (RpcError, OSError, EOFError, ValueError, TypeError, LookupError, RecursionError):
        sys.exit("应用启动或通信失败，请检查交付文件和 Tenon 配置。")
