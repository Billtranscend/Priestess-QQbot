"""终末地和明日方舟的抽卡欧非榜，覆盖所有通过本机器人绑定了森空岛的人。

/zmd欧非榜 列出终末地限定角色池和武器池各自最欧的十人和最非的十人，/mrfz欧非榜 列出明日方舟限定寻访的。
只发 /欧非榜 时先问看哪一款（用按钮问；按钮发不出时写出两个指令）。指令后面写 近期，只看最近开的 UP 池
（每款游戏的 recent_pools）；总榜和近期榜的图下面各有一个按钮，换到另一个。

榜不分群（小群单独一个榜意义不大）。凡是绑定了、没有选择退出、UP 不少于 MIN_UP 个的人都会上榜，
在任何群和私聊里都一样；每款游戏用成员的默认角色。在显示榜单的这个群里的成员，用他在本群的名字显示，
并标注“本群”；其他人用游戏角色名显示，这样 QQ 名字不会从一个群流到另一个群。

退出按游戏分开：/zmd欧非榜 退出 只退终末地的榜，/mrfz欧非榜 退出 只退明日方舟的，/欧非榜 退出 两款都退
（加入同理）。每款游戏一份名单（plugins/members/lists.py）。

每款游戏的统计规则见 endfield.py 和 arknights.py，排名和在指令之间保存的数字见 ranking.py，图见 pictures.py。
"""

from __future__ import annotations

import asyncio
from datetime import datetime
from zoneinfo import ZoneInfo

from sqlalchemy import select

from plugins import ef_theme
from plugins.members import lists, member_id, members_by_openid, names_here, owner_id_of, roster
from plugins.skland.model import Character, CharacterDefault
from priestess import Asked, answer, command, finish, logger, send_buttons
from priestess.app import in_background, on_start, scheduler
from priestess.database import get_session
from priestess.paths import data_dir

from . import arknights, endfield
from .pictures import render_overview
from .ranking import Game, NotReady, entries_of

COLD_START_DELAY = 90  # 启动后留给卡池表加载的秒数
CHOICE = "你要看哪个游戏的榜？"
LEAVE, COME_BACK = "退出", "加入"
RECENT = "近期"
RECENT_BOARD, WHOLE_BOARD = "近期欧非榜", "总榜"
RECENT_EMPTY = "最近的卡池刚开，还没有可统计的抽卡记录，明天再来看"
LEFT = "已退出{}欧非榜，不会再出现在榜单上"
BACK = "已重新加入{}欧非榜"
NOT_LOADED = "卡池数据还在加载，请过一会儿再试"
NOT_DRAWN = "欧非榜生成失败，请稍后再试"

ENDFIELD = Game(
    app_code="endfield",
    name="终末地",
    code="Endfield",
    command="/zmd欧非榜",
    boards=(endfield.CHARACTERS, endfield.WEAPONS),
    recent_boards=(endfield.RECENT_CHARACTERS, endfield.RECENT_WEAPONS),
    stat=endfield.Stat,
    entry=endfield.Entry,
    count=endfield.stat_of,
    pools_key=endfield.pools_key,
    recent_pools=endfield.recent_pools,
    snapshot=data_dir("skland_gacha_rank") / "snapshot.json",
    version=endfield.SNAPSHOT_VERSION,
    optout=data_dir("skland_gacha_rank") / "optout.json",
    look=endfield.LOOK,
    basis=endfield.BASIS,
    recent_basis=endfield.RECENT_BASIS,
    scope=endfield.SCOPE,
    empty="还没有可统计的终末地限定池抽卡记录",
    log="Endfield gacha leaderboard",
    role_name=str.strip,
)
ARKNIGHTS = Game(
    app_code="arknights",
    name="明日方舟",
    code="Arknights",
    command="/mrfz欧非榜",
    boards=(arknights.LIMITED,),
    recent_boards=(arknights.RECENT_LIMITED,),
    stat=arknights.Stat,
    entry=arknights.Entry,
    count=arknights.stat_of,
    pools_key=arknights.pools_key,
    recent_pools=arknights.recent_pools,
    snapshot=data_dir("skland_gacha_rank") / "arknights_snapshot.json",
    version=arknights.SNAPSHOT_VERSION,
    optout=data_dir("skland_gacha_rank") / "arknights_optout.json",
    look=arknights.LOOK,
    basis=arknights.BASIS,
    recent_basis=arknights.RECENT_BASIS,
    scope=arknights.SCOPE,
    empty="还没有可统计的明日方舟限定寻访抽卡记录",
    log="Arknights gacha leaderboard",
    role_name=arknights.role_name,
)
GAMES = (ENDFIELD, ARKNIGHTS)


