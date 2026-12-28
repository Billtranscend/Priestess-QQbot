"""从明日方舟的官方公告里读出活动和卡池。

一篇公告分成几个小节，每节的标题写着是什么，下面一行写着时间：

    一、全新SideStory「星星不愿入睡」，活动关卡开启
    活动时间：12月02日 12:00 - 12月23日 03:59
    ◆「美梦时间」开启时间：12月02日 12:00 - 12月16日 03:59
    二、【惊奇幻想夜】限时寻访开启
    活动时间：12月02日 12:00 - 12月16日 03:59

标题上面那张图是这一节的横幅。只认写明了时间的，时装、礼包、家具这些买卖不要。认不出来的小节跳过：宁可少一行，也不写错。
"""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta

from loguru import logger

from ..api.arknights import PICTURE
from ..arknights import QUOTED_NAME, activity_word
from ..schemas.arknights import Event, Notice
from ..schemas.endfield import CN

DATED = re.compile(r"\d{1,2}(?:月|[./-])\d{1,2}(?:日|\s|$)")
SECTION = re.compile(r"^[一二三四五六七八九十]+、\s*(.+)$")
_DAY, _CLOCK = r"(?:(\d{4})年)?\s*(\d{1,2})月(\d{1,2})日\s*", r"(\d{1,2})[:：](\d{2})"
_START = rf"{_DAY}(?:{_CLOCK}|(?:版本)?(?:更新|维护)后)"
SPAN = re.compile(rf"{_START}\s*[-–—~～至]+\s*(?:{_DAY})?{_CLOCK}")  # 02月16日 20:00 - 24:00：截止不写日期的是同一天
SINCE = re.compile(rf"^(?:活动)?(?:开启|开放)时间\s*[:：]\s*{_START}\s*(?:[（(]|$)")  # 只说从什么时候起
TIMES = re.compile(r"(?:活动|关卡)?(?:开放|开启)?时间\s*[:：]")
SHOP_TIMES = re.compile(r"【[^】]+】(?:开放|兑换)时间")
QUOTED = re.compile(r"「([^」]+)」|【([^】]+)】")
SOLD = re.compile(r"时装|新装|风尚|回顾展|组合包|礼包|家具|主题场景|凭证区|上架|获取$|干员登场|每日赠送")  # 买卖和说明，不是活动
CHAPTER = re.compile(r"主题曲.*开放")  # 新的主线章节写法不一样：说“开放”，时间写在说明里
GENERIC = re.compile(r"(?:活动|关卡|限时|复刻|正式|即将|现已)*开启")  # 标题后半截只说“开启”，名字在前半截
OPENING = re.compile(r"(?:即将|现已|正式)?(?:限时)?开启$")
POOL = re.compile(r"寻访|甄选")
CHOSEN = re.compile(r"甄选$")  # 干员自己选，没有固定的 UP：不列
DAILY = re.compile(r"登录|签到")
STAGE = re.compile(r"^◆\s*(「.+?」|“.+?”)(?:\s*开启时间)?\s*[:：]")  # ◆「第一段」&「第二段」：…
PART = re.compile(r"^◆\s*<第.段>$")  # 下一行才是时间，再下一行是关卡
SIX = re.compile(r"^★{6}(?!★)")
RATED_UP = re.compile(r"占6★出率")
LISTED = re.compile(r"仅出现以下干员")
FIRST_SIX = re.compile(r"首次招募到的六星干员必定为")
ONLINE = re.compile(r"网页活动|森空岛.*签到")

RERUN = "复刻"
KINDS = (
    ("故事集", "故事集"), ("危机合约", "危机合约"), ("集成战略", "集成战略"), ("生息演算", "生息演算"),
    ("矢量突破", "矢量突破"), ("引航者", "引航者"), ("卫戍协议", "卫戍协议"), ("争锋频道", "争锋频道"),
    ("主题曲", "主线"), ("主线", "主线"), ("SideStory", "活动"),
)
POOL_KINDS = (("限定寻访", "限定寻访"), ("联动", "联动寻访"), ("中坚", "中坚寻访"), ("定向寻访", "定向寻访"))
LIMITED_POOL = "限时寻访"
NEW_STAGES = "新关卡"
ALL_SIX = "6★：{names}"
FIRST_IS_NEW = "首个 6★ 必定是你还没有的{which}"
VETERAN, STANDARD = "中坚干员", "标准寻访干员"

NEAR = timedelta(days=180)
UPDATED = (12, 0)  # “版本更新后”开始的：平时更新维护都在中午结束


# ── 时间 ──────────────────────────────────────────────────────


