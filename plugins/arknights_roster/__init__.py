"""明日方舟账号卡和分页干员练度（/mrfz开盒 [@用户] [筛选词…] [第N页] [角色序号]，或者 /mrfz开盒 养成统计）。

首页显示账号概况、助战、基建和练度最高的一页干员。指定筛选词或页码时只显示干员列表。

    operators.py      画列表页
    training.py       养成统计的数字
    materials.py      养成材料和背包抵扣
    training_page.py  画养成统计
    operator_page.py  画一位干员的养成明细
    query.py          筛选词
    roster.py         列出哪些干员、按什么顺序
    rogue.py          肉鸽战绩（/树海肉鸽 等指令）
    tiles.py          几种图共用的本地头像、图标和干员格子；图标在 icons/
"""

from __future__ import annotations

import asyncio
import contextlib
import time
from collections import Counter
from collections.abc import Awaitable, Callable
from dataclasses import replace
from datetime import timedelta
from functools import partial
from html import escape

from plugins import ark_theme, ef_theme
from plugins.ark_tables import BADGE, OperatorCatalog, OperatorCatalogEntry, gacha_table_data, numeral
from plugins.command_words import CODE_EXPIRED, MENTION_NOT_SEEN, glues, typed_mention
from plugins.members import MemberId, member_id
from plugins.open_box import NO_OPERATORS, PAGE, CardRequest, page_of, read_bag
from plugins.skland.api import SklandAPI
from plugins.skland.db_handler import keep_tokens
from plugins.skland.errors import RequestException, SklandException
from plugins.skland.model import Character, SkUser
from plugins.skland.replies import check_user_character, refused, request_failed
from plugins.skland.schemas.account import CRED
from plugins.skland.schemas.ark_card import ArkCard, AssistChar, Recruit
from plugins.skland.schemas.ark_training import ArkBackpack
from plugins.skland.services.auth import refresh_credentials
from priestess import Asked, AsyncSession, answer, command, finish, logger
from priestess.qq.outbox import NotSent

from . import operator_page, operators, rogue, training, training_page  # noqa: F401  加载时注册肉鸽战绩的指令
from .query import OperatorOwnership, OperatorQuery, read_query
from .roster import OperatorCard, list_operators
from .tiles import (
    AVATAR_TIMEOUT, PAGE_CSS, WIDTH, _avatar, _img, _rarity, _res, _skill_icon, fill_avatars, foot, module_type,
    rank_icon,
)

CARD_FAILED = "角色卡生成失败，请稍后再试"
STAGE = " · 主线 {}"
CLEARED = " · 主线已全部通关"
MASTERY_LABEL = "专精{}技能"
TRAINING_ORDER = "练度高的在前"
NO_RECRUIT = "未开放"
RECRUIT_DONE = "招募已全部完成"
RECRUIT_LEFT = "{}后全部完成"

