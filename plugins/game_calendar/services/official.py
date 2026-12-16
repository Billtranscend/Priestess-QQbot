"""只识别公告中有明确标题和时间含义的小节。"""

from __future__ import annotations

import re
from datetime import datetime, timedelta

from nonebot import logger

from ..api.endfield import VERSION_SUFFIX
from ..schemas.endfield import CN, Article, Event, Version

STAMP = re.compile(r"\d{4}/\d{1,2}/\d{1,2}\s+\d{1,2}:\d{2}")
QUOTED = re.compile(r"「([^」]+)」")
NUMBERED = re.compile(r"^\d+[.、．]\s*")
LABEL = re.compile(r"^·\s*(开放时间|活动时间|赛季更新|更新时间|活动内容更新时间)[：:]\s*(.*)")
UPDATE = "内容更新"
LEVEL = "关卡更新"
REGION = "新区域开放"
SERIES = "「{game}」新系列「{name}」"
SPECIAL = "「{game}」特别篇「{name}」"
SEASON = "「{game}」{name}"
SECTIONS = ("全新寻访及申领", "全新活动", "活动及玩法更新")
UP_LINE = re.compile(r"6星(?:干员|武器)")


def _date(text: str) -> datetime:
    return datetime.strptime(text, "%Y/%m/%d %H:%M").replace(tzinfo=CN)


def _through(text: str) -> datetime:
    """截止写到 xx:59 时这一分钟也算在内：记成下一分钟，和解包的整点一致。"""
    moment = _date(text)
    return moment + timedelta(minutes=1) if moment.minute == 59 else moment


def version_of(article: Article, versions: list[Version]) -> Version | None:
    """公告维护结束即开服，不能把下一版的开服时刻当作本版维护开始。"""
    name = article.title.removesuffix(VERSION_SUFFIX).strip("「」 ")
    known = next((v for v in versions if v.title == name), None)
    for heading, line in zip(article.lines, article.lines[1:]):
        if heading.replace(" ", "") == "■更新维护时间" and len(times := STAMP.findall(line)) == 2:
            try:
                return Version(versionKey=article.cid, title=name, startsAt=_date(times[1]),
                               endsAt=known.endsAt if known else None, closedAt=_date(times[0]))
            except ValueError:
                logger.debug(f"Endfield official maintenance skipped: invalid time")
    return known


def _span(text: str, version: Version | None) -> tuple[datetime, datetime | None]:
    times = STAMP.findall(text)
    if "版本更新后" in text or "版本期间" in text:
        named = re.search(r"「([^」]+)」版本", text)
        if not version or (named and named[1] != version.title):
            raise ValueError
        start = version.startsAt
    elif times and text.startswith(times[0]):
        start = _date(times.pop(0))
    else:
        raise ValueError
    if "版本更新维护前" in text or "版本期间" in text:
        if not version:  # 不知道是哪个版本（比如换版后还留在列表里的旧公告）：推算不了
            raise ValueError
        end = version.endsAt
    else:
        end = _through(times[0]) if times else None
    if end and end <= start:
        raise ValueError
    return start, end


def _event(name: str, category: str, text: str, version: Version | None) -> Event | None:
    try:
        start, end = _span(text, version)
        relative = "版本更新后" in text or "版本期间" in text
        return Event(title=name, category=category, start=start, end=end,
                     until_maintenance="版本更新维护前" in text or "版本期间" in text,
                     estimated_start=relative and not (version and version.closedAt),
                     permanent=category == "permanent" and not end)
    except ValueError:
        logger.debug(f"Endfield official event skipped: unsupported time or name")
        return None


def _up(name: str, lines: list[str]) -> list[str]:
    """「名字」那句里概率提升的 6 星干员或武器，去掉武器后面括号里的类型。"""
    for line in lines:
        if f"「{name}」" in line and "概率提升" in line and UP_LINE.search(line):
            head = line.split("全部可能出现")[0]
            return [re.sub(r"（[^）]*）$", "", up) for up in re.findall(r"【([^】]+)】", head)]
    return []


