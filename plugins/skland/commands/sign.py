"""签到：/zmd签到、/mrfz签到（自己的），/签到详情 和分游戏的签到详情，超级用户的 /全体签到、/全体签到详情。

改自 nonebot-plugin-skland 的 commands/arksign.py 和 commands/endfield/sign.py（MIT，见 THIRD_PARTY_NOTICES）。
签的都是每晚签到那一套（plugins/skland_health）。
"""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import datetime

from nonebot import on_command
from nonebot.adapters import Message
from nonebot.params import CommandArg, RawCommand
from nonebot.permission import SUPERUSER
from nonebot_plugin_orm import async_scoped_session
from nonebot_plugin_user import UserSession

from plugins.command_tolerance import FAILED
from plugins.strict_command import alone, role_index, with_role

from ..db_handler import get_accounts
from ..errors import SignCacheFormatError, says_expired
from ..replies import NOT_BOUND, SHORT_NAMES, check_user_character, reason, send_roles
from ..schemas.sign import SignCacheEntry, SignGame
from ..services.sign import BEIJING, read_sign_cache, sign_failed

NO_ROLES = "当前没有可签到的{}角色"
SIGNED = "角色: {} 签到成功，获得了:\n{}"
NOT_SIGNED = "角色: {} 签到失败：{}"
NO_RESULT = "未找到签到结果"
STATUS = "{game}签到结果概览\n总计签到角色: {total}个\n成功签到: {done}个\n签到失败: {failed}个\n签到时间: {at}"
WAS_SIGNED = "{}：签到成功，获得了: {}"
WAS_ALREADY = "{}：已签到 (无需重复签到)"
WAS_NOT = "{}：签到失败: {}"
ALL_SIGNED = "{} {} 个角色都签上了"
SOME_SIGNED = "{} {} 个角色，签上 {} 个，失败 {} 个"
NONE_TO_SIGN = "{}没有要签的角色"
ROUND_DONE = "全体签到完成（{:%H:%M}）：{}。"
PAUSED = "疑似已离开的 {} 个账号没签。"
BROKEN = "另有 {} 处出错没签成，下一次自动签到会再签。"
SEE_FAILED = "要看失败的是哪几个，发 /全体签到详情。"
UNREADABLE = "{}的签到结果文件读不了，等下一轮签到"
NOTHING_YET = "{}还没有签到结果"

NAMES_SHOWN = 10  # /全体签到详情 里每种失败原因最多列几个角色
REASONS_SHOWN = 5  # 每款游戏最多列几种原因，其余合成一行：森空岛出故障时几百个角色一起失败，也只是一条不长的消息
_FAILED_AT = re.compile(r"^接口请求失败,\s*(?:角色 \S+ (?:终末地)?签到失败[：:]\s*)?")  # 存的原因前面带着角色 ID


# ── 一个角色的结果 ─────────────────────────────────────────────

def _title(entry: SignCacheEntry) -> str:
    return f"{entry['nickname']} | {entry['server_name']} | {entry['role_id']}"


def _awards(game: SignGame, result: dict) -> list[str]:
    if game == "arknights":
        return [f"{award['resource']['name']} x {award['count']}" for award in result["awards"]]
    named = result["resourceInfoMap"]
    items = [named.get(award["id"], {"name": "未知物品", "count": 0}) for award in result["awardIds"]]
    return [f"{item['name']} x{item['count']}" for item in items]


def _why(result: str) -> str:
    return reason(_FAILED_AT.sub("", result))


def _just_signed(game: SignGame, entry: SignCacheEntry) -> str:
    """刚签完说的话。"""
    if isinstance(entry["result"], dict):
        return SIGNED.format(_title(entry), "\n".join(_awards(game, entry["result"])))
    if sign_failed(entry["result"]):
        return NOT_SIGNED.format(_title(entry), _why(entry["result"]))
    return WAS_ALREADY.format(_title(entry))


def _was_signed(game: SignGame, entry: SignCacheEntry) -> str:
    """签到详情里的一行。"""
    if isinstance(entry["result"], dict):
        return WAS_SIGNED.format(_title(entry), " ".join(_awards(game, entry["result"])))
    if sign_failed(entry["result"]):
        return WAS_NOT.format(_title(entry), _why(entry["result"]))
    return WAS_ALREADY.format(_title(entry))


# ── 自己的 ─────────────────────────────────────────────────────

sign = on_command(
    "zmd签到", aliases={"终末地签到", "ef签到", "mrfz签到", "方舟签到", "明日方舟签到"},
    rule=with_role, priority=5, block=True)
status = on_command(
    "zmd签到详情", aliases={"终末地签到详情", "ef签到详情", "mrfz签到详情", "方舟签到详情", "明日方舟签到详情"},
    rule=with_role, priority=5, block=True)
both_status = on_command("签到详情", rule=alone, priority=5, block=True)


def _game_of(raw: str) -> SignGame:
    return "arknights" if "方舟" in raw or "mrfz" in raw else "endfield"


@sign.handle()
async def _(user_session: UserSession, session: async_scoped_session, raw: str = RawCommand()) -> None:
    """签自己这款游戏的全部角色；指令后面写了角色序号也一样，签过的不会再签。"""
    from plugins import skland_health  # 在本插件之后加载

    game = _game_of(raw)
    owner_id = user_session.user_id
    account_ids = [account.id for account in await get_accounts(owner_id, session)]
    await session.rollback()
    if not account_ids:
        await sign.finish(NOT_BOUND, at_sender=True)
    entries, broken = [], [0]
    for account_id in account_ids:
        entries += await skland_health.sign_account(account_id, game, broken, "Sign-in command")
    if not entries and not broken[0]:
        await send_roles(owner_id, session, NO_ROLES.format(SHORT_NAMES[game]))
        return
    lines = [_just_signed(game, entry) for entry in entries]
    if broken[0]:
        lines.append(FAILED)
    await sign.finish("\n".join(lines), at_sender=True)


