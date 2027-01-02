"""我的2026：一个账号这一年的样子，一张图（/zmd2026、/mrfz2026 [@群友] [角色序号]）。

谁哪天来的、时装哪天到手的，名片上一直记着，抽到重复的也不变。

    story.py      要画的几件事，两款游戏写成同一个样子
    endfield.py   终末地的名片 → 这几件事
    arknights.py  明日方舟的名片 → 这几件事
    pulls.py      存下的抽卡记录 → 抽卡那一块
    page.py       画
"""

from __future__ import annotations

import asyncio
import contextlib
import time

from plugins import ef_theme, members_file
from plugins.ark_tables import gacha_table_data
from plugins.arknights_garrison import HISTORY, official_games
from plugins.arknights_roster import load_card as load_ark_card
from plugins.arknights_roster.tiles import AVATAR_TIMEOUT, fill_avatars
from plugins.command_words import MENTION_NOT_SEEN, ROLE_OPTION, glues, typed_mention
from plugins.endfield_guide import echo_store
from plugins.endfield_roster import load_card as load_ef_card
from plugins.endfield_roster import missing
from plugins.endfield_roster.query import OperatorQuery
from plugins.members import MemberId, member_id
from plugins.open_box import ROLE_SUFFIX
from plugins.skland.errors import RequestException
from plugins.skland.model import Character, CharacterDefault, SkUser
from plugins.skland.replies import SHORT_NAMES, check_user_character
from plugins.skland.schemas import ark_year, ef_year
from plugins.skland.services.gacha import read_pulls
from plugins.skland_roles import default_roles
from priestess import Asked, AsyncSession, answer, command, finish, logger, send_buttons
from priestess.qq.outbox import NotSent

from . import arknights, endfield
from .page import QUALITY, WIDTH, page_html
from .story import END, FAR, START, YEAR, Story, this_year

FAILED = "这张图没有画成，请稍后再试"
NOBODY_NEW = f"这个{{}}角色 {YEAR} 年没有来过新干员，画不出这张图"
NOT_UNDERSTOOD = "直接发 /{} 就行，也可以 @ 一位群友看他的"
OF_OTHERS = f"看群友的，发 /zmd{YEAR} 或者 /mrfz{YEAR} 再 @ 他"
TITLE = f"**我的{YEAR}** 看哪一款？"
WHICH = f"看哪一款的{YEAR}？"
NEARLY_ALL = 0.97  # 对局记到了这么多，时长才说得准
CHOICES = (("明日方舟：终末地", f"/zmd{YEAR}"), ("明日方舟", f"/mrfz{YEAR}"))


async def _endfield(session: AsyncSession, user: SkUser, role: Character, owner: int, own: bool) -> Story | None:
    character_id = role.id
    pulls = await read_pulls(character_id, session)
    card = await load_ef_card(session, user, role, own, ef_year.YearCard)
    kept = await asyncio.to_thread(members_file.one, echo_store.data_file, owner) or {}
    clears = kept.get("records") or {} if kept.get("character_id") == character_id else {}
    count = None
    if missing.ready():  # 群友持有的名单要读一个大文件，不占着事件循环
        count = len(await asyncio.to_thread(missing.list_missing, {one.charData.name for one in card.chars}, OperatorQuery()))
    return endfield.story_of(card, pulls, clears, count)


def _garrison(owner: int, name: str, uid: str) -> tuple[int, int]:
    """卫戍协议这一年打了几局、一共几秒。森空岛只给最近一百局，记下来的常常不全：局数照官方的，差得多时不说时长。"""
    games, seconds, later = HISTORY.played(uid, START, END, FAR)
    official = official_games(owner, name) - later  # 官方的一直往下加，过了年的减掉
    return max(games, official), seconds if games >= official * NEARLY_ALL else 0


