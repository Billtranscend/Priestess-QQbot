"""两款游戏的开盒指令（/zmd开盒、/mrfz开盒）共用：读指令后面写了什么，算出要看的那一页，给图配按钮，读筛选词里的星级。

指令后面可以写 @群友、筛选词、"第2页" 和角色序号，先后不限。按钮里放不了真的 @，看群友时用编号（strict_command.code_for）代替。
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from difflib import get_close_matches
from typing import TypeVar

from nonebot import logger
from nonebot.adapters import Message
from nonebot.exception import MatcherException

from plugins import quick_buttons
from plugins.strict_command import code_for, member_of

Item = TypeVar("Item")

PAGE = "PAGE {}/{}"
COUNT = "共 {} 位干员"
NO_OPERATORS = "没有匹配的干员（持有 {}） · {}"
TITLE = "**干员** 筛选"
UNOWNED = "未拥有"
UNOWNED_WORDS = (UNOWNED, "未持有", "缺失", "缺干员", "unowned")
ROLE_SUFFIX = " 角色{}"

RARITY = "星级"
SHOWN_RARITY = "{}★"
SHOWN_NAME = "名称：{}"
TWO_NAMES = "一次只能使用一个名称筛选"
BAD_LEVEL = "无效{}：{}"
LEVEL_RANGE = "{}范围必须在 1-6：{}"
UNKNOWN = "无法识别筛选词：{}{}；筛选词之间请使用空格"
SIMILAR = "；可能是：{}"

ROLE = re.compile(r"(?<!\S)(?:-r|--role)\s*(\d+)(?!\S)", re.I)
PAGE_WORD = re.compile(r"第\s*(\d+)\s*页")
SEPARATORS = re.compile(r"[,，\s]+")
RARITY_WORD = re.compile(r"(.+?)(?:星级|星|★)")
CHINESE_DIGITS = str.maketrans("一二三四五六", "123456")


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
    platform_id: str | None  # 要看的群友；没写是 None
    role: int | None
    words: tuple[str, ...]  # 筛选词
    page: int | None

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
    per_row: int = quick_buttons.PER_ROW
    pages_in_words: bool = False  # 按钮发不出时，把翻页的指令写成文字补一条

    def request(self, message: Message, arg: Message) -> CardRequest | None:
        """按原消息取第一个成员，只有没有 @ 时才解析按钮编号；编号无效返回 None。"""
        at = next(
            (str(seg.data["qq"]) for seg in message if seg.type == "at" and seg.data.get("qq") not in (None, "all")),
            None,
        )
        text = " ".join(seg.data["text"] for seg in arg if seg.type == "text")
        role = int(match[1].lstrip("0")[:20] or "0") if (match := ROLE.search(text)) else None
        words, page = split_page(tuple(ROLE.sub(" ", text).split()))
        if at is None:
            words, code = _split_code(words)
            if code is not None:
                member = member_of(self.code, code)
                if member is None:
                    return None
                at, saved_role = member
                if role is None:
                    role = saved_role
        return CardRequest(at, role, words, page)

    def buttons(self, request: CardRequest, number: int, total: int, own: bool) -> tuple[str, quick_buttons.Rows]:
        """翻页的一行，加上还没写的筛选词。点一个是换成这个条件，不是再加上去。"""
        if own or request.platform_id is None:
            suffix = ROLE_SUFFIX.format(request.role) if request.role is not None else ""
        else:
            # 按钮只能发送纯文字，编号代替 @ 并保留被查人的角色序号。
            suffix = f" #{code_for(self.code, request.platform_id, request.role)}"
        title = TITLE
        rows: quick_buttons.Rows = []
        if total > 1:
            command = " ".join((self.command, *request.words))
            rows = quick_buttons.page_row(
                number, total, lambda i: f"{command} {quick_buttons.PAGE_LABEL.format(i)}{suffix}"
            )
            title += quick_buttons.PAGE_POSITION.format(number, total)
        rows += quick_buttons.rows_of([
            (word, f"{self.command} {word}{suffix}") for word in self.filters if word not in request.words
        ], self.per_row)
        return title, rows

    async def offer(self, request: CardRequest, number: int, total: int, own: bool) -> None:
        """图发出以后挂按钮。发不出也不影响已经发出的图。"""
        try:
            title, rows = self.buttons(request, number, total, own)
            said = ""
            if self.pages_in_words and total > 1:
                said = quick_buttons.PAGE_COMMANDS + "　".join(command for _, command in rows[0])
            if not await quick_buttons.send_buttons(title, rows, fallback=said):
                logger.warning(f"{self.log_name} buttons not sent")
        except MatcherException:
            raise
        except Exception as e:
            logger.warning(f"{self.log_name} buttons failed: {type(e).__name__}")


def page_of(items: list[Item], requested: int | None, per_page: int) -> tuple[list[Item], int, int]:
    """要看的那一页、它是第几页、一共几页。"""
    total = max(1, (len(items) + per_page - 1) // per_page)
    number = min(requested or 1, total)
    start = (number - 1) * per_page
    return items[start : start + per_page], number, total


# ── 筛选词 ───────────────────────────────────────────────────────

def parse_levels(text: str, label: str) -> set[int]:
    """读出 "5" 或者 "3-5" 这样的星级、潜能。读不懂抛 ValueError，文字直接回给成员。"""
    text_range = text.replace("~", "-").removesuffix("星").removesuffix("潜")
    first, dash, last = text_range.partition("-")
    try:
        low, high = sorted((int(first), int(last if dash else first)))
    except ValueError:
        raise ValueError(BAD_LEVEL.format(label, text)) from None
    if low < 1 or high > 6:
        raise ValueError(LEVEL_RANGE.format(label, text_range if dash else low))
    return set(range(low, high + 1))


def rarity_text(word: str) -> str | None:
    """"6星"、"五星"、"4-5★" 里写的是哪几星；不是星级的词是 None。也有名字以"星"结尾的干员，由调用的地方先认。"""
    match = RARITY_WORD.fullmatch(word)
    return match[1].translate(CHINESE_DIGITS) if match else None


def high_first(levels: frozenset[int]) -> str:
    return "/".join(str(level) for level in sorted(levels, reverse=True))


def unknown(token: str, known: Mapping[str, str]) -> ValueError:
    """认不出的筛选词该回的话。known 是认得的词 → 它的意思，几个写法可能是同一个意思，只提一次。"""
    similar = get_close_matches(token.casefold(), known, n=3, cutoff=0.5)
    hint = SIMILAR.format("、".join(dict.fromkeys(known[found] for found in similar))) if similar else ""
    return ValueError(UNKNOWN.format(token, hint))
