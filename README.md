# Eupho 空白 WebView 应用模板

从这里开始开发一个安装在 Server 的 App。包 `example.blank` 只交付模块 `example.blank.main`。启动后**页面是空白的**：[主页](web/index.html) 只加载 [boot.js](web/boot.js)，后者只调用 `window.eupho.ready()`。没有按钮、业务方法、处理器、设置、数据权限或业务数据库。

目标是 `eupho.app` 3.0、WebView runtime 1.0 和 HTTP `dev0-3`，需要支持 Pipe 1.0 的 Tenon 和兼容的新 Core。不能用仅支持 `eupho.app` 2.0 的 Core 验收。接口以 Eupho Server 公共契约为准；Python、SDK、打包方式和目录布局都是本模板的选择，不是协议要求。需要旧教程的三模块示例时请用[旧快照 db409b1](https://github.com/eupho-project/eupho-package-template/tree/db409b1af1ca0f43c61317741db582f3a5c0a7dc)。这是独立的新包，不接管旧模块的身份、授权或数据。

## 从哪改起

- [package.toml](package.toml)：先换成自己的命名空间、包名、模块身份和版本。保留 `pipe = true` 与标准服务名。根清单自动交付，`files` 逐个列出其他交付文件。增加静态资源时列出具体的 `web/` 文件，不要包含测试、缓存或凭据。
- [main.py](main.py)：在启动时把清单中的 Web 文件去掉 `web/` 前缀，按名称排序并打包一次。`describe({})` 返回 `frontend.default` 的 `runtime`、`size`、`sha256` 和空 `exports: {}`。空导出不是通配符，`call` 拒绝所有业务方法。以后新增业务时同步修改声明、分发和测试，不要把用户输入当作调用身份。
- Core 创建 `receive` 管道，调用 `get_frontend({entry, pipe_id})`。入口核对 Tenon 提供的 Core 身份、服务和版本，SDK 核对管道和写端。回复 `{accepted: true}` 后异步写入 ZIP 并关闭，超时或中断不重试。无反向依赖，不监听 HTTP。模块的 `tenon.ready` 不代表页面已就绪。

默认 ZIP 为 **300 字节**，SHA-256 为 `f023263ce643a3669c8f9fb2c3c85a433715618ca2690be1cf566617d03701d0`。使用 Store、固定时间和普通文件权限；主页末尾没有换行，脚本末尾有一个 LF。修改页面后摘要自动变化，须更新[进程自检](tests/test_app.py)、[交付检查](tests/test_package.py)和[联调预期](tests/live.py)。

## 本地自检

在 Linux 仓库根使用 Git、uv 0.13.6 和 Python 3.14.8。首次同步可能需要联网，后续测试不依赖 Server、Tenon 进程或数据库。应用和 Core 使用同一 [Tenon Python SDK](https://github.com/eupho-project/tenon-host/tree/96370915c357f82a95ceff36e7044dec2296bc99/sdk/python)，提交固定在 [pyproject.toml](pyproject.toml) 和 [uv.lock](uv.lock)。

```sh
uv sync --locked --no-dev --no-install-project
uv lock --check --offline
bash -n launch
.venv/bin/python -IB -W error -m unittest discover -s tests -v
```

自检使用合成宿主帧、真实 SDK 子进程、Linux 描述符交付和匿名管道，核对启动、归档、拒绝路径、EOF 与退出；另查包白名单、启动器隔离和两种架构的 uv 校验值。不模拟或声称已在客户端执行 WebView。

## 安装与启动

只在受信的独立测试实例上安装。以下 `ROOT` 是实例根的绝对路径；先审阅源码、依赖、清单和 `inspect` 的完整指纹，再设置 `FINGERPRINT`。指纹变化需要重新审阅。安装、Tenon 服务许可、模块启用和用户启用是不同步骤。

```sh
tenon --root "${ROOT:?}" inspect .
# 审核后设置 FINGERPRINT
tenon --root "$ROOT" install . --approve --expected-fingerprint "${FINGERPRINT:?}"
# 已安装兼容 Core 时，按实际身份授予服务许可
tenon --root "$ROOT" grant eupho.core.main consume eupho.app
tenon --root "$ROOT" grant example.blank.main provide eupho.app
tenon --root "$ROOT" enable example.blank.main
```

Tenon 在只读包根执行 [launch](launch)，请保留可执行位。支持 Linux x86_64 / aarch64，需要 Bash、`/proc`、GNU 工具、`flock`、`tar`、gzip 和 Git。启动器校验[随包 uv](vendor/README.md)，在 `TENON_MODULE_CACHE` 内加锁同步，先离线、缺依赖再联网。首次启动含准备最多 5 分钟。准备子进程不继承交付套接字或协议输入，最终 `exec` 保留通道；stdout 只写 Tenon 帧。

如需离线启动，先以运行账号在**已安装的包根**预热，不启动应用：

```sh
cache="${ROOT:?}/cache/example.blank.main"
mkdir -p -m 700 "$cache" && env -i TENON_MODULE_CACHE="$cache" ./launch --prewarm
```

## 隔离联调（可选）

只使用已审阅的兼容 Server **源码根** `EUPHO` 和上述 SDK 同修订的 Tenon **二进制** `TENON`。不要指定已有实例。使用非 root Linux 账号和 Python 3.14.8，从模板仓库根运行：

```sh
python3 -ISB tests/live.py --eupho "${EUPHO:?}" --tenon "${TENON:?}"
```

可将 `TENON_TEST_SOURCE` 设为与 SDK 锁完全相同的受信本地 Tenon Git 检出；脚本校验 HEAD，只在预热子进程内复用该来源。Core 预热可透传 `HTTPS_PROXY`。首次获取解释器、依赖或私有 PostgreSQL 工具可能需要联网和临时磁盘空间。

脚本拒绝旧版 Core，在临时根按指纹安装两包，核对实际交付文件，在回环端口核对实例标记和 `dev0-3`，使用临时管理员开放注册后移除引导凭据。合成账号必须发现唯一的空应用，验证启用前拒绝、无数据权限启用、ZIP 响应头和完整摘要、未导出方法 `404 method-not-exported`、撤销后拒绝、退出无应用私有数据。临时实例随测试清理；页面加载与 Bridge 就绪须另在客户端验收。

[CI](.github/workflows/check.yml) 的普通 PR、`dev` 推送只跑自检。官方仓库 `main` 推送还会用[配套 Core](https://github.com/eupho-project/eupho-server/commit/c8491b8da8374ab55ebd96b7c62a3a9d4b1326c9)自动联调；在 `main` 或 `dev` 手动运行时需提供已审阅的 `core_sha`（40 位小写十六进制）。不跟随 Server 分支或其他 PR。跳过联调不是联调通过。

采用 [Apache License 2.0](LICENSE)。再分发时保留相关声明、提供许可证副本并注明修改。
