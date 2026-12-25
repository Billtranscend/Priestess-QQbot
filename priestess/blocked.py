"""封禁名单：这些人的消息、按钮、通知，我都当没收到。

文件是一个 JSON 列表，改了不用重启；一个人只写一项，拿掉那一项就放出来了。认人用 openid；早先按号码写的，读的时候查出他的
openid，启动时就在文件里换掉（by_openid）。
"""

from __future__ import annotations

import json
from collections.abc import Iterable

from loguru import logger

from . import bot
from .paths import data_dir

FILE = data_dir("official_bridge") / "blocked.json"
_read: tuple[float, frozenset[str]] = (-1.0, frozenset())  # 文件是什么时候改的，那时读到了谁


def _on_disk() -> frozenset[str]:
    return frozenset(map(str, json.loads(FILE.read_text("utf-8"))))


def _openid_of(one: str) -> str | None:
    """名单上按号码写的一项是谁；不是号码、不认识的是 None。"""
    return bot.people.person_of(one) if one.isdigit() and len(one) < 32 else None  # 32 位的是 openid，碰巧全是数字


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
            _read = changed, listed.union(filter(None, map(_openid_of, listed)))
        except (OSError, ValueError, TypeError) as e:
            logger.warning(f"Blocked people: the list is unreadable ({type(e).__name__}): the last good one stays in use")
            _read = changed, _read[1]
    return _read[1]


def is_blocked(person: str) -> bool:
    return person in everybody()


def _write(listed: frozenset[str]) -> None:
    """先写临时文件再整个替换，600。"""
    new = FILE.with_name(f".{FILE.name}.tmp")
    new.write_text(json.dumps(sorted(listed)), "utf-8")
    new.chmod(0o600)
    new.replace(FILE)


def by_openid() -> None:
    """启动时把名单上早先的号码换成 openid：号码以后就没有人记着了。不认识的留着；读不了、写不了就不动，读的时候照样认。"""
    try:
        listed = _on_disk() if FILE.exists() else frozenset()
        if (now := frozenset(_openid_of(one) or one for one in listed)) != listed:
            _write(now)
            logger.info(f"Blocked people: the numbers on the list are openids now, {len(listed)} lines became {len(now)}")
    except (OSError, ValueError, TypeError) as e:
        logger.error(f"Blocked people: the list stays as it is ({type(e).__name__})")


def block(people: Iterable[str]) -> None:
    """加进名单。

    名单读坏了抛出，不覆盖：沿用着的上一份在重启后是空的，写回去等于把原来封的人都放出来。"""
    try:
        before = _on_disk() if FILE.exists() else frozenset()
    except (OSError, ValueError, TypeError) as e:
        logger.error(f"Blocked people: the list is unreadable ({type(e).__name__}): nobody was added to it")
        raise
    if (now := before.union(people)) == before:
        return
    _write(now)
    # 解封要从文件里手删他的那几项：日志留下后四位，认得出是哪几条
    logger.info(f"Blocked people: added {', '.join(f'...{one[-4:]}' for one in sorted(now - before))}")
