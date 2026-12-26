"""按根清单装配一个软件包，只交付各模块明确列出的运行文件。"""

import argparse
import shutil
import stat
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# 按目录列出入口之外的运行文件，不在这里声明模块身份或服务。
FILES = {
    "text_count": ("processor.py",),
    "daylist": ("daylist.py", "page.json"),
    "record_count": ("counts.py", "page.json"),
}


def regular(path: Path) -> Path:
    if not stat.S_ISREG(path.lstat().st_mode):
        raise ValueError(f"只接受普通文件：{path}")
    return path


def pack(output: Path) -> None:
    manifest = regular(ROOT / "package.toml")
    with manifest.open("rb") as stream:
        modules = tomllib.load(stream)["modules"]
    root = ROOT / "modules"
    if root.is_symlink():
        raise ValueError("modules 不能是符号链接")
    files = []
    for module in modules:
        (entry,) = module["command"]
        name = Path(entry).parent.name
        if name not in FILES or entry != f"./modules/{name}/main.py":
            raise ValueError(f"请核对模块入口和交付白名单：{entry}")
        folder = root / name
        if folder.is_symlink():
            raise ValueError(f"模块目录不能是符号链接：{folder}")
        for filename in ("main.py", *FILES[name]):
            files.append(regular(folder / filename))

    output.mkdir(mode=0o700)
    shutil.copyfile(manifest, output / "package.toml")
    for source in files:
        target = output / source.relative_to(ROOT)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
        if source.name == "main.py":
            target.chmod(0o700)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="新的输出目录，父目录须存在")
    args = parser.parse_args()
    try:
        pack(args.output)
    except FileExistsError:
        parser.error("输出目录已存在，请改用新的目录")
    except (OSError, KeyError, TypeError, ValueError) as exc:
        parser.error(str(exc))
