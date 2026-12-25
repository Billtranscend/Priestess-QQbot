"""一个账号的角色：森空岛的列表里还有没有，探测通不通；按列表同步（只加、只改，从不删）。"""

from __future__ import annotations

from collections import Counter
from urllib.parse import urlencode

from pydantic import TypeAdapter
from sqlalchemy.exc import IntegrityError

from plugins.skland.db_handler import get_account_characters
from plugins.skland.errors import AccountOperationInProgress, SignCacheFormatError
from plugins.skland.model import Character, SkUser
from plugins.skland.schemas.account import BindingAccountSnapshot, BindingApp
from plugins.skland.services import login_check, sign
from plugins.skland.services.accounts import listed_key, managing, save_roles, stored_key, stored_role

ARK_ATTENDANCE_URL = f"{login_check.BASE}/game/attendance"
EF_ATTENDANCE_URL = "https://zonai.skland.com/web/v1/game/endfield/attendance"
CHECKED_APPS = ("arknights", "endfield")
GAP = 0.6  # 同一个 worker 两次请求之间的秒数
APPS = TypeAdapter(list[BindingApp])
NO_ROLE = "终末地绑定下没有角色（仅移除这条空记录）"
list_errors: Counter = Counter()  # 这次运行读不懂的绑定列表，按异常类型计数
SIGNED_FRESH = 6 * 3600  # 这么久以内写下的签到结果才拿来用
signed: set[int] = set()  # 刚过去的那轮签到签上了的角色（数据库 id）：一定是好的，不用再探测


def signed_lately(now: float) -> set[int]:
    """两款游戏的签到结果里签上了的角色；结果太旧、没有或读不懂时，那款游戏的都照常探测。"""
    found: set[int] = set()
    for game in CHECKED_APPS:
        try:
            if now - sign.results_file(game).stat().st_mtime <= SIGNED_FRESH and (cache := sign.read_sign_cache(game)):
                found.update(entry["character_id"] for entry in cache["data"] if not sign.sign_failed(entry["result"]))
        except (OSError, SignCacheFormatError):
            continue
    return found


async def role_state(user: SkUser, char: Character) -> tuple[str, object]:
    """探测一个角色：（"ok"、NO_ROLE 或写进报告的被拒说法，森空岛的错误码）。"""
    if char.id in signed:
        return "ok", 0
    if char.app_code == "endfield":
        if not char.role_id:
            return NO_ROLE, None
        payload = await login_check.signed_get(EF_ATTENDANCE_URL, user, {"sk-game-role": f"3_{char.role_id}_{char.channel_master_id}"})
    else:
        payload = await login_check.signed_get(f"{ARK_ATTENDANCE_URL}?{urlencode({'uid': char.uid, 'gameId': char.channel_master_id})}", user)
    code = payload.get("code")
    return ("ok" if code == 0 else f"{char.app_code} {code} {str(payload.get('message') or '')[:24]}"), code


def listed(user: SkUser, apps: list | None, stored: list[Character]) -> tuple[BindingAccountSnapshot, set[int], set[int], bool] | None:
    """这次读到的绑定列表 -> （补回了不可用的已存角色的快照，列表里根本没有的角色 id，标着删除或封禁的角色 id，
    清除标着的之后还有没有角色）；没有列表或读不懂时为 None。

    补回之后，按这个快照同步（save_roles）只会加角色、改昵称和等级，不会删任何已存角色；
    标着删除或封禁的由体检自己清除（计数、受上限约束）。
    """
    if apps is None:
        return None
    try:
        snapshot = BindingAccountSnapshot.from_apps(user.skland_user_id, APPS.validate_python(apps))
        available = {listed_key(r) for r in snapshot.roles if r.is_available}
        marked = {listed_key(r) for r in snapshot.roles if not r.is_available}
        gone = [c for c in stored if stored_key(c) not in available]
        gone_keys = {stored_key(c) for c in gone}
        snapshot.roles = [r for r in snapshot.roles if listed_key(r) not in gone_keys]
        # 森空岛的默认角色不会是它已经不列的：留着旧标记，补默认角色时就会先挑中没了的那个
        snapshot.roles += [stored_role(c).model_copy(update={"is_skland_default": False}) for c in gone]
    except Exception as e:  # 森空岛改了格式、这个账号没有记下森空岛用户 id、或已存的角色缺字段：这次不同步，也不按列表判断
        list_errors[type(e).__name__] += 1
        return None
    unavailable = {c.id for c in gone if stored_key(c) in marked}
    missing = {c.id for c in gone} - unavailable
    return snapshot, missing, unavailable, bool(available or any(c.role_id for c in gone if c.id in missing))  # 空的终末地占位不算有效角色


def available(user: SkUser, apps: list | None) -> set[tuple[str, str, str]] | None:
    """这次绑定列表里可用的（没标删除、封禁）明日方舟、终末地角色；没有列表或读不懂时为 None。"""
    if apps is None:
        return None
    try:
        snapshot = BindingAccountSnapshot.from_apps(user.skland_user_id, APPS.validate_python(apps))
    except Exception:
        return None
    return {listed_key(r) for r in snapshot.roles if r.is_available and r.game_role_id}


async def sync(user: SkUser, snapshot: BindingAccountSnapshot, session) -> bool:
    """按快照更新这个账号的角色和默认角色。

    成员这时正在绑定或解绑、或者会删到任何角色时什么都不写，返回 False。
    """
    listed = {listed_key(role) for role in snapshot.roles if role.is_available}
    try:
        with managing(user.owner_id):
            stored = await get_account_characters(user.id, session)
            if any(stored_key(role) not in listed for role in stored if role.app_code in CHECKED_APPS):  # 早先存下的别的游戏的行不算
                return False
            await save_roles(user, snapshot, session)
            await session.commit()
    except AccountOperationInProgress:
        return False
    except IntegrityError:
        await session.rollback()
        return False
    return True
