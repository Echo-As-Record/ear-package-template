"""仅按白名单生成作者包。不生成凭据、不安装、不覆盖旧目录。"""

import argparse
import shutil
import stat
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FILES = ("package.toml", "main.py")
APP_FILES = (*FILES, "page.json", "daylist.py")


def pack(output: Path, *, app=False) -> None:
    root = ROOT / "app" if app else ROOT
    if root.is_symlink():
        raise ValueError("示例目录不能是符号链接")
    files = APP_FILES if app else FILES
    provides = {"ear.app": ["2.0"]} if app else {"ear.processor": ["1.0"]}
    requires = (
        []
        if app
        else [{"service": "ear.task_context", "version": "2.0", "optional": False}]
    )
    for name in files:
        if not stat.S_ISREG((root / name).lstat().st_mode):
            raise ValueError(f"只接受普通文件：{name}")
    manifest = tomllib.loads((root / "package.toml").read_text(encoding="utf-8"))
    (module,) = manifest["modules"]
    if (
        type(manifest["manifest_version"]) is not int
        or manifest["manifest_version"] != 1
        or module["protocol"] != "1.0"
        or module["command"] != ["./main.py"]
        or "extensions" in module
        or module["provides"] != provides
        or module.get("requires", []) != requires
        or module.get("allow_additional_requires", False) is not False
    ):
        raise ValueError("请检查模板入口、进程协议和对应角色的服务契约")
    output.mkdir(mode=0o700)
    for name in files:
        shutil.copyfile(root / name, output / name)
    (output / "main.py").chmod(0o700)
    print(
        f"{manifest['package']['namespace']}.{manifest['package']['id']}.{module['id']} → {output}"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="新的输出目录，父目录须存在")
    parser.add_argument(
        "--app", action="store_true", help="只装配按日清单应用；不指定时只装配处理器"
    )
    args = parser.parse_args()
    try:
        pack(args.output, app=args.app)
    except FileExistsError:
        parser.error("输出目录已存在；请改用新的目录，避免覆盖已审批成品")
