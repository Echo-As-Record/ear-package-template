# 验收与排错

[返回首页](../README.md) · [交付手册](delivery.md)

## 离线验证

在 Linux 上使用 Python 3.11+ 和 GNU `env`。确保 `env -S python3 -ISB` 能找到解释器。仓库根执行：

```sh
python3 -ISB -m unittest discover -s tests -v
```

[处理器离线测试](../tests/test_package.py)装配双文件包，启动实际入口，用模拟宿主和本机 Unix 套接字验证描述、调用方、票据、父编号、输入回执、换绑和停机。另注入业务异常检查 `fail`。它不验证数据库提交或实际宿主调度。

[应用离线测试](../tests/test_app.py)启动清单成品，模拟无依赖的宿主，检查 `ear.app` 2.0 单向调用、旧协议与伪造参数拒绝、跨账号隔离、停机和重启。SQLite 写入与回执必须一起提交或回滚。

## 本机临时实例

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

`--app` 只授权清单提供、Core 消费 `ear.app`，不授予反向服务许可。验证两个设备会话、两个账号复用同一批 ID 时的隔离、并发修订冲突、撤权、重启后指纹不变和原请求重放。它不能代替两端真机和草稿恢复验收。默认处理器验收如下：

| 合成输入或操作 | 预期 |
|---|---|
| 未授权、输入类型不符或撤权后首次上传 | 无任务；授权不会触发历史补算 |
| `你好，Ear`，同 ID 重传 | 一条 `字符数：6`，其他账号不可见 |
| 空文件 | 成功、零条结果 |
| 非法 UTF-8 / 超过 128 KiB | `rejected`，分别为 `invalid-input` / `input-too-large`，无结果记录 |
| 撤销本人授权 | 仍能读取原先的记录 |

PR 和 `main`、`dev` 推送运行离线测试。模板原仓库的 `main` 推送还执行真实联调；派生仓库可在审阅代码后手动触发 **Actions → Package checks → Run workflow**。更换业务时同步修改两套测试。

## 常见问题

- **在线目录找不到模块**：核对实例、[角色许可](delivery.md#按角色授予服务许可)、服务主版本及 `describe({})` 的内容。清单要求 Core 支持 `ear.app` 2.0，不能根据 HTTP 版本猜测；处理器另须绑定 `ear.task_context` 2.x。进程 Ready 不等于业务准入。
- **提交后没有结果**：查本人原批次终态，区分成功零条、打回和失败。不要在工单里粘贴原件、凭据或完整协议帧。
