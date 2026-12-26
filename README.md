# Ear Package 开发模板

这是一个可直接修改、从源码安装的 Tenon 软件包 `example.samples`。三个模块共用一份 [package.toml](package.toml)，一起交付，分别运行和授权。业务代码只用 Python 3.14.8 标准库，无需 SDK。

[模块开发指南](https://echo-as-record.github.io/docs/ear/dev/intro.html) · [修改第一个处理器](https://echo-as-record.github.io/docs/ear/dev/start.html) · [开发应用](https://echo-as-record.github.io/docs/ear/dev/apps.html) · [声明式页面](https://echo-as-record.github.io/docs/ear/dev/ui.html)

| 模块 | 作用 | 从这里修改业务 |
|---|---|---|
| `modules/text_count/` | Processor：从文本笔记生成字符数记录 | [输入输出与计算](modules/text_count/processor.py) |
| `modules/daylist/` | App：按日期编辑用户自己的清单 | [SQLite 存储](modules/daylist/daylist.py) · [页面](modules/daylist/page.json) |
| `modules/record_count/` | App：获准后只读统计当日记录，可按类型显示 | [聚合与设置](modules/record_count/counts.py) · [页面](modules/record_count/page.json) |

## 修改和离线测试

在根清单中设置自己的 `namespace`、包名和模块身份，只保留需要的目录和 `[[modules]]`。增减文件或改名时同步更新 `files`、`command`、[交付检查](tests/test_package.py)和[联调场景](tests/live.py)。入口按完整命令匹配自身声明，例如 `command = ["./launch", "modules/daylist/main.py"]`；Git 中要保留 [launch](launch) 的可执行位。模块的 stdout 只写 Tenon 协议帧，诊断走 stderr。

`[package].files` 是可选的包根相对路径白名单。文件逐个选取，目录递归包含，不支持 glob 或排除表达式。根 `package.toml` 自动包含；省略 `files` 会交付整个源码目录。本模板只递归选择 [vendor/](vendor/)，逐项列出各模块的源码、页面和公共运行文件，不交付测试、CI、开发环境或私有数据。不要把凭据和真实数据放入仓库。

开发机预先准备好 uv 和含 SQLite 的 Python 3.14.8，在 Linux 仓库根执行：

```sh
uv lock --check --offline
"$(uv python find 3.14.8 --offline)" -ISB -m unittest discover -s tests -v
```

离线测试检查清单、锁文件和两种架构的 uv 校验值，用本地解释器和合成数据启动各 `main.py`，不需要 Tenon、Core 或数据库服务。修改 [pyproject.toml](pyproject.toml) 后用 `uv lock` 更新 [uv.lock](uv.lock)，不要交付 `.venv`。调整 Python 版本时同步核对 [.python-version](.python-version)、启动器和 CI。

## 直接从目录或 Git 安装

使用支持源码白名单、模块缓存和启动超时的 Tenon。先审阅代码、依赖、模块声明、来源与指纹；**两种来源任选其一**，不需要打包。下面的 `ROOT` 是实例根目录的绝对路径，`FINGERPRINT` 必须填入本次 `inspect` 审阅确认的完整指纹。若来源变化导致指纹不符，重新检查，不要直接重试审批。

在仓库根安装本地工作副本：

```sh
tenon --root "$ROOT" inspect .
# 审核后设置 FINGERPRINT
tenon --root "$ROOT" install . --approve --expected-fingerprint "$FINGERPRINT"
```

支持 Git 来源的 Tenon 也可以直接安装通用 Git 仓库的快照。`URL` 是受信仓库地址，`dev` 是示例分支；不要求使用 GitHub。检查解析到的提交及实际交付内容，再用相同来源和 ref 安装：

```sh
tenon --root "$ROOT" inspect --git "$URL" --ref dev
# 审核后设置 FINGERPRINT
tenon --root "$ROOT" install --git "$URL" --ref dev --approve --expected-fingerprint "$FINGERPRINT"
```

更新时先停宿主，核实数据兼容性与备份。下面使用安装时记录的来源；先复核 `outdated` 返回的交付指纹与声明，再手动填写 `NEW_FP`。分支漂移到不同交付内容时，原批准值不能通过检查。

```sh
tenon --root "$ROOT" outdated example.samples
tenon --root "$ROOT" upgrade --tracked example.samples --approve --compatible --expected-fingerprint "${NEW_FP:?}"
```

安装不等于启用或授权。按[安装和授权指南](https://echo-as-record.github.io/docs/ear/dev/delivery.html)给每个模块分别授予服务许可，并由用户决定是否授权输入或读取记录。随手清单的写入回执不会自动清理；发布前确定数据保留、备份和升级策略。

## 首次启动和预热

支持 Linux x86_64 和 aarch64。包内附带两个架构的 [uv musl 压缩包及许可证](vendor/README.md)，不需要预装 uv。启动器使用系统 shell、常用 GNU 工具、`flock`、`tar` 和 gzip。它校验并解压本机架构的 uv，按锁文件准备环境；若找不到匹配的 Python，首次准备需要联网。每个模块的启动超时为 `300000` 毫秒。

Tenon 不继承宿主环境，而是在启动前为每个模块创建独立目录并传入绝对路径 `TENON_MODULE_CACHE`。缓存可重建，不能替代模块私有数据目录。若运行时必须离线，可先以运行账号从**已安装版本的包根**逐个预热。`ROOT` 指向同一实例，下面使用模板默认身份：

```sh
for module in text_count daylist record_count; do
    cache="$ROOT/cache/example.samples.$module"
    mkdir -p -m 700 "$cache" || exit 1
    env -i TENON_MODULE_CACHE="$cache" ./launch --prewarm || exit 1
done
```

预热只准备环境，不启动业务进程。保留同机的解释器和模块缓存，之后可脱网启动；清缓存或更换解释器、依赖后应重新预热。

## 真实联调

[CI](.github/workflows/check.yml) 保留手动 `workflow_dispatch`；派生仓库不会因推送或 PR 自动执行真实联调。只在审阅并信任待测修订后运行。使用非 root Linux 账号、可用的 Docker 和 `postgres:17-alpine`，按工作流准备已同步依赖的 Ear Core 与支持上述源码交付功能的 Tenon，然后在模板根目录执行：

```sh
python="$EAR/.venv/bin/python"
"$python" -ISB tests/live.py --ear "$EAR" --ear-python "$python" --tenon "$TENON"
```

`EAR` 指向配套 Core 源码根目录，`TENON` 指向受信任的宿主可执行文件。联调用临时实例、数据库和合成账号；旧版 Core 仍由它自己的 `tests.integration.standard_core` 装配，模板直接从仓库根安装。测试检查已安装文件和逐模块预热，再验证处理器、应用、授权、跨账号隔离及重启。业务契约对应 Ear Core `0.11.0`（`dev0-2`）及 Tenon 进程协议 `1.0`，另见[模块验收指南](https://echo-as-record.github.io/docs/ear/dev/check.html)。

采用 [Apache License 2.0](LICENSE)。再分发时保留相关声明、提供许可证副本并注明修改。