async def _arknights(session: AsyncSession, user: SkUser, role: Character, owner: int, own: bool) -> Story | None:
    uid = role.uid
    pulls = await read_pulls(role.id, session)
    card = await load_ark_card(session, user, role, own, ark_year.YearCard)
    with contextlib.suppress(Exception):  # 缺的头像不画，照常出图
        await asyncio.wait_for(fill_avatars({one.charId for one in card.chars if this_year(one.gainTime)}), AVATAR_TIMEOUT)
    catalog = gacha_table_data.operator_catalog
    if not catalog.entries:
        catalog = gacha_table_data.load_operator_catalog()
    return arknights.story_of(card, catalog, pulls, _garrison(owner, card.status.name, uid))


async def _show(
    owner: int, session: AsyncSession, game: str, person: str | None, role: int | None,
    selected: tuple[SkUser, Character] | None = None,
) -> None:
    target = await member_id(person) if person else owner
    own = target == owner
    if selected is None:
        selected = await check_user_character(target, owner, session, app_code=game, role_index=role)
    if selected is None:  # 原因已经发出
        return
    asked = time.monotonic()
    try:
        story = await (_endfield(session, *selected, target, own) if game == "endfield" else _arknights(session, *selected, target, own))
        if story is None:
            logger.info(f"My year: {game}, nobody new")
            await finish(NOBODY_NEW.format(SHORT_NAMES[game]), at_sender=own, reply_to=not own)
        read = time.monotonic()
        image = await ef_theme.render_page(page_html(story, game), WIDTH, height=1, quality=QUALITY)
        logger.info(f"My year: {game}, read {read - asked:.1f} s, drawn {time.monotonic() - read:.1f} s, {len(image) // 1024} KB")
        await answer(image, at_sender=own, reply_to=not own)
    except RequestException as e:  # 干员资料还没准备好
        await finish(str(e), at_sender=True)
    except Exception as e:
        if isinstance(e, NotSent) and not e.picture:  # 话没送到不算没画成：再说一句也送不到
            raise
        logger.warning(f"My year: {game} failed ({type(e).__name__})")
        await finish(FAILED, at_sender=own, reply_to=not own)


def _role(asked: Asked) -> int | None:
    """写在后面的角色序号，没写是 None；写了别的抛 ValueError。"""
    if (role := ROLE_OPTION.fullmatch(asked.text)) is None:
        raise ValueError(asked.text)
    return int(role[1]) if role[1] else None


async def _asked(asked: Asked, owner: int, session: AsyncSession, game: str) -> None:
    try:
        role = _role(asked)
    except ValueError:
        await finish(MENTION_NOT_SEEN if typed_mention(asked) else NOT_UNDERSTOOD.format(asked.typed), at_sender=True)
    await _show(owner, session, game, asked.mentions[0].id if asked.mentions else None, role)


@command("zmd2026", "ef2026", "终末地2026", rule=glues("-r", "--role", mention=True))
async def endfield_year(asked: Asked, owner: MemberId, session: AsyncSession) -> None:
    await _asked(asked, owner, session, "endfield")


@command("mrfz2026", "方舟2026", "明日方舟2026", rule=glues("-r", "--role", mention=True))
async def arknights_year(asked: Asked, owner: MemberId, session: AsyncSession) -> None:
    await _asked(asked, owner, session, "arknights")


@command("我的2026", "年度总结", "年终总结", rule=glues("-r", "--role", mention=True))
async def my_year(asked: Asked, owner: MemberId, session: AsyncSession) -> None:
    """只绑了一款游戏的直接画，两款都有的先问看哪一款。"""
    if asked.mentions or typed_mention(asked):
        await finish(OF_OTHERS, at_sender=True)
    role = None
    with contextlib.suppress(ValueError):  # 写了别的也照常问看哪一款
        role = _role(asked)
    bound = (await session.execute(default_roles(*SHORT_NAMES).where(CharacterDefault.owner_id == owner))).all()
    if len(bound) == 1:
        _, user, character = bound[0]
        await _show(owner, session, character.app_code, None, role, (user, character) if role is None else None)
        return
    choices = [(game, said + (ROLE_SUFFIX.format(role) if role else "")) for game, said in CHOICES]
    await send_buttons(TITLE, [choices], fallback="\n".join((WHICH, *(f"{game}：{said}" for game, said in choices))))
