"""明日方舟抽卡记录，做法和终末地一样：保存记录、手动更新、每日同步。

上游的 `skland gacha` 每次都先去问游戏，也没有同步。这里和终末地一样：

    /mrfz抽卡记录         显示已保存的记录（不请求游戏的抽卡记录 API）
    /mrfz抽卡记录更新     请求游戏、保存所选角色新增的记录，再像上面一样显示
    /mrfz抽卡记录 限定池   只看一类卡池：限定池、常驻池、中坚池（选项 -k）

图是本项目自己画的（page.py：明日方舟终端风格，版式照 /zmd抽卡记录）。和 /zmd抽卡记录 一样，
记录一次只看一类：不带参数的指令不画图，回答记录里每类卡池一个按钮，另有一个拉取最新记录的
按钮（刚拉取过时没有）；选中的那一类画出来，其他类的按钮跟在后面。看别人的记录（/mrfz抽卡记录 @群友）也一样，
只是引用指令回复、没有拉取按钮，按钮带编号认人（plugins.strict_command.code_for）。
快捷指令按整句匹配、接不住后面的 @ 和编号，这两种写法由本插件的 others_command 另接。
一类卡池太多时分成三列，再多就分页。一次只发一页，默认第一页，点图后的按钮翻页，
也可以发 /mrfz抽卡记录 限定池 第2页。

此外，成员绑定的每个账号下的每个明日方舟角色每天同步一次，和终末地同在 00:30 开始
（有自己的队列和 worker，用同一个 Queue 类；登录已过期时的处理也一样）。官方 API 只保留有限时间内的抽卡记录，所以游戏
不再返回的记录，这里保存的仍然在。绑定之后（plugins.skland_bind_sign）立刻排一次同步，结束时通知
sync_listeners；有明日方舟角色但还从未同步过的成员，也会在 SEEN_SECONDS 内排进队列，已有成员在本插件
装上后都靠它同步了一次。
"""

from __future__ import annotations

import asyncio
import functools
import re
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import httpx
from apscheduler.triggers.cron import CronTrigger
from nonebot import get_driver, logger, on_command, require
from nonebot.matcher import current_matcher
from nonebot.adapters import Bot, Event, Message
from nonebot.exception import MatcherException
from nonebot.params import CommandArg
from nonebot.plugin import PluginMetadata
from sqlalchemy import select

require("nonebot_plugin_skland")
require("nonebot_plugin_apscheduler")
require("nonebot_plugin_orm")
require("nonebot_plugin_htmlrender")
require("plugins.skland_ark_assets")
require("plugins.skland_ef_theme")  # 分列排版（page.sheets 用它的 arrange）

from nonebot_plugin_alconna import Args, At, Match, Option, UniMessage, command_manager
from nonebot_plugin_alconna.consts import ALCONNA_RESULT
from nonebot_plugin_apscheduler import scheduler
from nonebot_plugin_orm import async_scoped_session, get_session
from nonebot_plugin_skland.api import SklandAPI, SklandLoginAPI
from nonebot_plugin_skland.commands import gacha as gacha_command
from nonebot_plugin_skland.commands.selection import check_user_character
from nonebot_plugin_skland.db_handler import get_character_gacha_records
from nonebot_plugin_skland.exception import SklandException
from nonebot_plugin_skland.matcher import skland_command
from nonebot_plugin_skland.model import Character, SkUser
from nonebot_plugin_skland.player_data import get_ark_card
from nonebot_plugin_skland.schemas import ArkCard
from nonebot_plugin_skland.services.gacha import get_all_gacha_records, group_gacha_records
from nonebot_plugin_skland.utils.message import send_request_error
from nonebot_plugin_user import UserSession, get_user

import plugins.skland_activity as activity
from plugins import ef_theme, skland_ark_assets
from plugins import skland_exits as exits
from plugins.skland_ef_theme.gacha import Sheet
from plugins.skland_away import paused_owners
from plugins.skland_auto_gacha.core import DAY_STARTS, Queue, TZ, login_expired
from plugins.quick_buttons import PAGE_COMMANDS, PAGE_POSITION, Rows, page_row, plain, send_buttons
from plugins.shared import begin_write, heybox_hint, heybox_hints_left, insert_new, retry_deadlock
from plugins.strict_command import AT_TO_VIEW, CODE_EXPIRED, MENTION_NOT_SEEN, about_kind, about_member, code_for, member_of, member_or_number, strict, typed_mention

