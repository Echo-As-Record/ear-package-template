# 每日记录统计：读取本人记录

[首页](../README.md) · [清单](../package.toml) · [页面](../modules/record_count/page.json) · [业务](../modules/record_count/counts.py) · [入口](../modules/record_count/main.py) · [离线测试](../tests/test_record_count.py)

`example.samples.record_count` 按开始时间统计 UTC 自然日内的记录数，包含基础记录和处理结果。它不下载原件，不写公共记录，也不保存用户正文。只需要管理私有数据时，请用更简单的[随手清单](app.md)。

## 只读页面

应用提供 `ear.app` 2.0，必须消费 `ear.context` 3.0。`describe({})` 同时声明 `records.read` 和两个方法的 `needs.permissions`。页面要求 `dated_list`、`readonly_list`，没有编辑字段或写入动作；不支持只读能力的客户端不能退回编辑模式。

| 逻辑方法 `example.record_count` 1.0 | 输入 | 结果 |
|---|---|---|
| `days`（`index`） | `start_date`、`end_date`，左闭右开、1–31 天 | `{"days":["2026-12-20"]}`，标记有记录开始的日期 |
| `read`（`load`） | `date`，如 `2026-12-20` | `sheet.date` 和 `sheet.items`。无记录时总数为 0，不等于查询失败 |

## 受控读取

1. [用户启用](delivery.md#由用户确认)不代表已经授予读取能力。缺少 `records.read` 时，Core 在派发前返回 `403 permission-denied`。该权限涵盖本人全部记录及未来新增类型，必须明确告知用户，不能当成只读某一类或某一天的授权。
2. 获准后，Core 在本次 `call` 额外交付 `user_context` 和 `settings`。每页都向当前绑定调用 `read_records({user_context,filter})`，携带原 `tenon.invoke` 编号作为 `parent_id`。应用不接受自选账号、任意筛选器或客户端指定的句柄。
3. 查询用 `time_match=starts_in`，所以一条从 23:50 到次日 00:20 的记录只算入第一天。每页最多 20 条，只读 `started_at` 和 `type`，沿用同一窗口并原样传回 `next_cursor`，直至 `null`。分页不是数据库快照；并发编辑后可重新查询。
4. 每次调用只保留本次句柄、日期、计数和分页位置，结束即释放。撤权使后续受保护读取被拒绝，已准入的一次读取不会被追回。断连、撤权、超时、重复游标或坏页都不能返回半份统计。示例并行上限 8 次，每次最多 256 页，最长 9 秒且不超过调用期限。密集日期的完整记录可能触及回调大小限制。

## 个人设置：显示类型明细

统计应用在 `describe` 的 `settings` 声明 `by_type` 布尔值，默认 `false`。`GET /api/dev0-2/modules` 中该项有 `has_settings:true`。清单应用和文本处理器不声明设置，目录与调用也就没有对应字段。

登录后请求 `GET /api/dev0-2/users/me/module-settings/{module_id}`，读取 `id`、`settings_schema`、`settings` 和 `settings_revision`。用户确认后向同一路径 `PUT`，使用实际设置修订**全量替换**，不使用授权或页面修订：

```json
{"base_settings_revision":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","settings":{"by_type":true}}
```

设置按账号与模块隔离，不会授予记录读取权限。冲突时重读，不自动覆盖。已交付的调用保持原快照，后续读取才会看到新设置。开启后的合成响应：

```json
{"sheet":{"date":"2026-12-20","items":[{"id":"total","text":"记录总数：2"},{"id":"type-base","text":"base：1"},{"id":"type-character_count","text":"character_count：1"}]}}
```
