# Processor：一份原件，一次尝试

[返回首页](../README.md) · [参考实现](../main.py) · [协议测试](../tests/test_package.py)

## 先声明业务能力

Core 向获准的 `ear.processor` 1.0 绑定调用 `describe({})`。参数必须为空对象，无票据。返回值只有三个必填数组：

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

```text
Tenon → 模块   tenon.initialize；模块回复 {}，再发 tenon.ready 等应答
Core  → 模块   describe({})，核验通过后才可能派单
Core  → 模块   start({ticket})
模块  → Core   accept({ticket})，这次 tenon.call 携带 parent_id
Core  → 模块   返回 handle 和本次原件元数据
模块  → Core   回复 start：{accepted:true}，父调用结束
模块  → Core   非空且适用时 next({handle,offset:0})，从窗口读取字节
模块  → Core   complete、reject 或 fail 三选一
```

- `tenon.invoke` 的 `caller` 由宿主提供。本例只接受 `ear.core.main`，反向调用只选择当前快照里来自该模块的 2.x 上下文绑定。换绑后不能把旧票据转给新实例。
- `parent_id` 取本次 `start` 的 **invoke 编号**，不放进 `arguments`。`accept` 只传 `ticket`，返回 `handle`、`type`、`format`、`media_type`、`started_at`、`ended_at`、`timezone`、`file_size_bytes`。后续调用只用本次 `handle` 和方法所需字段，不附父编号。
- `next` 返回 `{endpoint,key,size}`。连接 Linux 抽象 Unix 地址 `NUL + endpoint`，发送十六进制解码后的 32 字节密钥，读满指定长度并核对 EOF。空输入不申请窗口。本例限 128 KiB，单窗即可；扩大限额须按实际字节推进偏移并增量计算摘要。

## 选对终态

| 业务结果 | 反向调用 | 任务终态 |
|---|---|---|
| 非空 UTF-8 文本 | `complete({handle,size,sha256,records})` | `succeeded`，一条 `character_count`，如 `字符数：6` |
| 空文件 | 同上，提交空字节的摘要和 `records=[]` | `succeeded`，零条 |
| 超限或编码不支持 | `reject({handle,reason,message})` | `rejected`，无记录，`result_count=null` |
| 业务计算异常 | `fail({handle,reason:"processor-failed"})` | `failed`，无记录 |

`size` 和 `sha256` 描述原件，不是输出。成功必须读完整件；可提前 `verify({handle,size,sha256})`，短任务直接随 `complete` 提交。示例按 Unicode 码点计数，空格、换行也算；时间取自原件。账号、来源、生产者、批次和记录 ID 由 Core 决定。

打回不要求读完整件。`input-too-large` 在开窗前返回，`invalid-input` 可在解码时返回。`reason` 是稳定短码，`message` 为 1–256 字符的单行公开说明，不含原文、路径、凭据或异常栈。打回不重试、不改投。接手或收到回执不等于落库，结果未知时按原批次核对，不能再发另一种终态。

本例仅演示单槽短任务。长计算不能阻塞协议读取，须处理取消、`check({handle})` 与 `heartbeat({handle})`。stdout 只写逐行 UTF-8 JSON-RPC，含 LF 每帧最多 1 MiB；双向请求独立编号。参见 [Tenon 通信协议](https://github.com/Echo-As-Record/tenon-host/blob/f219643ad5ac42f9b418a0eafac7bf1f1f4b4157/docs/protocol/README.md)。
