"""公开招募结果页。"""

from __future__ import annotations

import time
from html import escape
from itertools import groupby
from operator import attrgetter

from plugins import ark_theme

from .services import ROBOT, Combination

WIDTH = 820
TITLE = "公开招募"
KICKER = "Rhodes Island · Recruitment"
BEST = "BEST {stars}★"
FOOT = "数据来源 明日方舟游戏数据<br>生成时间 {time}"
RECRUIT_NOTE = "按招募时限 9 小时计算，1 星和 2 星不会出现；6 星只在选了「高级资深干员」时出现。"
RECRUIT_ROBOT = "带「支援机械」时把招募时间拉到 3:50，必出 1 星小车。"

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
        groups.append(f'<div class="group" style="color:{ark_theme.RARITY_COLOR[stars]}">{names}</div>')
    return (
        '<div class="row">'
        f'<b class="badge" style="background:{ark_theme.RARITY_COLOR[row.stars]}">{row.stars}★</b>'
        f'{_tags(row.tags)}<div class="names">{"".join(groups)}</div></div>'
    )


def render(tags: tuple[str, ...], rows: list[Combination]) -> str:
    best = rows[0].stars
    robot = f"<p>{RECRUIT_ROBOT}</p>" if ROBOT in tags else ""
    foot = ark_theme.foot(FOOT.format(time=time.strftime("%Y-%m-%d %H:%M")))
    return (
        '<!doctype html><html><head><meta charset="utf-8">'
        f'<style>{ark_theme.css()}{CSS}body.ak {{ width: {WIDTH}px; }}</style></head><body class="ak">'
        '<div class="ak-head"><i class="ak-corner tl"></i><i class="ak-corner br"></i>'
        f'<div class="k">{KICKER}</div><h1>{TITLE}</h1>{_tags(tags)}'
        f'<div class="code"><b style="color:{ark_theme.RARITY_COLOR[best]}">{BEST.format(stars=best)}</b></div></div>'
        f'<div class="ak-sec">{"".join(_row(row) for row in rows)}</div>'
        f'<div class="notes"><p>{RECRUIT_NOTE}</p>{robot}</div>{foot}</body></html>'
    )