def _moment(parts: tuple[str | None, ...], near: datetime) -> datetime:
    """公告常常不写年份：取离 near 最近的那一年。"""
    year, month, day = parts[:3]
    hour, minute = map(int, parts[3:]) if parts[3] else UPDATED
    years = [int(year)] if year else [near.year - 1, near.year, near.year + 1]
    found = []
    for one in years:
        try:
            midnight = datetime(one, int(month), int(day), tzinfo=CN)
        except ValueError:  # 2 月 29 日
            continue
        found.append(midnight + timedelta(hours=hour, minutes=minute))  # 有时写 24:00
    if not found:
        raise ValueError
    return min(found, key=lambda moment: abs(moment - near))


def _midnight(day: date) -> datetime:
    return datetime(day.year, day.month, day.day, tzinfo=CN)


def _through(moment: datetime) -> datetime:
    """截止写到 03:59，这一分钟也算在内；和游戏数据表里写的一样。"""
    return moment.replace(second=59) if moment.minute == 59 else moment


def _span(line: str, day: date) -> tuple[datetime, datetime] | None:
    if not (match := SPAN.search(line)):
        return None
    parts = match.groups()
    try:
        start = _moment(parts[:5], _midnight(day))
        same_day = (str(start.year), str(start.month), str(start.day), *parts[8:])
        end = _through(_moment(parts[5:] if parts[6] else same_day, start))
    except ValueError:
        return None
    return (start, end) if start < end <= start + 2 * NEAR else None


def _since(lines: list[str], day: date) -> datetime | None:
    """只写了从什么时候起，没写到什么时候：长期开放的玩法。"""
    match = next(filter(None, map(SINCE.match, lines)), None)
    return _moment(match.groups(), _midnight(day)) if match else None


def _overall(lines: list[str], day: date) -> tuple[datetime, datetime] | None:
    """这一节自己的时间：标题下面头一行带起止的。"""
    for line in lines:
        if PART.match(line) or STAGE.match(line):
            return None
        if TIMES.match(line):
            return _span(line, day)
    return None


def _stages(lines: list[str], day: date) -> list[tuple[str, datetime, datetime]]:
    """分几段开放的关卡：（叫什么，开始，结束）。有一段的时间读不懂就抛 ValueError：少了头一段，开始的时间就错了。"""
    found = []
    for number, line in enumerate(lines):
        if match := STAGE.match(line):
            span, name = _span(line, day), match[1]
        elif PART.match(line):
            following = lines[number + 1:number + 3]
            span = _span(following[0], day) if following else None
            named = QUOTED.search(following[1]) if len(following) > 1 else None
            name = f"「{named[1] or named[2]}」" if named else ""
        else:
            continue
        if span:
            found.append((name, *span))
        elif PART.match(line) or re.search(r"\d月", line):
            raise ValueError
    return found


def _shop(lines: list[str], day: date) -> datetime | None:
    """【兑换处】一段里写着的开放时间，最晚的那个截止。"""
    ends = []
    for before, line in zip(["", *lines], lines):
        if line.startswith("开放时间") and before.startswith("【") or SHOP_TIMES.match(line):
            if span := _span(line, day):
                ends.append(span[1])
    return max(ends, default=None)


# ── 名字和内容 ───────────────────────────────────────────────────


def _quoted(text: str) -> str:
    match = QUOTED.search(text)
    return (match[1] or match[2]) if match else ""


def _name(heading: str) -> str:
    """「时间啊，向前！」、感谢庆典特别登录活动、跨年纪念限时签到活动。

    标题常写成“大活动，小活动开启”：后半截有名字就用它；没有引号的，前面加上大活动的名字才看得懂。
    """
    heading = re.sub(r"^20\d\d", "", heading).strip()
    head, _, rest = heading.partition("，")
    if head.count("「") > head.count("」") or head.count("【") > head.count("】"):  # 名字里自己带着逗号
        head, rest = heading, ""
    if not rest or GENERIC.fullmatch(rest):
        return _quoted(head) or OPENING.sub("", head)
    part = OPENING.sub("", rest)
    if name := _quoted(rest):  # 【劫尽古今】限时登录活动：只留名字，就和同名的卡池分不开了
        return re.sub(r"[「」【】]", "", part) if DAILY.search(part) else name
    whole = _quoted(head) or head
    return part if part.startswith(whole) else whole + part


def _operators(line: str) -> list[str]:
    """★★★★★★：塔露拉 [限定] \\ 冻河（占6★出率的70%） → 塔露拉、冻河。"""
    names = re.sub(r"（[^）]*）|\[[^\]]*\]", "", line.lstrip("★")).lstrip(" :：")
    return [name.strip() for name in re.split(r"[/\\、]", names) if name.strip()]


