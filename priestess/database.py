"""数据库：get_session() 开一个会话，Model 是各张表的基类。

现在都是 nonebot-plugin-orm 的，插件只从这里拿：换成自己的时候，只用改这一个文件。
"""

from __future__ import annotations

from nonebot import require

require("nonebot_plugin_orm")  # 要由 NoneBot 来加载：直接导入的话它不算插件，以后谁再 require 它都会失败

from nonebot_plugin_orm import Model, get_session

__all__ = ["Model", "get_session"]
