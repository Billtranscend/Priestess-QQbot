"""桥接各部分共用的东西：配置、编号映射表，和给还没搬的插件用的那个 OneBot 机器人。"""

from __future__ import annotations

from nonebot import get_driver, get_plugin_config, require
from pydantic import BaseModel, ConfigDict, Field

require("nonebot_plugin_localstore")

import nonebot_plugin_localstore as store  # noqa: E402

from priestess.qq.api import API  # noqa: E402

from .bridge import Bridge  # noqa: E402
from .idmap import IdMap  # noqa: E402

class Account(BaseModel):
    """平台上的一个机器人。"""

    model_config = ConfigDict(hide_input_in_errors=True)
    id: str
    secret: str = Field(repr=False)
    intent: dict[str, bool] = {}

    @property
    def intents(self) -> int:
        """订哪些事件：群聊和私聊总是要；群里有人进退（intent 里的 group_members）要平台先开通，没开通就订的话根本连不上。"""
        return 1 << 25 | (1 << 24 if self.intent.get("group_members") else 0)


class Config(BaseModel):
    model_config = ConfigDict(hide_input_in_errors=True)
    qq_bots: list[Account] = []
    qq_api_base: str = API
    official_bridge_self_id: str | None = None
    official_bridge_members_authoritative: bool = False


config = get_plugin_config(Config)
driver = get_driver()
DATA_DIR = store.get_plugin_data_dir()
idmap = IdMap(DATA_DIR / "idmap.sqlite3")
account = config.qq_bots[0] if config.qq_bots else Account(id="0", secret="")
onebot = Bridge(driver, idmap, config.official_bridge_self_id or account.id,
                members_authoritative=config.official_bridge_members_authoritative)
