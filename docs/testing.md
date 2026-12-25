# 验收与排错

[返回首页](../README.md) · [交付手册](delivery.md)

## 1. 离线验证

在 Linux 上使用 Python 3.11+ 和 GNU `env`。确保 `env -S python3 -ISB` 能找到解释器。仓库根执行：

```sh
python3 -ISB -m unittest discover -s tests -v
```

[处理器离线测试](../tests/test_package.py)装配双文件包，启动实际入口，用模拟宿主和本机 Unix 套接字验证描述、调用方、票据、父编号、输入回执、换绑和停机。另注入业务异常检查 `fail`。它不验证数据库提交或实际宿主调度。

[应用离线测试](../tests/test_app.py)额外启动独立的清单成品，核对真实入口、父编号、取消、换绑、迟到回复拒绝，并验证 SQLite 修订和回执一起提交或回滚。

## 2. 本机临时实例

仅在可信 Linux 开发机以非 root 账号运行。需要本机 Docker、Rust 工具链、uv、Python 3.14 和可信源码。按 [CI 中的固定修订](../.github/workflows/check.yml)准备 Tenon Host 和 Ear 源码，分别设置 `HOST`、`EAR` 为两个源码根的绝对路径。使用独立源码副本，不复用生产实例。Ear 修订须提供 `tests.integration.standard_core`。

```sh
set -eu
: "${HOST:?}" "${EAR:?}"
cargo build --release --locked --manifest-path "$HOST/Cargo.toml"
uv sync --project "$EAR" --locked --no-dev --python 3.14
docker pull postgres:17-alpine
"$EAR/.venv/bin/python" -ISB tests/live.py \
  --ear "$EAR" --ear-python "$EAR/.venv/bin/python" \
  --tenon "$HOST/target/release/tenon"
"$EAR/.venv/bin/python" -ISB tests/live.py --app \
  --ear "$EAR" --ear-python "$EAR/.venv/bin/python" \
  --tenon "$HOST/target/release/tenon"
```

[联调脚本](../tests/live.py)只接收工具和源码路径。它新建无网络 PostgreSQL 容器，使用私有 Unix 套接字、`package_test` 数据库和 `ear_integration` 集群名。测试 Core 一次初始化并生成运行包；两个包都按检查所得指纹安装。脚本核对回环 `/info` 的实例身份后才注册合成账号、授权和操作，退出时清理容器及临时运行根。

`--app` 验证[清单](app.md)的两设备会话、账号隔离、并发编辑、旧修订拒绝、撤权、重启后指纹不变和写入回放。它不验证客户端系统密钥或真实草稿。默认处理器验收如下：

| 合成输入或操作 | 预期 |
|---|---|
| 未授权、输入类型不符或撤权后首次上传 | 无任务；授权不会触发历史补算 |
| `你好，Ear`，同 ID 重传 | 一条 `字符数：6`，其他账号不可见 |
| 空文件 | 成功、零条结果 |
| 非法 UTF-8 / 超过 128 KiB | `rejected`，分别为 `invalid-input` / `input-too-large`，无结果记录 |
| 撤销本人授权 | 仍能读取原先的记录 |

PR 和 `main`、`dev` 推送运行离线测试。模板原仓库的 `main` 推送还执行真实联调；派生仓库可在审阅代码后手动触发 **Actions → Package checks → Run workflow**。更换业务时同步修改两套测试。

## 常见问题

- **模块一直等待**：检查 Core 是否 Ready、任务上下文是否为 2.x、双向提供和消费许可是否齐全。
- **在线目录找不到模块**：核对测试实例、当前绑定和 `describe({})` 三个数组；进程 Ready 不等于业务准入。
- **提交后没有结果**：查本人原批次终态，区分成功零条、打回和失败。不要在工单里粘贴原件、凭据或完整协议帧。
