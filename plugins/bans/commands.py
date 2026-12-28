"""/封禁：列出找到的人和他们绑着什么，等所有者确认，然后封。"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Collection

from sqlalchemy import func, select

from plugins.members.model import OPENID, Bind
from plugins.shared import block_skland, blocked_skland
from plugins.skland.model import Character, GachaRecord, SkUser
from priestess import Asked, ask, blocked, bot, command, finish
from priestess.database import get_session

from .erasing import erase_blocked, forget_backups

BAN_USAGE = "用法：/封禁 @成员，或 /封禁 群名片（要和群名片一字不差）"
TOO_MANY = "找到 {} 个号，太多了：请直接 @ 他"
BAN_LIMIT = 10  # 一次最多列出这么多个人
BAN_SECONDS = 120  # 等确认等多久；过了就当没发过
BAN_EFFECT = "封禁后他们发什么我都不再理会，他们的森空岛账号谁也不能再绑定；绑定、角色、抽卡记录和榜单上的记录全部删除，不留备份。"
FOUND = "找到 {} 个号：\n{}\n回复“确认”全部封禁；只封其中几个就回复序号（比如 1 2）；回复别的就不封。在群里回复要先 @我。\n" + BAN_EFFECT
NOT_AN_ANSWER = "我在等你回“确认”或者序号，这句没有当指令办，谁也没封。要办的话再发一次"


def ban_targets(asked: Asked) -> set[str]:
    """@ 到的，和昵称或群名片正好是后面这几个字的。"""
    return {person.id for person in asked.mentions} | bot.people.named(asked.text)


def ban_choice(reply: str, count: int) -> list[int]:
    """所有者的回复 -> 要封的序号（从 0 起）；既不是“确认”也不是序号时一个也不封。"""
    reply = reply.strip()
    if reply == "确认":
        return list(range(count))
    words = reply.replace("，", " ").replace(",", " ").replace("、", " ").split()
    if all(word.isdigit() and 1 <= int(word) <= count for word in words):
        return sorted({int(word) - 1 for word in words})
    return []


async def _ban_lines(people: list[str]) -> list[str]:
    """每个人一行：名字和他绑着什么。"""
    async with get_session() as session:
        binds = select(Bind.platform_id, Bind.bind_id).where(Bind.platform == OPENID, Bind.platform_id.in_(people))
        owner_of = dict((await session.execute(binds)).tuples().all())
        owners = set(owner_of.values())
        accounts = Counter((await session.scalars(select(SkUser.owner_id).where(SkUser.owner_id.in_(owners)))).all())
        roles = Counter((await session.scalars(select(SkUser.owner_id).join(Character, Character.account_id == SkUser.id).where(SkUser.owner_id.in_(owners)))).all())
        records = dict((await session.execute(
            select(SkUser.owner_id, func.count(GachaRecord.id)).join(Character, Character.account_id == SkUser.id)
            .join(GachaRecord, GachaRecord.character_id == Character.id).where(SkUser.owner_id.in_(owners)).group_by(SkUser.owner_id))).all())
    lines = []
    for index, person in enumerate(people, 1):
        who = "、".join(sorted(bot.people.names_of(person))) or "（不知道名字）"
        owner = owner_of.get(person)
        has = f"绑着 {accounts[owner]} 个森空岛账号、{roles[owner]} 个角色、{records.get(owner, 0)} 条抽卡记录" if accounts[owner] else "没有绑定"
        lines.append(f"{index}. {who}：{has}")
    return lines


async def _accounts_of(people: list[str]) -> dict[str, set[str]]:
    """每个人现在绑着哪些森空岛账号。"""
    bound = select(Bind.platform_id, SkUser.skland_user_id).join(SkUser, SkUser.owner_id == Bind.bind_id)
    accounts = defaultdict(set)
    async with get_session() as session:
        found = await session.execute(bound.where(Bind.platform == OPENID, Bind.platform_id.in_(people)))
        for person, account in found.tuples():
            accounts[person].add(account)
    return accounts


async def ban_people(people: list[str], seen: Collection[str] = ()) -> Counter:
    """封禁这些人：我不再理会他们，他们绑着的、最近被体检解绑的森空岛账号进封禁名单，然后马上清除（erase_blocked）。

    seen：问所有者的时候他们绑着的，后来自己解绑了、换个号又绑上的也封。"""
    async with get_session() as session:
        owners = set(await session.scalars(select(Bind.bind_id).where(Bind.platform == OPENID, Bind.platform_id.in_(people))))
        accounts = select(SkUser.id, SkUser.skland_user_id).where(SkUser.owner_id.in_(owners))
        bound = dict((await session.execute(accounts)).tuples().all())
    blocked_skland()  # 读坏了在这里就抛出：两份名单要么都写，要么都不写
    blocked.block(people)
    skland = {account for account in (*bound.values(), *seen) if account}
    block_skland(skland)  # 紧接着写，中间不等别的；翻备份要好一会儿，那时出了岔子，绑着的也已经封上了
    skland |= await forget_backups(owners, set(bound))
    block_skland(skland)
    done = await erase_blocked()
    done["people"], done["skland"] = len(people), len(skland)
    return done


def ban_report(done: Counter) -> str:
    text = (f"已封禁 {done['people']} 个号，他们发什么我都不再理会；{done['skland']} 个森空岛账号以后谁也不能再绑定。"
            f"删掉了 {done['accounts']} 个森空岛账号、{done['roles']} 个角色、{done['records']} 条抽卡记录，榜单上的记录 {done['boards']} 份")
    if done["busy"]:
        text += f"；还有 {done['busy']} 个账号正被别的操作占着，夜里再删"
    return text + "。"


@command("封禁", owners_only=True)
async def ban(asked: Asked) -> None:
    if not asked.mentions and not asked.text:
        await finish(BAN_USAGE)
    found = sorted(ban_targets(asked) - bot.owners - blocked.everybody())
    if not found:
        await finish("没找到要封的号（超级用户、机器人自己和已经封禁的号不算）")
    if len(found) > BAN_LIMIT:
        await finish(TOO_MANY.format(len(found)))
    bound = await _accounts_of(found)  # 先记下：他在群里看得到这一问，等确认的时候自己解绑，就查不到他的账号了
    question = FOUND.format(len(found), "\n".join(await _ban_lines(found)))
    reply = await ask(question, lambda said: True, seconds=BAN_SECONDS, late="")
    if reply is None:
        return
    if reply.startswith("/"):
        await finish(NOT_AN_ANSWER)
    chosen = [found[index] for index in ban_choice(reply, len(found))]
    seen = {account for person in chosen for account in bound[person]}
    await finish(ban_report(await ban_people(chosen, seen)) if chosen else "好的，没有封禁")
