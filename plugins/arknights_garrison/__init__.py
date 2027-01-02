"""明日方舟 卫戍协议：/卫 [@用户]（战绩）和 /卫戍榜（每天 10:30 刷新的奖杯榜）。赛季名取自森空岛的资源表。

战绩由 plugins.skland 的接口读取，图上的内容由 view.py 一次算好，按 /mrfz开盒 的明日方舟风格绘制，每个图标都写上名字和数字（render.py）。
资源表约 500 KB，在内存里缓存一小时，战绩每次查询时现取。森空岛只给最近 100 局：每次读到的对局摘要存进 HISTORY
（season.py，一个 SQLite 库，长期保存），常用策略、常用盟约、Boss 击杀和游戏时长按本赛季记录到的对局算；每天统计卫戍榜后
删掉不再绑定的角色的记录。官方的奖杯和场次只算到当天 0 点，之后结束的对局由 live.py 补上，/卫 和卫戍榜都是最新的。

/卫 的选项用中文：全部（全部记录）、收藏（收藏的对局）、详情 [第几局]（不带数字时列出各局供点选）、标识（哪些策略有彩标）。
图下面跟着这些选项的按钮；看群友时按钮带编号认人（plugins/command_words.py 的 code_for），和看自己的一样翻页。

/卫戍榜 不分群（与 /zmd欧非榜 相同）：每天 10:30（避开夜间签到）
用每个成员自己的森空岛登录读取他每个明日方舟角色的战绩，奖杯最多的角色上榜（/卫 仍查默认角色），
每个出口最多 WORKERS 个成员同时读，只保存榜单要用的几个数字；网络出错没读到的成员，等其他人都读完、隔 RETRY_PAUSE 秒再读一遍；
还是一个角色也没读到时沿用他上一次的数字。成员可以发 /卫戍榜 更新 只更新自己（5 分钟一次）；超级用户可以发 /卫戍榜 刷新 立即统计一次（在服务器上则是放一个 recount 文件再重启）。
本群成员显示群名片并标“本群”，其他人显示游戏内的名字；/卫戍榜 退出 / 加入 控制自己是否上榜。
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import re
import time
from collections import Counter
from collections.abc import Awaitable, Iterable
from dataclasses import asdict
from functools import partial

from sqlalchemy import select

from plugins import ef_theme
from plugins import skland_exits as exits
from plugins.arknights_roster.tiles import AVATAR_TIMEOUT, _avatar, fill_avatars
from plugins.command_words import CODE_EXPIRED, MENTION_NOT_SEEN, code_for, glues, member_of, typed_mention
from plugins.members import MemberId, lists, member_id, members_by_openid, names_here, roster
from plugins.shared import write_json
from plugins.skland.api import SklandAPI
from plugins.skland.db_handler import keep_tokens
from plugins.skland.errors import NotPlayed, SklandException, SklandUnreachable
from plugins.skland.model import Character, CharacterDefault, SkUser
from plugins.skland.replies import check_user_character, gone_text, refused
from plugins.skland.schemas.account import CRED
from plugins.skland.schemas.garrison import GarrisonData, GarrisonResources
from plugins.skland.services.auth import refresh_credentials
from plugins.skland_away import paused_owners
from plugins.skland_roles import other_roles
from priestess import Asked, AsyncSession, answer, command, finish, logger, send_buttons
from priestess.app import in_background, on_start, scheduler
from priestess.buttons import Rows, page_row, rows_fit, rows_of
from priestess.database import get_session
from priestess.paths import data_dir
from priestess.qq.outbox import NotSent

from . import render
from .season import History
from .stats import Standing, ranked, standing
from .view import Record, View, build

RESOURCE_MAX_AGE = 3600
MISSING_RETRY = 300  # 旧赛季的收藏可能长期找不到，不能每次查询都重取
BOARD_FILE = data_dir("arknights_garrison") / "board.json"
OPTOUT_FILE = data_dir("arknights_garrison") / "optout.json"
HISTORY = History(data_dir("arknights_garrison") / "history.sqlite3")  # 各赛季记录到的对局摘要
RECOUNT_FILE = data_dir("arknights_garrison") / "recount"  # 有这个文件时，启动后统计一次（统计开始前删掉）；内容为 multi 时只读多角色成员
BOARD_VERSION = 1
WORKERS = 5  # 每天统计时每个出口同时读取的成员数
COLLECT_PAUSE = 1.0  # 每天统计时同一个 worker 两次读取之间的秒数
RETRY_PAUSE = 30  # 统计时网络出错的成员，全部读完后隔多少秒再读一遍
NETWORK = "网络请求失败"  # 战绩或刷新凭证的请求超时、连不上：最后再读一遍
DETAIL = re.compile(r"^(?:详情|第)\s*(\d+)?\s*局?$")
PAGE = re.compile(r"^第\s*(\d+)\s*页$")
CODE = re.compile(r"#(\d{4})")  # 看群友时按钮带的编号
CODES = "garrison"  # 编号是哪几条指令共用的
MENU_PER_ROW = 4  # 单局详情的下一级，一行放几局
BADGE_WORDS = ("标识", "彩标", "策略标识")
USAGE = "用法：/卫，后面可加 全部（翻页：第2页）、收藏、标识、第几局（如 /卫 3）；看群友的在最后 @ 他，看别的角色加 角色序号（如 /卫 角色2）"
NO_GAMES = "还没有{}的记录"
OTHER_NO_GAMES = "对方" + NO_GAMES
NEVER_PLAYED = "这个角色还没有{}的对局记录"
LOOK_AT = "看 {}"  # 他的另一个角色
NOT_FETCHED = "卫戍协议战绩获取失败，请稍后再试；如果一直失败，可能需要重新绑定森空岛"
NOT_DRAWN = "卫戍协议战绩生成失败，请稍后再试"


# ---------------------------------------------------------------- 数据


@refresh_credentials
async def _fetch_resources(user: SkUser) -> GarrisonResources:
    return await SklandAPI.ark_garrison_resources(CRED(cred=user.cred, token=user.cred_token))


def season_title() -> str:
    """“卫戍协议·赛季名”，赛季名取自森空岛的资源表（换赛季后跟着变）；还没取到资源表时只说“卫戍协议”。"""
    versions = _resources[1].resources if _resources else []
    name = versions[0].versionInfo.seasonName.strip() if versions else ""
    return f"卫戍协议·{name}" if name else "卫戍协议"


@refresh_credentials
async def _fetch_data(user: SkUser, uid: str, activity: str) -> GarrisonData:
    return await SklandAPI.ark_garrison(CRED(cred=user.cred, token=user.cred_token), uid=uid, activity_id=activity)


_resources: tuple[float, GarrisonResources] | None = None
_next_retry = 0.0
_resource_lock = asyncio.Lock()  # 统计时几个 worker 可能同时发现要更新，只让一个去取


async def resources_for(user: SkUser, missing: GarrisonResources | None = None) -> GarrisonResources:
    """当前赛季的资源表：缓存 RESOURCE_MAX_AGE 秒；过期时重新取，取不到就先用旧的。"""
    global _resources, _next_retry
    async with _resource_lock:
        if _resources:
            if missing is not None:
                if missing is not _resources[1] or time.monotonic() < _next_retry:
                    return _resources[1]
                _next_retry = time.monotonic() + MISSING_RETRY
            elif time.time() - _resources[0] < RESOURCE_MAX_AGE:
                return _resources[1]
        try:
            fresh = await _fetch_resources(user)
        except Exception:
            if _resources:
                logger.warning("Arknights stronghold: resource table not refreshed; the kept one is used")
                return _resources[1]
            raise
        _resources = (time.time(), fresh)
        return fresh


async def view_of(user: SkUser, character: Character, **choice) -> View:
    """取一个角色的战绩，存下读到的对局，算好图上的内容（choice：record_index / favored）。"""
    res = await resources_for(user)
    activity = res.current_activity_id
    data = await _fetch_data(user, character.uid, activity)
    games = [*data.history.records, *data.history.favourRecords]
    if any(g.versionId and not res.for_version(g.versionId, g.activityId) for g in games):
        res = await resources_for(user, missing=res)
        if res.current_activity_id != activity:
            activity = res.current_activity_id
            data = await _fetch_data(user, character.uid, activity)
            games = [*data.history.records, *data.history.favourRecords]
    kept = HISTORY.remember(activity, str(character.uid), games)
    return build(
        data, res, kept, uid=str(character.uid), server_name=character.server_name,
        channel_master_id=character.channel_master_id, now=time.time(), **choice,
    )


def parse_choice(text: str) -> dict | str | None:
    """/卫 后面的中文选项 -> {"show_all"/"page"/"favored"/"badges"/"record_index"/"role"/"code"}（单独一个数字也是第几局；"角色2"
    在认指令之前已经换成 "-r 2"）；"详情" 不带数字时为 "menu"；认不出时为 None。"""
    words = text.split()
    choice: dict = {}
    menu = False
    i = 0
    while i < len(words):
        word = words[i]
        following = words[i + 1] if i + 1 < len(words) and words[i + 1].isdecimal() else None
        if word in ("-r", "--role") and following:
            choice["role"] = int(following)
            i += 1
        elif word == "全部":
            choice["show_all"] = True
        elif page := PAGE.match(word):  # /卫 第2页：全部记录的第 2 页
            choice.update(show_all=True, page=int(page.group(1)))
        elif word == "收藏":
            choice["favored"] = True
        elif word in BADGE_WORDS:
            choice["badges"] = True
        elif code := CODE.fullmatch(word):
            choice["code"] = code[1]
        elif match := DETAIL.match(word):
            number = match.group(1) or following
            if number is None:
                menu = True
            else:
                choice["record_index"] = int(number)
                i += 1 if not match.group(1) and following else 0
        elif word.isdecimal():  # /卫 3：第 3 局
            choice.setdefault("record_index", int(word))
        else:
            return None
        i += 1
    if menu and "record_index" not in choice:
        return {**choice, "menu": True}
    return choice


# ---------------------------------------------------------------- /卫

GLUED = ("全部", "收藏", "详情", "第", "角色", "-r", *BADGE_WORDS)  # 可以紧挨着指令名写的选项；"/卫生" 之类不算


def _command(*words: str, whose: str) -> str:
    """按钮发出的指令。whose 写在最后，和 @ 一样："角色2"，看群友时是编号 "#1234"，看自己的默认角色是空的。"""
    return " ".join(filter(None, ("/卫", *words, whose)))


def _buttons(*, favored: bool, whose: str = "") -> list[tuple[str, str]]:
    """图下面的按钮：全部 / 收藏 / 单局详情 / 策略标识。"""
    some = "收藏" if favored else ""
    return [("全部记录", _command(some, "全部", whose=whose)),
            ("最近的对局", _command(whose=whose)) if favored else ("收藏的对局", _command("收藏", whose=whose)),
            ("单局详情", _command(some, "详情", whose=whose)), ("策略标识", _command("标识", whose=whose))]


def _page_buttons(number: int, total: int, *, favored: bool, whose: str = "") -> list[list[tuple[str, str]]]:
    """全部记录翻页：五页以内直接列出其他各页，更多时给上一页、下一页。"""
    return page_row(number, total, lambda i: _command("收藏" if favored else "", f"第{i}页", whose=whose))


def _records_on(view: View, days: list[render.Day]) -> list[Record]:
    """一张图上的各局；days 是排在这一张上的。"""
    return view.records(days[0].start, days[-1].stop) if days else []


def _detail_menu(view: View, page: int, *, whose: str = "") -> tuple[str, Rows, str]:
    """「单局详情」的下一级：和全部记录同样分页。按钮是每局的编号和奖杯涨跌，最后一行翻页；
    策略和叠了层的盟约放不进按钮，写在上方的文字里，一局一行（行首不能是 #，QQ 会当成标题）。
    返回 (文字, 按钮, 按钮发不出时的文字菜单：同样的各局，不用 markdown，末尾写明怎么选、怎么翻页)；
    没有对局时按钮为空，文字是一句说明。"""
    pages = render.paginate(view.games)
    total = len(pages)
    page = min(max(page, 1), total)
    command = partial(_command, "收藏" if view.favored else "", whose=whose)
    games = _records_on(view, pages[page - 1])
    if not games:
        nothing = "没有收藏的对局" if view.favored else "没有对局记录"
        return nothing, [], nothing
    head = "选一局查看详情" + (f"（第 {page}/{total} 页）" if total > 1 else "")
    lines = []
    for r in games:
        layered = " · ".join(f"{c.name} {c.layer}" for c in r.covenants if c.layer)  # 层数高的已经在前
        lines.append((f"{r.index:02d}", r.strategy.name, layered or "没有叠层的盟约"))
    rows = rows_of([(f"#{r.index:02d} {render.signed(r.trophy_change)}", command(f"{r.index}")) for r in games], MENU_PER_ROW)
    turns = [("上一页", command("详情", f"第{page - 1}页"))] if page > 1 else []
    turns += [("下一页", command("详情", f"第{page + 1}页"))] if page < total else []
    if turns:
        rows.append(turns)
    how = f"发送 /卫 加编号查看，例如 {command(str(games[0].index))}" + ("；" + "，".join(f"{label} {line}" for label, line in turns) if turns else "")
    text = "\n".join([head] + [f"{number} **{name}**：{bonds}" for number, name, bonds in lines])
    words = "\n".join([head] + [f"{number} {name}：{bonds}" for number, name, bonds in lines] + [how])
    return text, rows, words


def _next_steps(
    *, favored: bool, whose: str, show_all: bool, page: int | None, total: int, badges: bool = False,
) -> tuple[str, Rows]:
    """图后的下一步：(标题, 按钮)。概览后是全部 / 收藏 / 单局详情 / 策略标识；全部记录的一页（page）后是其他各页、
    这一页的单局详情、返回概览；策略标识后是返回概览。"""
    if badges:
        return "还可以查看", rows_fit([("返回概览", _command(whose=whose))])
    if not show_all:
        return "还可以查看", rows_fit(_buttons(favored=favored, whose=whose))
    some = "收藏" if favored else ""
    back = rows_fit([("单局详情", _command(some, "详情", f"第{page}页" if page else "", whose=whose)), ("返回概览", _command(some, whose=whose))])
    return f"第 {page}/{total} 页", _page_buttons(page, total, favored=favored, whose=whose) + back


async def _avatars(records: Iterable[Record]) -> dict[str, str]:
    """只补本次要画的头像，多页共用等待上限。"""
    char_ids = {o.char_id for r in records for o in r.operators}
    avatars: dict[str, str] = {}
    try:
        await asyncio.wait_for(fill_avatars(char_ids, cached=avatars), timeout=AVATAR_TIMEOUT)
    except Exception as e:
        logger.warning(f"Arknights stronghold avatars unavailable: {type(e).__name__}")
    # 带皮肤标记的编号、其他请求并发补好的头像仍按原规则查找。
    for char_id in char_ids:
        if char_id not in avatars:
            avatars[char_id] = _avatar(char_id)
    return avatars


async def _page(view: View, number: int | None, page: int | None, pages: list[list[render.Day]], badges: bool) -> str:
    """要画的那一张：策略标识，第 number 局，全部记录的第 page 页，都没写是概览。"""
    if badges:
        return render.badges_page(view)
    if number is not None:
        [record] = view.records(number - 1, number)
        return render.detail(view, record, await _avatars([record]))
    days = render.recent(view.games) if page is None else pages[page - 1]
    records = _records_on(view, days)
    avatars = await _avatars(records)
    if page is None:
        return render.summary(view, days, records, avatars)
    return render.records_page(view, days, records, avatars, page=page, page_total=len(pages), now=time.time())


async def _drawn(page: Awaitable[str], height: int) -> bytes:
    """画好的图，至少有 height 高。画不出来时说一句，指令到此为止。"""
    try:
        return await ef_theme.render_page(await page, render.WIDTH, height=height, scale=render.SCALE, quality=render.QUALITY)
    except Exception as e:
        logger.opt(exception=e).warning(f"Arknights stronghold card failed: {type(e).__name__}")
        await finish(NOT_DRAWN)


async def _offer_games(view: View, page: int, whose: str, about_other: bool) -> None:
    """列出各局供点选。"""
    text, rows, words = _detail_menu(view, page, whose=whose)
    if rows:
        await send_buttons(text, rows, fallback=words)
    else:  # 没有可选的对局
        await answer(words, at_sender=not about_other, reply_to=about_other)


async def _look_at_others(session: AsyncSession, owner_id: int) -> Rows:
    """默认角色没有记录时下面挂的按钮：直接看他别的方舟角色，不用先切换。"""
    others = await other_roles(session, owner_id, "arknights")
    rows = rows_fit([(LOOK_AT.format(role.nickname), _command(whose=f"角色{number}")) for number, role in others])
    await session.close()
    return rows


async def _asked_view(session: AsyncSession, user: SkUser, character: Character, own: bool, **choice) -> View:
    """指令要看的战绩；取不到时说为什么，指令到此为止。没打过的抛 NotPlayed。"""
    try:
        view = await view_of(user, character, **choice)
        await keep_tokens(session, "Arknights stronghold")
        return view
    except NotPlayed:
        raise
    except SklandException as e:
        logger.warning(f"Arknights stronghold: query failed ({type(e).__name__})")
        await finish(await refused(e, user, character, own=own) or NOT_FETCHED)
    except ValueError as e:  # 没有这一局，资源表里没有当前的活动或版本
        await finish(str(e))
    except Exception as e:
        logger.opt(exception=e).warning(f"Arknights stronghold card failed: {type(e).__name__}")
        await finish(NOT_DRAWN)


@command(
    "卫", "卫戍战绩", "mrfz卫戍", "方舟卫戍", "明日方舟卫戍", "卫戍协议", "mrfz卫戍协议", "方舟卫戍协议", "明日方舟卫戍协议",
    rule=glues(*GLUED, digits=True, mention=True),
)
async def show_games(asked: Asked, asker: MemberId, session: AsyncSession) -> None:
    """回复一次 /卫。"""
    if typed_mention(asked):
        await finish(MENTION_NOT_SEEN)
    choice = parse_choice(asked.text)
    if choice is None:
        await finish(USAGE)
    person, role_index, code = asked.sender.id, choice.pop("role", None), choice.pop("code", None)
    if asked.mentions:
        person = asked.mentions[0].id
    elif code is not None:  # 点的是看群友时的按钮
        if (seen := member_of(CODES, code)) is None:
            await finish(CODE_EXPIRED, at_sender=True)
        person, role_index = seen[0], seen[1] if role_index is None else role_index
    about_other = person != asked.sender.id
    selected = await check_user_character(
        await member_id(person) if about_other else asker, asker, session, app_code="arknights", role_index=role_index)
    if selected is None:  # 未绑定或没有默认角色：原因已经发出
        return
    menu, show_all, page = choice.pop("menu", False), choice.pop("show_all", False), choice.pop("page", None)
    badges = choice.pop("badges", False)
    if about_other:
        whose = f"#{code_for(CODES, person, role_index)}"
    else:
        whose = f"角色{role_index}" if role_index is not None else ""
    try:
        view, nothing = await _asked_view(session, *selected, not about_other, **choice), NO_GAMES
    except NotPlayed:
        view, nothing = None, NEVER_PLAYED
    if view is None or not view.games and not view.total:
        text = (OTHER_NO_GAMES if about_other and view else nothing).format(season_title())
        rows = await _look_at_others(session, asker) if not about_other and role_index is None else []
        if rows:
            await send_buttons(text, rows, fallback=text, stay=True)
            return
        await finish(text, at_sender=bool(view) and not about_other)
    if menu:
        await _offer_games(view, page or 1, whose, about_other)
        return
    number = choice.get("record_index")
    timeline = show_all and number is None and not badges  # 还写了第几局、标识的，画的是那一张
    pages = render.paginate(view.games) if timeline else []
    shown = min(max(page or 1, 1), len(pages)) if timeline else None
    # 时间线可能只有一两局，照内容的高度画，下面不留空白
    picture = await _drawn(_page(view, number, shown, pages, badges), height=1 if timeline else 800)
    await answer(picture, at_sender=not about_other, reply_to=about_other)
    logger.info(f"Arknights stronghold: a picture, {len(picture) // 1024} KB")
    if number is None or badges:  # 单局详情后面没有下一步
        # 无文字兜底：图后附带的下一步，按钮发不出就算了
        await send_buttons(*_next_steps(favored=view.favored, whose=whose, show_all=timeline, page=shown, total=len(pages), badges=badges))


# ---------------------------------------------------------------- /卫戍榜

LEFT, BACK = "已退出卫戍榜，不会再出现在榜单上", "已重新加入卫戍榜"
DAILY = "卫戍榜每天 10:30 自动刷新"
COUNTING = "卫戍榜正在统计中"
COUNT_STARTED = "开始统计卫戍榜，约需十分钟"
NOT_COUNTED = "卫戍榜还没有统计过，每天 10:30 刷新"
BOARD_NOT_DRAWN = "卫戍榜生成失败，请稍后再试"
BOARD_USAGE = "用法：/卫戍榜 | /卫戍榜 更新 | /卫戍榜 退出 | /卫戍榜 加入"
_collecting = asyncio.Lock()  # 全员统计和个人更新都会整个重写榜单：一次只能有一个
_counting = False  # 正在做全员统计（而不只是某个人在更新自己）
last_reasons: Counter[str] = Counter()  # 最近一次统计里，一个角色也没读到的成员各因为什么（森空岛的说法）-> 人数
last_retried: tuple[int, int] = (0, 0)  # 最近一次统计里，网络出错后重读的成员数、重读后读到了的成员数


def board_season() -> str:
    """保存的榜单是哪个赛季统计的（“卫戍协议·赛季名”）；没记下时为“卫戍协议”。"""
    try:
        return str(json.loads(BOARD_FILE.read_text("utf-8")).get("season") or "卫戍协议")
    except Exception:
        return "卫戍协议"


def load_board() -> tuple[float, list[Standing]]:
    """保存的榜单：统计时间和每个成员的数字；没有或读不了时为空。"""
    try:
        saved = json.loads(BOARD_FILE.read_text("utf-8"))
        if saved.get("version") != BOARD_VERSION:
            return 0.0, []
        return float(saved["counted_at"]), [Standing(**row) for row in saved["standings"]]
    except FileNotFoundError:
        return 0.0, []
    except Exception as e:
        logger.warning(f"Arknights stronghold: the kept board could not be read ({type(e).__name__})")
        return 0.0, []


def official_games(owner: int, name: str) -> int:
    """上次统计时这个角色的官方总场次。榜上没有，或者记的是他的另一个角色（看游戏内的名字），是 0。"""
    return next((one.total for one in load_board()[1] if one.owner == owner and one.name == name), 0)


def save_board(counted_at: float, standings: list[Standing], season: str = "") -> None:
    write_json(BOARD_FILE, {"version": BOARD_VERSION, "counted_at": counted_at, "season": season or "卫戍协议", "standings": [asdict(s) for s in standings]})


async def _members() -> list[tuple[int, list[int]]]:
    """（成员，他全部明日方舟角色的 id，默认的在前）：只算设了默认明日方舟角色的成员。"""
    async with get_session() as session:
        defaults = (await session.execute(
            select(CharacterDefault.owner_id, CharacterDefault.character_id).where(CharacterDefault.app_code == "arknights")
        )).all()
        roles = (await session.execute(
            select(SkUser.owner_id, Character.id).join(Character, Character.account_id == SkUser.id).where(Character.app_code == "arknights")
        )).all()
    others: dict[int, list[int]] = {}
    for owner, character_id in roles:
        others.setdefault(owner, []).append(character_id)
    return [(owner, [default, *(c for c in others.get(owner, []) if c != default)]) for owner, default in defaults]


async def _read_member(owner: int, character_id: int) -> Standing | None:
    """读一个成员的战绩；没有角色或没有对局时为 None，读不到时抛出异常。"""
    async with get_session() as session:
        character = await session.get(Character, character_id)
        user = await session.get(SkUser, character.account_id) if character else None
        if user is None:
            return None
        view = await view_of(user, character)
        try:
            await session.commit()  # 途中刷新的 token；几个 worker 同时写时可能被锁，下次用到会再刷新
        except Exception as e:
            logger.info(f"Arknights stronghold board: refreshed token not saved ({type(e).__name__})")
    row = standing(owner, view)
    return row if row.total > 0 else None


async def best_of(owner: int, characters: list[int], reasons: Counter[str] | None = None) -> tuple[Standing | None, str]:
    """读一个成员的每个明日方舟角色：（读到的角色里奖杯最多的那一行，没有对局时为 None；有角色没读到时的原因，
    都读到了为空）。每个读不到的角色的原因另记进 `reasons`；没给它就是只读这一个人，读完一个角色不用停：他在等。"""
    rows, missed = [], ""
    for character_id in characters:
        try:
            row = await _read_member(owner, character_id)
            if row is not None:
                rows.append(row)
        except NotPlayed:
            pass  # 没打过：和读到了 0 局一样，不上榜，也不算读不到
        except Exception as e:
            said = e.args[0] if e.args and isinstance(e.args[0], str) else type(e).__name__
            if isinstance(e, SklandUnreachable):
                missed = NETWORK
            elif missed != NETWORK:  # 有一个角色连不上，这个成员就要补读，别的原因不盖过它
                missed = said.rpartition("：")[2] or said
            if reasons is not None:
                reasons[f"{type(e).__name__}: {said}"[:120]] += 1
        await asyncio.sleep(0 if reasons is None else COLLECT_PAUSE)
    return (ranked(rows)[0] if rows else None), missed


def keep_or_replace(best: Standing | None, missed: str, before: Standing | None) -> Standing | None:
    """这次读到的和上一次的，榜上该放哪一行：有角色没读到，而上一次的奖杯比这次读到的多（多半是奖杯多的那个
    角色这次没读到），沿用上一次的；否则用这次的。"""
    if missed and before is not None and (best is None or before.trophies > best.trophies):
        return before
    return best


async def collect(multi_only: bool = False) -> tuple[int, int]:
    """为每个有默认明日方舟角色的成员读他每个明日方舟角色的战绩（每个出口最多 WORKERS 个成员同时读），奖杯最多的角色上榜，保存榜单。
    multi_only：只读有几个明日方舟角色的成员，其他人保留上一次的数字。
    返回（上榜人数，一个角色也没读到的人数）。
    开始时记一行日志，结束时记上榜人数或失败：deploy/restart_when_idle.py 看到开始了还没结束就不重启。"""
    global _counting
    async with _collecting:
        _counting = True
        logger.info("Arknights stronghold board: count started" + (" (members with several roles)" if multi_only else ""))
        try:
            return await _collect(multi_only)
        except Exception as e:
            logger.opt(exception=e).warning(f"Arknights stronghold board: count failed: {type(e).__name__}")
            raise
        finally:
            _counting = False


async def _collect(multi_only: bool) -> tuple[int, int]:
    global last_retried
    _, before = load_board()
    kept = {s.owner: s for s in before}
    members = await _members()
    async with get_session() as session:
        away = await paused_owners(session)
    paused = {owner for owner, _ in members if owner in away}  # 疑似已离开的人不去读：留着上次的成绩（还有角色的话）
    members = [m for m in members if m[0] not in paused]
    standings: list[Standing] = [s for s in before if s.owner in paused]
    if multi_only:
        members = [m for m in members if len(m[1]) > 1]
        asked = {owner for owner, _ in members}
        standings = [s for s in before if s.owner not in asked]
    queue: asyncio.Queue[tuple[int, list[int]]] = asyncio.Queue()
    for member in members:
        queue.put_nowait(member)
    reasons: Counter[str] = Counter()  # 角色读不到的原因（森空岛的说法）-> 角色数
    members_missed: Counter[str] = Counter()
    failed = 0
    again: list[tuple[int, list[int], Standing | None]] = []  # 网络出错的成员：（成员，角色，这次读到的最好一行）
    partly: list[Standing] = []  # 有角色没读到、沿用了上次成绩的成员，这次读到的那一行

    def settle(owner: int, best: Standing | None, missed: str, said: Counter[str]) -> None:
        nonlocal failed
        reasons.update(said)
        if best is None and missed:
            failed += 1
            members_missed[missed[:40]] += 1
        row = keep_or_replace(best, missed, kept.get(owner))
        if row is not None:
            standings.append(row)
        if best is not None and row is not best:
            partly.append(best)

    async def worker(address: str | None) -> None:
        exits.send_from(address, paced=True)
        while not queue.empty():
            owner, characters = queue.get_nowait()
            said: Counter[str] = Counter()
            best, missed = await best_of(owner, characters, said)
            if missed == NETWORK:
                again.append((owner, characters, best))
            else:
                settle(owner, best, missed, said)

    addresses, _ = await exits.live()
    per_exit = min(WORKERS, len(members)) or 1
    await asyncio.gather(*(worker(address) for address in addresses for _ in range(per_exit)))
    recovered = 0
    if again:  # 多半是森空岛一时忙不过来：其他人都读完了，歇一会儿再读一遍
        await asyncio.sleep(RETRY_PAUSE)
        exits.send_from(None, paced=True)
        for owner, characters, first in again:
            said = Counter()
            best, missed = await best_of(owner, characters, said)
            recovered += not missed
            rows = ranked([row for row in (first, best) if row])  # 两次读到的取奖杯多的
            settle(owner, rows[0] if rows else None, missed, said)
        logger.info(f"Arknights stronghold board: {len(again)} members read again after network errors, {recovered} of them fully read now")
    last_retried = (len(again), recovered)
    last_reasons.clear()
    last_reasons.update(members_missed)
    season = season_title() if _resources else board_season()
    if board_season() not in (season, "卫戍协议"):  # 换了赛季：上季的成绩不挂到新榜上，这次读到了的用这次的
        standings = [s for s in standings if s is not kept.get(s.owner)] + partly
    save_board(time.time(), standings, season=season)
    logger.info(f"Arknights stronghold board: {len(standings)} on the board of {len(members)} members, {failed} members not read at all")
    for reason, count in reasons.most_common(10):
        logger.info(f"Arknights stronghold board: roles not read x{count}: {reason}")
    return len(standings), failed


@scheduler.scheduled_job("cron", hour=10, minute=30, timezone="Asia/Shanghai", id="arknights_garrison_board", misfire_grace_time=3600)
async def _daily() -> None:
    with contextlib.suppress(Exception):  # 原因 collect 已记下
        await collect()
    await prune_history()


async def prune_history() -> None:
    """清理已解绑角色的所有赛季对局，仍在体检备份里、可能绑回来的角色先保留。"""
    from plugins.skland_health.returning import may_return  # 用到时才导入：不依赖插件的加载顺序

    try:
        async with get_session() as session:
            uids = {str(uid) for uid in await session.scalars(select(Character.uid).where(Character.app_code == "arknights"))}
        removed = HISTORY.prune(uids and uids | await asyncio.to_thread(may_return, "arknights"))  # 一个都没读到时什么也不删
    except Exception as e:
        logger.warning(f"Arknights stronghold: season records not pruned ({type(e).__name__})")
        return
    if removed:
        logger.info(f"Arknights stronghold: season records of {removed} roles removed")


COLD_START_DELAY = 60  # 启动后多少秒补做第一次统计（还没有任何榜单时）


async def _count_after_start(multi_only: bool) -> None:
    await asyncio.sleep(COLD_START_DELAY)
    with contextlib.suppress(Exception):  # 原因 collect 已记下
        await collect(multi_only)


@on_start
async def _count_if_nothing_kept() -> None:
    """还没有任何榜单（第一次启动，或统计途中被重启打断），或者放了 RECOUNT_FILE（在服务器上要求重新统计；
    文件内容为 multi 时只读有几个明日方舟角色的成员）：启动后不等 10:30，先统计一次。"""
    try:
        asked = RECOUNT_FILE.read_text("utf-8-sig").strip() if RECOUNT_FILE.exists() else None  # utf-8-sig：带 BOM 也认得
    except (OSError, UnicodeError) as e:  # 读不了也照样启动：当作要求全员统计
        logger.warning(f"Arknights stronghold board: the recount file could not be read ({type(e).__name__})")
        asked = ""
    with contextlib.suppress(OSError):
        RECOUNT_FILE.unlink(missing_ok=True)
    if asked is not None or not load_board()[0]:
        # 重启脚本从这一行起就等着（包括统计开始前的这一分钟）：否则刚删掉的 recount 文件就白放了
        logger.info(f"Arknights stronghold board: count scheduled in {COLD_START_DELAY} s")
        in_background(_count_after_start(asked == "multi"), "Arknights stronghold board: the count after the start")


REFRESH_COOLDOWN = 300  # 同一个人两次 /卫戍榜 更新 之间的秒数（与 /竞速更新 相同）
REFRESH_WAIT = 60  # 别人正在更新自己时最多等多久（一次个人更新只要几秒）
RETRY_AFTER_FAILURE = 60  # 个人更新什么也没读到时，多少秒后可以再试
BUSY = "卫戍榜正在统计中，结束后榜单就会包含你的最新成绩，不用再发"
NOT_BOUND = "还没有绑定森空岛的明日方舟角色，请先发送 /skl绑定"
LOGIN_GONE = "森空岛登录已失效，请发送 /skl绑定 重新扫码"
NOTHING_READ = "森空岛暂时没有返回你的战绩，请稍后再试"
_retry_at: dict[int, float] = {}  # 成员 -> 上次失败后，monotonic 到这个时间才可以再试
_refreshed: dict[int, float] = {}  # 成员 -> 上次成功（或仍在进行）的 /卫戍榜 更新 的 monotonic 时间


async def refresh_one(owner_id: int) -> str:
    """/卫戍榜 更新：只重新读这个人的战绩，换掉榜上他那一行（统计时间不变）。返回要回复的话。绑定以后也会叫它。"""
    wait = _retry_at.get(owner_id, 0) - time.monotonic()
    if wait > 0:
        return f"上次没有读到你的战绩，请 {int(wait) + 1} 秒后再试"
    since = time.monotonic() - _refreshed.get(owner_id, -REFRESH_COOLDOWN)
    if since < REFRESH_COOLDOWN:
        ago = "刚刚" if since < 10 else f"{int(since)} 秒前" if since < 60 else f"{int(since // 60)} 分钟前"
        return f"你{ago}已更新过，{REFRESH_COOLDOWN // 60} 分钟内不用重复更新"
    _refreshed[owner_id] = time.monotonic()  # 先占上：连点两下，第二下就会看到上面那句
    try:
        return await _refresh_one(owner_id)
    except BaseException:
        _refreshed.pop(owner_id, None)
        raise


async def _refresh_one(owner_id: int) -> str:
    if _counting:
        _refreshed.pop(owner_id, None)
        return BUSY
    entry = next((m for m in await _members() if m[0] == owner_id), None)
    if entry is None:
        _refreshed.pop(owner_id, None)
        return NOT_BOUND
    try:  # 别人正在更新自己：等他几秒；等了这么久还没轮到，就是全员统计刚好开始了
        await asyncio.wait_for(_collecting.acquire(), REFRESH_WAIT)
    except asyncio.TimeoutError:
        _refreshed.pop(owner_id, None)
        return BUSY
    try:
        try:
            best, missed = await best_of(*entry)
        except Exception as e:
            best, missed = None, type(e).__name__
        if best is None and missed:  # 什么也没读到：一分钟后可以再试（不是马上，免得一直失败的人不停地请求）
            _refreshed.pop(owner_id, None)
            _retry_at[owner_id] = time.monotonic() + RETRY_AFTER_FAILURE
            return LOGIN_GONE if "登录" in missed else NOTHING_READ
        counted_at, standings = load_board()
        before = next((s for s in standings if s.owner == owner_id), None)
        row = keep_or_replace(best, missed, before)
        standings = [s for s in standings if s.owner != owner_id] + ([row] if row else [])
        # 榜是哪个赛季的不变：换了赛季、还没全员统计时，别人的行都还是上季的，要等统计时清掉
        save_board(counted_at or time.time(), standings, season=board_season() if counted_at else season_title())
    finally:
        _collecting.release()
    _refreshed[owner_id] = time.monotonic()  # 冷却从更新完成时算起
    if row is None:
        return f"你还没有{season_title()}的对局记录"
    rank = next((i for i, s in enumerate(visible(standings, await _bound()), 1) if s.owner == owner_id), None)
    change = f"（之前 {before.trophies}）" if before is not None and before.trophies != row.trophies else ""
    kept_note = "（有角色这次没读到，沿用上一次的成绩）" if row is before else ""
    place = f"，现在第 {rank} 名" if rank else "（你已退出卫戍榜，榜上不显示）"
    return f"卫戍榜成绩已更新：{row.name} {row.trophies} 奖杯{change}{place}{kept_note}"


async def _refresh_mine(asker: int, session: AsyncSession) -> None:
    """/卫戍榜 更新。没有角色、没有默认角色的，和别的指令说一样的话。"""
    selected = await check_user_character(asker, asker, session, app_code="arknights")
    if selected is None:
        return
    await session.close()  # 问森空岛的时候不占着数据库连接；两个对象已经读出来的照样能用
    said = await refresh_one(asker)
    if said == NOTHING_READ:
        said = await gone_text(*selected) or said
    await finish(said, at_sender=True)


async def _bound() -> set[int]:
    """绑着明日方舟角色的成员。解绑和被封禁的人马上就不在里面，不等下一次统计。"""
    query = (select(SkUser.owner_id).join(Character, Character.account_id == SkUser.id)
             .where(Character.app_code == "arknights"))
    async with get_session() as session:
        return set(await session.scalars(query))


def visible(standings: list[Standing], bound: set[int]) -> list[Standing]:
    """榜上显示的人（排好序）：还绑定着、没有退出的。/卫戍榜 的图和 /卫戍榜 更新 的名次都按这个算。"""
    left = lists.read(OPTOUT_FILE)
    return ranked([s for s in standings if s.owner in bound and s.owner not in left])


async def _names(asked: Asked, rows: list[Standing]) -> dict[int, tuple[str, bool]]:
    """成员 -> (显示的名字, 是否本群)。"""
    here: dict[int, str] = {}
    if people := roster(asked):
        async with get_session() as session:
            members = await members_by_openid(session, {one.id for one in people})
        here = names_here(people, members)
    return {row.owner: (here.get(row.owner) or row.name, row.owner in here) for row in rows}


@command("卫戍榜", "mrfz卫戍榜", "方舟卫戍榜", "明日方舟卫戍榜", "卫戍协议榜")
async def board(asked: Asked, asker: MemberId, session: AsyncSession) -> None:
    match asked.text:
        case "":
            await _show_board(asked, asker)
        case "更新":
            await _refresh_mine(asker, session)
        case "退出" | "加入":
            lists.change(OPTOUT_FILE, asker, asked.text == "退出")
            await finish(LEFT if asked.text == "退出" else BACK)
        case "刷新":
            await _count_now(asked)
        case _:
            await finish(BOARD_USAGE)


async def _count_now(asked: Asked) -> None:
    """超级用户叫的全员统计。"""
    if not asked.by_owner:
        await finish(DAILY)
    if _collecting.locked():
        await finish(COUNTING)
    await answer(COUNT_STARTED)
    counted, failed = await collect()
    why = "；".join(f"{reason} {count} 人" for reason, count in last_reasons.most_common(5))
    retried, recovered = last_retried
    text = f"卫戍榜统计完成：{counted} 人上榜"
    text += f"，{failed} 人这次没读到（沿用上一次的数字）\n原因：{why}" if failed else ""
    text += f"\n网络出错的 {retried} 人隔 {RETRY_PAUSE} 秒重读了一遍，读到 {recovered} 人" if retried else ""
    try:
        await answer(text)
    except NotSent as e:  # 统计超过了平台允许回复的时限，而该群不让机器人主动发言
        logger.info(f"Arknights stronghold board: the count is done, but the reply could not be sent ({e})")


async def _show_board(asked: Asked, asker: int) -> None:
    counted_at, standings = load_board()
    if not counted_at:
        await finish(NOT_COUNTED)
    try:
        rows = visible(standings, await _bound())
        page = render.board(rows, await _names(asked, rows), asker, counted_at, season=board_season())
        image = await ef_theme.render_page(page, render.BOARD_WIDTH, scale=render.SCALE, quality=render.QUALITY)
    except Exception as e:
        logger.opt(exception=e).warning(f"Arknights stronghold board failed: {type(e).__name__}")
        await finish(BOARD_NOT_DRAWN)
    await answer(image, reply_to=True)
    if any(s.owner == asker for s in rows):  # 只给榜上有他的人（没打过、退出了的不给）
        # 无文字兜底：图后附带的下一步，按钮发不出就算了
        await send_buttons("**卫戍榜**", [[("更新我的成绩", "/卫戍榜 更新")]])
