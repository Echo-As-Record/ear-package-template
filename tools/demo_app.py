"""不接入宿主、不读取现有数据库。演示两个编辑者同时打开同一份清单。"""

import sys
import tempfile
from contextlib import closing
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from daylist import Problem, execute, open_store


def example_id(n):
    # 固定合成向量，兼容没有 uuid7() 的 Python 3.11；真实写入由客户端生成新 ID。
    return f"019b0000-0000-7000-8000-{n:012d}"


def demo(db):
    def call(slot, **args):
        return execute(db, "synthetic-alice", slot, args)

    day = "2026-12-25"
    sheet = {"id": example_id(1), "date": day, "base_revision": None}
    a = {"id": example_id(2), "text": "借一把吉他"}
    b = {"id": example_id(3), "text": "打印两份乐谱"}
    saved = call("save", **sheet, items=[a, b], request_id=example_id(4))
    print("① 保存：", [item["text"] for item in saved["items"]])
    print(
        "② 有清单的日期：",
        call("index", start_date="2026-12-01", end_date="2027-01-01")["days"],
    )
    sheet["base_revision"] = saved["revision"]
    call("save", **sheet, items=[b, a], request_id=example_id(5))
    try:
        call("save", **sheet, items=[a], request_id=example_id(6))
    except Problem as exc:
        if str(exc) != "revision-conflict":
            raise
        print("③ 另一端仍持有旧修订，拒绝覆盖：", exc)
    else:
        raise AssertionError("旧修订不能覆盖最新内容")
    current = call("load", date=day)["sheet"]
    print("④ 重读：", [item["text"] for item in current["items"]])


if __name__ == "__main__":
    with (
        tempfile.TemporaryDirectory() as temp,
        closing(open_store(Path(temp) / "demo.sqlite3")) as db,
    ):
        demo(db)
