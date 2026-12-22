"""/树海肉鸽 等六个主题的总览和 /战绩详情、/收藏战绩详情，用明日方舟终端样式画。

看过自己的总览之后，详情不写主题和角色就沿用那次的（_recent）。"""

from __future__ import annotations

import asyncio
import re
import time
from collections.abc import Callable, Iterable
from html import escape

from nonebot import logger, on_command
from nonebot.adapters import Event, Message
from nonebot.exception import MatcherException
from nonebot.params import CommandArg, RawCommand
from nonebot.rule import Rule
from nonebot.typing import T_State
from nonebot_plugin_alconna import UniMessage
from nonebot_plugin_orm import async_scoped_session
from nonebot_plugin_user import UserSession, get_user
from pydantic import BaseModel, TypeAdapter, ValidationError

from plugins import ark_theme, ef_theme
from plugins.quick_buttons import Rows, rows_of, send_buttons
from plugins.skland.api import SklandAPI
from plugins.skland.errors import SklandException
from plugins.skland.model import Character, SkUser
from plugins.skland.replies import check_user_character, request_failed, rescan_text
from plugins.skland.schemas.account import CRED
from plugins.skland.schemas.rogue import TOPICS, Char, Record, RogueData
from plugins.skland.services.auth import refresh_credentials
from plugins.strict_command import (
    AT_TO_VIEW, MENTION_NOT_SEEN, ROLE_OPTION, about_member, command_ends_cleanly, command_with_mention, typed_mention,
    typed_number,
)

from .tiles import AVATAR_TIMEOUT, PAGE_CSS, TILE_CSS, WIDTH, _avatar, _img, _res, fill_avatars, foot, portrait

ROGUE_HINT = "看单局详情：/战绩详情 编号（收藏的用 /收藏战绩详情 编号）"
ROGUE_FAILED = "肉鸽战绩图生成失败，请稍后再试"
NOT_SYNCED = "账号身份尚未同步，请先发送 /skl角色更新"
NOT_UNDERSTOOD = "「{}」无法识别，这次没有执行。请重新发送完整的指令"
OUT_OF_RANGE = "{}编号应为 1-{}"
NO_RECORDS = "暂无{}"
KICKER = "Integrated Strategies"
BP = "BP {}"
SERVERS = ("B服", "官服")
SUMMARY = ("最高难度", "等级", "最高分")
COMMON = "常用干员"
RECENT = "最近战绩"
FAVORED = "收藏战绩"
RESULTS = ("失败", "胜利")
SCORE = "得分 {}"
RECORD_NUMBER = ("最近 #{}", "收藏 #{}")
INITIAL = "初始干员"
RECRUITED = "招募干员"
CANDLE = "蜡烛"
THIRD = "第三方"
REVIEW = "历程回顾"
RELICS = "收藏品"
TOTEMS = {
    "rogue_1": "剧目", "rogue_2": "符号认知", "rogue_3": "密文板",
    "rogue_4": "思绪", "rogue_5": "通宝", "rogue_6": "零件",
}
STATISTICS = "数据统计"
STATS = ("通过层数", "通过步数", "普通战斗次数", "精英战斗次数", "领袖战斗次数", "获得物品数", "招募干员次数")

NONE = "-"
RECENT_SHOWN = 10  # 总览只列最近这么多局，再早的仍可用编号查详情

THEMES = {"树海肉鸽": "黑流树海", "界园肉鸽": "界园", "萨卡兹肉鸽": "萨卡兹", "萨米肉鸽": "萨米", "水月肉鸽": "水月", "傀影肉鸽": "傀影"}
BUTTONS_TITLE = "**肉鸽战绩** 换个主题"
DETAIL_BUTTONS = 3  # 总览下面给最近这么多局的详情按钮

ROGUE_REMEMBER = 3600
ROGUE_LIMIT = 1000
_recent: dict[int, tuple[float, str, int | None]] = {}  # 成员 → 到期时间、主题 id、角色序号
TOPIC_NAMES = {topic_id: name for name, topic_id in TOPICS.items()}
# icons/rogue 里的图标用接口的编号起名，存成无损 WebP。浏览器缩小图片也是先逐级减半，所以宽高都是偶数的可以减半再存
# （至少留图上尺寸的两倍），画出来和原图一样；别的缩法会变样。
TOTEM_IMAGES = {"rogue_1": "capsule/{}.webp", "rogue_2": "mutation/pic_{}.webp"}

