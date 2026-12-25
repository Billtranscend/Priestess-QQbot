"""封禁名单：这些人的消息、按钮、通知，我都当没收到。

文件是一个 JSON 列表，写着他们的 openid，改了不用重启；拿掉一项就放出来了。
"""

from __future__ import annotations

import json
from collections.abc import Iterable

from loguru import logger

from .paths import data_dir
from .qq.events import OPENID_LENGTH

FILE = data_dir("official_bridge") / "blocked.json"
_read: tuple[float, frozenset[str]] = (-1.0, frozenset())  # 文件是什么时候改的，那时读到了谁


def _on_disk() -> frozenset[str]:
    return frozenset(map(str, json.loads(FILE.read_text("utf-8"))))


def everybody() -> frozenset[str]:
    """名单上的人。没有文件是空的；改过才重读，读坏了沿用上一次读到的（只记一次警告）。"""
    global _read
    try:
        changed = FILE.stat().st_mtime
    except OSError:
        return frozenset()
    if changed != _read[0]:
        try:
            _read = changed, _on_disk()
            if wrong := sum(len(one) != OPENID_LENGTH for one in _read[1]):  # 手写了 QQ 号的，以为封上了，其实没有
                logger.warning(f"Blocked people: {wrong} entries on the list are no OpenID and stop nobody")
        except (OSError, ValueError, TypeError) as e:
            logger.warning(f"Blocked people: the list is unreadable ({type(e).__name__}): the last good one stays in use")
            _read = changed, _read[1]
    return _read[1]


def is_blocked(person: str) -> bool:
    return person in everybody()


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
    new = FILE.with_name(f".{FILE.name}.tmp")  # 先写临时文件再整个替换，600
    new.write_text(json.dumps(sorted(now)), "utf-8")
    new.chmod(0o600)
    new.replace(FILE)
    # 解封要从文件里手删他的那几项：日志留下后四位，认得出是哪几条
    logger.info(f"Blocked people: added {', '.join(f'...{one[-4:]}' for one in sorted(now - before))}")
