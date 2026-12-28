"""终末地的名片 → 这一年的几件事。"""

from __future__ import annotations

from collections import Counter
from datetime import date

from plugins.endfield_roster.missing import PLAYER
from plugins.endfield_roster.query import rarity_of
from plugins.endfield_roster.training import Training, rank
from plugins.endfield_wiki.data import RECORDED
from plugins.open_box import SANITY
from plugins.skland.schemas.ef_year import YearCard
from plugins.skland.services.gacha import Pull

from . import pulls
from .story import (
    Moment, Newcomer, Panel, Story, busiest, by_arrival, day_of, days_since, figures, first_of, sanity, star_word, this_year, written,
)

OPENED = date(2026, 1, 22)  # 开服
NEARLY = 3  # 差这么几位就写出来
HARDEST = RECORDED["战争回响"][-1]  # 战争回响最高的难度
CREW = 6  # 上场最多的列几位


def _newcomer(one: Training) -> Newcomer:
    data = one.char.charData
    return Newcomer(data.name, rarity_of(data.rarity.key), one.avatar, one.char.ownTs)


def _company(newcomers: tuple[Newcomer, ...], missing: int | None) -> str:
    """来了几位；missing 是还有几位没来，不知道时是 None。"""
    count, six = len(newcomers), sum(one.stars == 6 for one in newcomers)
    if missing == 0:
        return f"{count} 位干员全部到齐"
    if missing and missing <= NEARLY:
        return f"来了 {count} 位干员，还差 {missing} 位到齐"
    return f"来了 {count} 位干员" + (f"，六星 {six} 位" if six else "")


def _best(trained: list[Training], times: dict[str, int]) -> Training:
    """练得最好的一位。好几位练得一样好是常事：比谁在高难关卡里上场多，再比谁先来。名片里的先后会变，不能照它。"""
    return min(trained, key=lambda one: (
        *(-part for part in one.grade), -times.get(one.char.charData.id, 0), one.char.ownTs, one.char.charData.name))


def _played(clears: dict[str, dict]) -> list[tuple[str, int]]:
    """谁在几关里上过场，多的在前；一关打了几个难度只算一次。clears 是存着的通关记录："关卡|难度" → 用时和阵容。"""
    played = {(key.partition("|")[0], one.get("id") or "") for key, clear in clears.items() for one in clear.get("team") or []}
    return sorted(Counter(operator for _, operator in played).items(), key=lambda item: (-item[1], item[0]))


def _stages(card: YearCard, clears: dict[str, dict], most: list[tuple[Newcomer, int]]) -> Panel | None:
    monuments = [(one.name, sum(stage.topped for stage in one.dungeonGroups), len(one.dungeonGroups)) for one in card.indieHard.indieHardGroups]
    topped, stages = sum(done for _, done, _ in monuments), sum(count for _, _, count in monuments)
    echoes = sum(key.endswith(f"|{HARDEST}") for key in clears)
    if not (topped or echoes or most):
        return None
    return Panel(
        "高难关卡", figures(("影拓丰碑最高难度", str(topped), f"/ {stages} 关"), (f"战争回响{HARDEST}", str(echoes), "关")),
        crew=tuple((who, f"{count} 关") for who, count in most[:CREW]), crew_label="上场最多的",
        bars=tuple((name, done / count) for name, done, count in reversed(monuments) if count) if topped else (),
    )


def _moments(newcomers: tuple[Newcomer, ...], best: Newcomer) -> tuple[Moment, ...]:
    """同一个人不写两遍：练得最好的就是第一位六星时，换成最热闹的一天。"""
    first, last = first_of(newcomers), newcomers[-1]
    opening = "，开服当天" if first.day == OPENED else ""
    label = "练得最好的六星" if best.stars == 6 else "练得最好的"
    middle = (Moment(label, best, f"相处 {days_since(best.day)} 天"),) if best not in (first, last) else busiest(newcomers, first, last)
    latest = (Moment("最近来的", last, written(last.day)),) if last != first else ()
    return (Moment(f"第一位{star_word(first)}", first, written(first.day) + opening), *middle, *latest)


def story_of(card: YearCard, records: list[Pull], clears: dict[str, dict], missing: int | None = None) -> Story | None:
    """missing 是已经实装、他还没有的有几位。这一年一位新干员都没有的，是 None。"""
    trained = rank(one for one in card.chars if this_year(one.ownTs))
    if not trained:
        return None
    faces = {one.char.charData.id: _newcomer(one) for one in trained}
    newcomers = by_arrival(faces.values())
    others = tuple(one for one in newcomers if one.name != PLAYER) or newcomers
    played = _played(clears)
    best = _best([one for one in trained if (who := faces[one.char.charData.id]).stars == 6 and who in others] or trained, dict(played))
    most = [(faces[operator], count) for operator, count in played if operator in faces]  # 高难关卡里上场最多的作封面
    began, cover = day_of(int(card.base.createTime)), most[0][0] if most else faces[best.char.charData.id]
    art = next(one.charData.illustrationUrl for one in card.chars if one.charData.name == cover.name)
    chests = [level.trchestCount for domain in card.domain for level in domain.levels]
    found, total = sum(one.count for one in chests), sum(one.total for one in chests)
    by_name = {one.name: one.avatar for one in newcomers}
    panels = pulls.endfield(records, lambda _, name: by_name.get(name, ""), began), _stages(card, clears, most)
    return Story(
        name=card.base.name, uid=card.base.roleId,
        said=(
            f"{written(began)}来到塔卫二" + ("，开服第一天就在" if began == OPENED else ""),
            _company(newcomers, missing if len(trained) == len(card.chars) else None),
        ),
        art=art, starring=f"上场最多 {cover.name}，{most[0][1]} 关" if most else f"练得最好 {cover.name}",
        figures=figures(
            ("一起走过", f"{days_since(began):,}", "天"), ("等级技能天赋全满", str(sum(one.body for one in trained)), "位"),
            sanity(f"养成{SANITY}", sum(sum(one.worth.spent) for one in trained if one.worth)),
            ("储藏箱全部打开" if found == total else "打开储藏箱", f"{found:,}", "个"),
        ),
        newcomers=newcomers, moments=_moments(others, faces[best.char.charData.id]),
        panels=tuple(filter(None, panels)),
    )