CSS = PAGE_CSS + TILE_CSS + """
.ak-head { padding-right: 210px; overflow-wrap: anywhere; }
.ak-head p { font-size: 19px; }
.ak-head .code { top: 34px; }
.ak-head .code b { font-size: 36px; }
.lead { display: flex; flex-wrap: wrap; gap: 0 16px; }
.lead > .ak-sec { max-width: 100%; }
.lead > .numbers, .lead > .review { flex: 1 0 600px; }
.lead > .numbers { margin-top: 16px; }
.numbers { display: flex; gap: 8px; }
.numbers > div { flex: 1; display: grid; align-content: center; gap: 4px; text-align: center;
  background: var(--ak-panel-2); border-top: 2px solid var(--ak-blue); padding: 14px 6px; }
.numbers small { color: var(--ak-sub); font-size: 17px; }
.numbers b { font: 700 32px/1.2 var(--ak-num); overflow-wrap: anywhere; }
.lead .numbers b { font-size: 38px; }
.wall, .items { display: flex; flex-wrap: wrap; gap: 8px; padding: 14px; }
.op { width: 116px; }
.op .nm { font-size: 17px; padding: 5px; white-space: normal; overflow-wrap: anywhere; text-align: center; }
.flags { position: absolute; top: 85px; left: 3px; display: flex; gap: 3px; }
.flags span { font-size: 14px; background: var(--ak-blue-2); color: white; padding: 1px 4px; }
.win { color: var(--ak-green); }
.loss { color: var(--ak-red); }
.run { display: grid; grid-template-columns: 110px 390px minmax(0, 1fr); gap: 18px; padding: 14px 16px;
  align-items: center; font-size: 19px; overflow-wrap: anywhere; }
.run + .run { border-top: 1px solid var(--ak-line); }
.run strong { display: grid; justify-items: center; border-right: 1px solid var(--ak-line-2); font-size: 23px; }
.run strong b { font: 700 32px/1.1 var(--ak-num); }
.run p { color: var(--ak-sub); margin-top: 8px; }
.run .score { margin-left: 18px; color: var(--ak-blue); }
.band { display: inline-block; width: 26px; height: 26px; vertical-align: middle; margin-right: 6px; }
.line, .squad { display: flex; gap: 6px; }
.line { flex-wrap: wrap; align-items: center; }
time { color: var(--ak-sub); margin-left: auto; font: 600 21px var(--ak-num); }
.squad { margin-top: 8px; }
.squad > * { width: 48px; min-width: 0; aspect-ratio: 1; background: var(--ak-panel-2); }
.ak-tag { font-size: 16px; line-height: 26px; overflow-wrap: anywhere; }
.review p { padding: 16px 20px; font-size: 20px; line-height: 1.65; white-space: pre-wrap; overflow-wrap: anywhere; }
.items { align-items: center; font: 700 26px var(--ak-num); }
.items img { width: 54px; height: 54px; }
.hint { margin-top: 14px; color: var(--ak-sub); font-size: 17px; }
.none { padding: 16px 20px; color: var(--ak-sub); font-size: 19px; }
"""


def _page(title: str, subtitle: str, code: str, body: str) -> str:
    return (
        f'<!doctype html><html><head><meta charset="utf-8"><style>{ark_theme.css()}{CSS}</style></head>'
        '<body class="ak"><div class="ak-head"><span class="ak-corner tl"></span><span class="ak-corner br"></span>'
        f'<div class="code"><b>{code}</b></div><div class="k">{KICKER}</div>'
        f'<h1>{title}</h1><p>{subtitle}</p></div>{body}{foot(time.time())}</body></html>'
    )


def _section(label: str, content: str) -> str:
    return f'<section class="ak-sec"><h3>{label}</h3>{content}</section>'


def _numbers(labels: tuple[str, ...], values: tuple[str | int, ...]) -> str:
    blocks = "".join(
        f"<div><small>{label}</small><b>{escape(str(value))}</b></div>"
        for label, value in zip(labels, values, strict=True)
    )
    return f'<div class="numbers">{blocks}</div>'


def _tile(char: Char, *, detail: bool) -> str:
    caption = ""
    if detail:
        flags = (f"<span>{CANDLE}</span>" if char.isCandle else "") + (
            f"<span>{THIRD}</span>" if char.type == "THIRD" else ""
        )
        caption = f'<div class="flags">{flags}</div><div class="nm">{escape(char.name)}</div>'
    return f'<div class="op">{portrait(char, compact=True, show_level=not detail)}{caption}</div>'


