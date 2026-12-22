"""明日方舟账号卡和分页干员练度（/mrfz开盒 [@用户] [筛选词…] [第N页] [角色序号]）。

首页显示账号概况、助战、基建和练度最高的一页干员。指定筛选词或页码时只显示干员列表。

    operators.py  画列表页
    query.py      筛选词
    roster.py     列出哪些干员、按什么顺序
    rogue.py      肉鸽战绩（/树海肉鸽 等指令）
    tiles.py      几种图共用的本地头像、图标和干员格子；图标在 icons/
"""

from __future__ import annotations

import re
import time
from datetime import timedelta
from html import escape

from nonebot import logger, on_command, require
from nonebot.adapters import Message
from nonebot.adapters.onebot.v11 import MessageEvent
from nonebot.exception import MatcherException
from nonebot.params import CommandArg
from nonebot.plugin import PluginMetadata
from nonebot.rule import Rule
from nonebot.typing import T_State

require("plugins.skland")
require("nonebot_plugin_htmlrender")
require("nonebot_plugin_user")
require("nonebot_plugin_orm")

from nonebot_plugin_alconna import UniMessage
from nonebot_plugin_orm import async_scoped_session
from nonebot_plugin_user import UserSession, get_user

from plugins import ark_theme, ef_theme
from plugins.ark_tables import OperatorCatalog, OperatorCatalogEntry, gacha_table_data
from plugins.open_box import NO_OPERATORS, PAGE, CardRequest, page_of
from plugins.skland.api import SklandAPI
from plugins.skland.db_handler import keep_tokens
from plugins.skland.errors import RequestException, SklandException
from plugins.skland.model import Character, SkUser
from plugins.skland.replies import check_user_character, request_failed, rescan_text
from plugins.skland.schemas.account import CRED
from plugins.skland.schemas.ark_card import ArkCard, AssistChar, Recruit
from plugins.skland.services.auth import refresh_credentials
from plugins.strict_command import CODE_EXPIRED, MENTION_NOT_SEEN, command_with_mention, typed_mention

from . import operators, rogue  # noqa: F401  加载时注册肉鸽战绩的指令
from .query import OperatorQuery, read_query
from .roster import OperatorCard, list_operators
from .tiles import PAGE_CSS, WIDTH, _avatar, _img, _rarity, _res, _skill_icon, fill_avatars, foot

__plugin_meta__ = PluginMetadata(
    name="Arknights roster",
    description="明日方舟角色卡：账号概况、助战、基建和干员练度",
    usage="/mrfz开盒 [@用户] [筛选词…] [第N页] [角色序号]",
    type="application",
)

CARD_FAILED = "角色卡生成失败，请稍后再试"
TRAINING_ORDER = "练度高的在前"
NO_RECRUIT = "未开放"
RECRUIT_DONE = "招募已全部完成"
RECRUIT_LEFT = "{}后全部完成"

