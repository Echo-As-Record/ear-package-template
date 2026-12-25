# Ear Package 开发模板

这里有两个可单独安装的示例。应用作者从[随手清单](docs/app.md)开始，处理器作者从[文本计数](docs/processor.md)开始。两个示例都使用 Python 3.11+ 标准库，不需要 Ear 或 Tenon SDK；其他语言可以实现相同的协议。

| 想做什么 | 从哪里改 | 装配命令 |
|---|---|---|
| 让用户打开一个应用，按日期编辑、排序，在另一台设备继续 | [应用页面](app/page.json)、[清单业务](app/daylist.py)、[入口](app/main.py)、[应用清单](app/package.toml) | `python3 -ISB tools/pack.py --app dist` |
| 接收一份获准的原件，产生零条或多条记录 | [处理器入口](main.py)、[处理器清单](package.toml) | `python3 -ISB tools/pack.py dist` |

## 五分钟上手

使用 Linux、Python 3.11+（含 SQLite）和 GNU `env`。请使用提供 `ear.app` 2.0 的版本。下方命令以 `dev` 为例；若分支尚未包含该版本，请检出相应的受审提交。不要从未包含此版本的默认分支直接生成旧模板。在空目录的上级执行：

```sh
git clone --branch dev --single-branch https://github.com/Echo-As-Record/ear-package-template.git
cd ear-package-template
python3 -ISB tools/demo_app.py
python3 -ISB -m unittest discover -s tests -v
python3 -ISB tools/pack.py --app dist
```

演示只用临时数据库：先写两项，再调整顺序，另一端保存旧稿时返回 `revision-conflict`，重读仍是最新顺序。这不是图形界面。换成自己的应用时，先修改应用身份、标题和条目文案；不要把改动推回上游模板。派生仓库不会自动接收更新。

`dist` 必须是新目录；每次只装配一个包。**交付成品而不是仓库根目录**，不需要把处理器与应用一起部署。入口由 Tenon 启动，不是可以直接打开的网页。两个示例的 UI 与计算逻辑都不要求修改 Core 源码。

## 开发路线

- [App 开发](docs/app.md)：`example.daylist.main` 只提供 `ear.app` 2.0。用户启用后，Core 直接交付本次用户分区与清单操作。无需反向调用或额外权限。示例使用 `dated_list`，演示私有存储、写入去重和跨端冲突。
- [Processor 开发](docs/processor.md)：`example.text_count.main` 提供 `ear.processor` 1.0，消费 `ear.task_context` 2.0。输入 `你好，Ear` 得到 `字符数：6`；空文件成功但不产生记录，不支持的输入明确打回。
- [选择角色](docs/roles.md) · [清单和身份](docs/package.md) · [安装与授权](docs/delivery.md) · [自动化验收](docs/testing.md)。真实验收使用临时 Tenon、Core 和无网络 PostgreSQL，不向已有服务投递数据。服务许可不是文件系统沙箱。

联调基线为 [Ear Core 0.10.0](https://github.com/Echo-As-Record/Echo-As-Record/commit/71ba6bdae22e993b69073b0069cafb0e426c2701) 的 `dev0-2` 和 [Tenon #17](https://github.com/Echo-As-Record/tenon-host/commit/f219643ad5ac42f9b418a0eafac7bf1f1f4b4157)，具体固定修订见 [CI](.github/workflows/check.yml)。请先检查目标 Core 的服务主版本。Core 0.9.0 对应[清单应用 0.1.0](https://github.com/Echo-As-Record/ear-package-template/tree/4792b378b34b91345f59f4a53883aea1242955e1/app)，不支持本版应用；两个版本的 HTTP 前缀相同。

采用 [Apache License 2.0](LICENSE)；再分发时须保留相关声明、提供许可证副本并注明修改，运行目录示意不替代许可义务。
