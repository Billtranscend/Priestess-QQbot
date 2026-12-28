"""这一年的抽卡：抽了多少，出了几位六星，最快和最久的一次。

官方只给最近几个月的，存下的记录从哪天起就写哪天，不当成一整年；从建号起都在的不用写。
从小黑盒导入的（序号是负的）只有六星的时间是准的，别的抽按十连摊在两个六星之间：一天抽了多少是约数。
平均就是抽数除以六星数，和图上旁边那两个数对得上。记录开头的那个六星，前面垫了几抽是不知道的，比快慢时不算它。
"""

from __future__ import annotations

import time
from collections import Counter
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from datetime import date
from operator import itemgetter

from plugins.skland.services.gacha import ARK_SIX, EF_SIX, Pull, group_ef_gacha_records, group_gacha_records
from plugins.skland_ark_gacha.page import summarize

from .story import YEAR, Moment, Newcomer, Panel, day_of, figures, this_year, written

FEWEST = 10  # 不到这么多抽的不画
FIRST_DAYS = 2  # 建号后这么几天里就有记录的，是从头记起的
ARK_PITY = 99  # 明日方舟最晚第几抽必出六星
TITLE = "抽卡"
SINCE = "{}起的记录"
ABOUT = "约 "
QUICKEST, LONGEST, KEENEST, REGULAR = "最快的一次", "等得最久的一次", "抽得最多的一天", "来得最勤的"

Face = Callable[[str, str], str]  # （干员的编号，名字）→ 头像


@dataclass(frozen=True, slots=True)
class Six:
    """一位抽到的六星。count 是用了多少抽，known 是数得全。"""

    item_id: str
    name: str
    ts: int
    count: int
    known: bool  # 比保底还多的，是导入的记录里缺了几抽


def _since(pulls: list[Pull], six: int) -> int:
    """时间靠得住的第一抽；一抽都靠不住（全是导入的，又没有六星）时是最早的。"""
    return min((pull.ts for pull in pulls if pull.pos >= 0 or pull.rarity == six), default=min(pull.ts for pull in pulls))


def _moments(days: Counter[date], rough: set[date], sixes: list[Six], known: list[Six], face: Face) -> Iterator[Moment]:
    """days 是每天抽了多少，rough 是其中哪几天是约数；known 是数得全的六星，用得少的在前。"""
    def who(six: Six) -> Newcomer:
        return Newcomer(six.name, 6, face(six.item_id, six.name), six.ts)

    if len(known) > 1:
        for label, six in ((QUICKEST, known[0]), (LONGEST, known[-1])):
            yield Moment(label, who(six), f"{six.count} 抽，{written(day_of(six.ts))}")
    day, count = max(days.items(), key=lambda item: (item[1], item[0]))
    if came := [six for six in sixes if day_of(six.ts) == day]:
        yield Moment(KEENEST, who(came[-1]), f"{ABOUT if day in rough else ""}{count} 抽，{len(came)} 位六星", title=written(day))
    name, times = max(Counter(six.name for six in sixes).items(), key=itemgetter(1), default=("", 0))
    if times > 1:
        yield Moment(REGULAR, who(next(six for six in sixes if six.name == name)), f"来了 {times} 次")


def _panel(what: str, pulls: Iterable[Pull], sixes: Iterable[Six], since: date | None, face: Face) -> Panel | None:
    """what 是这些抽叫什么；since 是记录从哪天起，从建号起都在时是 None。免费的不算抽了多少。"""
    counted, sixes = [pull for pull in pulls if this_year(pull.ts) and not pull.is_free], sorted((six for six in sixes if this_year(six.ts)), key=lambda six: six.ts)
    days, rough = Counter(day_of(pull.ts) for pull in counted), {day_of(pull.ts) for pull in counted if pull.pos < 0}
    if (count := days.total()) < FEWEST:
        return None
    known = sorted((six for six in sixes if six.known), key=lambda six: (six.count, -six.ts))
    average = count / len(sixes) if sixes else 0
    return Panel(
        TITLE, figures((what, f"{count:,}", "抽"), ("六星", str(len(sixes)), "位"), ("平均", f"{average:.0f}", "抽一位")),
        note=SINCE.format(written(since)) if since and since.year == YEAR else "", moments=tuple(_moments(days, rough, sixes, known, face)),
    )


def _missing_before(since: int, began: date) -> date | None:
    """记录从哪天起；建号头几天就有的，前面没有缺，是 None。"""
    day = day_of(since)
    return day if (day - began).days > FIRST_DAYS else None


def endfield(pulls: list[Pull], face: Face, began: date) -> Panel | None:
    """只算角色池。保底带到下一期的（限定寻访、重构寻访）连着数，别的卡池各数各的。began 是建号那天。"""
    record = group_ef_gacha_records(pulls)
    drawn, sixes = [pull for pool in record.chars for pull in pool.pulls], []
    if not drawn:
        return None
    since = _missing_before(_since(drawn, EF_SIX), began)
    for linked in (*record.chains, *([pool] for pool in (*record.standard, *record.beginner))):
        count, known, limit = 0, since is None, max((pool.rule.limit for pool in linked), default=0)
        for pull in sorted(pull for pool in linked for pull in pool.pulls if not pull.is_free):
            count += 1
            if pull.rarity == EF_SIX:
                sixes.append(Six(pull.item_id, pull.name, pull.ts, count, known and count <= limit))
                count, known = 0, True
    return _panel("角色池", drawn, sixes, since, face)


def arknights(pulls: list[Pull], face: Face, began: date) -> Panel | None:
    if not pulls:
        return None
    first = _since(pulls, ARK_SIX)
    since, sixes, seen = _missing_before(first, began), [], set()
    pools = summarize(group_gacha_records(pulls), time.time()).pools
    for view in sorted(pools, key=lambda view: view.sixes[0].ts if view.sixes else 0):
        for six in view.sixes:
            known = since is None or view.chain in seen or not view.shared and view.opened > first
            sixes.append(Six(six.char_id, six.name, six.ts, six.pulls, known and six.pulls <= ARK_PITY))
            seen.add(view.chain)
    return _panel("抽了", pulls, sixes, since, face)
