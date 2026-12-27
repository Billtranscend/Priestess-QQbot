"""一次绑定的回答发到哪里：二维码、之后的每一句，以及撤回二维码。"""

from __future__ import annotations

import contextlib
from collections.abc import Set

from priestess import Message, answer, bot, logger, whisper
from priestess.qq.api import PlatformError
from priestess.qq.content import Content
from priestess.qq.outbox import NotSent, Sent

from . import reports

SCAN = "请使用森空岛 App 扫描二维码绑定账号\n二维码只能由发指令的本人扫码，有效时间约两分钟"
QR_IN_PRIVATE = "二维码已私聊发给你，请到和我的私聊里扫码"
QR_ADD_FRIEND = "\n加我为好友后，下次二维码会私聊发给你，别人看不到"


class Chat:
    """群里发的指令：二维码私聊发给本人，群里只说一句。/skl绑定 之后的回答也都私聊；/skl添加账号 只有二维码私聊，
    角色列表和「确认」留在群里。不是好友，或者私聊发不出去，就都发在群里，二维码下面加一句加好友的提示。
    """

    def __init__(self, asked: Message, owner_id: int, *, adding: bool, due: Set[str | None] = frozenset()) -> None:
        self.asked, self.owner_id, self.adding = asked, owner_id, adding
        self.due = due  # 发二维码之前查出来要重新扫码的账号（森空岛的用户 id）
        self.person = asked.sender.id
        self.private = False  # 群里发的指令，接下来的回答走私聊
        self.open_to_all = False  # 二维码贴在群里了，谁都能扫：扫码的不一定是发指令的人

    async def send_qr(self, image: bytes) -> Sent:
        """发二维码；返回的留着撤回。"""
        parts = [SCAN, image]
        if self.asked.in_group:  # 不是好友的话私聊注定发不出去，不用试
            if bot.people.is_friend(self.person) and (sent := await self._privately(parts)) is not None:
                self.private = not self.adding
                await self._point_to_private()
                return sent
            self.open_to_all = True
            parts.append(QR_ADD_FRIEND)
        return await answer(parts, at_sender=True, reply_to=True)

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

    async def _privately(self, content: Content) -> Sent | None:
        """私聊发给本人，发不出去是 None。"""
        try:
            return await whisper(self.person, content)
        except NotSent as e:
            logger.info(f"Skland binding: private reply not delivered ({e}); answered in the group")
            return None

    async def _point_to_private(self) -> None:
        try:
            await answer(QR_IN_PRIVATE, at_sender=True)
        except NotSent as e:
            logger.warning(f"Skland binding: the group was not told the QR code went privately ({e})")
