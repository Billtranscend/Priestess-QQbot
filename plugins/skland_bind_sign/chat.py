"""一次绑定的回答发到哪里：二维码、之后的每一句，以及撤回二维码。"""

from __future__ import annotations

import contextlib

from nonebot import logger
from nonebot.adapters.onebot.v11 import ActionFailed, Bot, GroupMessageEvent, Message, MessageEvent, MessageSegment

from . import reports

SCAN = "请使用森空岛 App 扫描二维码绑定账号\n二维码只能由发指令的本人扫码，有效时间约两分钟"
QR_IN_PRIVATE = "二维码已私聊发给你，请到和我的私聊里扫码"
QR_ADD_FRIEND = "\n加我为好友后，下次二维码会私聊发给你，别人看不到"


class Chat:
    """群里发的指令：二维码私聊发给本人，群里只说一句。/skl绑定 之后的回答也都私聊；/skl添加账号 只有二维码私聊，
    角色列表和「确认」留在群里。不是好友，或者私聊发不出去，就都发在群里，二维码下面加一句加好友的提示。
    """

    def __init__(self, bot: Bot, event: MessageEvent, owner_id: int, *, adding: bool) -> None:
        self.bot, self.event, self.owner_id, self.adding = bot, event, owner_id, adding
        self.private = False  # 群里发的指令，接下来的回答走私聊

    async def send_qr(self, image: bytes) -> int | None:
        """发二维码，返回撤回时要用的消息 id。"""
        message = MessageSegment.text(SCAN) + MessageSegment.image(image)
        if isinstance(self.event, GroupMessageEvent):
            if await self._is_friend() is not False and (sent := await self._privately(message)) is not None:
                self.private = not self.adding
                await self._point_to_private()
                return sent.get("message_id")
            message += QR_ADD_FRIEND
        sent = await self.bot.send(self.event, message, at_sender=True, reply_message=True)
        return sent.get("message_id")

    async def say(self, text: str) -> None:
        message = Message(MessageSegment.text(text))
        if self.private and await self._privately(message) is not None:
            return
        if self.private:
            self.private = False
            with contextlib.suppress(OSError):
                reports.report_in_group(self.owner_id)
        await self.bot.send(self.event, message, at_sender=True)

    async def recall(self, message_id: int | None) -> None:
        """撤回二维码。撤不了也接着绑定：平台只让撤约两分钟内的消息，而那时二维码已经扫过或者过期了。"""
        if message_id is None:
            return
        try:
            await self.bot.delete_msg(message_id=message_id)
        except Exception as e:
            logger.warning(f"Skland binding: the QR code was not recalled ({type(e).__name__})")

    async def _is_friend(self) -> bool | None:
        """好友名单里有没有他：没有的话私聊注定发不出去，不用试。取不到名单时是 None，照样先试私聊。"""
        try:
            friends = await self.bot.get_friend_list()
        except Exception as e:
            logger.warning(f"Skland binding: friend list unavailable ({type(e).__name__}); trying privately")
            return None
        return any(str(friend.get("user_id")) == str(self.event.user_id) for friend in friends)

    async def _privately(self, message: Message) -> dict | None:
        """私聊发给本人，发不出去是 None。"""
        try:
            return await self.bot.send_private_msg(user_id=self.event.user_id, message=message) or {}
        except Exception as e:
            why = e.info.get("retcode") if isinstance(e, ActionFailed) else type(e).__name__
            logger.info(f"Skland binding: private reply not delivered ({why}); answered in the group")
            return None

    async def _point_to_private(self) -> None:
        try:
            await self.bot.send(self.event, QR_IN_PRIVATE, at_sender=True)
        except Exception as e:
            logger.warning(f"Skland binding: the group was not told the QR code went privately ({type(e).__name__})")
