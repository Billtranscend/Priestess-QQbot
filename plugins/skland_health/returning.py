"""体检清掉的角色在 BACKUP_DAYS 天内又绑回来：把删除前的备份里它的抽卡记录补给它。

两款游戏的抽卡同步和更新指令在向官方要记录之前先问这里一次（plugins/skland_auto_gacha 的 fillers），所以重新扫码、加账号、
更新角色、每天的体检新存进来的角色都会走到，补回来的条数也算进绑定后的那条报告。官方接口只给最近几个月的，更早的只有备份里有。

一份备份只用一次：补回来以后本人又自己解绑、把记录删掉了的，不能再冒出来。
"""

from __future__ import annotations

import asyncio
import json
from functools import partial
from itertools import islice
from pathlib import Path

from loguru import logger
from sqlalchemy import select

from plugins.shared import begin_write, insert_new, retry_deadlock, write_json
from plugins.skland.model import Character, GachaRecord
from priestess.database import get_session

from . import backup, removing, strikes

Key = tuple[str, str, str]  # 游戏、服务器、游戏内的角色 id：换了账号、换了数据库 id，也认得出是同一个角色

USED_FILE = Path(__file__).resolve().parents[2] / "data" / "skland_health" / "given_back.json"  # 备份文件名 -> 已经补过的角色
_lock = asyncio.Lock()  # 几个同步同时补时，“补过了”的名单一个一个地写
_index: tuple = ((), {}, {})  # 读的时候有哪些文件，和 _read 从里面读出的两样


async def give_back(character_id: int, role: Key) -> int:
    """补给这个角色，返回补了几条；备份里没有它、已经补过时是 0。补不成只记一条日志，同步照常往下走，下次再补。"""
    try:
        found = (await asyncio.to_thread(_read))[0].get(role)
        if found is None:
            return 0
        path, number = found
        async with _lock:
            if strikes.digest(*role) in (await asyncio.to_thread(_used)).get(path.name, ()):
                return 0
            rows = await asyncio.to_thread(_pulls, path, number, role)
            added = await retry_deadlock(partial(_save, character_id, rows))
            if added is None:
                return 0
            await asyncio.to_thread(_mark, path, role)
    except Exception as e:
        logger.warning(f"Skland health check: the pulls of a removed role were not given back ({removing.why(e)})")
        return 0
    logger.info(f"Skland health check: a removed role came back, {added} pulls given back")
    return added


def may_return(game: str) -> set[str]:
    """备份里还有的这款游戏的角色（游戏内的角色 id）：随时会绑回来，别处给它们留着的先不清。"""
    return {role for app_code, _, role in _read()[0] if app_code == game}


def login_ended(owner_id: int | None) -> bool:
    """这个成员的登录过期、被体检解绑了，抽卡记录还等着补给他：绑回来过、已经补了的不算。"""
    try:
        used = _used()
        return any(roles.isdisjoint(used.get(name, ())) for name, roles in _read()[1].get(owner_id, ()))
    except Exception as e:  # 备份读不了：照没绑过的说
        logger.warning(f"Skland health check: the removal backups could not be read ({type(e).__name__})")
        return False


def _key(role: dict) -> Key:
    return role["app_code"], role["channel_master_id"], role["role_id"]


def _read() -> tuple[dict[Key, tuple[Path, int]], dict[int, list[tuple[str, set[str]]]]]:
    """备份里的每个角色最近一次被删，在哪个文件的第几条里；登录过期被解绑的每个成员，在哪些文件里、各有哪些角色（摘要）。
    文件没有变时用上次读好的。"""
    global _index
    files = sorted(removing.BACKUP_DIR.glob("*.jsonl"))
    stamp = tuple((path.name, path.stat().st_size) for path in files)
    if stamp != _index[0]:
        where: dict[Key, tuple[Path, int]] = {}
        expired: dict[int, list[tuple[str, set[str]]]] = {}
        for path in files:  # 文件名是 UTC 时间，后面的盖掉前面的
            for number, removed in enumerate(backup.records(path)):
                roles = [_key(role) for role in (removed or {}).get("skland_characters", ())]
                where.update({role: (path, number) for role in roles})
                if removed and removed.get("why", {}).get("stat") == "invalid_accounts":
                    for user in removed["skland_user"]:
                        expired.setdefault(user["owner_id"], []).append((path.name, {strikes.digest(*role) for role in roles}))
        _index = stamp, where, expired
    return _index[1:]


def _pulls(path: Path, number: int, role: Key) -> list[dict]:
    """备份里这个角色的抽卡。比官方最新的一条还晚的导入记录（pos 为负，从小黑盒来的）不要：那几抽官方那边还拉得到，
    导入时保存的回答已经删了，两份都存进去的话没有人去掉一份。"""
    removed = next(islice(backup.records(path), number, None), None) or backup.empty()
    ids = {one["id"] for one in removed["skland_characters"] if _key(one) == role}
    rows = [row for row in removed["skland_gacha_record"] if row["character_id"] in ids]
    newest = max((row["gacha_ts"] for row in rows if row["pos"] >= 0), default=None)
    return [row for row in rows if row["pos"] >= 0 or newest is None or row["gacha_ts"] <= newest]


async def _save(character_id: int, rows: list[dict]) -> int | None:
    """补上还没有的，返回条数；角色这时已经不在了是 None。官方的行按（时间，位置）认得出是同一抽；导入的认不出，
    重新绑定以后又导入过的，备份里导入的就都不要。"""
    async with get_session() as session:
        await begin_write(session)
        # 和同步保存时一样先锁角色
        if await session.scalar(select(Character.id).where(Character.id == character_id).with_for_update()) is None:
            return None
        imported = await session.scalar(select(GachaRecord.id).where(GachaRecord.character_id == character_id, GachaRecord.pos < 0).limit(1))
        columns = [name for name in GachaRecord.__table__.columns.keys() if name != "id"]
        added = await insert_new(session, character_id, [{name: row.get(name) for name in columns} | {"character_id": character_id}
                                                         for row in rows if row["pos"] >= 0 or imported is None])
        await session.commit()
    return added


def _used() -> dict[str, list[str]]:
    try:
        return json.loads(USED_FILE.read_text("utf-8"))
    except FileNotFoundError:
        return {}


def _mark(path: Path, role: Key) -> None:
    used = {name: roles for name, roles in _used().items() if (removing.BACKUP_DIR / name).exists()}
    used.setdefault(path.name, []).append(strikes.digest(*role))
    USED_FILE.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    write_json(USED_FILE, used)
