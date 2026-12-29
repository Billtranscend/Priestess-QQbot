"""活跃档：每晚的抽卡同步、竞速和配装采集读不读一个成员（规则见 tiers.py）。普通模块，不是插件。

- 两款游戏 00:05 的同步，每日那一项先调 gate：读这个成员每个角色的状态（明日方舟 player/info，终末地名片），
  记下来，再定这一晚读不读他的抽卡记录。绑定后、手动更新等别的同步不经过这里，照旧立刻读。
- 00:20 的竞速和配装（plugins/endfield_guide/echoes.py）调 stored_verdict：用 00:05 那一轮读到的终末地状态，还没读到的人照读。
- 指令（B）在办之前由这里的 _remember 记下，记在发的人的 openid 下面。
- 一晚读不到状态的人超过 max(BRAKE_MIN, BRAKE_SHARE)，这一晚剩下的都照读（读不到状态的本来就照读）。刹车记在内存里，重启后从头数。
- 两款游戏的同步同时读到同一个森空岛账号时排队（_accounts），另一个同步刚刷新掉的 cred_token 换成刷新后的（_tokens）。
上次读的时间：抽卡同步看同步队列最后一次成功的时间，竞速看保存的成绩里这个人的时间。
"""

from __future__ import annotations

import asyncio
import sys
import time
from collections import Counter
from datetime import datetime, timedelta

from loguru import logger
from sqlalchemy import select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from plugins.members.model import OPENID, Bind
from plugins.skland.model import Character, SkUser
from plugins.skland_roles import member_roles
from priestess import Message, commands
from priestess.database import get_session
from priestess.paths import data_dir

from . import status as status_api
from . import tiers
from .store import Store

STORE = Store(data_dir("skland_activity") / "activity.sqlite3")
GAP = 1.0  # 一个成员的几个角色之间（秒）
GATE_TIMEOUT = 120  # 定一个成员的档最多用多久（秒）；超时照读，不占同步本身的时间
TOKEN_AGE = 3600  # 别的同步刚刷新过的 cred_token：这么久以内的才拿来用
BRAKE_MIN, BRAKE_SHARE = 20, 0.1
USABLE_ROLE = {"arknights": lambda char: bool(char.uid), "endfield": lambda char: bool(char.role_id)}  # 空的第二个绑定不问
_night: dict[tuple[str, object], Counter] = {}  # （游戏, 哪一晚）-> 读了多少、读不到多少、是否刹住、有没有新内容
_pruned: set[object] = set()
_accounts: dict[int, asyncio.Lock] = {}  # 森空岛账号 -> 读它的状态时拿的锁（一个账号一把，不删：删的时候可能正有人在等）
_tokens: dict[int, tuple[str, str, str, float]] = {}  # 森空岛账号 -> 最近一次刷新的 (cred, 刷新前的 token, 刷新后的 token, 时间)


def _counts(game: str, now: float) -> Counter:
    key = (game, tiers.day_of(now))
    if key not in _night:
        for old in [k for k in _night if k[1] < key[1]]:  # 只留这一晚的
            del _night[old]
        for account in [a for a, (*_, at) in _tokens.items() if now - at > TOKEN_AGE]:
            del _tokens[account]
        _night[key] = Counter()
    return _night[key]


async def _read(user: SkUser, char: Character, now: float) -> status_api.Status | None:
    """读一个角色的状态。同一个账号一次只读一个；手里的 cred_token 正是另一个同步刚刷新掉的那个时，换成刷新后的，
    不再刷新一遍（手里的已经是别的更新的 token，比如签到刚存的，就不动）。"""
    async with _accounts.setdefault(user.id, asyncio.Lock()):
        shared = _tokens.get(user.id)
        if shared and shared[:2] == (user.cred, user.cred_token) and now - shared[3] <= TOKEN_AGE:
            user.cred_token = shared[2]
        cred, token = user.cred, user.cred_token
        status = await status_api.read(user, char, now)
        if user.cred == cred and user.cred_token != token:  # 这次刷新了 token（换了 cred 的不记）
            _tokens[user.id] = (cred, token, user.cred_token, now)
        return status


def braked(game: str, now: float) -> bool:
    return bool(_counts(game, now)["braked"])


def _tally(game: str, unusable: int, total: int, now: float) -> None:
    counts = _counts(game, now)
    counts["read"] += total
    counts["unusable"] += unusable
    if not counts["braked"] and counts["unusable"] > max(BRAKE_MIN, counts["read"] * BRAKE_SHARE):
        counts["braked"] = 1
        logger.warning(f"activity tiers ({game}): {counts['unusable']} of {counts['read']} role statuses unreadable tonight, nobody skipped from now on")


def _rounds(activities: list[dict]) -> list[datetime]:
    """终末地的战争回响、影拓丰碑每一轮什么时候开放：资料库里每一周的时间，和森空岛给的每个丰碑的时间。
    新丰碑的时间要等有人的记录读过一遍才有，头一晚看日历上它的活动。"""
    starts = [a["start"] for a in activities if (a.get("id") or "").startswith("activity_high_difficulty")]
    if guide := sys.modules.get("plugins.endfield_guide"):
        endgame = guide._endgame()
        starts += [start for season in endgame.get("tower_seasons", []) for week in season["weeks"] if (start := guide._parse_time(week["open"]))]
        starts += [datetime.fromtimestamp(series["open"], tiers.BEIJING) for series in endgame["monument"] if series["open"]]
    return starts


