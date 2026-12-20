"""明日方舟干员资料卡。直接发名字或用 /干员 跨游戏查找，/mrfz干员 只查明日方舟。"""

from __future__ import annotations

from nonebot import require

require("nonebot_plugin_skland")
require("nonebot_plugin_apscheduler")
require("nonebot_plugin_htmlrender")
require("nonebot_plugin_localstore")

from . import commands
