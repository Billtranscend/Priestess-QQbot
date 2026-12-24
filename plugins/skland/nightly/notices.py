"""签到之后私聊告诉超级用户的几件事：被防火墙拦过、出口连不上、他自己的登录过期。"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

from loguru import logger
from nonebot.exception import MatcherException

from plugins.shared import tell_superusers, write_json

from ..errors import says_expired
from ..services import sign

SIGN_BLOCKED = "今晚的自动签到被森空岛的防火墙拦了 {blocks} 次，我已经放慢速度，并把没签上的重签了一遍。{left}"
EXIT_DOWN = "今晚签到有 {n} 个额外出口连不上，这一轮只走了剩下的出口，签到照常，只是慢一些。"
SIGN_ALL_DONE = "最后都签上了。"
SIGN_LEFT = "最后还有 {n} 个角色没签上。"
ROOT = Path(__file__).resolve().parents[3]
EXPIRY_TOLD = ROOT / "data" / "skland_health" / "expiry_told.json"  # 已经私聊告诉过超级用户“登录已过期”的、他自己的账号 id


async def tell_blocked(remaining: int, blocks: int) -> None:
    """拦截只在定时签到结束后汇报一次。"""
    left = SIGN_LEFT.format(n=remaining) if remaining else SIGN_ALL_DONE
    await tell_notice(SIGN_BLOCKED.format(blocks=blocks, left=left), "block")


async def tell_notice(message: str, kind: str) -> None:
    try:
        # 离线或平台拒收时 tell_superusers 自己记 WARNING。
        await tell_superusers(message, "Nightly sign-in")
    except MatcherException:
        raise
    except Exception as e:
        logger.warning(f"Nightly sign-in: {kind} notice not sent ({type(e).__name__})")


async def tell_own_expiry(own: set[int], todo: list[int], signed: list[dict[str, list]], present: set[int]) -> None:
    """超级用户自己的账号（own）今晚签到说登录已过期：私聊告诉他一次，这个账号重新签上之前不再说。
    todo、signed 一一对应（账号 id、这个账号各游戏的签到结果）；present 是现在所有账号的 id，解绑了的不再记。"""
    try:
        loaded = {int(n) for n in json.loads(EXPIRY_TOLD.read_text("utf-8"))}
    except FileNotFoundError:
        loaded = set()
    except Exception as e:  # 读不了就当没告诉过：最多多说一次
        logger.warning(f"Nightly sign-in: expiry notes not read ({type(e).__name__})")
        loaded = set()
    told = loaded & present
    for account_id, entries in zip(todo, signed):
        if account_id not in own:
            continue
        roles = [entry for game in entries.values() for entry in game]
        said = [entry.get("result") for entry in roles]
        if not all(map(sign.sign_failed, said)):  # 有角色签上了：登录好着
            told.discard(account_id)
        elif account_id not in told and any(isinstance(text, str) and says_expired(text) for text in said):
            names = "、".join(dict.fromkeys(entry["nickname"] for entry in roles))
            if await tell_superusers(f"你的森空岛账号（角色：{names}）登录已过期，今晚的自动签到没签上。私聊发 /skl绑定 重新扫码就好，抽卡记录都还在。",
                                     "Nightly sign-in"):
                told.add(account_id)  # 没发出去（机器人不在线、平台拒收）就不记：下一晚再说
    if told != loaded:
        await asyncio.to_thread(_save_told, told)


def _save_told(told: set[int]) -> None:
    EXPIRY_TOLD.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    write_json(EXPIRY_TOLD, sorted(told))
