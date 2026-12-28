"""卫戍协议的奖杯和场次补到最新一局。

官方生涯的数字（奖杯、独立/联合的场次和完成局数）每天刷新，只算到北京时间当天 0 点前结束的对局；
对局记录却是实时的。截止之后结束的对局从记录里补上：奖杯用最新一局打完后的数，场次和完成局数按模式加上。
截止时间用奖杯核对（截止前最后一局打完后的奖杯应当等于官方奖杯）：对不上就逐日往前再对；
都对不上就不补，照用官方数字。称号、六维、最佳记录、已获赞和官方前三策略没有逐局数据，仍按官方每天刷新。
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from plugins.skland.schemas.garrison import GarrisonRecord

from .season import well_formed

BEIJING = timezone(timedelta(hours=8))
DAY = 86400


def _games(records: list[GarrisonRecord], activity: str) -> list[GarrisonRecord]:
    """本赛季的对局，去重，按结束时间排好。"""
    unique = {r.id: r for r in records if r.activityId == activity and r.id}
    return sorted(unique.values(), key=lambda r: (r.gameEndTs, r.gameStartTs))


def official_cutoff(
    games: list[GarrisonRecord], trophies: int | None, now: float,
    kept: dict[str, list] | None = None, total: int | None = None,
) -> int | None:
    """官方数字算到的时间（北京时间某天 0 点，按对局结束时间）；对不上奖杯时为 None。games 按结束时间排好。"""
    today = datetime.fromtimestamp(now, BEIJING).replace(hour=0, minute=0, second=0, microsecond=0)
    cut = int(today.timestamp())
    for cutoff in (cut, cut - DAY, cut - 2 * DAY):
        before = [game for game in games if game.gameEndTs < cutoff]
        expected = before[-1].trophyAfter if before else (games[0].trophyBefore if games else 0)
        if expected != (trophies or 0):
            continue
        # 一天净奖杯可能为零。已记录的场次是下限，超过官方总场次就能排除这个零点。
        if total is not None and kept and sum(well_formed(r) and r[1] < cutoff for r in kept.values()) > total:
            continue
        return cutoff
    return None


def after_official(
    records: list[GarrisonRecord], trophies: int | None, activity: str, now: float,
    kept: dict[str, list], total: int | None,
) -> list[GarrisonRecord]:
    """官方数字还没算进去的对局，按结束时间排好；对不上官方截止时间时为空，照用官方数字。"""
    games = _games(records, activity)
    cutoff = official_cutoff(games, trophies, now, kept, total)
    return [game for game in games if cutoff is not None and game.gameEndTs >= cutoff]