def _wall(label: str, chars: list[Char], *, detail: bool = True) -> str:
    tiles = "".join(_tile(char, detail=detail) for char in chars)
    return _section(label, f'<div class="wall">{tiles}</div>') if tiles else ""


def _tags(names: Iterable[str]) -> str:
    return "".join(f'<span class="ak-tag">{escape(name)}</span>' for name in names)


def _end_time(record: Record) -> str:
    return time.strftime("%m-%d %H:%M", time.localtime(float(record.endTs)))


def _band(record: Record, topic_id: str) -> str:
    icon = _res(f"rogue/band/{topic_id}/{record.band.id}.webp")
    return (_img(icon, "band") if icon else "") + escape(record.band.name)


def _run(record: Record, number: int, topic_id: str) -> str:
    outcome = "win" if record.success else "loss"
    stage = f" · {escape(record.lastStage)}" if record.lastStage else ""
    squad = "".join(_img(_avatar(char.id)) for char in record.lastChars)
    return (
        f'<article class="run"><strong class="{outcome}"><b>#{number}</b>{RESULTS[bool(record.success)]}</strong>'
        f'<div><b>{escape(record.mode)} · {record.modeGrade}</b><span class="score">{SCORE.format(record.score)}</span>'
        f'<p>{_band(record, topic_id)}{stage}</p></div>'
        f'<div><div class="line">{_tags(tag.name for tag in record.tagList)}<time>{_end_time(record)}</time></div>'
        f'<div class="squad">{squad}</div></div></article>'
    )


def overview_html(data: RogueData, topic_id: str, name: str, own: bool = True) -> str:
    """总览页。own：看的是自己的；看群友的不写怎么看单局详情，那个指令只出自己的对局。"""
    history, doctor = data.history, data.gameUserInfo
    top = f"{history.mode} · {history.modeGrade}" if history.mode else NONE
    best = _numbers(SUMMARY, (top, history.bpLevel, history.score))
    body = f'<div class="lead">{best}{_wall(COMMON, history.chars, detail=False)}</div>'
    if history.favourRecords:
        body += _section(FAVORED, "".join(_run(r, i, topic_id) for i, r in enumerate(history.favourRecords, 1)))
    recent = "".join(_run(r, i, topic_id) for i, r in enumerate(history.records[:RECENT_SHOWN], 1))
    body += _section(RECENT, recent or f'<p class="none">{NO_RECORDS.format(RECENT)}</p>')
    if own and (history.records or history.favourRecords):
        body += f'<div class="hint">{ROGUE_HINT}</div>'
    subtitle = f"{escape(doctor.name)} · {SERVERS[doctor.isOfficial]}"
    return _page(escape(name), subtitle, BP.format(history.bpLevel), body)


class EndingPart(BaseModel):
    content: str
    color: str


ENDING = TypeAdapter(list[EndingPart])
# 只允许颜色值，避免把接口文字当成额外的样式或外部资源。
COLOR = re.compile(r"#[\da-f]{3,8}|[a-z]+|(?:rgb|hsl)a?\([\d.,% /]+\)", re.I)


def _review(raw: str) -> str:
    try:
        parts = ENDING.validate_json(raw)
    except ValidationError:
        return ""
    if not parts:
        return ""
    spans = "".join(
        f'<span style="color:{part.color if COLOR.fullmatch(part.color) else "inherit"}">{escape(part.content)}</span>'
        for part in parts
    )
    return f'<section class="ak-sec review"><h3>{REVIEW}</h3><p>{spans}</p></section>'


def _totems(record: Record, topic_id: str) -> str:
    if topic_id not in TOTEMS:
        return ""
    path = TOTEM_IMAGES.get(topic_id)
    icons = []
    count = 0
    for item in record.totemList:
        if path and (icon := _res("rogue/" + path.format(item.id))):
            icons.append(_img(icon))
        else:
            count += item.count
    quantity = str(count) if count or not icons else ""
    return _section(TOTEMS[topic_id], f'<div class="items">{"".join(icons)}{quantity}</div>')


