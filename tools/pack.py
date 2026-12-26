"""白名单装配。默认只交付文本处理器；--bundle 把三个示例作为独立模块放进一个包。"""

import argparse
import json
import shutil
import stat
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SAMPLES = {
    "text_count": (ROOT, ("main.py", "processor.py"), "ear.processor", "ear.task_context"),
    "daylist": (ROOT / "app", ("main.py", "page.json", "daylist.py"), "ear.app", None),
    "record_count": (
        ROOT / "stats",
        ("main.py", "page.json", "counts.py"),
        "ear.app",
        "ear.context",
    ),
}


def checked(name):
    root, files, service, context = SAMPLES[name]
    if root.is_symlink():
        raise ValueError("示例目录不能是符号链接")
    for filename in ("package.toml", *files):
        if not stat.S_ISREG((root / filename).lstat().st_mode):
            raise ValueError(f"只接受普通文件：{filename}")
    manifest = tomllib.loads((root / "package.toml").read_text(encoding="utf-8"))
    (module,) = manifest["modules"]
    requires = (
        []
        if not context
        else [{"service": context, "version": "3.0", "optional": False}]
    )
    if (
        type(manifest["manifest_version"]) is not int
        or manifest["manifest_version"] != 1
        or module["protocol"] != "1.0"
        or module["command"] != ["./main.py"]
        or "extensions" in module
        or module["provides"] != {service: ["2.0"]}
        or module.get("requires", []) != requires
        or module.get("allow_additional_requires", False) is not False
    ):
        raise ValueError("请检查模板入口、进程协议和对应角色的服务契约")
    return manifest


def bundle_manifest(manifests):
    # 只生成本模板已校验的 TOML 子集，模块版本和服务关系以各自的单包为准。
    lines = [
        "manifest_version = 1",
        "[package]",
        'namespace = "example"',
        'id = "samples"',
        'version = "0.1.0"',
    ]
    for name, manifest in manifests.items():
        (module,) = manifest["modules"]
        lines.extend(
            ["", "[[modules]]", f'id = "{name}"', f'command = ["./{name}/main.py"]']
        )
        for field in ("name", "description", "version", "protocol"):
            if field in module:
                lines.append(
                    f"{field} = {json.dumps(module[field], ensure_ascii=False)}"
                )
        lines.append("[modules.provides]")
        for service, versions in module["provides"].items():
            lines.append(f'"{service}" = {json.dumps(versions)}')
        for dependency in module.get("requires", []):
            lines.append("[[modules.requires]]")
            for field, value in dependency.items():
                lines.append(f"{field} = {json.dumps(value)}")
    return "\n".join(lines) + "\n"


def pack(output: Path, mode: str) -> None:
    bundle = mode == "bundle"
    manifests = {name: checked(name) for name in (SAMPLES if bundle else [mode])}
    output.mkdir(mode=0o700)
    if bundle:
        (output / "package.toml").write_text(
            bundle_manifest(manifests), encoding="utf-8"
        )
    else:
        shutil.copyfile(SAMPLES[mode][0] / "package.toml", output / "package.toml")
    for name in manifests:
        root, files, _, _ = SAMPLES[name]
        target = output
        if bundle:
            target = output / name
            target.mkdir(mode=0o700)
        for filename in files:
            shutil.copyfile(root / filename, target / filename)
        (target / "main.py").chmod(0o700)
    doc = tomllib.loads((output / "package.toml").read_text(encoding="utf-8"))
    package = doc["package"]
    for module in doc["modules"]:
        print(f"{package['namespace']}.{package['id']}.{module['id']} → {output}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("output", type=Path, help="新的输出目录，父目录须存在")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument(
        "--app", action="store_const", dest="mode", const="daylist", help="私有随手清单"
    )
    modes.add_argument(
        "--stats",
        action="store_const",
        dest="mode",
        const="record_count",
        help="只读每日记录统计",
    )
    modes.add_argument(
        "--bundle",
        action="store_const",
        dest="mode",
        const="bundle",
        help="三个模块、一个软件包",
    )
    parser.set_defaults(mode="text_count")
    args = parser.parse_args()
    try:
        pack(args.output, args.mode)
    except FileExistsError:
        parser.error("输出目录已存在；请改用新的目录，避免覆盖已审批成品")
