# 清单与身份

下表以根目录处理器为例。随手清单有[独立清单](../app/package.toml)，只提供 `ear.app` 2.0，无服务依赖。见[应用指南](app.md)。

[返回首页](../README.md) · [实际清单](../package.toml) · [处理流程](processor.md)

| 单位 | 本例 | 含义 |
|---|---|---|
| Package | `example.text_count` | 一起交付、安装、更新和卸载的文件集合 |
| Module | `example.text_count.main` | 有独立启停、配置和服务许可的运行单位 |
| Service | `ear.processor` | 不同模块可以同时提供的标准处理器契约 |

## 先改身份，不改契约

例如，将 `[package]` 的 `namespace` 和 `id` 改为 `garden`、`notes`，`[[modules]]` 的 `id` 改为 `counter`，模块身份就变为 `garden.notes.counter`。另改 `name` 供用户识别。各段用 1–64 个 ASCII 字符，匹配 `[a-z][a-z0-9]*(?:_[a-z0-9]+)*`。显示名不是发布者认证。

入口和联调脚本从清单读取自身身份。保留相应的标准服务名。Core 从获准服务识别[角色](roles.md)，通过 `describe({})` 读取能力。它将应用和处理器作为可选依赖；需要反调的模块则将所用上下文服务声明为必要依赖。

## 版本与入口

- `manifest_version = 1` 是清单格式；`protocol = "1.0"` 是模块与宿主之间的进程协议。
- 包与模块分别有自己的 SemVer，本例均为 `0.3.0`。用户记录的生产者版本取模块软件版本，不是服务版本。
- 提供 `ear.processor` 2.0；消费 `ear.task_context` 3.0，`optional = false`。依赖要求同主版本、次版本不低于要求，1.x 不能满足 2.0。
- `command` 首项是包内相对程序路径，如 `./main.py`，后续项是独立参数，不经 shell 展开。换语言时同步调整[打包白名单](../tools/pack.py)和测试，检查执行权限及目标机器的运行依赖。

## 一个包放三个模块

`python3 -ISB tools/pack.py --bundle dist` 将三个示例组合为 `example.samples`。根目录只保留一份 `package.toml`；[装配工具](../tools/pack.py)从各单包读取名称、版本和服务关系，改用下表的局部模块 ID 和入口，按白名单复制同一份代码与页面。

| 完整模块 ID | 包内入口 | 提供 / 必要依赖 |
|---|---|---|
| `example.samples.text_count` | `./text_count/main.py` | `ear.processor` 2.0 / `ear.task_context` 3.0 |
| `example.samples.daylist` | `./daylist/main.py` | `ear.app` 2.0 / 无 |
| `example.samples.record_count` | `./record_count/main.py` | `ear.app` 2.0 / `ear.context` 3.0 |

每个进程按入口定位自己的模块声明。同包安装不合并角色、启用状态、用户授权、设置或私有目录。组合包和单包的模块身份不同，不自动继承原授权或数据。它是部署组合示例，不是单包升级脚本。

进一步阅读：[Tenon 身份与版本](https://github.com/Echo-As-Record/tenon-host/blob/f219643ad5ac42f9b418a0eafac7bf1f1f4b4157/docs/architecture/model.md)。
