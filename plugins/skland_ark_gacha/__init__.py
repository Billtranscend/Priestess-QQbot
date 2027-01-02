"""明日方舟抽卡记录，做法和终末地一样：保存记录、手动更新、每日同步。

    /mrfz抽卡记录         显示已保存的记录（不请求游戏的抽卡记录 API）
    /mrfz抽卡记录更新     请求游戏、保存所选角色新增的记录，再像上面一样显示
    /mrfz抽卡记录 限定池   只看一类卡池：限定池、常驻池、中坚池
    /mrfz抽卡记录 维什戴尔  只看一位限定干员的 UP 卡池
    /mrfz抽卡记录 将雪投火  只看叫这个名字的卡池，写一部分也行

图是本项目自己画的（page.py：明日方舟终端风格，版式照 /zmd抽卡记录）。和 /zmd抽卡记录 一样，
记录一次只看一类。不带参数时先发每类卡池的按钮和拉取按钮（刚拉取过时没有），按钮发不出就画第一类。
给本人补小黑盒提醒时，发菜单前可能要取角色卡。选中的那一类画出来，其他类的按钮跟在后面。看别人的记录也一样，
只是引用指令回复、没有拉取按钮，按钮带编号认人（plugins/command_words.py 的 code_for）。
一张图放不下时分页。一次只发一页，默认第一页，点图后的按钮翻页，
也可以发 /mrfz抽卡记录 限定池 第2页。

和终末地一样，夜间同步从 00:05 起等签到结束，按成员排队。取出每日任务后先看活跃档，轮到时才同步
该成员各账号下的明日方舟角色。两款游戏各有队列和 worker，共用 Queue 类和登录过期的处理规则。
官方 API 只保留有限时间内的记录，这里仍保留更早的记录。绑定后立刻排一次同步，跳过活跃档判断，
结束时通知 sync_listeners。
"""

from __future__ import annotations

import asyncio
import functools
import re
import sqlite3
import time
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import httpx
from apscheduler.triggers.cron import CronTrigger
from sqlalchemy import select

import plugins.skland_activity as activity
from plugins import ef_theme, skland_ark_assets
from plugins import skland_exits as exits
from plugins.command_words import NOT_LIMITED, PullsAsked, asks_pulls, ending, name_not_found, pools_called, pulls_asked, role_index, with_role
from plugins.members import MemberId, member_id
from plugins.shared import OLDER_PULLS, begin_write, heybox_hint, heybox_hints_left, insert_new, retry_deadlock
from plugins.skland.api import SklandAPI, SklandLoginAPI
from plugins.skland.db_handler import keep_renewed
from plugins.skland.errors import RoleGone, SklandException
from plugins.skland.model import Character, SkUser
from plugins.skland.nightly import sign_under_way
from plugins.skland.replies import OTHER_RESCAN, check_user_character, refused, rescan_text
from plugins.skland.schemas.account import CRED, ark_server
from plugins.skland.schemas.ark_card import ArkCard
from plugins.skland.schemas.ark_gacha import GachaInfo
from plugins.skland.services.accounts import numbered_roles
from plugins.skland.services.auth import CredentialState, refresh_credentials
from plugins.skland.services.gacha import group_gacha_records, read_pulls
from plugins.skland_auto_gacha import PAUSE_SECONDS, fill
from plugins.skland_auto_gacha.core import DAY_STARTS, TZ, Queue, login_expired
from plugins.skland_away import paused_owners
from plugins.skland_ef_theme.gacha import PAGE_WIDTH, SCALE, Sheet
from plugins.skland_roles import look_at_others
from priestess import Asked, AsyncSession, answer, command, escaped, finish, logger, send_buttons
from priestess.app import on_start, on_stop, scheduler
from priestess.buttons import PAGE_COMMANDS, PAGE_POSITION, Rows, page_row
from priestess.database import get_session
from priestess.qq.outbox import NotSent

from . import page as layout

