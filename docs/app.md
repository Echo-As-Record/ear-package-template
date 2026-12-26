# 用随手清单开发第一个 Ear App

[回到首页](../README.md) · [页面](../modules/daylist/page.json) · [业务与存储](../modules/daylist/daylist.py) · [宿主入口](../modules/daylist/main.py) · [清单](../package.toml)

一人一天一张清单。选日期 → 添加两件事 → 调整顺序 → 保存 → 另一台设备读回。清单只属于应用，没有写入 Ear 的公共记录，不读取录音，不联网，不需要模型。若需要读取本人的公共记录或声明个人设置，请看[每日记录统计](stats.md)。

## 从哪里开始改

按[首页的步骤](../README.md#测试与打包)测试并装配整个软件包。只需随手清单时，可以只启用这个模块。

| 希望改什么 | 改哪里 |
|---|---|
| 包身份、名称、版本 | [应用清单](../package.toml)；替换 `example.samples.daylist`，保留 `ear.app` 2.0 |
| 标题、字段标签、动作文案 | [页面](../modules/daylist/page.json)；试把“随手清单”改成“练习计划”，“事项”改成“练习内容” |
| 条目结构、校验与保存逻辑 | [业务模块](../modules/daylist/daylist.py) 的 `validate_items`、`execute`，同步修改页面中的读写绑定、既有数据迁移和测试 |
| 业务服务或方法名 | 统一修改 `calls` 中的业务服务和方法；[入口](../modules/daylist/main.py) 从中生成导出表，按槽位分发，不靠应用名猜测 |
| 进程实现或语言 | 保留单向调用契约，更新 `command`、[打包白名单](../tools/pack.py)与测试；Python 和这种目录结构都不是协议要求 |

建议先用新身份试改文案，再改数据结构。身份相同不等于能随意改变已存字段；变更结构时必须规划本应用的数据库迁移，不能把读不懂的数据当作空白新稿。

## 应用与宿主如何分工

[Server 的应用指南](https://github.com/Echo-As-Record/Echo-As-Record/blob/2932cb316a3a4157d30d8066cd13e9b9d059af41/docs/development/apps.md)和 [HTTP 契约](https://github.com/Echo-As-Record/Echo-As-Record/blob/2932cb316a3a4157d30d8066cd13e9b9d059af41/API-Standard.md#功能模块与应用)是接口依据。本例使用已实现的 `dated_list`，不依赖 WebView、客户端插件或动态脚本。

随手清单 0.2.0 只提供 `ear.app` 2.0，不依赖其他服务。宿主完成初始化后，Core 调用 `describe({})` 取得页面、导出表和空的权限及外发范围。客户端根据 `requires` 判断能否渲染页面，按 `calls` 组装 `POST /api/dev0-2/app-calls`。

用户启用后，Core 校验会话、授权和应用内容指纹，再通过 Tenon 调用 `ear.app.call`。下例是**模块收到的五个参数**，不是客户端的 HTTP 请求：

```json
{
  "subject": "synthetic-alice",
  "input": {"date": "2026-12-25"},
  "service": "example.daylist",
  "version": "1.0",
  "method": "read"
}
```

- 入口核对宿主提供的 `caller.module=ear.core.main`、非空实例和外层 `ear.app` 2.0。上例的 `example.daylist` 1.0 是页面里的**业务路由**，必须与导出表一致。
- `subject` 是 Core 为此用户和模块选定的不透明私有分区。`input` 只含业务参数，不能自选用户。应用不接收用户令牌或 `user_context`，不反调 Core。只处理短事务，完成后直接回复 `{"status":200,"body":{"sheet":null}}` 这样的业务结果。
- `app_revision` 是应用内容指纹，不是授权或文档修订。重启后内容未变时指纹不变；仍须重新核对在线项、用户授权和业务修订，不能沿用旧授权表单。

## 四个可直接调用的动作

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

SQLite 位于 Tenon 提供的私有 `data` 目录，不是程序目录。每个操作均按主体隔离。写事务先检查 `(subject, request_id)` 的回执再核对修订，成功后正文与回执一起提交。相同请求重放还原当时响应，并不会覆盖之后的编辑；要看最新内容必须重新读取。同一请求 ID 换参数返回 `409 request-conflict`，旧文档修订返回 `409 revision-conflict`。写入断线或超时时结果可能未知，先读回，不换号盲目重发。

回执只保存请求摘要及还原响应所需的元信息，不另存旧清单正文；示例不自动清理回执。撤权或停用不删除私有数据。实际发布前应单独确定备份、回执保留期、用户数据清除和升级策略。不要让两个独立 Core 共用同一应用私有目录。

## 核对跨端行为

按[自动化验收](testing.md#本机临时实例)运行 `tests/live.py`，或按[交付手册](delivery.md)在隔离实例中安装软件包。两端用同一测试账号打开相同修订：A 调整顺序并保存，B 用旧修订保存应收到冲突并保留草稿。B 撤权后 A 应锁定旧页面；重新启用可读回之前保存的版本。两个合成 HTTP 会话不代替 Desktop、Phone 真机确认。
