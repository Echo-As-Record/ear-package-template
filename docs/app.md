# 用随手清单开发第一个 Ear App

[回到首页](../README.md) · [页面](../app/page.json) · [业务与存储](../app/daylist.py) · [宿主入口](../app/main.py) · [清单](../app/package.toml)

一人一天一张清单。选日期 → 添加两件事 → 调整顺序 → 保存 → 另一台设备读回。清单只属于应用，没有写入 Ear 的公共记录，不读取录音，不联网，不需要模型。它不是个人日报，也不预装到 Core。

## 1. 先在本机试一遍

Linux、Python 3.11+（含标准库 SQLite）、GNU `env`，在仓库根执行。无需账号、Docker、第三方 Python 包或已有数据库。

```sh
python3 -ISB tools/demo_app.py
python3 -ISB -m unittest discover -s tests -p 'test_app.py' -v
python3 -ISB tools/pack.py --app dist
```

[演示](../tools/demo_app.py)在临时库中新建清单、交换两行顺序、用旧修订尝试覆盖，再重读胜者。看到 `revision-conflict` 是预期结果。此步骤验证真实业务函数，**不是**图形界面、用户认证或跨端验收。成品的入口是标准流模块，直接执行不会打开网页。`dist` 必须不存在；默认不传 `--app` 时打包的是另一个独立的处理器。

| 希望改什么 | 改哪里 |
|---|---|
| 包身份、名称、版本 | [应用清单](../app/package.toml)；替换 `example.daylist.main`，不要改 `ear.app` 或 `ear.context` |
| 标题、字段标签、动作文案 | [页面](../app/page.json)；试把“随手清单”改成“练习计划”，“事项”改成“练习内容” |
| 条目结构、校验与保存逻辑 | [业务模块](../app/daylist.py) 的 `validate_items`、`execute`，同步修改页面中的读写绑定、既有数据迁移和测试 |
| 业务服务或方法名 | 统一修改 `calls` 中的业务服务和方法；[入口](../app/main.py) 从中生成导出表，按槽位分发，不靠应用名猜测 |
| 进程实现或语言 | 保留双向服务契约，更新 `command`、[打包白名单](../tools/pack.py)与测试；Python 和这种目录结构都不是协议要求 |

建议先用新身份试改文案，再改数据结构。身份相同不等于能随意改变已存字段；变更结构时必须规划本应用的数据库迁移，不能把读不懂的数据当作空白新稿。

## 2. 应用与宿主如何分工

