"""活跃档的规则：不涉及数据库和网络。

每人每款游戏一个分数，三项各 1 分：
- A：最近 SANITY_WINDOW 天里至少 SANITY_DAYS 天，最后一次在线时理智不到上限的一半；
- B：最近 COMMAND_WINDOW 天里至少 COMMAND_DAYS 天发过这款游戏的指令；
- C：这款游戏刚开了新卡池（POOL_BOOST_DAYS 天内），终末地还有新的战争回响、影拓丰碑轮次（ROUND_BOOST_DAYS 天内）。
2 分以上每晚读，1 分隔一晚，0 分每 7 晚（INTERVALS）。状态读到不满 NEW_DAYS 天的（新绑定的、刚上线时的所有人）每晚读。
上次读过之后没在线过的不读（留 IDLE_MARGIN 的余量）；不管什么档，隔 FLOOR_DAYS 天一定读一次；这一晚有角色读不到状态的照读。
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone

DAY = 86400
BEIJING = timezone(timedelta(hours=8))
SANITY_DAYS, SANITY_WINDOW = 3, 7
COMMAND_DAYS, COMMAND_WINDOW = 3, 14
POOL_BOOST_DAYS, ROUND_BOOST_DAYS = 3, 2
INTERVALS = {0: 7, 1: 2}  # 分数 -> 隔几晚读一次；2 分以上每晚
NEW_DAYS = 7
IDLE_MARGIN = 6 * 3600  # 最后在线早于上次读取这么久以上才算没在线过：时间差、保存晚一点都不至于漏
FLOOR_DAYS = 30  # 远在官方抽卡记录的保留期（约 90 天）之内
READ, IDLE, NOT_DUE = "read", "idle", "not_due"

# 指令属于哪款游戏：只属于一款游戏的插件，或者指令名里写着游戏。两款都用的（帮助、绑定、全体签到）哪边都不算。
GAME_PLUGINS = {
    "endfield": {"endfield_guide", "endfield_roster", "endfield_wiki", "skland_ef_theme"},
    "arknights": {"arknights_garrison", "arknights_recruit", "arknights_roster", "arknights_wiki", "skland_ark_gacha"},
}
GAME_WORDS = {
    "endfield": re.compile(r"zmd|终末地|终末|endfield|ef", re.IGNORECASE),
    "arknights": re.compile(r"mrfz|明日方舟|方舟|arknights|ark|卫戍", re.IGNORECASE),
}


def day_of(ts: float) -> date:
    """北京时间的哪一天。"""
    return datetime.fromtimestamp(ts, BEIJING).date()


def command_game(plugin: str, text: str) -> str | None:
    """一条指令算哪款游戏的；不是指令或两款都算不上时为 None。看指令名（第一个词），不看后面的参数。"""
    text = text.strip()
    if not text.startswith("/"):
        return None
    head = text[1:].split(maxsplit=1)[0] if text[1:].strip() else ""
    named = [game for game, words in GAME_WORDS.items() if words.search(head)]
    if len(named) == 1:
        return named[0]
    if named:
        return None
    return next((game for game, plugins in GAME_PLUGINS.items() if plugin in plugins), None)


def _seconds(game: str) -> float:
    # 用到时再取：不依赖插件的加载顺序
    if game == "arknights":
        from plugins.skland.schemas.ark_card import ap_seconds

        return ap_seconds()
    from plugins import endfield_wiki

    return (endfield_wiki._index() or {}).get("ap_seconds") or 432


def sanity_spent(game: str, last_online: int, full_at: int, maximum: int) -> bool | None:
    """最后一次在线时理智不到上限的一半：用回满时间倒推那一刻的理智。上限不对时为 None。"""
    if maximum <= 0:
        return None
    left = 0 if full_at <= last_online else math.ceil((full_at - last_online) / _seconds(game))
    return maximum - left < maximum / 2


@dataclass(frozen=True)
class Member:
    """一个成员在一款游戏里、定档要用的东西。"""

    first_read: float | None  # 最早读到他这款游戏角色状态的时间
    spent_days: frozenset[date] = field(default_factory=frozenset)  # 最后在线时理智不到一半的日子
    command_days: frozenset[date] = field(default_factory=frozenset)  # 发过这款游戏指令的日子
    last_online: float | None = None  # 所有角色里最晚的最后在线；有角色这一晚没读到状态时为 None


def _within(days: frozenset[date], today: date, window: int) -> int:
    return sum(today - timedelta(days=window - 1) <= day <= today for day in days)


def score(member: Member, boosted: bool, now: float) -> int:
    today = day_of(now)
    return int(_within(member.spent_days, today, SANITY_WINDOW) >= SANITY_DAYS) + int(_within(member.command_days, today, COMMAND_WINDOW) >= COMMAND_DAYS) + int(boosted)


def interval(member: Member, boosted: bool, now: float) -> int:
    """隔几晚读一次。"""
    if member.first_read is None or now - member.first_read < NEW_DAYS * DAY:
        return 1
    return INTERVALS.get(score(member, boosted, now), 1)


def verdict(member: Member, boosted: bool, last_read: float | None, now: float) -> str:
    """这一晚读不读：READ；上次读过之后没在线过 IDLE；还没轮到 NOT_DUE。"""
    if last_read is None or now - last_read >= FLOOR_DAYS * DAY or member.last_online is None:
        return READ
    if member.last_online < last_read - IDLE_MARGIN:
        return IDLE
    if (day_of(now) - day_of(last_read)).days < interval(member, boosted, now):
        return NOT_DUE
    return READ