ROOT = Path(__file__).resolve().parents[2]
STATE = ROOT / "data/skland_auto_gacha/ark_queue.sqlite3"
TRIGGER = CronTrigger(hour=DAY_STARTS[0], minute=DAY_STARTS[1], second=0, timezone=TZ)
DAILY_ID = "skland_auto_arkgacha_daily"
WORKER_ID = "skland_auto_arkgacha_worker"
WORKERS = 10  # 每个出口的并发人数。skland_exits 只给 zonai.skland.com/api/ 排队，官网和换授权不在其中
REQUEST_GAP = 2  # 同一个 worker 两个成员之间的秒数
NO_RECORDS = "还没有保存的抽卡记录，请发送 /mrfz抽卡记录更新 拉取数据"
OTHER_NO_RECORDS = "对方还没有保存的明日方舟抽卡记录"
NONE_FETCHED = "刚才没有拉取到明日方舟的抽卡记录：官方接口只提供最近几个月的记录。更早的记录可发送 /导入小黑盒 小黑盒ID 补全"
SYNC_FAILED = "抽卡记录拉取失败，请稍后再试。如果一直失败，可能是登录凭证过期了，重新发送 /skl绑定 扫码即可"
FETCHED = "已拉取最新记录，新增 {} 条"
NO_TOKEN = "这个角色所属的森空岛账号没有保存登录凭证，无法拉取抽卡记录。请重新发送 /skl绑定 扫码"
NOT_DRAWN = "抽卡记录图片生成失败，请稍后再试"
NOT_ON_RECORD = "没有「{}」的抽卡记录，可以看的有：{}"
NOT_PULLED, OTHER_NOT_PULLED = "记录里没有{}的限定池", "对方的记录里没有{}的限定池"
WHICH = "「{}」可能是：{}\n请输入更完整的名字"

_queue: Queue | None = None
_busy = asyncio.Lock()
_active: asyncio.Task | None = None
_stopping = False
_resume_at = 0.0  # 暂停到这个时刻（time.monotonic）


# ── 指令 ───────────────────────────────────────────────────────

KINDS = tuple(layout.TITLES.values())  # 指令后面能写的卡池类型
CARD_TTL = 120  # 秒：取到的角色卡这么久之内接着用（看完一类卡池接着看下一类，不再取）
_cards: dict[tuple[int, str], tuple[ArkCard, float]] = {}  # 角色 → （角色卡，取到时的 time.monotonic()）
type Updated = tuple[int, CredentialState, SimpleNamespace]  # 新增数、登录、拉取时选定的角色


def kind_menu(
    titles: list[str], suffix: str, total: int, fetched: int | None, *, own: bool
) -> tuple[str, list[list[tuple[str, str]]]]:
    """还没画图之前给成员的选项：记录里每类卡池一个按钮，外加拉取最新记录（刚拉取过时没有，标题写新增了多少；
    看群友的记录时也没有，只有本人能拉取）。`suffix`：按钮指令的结尾，自己的是角色序号，群友的是编号。"""
    title = f"**明日方舟抽卡记录** {FETCHED.format(fetched)}，选一类卡池查看" if fetched is not None else f"**明日方舟抽卡记录** 共 {total} 抽，选一类卡池查看"
    rows = [[(kind, f"/mrfz抽卡记录 {kind}{suffix}") for kind in titles]]
    if fetched is None and own:
        rows.append([("拉取最新记录", f"/mrfz抽卡记录更新{suffix}")])
    return title, rows


def after_menu(
    titles: list[str], shown: str, suffix: str, fetched: int | None, hint: str, *,
    own: bool, number: int, total: int,
) -> tuple[str, Rows, str]:
    """图后依次给出翻页、其他卡池和拉取按钮，以及按钮发不出时改发的文字。"""
    title = "**明日方舟抽卡记录** " + (f"{FETCHED.format(fetched)}，" if fetched is not None else "") + f"当前：{shown}"
    said = [FETCHED.format(fetched)] if fetched is not None else []
    rows = page_row(number, total, lambda i: f"/mrfz抽卡记录 {shown} 第{i}页{suffix}")
    if rows:
        title += PAGE_POSITION.format(number, total)
        said.append(PAGE_COMMANDS + "　".join(command for _, command in rows[0]))
    others = [(kind, f"/mrfz抽卡记录 {kind}{suffix}") for kind in titles if kind != shown]
    if others:
        rows.append(others)
        said.append("其他卡池：" + "　".join(command for _, command in others))
    if fetched is None and own:
        rows.append([("拉取最新记录", f"/mrfz抽卡记录更新{suffix}")])
    if hint:
        title += f"\n{escaped(hint)}"
        said.append(hint)
    return title, rows, "\n".join(said)