[Server 的应用指南](https://github.com/Echo-As-Record/Echo-As-Record/blob/549363f1e9417bdc82574e81098bfef4cb159bf1/docs/development/apps.md)和 [HTTP 契约](https://github.com/Echo-As-Record/Echo-As-Record/blob/549363f1e9417bdc82574e81098bfef4cb159bf1/API-Standard.md#功能模块与应用)是接口依据。本例使用已实现的 `dated_list`，不依赖 WebView、客户端插件或动态脚本。

1. App 提供 `ear.app` 1.0，依赖 `ear.context` 2.0。`describe({})` 返回默认页、业务导出和空的权限/外发范围。资源与程序一起交付；客户端按 `requires` 判断支持情况。两端可分别渲染日历和列表，不硬编码模块 ID 或方法名。
2. 用户在应用目录添加应用，额外权限为零。客户端把页面声明的业务方法及参数交给 Core。App 收到的 `call` 只有 `user_context`。它向同一 Core 的绑定反调 `resolve`，携带原请求的 `parent_id`。用户凭据不进入模块，App 不连接 Core 的数据库。
3. 只信任 `resolve` 的 `subject` 分区和核实过的业务路由。入口处理取消与换绑，最多等待 32 个解析回复；短事务串行执行。长任务不能在此循环内计算。换成异步生成应用时要另行实现委派、超时和撤权检查，不能持久化临时句柄。
4. 新版 `app_revision` 是契约内容指纹，不变更内容的重启不必丢弃草稿。它不是账号授权、文档修订或运行凭据。重连时重读目录和授权，过期表单不能沿用；不能确定归属或存在冲突时保留草稿，不自动写回。

## 3. 四个可直接调用的动作

下面是 **应用自己的数据约定**，不是每个 Ear 应用都必须使用的字段名。页面将本地状态映射到业务参数；写入的 `request_id` 由客户端另加。示例不需要 `generate`、`records.read` 或任何外发权限。

| 页面槽位 → 本例方法 | 参数 | 返回的业务对象 |
|---|---|---|
| `index` → `days` | `start_date`、`end_date`，左闭右开，1–31 天 | `{"days":["2026-12-25"]}`，升序且不重复 |
| `load` → `read` | `date` | `{"sheet":null}` 表示没有文档；否则 `sheet` 是下述文档 |
| `save` → `put` | `date`、`id`、`base_revision`、`items`、`request_id` | 直接返回保存后的完整文档，不再包一层 `sheet` |
| `delete` → `remove` | `date`、`id`、`base_revision`、`request_id` | `{"deleted":true}`。删除整张清单，须确认，不是移除应用 |

首次保存使用客户端生成的文档 UUIDv7 和 `base_revision: null`。以后保持文档与条目的 ID，提交上次读取的 `revision`。日期是用户选中的日历日期，不按 UTC 换日。写入完整有序数组，最多 100 项；每项只有唯一的 UUIDv7 `id` 和 1–512 个字符的非空白 `text`。允许保存空清单；它和删除不同。整个调用仍须符合 Core 的请求大小限制。

```json
{
  "id": "019b0000-0000-7000-8000-000000000001",
  "date": "2026-12-25",
  "revision": "771c23e3-0a91-494d-a167-9b5682e45dc3",
  "created_at": "2026-12-25T06:00:00.000000Z",
  "updated_at": "2026-12-25T06:00:00.000000Z",
  "items": [
    {"id":"019b0000-0000-7000-8000-000000000002", "text":"借一把吉他"},
    {"id":"019b0000-0000-7000-8000-000000000003", "text":"打印两份乐谱"}
  ]
}
```

SQLite 位于 Tenon 提供的私有 `data` 目录，不是程序目录。每个操作均按主体隔离。写事务先检查 `(subject, request_id)` 的回执再核对修订，成功后正文与回执一起提交。相同请求重放还原当时响应，并不会覆盖之后的编辑；要看最新内容必须重新读取。同一请求 ID 换参数返回 `409 request-conflict`，旧文档修订返回 `409 revision-conflict`。断线或 `409 policy-conflict` 时结果可能未知，先读回，不换号盲目重发。

回执只保存请求摘要及还原响应所需的元信息，不另存旧清单正文；示例不自动清理回执。撤权或停用不删除私有数据。实际发布前应单独确定备份、回执保留期、用户数据清除和升级策略。不要让两个独立 Core 共用同一应用私有目录。

## 4. 跑真实验收或装入自己的开发实例

**优先自动验收。** 按[环境准备](testing.md#2-本机临时实例)构建固定提交，用 Python 3.14 执行：

```sh
"$EAR/.venv/bin/python" -ISB tests/live.py --app \
  --ear "$EAR" --ear-python "$EAR/.venv/bin/python" \
  --tenon "$HOST/target/release/tenon"
```

脚本只在合成实例中创建两个账号和同一账号的两个独立会话。覆盖用户添加、读回、并发写入、撤权、重启与删除。两个 HTTP 会话不代替 Desktop、Phone 真机确认。

**手工联调。** 以下仅限已经初始化、已安装新版 Core 并配置好 `config_path` 的独立测试运行根。先停宿主，确认 `TEST_ROOT` 绝对路径和 `dist` 是上面审阅过的应用成品。不要在已有用户实例上照抄。使用同一测试账号在不同设备登录，不传递账号令牌给应用作者。

```sh
tenon --root "${TEST_ROOT:?}" inspect "$PWD/dist"
```

人工核对程序、权限、解释器及指纹，将获批的完整 `sha256-v1:…` 值设为 `FINGERPRINT`，不要自动信任不明包。改变身份后同步替换下面的模块名。

```sh
set -eu
host() { tenon --root "${TEST_ROOT:?}" "$@"; }
host install "$PWD/dist" --approve --expected-fingerprint "${FINGERPRINT:?}"
host grant ear.core.main provide ear.context
host grant example.daylist.main consume ear.context
host grant example.daylist.main provide ear.app
host grant ear.core.main consume ear.app
host enable ear.core.main
host enable example.daylist.main
host run
```

客户端选用 `dev0-2`，从 `/modules` 核对应用，使用在线修订向 `PUT /users/me/module-grants/{module_id}` 提交 `enabled=true` 和空权限集合。获取默认页后按 `calls` 组装 `POST /app-calls`。两台设备同时打开同一修订，在 A 修改顺序并保存，B 用旧修订保存应收到冲突并保留草稿；先重读再决定是否合并。在 B 撤销授权，A 应锁定旧页面。重新添加后应能读回之前保存的版本。完整协议调用见[联调驱动](../tests/live.py)。
