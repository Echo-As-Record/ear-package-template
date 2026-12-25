# Ear Package 开发模板

三个可独立运行的 Python 示例，也可以装进同一个 Package。只用 Python 3.11+ 标准库，不依赖 Ear 或 Tenon SDK。选一个最贴近需求的示例开始，不必先写框架代码。

| 需求 | 入门与源码 | 装配命令 |
|---|---|---|
| 管理应用自己的数据 | [随手清单](docs/app.md) · [页面](app/page.json) · [SQLite 业务](app/daylist.py) | `python3 -ISB tools/pack.py --app dist` |
| 在授权范围内查询本人记录，按用户设置显示 | [每日记录统计](docs/stats.md) · [只读页面](stats/page.json) · [聚合逻辑](stats/counts.py) | `python3 -ISB tools/pack.py --stats dist` |
| 从一份原件生成零到多条记录 | [文本计数处理器](docs/processor.md) · [入口](main.py) | `python3 -ISB tools/pack.py dist` |
| 一起交付，分开启用和授权 | [三模块组合包](docs/package.md#一个包放三个模块) · [装配工具](tools/pack.py) | `python3 -ISB tools/pack.py --bundle dist` |

## 五分钟上手

在 Linux 开发机准备 Python 3.11+（含 SQLite）和 GNU `env`。在本仓库 `dev` 分支或对应受审版本的根目录执行：

```sh
python3 -ISB tools/demo_app.py
python3 -ISB -m unittest discover -s tests -v
python3 -ISB tools/pack.py --app dist
```

演示只用临时库，两个编辑者提交同一修订时，旧稿得到 `revision-conflict`。测试会启动真实示例进程，用模拟宿主和合成数据验证协议，无须联网、Docker、模型或已有实例。`dist` 必须是新目录。**交付装配成品而不是仓库根目录**，入口由 Tenon 启动，不是网页或命令行过滤器。

## 选择与验收

- [角色分工](docs/roles.md) · [清单和身份](docs/package.md) · [安装与授权](docs/delivery.md) · [离线与真实验收](docs/testing.md)。不要向已有用户实例投递教学包；服务许可不是操作系统沙箱。
- 需配套 Core `0.11.0` 的 `dev0-2` 开发契约和 [Tenon #17](https://github.com/Echo-As-Record/tenon-host/commit/f219643ad5ac42f9b418a0eafac7bf1f1f4b4157)。发布前核对服务主版本、个人设置和只读页面支持，并同步 [CI 固定修订](.github/workflows/check.yml)。HTTP 前缀相同不代表模块协议兼容。Core 0.9.0 对应[旧清单示例](https://github.com/Echo-As-Record/ear-package-template/tree/4792b378b34b91345f59f4a53883aea1242955e1/app)。

采用 [Apache License 2.0](LICENSE)。再分发时保留相关声明、提供许可证副本并注明修改；派生仓库不会自动接收模板更新。