async def show(owner: int, session: AsyncSession, wanted: PullsAsked, *, updated: Updated | None = None) -> None:
    """意外出错（包括截图超时：这一页不经过 plugins/skland/render.py）、图没交上去时，至少告诉成员没成功（不能一声不响）。"""
    try:
        await _show(owner, session, wanted, updated)
    except Exception as e:
        if isinstance(e, NotSent) and not e.picture:  # 话没送到不算没画成：再说一句也送不到
            raise
        logger.warning(f"Arknights gacha page failed: {type(e).__name__}")
        await answer(NOT_DRAWN, reply_to=True)


async def _wanted_up(name: str) -> tuple[str, str, str]:
    """（干员的正式名字，编号，""）。认不出、没当过限定 UP 的是（"", "", 原因）：先看有没有叫这个的卡池，没有才说。
    一个名字有好几位的（异格、阿米娅），只看当过限定 UP 的。只写了一个数字、又没人叫这个的不回应，到此为止。"""
    from plugins.arknights_wiki import services  # 用到时再取：不依赖插件的加载顺序

    resolver = services.resolver()
    found = resolver.resolve(name, named=not name.isdigit()).choices if resolver else ()  # 数字只认一字不差的外号
    if not found:
        if name.isdigit():
            await finish()
        return "", "", name_not_found(name, "干员")
    limited = layout.limited_ups()
    ups = [choice for choice in found if choice.cid in limited]
    ups = [choice for choice in ups if choice.name == name] or ups  # 凯尔希：本人的名字也是几位共用的名字
    if len(ups) > 1:
        await finish(WHICH.format(name, "、".join(choice.name for choice in ups)), reply_to=True)
    if not ups:
        return "", "", NOT_LIMITED.format("、".join(choice.name for choice in found))
    return ups[0].name, ups[0].cid, ""


async def _picture(
    summary: layout.Summary, key: str, card: ArkCard | None, nickname: str, channel: str, uid: str, page: int | None,
    server_name: str = "", sheets: list[Sheet] | None = None,
) -> tuple[Sheet, bytes, int, int]:
    """返回所选页的排版、图片、实际页码和总页数。sheets：只看一位 UP、只看几个卡池时的那几张，不写是这一类卡池的。"""
    sheets = sheets or layout.sheets(summary.kinds[key])
    sheet = sheets[min(max(page or 1, 1), len(sheets)) - 1]
    await skland_ark_assets.ensure_avatars(layout.avatar_ids(sheet))
    html = layout.page_html(  # 别人的角色卡没取到（card 为 None）时不画头像和等级
        summary, key, sheet, avatar=skland_ark_assets.charId_to_avatarUrl,
        avatar_url=card.status.avatar.url if card else "", level=card.status.level if card else "",
        nickname=nickname, server=ark_server(channel, server_name, short=True), uid=uid, now=time.time(),
    )
    return sheet, await ef_theme.render_page(html, PAGE_WIDTH, scale=SCALE), sheet.number, sheet.total


