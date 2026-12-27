"""明日方舟的名片 → 这一年的几件事。"""

from __future__ import annotations

import re
from urllib.parse import quote

from plugins.ark_tables import OperatorCatalog
from plugins.arknights_roster import training
from plugins.arknights_roster.query import OperatorQuery
from plugins.arknights_roster.roster import OperatorCard, list_operators
from plugins.arknights_roster.tiles import _avatar, skin_picture
from plugins.open_box import SANITY
from plugins.skland.schemas.ark_year import Skin, YearCard
from plugins.skland.services.gacha import Pull

from . import pulls
from .story import (
    LAST_DAY, YEAR, Cloth, Moment, Newcomer, Panel, Story, busiest, by_arrival, day_of, days_since, figures, first_of, sanity, star_word,
    this_year, written,
)

# 官方的立绘有的一张十几兆，请它缩小了再给
ART = "https://web.hycdn.cn/arknights/game/assets/char_skin/illustration/{}.png?x-oss-process=image/resize,h_1000/format,webp"
MOST_CLOTHES, FEWEST_CLOTHES = 8, 4  # 一排八套；太少的不画，上面写着几套
SKIN_OF = re.compile("[@#]")  # 时装的编号，这前面是干员的
WORTH_SAYING = 1000  # 折合理智不到这么多的不写
THEME = "rogue_6", "黑流树海"  # 集成战略这一年开的主题，通关次数都是这一年的
HOUR = 3600


def _newcomer(card: OperatorCard) -> Newcomer:
    held = card.character
    return Newcomer(card.entry.name, card.entry.rarity + 1, _avatar(held.charId, held.skinId), held.gainTime)


def _clothes(card: YearCard, bought: list[Skin], catalog: OperatorCatalog) -> tuple[Cloth, ...]:
    """这一年的时装：现在穿着的在前，再是新到手的。还没收到图的不画。"""
    worn = {one.skinId for one in card.chars}
    names = {skin_id: info.name for skin_id, info in card.skinInfoMap.items()}
    owners = {one.char_id: one.name for one in catalog.entries}
    found = [Cloth(picture, names.get(skin.id, ""), owners.get(SKIN_OF.split(skin.id)[0], ""), written(day_of(skin.ts)))
             for skin in sorted(bought, key=lambda skin: (skin.id in worn, skin.ts, skin.id), reverse=True) if (picture := skin_picture(skin.id))]
    return tuple(found[:MOST_CLOTHES]) if len(found) >= FEWEST_CLOTHES else ()


def _moments(newcomers: tuple[Newcomer, ...]) -> tuple[Moment, ...]:
    first, last = first_of(newcomers), newcomers[-1]
    latest = (Moment("最近来的", last, written(last.day)),) if last != first else ()
    return (Moment(f"这一年第一位{star_word(first)}", first, written(first.day)), *busiest(newcomers, first, last), *latest)


def _battles(card: YearCard, garrison: tuple[int, int]) -> Panel | None:
    """打过什么。garrison 是卫戍协议打了几局、一共几秒。"""
    known = card.activityInfoMap
    held = [(known[one.actId], one.done) for one in card.activity if one.actId in known and one.zones and this_year(known[one.actId].startTime)]
    events = [(info.name, done) for info, done in sorted(held, key=lambda one: one[0].startTime)]
    whole, touched = sum(done >= 1 for _, done in events), any(done for _, done in events)
    clears = next((theme.clearTime for theme in card.rogue.records if theme.rogueId == THEME[0]), 0)
    games, seconds = garrison
    shown = figures(
        ("活动全通", str(whole), f"/ {len(events)} 个"), (f"{THEME[1]}通关", str(clears), "次"),
        ("卫戍协议", str(games), f"局 {seconds // HOUR} 小时" if seconds >= HOUR else "局"),
    )
    return Panel("打过什么", shown, bars=tuple(events) if touched else ()) if shown or touched else None


def _company(newcomers: tuple[Newcomer, ...], full: int) -> str:
    """来了几位六星，其中练满的有 full 位；没有六星时只说来了几位。"""
    six = sum(one.stars == 6 for one in newcomers)
    if not six:
        return f"这一年来了 {len(newcomers)} 位新干员"
    return f"这一年来了 {six} 位六星" + (f"，练满 {full} 位" if full else "")


def _helper(card: YearCard, held: list[OperatorCard]) -> str:
    """立绘是他设的助理。过了年才来的不写相识几天：日子停在 12 月 31 日。"""
    chosen = card.status.secretary.charId if card.status.secretary else ""
    if (helper := next((one for one in held if one.character.charId == chosen), None)) is None:
        return ""
    met = day_of(helper.character.gainTime)
    return f"助理 {helper.entry.name}" + (f"，相识 {days_since(met):,} 天" if met <= LAST_DAY else "")


def story_of(card: YearCard, catalog: OperatorCatalog, records: list[Pull], garrison: tuple[int, int] = (0, 0)) -> Story | None:
    """这一年一位新干员都没有的，是 None。"""
    status = card.status
    held = [one for one in list_operators(catalog, card, OperatorQuery()) if one.character]
    trained = training.rank(one for one in held if this_year(one.character.gainTime))
    people = {one.card.entry.name: one for one in reversed(trained)}  # 升变后的阿米娅另有编号，是同一位
    if not people:
        return None
    newcomers = by_arrival(_newcomer(one.card) for one in people.values())
    bought = [skin for skin in card.skins if this_year(skin.ts)]
    spent = sum(sum(one.worth.spent) for one in trained if one.worth)
    began, clothes = day_of(status.registerTs), _clothes(card, bought, catalog)
    panels = pulls.arknights(records, lambda char_id, _: _avatar(char_id), began), _battles(card, garrison)
    return Story(
        name=status.name, uid=status.uid,
        said=(
            f"{written(began)}入职，{YEAR} 年的新博士" if began.year == YEAR else f"{began.year} 年 {written(began)}入职",
            _company(newcomers, sum(one.stars == 6 and not one.missing for one in people.values())),
        ),
        art=ART.format(quote(status.secretary.skinId, safe="")) if status.secretary else "",
        starring=_helper(card, held),
        figures=figures(
            ("入职", f"{days_since(began):,}", "天"), ("新来的干员", str(len(newcomers)), "位"), ("新时装", str(len(bought)), "套"),
            sanity(f"新干员养成{SANITY}", spent if spent >= WORTH_SAYING else 0), ("精二的新干员", str(sum(one.elite for one in people.values())), "位"),
        ),
        newcomers=newcomers, moments=_moments(newcomers), panels=tuple(filter(None, panels)),
        clothes=clothes, more_clothes=len(bought) - len(clothes) if clothes else 0,
    )
