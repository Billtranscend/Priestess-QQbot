"""向森空岛问一个角色的状态（最后在线时间、那时的理智），以及几个任务共用的带签名 GET。

明日方舟看 player/info 的 status.lastOnlineTs 和 ap；终末地看角色名片的 base.saveTime 和 dungeon。
终末地的 base.lastLoginTime 是登录那一刻，不是最后在线（11-28 核对：40 个角色里 9 个最新的抽卡比它晚），
所以用最后保存的时间 saveTime（40 个全在抽卡之后）。
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from urllib.parse import urlencode

from loguru import logger

from plugins import skland_exits as exits
from plugins.skland.api import signed_headers
from plugins.skland.api.request import CODES
from plugins.skland.errors import LoginException, UnauthorizedException, says_expired
from plugins.skland.model import Character, SkUser
from plugins.skland.schemas.account import CRED
from plugins.skland.services.auth import CredentialState, refresh_credentials

from .tiers import DAY, sanity_spent

ARK_READERS: list[Callable[[Character, dict], Awaitable[None]]] = []
ARK_INFO_URL = "https://zonai.skland.com/api/v1/game/player/info"
EF_CARD_URL = "https://zonai.skland.com/web/v1/game/endfield/card/detail"
RECORD_REFUSED = "skland record refused"


class RecordError(RuntimeError):
    """森空岛对请求返回了非零 code。"""


class Unreadable(RuntimeError):
    """回答读不了（HTTP 错误、不是预期的格式）：和网络失败一样，再试一次，而不是当成森空岛拒绝。"""


@refresh_credentials
async def _ask(user: SkUser | CredentialState, url: str, client: exits.Requests) -> dict:
    cred = CRED(cred=user.cred, token=user.cred_token)
    response = await client.get(url, headers=lambda: signed_headers(cred, url))
    if response.status_code >= 500 or response.status_code in (408, 429):  # 超时、限流、服务器出错都不能判登录失效
        raise Unreadable(f"http {response.status_code}")
    try:
        payload = response.json()
    except ValueError:
        raise Unreadable("not json") from None
    if not isinstance(payload, dict):
        raise Unreadable("not an object")
    if code := payload.get("code"):
        if isinstance(code, (int, float)) and code in CODES:
            # 重新登录只需要分清是否明确过期，异常里不带接口原话。
            raise CODES[code]("登录已过期" if says_expired(str(payload.get("message"))) else RECORD_REFUSED)
        raise RecordError(RECORD_REFUSED)
    # 401 的业务码仍要处理，但失败响应里的空 data 不能当作空名片覆盖旧配装。
    if not response.is_success:
        raise Unreadable(f"http {response.status_code}")
    if not isinstance(payload.get("data"), dict):
        raise Unreadable("no data")
    return payload["data"]


async def signed_get(url: str, user: SkUser | CredentialState) -> dict:
    """带签名的 GET，返回回答里的 data。续期改在 user 上，调用方负责保存。"""
    try:
        return await _ask(user, url, exits.Requests(timeout=20))
    except (UnauthorizedException, LoginException) as error:
        if isinstance(error, LoginException) and not user.access_token:
            raise
        # 换完凭证仍被拒绝是接口的最终答复，竞速采集不能再重试一轮。
        raise RecordError(RECORD_REFUSED) from None


@dataclass(frozen=True)
class Status:
    last_online: int  # 秒
    spent: bool | None  # 最后在线时理智不到上限的一半；算不出时为 None


def _number(value) -> int | None:
    if isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _dig(data, *keys):
    for key in keys:
        if not isinstance(data, dict):
            return None
        data = data.get(key)
    return data


def parse(game: str, data: dict, now: float) -> Status | None:
    """回答里的状态；最后在线时间没有、不是 10 位的秒数、在一天以后时为 None。"""
    if game == "arknights":
        last, ap = _number(_dig(data, "status", "lastOnlineTs")), _dig(data, "status", "ap") or {}
        full, maximum = _number(_dig(ap, "completeRecoveryTime")), _number(_dig(ap, "max"))
    else:
        last = _number(_dig(data, "detail", "base", "saveTime"))
        full, maximum = _number(_dig(data, "detail", "dungeon", "maxTs")), _number(_dig(data, "detail", "dungeon", "maxStamina"))
    if last is None or not 10**9 <= last < 10**10 or last > now + DAY:
        return None
    spent = sanity_spent(game, last, full or 0, maximum) if maximum is not None else None
    return Status(last, spent)


def status_url(user: SkUser, char: Character) -> str:
    if char.app_code == "arknights":
        return f"{ARK_INFO_URL}?" + urlencode({"uid": char.uid})
    return f"{EF_CARD_URL}?" + urlencode({"roleId": char.role_id, "serverId": char.channel_master_id, "userId": user.skland_user_id})


async def read(user: SkUser, char: Character, now: float) -> Status | None:
    data = await signed_get(status_url(user, char), user)
    result = parse(char.app_code, data, now)
    if char.app_code == "arknights":
        for reader in ARK_READERS:
            try:
                await reader(char, data)
            except Exception as e:
                logger.warning(f"Skland activity reader failed: {type(e).__name__}")
    return result
