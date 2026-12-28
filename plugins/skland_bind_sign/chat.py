"""一次绑定的回答发到哪里：二维码、之后的每一句，以及撤回二维码。"""

from __future__ import annotations

import contextlib
import time
from collections.abc import Set
from typing import NoReturn

from priestess import Message, answer, bot, finish, logger, whisper
from priestess.qq.api import PlatformError
from priestess.qq.content import Content
from priestess.qq.outbox import NotSent, Sent

from . import reports

SCAN = "请使用森空岛 App 扫描二维码绑定账号\n二维码只能由发指令的本人扫码，有效时间约两分钟"
QR_IN_PRIVATE = "二维码已私聊发给你，请到和我的私聊里扫码"
ADD_ME_FIRST = "为了你的账号安全，二维码只在私聊里发。请点我的头像加我为好友，加上后我马上私聊发给你；没收到的话，私聊我发 {command}"
ASK_IN_PRIVATE = "二维码私聊发不过去，请直接私聊我发 {command}"  # 已经是好友的

REMEMBERED = 86400  # 秒：请他去加好友以后，这么久之内加上的都接着办

_sent_away: dict[str, tuple[float, str]] = {}  # 在群里要绑定、被请去加好友的人（openid）→ 什么时候（time.monotonic），发的哪条指令


def asked_before(person: str) -> str | None:
    """他来加好友，是不是因为在群里要绑定被请来的：是的话给出那条指令，只给一次。"""
    at, command = _sent_away.pop(person, (float("-inf"), ""))
    if (waited := time.monotonic() - at) > REMEMBERED:
        return None
    logger.info(f"Skland binding: somebody sent away from a group has added me after {waited:.0f} s, going on")
    return command


class Chat:
    """群里发的指令：二维码私聊发给本人，群里只说一句。/skl绑定 之后的回答也都私聊；/skl添加账号 只有二维码私聊，
    角色列表和「确认」留在群里。

    二维码绝不发在群里：谁看到了都可能抢先用它拿到成员的登录。不是好友的请他加好友，加上了接着办（asked_before）；
    是好友却私聊发不出去的，请他私聊来发指令。
    """

    def __init__(self, asked: Message, owner_id: int, *, adding: bool, due: Set[str | None] = frozenset()) -> None:
        self.asked, self.owner_id, self.adding = asked, owner_id, adding
        self.due = due  # 发二维码之前查出来要重新扫码的账号（森空岛的用户 id）
        self.person = asked.sender.id
        self.private = False  # 群里发的指令，接下来的回答走私聊

    async def only_friends(self) -> None:
        """群里发的指令，他又不是好友：私聊注定发不出去，不用去要二维码，说一句就结束。"""
        if self.asked.in_group and not bot.people.is_friend(self.person):
            self._remember()
            await self._end(ADD_ME_FIRST)

    def _remember(self) -> None:
        now = time.monotonic()
        for person in [person for person, (at, _) in _sent_away.items() if now - at > REMEMBERED]:
            del _sent_away[person]
        _sent_away[self.person] = now, self._command

    async def send_qr(self, image: bytes) -> Sent:
        """发二维码；返回的留着撤回。私聊发不出去就说一句，到此为止。"""
        parts = [SCAN, image]
        if not self.asked.in_group:
            return await answer(parts, reply_to=True)
        if (sent := await self._privately(parts)) is None:
            await self._end(ASK_IN_PRIVATE)
        self.private = not self.adding
        await self._point_to_private()
        return sent

    async def say(self, text: str) -> None:
        if self.private and await self._privately(text) is not None:
            return
        if self.private:
            self.private = False
            with contextlib.suppress(OSError):
                reports.report_in_group(self.owner_id)
        await answer(text, at_sender=True)

    async def recall(self, sent: Sent) -> None:
        """撤回二维码。撤不了也接着绑定：平台只让撤约两分钟内的消息，而那时二维码已经扫过或者过期了。"""
        try:
            await bot.outbox.recall(sent)
        except PlatformError as e:
            logger.warning(f"Skland binding: the QR code was not recalled ({e})")

    @property
    def _command(self) -> str:
        return "/skl添加账号" if self.adding else "/skl绑定"

    async def _end(self, text: str) -> NoReturn:
        await finish(text.format(command=self._command), at_sender=True)

    async def _privately(self, content: Content) -> Sent | None:
        """私聊发给本人，发不出去是 None。"""
        try:
            return await whisper(self.person, content)
        except NotSent as e:
            if e.unclear:  # 没等到平台的回答，多半已经到了
                return e.sent
            logger.info(f"Skland binding: private reply not delivered ({e})")
            return None

    async def _point_to_private(self) -> None:
        try:
            await answer(QR_IN_PRIVATE, at_sender=True)
        except NotSent as e:
            logger.warning(f"Skland binding: the group was not told the QR code went privately ({e})")
