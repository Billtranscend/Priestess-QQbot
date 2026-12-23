"""/zmd抽卡记录 和 /zmd抽卡记录更新，见 gacha.py。"""

from __future__ import annotations

from nonebot import require

require("nonebot_plugin_localstore")
require("plugins.browser")
require("plugins.skland")

from . import gacha as gacha  # noqa: E402
