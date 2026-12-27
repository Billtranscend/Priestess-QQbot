"""这一年的抽卡：抽了多少，出了几位六星，最快和最久的一次。

官方只给最近几个月的，存下的记录从哪天起就写哪天，不当成一整年。
记录开头的那个六星，前面垫了几抽是不知道的：算平均、比快慢时都不算它。
"""

from __future__ import annotations

import time
from collections import Counter
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from datetime import date
from operator import itemgetter

from plugins.skland.services.gacha import Pull, group_ef_gacha_records, group_gacha_records
from plugins.skland_ark_gacha.page import summarize
from plugins.skland_ef_theme.gacha import rows_of

from .story import YEAR, Moment, Newcomer, Panel, day_of, figures, this_year, written

FEWEST = 10  # 不到这么多抽的不画
TITLE = "抽卡"
SINCE = "{}起的记录"
QUICKEST, LONGEST, KEENEST, REGULAR = "最快的一次", "等得最久的一次", "抽得最多的一天", "来得最勤的"

Face = Callable[[str, str], str]  # （干员的编号，名字）→ 头像


@dataclass(frozen=True, slots=True)
class Six:
    """一位抽到的六星。count 是用了多少抽，known 是数得全。"""

    item_id: str
    name: str
    ts: int
    count: int
    known: bool


def _moments(days: Counter[date], sixes: list[Six], known: list[Six], face: Face) -> Iterator[Moment]:
    """days 是每天抽了多少；known 是数得全的六星，用得少的在前。"""
    def who(six: Six) -> Newcomer:
        return Newcomer(six.name, 6, face(six.item_id, six.name), six.ts)

    if len(known) > 1:
        for label, six in ((QUICKEST, known[0]), (LONGEST, known[-1])):
            yield Moment(label, who(six), f"{six.count} 抽，{written(day_of(six.ts))}")
    day, count = max(days.items(), key=lambda item: (item[1], item[0]))
    if came := [six for six in sixes if day_of(six.ts) == day]:
        yield Moment(KEENEST, who(came[-1]), f"{count} 抽，{len(came)} 位六星", title=written(day))
    name, times = max(Counter(six.name for six in sixes).items(), key=itemgetter(1), default=("", 0))
    if times > 1:
        yield Moment(REGULAR, who(next(six for six in sixes if six.name == name)), f"来了 {times} 次")


def _panel(what: str, pulls: Iterable[int], sixes: Iterable[Six], since: int, face: Face) -> Panel | None:
    """what 是这些抽叫什么；pulls 是每一抽的时间，免费的不算。"""
    days, sixes = Counter(day_of(ts) for ts in pulls if this_year(ts)), sorted((six for six in sixes if this_year(six.ts)), key=lambda six: six.ts)
    if (count := days.total()) < FEWEST:
        return None
    known = sorted((six for six in sixes if six.known), key=lambda six: (six.count, -six.ts))
    average = sum(six.count for six in known) / len(known) if known else 0
    began = day_of(since)
    return Panel(
        TITLE, figures((what, f"{count:,}", "抽"), ("六星", str(len(sixes)), "位"), ("平均", f"{average:.0f}", "抽一位")),
        note=SINCE.format(written(began)) if began.year == YEAR else "", moments=tuple(_moments(days, sixes, known, face)),
    )


def endfield(pulls: list[Pull], face: Face) -> Panel | None:
    """只算角色池。"""
    record = group_ef_gacha_records(pulls)
    if not (pools := record.chars):
        return None
    since, standing = min(pool.pulls[0].ts for pool in pools), {pool.pool_id for pool in record.standard}
    sixes = []
    for pool in pools:
        rows = [row for row in rows_of(pool, {}) if row.pull and not row.free]
        whole = pool.pool_id not in standing and pool.pulls[0].ts > since  # 记录开始以后才抽的限时卡池，从头到尾都在
        sixes += [Six(row.pull.item_id, row.pull.name, row.ts, row.count, whole or n > 0) for n, row in enumerate(rows)]
    return _panel("角色池", (pull.ts for pool in pools for pull in pool.pulls if not pull.is_free), sixes, since, face)


def arknights(pulls: list[Pull], face: Face) -> Panel | None:
    if not pulls:
        return None
    summary = summarize(group_gacha_records(pulls), time.time())
    sixes, seen = [], set()
    for view in sorted(summary.pools, key=lambda view: view.sixes[0].ts if view.sixes else 0):
        for six in view.sixes:
            whole = not view.shared and view.opened > summary.since
            sixes.append(Six(six.char_id, six.name, six.ts, six.pulls, whole or view.chain in seen))
            seen.add(view.chain)
    return _panel("抽了", (pull.ts for pull in pulls), sixes, summary.since, face)