def _pool_type(title: str) -> str:
    return "arsenal" if "申领" in title else "operator"


def pools(article: Article, version: Version | None, versions: list[Version] | None = None) -> list[Event]:
    for line, following in zip(article.lines, article.lines[1:] + [""]):
        if line.startswith("▼//开放时间"):
            span = following
        elif match := re.match(r"·\s*开放时间[：:]\s*(.+)", line):
            span = match[1]
        else:
            continue
        # 换版时列表中还可能留着上个版本的卡池公告。
        if named := re.search(r"「([^」]+)」版本", span):
            if not version or named[1] != version.title:
                version = next((v for v in versions or [] if v.title == named[1]), None)
        elif "版本更新维护前" in span and (stamp := STAMP.match(span)):
            try:
                start = _date(stamp[0])
            except ValueError:
                logger.debug(f"Endfield official pool skipped: invalid start")
                return []
            version = next((v for v in versions or [] if v.endsAt and v.startsAt <= start < v.endsAt), version)
            if version and start < version.startsAt:
                version = None
        result = []
        for part in re.finditer(r"「([^」]+)」([^「]*)", article.title):
            event = _event(part[1], _pool_type(part[0]), span, version)
            if event:
                event.up = _up(part[1], article.lines)
                result.append(event)
        return result
    logger.debug(f"Endfield official pool skipped: missing time")
    return []


def _item(section: str, heading: str, lines: list[str], version: Version | None) -> list[Event]:
    names = QUOTED.findall(heading)
    if not names:
        logger.debug(f"Endfield official item skipped: missing name")
        return []
    base = name = names[0]
    category = _pool_type(heading) if section == SECTIONS[0] else "limited"
    series = ""
    if "系列" in heading and len(names) > 1:
        series = names[1]
        name = SERIES.format(game=base, name=series)
        category = "permanent"
    elif "特别篇" in heading:
        detail = re.search(r"新空间组「([^」]+)」", "".join(lines))
        if detail or len(names) > 1:
            name = SPECIAL.format(game=base, name=detail[1] if detail else names[1])
        category = "permanent"

    result = []
    label = ""
    attempted = False
    for line in lines:
        if match := re.match(r"[○●◯◎]\s*「([^」]+)」", line):  # 赛季小项的圆点写法不固定
            name = SEASON.format(game=base, name=match[1])
            category = "limited"
        elif match := re.search(r"同步开放「([^」]+)」限时挑战", line):
            name, category = match[1], "limited"
        elif series and "后开放第" in line:
            for stamp in re.findall(rf"({STAMP.pattern})(?:（服务器时间）)?后开放第", line):
                if event := _event(series + LEVEL, "update", stamp, version):
                    result.append(event)

        if match := LABEL.match(line):
            label, span = match.groups()
            if not span:
                continue
        elif label and STAMP.match(line):
            span = line
        else:
            label = ""
            continue
        update = label == "活动内容更新时间"
        title = name + " " + UPDATE if update else name
        attempted = True
        if event := _event(title, "update" if update else category, span, version):
            if event.pool:
                event.up = _up(base, lines)
            result.append(event)
    if not result and not attempted:
        logger.debug(f"Endfield official item skipped: no supported schedule")
    return result


def release(article: Article, version: Version | None) -> list[Event]:
    result = []
    section = heading = ""
    lines: list[str] = []
    for line in [*article.lines, "■"]:
        if line.startswith(("■", "▼")) or NUMBERED.match(line):
            if heading:
                result.extend(_item(section, heading, lines, version))
            lines, heading = [], ""
            if line.startswith(("■", "▼")):
                section = line[1:].strip()
            elif section in SECTIONS:
                heading = NUMBERED.sub("", line)
        elif section == "全新区域" and version:
            for area in QUOTED.findall(line):
                result.append(Event(title=f"「{area}」{REGION}", category="permanent",
                                    start=version.startsAt, permanent=True, estimated_start=not version.closedAt))
        elif heading:
            lines.append(line)
    return result
