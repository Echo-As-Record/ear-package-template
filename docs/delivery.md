# 处理器：从作者包到用户授权

本页仅限根目录的处理器。应用使用不同的服务许可，见[应用安装](app.md)。

[返回首页](../README.md) · [清单说明](package.md) · [自动化验收](testing.md)

以下仅用于可信、隔离、停写的测试环境。首次体验优先用[联调脚本](../tests/live.py)，它会准备自己的 Core 和测试库。本页假定测试 Core 已安装，`config_path` 指向同一实例的配置，`TEST_ROOT` 为专用 Tenon 根目录。

## 1. 构建与审阅

```sh
python3 -ISB tools/pack.py dist
tenon --root "${TEST_ROOT:?}" inspect "$PWD/dist"
```

检查包内只有清单和可执行入口，核对源码、版本、依赖、解释器及权限，另附许可证和发布材料。`inspect` 不启动模块，也不授权。管理员审阅完成后，将输出 `fingerprint=sha256-v1:…` 中等号右边的完整值保存为 `FINGERPRINT`。指纹确认安装的是这份内容，不能替代发布者认证或代码审阅。

## 2. 按指纹安装，授予双向服务许可

```sh
set -eu
: "${TEST_ROOT:?}" "${FINGERPRINT:?}"
tenon --root "$TEST_ROOT" install "$PWD/dist" --approve --expected-fingerprint "$FINGERPRINT"
tenon --root "$TEST_ROOT" grant ear.core.main provide ear.task_context
tenon --root "$TEST_ROOT" grant example.text_count.main consume ear.task_context
tenon --root "$TEST_ROOT" grant example.text_count.main provide ear.processor
tenon --root "$TEST_ROOT" grant ear.core.main consume ear.processor
tenon --root "$TEST_ROOT" enable ear.core.main
tenon --root "$TEST_ROOT" enable example.text_count.main
tenon --root "$TEST_ROOT" run
```

改过模块身份时替换 `example.text_count.main`，保留服务名。Core 自动发现绑定并调用 `describe`，无须另行登记、生成证明文件或改写依赖。指纹不匹配时停止安装，重新审阅；不要自动接受新值。

## 3. 由用户确认输入范围

以下请求由已登录的测试客户端发出，用户令牌不交给模块。

1. `GET /api/dev0-2/modules` 只列出在线且通过准入的模块。按 `id` 找到处理器，默认 `granted_inputs=[]`。向用户展示全部输入条件。
2. 用户同意后，向 `PUT /api/dev0-2/users/me/module-grants/{id}` 提交 `{"base_policy_revision":"在线项的 policy_revision","confirm_inputs":true}`。仅此后首次收到的匹配原件会自动派单，不补扫历史。
3. `GET /api/dev0-2/users/me/module-grants` 返回本人仍保留的 `grants`，包含离线项。使用**授权列表**中的修订调用 `DELETE /api/dev0-2/users/me/module-grants/{id}?base_policy_revision=…`，成功返回 `204`。两种修订不能互换；冲突时重新读取并由用户确认。

停用、升级或卸载模块不等于用户撤权。失联后不把上一轮任务改投新实例；同身份重新接入不得借升级扩大授权。不删除原件、历史记录或已登记格式。变更前确认备份和恢复路径，结果未知时先核对实际状态，不盲目重放。