def detail_html(data: RogueData, topic_id: str, name: str, record: Record, number: int, favored: bool) -> str:
    outcome = "win" if record.success else "loss"
    title = f'<span class="{outcome}">{RESULTS[bool(record.success)]}</span> {escape(record.lastStage)}'
    subtitle = " · ".join((
        escape(name), f"{escape(record.mode)} · {record.modeGrade}", _band(record, topic_id),
        SCORE.format(record.score), _end_time(record),
    ))
    relics = _tags(
        item.name for key in record.gainRelicList
        if isinstance(key, str) and (item := data.itemInfo.get(key)) and item.name
    )
    stats = _numbers(STATS, (
        record.cntCrossedZone, record.cntArrivedNode, record.cntBattleNormal, record.cntBattleElite,
        record.cntBattleBoss, record.cntGainRelicItem, record.cntRecruitUpgrade,
    ))
    body = (
        f'<div class="lead">{_wall(INITIAL, record.initChars)}{_review(record.endingText)}</div>'
        + _wall(RECRUITED, record.troopChars)
        + (_section(RELICS, f'<div class="items">{relics}</div>') if relics else "")
        + _totems(record, topic_id)
        + _section(STATISTICS, stats)
    )
    return _page(title, subtitle, RECORD_NUMBER[favored].format(number), body)


def _remember(owner: int, topic_id: str, role: int | None) -> None:
    now = time.monotonic()
    # 按总览发出的顺序淘汰，查详情不延长有效期。
    _recent.pop(owner, None)
    while _recent:
        first = next(iter(_recent))
        if _recent[first][0] > now and len(_recent) < ROGUE_LIMIT:
            break
        del _recent[first]
    _recent[owner] = (now + ROGUE_REMEMBER, topic_id, role)


def _last_view(owner: int) -> tuple[str, int | None]:
    entry = _recent.get(owner)
    if entry and entry[0] > time.monotonic():
        return entry[1], entry[2]
    _recent.pop(owner, None)
    return "", None


def _topic(data: RogueData, requested: str) -> tuple[str, str]:
    """标题用接口里的名字，按钮和查询用 THEMES 里的主题。"""
    selected = next((topic for topic in data.topics if topic.isSelected), None)
    topic_id = selected.id if selected and selected.id else requested
    name = selected.name if selected and selected.name else TOPIC_NAMES.get(requested or topic_id, "")
    return topic_id, name


@refresh_credentials
async def _fetch(user: SkUser, character: Character, topic_id: str) -> RogueData:
    cred = CRED(cred=user.cred, token=user.cred_token, userId=user.skland_user_id)
    return await SklandAPI.get_rogue(cred, str(character.uid), topic_id)


async def _load(
    owner: int, user_session: UserSession, session: async_scoped_session, role: int | None, topic_id: str,
) -> RogueData | None:
    own = owner == user_session.user_id  # 提交之后成员对象就过期了，再读编号会 MissingGreenlet
    selected = await check_user_character(owner, user_session, session, app_code="arknights", role_index=role)
    if selected is None:
        return None
    if not selected[0].skland_user_id:
        await session.rollback()
        await UniMessage.text(NOT_SYNCED).send(at_sender=True)
        return None

    try:
        data = await _fetch(*selected, topic_id)
    except SklandException as error:
        await session.commit()
        await UniMessage.text(rescan_text(error, own=own) or request_failed(error)).send(at_sender=True)
        return None
    await session.commit()
    return data


async def _send_page(draw: Callable[[], str], char_ids: set[str], own: bool) -> bool:
    try:
        # 一整页共用等待上限，避免缺图多时逐批等待。
        await asyncio.wait_for(fill_avatars(char_ids), timeout=AVATAR_TIMEOUT)
    except MatcherException:
        raise
    except Exception as e:
        logger.warning(f"Arknights rogue avatars unavailable: {type(e).__name__}")

    try:
        image = await ef_theme.render_page(draw(), WIDTH, height=1, scale=1.25, quality=55)
        await UniMessage.image(raw=image).send(at_sender=own, reply_to=not own)
    except MatcherException:
        raise
    except Exception as e:
        logger.warning(f"Arknights rogue page failed: {type(e).__name__}")
        await UniMessage.text(ROGUE_FAILED).send(at_sender=own, reply_to=not own)
        return False
    return True


def rogue_buttons(shown: str, records: int, role: int | None) -> tuple[str, Rows]:
    """总览下面的按钮：最近几局的详情，和其他主题；带上这张图的主题和角色。"""
    suffix = f" 角色{role}" if role is not None else ""
    details = [(f"详情 {i}", f"/战绩详情 {i} {shown}".rstrip() + suffix) for i in range(1, min(records, DETAIL_BUTTONS) + 1)]
    themes = [(command, f"/{command}{suffix}") for command, theme in THEMES.items() if theme != shown]
    return BUTTONS_TITLE, rows_of(details) + rows_of(themes)


