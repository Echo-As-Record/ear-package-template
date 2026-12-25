# Ear Package 开发模板

用两个文件写一个处理器。`example.text_count.main` 接收一份 UTF-8 短文本，按 Unicode 码点计数。输入 `你好，Ear`（没有换行），结果为 `字符数：6`。空文件成功但不产生记录；不支持的输入会被明确打回。

```text
dist/
├── package.toml    # Tenon 清单：身份、入口、服务和依赖
└── main.py         # 可执行入口：能力描述、业务计算和协议收发
```

模块只用 Python 标准库，无须安装 Ear 或 Tenon SDK。你也可以用其他语言实现同样的协议。这里只演示处理器，不提供其他角色的运行入口。

## 本地试跑

在 GitHub 选择 **Use this template → Create a new repository**，克隆自己的仓库。用 Linux、Python 3.11+ 和 GNU `env` 在仓库根执行：

```sh
python3 -ISB -m unittest discover -s tests -v
python3 -ISB tools/pack.py dist
```

第一条用合成输入启动示例进程，不需要联网、数据库或宿主。第二条只复制运行所需的两个文件，拒绝覆盖已有目录。入口等待宿主的初始化消息，不是命令行文本过滤器。

## 改成自己的模块

1. [更换身份](docs/package.md)：改 [package.toml](package.toml) 的命名空间、包名、模块名和版本，**保留标准服务名**。
2. [修改业务](docs/processor.md)：改 [main.py](main.py) 顶部的 `DESCRIPTION`、`process()` 和接手后的输入检查，同步调整测试样例与断言。
3. [验证](docs/testing.md)：先跑离线测试，再用可信的 Tenon、Ear 测试 Core 和临时 PostgreSQL 联调。只用合成材料，Tenon 服务许可不是文件系统沙箱。
4. [交付](docs/delivery.md)：只交付新构建的运行目录及必要的发布材料，不把整个仓库装进宿主。要采集数据或跨记录汇总，先看[角色边界](docs/roles.md)。

## 开发基线

本例 `0.2.0` 提供 `ear.processor` 1.0，依赖 `ear.task_context` 2.0。使用 Tenon 清单 1、进程协议 1.0 和 Ear `dev0-2` 隔离联调入口，不代表现有生产服务已切换。固定源码修订见 [Package checks](.github/workflows/check.yml)。

模板以 `main` 为可用起点，`dev` 用于开发。派生仓库不会自动接收模板更新。采用 [Apache License 2.0](LICENSE)；再分发时须保留相应声明、提供许可证副本并注明修改，双文件示意不替代许可义务。
