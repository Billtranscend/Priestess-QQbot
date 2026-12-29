"""/肉鸽 选主题，/树海肉鸽 等主题的总览和 /战绩详情、/收藏战绩详情，用明日方舟终端样式画。

看过自己的总览之后，详情不写主题和角色就沿用那次的（_recent）。"""

from __future__ import annotations

import asyncio
import re
import time
from collections.abc import Callable, Iterable
from dataclasses import replace
from html import escape

from pydantic import BaseModel, TypeAdapter, ValidationError

from plugins import ark_theme, ef_theme
from plugins.command_words import (
    AT_TO_VIEW, MENTION_NOT_SEEN, ROLE_OPTION, TYPED_NUMBER, about_member, glues, only_text, typed_mention,
)
from plugins.members import MemberId, member_id
from plugins.shared import tell_superusers
from plugins.skland.api import SklandAPI
from plugins.skland.db_handler import keep_tokens
from plugins.skland.errors import SklandException
from plugins.skland.model import Character, SkUser
from plugins.skland.replies import check_user_character, refused, request_failed
from plugins.skland.schemas.account import CRED
from plugins.skland.schemas.rogue import TOPICS, Char, ItemInfo, Record, RogueData
from plugins.skland.services.auth import refresh_credentials
from priestess import (
    Asked, AsyncSession, Message, Work, answer, command, commands, finish, logger, on_message, send_buttons,
)
from priestess.app import in_background
from priestess.buttons import Rows, rows_fit, rows_of
from priestess.database import get_session
from priestess.qq.outbox import NotSent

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
TOPIC_ITEMS = "主题道具"
BAND_ICON = "https://web.hycdn.cn/arknights/game/assets/roguelike/band/{}.png"
KNOWN_TYPES = {"", "NORMAL", "FREE", "UPGRADE_BONUS", "ASSIST", "THIRD_LOW", "MERCENARY", "MONTHLY", "THIRD"}
UNKNOWN_TYPE = "集成战略战绩出现了未识别的干员类型 {}，请核对单局详情的标记。"
TOTEMS = {
    "rogue_1": "剧目", "rogue_2": "符号认知", "rogue_3": "密文板",
    "rogue_4": "思绪", "rogue_5": "通宝", "rogue_6": "零件",
}
STATISTICS = "数据统计"
STATS = ("通过层数", "通过步数", "普通战斗次数", "精英战斗次数", "领袖战斗次数", "获得物品数", "招募干员次数")

NONE = "-"
RECENT_SHOWN = 10  # 总览只列最近这么多局，再早的仍可用编号查详情

THEMES = {"树海肉鸽": "黑流树海", "界园肉鸽": "界园", "萨卡兹肉鸽": "萨卡兹", "萨米肉鸽": "萨米", "水月肉鸽": "水月", "傀影肉鸽": "傀影"}
TOPIC_COMMAND = "{}肉鸽"
BUTTONS_TITLE = "**肉鸽战绩** 换个主题"
MENU = "肉鸽"
MENU_TITLE = "**肉鸽战绩** 看哪个主题？"
MENU_WORDS = "看哪个主题的肉鸽战绩？"  # 按钮发不出时，下面一行一条指令
THEME_FIRST = "看群友的要写上主题，比如 /萨米肉鸽 @群友"
DETAIL_BUTTONS = 3  # 总览下面给最近这么多局的详情按钮

ROGUE_REMEMBER = 3600
ROGUE_LIMIT = 1000
_recent: dict[int, tuple[float, str, int | None]] = {}  # 成员 → 到期时间、主题 id、角色序号
_topics: dict[str, str] = {}  # 只记公开的编号和全名，选中了哪个主题看各自的回答
_checked_at = 0.0
_warned: set[str] = set()
TOPIC_NAMES = {topic_id: name for name, topic_id in TOPICS.items()}
# icons/rogue 里的图标用接口的编号起名，存成无损 WebP。浏览器缩小图片也是先逐级减半，所以宽高都是偶数的可以减半再存
# （至少留图上尺寸的两倍），画出来和原图一样；别的缩法会变样。
TOTEM_IMAGES = {"rogue_1": "capsule/{}.webp", "rogue_2": "mutation/pic_{}.webp"}

