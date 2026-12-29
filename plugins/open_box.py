"""两款游戏的开盒指令（/zmd开盒、/mrfz开盒）共用：读指令后面写了什么，算出要看的那一页，给图配按钮，读筛选词里的星级，写养成统计的百分数。

指令后面可以写 @群友、筛选词、"第2页" 和角色序号，先后不限。按钮里放不了真的 @，看群友时用编号（command_words.code_for）代替。
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from difflib import get_close_matches
from typing import TypeVar

from plugins.command_words import code_for, member_of
from priestess import Asked, logger, send_buttons
from priestess.buttons import PAGE_COMMANDS, PAGE_LABEL, PAGE_POSITION, PER_ROW, Rows, page_row, rows_of

Item = TypeVar("Item")

PAGE = "PAGE {}/{}"
COUNT = "共 {} 位干员"
NO_OPERATORS = "没有匹配的干员（持有 {}） · {}"
TITLE = "**干员** 筛选"
UNOWNED = "未拥有"
UNOWNED_WORDS = (UNOWNED, "未持有", "缺失", "缺干员", "unowned")
TRAINING = "养成统计"
TRAINING_WORDS = (TRAINING, "统计", "练度统计", "养成")  # "练度" 是方舟开盒的排序词
NOTHING = "-"
NEARLY = "快练满的"
LACKING = "还差什么"
SANITY = "折合理智"
PRICED = "材料按刷本算"
BESIDES = "另差 "  # 折合不出理智的
ROLE_SUFFIX = " 角色{}"

RARITY = "星级"
SHOWN_RARITY = "{}★"
SHOWN_NAME = "名称：{}"
TWO_NAMES = "一次只能使用一个名称筛选"
BAD_LEVEL = "无效{}：{}"
LEVEL_RANGE = "{}范围必须在 1-{}：{}"
UNKNOWN = "无法识别筛选词：{}{}；筛选词之间请使用空格"
SIMILAR = "；可能是：{}"

ROLE = re.compile(r"(?<!\S)(?:-r|--role)\s*(\d+)(?!\S)", re.I)
PAGE_WORD = re.compile(r"第\s*(\d+)\s*页")
SEPARATORS = re.compile(r"[,，\s]+")
RARITY_WORD = re.compile(r"(.+?)(?:星级|星|★)")
CHINESE_DIGITS = str.maketrans("一二三四五六七八九", "123456789")


# ── 指令后面写了什么 ──────────────────────────────────────────────

def split_page(filters: tuple[str, ...]) -> tuple[tuple[str, ...], int | None]:
    """取最后一个页码，保留其余筛选词的原始分词和顺序。"""
    words = []
    page = None
    i = 0
    while i < len(filters):
        for size in (1, 2, 3):
            if match := PAGE_WORD.fullmatch(" ".join(filters[i : i + size])):
                # 超长页码也要夹到末页，避免超过 Python 的整数转换位数限制。
                page = int(match[1].lstrip("0")[:20] or "0")
                i += size
                break
        else:
            words.append(filters[i])
            i += 1
    return tuple(words), page


def _split_code(filters: tuple[str, ...]) -> tuple[tuple[str, ...], str | None]:
    """只取整词编号，多个编号以最后一个为准。"""
    words = []
    code = None
    for word in filters:
        if match := re.fullmatch(r"#(\d+)", word):
            code = match[1]
        else:
            words.append(word)
    return tuple(words), code


@dataclass(frozen=True)
class CardRequest:
    person: str | None  # 要看的群友（openid）；没写是 None
    role: int | None
    words: tuple[str, ...]  # 筛选词，和 TRAINING_WORDS 里的词
    page: int | None

    @property
    def training(self) -> bool:
        """看养成统计，不看干员列表。"""
        return any(word in TRAINING_WORDS for word in self.words)

    @property
    def filters(self) -> tuple[str, ...]:
        return tuple(word for word in self.words if word not in TRAINING_WORDS)

    @property
    def home(self) -> bool:
        """什么都没筛、也没翻页：带账号的首页。"""
        return not self.words and self.page is None


@dataclass(frozen=True)
class Box:
    """一款游戏的开盒指令。"""

    code: str  # 按钮里的编号属于哪一款：拿到另一款里不认
    command: str  # 按钮发出的指令
    filters: tuple[str, ...]  # 筛选的按钮
    log_name: str
    per_row: int = PER_ROW
    pages_in_words: bool = False  # 按钮发不出时，把翻页的指令写成文字补一条
    hint: str = ""  # 按钮上面多写的一行：按钮里没有的筛选词

    def request(self, asked: Asked) -> CardRequest | None:
        """@ 了几个人时看第一个，只有没有 @ 时才解析按钮编号；编号无效返回 None。"""
        person = asked.mentions[0].id if asked.mentions else None
        text = SEPARATORS.sub(" ", asked.text)
        role = int(match[1].lstrip("0")[:20] or "0") if (match := ROLE.search(text)) else None
        words, page = split_page(tuple(ROLE.sub(" ", text).split()))
        if person is None:
            words, code = _split_code(words)
            if code is not None:
                member = member_of(self.code, code)
                if member is None:
                    return None
                person, saved_role = member
                if role is None:
                    role = saved_role
        return CardRequest(person, role, words, page)

    def buttons(self, request: CardRequest, number: int, total: int, own: bool) -> tuple[str, Rows]:
        """翻页的一行，加上还没写的筛选词。点一个是换成这个条件，不是再加上去。"""
        if own or request.person is None:
            suffix = ROLE_SUFFIX.format(request.role) if request.role is not None else ""
        else:
            # 按钮只能发送纯文字，编号代替 @ 并保留被查人的角色序号。
            suffix = f" #{code_for(self.code, request.person, request.role)}"
        title = TITLE
        rows: Rows = []
        if total > 1:
            command = " ".join((self.command, *request.words))
            rows = page_row(number, total, lambda i: f"{command} {PAGE_LABEL.format(i)}{suffix}")
            title += PAGE_POSITION.format(number, total)
        if self.hint:
            title += f"\n{self.hint}"
        rows += rows_of([
            (word, f"{self.command} {word}{suffix}") for word in self.filters
            if word not in request.words and not (word == TRAINING and request.training)
        ], self.per_row)
        return title, rows

    async def offer(self, request: CardRequest, number: int, total: int, own: bool) -> None:
        """图发出以后挂按钮。发不出也不影响已经发出的图。"""
        try:
            title, rows = self.buttons(request, number, total, own)
            said = ""
            if self.pages_in_words and total > 1:
                said = PAGE_COMMANDS + "　".join(command for _, command in rows[0])
            if not await send_buttons(title, rows, fallback=said):
                logger.warning(f"{self.log_name} buttons not sent")
        except Exception as e:
            logger.warning(f"{self.log_name} buttons failed: {type(e).__name__}")


def page_of(items: list[Item], requested: int | None, per_page: int) -> tuple[list[Item], int, int]:
    """要看的那一页、它是第几页、一共几页。"""
    total = max(1, (len(items) + per_page - 1) // per_page)
    number = min(requested or 1, total)
    start = (number - 1) * per_page
    return items[start : start + per_page], number, total


# ── 养成统计 ──────────────────────────────────────────────────────

def average(values: Iterable[float | None]) -> float | None:
    """平均，None 不算；一个都没有是 None。"""
    counted = [value for value in values if value is not None]
    return sum(counted) / len(counted) if counted else None


def percent(value: float | None) -> str:
    """只有真的满了才写 100%；没有东西可算写 "-"。"""
    if value is None:
        return NOTHING
    return f"{min(99, round(value * 100)) if value < 1 else 100}%"


def lacking(items: Iterable[str]) -> str:
    """还差的几样，每一样不拆成两行。"""
    return " · ".join(f"<span>{item}</span>" for item in items)


def lacking_title(filtered: bool, priced: bool) -> tuple[str, str]:
    """列着还差什么的那一块的标题，和标题旁边的说明。写了筛选词的不叫快练满的；priced 是写着理智，说明怎么算的。"""
    title, *said = filter(None, ("" if filtered else NEARLY, LACKING, PRICED if priced else ""))
    return title, "，".join(said)


def amount(value: float) -> str:
    """折合多少理智，一万起写成万。"""
    return f"{value / 10000:.1f} 万" if value >= 10000 else f"{value:,.0f}"


def price(left: float) -> str:
    """还差的材料约多少理智：一千以上写到百位，不到的写到十位；不差材料时是空的。"""
    return f"约 {max(round(left, -2 if left >= 1000 else -1), 10):,.0f} 理智" if left >= 1 else ""


# ── 筛选词 ───────────────────────────────────────────────────────

def parse_levels(text: str, label: str, highest: int = 6) -> set[int]:
    """读出 "5" 或者 "3-5" 这样的星级、潜能，最高是 highest。读不懂抛 ValueError，文字直接回给成员。"""
    text_range = text.replace("~", "-").removesuffix("星").removesuffix("潜")
    first, dash, last = text_range.partition("-")
    try:
        low, high = sorted((int(first), int(last if dash else first)))
    except ValueError:
        raise ValueError(BAD_LEVEL.format(label, text)) from None
    if low < 1 or high > highest:
        raise ValueError(LEVEL_RANGE.format(label, highest, text_range if dash else low))
    return set(range(low, high + 1))


def rarity_text(word: str) -> str | None:
    """"6星"、"五星"、"4-5★" 里写的是哪几星；不是星级的词是 None。也有名字以"星"结尾的干员，由调用的地方先认。"""
    match = RARITY_WORD.fullmatch(word)
    return match[1].translate(CHINESE_DIGITS) if match else None


def high_first(levels: frozenset[int]) -> str:
    return "/".join(str(level) for level in sorted(levels, reverse=True))


def unknown(token: str, known: Mapping[str, str]) -> ValueError:
    """认不出的筛选词该回的话。known 是认得的词 → 它的意思，几个写法可能是同一个意思，只提一次。"""
    known = {TRAINING: TRAINING, **known}
    similar = get_close_matches(token.casefold(), known, n=3, cutoff=0.5)
    hint = SIMILAR.format("、".join(dict.fromkeys(known[found] for found in similar))) if similar else ""
    return ValueError(UNKNOWN.format(token, hint))
