"""终末地和明日方舟的抽卡欧非榜，覆盖所有通过本机器人绑定了森空岛的人。

/zmd欧非榜 列出终末地限定角色池和武器池各自最欧的十人和最非的十人；/角色欧非榜 和 /武器欧非榜
各列出其中一个榜（榜很长时只列两端）。/mrfz欧非榜 列出明日方舟限定寻访最欧和最非的十人，
/mrfz限定欧非榜 是它的完整榜单。只发 /欧非榜 时先问看哪一款（用按钮问；按钮发不出时写出两个指令）。

榜不分群（小群单独一个榜意义不大）。凡是绑定了、没有选择退出、UP 不少于 MIN_UP 个的人都会上榜，
在任何群和私聊里都一样；每款游戏用成员的默认角色。在显示榜单的这个群里的成员，用他在本群的名字显示，
并标注“本群”；其他人用游戏角色名显示，这样 QQ 名字不会从一个群流到另一个群。

退出按游戏分开：/zmd欧非榜 退出 只退终末地的榜，/mrfz欧非榜 退出 只退明日方舟的，/欧非榜 退出 两款都退
（加入同理）。每款游戏一份名单，怎么写一个人见 plugins/members。

每款游戏的统计规则见 endfield.py 和 arknights.py，排名和在指令之间保存的数字见 ranking.py，图见 pictures.py。
"""

from __future__ import annotations

import asyncio
import json

from sqlalchemy import select

from plugins import ef_theme
from plugins.members import marked, member_id, members_by_openid, names_here, off_list, on_list, owner_id_of
from plugins.shared import write_json
from plugins.skland.model import Character, CharacterDefault
from priestess import Asked, command, finish, logger, send_buttons
from priestess.app import in_background, on_start, scheduler
from priestess.database import get_session
from priestess.paths import data_dir

from . import arknights, endfield
from .pictures import render_board, render_overview
from .ranking import Board, Game, NotReady, entries_of

COLD_START_DELAY = 90  # 启动后多少秒做第一次计算（此时还没有保存的数字）
CHOICE = "你要看哪个游戏的榜？"
LEAVE, COME_BACK = "退出", "加入"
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
    stat=endfield.Stat,
    entry=endfield.Entry,
    count=endfield.stat_of,
    pools_key=endfield.pools_key,
    snapshot=data_dir("skland_gacha_rank") / "snapshot.json",
    version=endfield.SNAPSHOT_VERSION,
    optout=data_dir("skland_gacha_rank") / "optout.json",
    look=endfield.LOOK,
    basis=endfield.BASIS,
    log="Endfield gacha leaderboard",
    role_name=str.strip,
)
ARKNIGHTS = Game(
    app_code="arknights",
    name="明日方舟",
    code="Arknights",
    command="/mrfz欧非榜",
    boards=(arknights.LIMITED,),
    stat=arknights.Stat,
    entry=arknights.Entry,
    count=arknights.stat_of,
    pools_key=arknights.pools_key,
    snapshot=data_dir("skland_gacha_rank") / "arknights_snapshot.json",
    version=arknights.SNAPSHOT_VERSION,
    optout=data_dir("skland_gacha_rank") / "arknights_optout.json",
    look=arknights.LOOK,
    basis=arknights.BASIS,
    log="Arknights gacha leaderboard",
    role_name=arknights.role_name,
)
GAMES = (ENDFIELD, ARKNIGHTS)


def _load_optout(game: Game = ENDFIELD) -> set[str]:
    """退出了这款游戏欧非榜的号码和人；不指明游戏时是终末地的（skland_bind_sign 绑定后的报告这样问）。"""
    # 文件不存在说明没人选择退出；文件读不了时，绝不能悄悄把人重新列上榜。
    if not game.optout.exists():
        return set()
    return {str(one) for one in json.loads(game.optout.read_text("utf-8"))}


def _save_optout(game: Game, marks: set[str]) -> None:
    write_json(game.optout, sorted(marks))


@scheduler.scheduled_job("cron", hour=1, minute=15, timezone="Asia/Shanghai", id="skland_gacha_rank_recount", misfire_grace_time=3600)
async def _recount() -> None:
    """每晚把所有人重算一次：什么算 UP 取决于卡池表，而卡池表随游戏更新变化。"""
    for game in GAMES:
        try:
            async with game.lock:
                await game.refresh(everyone=True)
        except NotReady:  # 那就等有人查询时再算
            pass
        except Exception as e:  # 一款游戏出错不耽误另一款
            logger.warning(f"{game.log}: the nightly recount failed: {type(e).__name__}: {e}")


