"""退出名单：一个 JSON 列表，一个成员写成 o<成员编号>。前面带个 o，就不会和别的数字混起来。"""

from __future__ import annotations

import json
from pathlib import Path

from plugins.shared import write_json


def marked(one: object) -> int | None:
    """名单上的一项是哪个成员；写成别的样子的是 None。"""
    text = str(one)
    return int(text[1:]) if text[:1] == "o" and text[1:].isdecimal() else None


def read(path: Path) -> set[int]:
    """名单上的成员。没有文件就是谁都不在上面；读不了的抛出：当成谁都不在，退出了的人就又上榜了。"""
    if not path.exists():
        return set()
    return {member for one in json.loads(path.read_text("utf-8")) if (member := marked(one)) is not None}


def change(path: Path, member: int, on: bool) -> None:
    """把他写上名单，或者划掉。"""
    members = read(path) | {member} if on else read(path) - {member}
    write_json(path, [f"o{one}" for one in sorted(members)])