from . import page as layout

__plugin_meta__ = PluginMetadata(
    name="Skland Arknights gacha",
    description="明日方舟抽卡记录：查看已保存的记录、手动更新，以及每天 00:30 起自动同步。",
    usage="/mrfz抽卡记录　/mrfz抽卡记录 @群友　/mrfz抽卡记录更新",
    type="application",
)

ROOT = Path(__file__).resolve().parents[2]
STATE = ROOT / "data/skland_auto_gacha/ark_queue.sqlite3"
TRIGGER = CronTrigger(hour=DAY_STARTS[0], minute=DAY_STARTS[1], second=0, timezone=TZ)
DAILY_ID = "skland_auto_arkgacha_daily"
WORKER_ID = "skland_auto_arkgacha_worker"
SEEN_ID = "skland_auto_arkgacha_seen"
SEEN_SECONDS = 60
WORKERS = 10  # 同时同步的成员数，每个出口各这么多。10 个时森空岛没有变慢，和终末地同步、竞速榜采集三项同时开也没有限流
REQUEST_GAP = 2  # 同一个 worker 两个成员之间的秒数
NO_RECORDS = "还没有保存的抽卡记录，请发送 /mrfz抽卡记录更新 拉取数据"
OTHER_NO_RECORDS = "对方还没有保存的明日方舟抽卡记录"
NONE_FETCHED = "刚才没有拉取到明日方舟的抽卡记录：官方接口只提供最近几个月的记录。更早的记录可发送 /导入小黑盒 小黑盒ID 补全"
SYNC_FAILED = "抽卡记录拉取失败，请稍后再试。如果一直失败，可能是登录凭证过期了，重新发送 /skl绑定 扫码即可"
USAGE = "用法：/mrfz抽卡记录更新，查看另一个角色时加 角色序号（如 角色2）"
PAGE_HELP = "查看该类卡池的第几页"
FETCHED = "已拉取最新记录，新增 {} 条"
NO_TOKEN = "这个角色所属的森空岛账号没有保存登录凭证，无法拉取抽卡记录。请重新发送 /skl绑定 扫码"

_queue: Queue | None = None
_busy = asyncio.Lock()
_active: asyncio.Task | None = None
_stopping = False


# ── 指令 ───────────────────────────────────────────────────────

SERVERS = {"1": "官服"}  # 其余渠道都是 B 服（同上游的页面）


def _kind_requested() -> str | None:
    matcher = current_matcher.get(None)
    result = getattr(matcher.state.get(ALCONNA_RESULT), "result", None) if matcher else None
    value = result.query("gacha.kind.kind") if result else None
    return str(value) if value else None


def _page_requested() -> int | None:
    matcher = current_matcher.get(None)
    result = getattr(matcher.state.get(ALCONNA_RESULT), "result", None) if matcher else None
    value = result.query("gacha.page.page") if result else None
    return int(value) if value is not None else None


