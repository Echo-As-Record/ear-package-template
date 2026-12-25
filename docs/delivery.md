# 从作者包到用户授权

[返回首页](../README.md) · [清单说明](package.md) · [自动化验收](testing.md)

首次体验优先跑[隔离验收](testing.md#本机临时实例)。以下仅供可信、停写的独立开发环境手工联调：已装好兼容的 Core，`config_path` 指向同一测试实例的配置，宿主已停止。不要在已有用户实例上照抄。

## 审阅并安装一个包

在仓库根任选[一个装配命令](../README.md)，输出目录必须不存在。可先用 [Core 工具检查成品](testing.md#用-core-检查成品)。不要直接安装仓库根目录。

```sh
tenon --root "${TEST_ROOT:?}" inspect "$PWD/dist"
```

核对实际交付内容、解释器、版本、服务关系和发布材料。`inspect` 不启动模块或授予权限。独立审阅通过后，将 `fingerprint=` 右侧完整的 `sha256-v1:…` 值设为 `FINGERPRINT`。指纹不匹配时重新审阅，不自动接受新值。

```sh
set -eu
host() { tenon --root "${TEST_ROOT:?}" "$@"; }
host install "$PWD/dist" --approve --expected-fingerprint "${FINGERPRINT:?}"
```

## 按角色授予服务许可

每条调用链都要给提供方和消费方分别授权。下例只安装了[每日记录统计](stats.md)：

```sh
module=example.record_count.main
host grant "$module" provide ear.app
host grant ear.core.main consume ear.app
host grant ear.core.main provide ear.context
host grant "$module" consume ear.context
host enable ear.core.main
host enable "$module"
host run
```

其他装配方式按下表替换，不为应用补授未使用的服务。改名时只替换模块 ID，保留服务名。

| 模块 | 模块提供、Core 消费 | Core 提供、模块消费 |
|---|---|---|
| `example.daylist.main` | `ear.app` | 无，不执行上例后两条 `grant` |
| `example.record_count.main` | `ear.app` | `ear.context` |
| `example.text_count.main` | `ear.processor` | `ear.task_context` |

[组合包](package.md#一个包放三个模块)只安装一次。将模块名换成 `example.samples.daylist`、`example.samples.record_count`、`example.samples.text_count`，各自按上表授权并启用；相同的 Core 许可只授一次，全部准备好后再 `host run`。

## 由用户确认

客户端先核对 `/info` 的实例身份、`normal` 模式与 `dev0-2` 版本。以下路径省略 `/api/dev0-2`，令牌只交给 Core。

1. `GET /modules` 读取已通过准入的在线模块。按 `id` 和 `role` 核对目标，将最新 `policy_revision` 填入 `PUT /users/me/module-grants/{module_id}` 的 `base_policy_revision`。用户同意后再提交。
2. 应用另传 `enabled=true` 和完整 `granted_permissions`。清单不需要额外能力，传 `[]`；统计仅在用户明确同意读取本人全部记录后才传 `["records.read"]`。处理器只另传 `confirm_inputs=true`，确认全部当前输入条件，仅自动处理此后首次收到的匹配原件，不补扫历史。
3. `GET /users/me/module-grants` 查看本人仍保留的授权，含离线项。撤销用**授权列表**的修订调用 `DELETE /users/me/module-grants/{module_id}?base_policy_revision=…`，成功返回 `204`。两种修订不可互换，冲突时先重读。

宿主停用、升级或卸载不等于用户撤权。服务恢复不能自动扩大授权或重放旧任务。变更前核对备份和恢复路径；结果未知时先查实际状态，不盲目重发。
