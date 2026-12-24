"""回答下面挂按钮；按钮发不出时改发文字。菜单用过了、没人理会的，撤回。

点一下按钮，就以成员本人的名义发出一条指令（而且是真的 @ 了我，所以在任何群都能用）：

    await send_buttons("竞速榜 · 请选择", [[("本周回响", "/回响竞速")], [("幽影刻形", "/丰碑竞速 幽影刻形")]], fallback=TEXT_MENU)

每个 send_buttons 要么带 fallback，要么在上一行写明“# 无文字兜底：<原因>”。

一条消息最多五行、每行五个按钮，一行超过三个在手机上就不好看了。放不下的行接着发第二、第三条消息（"标题（2/3）"）；
连这样都放不下的就不用按钮了，改发 fallback 的文字。rows_of 把一串按钮排成行，rows_fit 给长标签留更多位置。

菜单（按钮消息，和带 recall_text=True 在群里发的文字菜单）在这里撤回，调用方不用管：问的人发出了其中一条指令，回答发出后就撤；
群里没人理会的，MENU_IDLE_SECONDS 后撤，等不到就停机的停机时撤。下面带着按钮的答复（“办好了”之类）用 stay=True：
没人点就一直留着，问的人点了才撤。
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field

from loguru import logger

from . import answers, bot
from .qq.api import Chat, PlatformError
from .qq.content import PER_ROW as PLATFORM_PER_ROW
from .qq.content import ROWS as ROWS_PER_MESSAGE
from .qq.content import Button, Card, Hints
from .qq.events import Message
from .qq.outbox import NotSent, Sent

Rows = list[list[Button]]
PAGE_LABEL = "第{}页"
PREVIOUS_PAGE = "上一页"
NEXT_PAGE = "下一页"
PAGE_POSITION = "（第 {}/{} 页）"
PAGE_COMMANDS = "翻页："
MESSAGES_AT_MOST = 3  # 一条回答后面最多跟这么多条按钮消息；更长的选项交给文字菜单
PER_ROW = 3
LABEL_FITS = {2: 9, 3: 4}  # 一行的按钮数 -> 这一行在手机上还能完整显示的最长标签字数（估计值）

MENU_RECALL_SECONDS = 110  # 菜单在这段时间内被选了才撤：平台只让撤回约两分钟内的消息
MENU_IDLE_SECONDS = 90
SHUTDOWN_RECALL_SECONDS = 3  # 停机时最多等这么久，不耽误停机


# ── 排按钮 ────────────────────────────────────────────────────

def page_row(number: int, total: int, command: Callable[[int], str]) -> Rows:
    """五页以内列出其他各页，更多时只列相邻页。"""
    if total <= 1:
        return []
    if total <= 5:
        return [[(PAGE_LABEL.format(i), command(i)) for i in range(1, total + 1) if i != number]]
    nearby = [(PREVIOUS_PAGE, command(number - 1))] if number > 1 else []
    if number < total:
        nearby.append((NEXT_PAGE, command(number + 1)))
    return [nearby]


def rows_of(buttons: list[Button], per_row: int = PER_ROW) -> Rows:
    """按给定顺序把按钮排成每行 per_row 个。"""
    return [buttons[i : i + per_row] for i in range(0, len(buttons), per_row)]


def rows_fit(buttons: list[Button]) -> Rows:
    """按给定顺序、按标签长度排行：短的一行三个，稍长的一行两个，很长的独占一行。"""
    rows: Rows = []
    for button in buttons:
        row = rows[-1] if rows else None
        if row is not None and len(row) < PER_ROW and max(len(b[0]) for b in [*row, button]) <= LABEL_FITS[len(row) + 1]:
            row.append(button)
        else:
            rows.append([button])
    return rows


def pages_of(rows: Rows) -> list[Rows] | None:
    """把各行切成几条消息；超过一条回答后允许跟的数量时是 None。"""
    rows = [row[:PLATFORM_PER_ROW] for row in rows if row]
    pages = [rows[i : i + ROWS_PER_MESSAGE] for i in range(0, len(rows), ROWS_PER_MESSAGE)]
    return pages if 0 < len(pages) <= MESSAGES_AT_MOST else None


def _spaced(text: str) -> str:
    """空白规整成一个空格：按钮或菜单里的指令，和成员发的文字按这个样子比。"""
    return " ".join(text.split())


# ── 发 ──────────────────────────────────────────────────────

async def send_buttons(title: str | list[str], rows: Rows, *, fallback: str = "", recall_text: bool = False,
                       stay: bool = False) -> bool:
    """回答 title（markdown，别人写的字先过 escaped），下面挂上按钮。什么都没发出时是 False。

    按钮要分几条消息时，title 可以是每条各自的文字，否则每条都用同一段，后面标上第几条。
    fallback 是按钮发不出时（放不下，或平台不收）代替它的文字菜单，它也发不出去时照常抛出。
    """
    if await _send_cards(title, rows, stay):
        return True
    commands = [button[1] for row in rows for button in row]
    return bool(fallback) and await send_menu(fallback, commands, recall_text=recall_text)


async def _send_cards(title: str | list[str], rows: Rows, stay: bool) -> bool:
    if (pages := pages_of(rows)) is None:
        return False
    about = answers.current.get()
    for number, page in enumerate(pages, 1):
        try:
            sent = await answers.answer(Card(_title(title, number, len(pages)), page))
        except NotSent as e:  # 按钮只是附加的：由纯文字代替。没等到回答的多半已经到了，不再补一遍文字
            if e.unclear:
                return True
            rest = f"{number - 1} of {len(pages)} messages of them went out" if number > 1 else "the plain text is used"
            logger.info(f"Buttons: not sent ({e}); {rest}")
            return number > 1
        if isinstance(about, Message):
            _keep(about, sent, [button[1] for row in page for button in row], timed=not stay)
    return True


def _title(title: str | list[str], number: int, pages: int) -> str:
    if isinstance(title, list):
        return title[number - 1] if len(title) == pages else title[0]
    return title if pages == 1 else f"{title}（{number}/{pages}）"


async def send_menu(text: str, commands: Iterable[str] = (), *, recall_text: bool = False) -> bool:
    """回答一个文字菜单。带 recall_text=True 在群里发的，和按钮菜单一样撤回。"""
    about, sent = answers.current.get(), await answers.answer(text)
    if recall_text and isinstance(about, Message) and about.in_group:
        _keep(about, sent, commands, timed=True)
    return True


async def send_hints(text: str, commands: list[str]) -> bool:
    """私聊里回答 text，下面列出点一下就发出去的指令（显示的就是发出的，所以每条都得完整）。发不出时是 False。"""
    if not commands or answers.current.get().ticket.chat.kind != "private":
        return False
    try:
        await answers.answer(Hints(text, commands))
    except NotSent as e:
        logger.info(f"Buttons: suggested commands not sent ({e})")
        return False
    return True


# ── 撤回菜单 ───────────────────────────────────────────────────

@dataclass(eq=False)
class Menu:
    """回答同一条消息时发出的菜单；分几条发的也算一个。"""

    about: Message
    sent_at: float
    sent: list[Sent] = field(default_factory=list)
    commands: set[str] = field(default_factory=set)
    timer: asyncio.Task[None] | None = None  # 群里没人理会时到点撤


_menus: dict[Chat, list[Menu]] = {}  # 还撤得回的
_recalling: set[asyncio.Task[None]] = set()


def _keep(about: Message, sent: Sent, commands: Iterable[str], *, timed: bool) -> None:
    """记下刚发的菜单：选过了，或者到点了，就撤回。"""
    for old in [menu for kept in _menus.values() for menu in kept if _too_late(menu)]:  # 没有计时的（私聊里的）没人理会，也不能一直记着
        _drop(old)
    menus = _menus.setdefault(about.chat, [])
    if (menu := next((menu for menu in menus if menu.about is about), None)) is None:
        menus.append(menu := Menu(about, time.monotonic()))
    menu.sent.append(sent)
    menu.commands |= {_spaced(command) for command in commands if command.strip()}
    if timed and about.in_group and menu.timer is None:
        menu.timer = asyncio.create_task(_recall_when_idle(menu))


def _too_late(menu: Menu) -> bool:
    return time.monotonic() - menu.sent_at > MENU_RECALL_SECONDS


def _recall_chosen(about: Message) -> None:
    """问的人发出了菜单里的某条指令，已经回答了：撤掉那个菜单。别人发的不算，可能是他自己打的同一条指令。"""
    for menu in [*_menus.get(about.chat, ())]:
        if _too_late(menu):
            _drop(menu)
        elif menu.about is not about and menu.about.sender == about.sender and about.said in menu.commands:
            _drop(menu)
            task = asyncio.create_task(_recall(menu, "clicked"))  # 在后台撤，不耽误回答
            _recalling.add(task)
            task.add_done_callback(_recalling.discard)


def _drop(menu: Menu) -> None:
    menus = _menus.get(menu.about.chat, [])
    if menu in menus:
        menus.remove(menu)
    if not menus:
        _menus.pop(menu.about.chat, None)
    if menu.timer is not None and menu.timer is not asyncio.current_task():
        menu.timer.cancel()


async def _recall_when_idle(menu: Menu) -> None:
    await asyncio.sleep(MENU_IDLE_SECONDS)
    _drop(menu)
    await _recall(menu, "timer")


async def _recall(menu: Menu, why: str) -> None:
    kind, recalled = menu.about.chat.kind, False
    for sent in menu.sent:
        try:
            await bot.outbox.recall(sent)
            recalled = True
        except PlatformError as e:  # 例如已经超过平台允许撤回的时间
            logger.info(f"Buttons: a menu message not recalled ({kind}, {why}: {e})")
    if recalled:
        logger.info(f"Menu recalled ({kind}, {why})")


async def recall_open_menus() -> None:
    """停机前撤回群里还等着到点撤的菜单：计时只在内存里，重启后就没人撤了。要在和平台断开之前做。"""
    menus = [menu for kept in _menus.values() for menu in kept if menu.timer is not None]
    for menu in menus:
        _drop(menu)
    try:
        async with asyncio.timeout(SHUTDOWN_RECALL_SECONDS):
            await asyncio.gather(*(_recall(menu, "shutdown") for menu in menus))
    except TimeoutError:
        logger.info("Buttons: not every menu was recalled at shutdown")


answers.answered.append(_recall_chosen)
