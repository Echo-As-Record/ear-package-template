# 清单与身份

[返回首页](../README.md) · [实际清单](../package.toml) · [角色分工](roles.md)

## 一个包，三个模块

[根清单](../package.toml)是唯一的包声明。[装配工具](../tools/pack.py)原样复制清单，保留 `modules/` 下的相对路径，不生成其他组合或改写身份。

| 完整模块 ID | 包内入口 | 提供 / 必要依赖 |
|---|---|---|
| `example.samples.text_count` | [./modules/text_count/main.py](../modules/text_count/main.py) | `ear.processor` 2.0 / `ear.task_context` 3.0 |
| `example.samples.daylist` | [./modules/daylist/main.py](../modules/daylist/main.py) | `ear.app` 2.0 / 无 |
| `example.samples.record_count` | [./modules/record_count/main.py](../modules/record_count/main.py) | `ear.app` 2.0 / `ear.context` 3.0 |

Package 是一起安装、更新和卸载的文件集合。Module 是独立启停和授权的运行单位。Service 是交互契约，多个模块可以提供同一服务。同包安装不合并角色、启用状态、用户授权、设置或私有目录。旧版独立包的授权和数据不会自动转移。

## 先改身份，不改契约

例如，将 `[package]` 的 `namespace` 和 `id` 改为 `garden`、`notes`，将文本处理器的 `[[modules]]` 中的 `id` 改为 `counter`，模块身份就变为 `garden.notes.counter`。另改 `name` 供用户识别。各段用 1–64 个 ASCII 字符，匹配 `[a-z][a-z0-9]*(?:_[a-z0-9]+)*`。显示名不是发布者认证。

入口按自身路径在清单中找到对应模块。改动局部 ID 时也要调整相应的测试与联调场景。保留标准服务名：Core 通过获准的服务识别角色，通过 `describe({})` 读取能力。模块如需反调 Core，须将所用的上下文服务声明为必要依赖。

## 版本与入口

- `manifest_version = 1` 是清单格式；`protocol = "1.0"` 是模块与宿主之间的进程协议。
- 软件包与各模块分别维护 SemVer。记录的生产者版本取模块软件版本，不是包或服务版本。
- 服务依赖要求同主版本、次版本不低于要求。如 `ear.task_context` 2.0 不能满足 3.0。
- Tenon 的 `command` 首项是包内相对程序路径，后续项是独立参数，不经 shell 展开。本工程只使用 `./modules/<目录>/main.py`，不带参数。这是模板的打包约定，不是 Tenon 对语言或目录的要求。换入口时同步调整装配白名单和测试，并检查目标机器的运行依赖。

进一步阅读：[Tenon 身份与版本](https://github.com/Echo-As-Record/tenon-host/blob/f219643ad5ac42f9b418a0eafac7bf1f1f4b4157/docs/architecture/model.md)。
