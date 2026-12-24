"""签一个账号：先方舟后终末地，共用刷新过的凭证，签完存回去。"""

from __future__ import annotations

from dataclasses import dataclass, field

from loguru import logger
from nonebot.exception import MatcherException

from ..errors import says_expired
from ..pace import ExitStopped, gateway_page, paced_by
from ..schemas.sign import SignCacheEntry
from ..services import sign
from . import accounts
from .accounts import AccountRead, SignAccount, SignRole

NOT_SIGNED = "not signed"  # 内部占位：被拦或没轮到的角色，不写进签到结果，只计入出错数


@dataclass
class SignWork:
    """一个账号的进度。没读到角色列表时 pending 为 None，读过之后只保留需补签的角色号。"""

    pending: set[int] | None = None
    missed: set[int] = field(default_factory=set)
    attempted: bool = False
    errors: set[int | None] = field(default_factory=set)  # 异常没有签到条目，账号本身出错用 None。


def retryable(entry: SignCacheEntry) -> bool:
    result = entry.get("result")
    return sign.sign_failed(result) and not says_expired(result)


def _unsigned_entry(account: SignAccount, character: SignRole) -> SignCacheEntry:
    """被拦或没轮到的角色的占位，带上签到结果要求的全部角色字段；合并两遍结果时用，最后不写进签到结果。"""
    return {
        "owner_id": account.owner_id, "character_id": character.id, "nickname": character.nickname,
        "role_id": character.role_id, "server_id": character.channel_master_id,
        "server_name": character.server_name, "result": NOT_SIGNED,
    }


async def _sign_role(
    account: SignAccount, character: SignRole, job: SignWork, label: str, cache_only: bool,
) -> SignCacheEntry | None:
    """出口停用后不再开始新角色；被停用打断的角色记成没处理，可以换出口重签（重复签到无害）。"""
    pace = paced_by.get()
    if cache_only or (pace is not None and pace.stuck):
        job.missed.add(character.id)
        return _unsigned_entry(account, character)

    try:
        entry = await sign.sign_character(account, character, character.app_code)
    except MatcherException:
        raise
    except ExitStopped:
        job.missed.add(character.id)
        return _unsigned_entry(account, character)
    except Exception as e:
        if pace is not None and gateway_page(e):
            entry = _unsigned_entry(account, character)
        else:
            job.errors.add(character.id)
            logger.warning(f"{label}: a {character.app_code} role failed with {type(e).__name__}")
            entry = None
    job.attempted = True
    return entry


async def sign_games(
    account: AccountRead, games: tuple[str, ...], job: SignWork, label: str = "Nightly sign-in",
    *, cache_only: bool = False,
) -> dict[str, list]:
    """同一账号先方舟后终末地，共用刷新过的凭证。"""
    entries: dict[str, list] = {game: [] for game in games}
    if isinstance(account, type):
        job.errors.add(None)
        logger.warning(f"{label}: one account skipped after {account.__name__}")
        return entries
    job.pending = set()
    if account is None:
        return entries
    before = account.cred, account.cred_token
    try:
        for character in account.roles:
            entry = await _sign_role(account, character, job, label, cache_only)
            if entry is None:
                job.pending.add(character.id)
                continue
            entries[character.app_code].append(entry)
            if retryable(entry):
                job.pending.add(entry["character_id"])
        if (account.cred, account.cred_token) != before:
            await accounts.store_refresh(account, before, label)
    except MatcherException:
        raise
    except Exception as e:
        job.errors.add(None)
        logger.warning(f"{label}: one account skipped after {type(e).__name__}")
    return entries


async def sign_account(account_id: int, game: str, broken: list[int], label: str = "Nightly sign-in") -> list:
    """只签一款游戏的角色（绑定后的那次签到用它）。"""
    job = SignWork()
    read = await accounts.read_accounts({account_id: None}, (game,))
    entries = await sign_games(read[account_id], (game,), job, label)
    broken[0] += len(job.errors)
    return entries[game]