def _status_text(game: SignGame, mine: Callable[[SignCacheEntry], bool]) -> str:
    """最近一轮签到里这些角色的结果；没有就是空的。"""
    try:
        cache = read_sign_cache(game)
    except SignCacheFormatError as e:
        return str(e)
    entries = [entry for entry in cache["data"] if mine(entry)] if cache else []
    if not entries:
        return ""
    failed = sum(sign_failed(entry["result"]) for entry in entries)
    counts = STATUS.format(
        game=SHORT_NAMES[game], total=len(entries), done=len(entries) - failed, failed=failed, at=cache["timestamp"])
    return "\n".join([counts, *(_was_signed(game, entry) for entry in entries)])


@status.handle()
async def _(
    user_session: UserSession, session: async_scoped_session, raw: str = RawCommand(), arg: Message = CommandArg(),
) -> None:
    game = _game_of(raw)
    number, owner_id = role_index(arg), user_session.user_id
    role_id = None
    if number is not None:
        selected = await check_user_character(owner_id, user_session, session, app_code=game, role_index=number)
        if selected is None:
            return
        role_id = selected[1].id
    elif not await get_accounts(owner_id, session):
        await status.finish(NOT_BOUND, at_sender=True)
    text = _status_text(game, lambda entry: entry["owner_id"] == owner_id and role_id in (None, entry["character_id"]))
    await status.finish(text or NO_RESULT, at_sender=True)


@both_status.handle()
async def _(user_session: UserSession, session: async_scoped_session) -> None:
    """自己的两款游戏一起看。"""
    owner_id = user_session.user_id
    if not await get_accounts(owner_id, session):
        await both_status.finish(NOT_BOUND, at_sender=True)
    texts = [_status_text(game, lambda entry: entry["owner_id"] == owner_id) for game in SHORT_NAMES]
    await both_status.finish("\n\n".join(dict.fromkeys(filter(None, texts))) or NO_RESULT, at_sender=True)


# ── 全体 ───────────────────────────────────────────────────────

sign_all = on_command("全体签到", rule=alone, permission=SUPERUSER, priority=5, block=True)
sign_all_status = on_command("全体签到详情", rule=alone, permission=SUPERUSER, priority=5, block=True)


def _game_count(game: SignGame, entries: list[SignCacheEntry]) -> str:
    name, failed = SHORT_NAMES[game], sum(sign_failed(entry["result"]) for entry in entries)
    if not entries:
        return NONE_TO_SIGN.format(name)
    if not failed:
        return ALL_SIGNED.format(name, len(entries))
    return SOME_SIGNED.format(name, len(entries), len(entries) - failed, failed)


def round_text(report, at: datetime) -> str:
    """/全体签到 签完回的那一条：每款游戏签上、失败多少，哪些账号按规则没签。"""
    parts = [ROUND_DONE.format(at, "；".join(_game_count(game, report.entries.get(game, [])) for game in SHORT_NAMES))]
    if report.paused:
        parts.append(PAUSED.format(report.paused))
    if report.broken:
        parts.append(BROKEN.format(report.broken))
    if any(sign_failed(entry["result"]) for entries in report.entries.values() for entry in entries):
        parts.append(SEE_FAILED)
    return "".join(parts)


def _cause(result: str) -> str:
    """失败原因，长数字不显示；登录过期的各种说法合成一种。"""
    said = _FAILED_AT.sub("", " ".join(result.split()))
    if says_expired(said):
        return "登录已过期"
    return re.sub(r"\d{5,}", "…", said)[:40] or "没有说原因"


def _failures(entries: list[SignCacheEntry]) -> list[str]:
    """失败的角色按原因归在一起，每种原因一行，人多的在前。"""
    by_cause: dict[str, list[str]] = {}
    for entry in entries:
        if sign_failed(entry["result"]):
            by_cause.setdefault(_cause(entry["result"]), []).append(f"{entry['nickname']}（{entry['server_name']}）")
    ranked = sorted(by_cause.items(), key=lambda item: -len(item[1]))
    lines = []
    for cause, names in ranked[:REASONS_SHOWN]:
        more = f" 等 {len(names)} 个" if len(names) > NAMES_SHOWN else ""
        lines.append(f"{cause}（{len(names)}）：{'、'.join(names[:NAMES_SHOWN])}{more}")
    if rest := ranked[REASONS_SHOWN:]:
        lines.append(f"其他 {len(rest)} 种原因（{sum(len(names) for _, names in rest)}）")
    return lines


def failures_text() -> str:
    """上一轮（每晚的或 /全体签到 的）每款游戏的数目和失败的角色，一条消息。"""
    lines = []
    for game, name in SHORT_NAMES.items():
        try:
            cache = read_sign_cache(game)
        except SignCacheFormatError:
            lines.append(UNREADABLE.format(name))
            continue
        if cache is None:
            lines.append(NOTHING_YET.format(name))
            continue
        lines.append(f"{_game_count(game, cache['data'])}（{cache['timestamp']}）")
        lines += _failures(cache["data"])
    return "\n".join(lines)


@sign_all.handle()
async def _() -> None:
    from plugins import skland_health  # 在本插件之后加载

    await sign_all.finish(round_text(await skland_health.run_daily_sign(), datetime.now(BEIJING)))


@sign_all_status.handle()
async def _() -> None:
    await sign_all_status.finish(failures_text())