CSS = PAGE_CSS + operators.GRID_CSS + """
.ak-head.pl { padding-right: 226px; }
.ak-head.pl .code { top: 14px; font-size: 15px; line-height: 1.2; }
.ak-head.pl .code b small { font-family: var(--ak-cjk); font-size: 17px; font-weight: 700; letter-spacing: 0; color: var(--ak-blue); }
.who { display: flex; gap: 12px; align-items: center; margin-top: 12px; }
.who .avatar { width: 78px; height: 78px; flex: none; border: 1px solid var(--ak-line-2); background: var(--ak-panel-2); position: relative; }
.who .avatar:after { content: ""; position: absolute; right: -1px; bottom: -1px; width: 12px; height: 12px; background: var(--ak-blue); clip-path: polygon(100% 0, 100% 100%, 0 100%); }
.who .avatar img, .who .avatar .ph { width: 76px; height: 76px; }
.who h1 { margin-top: 0; font-size: 36px; }
.who p { margin-top: 4px; font: 17px var(--ak-num); }
.sec { position: absolute; right: 26px; bottom: 26px; display: flex; gap: 10px; align-items: center; }
.sec img, .sec .ph { width: 52px; height: 52px; border: 1px solid var(--ak-line-2); }
.sec small { display: block; font-family: var(--ak-num); font-size: 14px; letter-spacing: 3px; color: var(--ak-faint); text-align: right; }
.sec b { display: block; max-width: 128px; font-size: 17px; text-align: right; }
.sec b, .as .nm { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }

/* 理智、招募和保全的倒计时比其他状态长。 */
.tiles { display: grid; grid-template-columns: 200px 1fr 1fr 154px 172px; gap: 8px; margin-top: 12px; }
.tiles div { position: relative; background: var(--ak-panel); border: 1px solid var(--ak-line); padding: 8px 10px; }
.tiles div:before { content: ""; position: absolute; left: -1px; top: -1px; width: 26px; height: 3px; background: var(--ak-blue); }
.tiles small { font-size: 17px; font-weight: 700; color: var(--ak-sub); }
.tiles b { display: block; margin-top: 2px; font-family: var(--ak-num); font-weight: 700; font-size: 32px; line-height: 1.1; letter-spacing: .5px; color: #fff; }
.tiles b span { font-size: 20px; color: var(--ak-faint); }
.tiles i { font-style: normal; font-size: 15px; color: var(--ak-sub); }

.ak-sec > h3 small { font-size: 16px; }
.assist { display: grid; grid-template-columns: repeat(auto-fit, minmax(250px, 1fr)); gap: 8px; padding: 12px; }
.as { display: flex; align-items: center; gap: 10px; background: var(--ak-panel-2); border: 1px solid var(--ak-line); padding: 8px; }
.as .pic { width: 78px; flex: none; border-bottom: 4px solid; background: #111; }
.as .pic img, .as .pic .ph { width: 78px; height: 78px; object-fit: cover; }
.as > div:last-child { min-width: 0; }
.as .nm { font-size: 20px; font-weight: 900; color: #fff; }
.as .meta { margin-top: 4px; display: flex; gap: 5px; align-items: center; font-size: 16px; color: var(--ak-sub); }
.as .meta img { width: 22px; height: 22px; }
.as .meta b { font-family: var(--ak-num); font-size: 19px; color: #fff; }
.as .sk { margin-top: 5px; display: flex; gap: 6px; align-items: center; font-size: 16px; color: var(--ak-sub); }
.as .sk span { text-wrap: balance; overflow-wrap: anywhere; }
.as .sk img, .as .sk .ph { flex: none; width: 32px; height: 32px; border: 1px solid var(--ak-line-2); }

.base { display: grid; grid-template-columns: 184px 1fr 176px 1fr 1fr; gap: 1px;
  background: var(--ak-line); border-top: 1px solid var(--ak-line); }
.base > div { background: var(--ak-panel); padding: 8px 10px; display: flex; gap: 7px; align-items: center; }
.base img { width: 26px; height: 26px; opacity: .85; }
.base small { display: block; font-size: 16px; color: var(--ak-sub); }
.base b { display: block; font-family: var(--ak-num); font-size: 20px; line-height: 26px; color: #fff; overflow-wrap: anywhere; }
.base b span { font-family: var(--ak-cjk); font-size: 15px; font-weight: 400; color: var(--ak-sub); }

.stats { display: flex; gap: 8px; padding: 12px 16px 0; }
.stats .ak-tag { font-size: 17px; line-height: 26px; }
"""