async def _show(viewer_id: int, session: AsyncSession, wanted: PullsAsked, updated: Updated | None) -> None:
    """只用已保存的记录出图；头像和等级仍然来自角色卡。

    一次一类：没说看哪类的，先回答每类卡池一个按钮（不画图；要提醒小黑盒时才取角色卡），
    选中的那一类画出来，其他类的按钮跟在后面。看别人的记录引用指令回复，按钮带编号（见 command_words.code_for）。"""
    own, kind, char_id, reason = wanted.at is None, wanted.kind, "", ""
    if wanted.name:
        kind, char_id, reason = await _wanted_up(wanted.name)
    target_id = viewer_id if own else await member_id(wanted.at)
    fetched = None
    if updated is None:
        selected = await check_user_character(
            target_id, viewer_id, session, app_code="arknights", role_index=wanted.role)
        if selected is None:  # 原因已经发给成员了
            return
        user, character = selected
        pulls = await read_pulls(character.id, session)
    else:
        # 核对绑定时只取行号，避免每一抽都带一份账号资料。
        fetched, user, character = updated
        owned = select(Character.id).join(Character.account).where(
            Character.id == character.id, Character.account_id == character.account_id, Character.uid == character.uid,
            Character.channel_master_id == character.channel_master_id, Character.role_id == character.role_id,
            Character.app_code == "arknights", SkUser.owner_id == viewer_id,
        )
        pulls = await read_pulls(owned.scalar_subquery(), session)
        if not pulls and await session.scalar(owned) is None:  # 区分解绑和确实没有记录
            await session.close()
            await finish(SYNC_FAILED, at_sender=True)
    await session.close()  # 往下要问森空岛、要画图：不占着数据库连接。两个对象已经读出来的照样能用
    if not pulls:
        text = OTHER_NO_RECORDS if not own else NO_RECORDS if fetched is None else NONE_FETCHED
        if own and wanted.role is None and (rows := await look_at_others(session, viewer_id, "arknights", "/mrfz抽卡记录", with_pulls=True)):
            await send_buttons(text, rows, fallback=text, stay=True)
            return
        await finish(text, reply_to=True)
    summary = layout.summarize(group_gacha_records(pulls), time.time())
    titles = [layout.TITLES[key] for key in summary.kinds]
    sheets, key = None, next((key for key in summary.kinds if layout.TITLES[key] == kind), None)
    older = "" if summary.imported or not own else OLDER_PULLS
    if reason:
        kind, picked = await pools_called(
            wanted.name, summary.pools, lambda pool: (pool.name, pool.policy.label), layout.pool_names(), reason=reason, own=own, older=older)
        sheets, key = layout.sheets_picked(picked, kind), picked[0].kind
    elif char_id:
        key = layout.LIMITED_KEY
        sheets = layout.sheets_of(summary.kinds[key], char_id, kind) if key in summary.kinds else []
        if not sheets:
            await finish((NOT_PULLED if own else OTHER_NOT_PULLED).format(kind) + older, reply_to=True)
    elif kind is not None and key is None:
        await finish(NOT_ON_RECORD.format(kind, "、".join(titles)), reply_to=True)
    hinting = own and not summary.imported and heybox_hints_left(character.id)  # 小黑盒提醒只对看自己记录的人说
    card = None
    if kind is not None or hinting:  # 只为提醒去取的，取不到就不提醒，菜单照发（同 /zmd抽卡记录）
        card = await _card(session, user, character, tell=own and kind is not None)
    hint = ""
    if hinting and card:
        hint = heybox_hint(summary.since, card.status.registerTs, character.id)
    if updated is not None:
        # 拉取记录、等头像时都可能切换默认或重排角色，菜单和翻页要指向刚更新的那个。
        roles = await numbered_roles(viewer_id, ("arknights",), session)
        for number, (role, default) in enumerate(roles, 1):
            if role.id == character.id:
                if wanted.role is not None or not default:
                    wanted = replace(wanted, role=number)
                break
        else:
            await session.close()
            await finish(SYNC_FAILED, at_sender=True)
        await session.close()
    suffix = ending("arknights", wanted)
    if kind is None:
        title, rows = kind_menu(titles, suffix, summary.pulls, fetched, own=own)
        # 无文字兜底：按钮被拒时下面改画第一类，其他类在图后用文字列出
        if await send_buttons(title + (f"\n{escaped(hint)}" if hint else ""), rows):
            logger.info(f"Arknights gacha: kinds offered {titles}, {summary.pulls} pulls")
            return
        key = next(iter(summary.kinds))
        if card is None:
            card = await _card(session, user, character, tell=own)
    sheet, image, number, total = await _picture(
        summary, key, card, character.nickname, character.channel_master_id, character.uid, wanted.page, character.server_name, sheets)
    await answer(image, reply_to=not own)
    try:  # 图已经发出去了：后面补的一句和按钮发不出时只记一条，不再说“生成失败”
        if target_id != viewer_id and login_lost(target_id):  # 对方的记录停在登录过期之前
            await answer(OTHER_RESCAN, reply_to=True)
        title, rows, said = after_menu(
            titles, sheet.title, suffix, fetched, hint, own=own, number=number, total=total
        )
        if rows:
            await send_buttons(title, rows, fallback=said)
        elif said:
            await answer(said)
    except Exception as e:
        logger.warning(f"Arknights gacha: what follows the picture not sent: {type(e).__name__}")
    logger.info(
        f"Arknights gacha page sent: {summary.pulls} pulls, {sheet.title}, {len(sheet.parts)} pools, page {number}/{total}"
    )


