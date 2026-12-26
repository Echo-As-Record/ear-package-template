# Processor：一份原件，一次尝试

[返回首页](../README.md) · [业务实现](../modules/text_count/processor.py) · [宿主入口](../modules/text_count/main.py) · [协议测试](../tests/test_text_count.py)

## 先声明业务能力

Core 向获准的 `ear.processor` 2.0 绑定调用 `describe({})`。参数必须为空对象，无票据。本例没有个人设置，只返回三个必填数组：

```json
{
  "inputs": [{"type":"text_note", "unformatted":true, "media_types":["text/plain"]}],
  "outputs": [{"type":"character_count", "evidence":"computed"}],
  "formats": []
}
```

输入组之间取并集，同组条件须同时成立。`unformatted=true` 仅匹配 `format=null`，与 `formats` 互斥；省略两者则不限格式。大小和编码不是匹配条件，由接手后的业务判断。

输出按完整 `(type, format, evidence)` 组合校验，不能拆开拼接。纯文本返回 `content`。若改为结构化输出，每个不同的输出格式都须在 `formats` 中且仅在其中定义一次，包含 `name`、`definition` 和 `template`，即使其他处理器已经提供过同名定义。记录提交 `format` 和 `data`，由 Core 渲染。修改定义或模板须换格式名。

## 再接手任务

服务版本、额度和回退按 [Core 任务契约](https://github.com/Echo-As-Record/Echo-As-Record/blob/2932cb316a3a4157d30d8066cd13e9b9d059af41/docs/development/live-tasks.md)核对。

```text
Tenon → 模块   tenon.initialize；模块回复 {}，再发 tenon.ready 等应答
Core  → 模块   describe({})，核验通过后才可能派单
Core  → 模块   start({handle,input})，交付本次句柄和必要元数据
模块  → Core   回复 start：{accepted:true}，父调用结束
模块  → Core   非空且适用时 open({handle})，从一次性连接顺序读取完整原件
模块  → Core   逐条 emit({handle,record})，每次等待 {received:true}
模块  → Core   成功时 complete({handle,size,sha256}) 一次；不适用或故障另走 reject 或 fail
```

- `tenon.invoke` 的 `caller` 由宿主提供。本例只接受 `ear.core.main`，反向调用只选择当前快照里来自该模块的 3.x 上下文绑定。换绑后不能把旧句柄转给新实例。
- `input` 只含 `type`、`format`、`media_type`、`started_at`、`ended_at`、`timezone`、`file_size_bytes`。确认接手后独立回调，只用本次 `handle` 和方法所需字段，不附父编号。账号撤权后，已领取的尝试仍可完成，排队项取消。
- `open` 只调用一次，返回 `{endpoint,key,size}`。检查完整 `size` 与 `input.file_size_bytes` 一致，5 秒内连接 Linux 抽象 Unix 地址 `NUL + endpoint` 并发送十六进制解码后的 32 字节密钥。顺序读满并核对 EOF，不能重开或续读。空输入不开流。本例最多 128 KiB，可一次读完；处理大输入时在同一连接分块读并增量计算摘要。

## 选对终态

| 业务结果 | 反向调用 | 任务终态 |
|---|---|---|
| 非空 UTF-8 文本 | `emit` 一次，收到回执后 `complete` | `succeeded`，一条 `character_count`，如 `字符数：6` |
| 空文件 | 不调用 `emit`，直接用空字节的摘要和长度 0 调用 `complete` | `succeeded`，零条 |
| 超限或编码不支持 | `reject({handle,reason,message})` | `rejected`，无记录，`result_count=null` |
| 业务计算异常 | `fail({handle,reason:"processor-failed"})` | `failed`，无记录 |

`emit` 每次只交付一条候选，共 0–4096 条。必须按顺序等待每条 `{"received":true}`，不能并发提交、重发或跳过失败的候选。`complete` 同样等待回执，只带 `handle`、原件字节数 `size` 和完整原件的 `sha256`。Core 完成输入核验后才会把全部结果与成功状态一起发布。通信失败、回执不符或失联时停止发送，不能再补交另一种终态。

示例按 Unicode 码点计数，空格、换行也算；时间取自原件。账号、来源、生产者、批次和记录 ID 由 Core 决定。若另行声明[个人设置](stats.md#个人设置显示类型明细)，Core 在 `start` 顶层附上本次 `settings` 快照；未声明的模块不接收该字段。

打回不要求读完整件。`input-too-large` 在开流前返回，`invalid-input` 可在解码时返回。`reason` 是稳定短码，`message` 为 1–256 字符的单行公开说明，不含原文、路径、凭据或异常栈。打回不重试、不改投。接手或收到回执不等于落库，结果未知时按原批次核对，不能再发另一种终态。

本例仅演示单槽短任务。长计算不能阻塞协议读取，应处理停机、换绑和算法超时。任务从领取起最多 30 分钟，无心跳、不可续期。stdout 只写逐行 UTF-8 JSON-RPC，含 LF 每帧最多 1 MiB；双向请求独立编号。参见 [Tenon 通信协议](https://github.com/Echo-As-Record/tenon-host/blob/f219643ad5ac42f9b418a0eafac7bf1f1f4b4157/docs/protocol/README.md)。