def _contents(lines: list[str]) -> tuple[list[str], str]:
    """（6★ UP，没有固定 UP 时的说明）。"""
    text = "\n".join(lines)
    six = [line for line in lines if SIX.match(line)]
    if rated := [line for line in six if RATED_UP.search(line)]:
        return _operators(rated[0]), ""
    if six and LISTED.search(text):
        return [], ALL_SIX.format(names="、".join(_operators(six[0])))
    if FIRST_SIX.search(text):
        return [], FIRST_IS_NEW.format(which=VETERAN if "【中坚寻访】" in text else STANDARD)
    return [], ""


def _label(text: str, kinds: tuple[tuple[str, str], ...]) -> str:
    return next((label for word, label in kinds if word in text), "")


# ── 一节，一篇 ────────────────────────────────────────────────────


def _pool(heading: str, lines: list[str], day: date) -> list[Event]:
    name = _name(heading)
    if CHOSEN.search(name) or not (span := _overall(lines, day)):
        return []
    up, note = _contents(lines)
    kind = _label(heading, POOL_KINDS) or LIMITED_POOL
    return [Event(name=name, kind=kind, pool=True, start=span[0], end=span[1], up=up, note=note)]


def _activity(heading: str, lines: list[str], day: date) -> list[Event]:
    name = _name(heading)
    kind = activity_word(heading) or _label(QUOTED_NAME.sub(" ", heading), KINDS)
    if RERUN in heading:
        name, kind = f"{name}·{RERUN}", f"{kind}·{RERUN}" if kind else ""
    overall, stages = _overall(lines, day), _stages(lines, day)
    if CHAPTER.search(heading):
        overall = next(filter(None, (_span(line, day) for line in lines)), None)
    if not (overall or stages):
        return [Event(name=name, kind=kind, start=start)] if (start := _since(lines, day)) else []
    start = min((opens for _, opens, _ in stages), default=overall[0] if overall else None)
    end = max((closes for _, _, closes in stages), default=overall[1] if overall else None)
    last = max(filter(None, (_shop(lines, day), overall and overall[1])), default=end)
    found = [Event(name=name, kind=kind, start=start, end=end, shop_end=last if last > end else None)]
    for part, opens, _ in stages:
        if opens > start and part:
            found.append(Event(name=f"{name} {NEW_STAGES}{part}", start=opens, instant=True))
    return found


def _sections(notice: Notice) -> list[tuple[str, str, list[str]]]:
    """（标题，横幅，下面的各行）。没有分节的整篇算一节。"""
    sections: list[tuple[str, str, list[str]]] = []
    before, first, text = "", "", []
    for line in notice.lines:
        if line.startswith(PICTURE):
            before = line.removeprefix(PICTURE)
            first = first or before
            continue
        if match := SECTION.match(line):
            sections.append((match[1].strip(), before, []))
        else:
            (sections[-1][2] if sections else text).append(line)
        before = ""
    return sections or [(notice.title, first, text)]


def _online(notice: Notice) -> list[Event]:
    """网页、森空岛上的活动只有一张图，时间写在图里：从公告挂出来那天算起，挂着就还在办。"""
    if notice.lines or not ONLINE.search(notice.title):
        return []
    name = re.sub(r"\s*(?:福利活动|网页活动)?(?:现已)?(?:开启)?$", "", notice.title).strip("《》 ")
    kind = "网页" if "网页" in notice.title else "签到"
    return [Event(name=name, kind=kind, start=_midnight(notice.day), banner=notice.banner, web=True)]


def read(notice: Notice, missed: set[str] | None = None) -> list[Event]:
    """一篇公告里的活动和卡池。"""
    found = _online(notice)
    for heading, banner, lines in _sections(notice) if notice.lines else []:
        if not ("开启" in heading or CHAPTER.search(heading)):
            continue
        events = []
        if not SOLD.search(heading):
            try:
                events = (_pool if POOL.search(heading) else _activity)(heading, lines, notice.day)
            except ValueError:  # 没有名字，或者有一段的时间读不懂
                logger.debug("Arknights official section skipped")
        if (not events and missed is not None and "开启" in heading and any(DATED.search(line) for line in lines)
                and not SOLD.search(QUOTED.sub("", heading)) and not CHOSEN.search(_name(heading))):
            # “家具”等词在活动名里面，也会让这一节被当成买卖跳过。
            missed.add(_name(heading) or heading)
        found += [event.model_copy(update={"banner": banner}) for event in events]
    return found