def boosted(game: str, now: float) -> bool:
    """C：这款游戏刚开了新卡池；终末地还有新的战争回响、影拓丰碑轮次。日历（plugins.game_calendar）没加载、读不了时为 False。"""
    calendar = sys.modules.get("plugins.game_calendar")
    if calendar is None:
        return False
    try:
        data = (calendar.ENDFIELD if game == "endfield" else calendar.ARKNIGHTS).load()
        rounds = _rounds(data.get("activities") or []) if game == "endfield" else []
    except Exception as e:
        logger.warning(f"activity tiers: calendar unreadable ({type(e).__name__})")
        return False
    moment = datetime.fromtimestamp(now, tiers.BEIJING)
    if any(moment - timedelta(days=tiers.POOL_BOOST_DAYS) <= pool["start"] <= moment for pool in data.get("pools") or []):
        return True
    return any(moment - timedelta(days=tiers.ROUND_BOOST_DAYS) <= start <= moment for start in rounds)


def _boosted_tonight(game: str, now: float) -> bool:
    """有没有新内容对每个人都一样，一晚只读一次日历：给每个成员都读、都合并一遍的话，几千次加起来要占住事件循环十几秒。"""
    counts = _counts(game, now)
    if "boosted" not in counts:
        counts["boosted"] = boosted(game, now)
    return counts["boosted"]


async def _openids(session: AsyncSession, owner: int) -> list[str]:
    """他的每个 QQ。"""
    return [*await session.scalars(select(Bind.platform_id).where(Bind.platform == OPENID, Bind.bind_id == owner))]


async def _prune_once(session, now: float) -> None:
    """每天第一次定档时删掉不再绑定的角色。"""
    day = tiers.day_of(now)
    if day in _pruned:
        return
    _pruned.add(day)
    alive = set(await session.scalars(select(Character.id)))
    removed = STORE.prune(alive, now)
    if removed:
        logger.info(f"activity tiers: {removed} unbound roles forgotten")


async def gate(game: str, owner: int, last_read: float | None) -> str:
    """每晚同步一个成员之前：读他这款游戏每个角色的状态、记下来，返回 tiers.READ / IDLE / NOT_DUE。"""
    now = time.time()
    async with get_session(expire_on_commit=False, autoflush=False) as session:  # 请求期间不持有事务
        await _prune_once(session, now)
        pairs = [(user, char) for user, char in await member_roles(session, owner, game) if USABLE_ROLE[game](char)]
        openids = await _openids(session, owner)
    before = {user.id: (user.cred, user.cred_token) for user, _ in pairs}
    fresh: dict[int, status_api.Status | None] = {}
    for number, (user, char) in enumerate(pairs):
        if number:
            await asyncio.sleep(GAP)
        try:
            fresh[char.id] = await _read(user, char, now)
        except Exception as e:  # 读不到就当作在线过，照读
            fresh[char.id] = None
            logger.debug(f"activity tiers: status unreadable ({type(e).__name__})")
        STORE.seen(game, char.id, fresh[char.id], now)
    await _save_tokens({user.id: user for user, _ in pairs}, before)
    _tally(game, sum(s is None for s in fresh.values()), len(fresh), now)
    member = STORE.member(game, list(fresh), openids, now, fresh)
    result = tiers.verdict(member, _boosted_tonight(game, now), last_read, now)
    return tiers.READ if braked(game, now) else result


async def _save_tokens(users: dict[int, SkUser], before: dict[int, tuple[str, str]]) -> None:
    """保存读状态时刷新过的 cred / cred_token。期间重新绑定过（cred 变了）的不覆盖；没存上也无妨，下次用时再刷新。"""
    changed = [user for uid, user in users.items() if (user.cred, user.cred_token) != before[uid]]
    if not changed:
        return
    try:
        async with get_session() as session:
            for user in changed:
                await session.execute(update(SkUser).where(SkUser.id == user.id, SkUser.cred == before[user.id][0])
                                      .values(cred=user.cred, cred_token=user.cred_token))
            await session.commit()
    except SQLAlchemyError as e:
        logger.warning(f"activity tiers: refreshed tokens not saved ({type(e).__name__})")


def stored_verdict(game: str, last_read: float | None, *, roles: list[int], openids: list[str]) -> str:
    """用这一晚已经读到的状态定档（不发请求）：00:20 的竞速和配装用。"""
    now = time.time()
    if braked(game, now):
        return tiers.READ
    member = STORE.member(game, roles, openids, now)
    return tiers.verdict(member, _boosted_tonight(game, now), last_read, now)


def _remember(module: str, about: Message) -> None:
    """B：记下谁哪天发过哪款游戏的指令。module 是办这条指令的模块。出错只记一行，绝不挡住指令。"""
    try:
        game = tiers.command_game(module.split(".")[1], about.said)
        if game is not None:
            STORE.command(about.sender.id, game, time.time())
    except Exception as e:
        logger.warning(f"activity tiers: command not remembered ({type(e).__name__})")


commands.before.append(_remember)

