"""检查一个账号：登录、角色列表、逐个角色探测，按规则删或留。规则见这个插件的说明（__init__.py）。"""

from __future__ import annotations

import asyncio
import contextlib
import time
from collections import Counter

from loguru import logger

from plugins import skland_away, skland_roles
from plugins.skland.db_handler import get_account_characters, get_accounts
from plugins.skland.errors import AccountOperationInProgress
from plugins.skland.model import Character, SkUser
from plugins.skland.services import login_check, removal
from plugins.skland.services.accounts import managing

from . import inactive, probing, removing, strikes

RECHECK_GAP = 8  # 被拒绝的角色隔多少秒再问第二次
REQUEST_CODES = (10000, 10002, 10003)  # 讲 token、登录、签名时间的回答：说的是这次请求，不是角色


async def _leave(session, owner_id: int, role: Character, good: list[Character]) -> bool:
    """默认角色被拒、同一个登录下又有这款游戏的好角色（good：这次探测通了的）：先换成好的，不然等它被删的
    这几天里，成员的指令都查不成。别的登录下的不算：只是森空岛这次没给全的话，换过去就再也不会自己换回来。"""
    others = [one for one in good if one.app_code == role.app_code]
    current = await skland_roles.default_role(session, owner_id, role.app_code) if others else None
    if current is None or current[1].id != role.id:
        return False
    best = min(others, key=lambda one: (not one.is_skland_default, one.id))  # 和 ensure_defaults 一样挑
    with contextlib.suppress(AccountOperationInProgress):  # 成员正在绑定或换角色：由他自己来
        return await skland_roles.switch_default(session, owner_id, best.id, role.app_code)
    return False


