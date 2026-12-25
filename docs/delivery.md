# 从作者包到用户授权

[返回首页](../README.md) · [清单说明](package.md) · [自动化验收](testing.md)

首次体验优先跑[隔离验收](testing.md#本机临时实例)。以下仅供可信、停写的独立开发环境手工联调：已装好兼容的 Core，`config_path` 指向同一测试实例的配置，宿主已停止。不要在已有用户实例上照抄。

## 审阅并安装一个包

在仓库根任选一个装配命令，输出目录必须不存在。应用用 `python3 -ISB tools/pack.py --app dist`，处理器用 `python3 -ISB tools/pack.py dist`。不要直接安装仓库根目录。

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

在同一终端只执行所装角色的一组命令。改名时替换模块 ID，保留标准服务名。

**[随手清单](app.md)**：Core 直接调用 `ear.app` 2.0。只需这两个许可。

```sh
module=example.daylist.main
host grant "$module" provide ear.app
host grant ear.core.main consume ear.app
```

**[文本计数](processor.md)**：Core 派单，处理器还需反向读取原件并提交结果。

```sh
module=example.text_count.main
host grant "$module" provide ear.processor
host grant ear.core.main consume ear.processor
host grant ear.core.main provide ear.task_context
host grant "$module" consume ear.task_context
```

启用 Core 和所选模块，启动宿主：

```sh
host enable ear.core.main
host enable "${module:?}"
host run
```

## 由用户确认

客户端先核对 `/info` 的实例身份、`normal` 模式与 `dev0-2` 版本。以下路径省略 `/api/dev0-2`，令牌只交给 Core。

1. `GET /modules` 读取已通过准入的在线模块。按 `id` 和 `role` 核对目标，将最新 `policy_revision` 填入 `PUT /users/me/module-grants/{module_id}` 的 `base_policy_revision`。用户同意后再提交。
2. 清单应用另传 `enabled=true`、`granted_permissions=[]`，不需要其他权限。处理器则只另传 `confirm_inputs=true`，确认全部当前输入条件，仅自动处理此后首次收到的匹配原件，不补扫历史。
3. `GET /users/me/module-grants` 查看本人仍保留的授权，含离线项。撤销用**授权列表**的修订调用 `DELETE /users/me/module-grants/{module_id}?base_policy_revision=…`，成功返回 `204`。两种修订不可互换，冲突时先重读。

宿主停用、升级或卸载不等于用户撤权。服务恢复不能自动扩大授权或重放旧任务。变更前核对备份和恢复路径；结果未知时先查实际状态，不盲目重发。
