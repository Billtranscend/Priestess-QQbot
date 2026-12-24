"""封禁名单：这些人的消息、按钮、通知，我都当没收到。

文件是一个 JSON 列表，改了不用重启；一个人只写一项，拿掉那一项就放出来了。认人用 openid；写着号码的，读的时候查出他的
openid（openid_of）。
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable

from loguru import logger

from .paths import data_dir

FILE = data_dir("official_bridge") / "blocked.json"
openid_of: Callable[[int], str | None] = lambda number: None  # 名单上的号码是谁；不认识的是 None
_read: tuple[float, frozenset[str]] = (-1.0, frozenset())  # 文件是什么时候改的，那时读到了谁


def _on_disk() -> frozenset[str]:
    return frozenset(map(str, json.loads(FILE.read_text("utf-8"))))


def everybody() -> frozenset[str]:
    """名单上的每一项，按号码写的还有他的 openid。没有文件是空的；改过才重读，读坏了沿用上一次读到的（只记一次警告）。"""
    global _read
    try:
        changed = FILE.stat().st_mtime
    except OSError:
        return frozenset()
    if changed != _read[0]:
        try:
            listed = _on_disk()
            openids = (openid_of(int(one)) for one in listed if one.isdigit() and len(one) < 19)  # 再长的不是号码，也查不了
            _read = changed, listed.union(filter(None, openids))
        except (OSError, ValueError, TypeError) as e:
            logger.warning(f"Blocked people: the list is unreadable ({type(e).__name__}): the last good one stays in use")
            _read = changed, _read[1]
    return _read[1]


def is_blocked(person: str) -> bool:
    return person in everybody()


def block(people: Iterable[str]) -> None:
    """加进名单（先写临时文件再整个替换，600）。

    名单读坏了抛出，不覆盖：沿用着的上一份在重启后是空的，写回去等于把原来封的人都放出来。"""
    try:
        before = _on_disk() if FILE.exists() else frozenset()
    except (OSError, ValueError, TypeError) as e:
        logger.error(f"Blocked people: the list is unreadable ({type(e).__name__}): nobody was added to it")
        raise
    if (now := before.union(people)) == before:
        return
    new = FILE.with_name(f".{FILE.name}.tmp")
    new.write_text(json.dumps(sorted(now)), "utf-8")
    new.chmod(0o600)
    new.replace(FILE)
