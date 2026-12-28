"""公开招募结果页。"""

from __future__ import annotations

import time
from html import escape
from itertools import groupby
from operator import attrgetter

from plugins import ark_theme

from .schemas import RecruitTable
from .services import Combination

WIDTH = 820
TITLE = "公开招募"
KICKER = "Rhodes Island · Recruitment"
BEST = "BEST {stars}★"
FOOT = "数据来源 明日方舟游戏数据<br>生成时间 {time}"
RECRUIT_NOTE = "按招募时限 {}计算"
EXCLUDED = "，{}不会出现"
SPECIAL = "；{} 星只在选了「{}」时出现"
RECRUIT_ROBOT = "带「{}」时把招募时间拉到 {}，必出 1 星小车。"
HOURS = "{} 小时"
STARS = "{} 星"

CSS = """
body.ak { padding: 18px; }
.tags, .group { display: flex; flex-wrap: wrap; gap: 6px; }
.ak-tag { font-size: 17px; line-height: 26px; color: var(--ak-ink); overflow-wrap: anywhere; }
.ak-head .tags { margin-top: 12px; }
.ak-head .ak-tag { background: #15242c; border-color: var(--ak-blue-2); }
.row { display: grid; grid-template-columns: 52px 260px minmax(0, 1fr); align-items: center;
    gap: 14px; padding: 15px 16px; }
.row + .row { border-top: 1px solid var(--ak-line-2); }
.badge { text-align: center; font: 700 24px/34px var(--ak-num); color: #101012; }
.names { padding-left: 14px; border-left: 1px solid var(--ak-line-2); }
.group + .group { margin-top: 6px; }
.group .ak-tag { color: inherit; border: 0; padding: 1px 8px; background: #19191b; }
.notes { margin-top: 14px; color: var(--ak-sub); font-size: 15px; line-height: 1.65; }
"""


def _tags(tags: tuple[str, ...]) -> str:
    chips = "".join(f'<span class="ak-tag">{escape(tag)}</span>' for tag in tags)
    return f'<div class="tags">{chips}</div>'


def _row(row: Combination) -> str:
    groups = []
    by_stars = attrgetter("stars")
    candidates = sorted(row.candidates, key=by_stars, reverse=True)
    for stars, members in groupby(candidates, by_stars):
        names = "".join(f'<span class="ak-tag">{escape(op.name)}</span>' for op in members)
        groups.append(f'<div class="group" style="color:{ark_theme.rarity_color(stars)}">{names}</div>')
    return (
        '<div class="row">'
        f'<b class="badge" style="background:{ark_theme.rarity_color(row.stars)}">{row.stars}★</b>'
        f'{_tags(row.tags)}<div class="names">{"".join(groups)}</div></div>'
    )


def _time(minutes: int) -> str:
    hours, left = divmod(minutes, 60)
    return f"{hours}:{left:02}" if left else HOURS.format(hours)


def note(table: RecruitTable) -> str:
    text = RECRUIT_NOTE.format(_time(table.duration))
    low = [STARS.format(n) for n in range(1, table.normal.start) if not any(n in s for s in table.special.values())]
    if low:
        text += EXCLUDED.format("和 ".join(low))
    for name, levels in table.special.items():
        for stars in sorted(levels):
            if stars > table.normal[-1]:
                text += SPECIAL.format(stars, name)
    return text + "。"


def robot_note(tags: tuple[str, ...], table: RecruitTable) -> str:
    robot = table.names.get(28)
    return RECRUIT_ROBOT.format(robot, _time(table.robot_time)) if robot in tags else ""


def render(tags: tuple[str, ...], rows: list[Combination], table: RecruitTable) -> str:
    best = rows[0].stars
    robot = f"<p>{escape(text)}</p>" if (text := robot_note(tags, table)) else ""
    foot = ark_theme.foot(FOOT.format(time=time.strftime("%Y-%m-%d %H:%M")))
    return (
        '<!doctype html><html><head><meta charset="utf-8">'
        f'<style>{ark_theme.css()}{CSS}body.ak {{ width: {WIDTH}px; }}</style></head><body class="ak">'
        '<div class="ak-head"><i class="ak-corner tl"></i><i class="ak-corner br"></i>'
        f'<div class="k">{KICKER}</div><h1>{TITLE}</h1>{_tags(tags)}'
        f'<div class="code"><b style="color:{ark_theme.rarity_color(best)}">{BEST.format(stars=best)}</b></div></div>'
        f'<div class="ak-sec">{"".join(_row(row) for row in rows)}</div>'
        f'<div class="notes"><p>{escape(note(table))}</p>{robot}</div>{foot}</body></html>'
    )