def _assist(char: AssistChar, card: ArkCard, catalog: dict[str, OperatorCatalogEntry]) -> str:
    entry = catalog.get(char.charId)
    rarity = _rarity(entry)
    color = ark_theme.rarity_color(rarity) if rarity else "#777"
    elite = rank_icon("elite", char.evolvePhase)
    potential = rank_icon("potential", char.potentialRank) if char.potentialRank else ""
    trained = f"专精 {char.specializeLevel}" if char.specializeLevel else f"技能 {char.mainSkillLvl}"
    module = card.equipmentInfoMap.get(char.equip.id) if char.equip else None
    if module and module.typeIcon != BADGE:
        trained += f" · 模组 {module_type(module.typeIcon)} 等级{char.equip.level}"
    return (
        f'<div class="as"><div class="pic" style="border-bottom-color:{color}">'
        f'{_img(_avatar(char.charId, char.skinId))}</div>'
        f'<div><div class="nm">{escape(entry.name if entry else card.name_of(char.charId))}</div>'
        f'<div class="meta">{_img(elite) if elite else ""}<b>Lv.{char.level}</b>'
        f'{_img(potential) if potential else ""}<span>{rarity}★</span></div>'
        f'<div class="sk">{_img(_skill_icon(char.skillId, char.charId))}<span>{trained}</span></div></div></div>'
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
    from plugins.arknights_wiki import services  # 用到时再取：不依赖插件的加载顺序

    index = services.index() or {}
    rooms, limits = index.get("rooms", {}), index.get("limits", {})
    b = card.building
    icon = lambda n: _res(f"ark_card/building/{n}.png")
    levels = lambda rooms: "·".join(str(r.level) for r in rooms) or "-"
    clues = len(b.meeting.clue.board) if b.meeting else 0
    refreshes = b.hire.refreshCount if b.hire else 0
    capacity = sum(t.stockLimit for t in b.tradings)
    cells = [
        (icon("manufact"), rooms.get("MANUFACTURE", "制造站"),
         f"{len(b.manufactures)}<span> 座 Lv{levels(b.manufactures)}</span>"),
        (icon("trading"), rooms.get("TRADING", "贸易站"), f"{b.trading_stock}/{capacity}<span> 订单</span>"),
        (icon("dorm"), rooms.get("DORMITORY", "宿舍"), f"{len(b.dormitories)}<span> 间 Lv{levels(b.dormitories)}</span>"),
        (icon("meeting"), rooms.get("MEETING", "会客室"), f"{clues}/{limits.get('clues', 7)}<span> 线索</span>"),
        (icon("labor"), "无人机", f"{b.labor.labor_now}/{b.labor.maxValue}"),
        (icon("control"), rooms.get("CONTROL", "控制中枢"), f"Lv{b.control.level}"),
        (icon("power"), rooms.get("POWER", "发电站"), f"{len(b.powers)}<span> 座 Lv{levels(b.powers)}</span>"),
        (icon("hire"), rooms.get("HIRE", "办公室"), f"{refreshes}/{limits.get('refresh', 3)}<span> 次刷新</span>"),
        (icon("training"), rooms.get("TRAINING", "训练室"), escape(_training(card))),
        (icon("tired"), "疲劳干员", f"{len(b.tiredChars)}<span> 位</span>"),
    ]
    return "".join(
        f'<div>{_img(i) if i else ""}<div><small>{escape(a)}</small><b>{v}</b></div></div>' for i, a, v in cells
    )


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
    return "".join(f"<div><small>{escape(a)}</small><b>{b}</b><i>{c}</i></div>" for a, b, c in tiles)


def _stats(card: ArkCard, catalog: dict[str, OperatorCatalogEntry]) -> str:
    caps = training.limits()
    elite = sum(c.evolvePhase >= caps.elite for c in card.chars)
    top = sum(_rarity(catalog.get(c.charId)) == caps.top for c in card.chars)
    mastered = sum(caps.mastered(char) for char in card.chars)
    elite_label = training.ELITE_LABEL.format(numeral(caps.elite))
    mastery_label = MASTERY_LABEL.format(numeral(caps.mastery))
    modules = sum(
        1 for c in card.chars if c.defaultEquipId
        and (info := card.equipmentInfoMap.get(c.defaultEquipId)) and info.typeIcon != BADGE
    )
    return (
        f'<span class="ak-tag b">{caps.top}★ {top}</span><span class="ak-tag">{elite_label} {elite}</span>'
        f'<span class="ak-tag">{mastery_label} {mastered}</span><span class="ak-tag">已装备模组 {modules}</span>'
    )


def render(card: ArkCard, catalog: dict[str, OperatorCatalogEntry], cards: list[OperatorCard], total: int) -> str:
    now = time.time()
    st = card.status
    order = TRAINING_ORDER + (" · " + PAGE.format(1, total) if total > 1 else "")
    joined = time.strftime("%Y-%m-%d", time.localtime(st.registerTs))
    stage = (card.stageInfoMap or {}).get(st.mainStageProgress)
    stage_text = CLEARED if not st.mainStageProgress else ""
    if st.mainStageProgress and stage and stage.code:
        stage_text = STAGE.format(escape(stage.code))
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


@refresh_credentials
async def _fetch_card(user: SkUser, char: Character, model: type[ArkCard]) -> ArkCard:
    return await SklandAPI.ark_card(CRED(cred=user.cred, token=user.cred_token), char.uid, model=model)


async def load_card(
    session: AsyncSession, user: SkUser, character: Character, own: bool, model: type[ArkCard] = ArkCard, *, home: bool = True,
) -> ArkCard:
    await session.close()  # 问森空岛的时候不占着数据库连接；两个对象已经读出来的照样能用
    try:
        return await _fetch_card(user, character, model)
    except Exception as e:
        if text := await refused(e, user, character, own=own):
            await finish(text)
        if not home and isinstance(e, SklandException):
            await finish(request_failed(e), at_sender=True)
        logger.warning(f"Arknights roster request failed: {type(e).__name__}")
        await finish(CARD_FAILED if home else operators.OPERATORS_FAILED)
    finally:
        session.add(user)  # 途中续期的 token 改在它上面
        await keep_tokens(session, "Arknights roster")


async def _prepare_avatars(cards: list[OperatorCard], home_card: ArkCard | None) -> None:
    ids = {c.entry.char_id for c in cards}
    if home_card is not None:
        ids.update(c.charId for c in home_card.assistChars)
        if secretary := home_card.status.secretary:
            ids.add(secretary.charId)
    try:
        await asyncio.wait_for(fill_avatars(ids), timeout=AVATAR_TIMEOUT)
    except Exception as e:
        logger.warning(f"Arknights operator avatars unavailable: {type(e).__name__}")


def _names(some: list[training.Training], catalog: OperatorCatalog) -> list[str]:
    """按钮和例子里怎么写这几位：几位共用的名字带上职业；图鉴还没收录的新干员写了也认不出，不放。"""
    shared = Counter(entry.name for entry in catalog.entries)
    entries = (one.card.entry for one in some)
    return [f"{one.profession} {one.name}" if shared[one.name] > 1 else one.name for one in entries if shared[one.name]]


async def _send_page(
    card: ArkCard, catalog: OperatorCatalog, query: OperatorQuery, request: CardRequest, own: bool,
    inventory: Callable[[], Awaitable[ArkBackpack | None]],
) -> None:
    try:
        found = list_operators(catalog, card, query)
        if query.ownership is OperatorOwnership.UNOWNED:
            request = replace(request, words=request.filters)  # 没有的干员没有养成统计，只列出来
        elif request.training:
            found = [one for one in found if one.character]
        if not found:
            message = NO_OPERATORS.format(len(card.chars), query.summary)
            await finish(message, at_sender=own, reply_to=not own)
        cards, number, total = page_of(found, request.page, operators.OPERATORS_PER_PAGE)
        width, trained, near = WIDTH, [], []
        if request.training:
            number, total, width = 1, 1, training_page.WIDTH
            await _prepare_avatars(found, None)  # 新干员的立绘要晚一天才有，先用头像
            trained = await asyncio.to_thread(training.rank, found)
            costs = trained[0].limits.costs
            bag = await inventory() if own and costs.get("materials") else None
            # 按名字找同名形态时只看练得最高的；按职业或星级筛时仍可并列。
            same_name = bool(query.name) and len({one.card.entry.name for one in trained}) == 1
            if (len(trained) == 1 or same_name) and costs.get("materials"):
                html = await asyncio.to_thread(operator_page.operator_html, card, trained[0], bag)
            else:
                summary = query.summary if request.filters else ""
                html = await asyncio.to_thread(training_page.training_html, card, trained, summary, bag)
                near = [one for one in training.shown(trained, bool(summary)) if one.missing]  # 刚开始练的图上不列，按钮照放
        else:
            await _prepare_avatars(cards, card if request.home else None)
            known = catalog.by_id | {one.entry.char_id: one.entry for one in found}  # 图鉴还没收录的新干员也要有星级
            html = render(card, known, cards, total) if request.home else operators.page_html(
                card.status.name, query.summary, cards, count=len(found), number=number, total=total,
            )
        image = await ef_theme.render_page(html, width, height=1, scale=operators.SCALE, quality=operators.QUALITY)
        await answer(image, at_sender=own, reply_to=not own)
    except Exception as e:
        if isinstance(e, NotSent) and not e.picture:  # 话没送到不算没画成：再说一句也送不到
            raise
        logger.warning(f"Arknights operator page failed: {type(e).__name__}")
        await finish(CARD_FAILED if request.home or request.training else operators.OPERATORS_FAILED, at_sender=own, reply_to=not own)
    await operators.box(catalog).offer(request, number, total, own, _names(near, catalog), _names(trained, catalog))


def by_class(asked: Asked) -> bool:
    """指令后面写的是分支或职业（可以再加星级、页码这些），没有干员的名字。"""
    request, read = operators.BOX.request(asked), []
    for word in request.filters if request else ():
        with contextlib.suppress(ValueError):  # 别的词读不懂、互相矛盾，由 show_card 说
            read.append(read_query(gacha_table_data.operator_catalog, (word,)))
    return any(query.branches or query.professions for query in read) and not any(query.name for query in read)


@command(
    "mrfz开盒", "方舟开盒", "明日方舟开盒", "mrfz卡片", "方舟卡片", "明日方舟卡片", "mrfz查询", "方舟查询", "明日方舟查询",
    rule=glues("-r", "--role", mention=True),
)
async def show_card(asked: Asked, owner: MemberId, session: AsyncSession) -> None:
    request = operators.BOX.request(asked)
    if request is None:
        await finish(CODE_EXPIRED, at_sender=True)
    if request.person is None and typed_mention(asked):
        await finish(MENTION_NOT_SEEN, at_sender=True)
    try:
        catalog = gacha_table_data.operator_catalog
        if not catalog.entries:
            catalog = gacha_table_data.load_operator_catalog()
        query = read_query(catalog, request.filters, request.training)
    except (RequestException, ValueError) as e:
        await finish(str(e), at_sender=True)

    target = await member_id(request.person) if request.person else owner
    own = target == owner
    selected = await check_user_character(target, owner, session, app_code="arknights", role_index=request.role)
    if selected is None:  # 原因已经发出
        return
    user, role = selected
    fetch = partial(SklandAPI.ark_bag, uid=role.uid)  # 取卡提交以后不能再读角色对象。
    card = await load_card(session, user, role, own, home=request.home)
    await _send_page(card, catalog, query, request, own, partial(read_bag, session, user, "Arknights", fetch))