async def _first_count(game: Game) -> None:
    await asyncio.sleep(COLD_START_DELAY)
    try:
        await game.stats()
    except NotReady:
        logger.info(f"{game.log}: the pool tables are not loaded yet; the first count waits for a command")
    except Exception as e:
        logger.warning(f"{game.log}: the first count failed, the next command tries again: {type(e).__name__}: {e}")


@on_start
async def _count_where_nothing_is_kept() -> None:
    for game in GAMES:
        if not game.kept:  # 这个版本第一次启动：在有人查询之前先把耗时的计算做完
            in_background(_first_count(game), f"{game.log}: the first count")


# ---------------------------------------------------------------- 谁上榜，用什么名字


async def _collect(game: Game, asked: Asked) -> tuple[list, int | None]:
    """这款游戏要排名的人，和发指令的是哪个成员。"""
    async with get_session() as session:
        asker = await owner_id_of(session, asked.sender.id)
    stats = await game.stats(asker)
    if not stats:
        return [], asker
    async with get_session() as session:
        members = await members_by_openid(session)
        roles = await session.execute(
            select(CharacterDefault.owner_id, Character.nickname)
            .join(Character, Character.id == CharacterDefault.character_id)
            .where(CharacterDefault.app_code == game.app_code)
        )
        roles = {owner: game.role_name(name or "") for owner, name in roles}
    left = {marked(one) for one in _load_optout(game)}
    return entries_of(stats, {*members.values()}, names_here(asked, members), roles, left, game.entry), asker


# ---------------------------------------------------------------- 指令


async def _show(game: Game, asked: Asked, board: Board | None = None) -> None:
    """总览；写了 board 就是那一个榜的全部。"""
    image = None
    try:
        entries, asker = await _collect(game, asked)
        html = render_board(game, board, entries, asker) if board else render_overview(game, entries, asker)
        if html is not None:
            look = game.look
            image = await ef_theme.render_page(html, look.width, height=600, scale=look.scale, quality=look.quality)
    except NotReady:
        await finish(NOT_LOADED)
    except Exception as e:  # 至少告诉他没成功，不能一声不响
        logger.warning(f"{game.log} failed: {type(e).__name__}")
        await finish(NOT_DRAWN)
    await finish(image or (board or game.boards[0]).empty)


async def _opt(asked: Asked, *games: Game) -> None:
    """后面写着 退出 / 加入 时，退出或重新加入这几款游戏的欧非榜。"""
    if asked.text not in (LEAVE, COME_BACK):
        return
    owner, change = await member_id(asked.sender.id), on_list if asked.text == LEAVE else off_list
    for game in games:
        _save_optout(game, change(_load_optout(game), owner))
    which = "和".join(game.name for game in games) + ("的" if len(games) > 1 else "")
    await finish((LEFT if asked.text == LEAVE else BACK).format(which))


def games_in_words() -> str:
    """按钮发不出时的问法。"""
    return CHOICE + "\n" + "\n".join(f"{game.name}：{game.command}" for game in GAMES)


@command("欧非榜")
async def ask_game(asked: Asked) -> None:
    await _opt(asked, *GAMES)
    await send_buttons(CHOICE, [[(game.name, game.command) for game in GAMES]], fallback=games_in_words())


@command("zmd欧非榜", "ef欧非榜", "终末地欧非榜")
async def ef_overview(asked: Asked) -> None:
    await _opt(asked, ENDFIELD)
    await _show(ENDFIELD, asked)


@command("mrfz欧非榜", "方舟欧非榜", "明日方舟欧非榜")
async def ark_overview(asked: Asked) -> None:
    await _opt(asked, ARKNIGHTS)
    await _show(ARKNIGHTS, asked)


@command("zmd角色欧非榜", "ef角色欧非榜", "终末地角色欧非榜", "角色欧非榜")
async def characters(asked: Asked) -> None:
    await _show(ENDFIELD, asked, endfield.CHARACTERS)


@command("zmd武器欧非榜", "ef武器欧非榜", "终末地武器欧非榜", "武器欧非榜")
async def weapons(asked: Asked) -> None:
    await _show(ENDFIELD, asked, endfield.WEAPONS)


@command("mrfz限定欧非榜", "方舟限定欧非榜", "明日方舟限定欧非榜")
async def limited(asked: Asked) -> None:
    await _show(ARKNIGHTS, asked, arknights.LIMITED)