@refresh_credentials
async def _fetch_card(user: SkUser | CredentialState, character: Character | SimpleNamespace) -> ArkCard:
    return await SklandAPI.ark_card(CRED(cred=user.cred, token=user.cred_token), character.uid)


async def _card(
    session: AsyncSession, user: SkUser | CredentialState, character: Character | SimpleNamespace,
    *, tell: bool = False,
) -> ArkCard | None:
    """角色卡（头像、等级、建号时间）；刷新过的 token 一并存下。这些只是装饰，取不到时返回 None，存着的记录照样出图。
    `tell`：是他自己的，登录过期了就先叫他重新扫码。"""
    key, now = (character.id, character.uid), time.monotonic()
    for old in [old for old, (_, at) in _cards.items() if now - at >= CARD_TTL]:
        del _cards[old]
    if key in _cards:
        return _cards[key][0]
    card = rescan = None
    began = user.cred, user.cred_token
    try:
        card = await _fetch_card(user, character)
        _cards[key] = card, time.monotonic()
    except Exception as error:
        logger.warning(f"Arknights role card unavailable: {type(error).__name__}")
        rescan = rescan_text(error) if tell else None
    await keep_renewed(session, character.account_id, began, (user.cred, user.cred_token), "Arknights gacha")
    if rescan:
        await answer(rescan, at_sender=True)
    return card


def _still_syncing(owner: int) -> str:
    from plugins.skland_bind_sign import still_syncing  # 在本插件之后加载

    return still_syncing(owner, "ark")


@command("mrfz抽卡记录", "方舟抽卡记录", "明日方舟抽卡记录", rule=asks_pulls("arknights", KINDS))
async def show_pulls(asked: Asked, owner: MemberId, session: AsyncSession) -> None:
    wanted = pulls_asked(asked, "arknights", KINDS)
    if wanted.refusal:
        await finish(wanted.refusal, reply_to=True)
    if wanted.at is None and (wait := _still_syncing(owner)):
        await finish(wait, at_sender=True)
    await show(owner, session, wanted)


@command("mrfz抽卡记录更新", "方舟抽卡记录更新", "明日方舟抽卡记录更新", rule=with_role)
async def fetch_pulls(asked: Asked, owner: MemberId, session: AsyncSession) -> None:
    if wait := _still_syncing(owner):
        await finish(wait, at_sender=True)
    role = role_index(asked)
    try:
        updated = await _update(owner, session, role)
    except (SklandException, httpx.HTTPError) as e:
        logger.warning(f"Arknights gacha update failed: {type(e).__name__}")
        await finish(SYNC_FAILED, at_sender=True)
    await show(owner, session, PullsAsked(role=role), updated=updated)