async def show_overview(
    user_session: UserSession, session: async_scoped_session, topic_id: str, at: str | None, role: int | None,
) -> None:
    owner = user_session.user_id
    target_id = (await get_user(user_session.platform, at)).id if at else owner
    own = target_id == owner
    data = await _load(target_id, user_session, session, role, topic_id)
    if not data:
        return

    topic_id, name = _topic(data, topic_id)
    history = data.history
    ids = {char.id for char in history.chars}
    ids.update(
        char.id for record in history.favourRecords + history.records[:RECENT_SHOWN] for char in record.lastChars
    )
    sent = await _send_page(lambda: overview_html(data, topic_id, name, own), ids, own)
    if sent and own:
        _remember(owner, topic_id, role)
        # 无文字兜底：图上已有结果，图后再跟一条文字会刷屏。
        await send_buttons(*rogue_buttons(TOPIC_NAMES.get(topic_id, ""), len(history.records), role))


async def show_detail(
    user_session: UserSession, session: async_scoped_session, number: int, theme: str | None, role: int | None,
    favored: bool,
) -> None:
    """只看发指令的人自己的；没写主题、角色时沿用刚看过的总览。"""
    owner = user_session.user_id
    topic_id, last_role = _last_view(owner)
    if theme:
        topic_id = TOPICS[theme]
    data = await _load(owner, user_session, session, last_role if role is None else role, topic_id)
    if not data:
        return

    records = data.history.favourRecords if favored else data.history.records
    if not 1 <= number <= len(records):
        label = FAVORED if favored else RECENT
        message = OUT_OF_RANGE.format(label, len(records)) if records else NO_RECORDS.format(label)
        await UniMessage.text(message).send(at_sender=True)
        return

    record = records[number - 1]
    topic_id, name = _topic(data, topic_id)
    ids = {char.id for char in record.initChars + record.troopChars}
    await _send_page(lambda: detail_html(data, topic_id, name, record, number, favored), ids, own=True)


# ── 指令 ────────────────────────────────────────────────────────


async def _overview_asked(event: Event, state: T_State) -> bool:
    return command_with_mention(event, state)


async def _detail_asked(event: Event, state: T_State) -> bool:
    """编号可以紧贴着指令写。"""
    return command_ends_cleanly(event, state, digits=True)


_first, *_others = THEMES
overview = on_command(_first, aliases=set(_others), rule=Rule(_overview_asked), priority=5, block=True)
detail = on_command("战绩详情", aliases={"收藏战绩详情"}, rule=Rule(_detail_asked), priority=5, block=True)
_DETAIL = re.compile(rf"(\d+)(?:\s+({'|'.join(THEMES.values())})(?=\s|$))?\s*{ROLE_OPTION.pattern}")


@overview.handle()
async def _(
    user_session: UserSession, session: async_scoped_session, raw: str = RawCommand(), arg: Message = CommandArg(),
) -> None:
    member = about_member(arg)
    text = arg.extract_plain_text().strip()
    own = ROLE_OPTION.fullmatch(text)
    if member is None and own is None:
        said = (AT_TO_VIEW if typed_number(arg) else MENTION_NOT_SEEN if typed_mention(arg)
                else NOT_UNDERSTOOD.format(text[:20]))
        await UniMessage.text(said).finish(reply_to=True)
    at, role = member or (None, int(own[1]) if own[1] else None)
    await show_overview(user_session, session, TOPICS[THEMES[raw.lstrip("/")]], at, role)


@detail.handle()
async def _(
    user_session: UserSession, session: async_scoped_session, raw: str = RawCommand(), arg: Message = CommandArg(),
) -> None:
    text = arg.extract_plain_text().strip()
    asked = _DETAIL.match(text)
    if asked is None:
        await UniMessage.text(ROGUE_HINT).finish(reply_to=True)
    if rest := text[asked.end():].strip():
        await UniMessage.text(NOT_UNDERSTOOD.format(rest[:20])).finish(reply_to=True)
    number, theme, role = asked.groups()
    await show_detail(user_session, session, int(number), theme, int(role) if role else None, favored="收藏" in raw)
