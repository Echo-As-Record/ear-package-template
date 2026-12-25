"""仅按白名单生成作者包。不生成凭据、不安装、不覆盖旧目录。"""

import argparse
import shutil
import stat
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FILES = ("package.toml", "main.py")


def pack(output: Path) -> None:
    for name in FILES:
        if not stat.S_ISREG((ROOT / name).lstat().st_mode):
            raise ValueError(f"只接受普通文件：{name}")
    manifest = tomllib.loads((ROOT / "package.toml").read_text(encoding="utf-8"))
    (module,) = manifest["modules"]
    if (
        type(manifest["manifest_version"]) is not int
        or manifest["manifest_version"] != 1
        or module["protocol"] != "1.0"
        or module["command"] != ["./main.py"]
        or "extensions" in module
        or module["provides"] != {"ear.processor": ["1.0"]}
        or module["requires"]
        != [{"service": "ear.task_context", "version": "2.0", "optional": False}]
    ):
        raise ValueError("请检查模板入口、进程协议和标准处理器服务契约")
    output.mkdir(mode=0o700)
    for name in FILES:
        shutil.copyfile(ROOT / name, output / name)
    (output / "main.py").chmod(0o700)
    print(
        f"{manifest['package']['namespace']}.{manifest['package']['id']}.{module['id']} → {output}"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="新的输出目录，父目录须存在")
    try:
        pack(parser.parse_args().output)
    except FileExistsError:
        parser.error("输出目录已存在；请改用新的目录，避免覆盖已审批成品")