async def _update(owner_id: int, session: AsyncSession, role_index: int | None) -> Updated:
    """拉取并保存所选角色的新记录，返回新增条数和出图所需的普通值。"""
    selected = await check_user_character(owner_id, owner_id, session, app_code="arknights", role_index=role_index)
    if selected is None:  # 原因已经发给成员了
        await finish()
    user, character = selected
    role = SimpleNamespace(
        id=character.id, account_id=character.account_id, uid=character.uid, access_token=user.access_token,
        app_code=character.app_code, channel_master_id=character.channel_master_id, role_id=character.role_id,
        nickname=character.nickname, server_name=character.server_name)
    login = CredentialState(user.access_token, user.cred, user.cred_token)
    await session.rollback()  # 请求期间不持有事务
    if not role.access_token:
        await finish(NO_TOKEN, at_sender=True)
    try:
        added = await sync_role(owner_id, role, role.access_token)
    except SklandException as e:
        if why := await refused(e, login, role):
            await finish(why, at_sender=True)
        raise
    if isinstance(added, str):  # 拉取期间解绑了，或者换了账号
        await finish(SYNC_FAILED, at_sender=True)
    logger.info(f"Arknights gacha update: {added} new records")
    await _tell_listeners(owner_id, "success", added, True)  # 和排队的同步一样（例如小黑盒导入据此核对）
    return added, login, role


# ── the sync ───────────────────────────────────────────────────────────


async def _history(uid: str, category: str, token: str, role_token: str, cookie: str) -> list[GachaInfo]:
    """一类卡池的全部记录。没有下一页，或者给的位置不再往前时停。"""
    rows, at = [], (None, None)
    while True:
        page = await SklandAPI.get_gacha_history(uid, role_token, token, cookie, category, *at)
        rows += page.gacha_list
        if not page.gacha_list or not page.hasMore or (page.next_ts, page.next_pos) == at:
            return rows
        at = page.next_ts, page.next_pos


async def _pull(role, grant: str) -> dict[tuple[int, int], dict]:
    """向游戏要一个明日方舟角色的抽卡记录（官方只给最近一段时间的），按（时间，位置）去重。"""
    role_token = await SklandLoginAPI.get_role_token_by_uid(role.uid, grant)
    cookie = await SklandLoginAPI.get_ak_cookie(role_token)
    records = {}
    for category in await SklandAPI.get_gacha_categories(role.uid, role_token, role.access_token, cookie):
        for record in await _history(role.uid, category.id, role.access_token, role_token, cookie):
            records[(record.gacha_ts_sec, record.pos)] = dict(
                character_id=role.id, pool_id=record.poolId, pool_name=record.poolName, char_id=record.charId,
                char_name=record.charName, rarity=record.rarity, is_new=record.isNew, gacha_ts=record.gacha_ts_sec, pos=record.pos,
            )
        await asyncio.sleep(0.5)
    return records


async def _save(owner_id: int, role, records: dict) -> int | str:
    """写入还没有的记录，返回新增的条数；拉取期间解绑或换了账号时什么都不写，返回原因。被判死锁时整个重来。"""
    return await retry_deadlock(functools.partial(_save_once, owner_id, role, records))


async def _save_once(owner_id: int, role, records: dict) -> int | str:
    async with get_session() as session:
        await begin_write(session)  # 防止与另一次同步、解绑和重新绑定冲突
        current = (await session.execute(
            select(SkUser.owner_id, SkUser.access_token, Character.app_code).join(Character.account).where(Character.id == role.id).with_for_update())).first()
        if current is None:
            return "unbound"
        if tuple(current) != (owner_id, role.access_token, "arknights"):
            return "binding_changed"
        added = await insert_new(session, role.id, records.values())
        await session.commit()
    return added


async def sync_role(owner_id: int, role, token: str) -> int | str:
    """同步一个角色（/mrfz抽卡记录更新），读法和存法与每晚相同。

    返回新增条数；拉取期间解绑或换了账号时什么都不写，返回原因。读取失败时抛出错误。
    """
    filled = await fill([role], "arknights")
    added = await _save(owner_id, role, await _pull(role, await SklandLoginAPI.get_grant_code(token, 1)))
    return added if isinstance(added, str) else filled + added


