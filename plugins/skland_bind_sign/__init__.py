"""森空岛账号的绑定和解绑。

一个成员（一个 QQ）可以绑定多个森空岛账号：

  /skl绑定       首次绑定：扫码 -> 绑定成功，不用确认。
                 已经绑定且登录仍有效：不发二维码。如果查抽卡记录用的鹰角登录已过期，
                 就给出二维码，成员用同一个账号重新扫码即可续期，所有记录都保留。
  /skl添加账号   已绑定的成员再加一个森空岛账号：扫码 -> 角色列表 -> 回复「确认」。
  /skl解绑       选账号 -> 回复「确认」。

二维码在群里也私聊发给本人（chat.py）。保存绑定之后，首次绑定和新加的账号在后台签到一次、更新一次卫戍榜成绩
（followups.py）；两款游戏的抽卡记录都马上排队拉取，都有结果后告诉成员，在那之前请他稍等（reports.py）。
"""

from __future__ import annotations

from nonebot import require
from nonebot.plugin import PluginMetadata

for name in ("nonebot_plugin_localstore", "nonebot_plugin_orm", "nonebot_plugin_waiter",
             "plugins.skland", "plugins.skland_auto_gacha", "plugins.skland_ark_gacha"):
    require(name)

from . import commands as commands
from .reports import still_syncing as still_syncing

__plugin_meta__ = PluginMetadata(
    name="Skland binding",
    description="扫码绑定森空岛账号、解绑，以及绑定后的自动签到、卫戍榜更新和抽卡同步通知。",
    usage="/skl绑定　/skl添加账号　/skl解绑",
    type="application",
)