@scheduler.scheduled_job("cron", hour=0, minute=30, timezone="Asia/Shanghai", id="skland_gacha_rank_recount", misfire_grace_time=3600)
@scheduler.scheduled_job("interval", minutes=10, id="skland_gacha_rank_pools", kwargs={"pools_only": True})
async def _recount(*, pools_only: bool = False) -> None:
    """每晚核对新记录，白天也检查卡池，周一全算以覆盖只删没加的记录。"""
    everyone = not pools_only and datetime.now(ZoneInfo("Asia/Shanghai")).weekday() == 0
    for game in GAMES:
        try:
            async with game.lock:
                await game.refresh(everyone=everyone, pools_only=pools_only)
        except NotReady:
            pass
        except Exception as e:  # 一款游戏出错不耽误另一款
            logger.warning(f"{game.log}: scheduled recount failed: {type(e).__name__}")


async def _first_count(game: Game) -> None:
    await asyncio.sleep(COLD_START_DELAY)
    try:
        async with game.lock:
            await game.refresh(pools_only=bool(game.kept))
    except NotReady:
        logger.info(f"{game.log}: pool tables are not loaded yet")
    except Exception as e:
        logger.warning(f"{game.log}: first count failed: {type(e).__name__}")


@on_start
async def _count_at_start() -> None:
    for game in GAMES:
        # 即使有快照，停机期间也可能开了新池。
        in_background(_first_count(game), f"{game.log}: the first count")


# ---------------------------------------------------------------- 谁上榜，用什么名字


async def _collect(game: Game, asked: Asked) -> tuple[list, int | None]:
    """这款游戏要排名的人，和发指令的是哪个成员。"""
    async with get_session() as session:
        asker = await owner_id_of(session, asked.sender.id)
    stats = await game.stats(asker)
    if not stats:
        return [], asker
    people = roster(asked)
    async with get_session() as session:
        members = await members_by_openid(session, {one.id for one in people}) if people else {}
        roles = await session.execute(
            select(CharacterDefault.owner_id, Character.nickname)
            .join(Character, Character.id == CharacterDefault.character_id)
            .where(CharacterDefault.app_code == game.app_code)
        )
        roles = {owner: game.role_name(name or "") for owner, name in roles}
    here = names_here(people, members)
    return entries_of(stats, here, roles, lists.read(game.optout), game.entry), asker


# ---------------------------------------------------------------- 指令


async def _show(game: Game, asked: Asked) -> None:
    image, recent = None, asked.text == RECENT
    try:
        entries, asker = await _collect(game, asked)
        html = render_overview(game, entries, asker, recent)
        if html is not None:
            look = game.look
            image = await ef_theme.render_page(html, look.width, height=600, scale=look.scale, quality=look.quality)
    except NotReady:
        await finish(NOT_LOADED)
    except Exception as e:  # 至少告诉他没成功，不能一声不响
        logger.warning(f"{game.log} failed: {type(e).__name__}")
        await finish(NOT_DRAWN)
    if image is None:
        await finish(RECENT_EMPTY if recent else game.empty)
    await answer(image)
    other = (WHOLE_BOARD, game.command) if recent else (RECENT_BOARD, f"{game.command} {RECENT}")
    # 无文字兜底：图后附带的另一个榜，按钮发不出就算了
    await send_buttons(f"**{game.name}欧非榜**", [[other]])


async def _opt(asked: Asked, *games: Game) -> None:
    """后面写着 退出 / 加入 时，退出或重新加入这几款游戏的欧非榜。"""
    if asked.text not in (LEAVE, COME_BACK):
        return
    owner = await member_id(asked.sender.id)
    for game in games:
        lists.change(game.optout, owner, asked.text == LEAVE)
    which = "和".join(game.name for game in games) + ("的" if len(games) > 1 else "")
    await finish((LEFT if asked.text == LEAVE else BACK).format(which))


def _commands(recent: bool) -> list[tuple[str, str]]:
    """每款游戏的名字，和看它的榜的指令。"""
    return [(game.name, f"{game.command} {RECENT}" if recent else game.command) for game in GAMES]


def games_in_words(recent: bool = False) -> str:
    """按钮发不出时的问法。"""
    return "\n".join([CHOICE, *(f"{name}：{line}" for name, line in _commands(recent))])


@command("欧非榜")
async def ask_game(asked: Asked) -> None:
    await _opt(asked, *GAMES)
    recent = asked.text == RECENT
    await send_buttons(CHOICE, [_commands(recent)], fallback=games_in_words(recent))


@command("zmd欧非榜", "ef欧非榜", "终末地欧非榜")
async def ef_overview(asked: Asked) -> None:
    await _opt(asked, ENDFIELD)
    await _show(ENDFIELD, asked)


@command("mrfz欧非榜", "方舟欧非榜", "明日方舟欧非榜")
async def ark_overview(asked: Asked) -> None:
    await _opt(asked, ARKNIGHTS)
    await _show(ARKNIGHTS, asked)