async def check(account_id: int, session, apply: bool, away: dict[int, float],
                         stats: Counter, reasons: Counter, export: Counter, touched: set[int]) -> None:
    """检查一个账号（run 的一个 worker 调用）；session 只给这一个账号用，不自动 flush、提交后不过期（见 run）。export 见 _checkpoint。

    写了什么就马上提交，绝不带着没提交的写入去等网络或 sleep：SQLite 同时只能有一个写事务，
    其他 worker 的写入会一直等到 database is locked。
    """
    user = await session.get(SkUser, account_id)
    if user is None:
        return
    owner_id = user.owner_id
    stats["accounts"] += 1
    trace: dict = {}  # 这次登录时森空岛每一步的回答
    login_check.steps_said.set(trace)  # 每个 worker 是自己的任务，这里设的只对这个账号的检查有效

    async def remove(stat: str, reason: str, char: Character | None = None, probes: list[str] | None = None) -> bool:
        """记一次移除（char 为空时是整个账号），删了返回 True。清理时先删、追加备份、提交，都成了才记：
        备份写不成或提交失败会抛出，这次没删，也就不记。超过这种原因本次的上限时不删，记成 held_<stat>。

        解绑整个账号时拿着账号锁，并先重读一次凭证：成员这时正在绑定或解绑，或者从开始检查到现在
        重新扫码换了登录，这次都不删（下次再看）。"""
        if stat in removing.limits and removing.taken[stat] >= removing.limits[stat]:
            stats[f"held_{stat}"] += 1
            reasons[f"{reason}（超过本次上限，先保留）"] += 1
            return False
        removing.taken[stat] += 1  # 先占上名额（中间没有 await，几个 worker 不会一起超过上限），没删成再退回
        why = {"stat": stat, "reason": reason, **({"login": trace} if trace else {}), **({"probes": probes} if probes else {})}
        try:
            if apply and char is not None:
                await (removal.erase_role(char, session) if stat == "erased_roles" else removing.drop_role(char, session, export, why))
                await session.commit()
                touched.add(owner_id)
            elif apply:
                with managing(owner_id):
                    if not await removing.unchanged(session, user):
                        removing.taken[stat] -= 1
                        stats["rebound_skipped"] += 1
                        return False
                    await (removal.erase_user(user, session) if stat == "erased_accounts" else removing.drop_user(user, session, export, why))
                    await session.commit()
                touched.add(owner_id)
        except AccountOperationInProgress:
            removing.taken[stat] -= 1
            stats["busy_skipped"] += 1
            return False
        except BaseException:
            removing.taken[stat] -= 1
            raise
        stats[stat] += 1
        reasons[reason] += 1
        if apply and stat == "invalid_accounts" and owner_id in inactive.superusers:
            stats["own_expired"] += 1  # 超级用户自己的账号：报告里单独说一句
        logger.info(f"Skland health check: removed {'an account' if char is None else 'a role'} ({stat})")
        return True

    since = away.get(owner_id)
    if since is not None and skland_away.overdue(since, time.time(), skland_away.AWAY_DAYS) and await skland_away.still_away(session, owner_id, since):
        await remove("left_accounts", "账号：不在机器人所在的任何群，也不是机器人好友")
        return
    try:
        state, apps = await login_check.login(user)
        if session.dirty:
            await session.commit()  # 续期后的 token 马上保存：后面还有同步和角色检查要等网络
        now, account_key = time.time(), f"account:{account_id}"
        # 还绑着别的账号的，过期的这个先留满天数：一解绑，指令就不声不响地改用别的账号，谁也不会再叫他重新扫码
        spare = state == login_check.EXPIRED and len(await get_accounts(owner_id, session)) > 1
        if state == login_check.EXPIRED and not spare:
            await remove("invalid_accounts", f"账号：{state}")
            return
        if state == login_check.DOUBTFUL or spare:
            account_digest = strikes.digest(owner_id, user.skland_user_id)
            if strikes.due(account_key, account_digest, now):
                if await remove("invalid_accounts", f"账号：{state}（满 {strikes.DAYS} 天都这样）"):
                    strikes.suspects.pop(account_key, None)
                elif apply:
                    strikes.note(account_key, account_digest, now)  # 被上限扣下：保持连续，下次或「不限」时照样解绑
                return
            stats["suspect_accounts"] += 1
            reasons[f"账号：{state}（还没满 {strikes.DAYS} 天，先留着）"] += 1
            if apply:
                strikes.note(account_key, account_digest, now)
            return
        if state != "ok":
            # 其他任何回答（错误码、API 繁忙）都说明不了登录状态：
            # 账号和记录都保留，下次运行再看。
            stats["unclear_accounts"] += 1
            reasons[f"账号：{state}（未处理，下次再查）"] += 1
            return
        strikes.suspects.pop(account_key, None)  # 登录正常：续期被拒的记录从头算
        if since is not None:
            return  # 疑似已离开：只查登录，别的森空岛请求都不为他发
        stored = [c for c in await get_account_characters(account_id, session) if c.app_code in probing.CHECKED_APPS]
        listed = probing.listed(user, apps, stored)
        gone = None if listed is None else listed[1]
        unavailable = set() if listed is None else listed[2]
        if listed is not None and not listed[3]:
            # 一个有效角色都没有了（都标着删除或封禁、或者根本没有）：账号连同记录直接清除，不留备份
            await remove("erased_accounts", "账号：没有任何有效的明日方舟或终末地角色（直接清除，不留备份）")
            return
        if listed is None:
            stats["list_unread"] += 1
            reasons["账号：绑定列表没读到（这次不同步角色，也不按列表删）"] += 1
        elif gone:
            stats["listed_gone"] += len(gone)
            reasons["角色：森空岛绑定列表里没有了（交给角色检查）"] += len(gone)
        if apply and listed is not None:
            if not await probing.sync(user, listed[0], session):
                stats["sync_failed"] += 1
                logger.info("Skland health check: role list not refreshed for one account")
                stored = [c for c in await get_account_characters(account_id, session) if c.app_code in probing.CHECKED_APPS]  # 回滚让读过的都过期了
            user = await session.get(SkUser, account_id)
            if user is None:
                return
        for char in (c for c in stored if c.id in unavailable):
            if await remove("erased_roles", "角色：森空岛标着已删除或已封禁（直接清除，不留备份）", char):
                strikes.suspects.pop(f"role:{char.id}", None)
        roles = [c for c in await get_account_characters(account_id, session) if c.app_code in probing.CHECKED_APPS and c.id not in unavailable]
        verdicts = []  # （角色, "ok" / probing.NO_ROLE / "unclear" / "first"（还没满天数）/ "due", 探测的说法, 记录的键, 自然键摘要）
        for char in roles:
            stats["roles"] += 1
            role_state, code = await probing.role_state(user, char)
            if role_state not in ("ok", probing.NO_ROLE):
                # 森空岛有时会对正常的角色回一个临时的错误码；只有回答重复出现时，才算这一次被拒。
                await asyncio.sleep(RECHECK_GAP)
                role_state, code = await probing.role_state(user, char)
            key, digest = f"role:{char.id}", strikes.digest(user.skland_user_id, char.app_code, char.channel_master_id, char.role_id)
            if role_state in ("ok", probing.NO_ROLE):
                verdict = role_state
            elif gone is None or char.id not in gone or not isinstance(code, int) or code in REQUEST_CODES:
                verdict = "unclear"  # 只有一个信号：列表里还在、列表没读到，或回答说的是请求本身（或根本没有错误码）
            else:
                verdict = "due" if strikes.due(key, digest, now) else "first"
            verdicts.append((char, verdict, role_state, key, digest))
            if char.id not in probing.signed:
                await asyncio.sleep(probing.GAP)
        due = [v for v in verdicts if v[1] == "due"]
        if due and all(v[1] in ("due", probing.NO_ROLE) for v in verdicts):
            # 所有真实角色都到了该删的时候：连同账号一起解绑（一次备份）；超过上限就整个留着，被拒的记录照样连续
            if await remove("empty_accounts", f"账号：全部角色都被接口拒绝（满 {strikes.DAYS} 天都这样）", probes=[v[2] for v in due]):
                for v in due:
                    strikes.suspects.pop(v[3], None)
            elif apply:
                for v in due:
                    strikes.note(v[3], v[4], now)
            return
        for char, verdict, role_state, key, digest in verdicts:
            if verdict == "ok":
                strikes.suspects.pop(key, None)
            elif verdict == probing.NO_ROLE:
                await remove("invalid_roles", f"角色：{role_state}", char)  # 空的终末地绑定不算被拒绝的角色
            elif verdict == "unclear":
                stats["unclear_roles"] += 1
                why = "绑定列表没读到" if gone is None else "森空岛列表里还在" if char.id not in gone else "回答说的是这次请求"
                reasons[f"角色：{role_state}（{why}，保留）"] += 1
                if apply:
                    strikes.suspects.pop(key, None)  # 这次只有一个信号：不再算连续
            elif verdict == "due":
                if await remove("invalid_roles", f"角色：{role_state}（满 {strikes.DAYS} 天都这样）", char):
                    strikes.suspects.pop(key, None)
                elif apply:
                    strikes.note(key, digest, now)  # 被上限扣下：保持连续，下次或「不限」时照样删
            else:
                stats["suspect_roles"] += 1
                reasons[f"角色：{role_state}（还没满 {strikes.DAYS} 天，先留着）"] += 1
                if apply:
                    strikes.note(key, digest, now)
                    if await _leave(session, owner_id, char, [v[0] for v in verdicts if v[1] == "ok"]):
                        stats["defaults_moved"] += 1
        if owner_id in inactive.superusers:
            stats["inactive_superusers"] += 1
            return
        found, read, days = await inactive.state_of(user, session, time.time(), probing.available(user, apps))
        stats["inactive_read"] += read
        if found == inactive.INACTIVE:
            inactive.candidates.append((account_id, owner_id, user.skland_user_id))
            logger.info(f"Skland health check: inactive account {account_id}: {', '.join(days)}")  # 只有内部编号：清除前可以抽查
        elif found == inactive.UNCLEAR and read:
            stats["inactive_unclear"] += 1
    except login_check.NetworkError:
        stats["network_skipped"] += 1
        await session.rollback()
    except Exception as e:
        stats["errors"] += 1
        logger.warning(f"Skland health check: account skipped after {removing.why(e)}")
        await session.rollback()