CSS = PAGE_CSS + TILE_CSS + """
/* 短局的招募干员、收藏品和主题道具可以并排，内容多时各自换行。 */
body.ak { display: flex; flex-wrap: wrap; column-gap: 12px; }
body > * { width: 100%; }
body > .ak-sec:has(> .wall, > .items) { width: auto; flex: auto; max-width: 100%; }
.ak-head h1 { padding-right: 180px; }
.ak-head p { font-size: 18px; overflow-wrap: anywhere; }
.ak-head .code { top: 34px; }
.ak-head .code b { font-size: 36px; }
.lead { display: flex; flex-wrap: wrap; column-gap: 12px; }
.lead > .ak-sec { max-width: 100%; }
.lead > .numbers, .lead > .review { flex: 1 0 400px; }
.lead > .numbers { margin-top: 16px; }
.lead > .numbers:not(:only-child) > div:first-child { flex: 2; }
.numbers { display: flex; gap: 6px; }
.numbers > div { flex: 1; display: grid; align-content: center; gap: 4px; text-align: center;
  background: var(--ak-panel-2); border-top: 2px solid var(--ak-blue); padding: 12px 4px; }
.numbers small { color: var(--ak-sub); font-size: 17px; }
.numbers b { font: 700 32px/1.2 var(--ak-num); overflow-wrap: anywhere; }
.wall, .items { display: flex; flex-wrap: wrap; gap: 8px; padding: 10px; }
.op { width: 108px; }
.op .nm { padding: 5px; text-align: center; }
.flags { position: absolute; top: 81px; left: 3px; display: flex; gap: 3px; }
.flags span { font-size: 15px; line-height: 21px; background: var(--ak-blue-2); color: white; padding: 0 4px; }
.win { color: var(--ak-green); }
.loss { color: var(--ak-red); }
.run { display: grid; grid-template-columns: 76px 294px minmax(0, 1fr); gap: 14px; padding: 12px;
  align-items: center; font-size: 18px; overflow-wrap: anywhere; }
.run + .run { border-top: 1px solid var(--ak-line); }
.run strong { display: grid; justify-items: center; border-right: 1px solid var(--ak-line-2); font-size: 23px; }
.run strong b { font: 700 32px/1.1 var(--ak-num); }
.run p { color: var(--ak-sub); margin-top: 8px; }
.run .score { margin-left: 18px; color: var(--ak-blue); }
.band { display: inline-block; width: 26px; height: 26px; vertical-align: middle; margin-right: 6px;
  background: center/contain no-repeat; }
.band.phantom { background-size: auto 120%; }
.line, .squad { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; }
time { color: var(--ak-sub); margin-left: auto; font: 600 20px var(--ak-num); white-space: nowrap; }
.line { margin-bottom: 6px; }
.squad > * { width: 44px; aspect-ratio: 1; background: var(--ak-panel-2); }
.ak-tag { font-size: 17px; line-height: 26px; overflow-wrap: anywhere; }
.review, .ak-sec:has(> .items) { display: flex; flex-direction: column; }
.review p { margin: auto 0; padding: 12px 14px; font: 18px/1.65 var(--ak-num); white-space: pre-wrap; overflow-wrap: anywhere; }
.items { margin: auto 0; align-items: center; font: 700 26px var(--ak-num); }
.items:has(:only-child), .items:not(:has(*)) { justify-content: center; }
.items img { width: 54px; height: 54px; }
.hint { margin-top: 14px; color: var(--ak-sub); font-size: 17px; }
.none { padding: 14px 16px; color: var(--ak-sub); font-size: 18px; }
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


def _band(record: Record) -> str:
    icon = ""
    if re.fullmatch(r"[\w-]+", record.band.id):
        # 傀影的十张分队图自带一圈透明边，背景放大后裁掉。
        extra = " phantom" if re.fullmatch(r"rogue_1_band_(?:[1-9]|10)", record.band.id) else ""
        icon = f'<i class="band{extra}" style="background-image: url({BAND_ICON.format(record.band.id)})"></i>'
    return icon + escape(record.band.name)


def _run(record: Record, number: int) -> str:
    outcome = "win" if record.success else "loss"
    stage = f" · {escape(record.lastStage)}" if record.lastStage else ""
    squad = "".join(_img(_avatar(char.id)) for char in record.lastChars)
    return (
        f'<article class="run"><strong class="{outcome}"><b>#{number}</b>{RESULTS[bool(record.success)]}</strong>'
        f'<div><b>{escape(record.mode)} · {record.modeGrade}</b><span class="score">{SCORE.format(record.score)}</span>'
        f'<p>{_band(record)}{stage}</p></div>'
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
        body += _section(FAVORED, "".join(_run(r, i) for i, r in enumerate(history.favourRecords, 1)))
    recent = "".join(_run(r, i) for i, r in enumerate(history.records[:RECENT_SHOWN], 1))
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


def _totems(record: Record, topic_id: str, items: dict[str, ItemInfo]) -> str:
    path = TOTEM_IMAGES.get(topic_id)
    icons = []
    count = 0
    for item in record.totemList:
        if path and (icon := _res("rogue/" + path.format(item.id))):
            icons.append(_img(icon))
        elif topic_id not in TOTEMS and (info := items.get(item.id)) and info.name:
            icons.append(_tags([f"{info.name} × {item.count}"]))
        else:
            count += item.count
    quantity = str(count) if count or not icons else ""
    return _section(TOTEMS.get(topic_id, TOPIC_ITEMS), f'<div class="items">{"".join(icons)}{quantity}</div>')


def detail_html(data: RogueData, topic_id: str, name: str, record: Record, number: int, favored: bool) -> str:
    outcome = "win" if record.success else "loss"
    title = f'<span class="{outcome}">{RESULTS[bool(record.success)]}</span> {escape(record.lastStage)}'
    subtitle = " · ".join((
        escape(name), f"{escape(record.mode)} · {record.modeGrade}", _band(record),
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
        + _totems(record, topic_id, data.itemInfo)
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
    """接口没有标出选中项时，用本次请求的编号。"""
    selected = next((topic for topic in data.topics if topic.isSelected), None)
    topic_id = selected.id if selected and selected.id else requested
    name = (selected and selected.name) or _topics.get(topic_id) or TOPIC_NAMES.get(topic_id, "")
    return topic_id, name


def _match_name(word: str) -> str:
    """全名优先，片段要唯一，不能猜是哪一期。"""
    exact = [key for key, name in _topics.items() if word == name]
    found = exact or [key for key, name in _topics.items() if word in name]
    return found[0] if len(found) == 1 else ""


def _topics_old() -> bool:
    return not _topics or time.monotonic() - _checked_at >= ROGUE_REMEMBER


def _resolve_topic(word: str) -> str:
    return TOPICS.get(word) or (word if word in _topics else _match_name(word))


async def _notify(kinds: set[str]) -> None:
    # 只通知枚举值，不带上整份回答或角色资料。
    labels = [re.sub(r"\d{5,}", "<id>", k) if re.fullmatch(r"[A-Z][A-Z_0-9]{0,39}", k) else "?" for k in sorted(kinds)]
    logger.warning(f"Arknights rogue unknown operator types: {', '.join(labels)}")
    try:
        if await tell_superusers(UNKNOWN_TYPE.format("、".join(labels)), "Arknights rogue"):
            return
    except Exception as e:
        logger.warning(f"Arknights rogue notice failed: {type(e).__name__}")
    _warned.difference_update(kinds)


async def _learn(data: RogueData) -> None:
    global _checked_at
    if names := {t.id: t.name for t in data.topics if t.id and t.name}:
        _topics.clear()
        _topics.update(names)
        _checked_at = time.monotonic()
    history = data.history
    kinds = {char.type for run in history.records + history.favourRecords
             for char in (*run.initChars, *run.troopChars, *run.lastChars)}
    kinds.update(char.type for char in history.chars)
    if unknown := kinds - KNOWN_TYPES - _warned:
        _warned.update(unknown)
        in_background(_notify(unknown), "Arknights rogue: unknown types")


@refresh_credentials
async def _fetch(user: SkUser, character: Character, topic_id: str) -> RogueData:
    cred = CRED(cred=user.cred, token=user.cred_token, userId=user.skland_user_id)
    return await SklandAPI.get_rogue(cred, str(character.uid), topic_id)


async def _load(owner: int, asker: int, session: AsyncSession, role: int | None, topic_id: str) -> RogueData:
    """这个角色的战绩；取不到就说原因，到此为止。"""
    selected = await check_user_character(owner, asker, session, app_code="arknights", role_index=role)
    await session.close()  # 问森空岛的时候不占着数据库连接；两个对象已经读出来的照样能用
    if selected is None:  # 原因已经发出
        await finish()
    user, character = selected
    if not user.skland_user_id:
        await finish(NOT_SYNCED, at_sender=True)
    data, why = None, ""
    try:
        data = await _fetch(user, character, topic_id)
    except SklandException as e:
        why = await refused(e, user, character, own=owner == asker) or request_failed(e)
    session.add(user)  # 途中续期的 token 改在它上面
    await keep_tokens(session, "Arknights rogue")
    if why:
        await finish(why, at_sender=True)
    await _learn(data)
    return data


async def _send_page(draw: Callable[[], str], char_ids: set[str], own: bool) -> None:
    try:
        # 一整页共用等待上限，避免缺图多时逐批等待。
        await asyncio.wait_for(fill_avatars(char_ids), timeout=AVATAR_TIMEOUT)
    except Exception as e:
        logger.warning(f"Arknights rogue avatars unavailable: {type(e).__name__}")

    try:
        image = await ef_theme.render_page(draw(), WIDTH, height=1, scale=1.25, quality=55)
        await answer(image, at_sender=own, reply_to=not own)
    except Exception as e:
        if isinstance(e, NotSent) and not e.picture:  # 话没送到不算没画成：再说一句也送不到
            raise
        logger.warning(f"Arknights rogue page failed: {type(e).__name__}")
        await finish(ROGUE_FAILED, at_sender=own, reply_to=not own)


def _suffix(role: int | None) -> str:
    return f" 角色{role}" if role is not None else ""


def theme_rows(current: str, suffix: str) -> Rows:
    """除 current 外的每个主题一个按钮。新出的主题用它的全名，写在 /肉鸽 后面：重启以后名单是空的，单独一条的指令认不出来。"""
    themes = [(word, f"/{word}{suffix}") for word, theme in THEMES.items()
              if TOPICS[theme] != current and (not _topics or TOPICS[theme] in _topics)]
    extra = [name for key, name in _topics.items()
             if key != current and key not in TOPIC_NAMES and _match_name(name) == key]
    return rows_fit([(TOPIC_COMMAND.format(name), f"/{MENU} {name}{suffix}") for name in extra]) + rows_of(themes)


def rogue_buttons(shown: str, records: int, role: int | None) -> tuple[str, Rows]:
    """总览下面的按钮：最近几局的详情，和其他主题；带上这张图的主题和角色。"""
    suffix = _suffix(role)
    details = [(f"详情 {i}", f"/战绩详情 {i} {shown}".rstrip() + suffix) for i in range(1, min(records, DETAIL_BUTTONS) + 1)]
    return BUTTONS_TITLE, rows_of(details) + theme_rows(_resolve_topic(shown), suffix)


async def show_overview(
    owner: int, session: AsyncSession, topic_id: str, person: str | None, role: int | None,
) -> None:
    target_id = await member_id(person) if person else owner
    own = target_id == owner
    data = await _load(target_id, owner, session, role, topic_id)
    topic_id, name = _topic(data, topic_id)
    history = data.history
    ids = {char.id for char in history.chars}
    ids.update(
        char.id for record in history.favourRecords + history.records[:RECENT_SHOWN] for char in record.lastChars
    )
    await _send_page(lambda: overview_html(data, topic_id, name, own), ids, own)
    if own:
        _remember(owner, topic_id, role)
        # 无文字兜底：图上已有结果，图后再跟一条文字会刷屏。
        await send_buttons(*rogue_buttons(TOPIC_NAMES.get(topic_id, name), len(history.records), role))


async def show_detail(
    owner: int, session: AsyncSession, number: int, theme: str | None, role: int | None, favored: bool,
) -> None:
    """只看发指令的人自己的；没写主题、角色时沿用刚看过的总览。"""
    topic_id, last_role = _last_view(owner)
    role = last_role if role is None else role
    data = None
    if theme:
        topic_id = _resolve_topic(theme)
        # 冷启动或主题表过期时先问默认主题；若正好选中它，就不用再取一遍战绩。
        if not topic_id and _topics_old():
            data = await _load(owner, owner, session, role, "")
            topic_id = _resolve_topic(theme)
        if not topic_id:
            await finish(NOT_UNDERSTOOD.format(theme[:20]), reply_to=True)
    if data is None or _topic(data, "")[0] != topic_id:
        data = await _load(owner, owner, session, role, topic_id)
    records = data.history.favourRecords if favored else data.history.records
    if not 1 <= number <= len(records):
        label = FAVORED if favored else RECENT
        await finish(OUT_OF_RANGE.format(label, len(records)) if records else NO_RECORDS.format(label), at_sender=True)

    record = records[number - 1]
    topic_id, name = _topic(data, topic_id)
    ids = {char.id for char in record.initChars + record.troopChars}
    await _send_page(lambda: detail_html(data, topic_id, name, record, number, favored), ids, own=True)


# ── 指令 ────────────────────────────────────────────────────────

_DETAIL = re.compile(rf"(\d+)(?:\s+([^-\s]\S*)(?=\s|$))?\s*{ROLE_OPTION.pattern}")


@on_message(93)
def _topic_overview(message: Message) -> Work | None:
    """已登记的指令先认。没取过主题表时静默等下一次战绩回答，不为猜测指令向森空岛发请求。"""
    first = message.parts[0] if message.parts and isinstance(message.parts[0], str) else ""
    if not _topics or not (match := re.match(r"/(\S+?)肉鸽(?=\s|$|[@＠])", first)):
        return None
    topic_id = _match_name(match[1])
    if not topic_id or match[0][1:] in commands.commands:
        return None
    asked = commands.read(message, (match[0][1:],))
    return _matched_overview(asked, topic_id) if asked else None


async def _matched_overview(asked: Asked, topic_id: str) -> None:
    owner = await member_id(asked.sender.id)
    async with get_session() as session:
        await _overview(asked, owner, session, topic_id)


@command(MENU, rule=glues(mention=True))
async def choose_theme(asked: Asked, owner: MemberId, session: AsyncSession) -> None:
    """后面写了主题就直接看，没写就给按钮。主题的名单以森空岛的回答为准，出了新主题就多一个按钮。"""
    own = ROLE_OPTION.fullmatch(asked.text)
    word = "" if own else asked.text.split()[0]
    if typed_mention(asked):
        await finish(MENTION_NOT_SEEN, reply_to=True)
    if asked.mentions and not word:
        await finish(THEME_FIRST, reply_to=True)
    role = int(own[1]) if own and own[1] else None
    topic_id = word and _resolve_topic(word)
    if not topic_id and _topics_old():
        await _load(owner, owner, session, role, "")
        topic_id = word and _resolve_topic(word)
    if topic_id:
        parts = [part.replace(word, "", 1) if isinstance(part, str) else part for part in asked.parts]
        await _overview(replace(asked, parts=parts), owner, session, topic_id)
        return
    if word:
        await finish(NOT_UNDERSTOOD.format(word[:20]), reply_to=True)
    rows = theme_rows("", _suffix(role))
    await send_buttons(MENU_TITLE, rows, fallback="\n".join([MENU_WORDS, *(line for row in rows for _, line in row)]))


@command("树海肉鸽", "界园肉鸽", "萨卡兹肉鸽", "萨米肉鸽", "水月肉鸽", "傀影肉鸽", rule=glues(mention=True))
async def theme_overview(asked: Asked, owner: MemberId, session: AsyncSession) -> None:
    await _overview(asked, owner, session, TOPICS[THEMES[asked.typed]])


async def _overview(asked: Asked, owner: int, session: AsyncSession, topic_id: str) -> None:
    """固定简称和从回答里认出的主题共用角色、群友参数。"""
    member, own = about_member(asked), ROLE_OPTION.fullmatch(asked.text)
    if member is None and own is None:
        number = TYPED_NUMBER.fullmatch(only_text(asked) or "")
        said = (AT_TO_VIEW if number else MENTION_NOT_SEEN if typed_mention(asked)
                else NOT_UNDERSTOOD.format(asked.text[:20]))
        await finish(said, reply_to=True)
    person, role = member or (None, int(own[1]) if own[1] else None)
    await show_overview(owner, session, topic_id, person, role)


@command("战绩详情", "收藏战绩详情", rule=glues(digits=True))
async def single_run(asked: Asked, owner: MemberId, session: AsyncSession) -> None:
    """编号可以紧贴着指令写；只看自己的。"""
    wanted = _DETAIL.match(asked.text)
    if wanted is None:
        await finish(ROGUE_HINT, reply_to=True)
    if rest := asked.text[wanted.end():].strip():
        await finish(NOT_UNDERSTOOD.format(rest[:20]), reply_to=True)
    number, theme, role = wanted.groups()
    await show_detail(owner, session, int(number), theme, int(role) if role else None, asked.typed.startswith("收藏"))
