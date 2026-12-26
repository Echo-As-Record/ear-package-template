# Ear Package 开发模板

这是一个可直接修改的 Tenon 软件包 `example.samples`。三个模块共用一份 [package.toml](package.toml)，一起交付，分别运行和授权。只使用 Python 3.11+ 标准库，无需 SDK。

[模块开发指南](https://echo-as-record.github.io/docs/ear/dev/intro.html) · [修改第一个处理器](https://echo-as-record.github.io/docs/ear/dev/start.html) · [开发应用](https://echo-as-record.github.io/docs/ear/dev/apps.html) · [声明式页面](https://echo-as-record.github.io/docs/ear/dev/ui.html)

| 模块 | 作用 | 从这里修改业务 |
|---|---|---|
| `modules/text_count/` | Processor：从文本笔记生成字符数记录 | [输入输出与计算](modules/text_count/processor.py) |
| `modules/daylist/` | App：按日期编辑用户自己的清单 | [SQLite 存储](modules/daylist/daylist.py) · [页面](modules/daylist/page.json) |
| `modules/record_count/` | App：获准后只读统计当日记录，可按类型显示 | [聚合与设置](modules/record_count/counts.py) · [页面](modules/record_count/page.json) |

## 开始开发

在根清单中设置自己的 `namespace`、包名和模块身份。只保留需要的模块目录、对应的 `[[modules]]` 声明和测试。每个模块的 `main.py` 由 Tenon 启动，负责协议通信。改名或增减运行文件时同步检查入口、[装配白名单](tools/pack.py)和[联调场景](tests/live.py)。

## 测试与打包

在 Linux 开发机上准备 Python 3.11+（含 SQLite）和 GNU `env`，在仓库根目录执行：

```sh
python3 -ISB -m unittest discover -s tests -v
python3 -ISB tools/pack.py dist
```

离线测试用合成数据启动成品进程。`dist` 必须是新目录；只交付其中的清单和模块，不安装仓库根目录。

兼容 Ear Core `0.11.0`（`dev0-2`）和 Tenon 进程协议 `1.0`，联调修订见 [CI](.github/workflows/check.yml)。在线开发版持续更新，复现本模板可查阅[配套版本的指南](https://github.com/Echo-As-Record/Echo-As-Record/tree/e6d5c953f84d68f9ac3b7cc023b9e11ca088ce9b/docs/developer)。

使用合成数据在隔离环境中[检查成品和运行整包联调](https://echo-as-record.github.io/docs/ear/dev/check.html)。[安装和授权](https://echo-as-record.github.io/docs/ear/dev/delivery.html)前先审阅代码、依赖及指纹。不要在包中放入凭据或真实数据。清单的写入回执不会自动清理；发布自己的应用前请确定数据保留、备份和升级策略。

**TODO**：待通用工具链支持按清单装配、限定交付文件和设置入口权限后，移除模板自带的打包脚本。

采用 [Apache License 2.0](LICENSE)。再分发时保留相关声明、提供许可证副本并注明修改。