async def sync_user(owner_id: int) -> tuple[str, int]:
    """同步成员的每个明日方舟角色：返回（"success" | "partial" | 原因，新增行数）；全部角色失败时抛异常，交给队列处理。"""
    async with get_session() as session:  # 请求期间不持有事务
        rows = (await session.execute(
            select(Character.id, Character.account_id, Character.uid, Character.channel_master_id, Character.role_id, SkUser.access_token)
            .join(Character.account).where(SkUser.owner_id == owner_id, Character.app_code == "arknights")
            .order_by(Character.account_id, Character.id))).all()
    if not rows:
        return "no_arknights_character", 0
    roles = [role for role in rows if role.access_token]
    if not roles:
        return "no_access_token", 0
    total, synced, errors, grants = await fill(roles, "arknights"), 0, [], {}
    for role in roles:
        try:
            if role.account_id not in grants:
                grants[role.account_id] = await SklandLoginAPI.get_grant_code(role.access_token, 1)
            records = await _pull(role, grants[role.account_id])
        except asyncio.CancelledError:
            raise
        except RoleGone:  # 不算失败：重试也没有用，绑定后的报告也不等它
            logger.info("auto-arkgacha role_gone")
            continue
        except Exception as exc:
            errors.append(exc)
            logger.warning("auto-arkgacha role_failed error_type={} said={}", type(exc).__name__, re.sub(r"\d{5,}", "<id>", str(exc))[:80])  # 号码不进日志
            continue
        added = await _save(owner_id, role, records)
        if isinstance(added, str):
            return added, total
        total += added
        synced += 1
    if not synced and not errors:
        return "no_arknights_character", 0
    if not synced and not total:
        raise next((e for e in errors if not login_expired(e)), errors[0])
    return ("partial" if errors else "success"), total


async def _owners() -> list[int]:
    async with get_session() as session:
        return list(await session.scalars(select(SkUser.owner_id).join(Character, Character.account_id == SkUser.id).where(Character.app_code == "arknights").distinct()))


async def queue_daily() -> None:
    if _queue is None or _stopping:
        return
    now = datetime.now(timezone.utc)
    if _queue.day_due(now) and not sign_under_way():  # 没签完的十秒后再来看
        owners = await _owners()
        async with get_session() as session:
            away = await paused_owners(session)
        count = _queue.enqueue_day(now, [owner for owner in owners if owner not in away])
        logger.info("auto-arkgacha daily_queued users={} of={}", count, len(owners))


async def poll_queue() -> None:
    global _active
    if not _stopping and (_active is None or _active.done()):
        _active = asyncio.create_task(drain_queue(), name="skland-auto-arkgacha")


def queue_after_binding(owner_id: int) -> bool:
    """绑定（第一个账号、另一个账号、重新登录）之后立刻排一次同步。排上了返回 True。"""
    if _queue is None or _stopping:
        return False
    _queue.enqueue(owner_id)
    return True


def bind_sync_pending(owner_id: int, *, retries: bool) -> bool:
    """绑定时排入的同步，第一次尝试还没结束；retries：失败过、还会重试的也算。"""
    return _queue is not None and _queue.waiting(owner_id, retries=retries)


def login_lost(owner_id: int) -> bool:
    """最后一次同步因登录已过期失败，还没有重新扫码：查他的记录时提醒一句记录不是最新的。
    队列读不了时当作没有：这只是图后的一句提醒，不能让已经发出去的图再报一次失败。"""
    if _queue is None:
        return False
    try:
        return _queue.login_lost(owner_id)
    except sqlite3.Error as exc:
        logger.warning("auto-arkgacha login_lost unreadable error_type={}", type(exc).__name__)
        return False


# 排队的同步结束时通知其他插件，与 skland_auto_gacha 的 sync_listeners 相同：
#   await listener(user_id, status, new_records, final)   （final=False：已安排重试）
sync_listeners: list = []


async def _tell_listeners(uid: int, status: str, records: int, final: bool) -> None:
    for listener in list(sync_listeners):
        try:
            await listener(uid, status, records, final)
        except Exception as exc:  # 监听者绝不能卡住队列
            logger.warning("auto-arkgacha listener_failed error_type={}", type(exc).__name__)


