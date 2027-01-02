"""群里开没开「机器人主动在群聊内发言」。

关着的群绝不试着发：平台对一再发不出去的机器人会停掉接口。刚进的群问一次；群主一开一关平台都会告诉我们，记着就行；
重启时漏掉的，每天查群的时候补问一次，成员自己发要看开关的指令时也问一次。
"""

from __future__ import annotations

from collections import Counter
from typing import Protocol

from loguru import logger

from .api import Chat, Platform, PlatformError


class Marks(Protocol):
    """记在群的记录里、重启不丢的标记。"""

    def muted(self, group: str) -> bool: ...

    def mute(self, group: str, muted: bool) -> None: ...

    def meta(self, key: str) -> str | None: ...

    def set_meta(self, key: str, value: str) -> None: ...


class Switch:
    def __init__(self, platform: Platform, marks: Marks) -> None:
        self.platform, self.marks = platform, marks
        self._news: Counter[str] = Counter()  # 每个群的事件和拒收来过几次：问平台的时候又来了新的，那个回答就不算了

    def allows(self, chat: Chat) -> bool:
        return chat.kind != "group" or not self.marks.muted(chat.id)

    def version(self, chat: Chat) -> int:
        return self._news[chat.id]

    def set(self, chat: Chat, allowed: bool, why: str, *, since: int | None = None) -> None:
        """请求发出后又有了新消息，旧回答不能改开关。"""
        if since is not None and since != self.version(chat):
            return
        self._news[chat.id] += 1
        if chat.kind == "group" and self.allows(chat) != allowed:
            self.marks.mute(chat.id, not allowed)
            logger.info(f"Switch: unprompted messages {'allowed' if allowed else 'refused'} ({why})")

    async def ask(self, chat: Chat) -> bool | None:
        """现在问平台一次，顺便记下；问不到是 None。"""
        news = self.version(chat)
        try:
            allowed = await self.platform.takes_unprompted(chat.id)
        except PlatformError as e:
            logger.info(f"Switch: bot_state not read ({type(e).__name__})")
            return None
        self.set(chat, allowed, "asked", since=news)
        return self.allows(chat)
