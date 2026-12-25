"""设置：写在工作目录的 .env 和 .env.<ENVIRONMENT>（默认 .env.prod）里，两边都有的听后一个，环境变量又在它们前面。

名字和写法沿用以前的，部署过的不用改。值按 JSON 读，读不成就是一段文字。文件里别的名字不管。
"""

from __future__ import annotations

import json
import os
from typing import Any

from dotenv import dotenv_values
from pydantic import BaseModel, ConfigDict, Field

from .qq.api import API

ONCE = ("sqlalchemy_", "alembic_", "localstore_")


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


class Settings(BaseModel):
    model_config = ConfigDict(hide_input_in_errors=True, coerce_numbers_to_str=True)

    qq_bots: list[Account] = []
    qq_api_base: str = API
    superusers: set[str] = Field(default=set(), repr=False)  # 机器人归谁管
    nickname: set[str] = set()  # 除了平台上的昵称，成员还会怎么叫它
    help_bot_name: str = "机器人"  # 帮助图里写的名字
    sqlalchemy_database_url: str = Field(default="", repr=False)  # 空的是 data/ 下的 SQLite
    sqlalchemy_engine_options: dict[str, Any] = {}
    log_level: str | int = "INFO"
    gc_tuning: bool = True


def read() -> Settings:
    found = _written()
    written = {name: found[name] for name in Settings.model_fields if found.get(name, "").strip()}  # 只有空白的当作没写
    return Settings(**{name: _value(text) for name, text in written.items()})


def unread() -> list[str]:
    """写着、这里却不认的数据库和数据目录的设置：早先用的包认得它们，以为还管用的话，打开的会是另一个库。"""
    return sorted(name.upper() for name in _written() if name.startswith(ONCE) and name not in {*Settings.model_fields, "localstore_use_cwd"})


def _written() -> dict[str, str]:
    found = _file(".env")
    place = os.environ.get("ENVIRONMENT") or found.get("environment") or "prod"
    found |= _file(f".env.{place}")
    return found | {name.lower(): value for name, value in os.environ.items()}


def _file(name: str) -> dict[str, str]:
    return {key.lower(): value for key, value in dotenv_values(name, encoding="utf-8").items() if value is not None}


def _value(text: str) -> Any:
    try:
        return json.loads(text)
    except ValueError:
        return text
