"""疑似已离开的成员：不在机器人任何一个群里（有退群记录的群不算），也不是机器人好友。

发现后先停掉为他跑的定时任务（每晚签到、两款游戏的抽卡同步、卫戍榜统计、竞速和配装采集），他一被看见
（发言、进群、加好友）就恢复；满 AWAY_DAYS 天还是这样，每天的体检就解绑（plugins/skland_health，删除前的备份
留 14 天，这期间重新绑定，抽卡记录自动补回来）。平台不给成员名单，「不在任何群」是靠退群记录和见过谁推断的：
只在私聊里用过机器人、又删了好友的人，即使还在某个群里也会被当成离开；重新绑定就能再用。
两次查询之间露过一面也算：每个人最后一次能证明在场是什么时候，都记着（priestess/qq/people.py 的 last_present）。

普通模块，不是插件：每个全员任务和体检（预览也是）开始时问一次、记下计时。
"""

from __future__ import annotations

import json
import math
import time
from collections.abc import Callable, Iterable
from pathlib import Path

from loguru import logger
from sqlalchemy import select

from plugins.members.model import OPENID, Bind
from plugins.shared import write_json
from plugins.skland.model import SkUser
from priestess import bot

AWAY_DAYS = 7  # 发现后多少天才解绑：机器人被移出又拉回一个群、成员换群，都要留出时间
AWAY_FILE = Path(__file__).resolve().parents[1] / "data" / "skland_health" / "away.json"
DAY = 86400
AT_ONCE, AT_ONCE_SHARE = 30, 0.05  # 说不在了的人多于这么多、又超过绑定成员的这个比例：多半是谁在场的记录坏了，不是真的走了


def overdue(since: float, now: float, days: int = AWAY_DAYS) -> bool:
    """从 since 起是否已满 days 天。"""
    return now - since >= days * DAY


def days_left(since: float, now: float, days: int = AWAY_DAYS) -> int:
    """从 since 起到满 days 天还剩几整天（到期后为 0）。"""
    return max(0, int((since + days * DAY - now + DAY - 1) // DAY))


def away_members(binds: Iterable[tuple[str, int]], present: set[str], last_present: Callable[[list[str]], dict[str, float]],
                 kept: dict[int, float], now: float) -> dict[int, float]:
    """疑似已离开的成员（bind id）-> 从什么时候算起：第一次发现的时间，计时期间露过面的从最后一次露面算。

    任何一个 openid 在场就算在；一点痕迹都没有的看不清，不算。又被看见的人不在结果里，再离开时从头计时。
    """
    binds = list(binds)
    here = {owner for person, owner in binds if person in present}
    seen = last_present([person for person, owner in binds if owner not in here])
    away: dict[int, float] = {}
    for person, owner in binds:
        if person in seen:
            away[owner] = max(away.get(owner, kept[owner]), min(seen[person], now)) if owner in kept else now
    return away


def _load() -> dict[int, float]:
    try:
        kept = {int(owner): float(since) for owner, since in json.loads(AWAY_FILE.read_text("utf-8")).items()}
        return {owner: since for owner, since in kept.items() if math.isfinite(since) and since > 0}
    except FileNotFoundError:
        return {}
    except Exception as e:  # 读不了就从头计时：只会晚解绑
        logger.warning(f"Skland away members: the kept list could not be read ({type(e).__name__}), counting starts again")
        return {}


def _save(away: dict[int, float]) -> None:
    try:
        AWAY_FILE.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        write_json(AWAY_FILE, {str(owner): since for owner, since in away.items()})
    except OSError as e:  # 存不下：任务照停，计时不前进
        logger.warning(f"Skland away members: the list could not be saved ({type(e).__name__})")


async def _binds(session, which) -> list[tuple[str, int]]:
    """（openid，成员编号）。"""
    query = select(Bind.platform_id, Bind.bind_id).where(Bind.platform == OPENID, which)
    return [(person, owner) for person, owner in (await session.execute(query)).all()]


async def away_owners(session) -> dict[int, float] | None:
    """现在疑似已离开的所有者 -> 从什么时候算起；查不清时为 None（谁也不停、谁也不解绑）。"""
    if (people := getattr(bot, "people", None)) is None:  # 单独跑的脚本和测试里没有
        return None
    try:
        binds = await _binds(session, Bind.bind_id.in_(select(SkUser.owner_id)))
        present = people.present()
        if not present:  # 机器人总见过一些人：空的是没读到，不是真的没有
            logger.warning("Skland away members: nobody at all is present, so it was not read; nobody counts as away")
            return None
        kept = _load()
        away = away_members(binds, present | bot.owners, people.last_present, kept, time.time())
        if len(away) > max(AT_ONCE, AT_ONCE_SHARE * (bound := len({owner for _, owner in binds}))):
            logger.error(f"Skland away members: {len(away)} of {bound} bound members would count as away; nobody does until that is looked into")
            return None
    except Exception as e:  # 不写 str(e)：数据库报错的文字带着 SQL 和参数
        logger.warning(f"Skland away members: who is away could not be told ({type(e).__name__}); nobody counts as away")
        return None
    if away != kept:
        _save(away)
    return away


async def superuser_owners(session) -> set[int]:
    """绑着超级用户的号的所有者：不按离开解绑，也不按 14 天规则清（plugins/skland_health）。"""
    query = select(Bind.bind_id).where(Bind.platform == OPENID, Bind.platform_id.in_(bot.owners))
    return set(await session.scalars(query)) if bot.owners else set()


async def paused_owners(session) -> set[int]:
    """全员任务这一次要跳过的所有者：疑似已离开的；查不清时当作没有。"""
    return set(await away_owners(session) or ())


async def still_away(session, owner: int, since: float) -> bool:
    """删之前只对这一个人再查一次：从 since 起一直没露过面。查不清时（出错，或者他一点痕迹都没有）为 False（不删）。"""
    if (people := getattr(bot, "people", None)) is None:
        return False
    try:
        seen = people.last_present([person for person, _ in await _binds(session, Bind.bind_id == owner)])
    except Exception as e:
        logger.warning(f"Skland away members: one member could not be looked at again ({type(e).__name__}); kept")
        return False
    return bool(seen) and all(at <= since for at in seen.values())
