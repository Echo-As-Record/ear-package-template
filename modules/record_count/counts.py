"""按记录开始时间统计 UTC 自然日。一次查询只保留计数、日期和分页位置。"""

import re
from collections import Counter
from datetime import UTC, date, datetime, timedelta

SETTINGS = {
    "type": "object",
    "properties": {
        "by_type": {"type": "boolean", "title": "显示每种记录的条数", "default": False}
    },
    "additionalProperties": False,
}


class Problem(Exception):
    """只向宿主报告固定错误类别。"""


def day(value):
    try:
        parsed = date.fromisoformat(value)
        if parsed.isoformat() == value:
            return parsed
    except (TypeError, ValueError):
        pass
    raise Problem("invalid-input")


class Counts:
    def __init__(self, slot, args, settings):
        if (
            not isinstance(settings, dict)
            or set(settings) != {"by_type"}
            or type(settings["by_type"]) is not bool
            or not isinstance(args, dict)
        ):
            raise Problem("invalid-input")
        self.by_type = settings["by_type"]
        self.slot = slot
        if slot == "index" and set(args) == {"start_date", "end_date"}:
            self.start, self.end = day(args["start_date"]), day(args["end_date"])
        elif slot == "load" and set(args) == {"date"}:
            self.start = day(args["date"])
            if self.start == date.max:
                raise Problem("invalid-input")
            self.end = self.start + timedelta(days=1)
        else:
            raise Problem("invalid-input")
        if not 1 <= (self.end - self.start).days <= 31:
            raise Problem("invalid-input")
        self.days = set()
        self.types = Counter()
        self.total = 0
        self.cursors = set()
        self.query = {
            "start": f"{self.start}T00:00:00Z",
            "end": f"{self.end}T00:00:00Z",
            "time_match": "starts_in",
            "limit": 20,
        }

    def consume(self, page):
        """未到末页返回 None，绝不把失败或缺失页当作零条。"""
        if (
            not isinstance(page, dict)
            or not isinstance(page.get("items"), list)
            or len(page["items"]) > self.query["limit"]
            or "next_cursor" not in page
        ):
            raise Problem("invalid-result")
        for record in page["items"]:
            try:
                stamp = datetime.fromisoformat(record["started_at"])
                kind = record["type"]
                if (
                    stamp.tzinfo is None
                    or not re.fullmatch(r"[a-z][a-z0-9]*(?:_[a-z0-9]+)*", kind)
                    or len(kind) > 64
                ):
                    raise Problem("invalid-result")
                when = stamp.astimezone(UTC).date()
            except (KeyError, TypeError, ValueError, OverflowError):
                raise Problem("invalid-result") from None
            if not self.start <= when < self.end:
                raise Problem("invalid-result")
            if self.slot == "index":
                self.days.add(when.isoformat())
            else:
                self.total += 1
                if self.by_type:
                    self.types[kind] += 1

        cursor = page["next_cursor"]
        if cursor is not None:
            if (
                not isinstance(cursor, str)
                or not 0 < len(cursor) <= 256
                or cursor in self.cursors
            ):
                raise Problem("invalid-result")
            if len(self.cursors) >= 255:
                raise Problem("overloaded")
            self.cursors.add(cursor)
            self.query["cursor"] = cursor
            return None
        if self.slot == "index":
            return {"days": sorted(self.days)}
        items = [{"id": "total", "text": f"记录总数：{self.total}"}]
        items.extend(
            {"id": f"type-{kind}", "text": f"{kind}：{count}"}
            for kind, count in sorted(self.types.items())
        )
        return {"sheet": {"date": self.start.isoformat(), "items": items}}