CSS = PAGE_CSS + operators.GRID_CSS + """
/* head: doctor + secretary */
.ak-head.pl { padding-right: 260px; }
.ak-head.pl .code b small { font-family: var(--ak-cjk); font-size: 17px; font-weight: 700; letter-spacing: 0; color: var(--ak-blue); }
.who { display: flex; gap: 18px; align-items: center; margin-top: 12px; }
.who .avatar { width: 78px; height: 78px; flex: none; border: 1px solid var(--ak-line-2); background: var(--ak-panel-2); position: relative; }
.who .avatar:after { content: ""; position: absolute; right: -1px; bottom: -1px; width: 12px; height: 12px; background: var(--ak-blue); clip-path: polygon(100% 0, 100% 100%, 0 100%); }
.who .avatar img, .who .avatar .ph { width: 76px; height: 76px; }
.who h1 { margin-top: 0; font-size: 36px; }
.who p { margin-top: 4px; font-size: 16px; }
.sec { position: absolute; right: 26px; bottom: 26px; display: flex; gap: 10px; align-items: center; }
.sec img, .sec .ph { width: 52px; height: 52px; border: 1px solid var(--ak-line-2); }
.sec small { display: block; font-family: var(--ak-num); font-size: 12px; letter-spacing: 3px; color: var(--ak-faint); text-align: right; }
.sec b { display: block; font-size: 16px; text-align: right; }

/* status tiles */
.tiles { display: grid; grid-template-columns: repeat(5, 1fr); gap: 10px; margin-top: 16px; }
.tiles div { position: relative; background: var(--ak-panel); border: 1px solid var(--ak-line); padding: 9px 14px 10px; }
.tiles div:before { content: ""; position: absolute; left: -1px; top: -1px; width: 26px; height: 3px; background: var(--ak-blue); }
.tiles small { font-size: 14px; font-weight: 700; color: var(--ak-sub); }
.tiles b { display: block; margin-top: 2px; font-family: var(--ak-num); font-weight: 700; font-size: 32px; line-height: 1.1; letter-spacing: .5px; color: #fff; }
.tiles b span { font-size: 20px; color: var(--ak-faint); }
.tiles i { font-style: normal; font-size: 13px; color: var(--ak-faint); }

/* assist operators */
.assist { display: grid; grid-template-columns: repeat(3, 1fr); gap: 12px; padding: 14px 16px 16px; }
.as { display: flex; gap: 14px; background: var(--ak-panel-2); border: 1px solid var(--ak-line); padding: 10px; }
.as .pic { width: 88px; height: 88px; flex: none; position: relative; border-bottom: 4px solid; background: #111; }
.as .pic img, .as .pic .ph { width: 88px; height: 84px; object-fit: cover; }
.as .nm { font-size: 20px; font-weight: 900; color: #fff; }
.as .meta { margin-top: 4px; display: flex; gap: 6px; align-items: center; font-size: 13px; color: var(--ak-sub); }
.as .meta img { width: 22px; height: 22px; }
.as .meta b { font-family: var(--ak-num); font-size: 19px; color: #fff; }
.as .sk { margin-top: 6px; display: flex; gap: 8px; align-items: center; font-size: 13px; color: var(--ak-sub); }
.as .sk img, .as .sk .ph { width: 34px; height: 34px; border: 1px solid var(--ak-line-2); }

/* base */
.base { display: grid; grid-template-columns: repeat(5, 1fr); gap: 1px; background: var(--ak-line); border-top: 1px solid var(--ak-line); }
.base div { background: var(--ak-panel); padding: 10px 14px; display: flex; gap: 10px; align-items: center; }
.base img { width: 30px; height: 30px; opacity: .85; }
.base small { display: block; font-size: 13px; color: var(--ak-sub); }
.base b { display: block; font-family: var(--ak-num); font-size: 22px; line-height: 1.15; color: #fff; }
.base b span { font-family: var(--ak-cjk); font-size: 13px; font-weight: 400; color: var(--ak-faint); }

.stats { display: flex; gap: 8px; padding: 12px 16px 0; }
"""


def _assist(char: AssistChar, card: ArkCard, catalog: dict[str, OperatorCatalogEntry]) -> str:
    entry = catalog.get(char.charId)
    rarity = _rarity(entry)
    color = ark_theme.RARITY_COLOR.get(rarity, "#777")
    elite = _res(f"ark_card/elite/elite_{char.evolvePhase}.png")
    potential = _res(f"ark_card/potential/potential_{char.potentialRank}.png") if char.potentialRank else ""
    trained = f"专精 {char.specializeLevel}" if char.specializeLevel else f"技能 {char.mainSkillLvl}"
    module = card.equipmentInfoMap.get(char.equip.id) if char.equip else None
    if module and module.typeIcon != "original":
        trained += f" · 模组 {module.typeIcon.upper()} 等级{char.equip.level}"
    return (
        f'<div class="as"><div class="pic" style="border-bottom-color:{color}">'
        f'{_img(_avatar(char.charId, char.skinId))}</div>'
        f'<div><div class="nm">{escape(entry.name if entry else card.name_of(char.charId))}</div>'
        f'<div class="meta">{_img(elite) if elite else ""}<b>Lv.{char.level}</b>'
        f'{_img(potential) if potential else ""}<span>{rarity}★</span></div>'
        f'<div class="sk">{_img(_skill_icon(char.skillId))}<span>{trained}</span></div></div></div>'
    )


