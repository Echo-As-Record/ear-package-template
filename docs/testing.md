# 验收与排错

[返回首页](../README.md) · [交付手册](delivery.md)

## 离线验证

在 Linux 上准备 Python 3.11+ 和 GNU `env`，确保入口的 `env -S python3 -ISB` 找到同一解释器。仓库根执行：

```sh
python3 -ISB -m unittest discover -s tests -v
```

- [软件包](../tests/test_package.py)：清单、成品文件、入口权限和拒绝覆盖。
- [处理器](../tests/test_text_count.py)：直接交接、旧票据拒绝、一次性字节流、逐条回执、零条完成、打回、失败和中断。
- [清单](../tests/test_daylist.py)：无回调、账号分区、并发修订语义、SQLite 事务、重启重放。
- [统计](../tests/test_record_count.py)：多页查询、父请求关联、交错请求各自的设置快照、撤权或坏页不返回部分结果、取消与换绑。

## 用 Core 检查成品

从可信的 Ear Server 源码根运行其 `tools.ear_check`。下例的 `DIR` 为装配输出绝对路径，`TENON` 为宿主二进制。第一条只检查静态包；第二条会执行应用，须先独立核对并批准指纹。

```sh
uv run --locked python -m tools.ear_check package "$DIR" --tenon "$TENON"
uv run --locked python -m tools.ear_check app "$DIR" --module example.samples.daylist --tenon "$TENON" --approve "$FINGERPRINT"
```

动态检查用 `--module` 指定完整模块 ID；检查 `example.samples.record_count` 的受控读取时另加 `--allow-records`。检查 `example.samples.text_count` 时用 `processor` 子命令，不指定样本时只检查准入；要跑文本计数可加 `--input /path/to/synthetic.txt --type text_note --media-type text/plain`。具体参数及安全边界以 [Server 同版工具说明](https://github.com/Echo-As-Record/Echo-As-Record/blob/2932cb316a3a4157d30d8066cd13e9b9d059af41/docs/development/tenon.md#模块作者验收)为准。

## 本机临时实例

只在可信 Linux 开发机以非 root 账号运行。准备本机 Docker、Rust、uv、Python 3.14 和配套的 Tenon Host、Ear 源码，分别设置 `HOST`、`EAR` 为两个源码根的绝对路径。使用独立源码副本，先核对 [CI](../.github/workflows/check.yml) 所固定的修订。以下在模板根目录执行：

```sh
set -eu
: "${HOST:?}" "${EAR:?}"
cargo build --release --locked --manifest-path "$HOST/Cargo.toml"
uv sync --project "$EAR" --locked --no-dev --python 3.14
docker pull postgres:17-alpine
"$EAR/.venv/bin/python" -ISB tests/live.py --ear "$EAR" \
  --ear-python "$EAR/.venv/bin/python" --tenon "$HOST/target/release/tenon"
```

[联调脚本](../tests/live.py)只接收可信源码及工具路径。每轮创建无网络 PostgreSQL、私有 Unix 套接字、临时 Core 和 Tenon 运行根，按检查所得指纹安装当次合成包。核对回环 `/info` 的实例身份、模式和协议后才注册合成账号，退出时自动清理。一次安装，同时运行三个模块，分别启用和授权：

- 文本计数：输入授权、首次收件、字符数、空文件零条、非法编码及超限打回、撤权。
- 每日记录统计：未授权 403、跨页和跨日统计、账号设置、读取处理器结果和撤权。
- 随手清单：无反调许可、两设备并发编辑、账号隔离、重启后读回和重放。

PR 和 `main`、`dev` 推送运行离线测试。模板原仓库 `main` 推送另跑真实联调；派生仓库可在审阅后手动触发 **Package checks**。合成 HTTP 会话不能代替客户端真机和草稿恢复验收。

目录里找不到模块时，核对实例、[服务许可](delivery.md#按角色授予服务许可)、版本和 `describe`，进程 Ready 不等于 Core 准入。看不到结果时先查本人任务终态或应用业务状态，不要上传原件、凭据或完整控制帧排障。
