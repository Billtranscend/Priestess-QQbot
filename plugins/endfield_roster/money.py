"""首页上的嵌晶玉、衍质源石和武库配额。森空岛不给，从官方客服中心的收支记录里读：最新一笔写着之后还剩多少。"""

from __future__ import annotations

import asyncio

from loguru import logger

from plugins.skland.api import SklandAPI, SklandLoginAPI

KINDS = {"嵌晶玉": 2, "衍质源石": 1, "武库配额": 3}  # 名字照 facts.WORDS → 客服中心的编号
SECONDS = 3  # 和角色卡同时开始读，到点没读完就不等了

Held = dict[str, int | None]


async def read(access_token: str | None, uid: str, server_id: str) -> Held:
    """每种还剩多少。没读到、近 90 天一笔都没有的是 None，首页照发。"""
    held: Held = dict.fromkeys(KINDS)
    if not access_token:
        return held
    try:
        async with asyncio.timeout(SECONDS):
            role_token = await SklandLoginAPI.get_role_token_by_uid(uid, await SklandLoginAPI.get_grant_code(access_token, 1))
            left = await asyncio.gather(*(SklandAPI.endfield_held(kind, server_id, role_token) for kind in KINDS.values()))
    except Exception as e:
        logger.warning(f"Endfield roster: money not read ({type(e).__name__})")
        return held
    return dict(zip(KINDS, left))
