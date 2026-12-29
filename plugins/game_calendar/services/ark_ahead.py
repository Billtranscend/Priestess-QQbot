"""明日方舟接下来开什么：官方每月一期的「制作组通讯」，只写到上旬、中旬、下旬。

一期分成几个节点，标题上面那张图是这个节点的横幅，下面写着「●SideStory「再造霸迩萨」限时活动将于2027年1月上旬开启」。
只认这一种写法。正式的公告出来（日历里有了同一个活动）、或者写着的那一旬过完，就不再列。
"""

from __future__ import annotations

import re
from collections.abc import Collection, Iterable
from datetime import date, timedelta

from ..api.arknights import PICTURE
from ..arknights import QUOTED_NAME, activity_word, plain
from ..schemas.arknights import Ahead, Notice
from .ark_official import KINDS, QUOTED, RERUN, _label

LETTER = re.compile(r"^制作组通讯\s*#?\s*(\d+)\s*期")
NODE = "【通讯节点"
PLANNED = re.compile(r"^●\s*(.+?)将于(?:(\d{4})年)?\s*(1[0-2]|0?[1-9])月(上旬|中旬|中下旬|下旬)(?:正式)?(?:开启|开放|上线)")
ROUGHLY = re.compile(r"月[上中下]+旬")
LAST = {"上旬": 10, "中旬": 20}  # 这一旬最后一天；别的到月底
WITH = re.compile(r"^【[^】]*×[^】]*】\s*")  # 【明日方舟×怪物猎人】：和谁合作，不是活动的名字
FILLER = re.compile(r"(?:限时|复刻|纪念)*活动$")
NEW_THEME = "全新主题"  # 【集成战略】全新主题：通讯里还没说叫什么
REVIVED = re.compile(r"【([^】]+)】限时寻访将同期进行复刻")
POOL = "同期复刻寻访：{}"
GRACE = timedelta(days=1)


def _name(what: str) -> str:
    """SideStory「再造霸迩萨」限时活动 → 再造霸迩萨；集成战略主题【沉沦者的黑流树海】内容拓展二 → 沉沦者的黑流树海 内容拓展二。"""
    what = WITH.sub("", what)
    quoted = QUOTED.search(what)
    if not quoted:
        return FILLER.sub("", what).strip()
    return f"{quoted[1] or quoted[2]} {FILLER.sub('', what[quoted.end():]).strip()}".strip()


def _kind(what: str) -> str:
    kind = activity_word(what) or _label(QUOTED_NAME.sub(" ", what), KINDS) or _label(what, KINDS)
    return f"{kind}·{RERUN}" if kind and RERUN in QUOTED.sub(" ", what) else kind


def _last_day(year: int, month: int, part: str) -> date:
    return date(year, month, LAST[part]) if part in LAST else date(year + month // 12, month % 12 + 1, 1) - timedelta(days=1)


def read(notice: Notice, missed: set[str]) -> list[Ahead]:
    """missed 收下写着哪一旬、却没读懂的。"""
    if not (letter := number(notice)):
        return []
    found, before, banner = [], "", ""
    for line in notice.lines:
        if line.startswith(PICTURE):
            before = line.removeprefix(PICTURE)
        elif line.startswith(NODE):
            before, banner = "", before
        elif planned := PLANNED.match(line):
            what, written, month, part = planned[1], planned[2], int(planned[3]), planned[4]
            year = int(written) if written else notice.day.year + (month < notice.day.month)  # 十二月那期写着的 1 月是明年的
            pool = REVIVED.search(line)
            found.append(Ahead(letter=letter, since=notice.day, name=_name(what) or what, kind=_kind(what), when=f"{month} 月{part}",
                               until=_last_day(year, month, part), banner=banner, note=POOL.format(pool[1]) if pool else ""))
            banner = ""  # 一个节点写了两件事，图只配第一件
        elif line.startswith("●") and ROUGHLY.search(line):
            missed.add(line[1:20])
    return found


def number(notice: Notice) -> int:
    """第几期；不是通讯的是 0。"""
    return int(letter[1]) if (letter := LETTER.match(notice.title)) else 0


def join(kept: Iterable[Ahead], rows: list[Ahead], letters: Collection[int], today: date) -> list[Ahead]:
    """letters 是这次读了的几期：以前从那几期读出来的都不要，照这次的，改稿删掉的跟着撤。

    上一期写着、还没开的留着，这一期又写了的照这一期。
    """
    names = {plain(row.name) for row in rows}
    both = [*(row for row in kept if row.letter not in letters and plain(row.name) not in names), *rows]
    return sorted((row for row in both if today <= row.until + GRACE), key=lambda row: row.until)


def _is(row: Ahead, name: str, kind: str) -> bool:
    mine, theirs = plain(row.name), plain(name)
    return bool(mine and theirs) and (mine in theirs or theirs in mine) or NEW_THEME in row.name and kind == row.kind


def undated(rows: Iterable[Ahead], known: Iterable[tuple[str, str, date]], today: date) -> list[Ahead]:
    """还没有日子的。known 是日历里的活动：名字、种类、哪天开。通讯发出来以后才开的才算同一个，几个月前开的同名玩法不算。"""
    dated = [*known]
    return [row for row in rows if today <= row.until + GRACE and not any(day >= row.since and _is(row, name, kind) for name, kind, day in dated)]
