"""统计 UTF-8 文本笔记的字符数。"""

MAX_INPUT = 128 * 1024  # 示例业务限额，非传输层分块大小。
DESCRIPTION = {
    "inputs": [
        {"type": "text_note", "unformatted": True, "media_types": ["text/plain"]}
    ],
    "outputs": [{"type": "character_count", "evidence": "computed"}],
    "formats": [],
}


class Rejected(Exception):
    """不适用的输入。只附带可以公开的原因和说明。"""


def check_input(source: dict) -> None:
    if (
        source["type"] != "text_note"
        or source["format"] is not None
        or source["media_type"] != "text/plain"
    ):
        raise Rejected("invalid-input", "仅支持无格式的纯文本笔记。")
    if source["file_size_bytes"] > MAX_INPUT:
        raise Rejected("input-too-large", "文本超过 128 KiB 上限。")


def process(data: bytes, source: dict) -> list[dict]:
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise Rejected("invalid-input", "文本不是有效的 UTF-8。") from None
    if not text:
        return []  # 正常处理但没有产出；仍须随 complete 提交完整输入回执。
    return [
        {
            "type": "character_count",
            "evidence": "computed",
            "started_at": source["started_at"],
            "ended_at": source["ended_at"],
            "content": f"字符数：{len(text)}",
        }
    ]