def _secretary(card: ArkCard, catalog: dict[str, OperatorCatalogEntry]) -> str:
    """页头的助理干员，没有设置时不画。"""
    secretary = card.status.secretary
    if secretary is None or not secretary.charId:
        return ""
    entry = catalog.get(secretary.charId)
    name = entry.name if entry else card.name_of(secretary.charId)
    return (
        f'<div class="sec"><div><small>ASSISTANT</small><b>{escape(name)}</b></div>'
        f'{_img(_avatar(secretary.charId, secretary.skinId))}</div>'
    )


def _countdown(seconds: float) -> str:
    seconds = int(seconds)
    if seconds >= 86400:
        return f"{seconds // 86400}天{seconds % 86400 // 3600}小时"
    return f"{seconds // 3600}小时{seconds % 3600 // 60}分"


def _recruited(slots: list[Recruit], now: float) -> int:
    """没在招募的栏位，加上到了时间还没去收的。"""
    return sum(slot.state == 1 or 0 < slot.finishTs <= now for slot in slots)


def _recruit_note(slots: list[Recruit], now: float) -> str:
    """最晚的那个栏位还要多久招完。"""
    if not slots:
        return NO_RECRUIT
    latest = max(slot.finishTs for slot in slots)
    if latest <= now:
        return RECRUIT_DONE
    left = timedelta(seconds=latest - now)
    hours, minutes = divmod(left.seconds // 60, 60)
    text = f"{left.days}天{hours}小时" if left.days > 0 else f"{hours}小时" if hours else ""
    return RECRUIT_LEFT.format(f"{text}{minutes}分钟")


def _training(card: ArkCard) -> str:
    room = card.building.training
    if room is None:
        return "未建造"
    trainee = card.charInfoMap.get(room.trainee.charId) if room.trainee else None
    return trainee.name if trainee and trainee.name else "空闲"


def _base(card: ArkCard) -> str:
    b = card.building
    icon = lambda n: _res(f"ark_card/building/{n}.png")
    levels = lambda rooms: "·".join(str(r.level) for r in rooms) or "-"
    cells = [
        (icon("manufact"), "制造站", f"{len(b.manufactures)}<span> 座 Lv{levels(b.manufactures)}</span>"),
        (icon("trading"), "贸易站", f"{b.trading_stock}/{sum(t.stockLimit for t in b.tradings)}<span> 订单</span>"),
        (icon("dorm"), "宿舍", f"{len(b.dormitories)}<span> 间 Lv{levels(b.dormitories)}</span>"),
        (icon("meeting"), "会客室", f"{len(b.meeting.clue.board) if b.meeting else 0}/7<span> 线索</span>"),
        (icon("labor"), "无人机", f"{b.labor.labor_now}/{b.labor.maxValue}"),
        ("", "控制中枢", f"Lv{b.control.level}"),
        ("", "发电站", f"{len(b.powers)}<span> 座 Lv{levels(b.powers)}</span>"),
        ("", "办公室", f"{b.hire.refreshCount if b.hire else 0}/3<span> 次刷新</span>"),
        ("", "训练室", escape(_training(card))),
        (icon("tired"), "疲劳干员", f"{len(b.tiredChars)}<span> 位</span>"),
    ]
    return "".join(f'<div>{_img(i) if i else ""}<div><small>{a}</small><b>{v}</b></div></div>' for i, a, v in cells)


def _status_tiles(card: ArkCard, now: float) -> str:
    st, ap, tower = card.status, card.status.ap, card.tower.reward
    ap_now = ap.ap_now
    ap_note = "已回满" if ap_now >= ap.max else f"{_countdown(ap.completeRecoveryTime - now)}后回满"
    tower_note = f"{_countdown(tower.termTs - now)}后结束" if tower.termTs > now else "本期已结束"
    recruited = _recruited(card.recruit, now)
    tiles = [
        ("理智", f"{ap_now}<span>/{ap.max}</span>", ap_note),
        ("日常任务", f"{card.routine.daily.current}<span>/{card.routine.daily.total}</span>", "已完成"),
        ("周常任务", f"{card.routine.weekly.current}<span>/{card.routine.weekly.total}</span>", "已完成"),
        ("剿灭作战", f"{card.campaign.reward.current}<span>/{card.campaign.reward.total}</span>", "本周合成玉"),
        ("保全派驻", f"{tower.higherItem.current}<span>/{tower.higherItem.total}</span>", tower_note),
        ("公开招募", f"{recruited}<span>/{len(card.recruit)}</span>", _recruit_note(card.recruit, now)),
        ("干员", str(st.charCnt or len(card.chars)), "已招募"),
        ("时装", str(st.skinCnt), "已拥有"),
        ("家具", str(max(st.furnitureCnt, card.building.furniture.total)), "已拥有"),
        ("蚀刻章", str(card.medal.total), "已获得"),
    ]
    return "".join(f"<div><small>{a}</small><b>{b}</b><i>{c}</i></div>" for a, b, c in tiles)


def _stats(card: ArkCard, catalog: dict[str, OperatorCatalogEntry]) -> str:
    e2 = sum(1 for c in card.chars if c.evolvePhase == 2)
    six = sum(1 for c in card.chars if _rarity(catalog.get(c.charId)) == 6)
    m3 = sum(1 for c in card.chars for s in c.skills if s.specializeLevel == 3)
    modules = sum(
        1 for c in card.chars if c.defaultEquipId
        and (info := card.equipmentInfoMap.get(c.defaultEquipId)) and info.typeIcon != "original"
    )
    return (
        f'<span class="ak-tag b">6★ {six}</span><span class="ak-tag">精英二 {e2}</span>'
        f'<span class="ak-tag">专精三技能 {m3}</span><span class="ak-tag">已装备模组 {modules}</span>'
    )


def render(card: ArkCard, catalog: dict[str, OperatorCatalogEntry], cards: list[OperatorCard], total: int) -> str:
    now = time.time()
    st = card.status
    order = TRAINING_ORDER + (" · " + PAGE.format(1, total) if total > 1 else "")
    joined = time.strftime("%Y-%m-%d", time.localtime(st.registerTs))
    stage = re.sub(r"^(st|main)_", "", st.mainStageProgress)
    stage_text = f" · 主线 {escape(stage)}" if stage else " · 主线已全部通关"
    assists = "".join(_assist(c, card, catalog) for c in card.assistChars) or '<div class="ak-empty">未设置助战干员</div>'

    return (
        f'<!doctype html><html><head><meta charset="utf-8"><style>{ark_theme.css()}{CSS}</style></head>'
        '<body class="ak">'
        f"""<div class="ak-head pl"><span class="ak-corner tl"></span><span class="ak-corner br"></span>
  <div class="code">OPERATORS<b>{len(card.chars)} <small>位干员</small></b></div>
  <div class="k">Rhodes Island · Doctor Record</div>
  <div class="who">
    <div class="avatar">{_img(_avatar(st.avatar.id) or st.avatar.url)}</div>
    <div><h1>{escape(st.name)}</h1>
      <p>UID {escape(st.uid)} · 等级 {st.level} · 入职 {joined}{stage_text}</p></div>
  </div>
  {_secretary(card, catalog)}
</div>
<div class="tiles">{_status_tiles(card, now)}</div>
<div class="ak-sec"><h3>助战干员<small>Support Unit</small></h3><div class="assist">{assists}</div></div>
<div class="ak-sec"><h3>基建<small>Rhodes Island Base</small></h3><div class="base">{_base(card)}</div></div>
<div class="ak-sec"><h3>干员<small class="cjk">{order}</small></h3>
<div class="stats">{_stats(card, catalog)}</div>{operators.operator_grid(cards)}</div>"""
        + foot(now)
        + "</body></html>"
    )


async def _card_arguments(event: MessageEvent, state: T_State) -> bool:
    """类似 strict_command，但不带空格的 "/mrfz开盒-r 2" 也算数。"""
    return command_with_mention(event, state, ("-r", "--role"))


open_box = on_command(
    "mrfz开盒",
    aliases={"方舟开盒", "明日方舟开盒", "mrfz卡片", "方舟卡片", "明日方舟卡片", "mrfz查询", "方舟查询", "明日方舟查询"},
    rule=Rule(_card_arguments),
    priority=5,
    block=True,
)


@refresh_credentials
async def _fetch_card(user: SkUser, char: Character) -> ArkCard:
    return await SklandAPI.ark_card(CRED(cred=user.cred, token=user.cred_token), char.uid)


async def _load_card(
    selected: tuple[SkUser, Character], session: async_scoped_session, home: bool, own: bool,
) -> ArkCard | None:
    try:
        return await _fetch_card(*selected)
    except MatcherException:
        raise
    except Exception as e:
        if rescan := rescan_text(e, own=own):
            await open_box.finish(rescan)
        if not home and isinstance(e, SklandException):
            await UniMessage.text(request_failed(e)).send(at_sender=True)
            return None
        logger.warning(f"Arknights roster request failed: {type(e).__name__}")
        await open_box.finish(CARD_FAILED if home else operators.OPERATORS_FAILED)
    finally:
        await keep_tokens(session, "Arknights roster")


async def _prepare_avatars(cards: list[OperatorCard], home_card: ArkCard | None) -> None:
    ids = {c.entry.char_id for c in cards}
    if home_card is not None:
        ids.update(c.charId for c in home_card.assistChars)
        if secretary := home_card.status.secretary:
            ids.add(secretary.charId)
    try:
        await fill_avatars(ids)
    except MatcherException:
        raise
    except Exception as e:
        logger.warning(f"Arknights operator avatars unavailable: {type(e).__name__}")


async def _send_page(
    card: ArkCard, catalog: OperatorCatalog, query: OperatorQuery, request: CardRequest, own: bool,
) -> None:
    try:
        found = list_operators(catalog, card, query)
        if not found:
            message = NO_OPERATORS.format(len(card.chars), query.summary)
            await UniMessage.text(message).finish(at_sender=own, reply_to=not own)
        cards, number, total = page_of(found, request.page, operators.OPERATORS_PER_PAGE)
        await _prepare_avatars(cards, card if request.home else None)
        if request.home:
            html = render(card, catalog.by_id, cards, total)
        else:
            html = operators.page_html(
                card.status.name, query.summary, cards, count=len(found), number=number, total=total,
            )
        image = await ef_theme.render_page(html, WIDTH, height=1, scale=operators.SCALE, quality=operators.QUALITY)
        await UniMessage.image(raw=image).send(at_sender=own, reply_to=not own)
    except MatcherException:
        raise
    except Exception as e:
        logger.warning(f"Arknights operator page failed: {type(e).__name__}")
        message = CARD_FAILED if request.home else operators.OPERATORS_FAILED
        await UniMessage.text(message).send(at_sender=own, reply_to=not own)
        return
    await operators.BOX.offer(request, number, total, own)


@open_box.handle()
async def handle_roster(
    event: MessageEvent, user_session: UserSession, session: async_scoped_session, arg: Message = CommandArg(),
) -> None:
    request = operators.BOX.request(event.message, arg)
    if request is None:
        await UniMessage.text(CODE_EXPIRED).finish(at_sender=True)
    if request.platform_id is None and typed_mention(arg):
        await UniMessage.text(MENTION_NOT_SEEN).finish(at_sender=True)
    try:
        catalog = gacha_table_data.operator_catalog
        if not catalog.entries:
            catalog = gacha_table_data.load_operator_catalog()
        query = read_query(catalog, request.words)
    except (RequestException, ValueError) as e:
        await UniMessage.text(str(e)).finish(at_sender=True)

    owner = user_session.user_id
    target = (await get_user(user_session.platform, request.platform_id)).id if request.platform_id else owner
    own = target == owner
    selected = await check_user_character(target, user_session, session, app_code="arknights", role_index=request.role)
    if selected is None:
        return
    card = await _load_card(selected, session, request.home, own)
    if card is not None:
        await _send_page(card, catalog, query, request, own)