def kind_menu(
    titles: list[str], suffix: str, total: int, fetched: int | None = None, *, own: bool = True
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
    own: bool = True, number: int = 1, total: int = 1,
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
        title += f"\n{plain(hint)}"
        said.append(hint)
    return title, rows, "\n".join(said)


async def show_saved(user_session: UserSession, *args, **kwargs) -> None:
    """出图或发送意外出错（包括截图超时：这一页不经过 skland_compact_images）时，至少告诉成员没成功
    （不能一声不响）。森空岛的错误照旧交给上游。"""
    try:
        await _show_saved(user_session, *args, **kwargs)
    except (MatcherException, SklandException):
        raise
    except Exception as e:
        logger.warning(f"Arknights gacha page failed: {type(e).__name__}")
        await UniMessage.text("抽卡记录图片生成失败，请稍后再试").send(reply_to=True)


async def _picture(
    summary: layout.Summary, key: str, card: ArkCard | None, nickname: str, channel: str, span: slice,
    page: int | None = None,
) -> tuple[Sheet, bytes, int, int] | None:
    """先按 -b / -l 截取卡池再分页，返回所选页的排版、图片、实际页码和总页数。"""
    pools = summary.kinds[key].pools[span]
    if not pools:
        return None
    now = time.time()
    await skland_ark_assets.ensure_avatars(layout.avatar_ids(pools))

    def draw(sheet: Sheet) -> str:  # 别人的角色卡没取到（card 为 None）时不画头像和等级
        return layout.page_html(
            summary, sheet, avatar=skland_ark_assets.charId_to_avatarUrl,
            avatar_url=card.status.avatar.url if card else "", level=card.status.level if card else "",
            nickname=nickname, server=SERVERS.get(channel, "B服"), now=now,
        )

    sheets = await layout.sheets(summary, key, draw, pools)
    total = len(sheets)
    number = min(max(page or 1, 1), total)
    sheet = sheets[number - 1]
    image = await ef_theme.render_page(draw(sheet), sheet.page_width, scale=sheet.scale)
    return sheet, image, number, total


async def _show_saved(
    user_session: UserSession,
    session: async_scoped_session,
    begin: Match[int],
    limit: Match[int],
    target: Match[At | int],
    bot: Bot,
    *,
    role_index: int | None = None,
    fetched: int | None = None,
    kind: str | None = None,
    page: int | None = None,
) -> None:
    """只用已保存的记录出图；头像和等级仍然来自角色卡。`fetched`：刚由 /mrfz抽卡记录更新 拉取过，新增了多少条。

    一次一类：不带类型先回答每类卡池一个按钮（不画图；要提醒小黑盒时才取角色卡），
    选中的那一类画出来，其他类的按钮跟在后面。看别人的记录引用指令回复，按钮带编号（见 strict_command.code_for）。"""
    own = not target.available
    if not own and not isinstance(target.result, At):  # 号码（/skland gacha 12345）：只认 @，也不为随手写的号码建成员
        await UniMessage.text(AT_TO_VIEW).send(reply_to=True)
        return
    viewer_id = user_session.user_id  # 回滚之后成员对象就过期了，再读编号会 MissingGreenlet：开头先取成普通值
    target_id = viewer_id if own else (await get_user(user_session.platform, str(target.result.target))).id
    selected = await check_user_character(target_id, user_session, session, app_code="arknights", role_index=role_index)
    if selected is None:  # 原因已经发给成员了
        return
    user, character = selected
    records = await get_character_gacha_records(character.id, session)
    if not records:
        await session.rollback()
        await UniMessage.text(OTHER_NO_RECORDS if not own else NO_RECORDS if fetched is None else NONE_FETCHED).send(reply_to=True)
        return
    character_id, nickname, channel = character.id, character.nickname, character.channel_master_id  # 会话结束前先取出来
    earliest, imported = min((r.gacha_ts for r in records), default=None), any((r.pos or 0) < 0 for r in records)
    summary = layout.summarize(group_gacha_records(records), time.time())
    titles = [layout.TITLES[key] for key in summary.kinds]
    kind = kind or _kind_requested()
    if page is None:
        page = _page_requested()
    hinting = own and earliest is not None and not imported and heybox_hints_left(character_id)  # 小黑盒提醒只对看自己记录的人说
    card = None
    if kind is not None:
        card = await _card(session, user, character, quiet=not own)  # 别人的角色卡只是头像和等级：取不到照样出图
        if card is None and own:  # 原因已经发给成员了
            return
    elif hinting:
        card = await _card(session, user, character, quiet=True)  # 取不到就不提醒，菜单照发（同 /zmd抽卡记录）
    else:
        await session.rollback()
    hint = heybox_hint(earliest, imported, "arknights", card.status.registerTs, character_id) if hinting and card else ""
    role = f" 角色{role_index}" if role_index is not None else ""
    # 按钮里放不了真的 @：看群友的记录时按钮带编号，编号记着是谁、哪个角色
    suffix = role if own else f" #{code_for('arknights', str(target.result.target), role_index)}"
    if kind is None:
        title, rows = kind_menu(titles, suffix, summary.pulls, fetched, own=own)
        # 无文字兜底：按钮被拒时下面改画第一类，其他类在图后用文字列出
        if await send_buttons(title + (f"\n{plain(hint)}" if hint else ""), rows):
            logger.info(f"Arknights gacha: kinds offered {titles}, {summary.pulls} pulls")
            return
        kind = titles[0]
        if card is None:
            await session.refresh(user)  # 回滚、提交之后 ORM 对象已过期：先重新读，否则取角色卡时 MissingGreenlet
            await session.refresh(character)
            card = await _card(session, user, character, quiet=not own)  # 别人的角色卡只是头像和等级：取不到照样出图
            if card is None and own:  # 原因已经发给成员了
                return
    key = next((key for key in summary.kinds if layout.TITLES[key] == kind), None)
    if key is None:
        await UniMessage.text(f"没有「{kind}」的抽卡记录，可以看的有：{'、'.join(titles)}").send(reply_to=True)
        return
    span = slice(begin.result if begin.available else None, limit.result if limit.available else None)
    picture = await _picture(summary, key, card, nickname, channel, span, page)
    if picture is None:
        await UniMessage.text("这个范围里没有卡池").send(reply_to=True)
        return
    sheet, image, number, total = picture
    await UniMessage.image(raw=image).send(reply_to=not own)
    try:  # 图已经发出去了：后面补的一句和按钮发不出时只记一条，不再说“生成失败”
        if target_id != viewer_id and login_lost(target_id):  # 对方的记录停在登录过期之前（/skland gacha @自己 不算对方）
            from plugins.skland_shortcuts import OTHER_RESCAN  # 用到时再取：不依赖插件的加载顺序

            await UniMessage.text(OTHER_RESCAN).send(reply_to=True)
        title, rows, said = after_menu(
            titles, sheet.title, suffix, fetched, hint, own=own, number=number, total=total
        )
        if rows:
            await send_buttons(title, rows, fallback=said)
        elif said:
            await UniMessage.text(said).send()
    except MatcherException:
        raise
    except Exception as e:
        logger.warning(f"Arknights gacha: what follows the picture not sent: {type(e).__name__}")
    logger.info(
        f"Arknights gacha page sent: {summary.pulls} pulls, {sheet.label} x{len(sheet.columns)}, page {number}/{total}"
    )


async def _card(session: async_scoped_session, user, character, *, quiet: bool = False):
    """角色卡（头像、等级、建号时间）；刷新过的 token 一并存下。取不到时返回 None，原因告诉成员。
    `quiet`：卡只是锦上添花（别人的头像、小黑盒提醒），什么错都不说、都当作取不到（接口回了不是 JSON 的页面也一样）。"""
    try:
        card = await get_ark_card(user, character)
    except SklandException as error:
        await session.commit()
        if not quiet:
            await send_request_error(error)
        return None
    except MatcherException:
        raise
    except Exception as error:
        if not quiet:
            raise
        logger.warning(f"Arknights role card unavailable: {type(error).__name__}")
        await session.commit()
        return None
    await session.commit()  # 保存刷新过的 token
    return card or None


gacha_command.gacha_handler = show_saved  # 上游的 `skland gacha` 在运行时才导入它

_gacha = next(option for option in skland_command.options if getattr(option, "name", "") == "gacha")
if not any(getattr(option, "name", "") == "--kind" for option in _gacha.options):
    with command_manager.update(skland_command):
        _gacha.options.append(Option("-k|--kind|kind", Args["kind", str], help_text="只看一类卡池：限定池、常驻池、中坚池"))
if not any(getattr(option, "name", "") == "--page" for option in _gacha.options):
    with command_manager.update(skland_command):
        _gacha.options.append(Option("-p|--page|page", Args["page", int], help_text=PAGE_HELP))

others_command = on_command("mrfz抽卡记录", aliases={"方舟抽卡记录", "明日方舟抽卡记录"}, rule=member_or_number, priority=5, block=True)


@others_command.handle()
async def _(event: Event, user_session: UserSession, session: async_scoped_session, bot: Bot, arg: Message = CommandArg()) -> None:
    """/mrfz抽卡记录 @群友（可再带角色序号）；@ 自己就是看自己的。只写号码的，告诉他要 @。
    看群友记录时按钮带编号认出是谁、哪个角色，翻页时页码在编号前面。"""
    asked, kind, page = about_member(arg), None, None
    if asked is None and (picked := about_kind(arg)) is not None:
        kind, code, page = picked
        if (asked := member_of("arknights", code)) is None:
            await UniMessage.text(CODE_EXPIRED).send(reply_to=True)  # 查别人的：引用指令回复
            await others_command.finish()
    if asked is None:
        await others_command.finish(MENTION_NOT_SEEN if typed_mention(arg) else AT_TO_VIEW)
    at, role_index = asked
    nothing = Match(None, False)
    target = nothing if at == event.get_user_id() else Match(At("user", at), True)
    await show_saved(
        user_session, session, nothing, nothing, target, bot, role_index=role_index, kind=kind, page=page
    )


update_command = on_command("mrfz抽卡记录更新", aliases={"方舟抽卡记录更新", "明日方舟抽卡记录更新"}, rule=strict, priority=5, block=True)


@update_command.handle()
async def _(user_session: UserSession, session: async_scoped_session, bot: Bot, arg: Message = CommandArg()) -> None:
    role = re.fullmatch(r"(?:(?:-r|--role)\s*(\d+))?", arg.extract_plain_text().strip())
    if role is None:
        await update_command.finish(USAGE)
    role_index = int(role[1]) if role[1] else None
    try:
        fetched = await _update(user_session, session, role_index)
    except MatcherException:
        raise
    except (SklandException, httpx.HTTPError) as e:
        await session.rollback()
        logger.warning(f"Arknights gacha update failed: {type(e).__name__}")
        await UniMessage.text(SYNC_FAILED).send(at_sender=True)
        return
    if fetched is not None:
        await session.refresh(user_session.user)  # _update 回滚过：成员对象已过期，不重新读一次，出图时一读成员编号就 MissingGreenlet
        nothing = Match(None, False)
        await show_saved(user_session, session, nothing, nothing, nothing, bot, role_index=role_index, fetched=fetched)


async def _update(user_session: UserSession, session: async_scoped_session, role_index: int | None) -> int | None:
    """拉取并保存所选角色的新记录，返回新增的条数；拉取不了时（原因已经告诉成员）返回 None。"""
    selected = await check_user_character(user_session.user_id, user_session, session, app_code="arknights", role_index=role_index)
    if selected is None:
        return None
    user, character = selected
    owner_id = user.owner_id
    role = SimpleNamespace(id=character.id, account_id=character.account_id, uid=character.uid, access_token=user.access_token)
    await session.rollback()  # 请求期间不持有事务
    if not role.access_token:
        await UniMessage.text(NO_TOKEN).send(at_sender=True)
        return None
    added = await _save(owner_id, role, await _pull(role, await SklandLoginAPI.get_grant_code(role.access_token, 1)))
    if isinstance(added, str):  # 拉取期间解绑了，或者换了账号
        await UniMessage.text(SYNC_FAILED).send(at_sender=True)
        return None
    logger.info(f"Arknights gacha update: {added} new records")
    await _tell_listeners(owner_id, "success", added, True)  # 和排队的同步一样（例如小黑盒导入据此核对）
    return added


# ── the sync ───────────────────────────────────────────────────────────


async def _pull(role, grant: str) -> dict[tuple[int, int], dict]:
    """向游戏要一个明日方舟角色的抽卡记录（官方只给最近一段时间的），按（时间，位置）去重。"""
    role_token = await SklandLoginAPI.get_role_token_by_uid(role.uid, grant)
    cookie = await SklandLoginAPI.get_ak_cookie(role_token)
    records = {}
    for category in await SklandAPI.get_gacha_categories(role.uid, role_token, role.access_token, cookie):
        async for record in get_all_gacha_records(role, category, role.access_token, role_token, cookie):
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


async def sync_user(owner_id: int) -> tuple[str, int]:
    """同步成员的每个明日方舟角色：返回（"success" | "partial" | 原因，新增行数）；全部角色失败时抛异常，交给队列处理。"""
    async with get_session() as session:  # 请求期间不持有事务
        rows = (await session.execute(
            select(Character.id, Character.account_id, Character.uid, SkUser.access_token)
            .join(Character.account).where(SkUser.owner_id == owner_id, Character.app_code == "arknights")
            .order_by(Character.account_id, Character.id))).all()
    if not rows:
        return "no_arknights_character", 0
    roles = [role for role in rows if role.access_token]
    if not roles:
        return "no_access_token", 0
    total, synced, errors, grants = 0, 0, [], {}
    for role in roles:
        try:
            if role.account_id not in grants:
                grants[role.account_id] = await SklandLoginAPI.get_grant_code(role.access_token, 1)
            records = await _pull(role, grants[role.account_id])
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            errors.append(exc)
            logger.warning("auto-arkgacha role_failed error_type={} said={}", type(exc).__name__, re.sub(r"\d{5,}", "<id>", str(exc))[:80])  # 号码不进日志
            continue
        added = await _save(owner_id, role, records)
        if isinstance(added, str):
            return added, total
        total += added
        synced += 1
    if not synced:
        raise next((e for e in errors if not login_expired(e)), errors[0])
    return ("partial" if errors else "success"), total


async def _owners() -> list[int]:
    async with get_session() as session:
        return list(await session.scalars(select(SkUser.owner_id).join(Character, Character.account_id == SkUser.id).where(Character.app_code == "arknights").distinct()))


async def queue_daily() -> None:
    if _queue is None or _stopping:
        return
    now = datetime.now(timezone.utc)
    if _queue.day_due(now):
        owners = await _owners()
        async with get_session() as session:
            away = await paused_owners(session)
        count = _queue.enqueue_day(now, [owner for owner in owners if owner not in away])
        logger.info("auto-arkgacha daily_queued users={} of={}", count, len(owners))


async def queue_unseen() -> None:
    """有明日方舟角色却从未同步过的成员：新绑定的，以及刚开始时的所有人（一次）。"""
    if _queue is None or _stopping:
        return
    with _queue.connection() as db:
        known = {row[0] for row in db.execute("SELECT user_id FROM results UNION SELECT user_id FROM pending")}
    if unseen := set(await _owners()) - known:
        async with get_session() as session:
            unseen -= await paused_owners(session)
        for owner in unseen:
            _queue.enqueue(owner)


async def poll_queue() -> None:
    global _active
    if not _stopping and (_active is None or _active.done()):
        _active = asyncio.create_task(drain_queue(), name="skland-auto-arkgacha")


def queue_after_binding(owner_id: int) -> bool:
    """绑定（第一个账号、另一个账号、重新登录）之后立刻排一次同步，不等 queue_unseen。排上了返回 True。"""
    if _queue is None or _stopping:
        return False
    _queue.enqueue(owner_id)
    return True


def bind_sync_pending(owner_id: int) -> bool:
    """绑定时排入的同步，第一次尝试还没结束。"""
    return _queue is not None and _queue.waiting(owner_id)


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
    exits.send_from(address)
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
    global _active
    if _queue is None or _busy.locked() or _stopping:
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
            logger.error("auto-arkgacha worker_failed error_type={}", type(exc).__name__)
        finally:
            _active = None


async def _daily_tick() -> None:
    try:
        await queue_daily()
    except Exception as exc:
        logger.error("auto-arkgacha daily_queue_failed error_type={}", type(exc).__name__)


async def _unseen_tick() -> None:
    try:
        await queue_unseen()
    except Exception as exc:
        logger.error("auto-arkgacha unseen_queue_failed error_type={}", type(exc).__name__)


@get_driver().on_startup
async def _start() -> None:
    global _queue, _stopping
    _queue = Queue(STATE)
    _queue.initialize_day(datetime.now(timezone.utc))
    _stopping = False
    scheduler.add_job(_daily_tick, TRIGGER, id=DAILY_ID, replace_existing=True, max_instances=1, coalesce=True, misfire_grace_time=86400)
    scheduler.add_job(poll_queue, "interval", seconds=10, id=WORKER_ID, replace_existing=True, max_instances=1, coalesce=True)
    scheduler.add_job(_unseen_tick, "interval", seconds=SEEN_SECONDS, id=SEEN_ID, replace_existing=True, max_instances=1, coalesce=True)


@get_driver().on_shutdown
async def _stop() -> None:
    global _stopping
    _stopping = True
    if _active is not None and _active is not asyncio.current_task():
        _active.cancel()
        await asyncio.gather(_active, return_exceptions=True)
