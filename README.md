# Eupho Package 开发模板

这是一个可直接修改、从源码安装的 Tenon 软件包 `example.samples`。三个模块共用一份 [package.toml](package.toml)，一起交付，分别运行和授权。业务代码只用 Python 3.14.8 标准库，无需 SDK。

[模块开发指南](https://echo-as-record.github.io/docs/eupho/dev/intro.html) · [修改第一个处理器](https://echo-as-record.github.io/docs/eupho/dev/start.html) · [开发应用](https://echo-as-record.github.io/docs/eupho/dev/apps.html) · [声明式页面](https://echo-as-record.github.io/docs/eupho/dev/ui.html)

| 模块 | 作用 | 从这里修改业务 |
|---|---|---|
| `modules/text_count/` | Processor：从文本笔记生成字符数记录 | [输入输出与计算](modules/text_count/processor.py) |
| `modules/daylist/` | App：按日期编辑用户自己的清单 | [SQLite 存储](modules/daylist/daylist.py) · [页面](modules/daylist/page.json) |
| `modules/record_count/` | App：获准后只读统计当日记录，可按类型显示 | [聚合与设置](modules/record_count/counts.py) · [页面](modules/record_count/page.json) |

## 修改和离线测试

在根清单中设置自己的 `namespace`、包名和模块身份，只保留需要的目录和 `[[modules]]`。增删模块或更改入口时同步核对 `command`、[交付检查](tests/test_package.py)和[联调场景](tests/live.py)。入口按完整命令匹配自身声明，例如 `command = ["./launch", "modules/daylist/main.py"]`；Git 中要保留 [launch](launch) 的可执行位。模块的 stdout 只写 Tenon 协议帧，诊断走 stderr。

`[package].files` 是可选的包根相对路径白名单。根 `package.toml` 自动包含；省略 `files` 会交付整个源码目录。本模板单列根目录的公共运行文件和许可证，递归交付 [modules/](modules/) 和 [vendor/](vendor/) 下的全部文件。目录内新增源码或资源无需修改 `files`。没有 glob 或排除规则：从本地目录安装时，隐藏文件、未跟踪文件和缓存也会随这两个目录交付。安装前检查目录内容，不要把凭据或真实数据放入仓库。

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

安装不等于启用或授权。按[安装和授权指南](https://echo-as-record.github.io/docs/eupho/dev/delivery.html)给每个模块分别授予服务许可，并由用户决定是否授权输入或读取记录。随手清单的写入回执不会自动清理；发布前确定数据保留、备份和升级策略。

## 模块怎么启动

以随手清单为例，Tenon 在只读包根执行 `./launch modules/daylist/main.py`。[启动器](launch) 是模板自己的 Shell 脚本，不是 Tenon 的安装钩子。安装时它不会运行。三个模块共用这份脚本，各自使用独立的可写缓存。

1. 入口检查参数和 `TENON_MODULE_CACHE`，根据 `uname -m` 选择[随包 uv](vendor/README.md)。首次使用或缓存中的 uv 校验失败时，先校验压缩包，再解压、核对程序摘要并原子替换缓存中的可执行文件。
2. 在本模块的 `prepare.lock` 保护下执行 `uv sync --locked --no-dev --no-install-project --python 3.14.8`。`venv/`、`uv-cache/`、`python/` 都在该模块的缓存目录内。每次启动都会核对环境，不必每次重新下载。
3. `--prewarm` 到这里就退出。正常启动则用 `exec` 把启动器进程替换成 Python 入口，保留同一 PID 和协议管道。准备阶段从 `/dev/null` 读取、向 stderr 输出，避免消耗初始化帧或把日志写入协议 stdout。

**如果添加第三方 Python 依赖**，除了更新项目清单和锁文件，还要检查启动参数。模板只用标准库，当前的 `-ISB` 包含 `-S`，不会自动加载虚拟环境的 `site-packages`。需要第三方库时去掉 `-S`，并同步调整离线测试的解释器参数，实际从安装目录验证导入。

## 首次启动和预热

支持 Linux x86_64 和 aarch64。需要系统 Shell、常用 GNU 工具、`flock`、`tar` 和 gzip，不需要预装 uv。若没有匹配的 Python，首次准备需要联网。每个模块的 `startup_timeout_ms = 300000` 覆盖环境准备、初始化和就绪，合计 5 分钟。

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

[CI](.github/workflows/check.yml) 保留手动 `workflow_dispatch`；派生仓库不会因推送或 PR 自动执行真实联调。只在审阅并信任待测修订后运行。使用非 root Linux 账号、可用的 Docker 和 `postgres:17-alpine`。按工作流准备受信任的 Eupho Server 源码根目录 `EUPHO` 和 Tenon 可执行文件 `TENON`，无需在 Server 工作树中预装依赖。在模板根目录执行：

```sh
uv python install 3.14.8
"$(uv python find --managed-python 3.14.8)" -ISB tests/live.py --eupho "$EUPHO" --tenon "$TENON"
```

测试在临时实例中让 Tenon 分别 `inspect` 两个源码根，按各自指纹 `install`。从已安装的 Core 包根执行 `./run --prewarm`，再用缓存中的解释器初始化临时实例。只有这一步预热会透传已设置的 `HTTPS_PROXY`。测试核对模板的安装内容，逐模块预热，用独立的 PostgreSQL 容器、回环地址和合成账号验证处理器、应用、授权、跨账号隔离及重启。业务契约对应 Eupho API `dev0-2` 和 Tenon 进程协议 `1.0`，另见[模块验收指南](https://echo-as-record.github.io/docs/eupho/dev/check.html)。

采用 [Apache License 2.0](LICENSE)。再分发时保留相关声明、提供许可证副本并注明修改。