_working: set[int] = set()  # 正在被某个 worker 同步的成员


async def _skip(item) -> str | None:
    """每日那一项先按活跃档定读不读（plugins/skland_activity）：不读时返回原因，读时为 None。定不了时照读。"""
    if item[2] != "daily":
        return None
    try:
        async with asyncio.timeout(activity.GATE_TIMEOUT):  # 超时照读，同步本身仍有完整的 600 秒
            verdict = await activity.gate("arknights", item[0], _queue.last_read(item[0]))
    except Exception as exc:
        logger.warning("auto-arkgacha activity_unknown error_type={}", type(exc).__name__)
        return None
    return None if verdict == activity.tiers.READ else verdict


async def _work(address: str | None) -> None:
    """一个 worker：反复取下一个没人在处理的成员来同步，直到队列里没有到期的任务项。"""
    exits.send_from(address, paced=True)  # 每晚同步前要先问每个角色的在线状态，这些请求算在森空岛的限额里
    while not _stopping and (item := _queue.next(_working)) is not None:
        _working.add(item[0])
        try:
            try:
                skip = await _skip(item)
                if skip is None:
                    async with asyncio.timeout(600):
                        status, records = await sync_user(item[0])
            except asyncio.CancelledError:
                raise  # 这一项留在队列里，下次启动再处理
            except Exception as exc:
                status, final = _queue.fail(item, exc)
                logger.warning("auto-arkgacha update_failed reason={} attempt={} status={} error_type={}", item[2], item[3] + 1, status, type(exc).__name__)
                await _tell_listeners(item[0], "failed", 0, final)
            else:
                if skip is not None:
                    _queue.skip(item)
                    logger.info("auto-arkgacha update_skipped reason={} why={}", item[2], skip)
                else:
                    _queue.finish(item, status, records)
                    logger.info("auto-arkgacha update_done reason={} status={} new_records={}", item[2], status, records)
                    await _tell_listeners(item[0], status, records, True)
        finally:
            _working.discard(item[0])
        await asyncio.sleep(REQUEST_GAP)


async def drain_queue() -> None:
    global _active, _resume_at
    if _queue is None or _busy.locked() or _stopping or time.monotonic() < _resume_at:
        return
    async with _busy:
        _active = asyncio.current_task()
        try:
            await queue_daily()  # 也补上机器人停机时错过的时段
            if _queue.next(_working) is None:  # 空闲时每 10 秒轮询一次，不必探测出口。
                return
            addresses, _ = await exits.live()
            async with asyncio.TaskGroup() as group:
                for address in addresses:
                    for _ in range(WORKERS):
                        group.create_task(_work(address))
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            _resume_at = time.monotonic() + PAUSE_SECONDS
            logger.error("auto-arkgacha worker_failed error_type={}", type(exc).__name__)
        finally:
            _active = None


async def _daily_tick() -> None:
    try:
        await queue_daily()
    except Exception as exc:
        logger.error("auto-arkgacha daily_queue_failed error_type={}", type(exc).__name__)


@on_start
async def _start() -> None:
    global _queue, _stopping
    try:
        _queue = Queue(STATE)
        _queue.initialize_day(datetime.now(timezone.utc))
    except sqlite3.Error as exc:  # 同步停到下次启动，别的功能照常
        _queue = None
        logger.error("auto-arkgacha off error_type={}", type(exc).__name__)
        return
    _stopping = False
    scheduler.add_job(_daily_tick, TRIGGER, id=DAILY_ID, replace_existing=True, max_instances=1, coalesce=True, misfire_grace_time=86400)
    scheduler.add_job(poll_queue, "interval", seconds=10, id=WORKER_ID, replace_existing=True, max_instances=1, coalesce=True)


@on_stop
async def _stop() -> None:
    global _stopping
    _stopping = True
    if _active is not None and _active is not asyncio.current_task():
        _active.cancel()
        await asyncio.gather(_active, return_exceptions=True)
