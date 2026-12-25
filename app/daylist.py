"""随手清单。只处理已核实的 subject 和页面业务参数，不依赖宿主 SDK 或 Ear 数据库。"""

import hashlib
import json
import sqlite3
from datetime import UTC, date, datetime
from uuid import UUID, uuid4


class Problem(Exception):
    """跨进程只返回固定的公开错误分类。"""


def require(condition):
    if not condition:
        raise Problem("invalid-input")


def day(value):
    require(isinstance(value, str) and len(value) == 10)
    try:
        parsed = date.fromisoformat(value)
    except ValueError:
        raise Problem("invalid-input") from None
    require(parsed.isoformat() == value)
    return parsed


def identity(value):
    require(isinstance(value, str) and len(value) == 36)
    try:
        parsed = UUID(value)
    except ValueError:
        raise Problem("invalid-input") from None
    require(parsed.version == 7 and str(parsed) == value)
    return value


def validate_items(doc_id, items):
    require(isinstance(items, list) and len(items) <= 100)
    seen = {doc_id}
    for item in items:
        require(isinstance(item, dict) and set(item) == {"id", "text"})
        key = identity(item["id"])
        require(key not in seen)
        seen.add(key)
        text = item["text"]
        require(
            isinstance(text, str)
            and text.strip()
            and len(text) <= 512
            and "\0" not in text
        )


def encode(value):
    return json.dumps(
        value,
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def open_store(path):
    db = sqlite3.connect(path, timeout=0.25)
    try:
        db.execute("PRAGMA synchronous=FULL")
        db.execute("PRAGMA secure_delete=ON")
        if db.execute("PRAGMA user_version").fetchone()[0] not in (0, 1):
            raise ValueError("unsupported schema")
        db.executescript("""
            BEGIN IMMEDIATE;
            CREATE TABLE IF NOT EXISTS sheets (
                subject TEXT NOT NULL, day TEXT NOT NULL, id TEXT NOT NULL, body TEXT NOT NULL,
                PRIMARY KEY(subject, day), UNIQUE(subject, id));
            CREATE TABLE IF NOT EXISTS receipts (
                subject TEXT NOT NULL, request TEXT NOT NULL, digest BLOB NOT NULL, result TEXT NOT NULL,
                PRIMARY KEY(subject, request));
            PRAGMA user_version=1;
            COMMIT;
        """)
        return db
    except Exception:
        db.close()
        raise


def _lookup(db, subject, stamp):
    row = db.execute(
        "SELECT body FROM sheets WHERE subject=? AND day=?", (subject, stamp)
    ).fetchone()
    return json.loads(row[0]) if row else None


def execute(db, subject, slot, args):
    """四个动作。subject 只来自 Core.resolve，永远不从 args 读取。"""
    # Core 的分区标识是不透明值，并非客户端文档 ID。
    require(
        isinstance(subject, str) and 0 < len(subject) <= 128 and "\0" not in subject
    )
    require(isinstance(args, dict))
    if slot == "index":
        require(set(args) == {"start_date", "end_date"})
        start, end = day(args["start_date"]), day(args["end_date"])
        require(1 <= (end - start).days <= 31)
        rows = db.execute(
            "SELECT day FROM sheets WHERE subject=? AND day>=? AND day<? ORDER BY day",
            (subject, start.isoformat(), end.isoformat()),
        )
        return {"days": [value for (value,) in rows]}

    stamp = day(args.get("date")).isoformat()
    if slot == "load":
        require(set(args) == {"date"})
        return {"sheet": _lookup(db, subject, stamp)}

    fields = {"date", "id", "base_revision", "request_id"}
    require(slot in ("save", "delete"))
    require(set(args) == (fields | {"items"} if slot == "save" else fields))
    doc_id, request = identity(args["id"]), identity(args["request_id"])
    base = args["base_revision"]
    require(base is None or (isinstance(base, str) and 0 < len(base) <= 128))
    if slot == "save":
        validate_items(doc_id, args["items"])
    else:
        require(base is not None)
    digest = hashlib.sha256(encode([slot, args]).encode()).digest()
    # 先取写锁再查回执、比较修订。写入与回执在同一个事务内提交或回滚。
    with db:
        db.execute("BEGIN IMMEDIATE")
        previous = db.execute(
            "SELECT digest,result FROM receipts WHERE subject=? AND request=?",
            (subject, request),
        ).fetchone()
        if previous:
            if digest != previous[0]:
                raise Problem("request-conflict")
            result = json.loads(previous[1])
            # 不另存一份用户正文；相同请求可由原始参数和回执元信息还原响应。
            return result | {"items": args["items"]} if slot == "save" else result

        old = _lookup(db, subject, stamp)
        if old is not None:
            if old["id"] != doc_id or old["revision"] != base:
                raise Problem("revision-conflict")
        elif (
            base is not None
            or db.execute(
                "SELECT 1 FROM sheets WHERE subject=? AND id=?", (subject, doc_id)
            ).fetchone()
        ):
            raise Problem("revision-conflict")

        if slot == "delete":
            db.execute("DELETE FROM sheets WHERE subject=? AND day=?", (subject, stamp))
            result = {"deleted": True}
            body = result
        else:
            now = (
                datetime.now(UTC)
                .isoformat(timespec="microseconds")
                .replace("+00:00", "Z")
            )
            result = {
                "id": doc_id,
                "date": stamp,
                "revision": str(uuid4()),
                "created_at": old["created_at"] if old else now,
                "updated_at": now,
            }
            body = result | {"items": args["items"]}
            db.execute(
                """INSERT INTO sheets(subject,day,id,body) VALUES(?,?,?,?)
                          ON CONFLICT(subject,day) DO UPDATE SET body=excluded.body""",
                (subject, stamp, doc_id, encode(body)),
            )
        db.execute(
            "INSERT INTO receipts VALUES(?,?,?,?)",
            (subject, request, digest, encode(result)),
        )
        return body
