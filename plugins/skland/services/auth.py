"""凭证过期时刷新后再问一次。

改自 nonebot-plugin-skland 的 services/auth.py（MIT，见 THIRD_PARTY_NOTICES）。
"""

from __future__ import annotations

import functools
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Concatenate

from nonebot import logger

from ..api import SklandLoginAPI
from ..errors import LoginException, UnauthorizedException, says_expired
from ..model import SkUser


@dataclass(repr=False)  # 默认表示里有凭证
class CredentialState:
    """不带数据库会话的一份凭证，刷新时就地更新。"""

    access_token: str | None
    cred: str
    cred_token: str


async def login_again(user: SkUser | CredentialState, refused: LoginException) -> None:
    """用保存的登录凭证重新换一份，改在 user 上。refused：森空岛为什么不认现在的凭证。"""
    if not user.access_token:
        if says_expired(str(refused)):
            raise LoginException("cred失效且账号未保存token")
        raise refused  # 系统繁忙之类的：登录可能还在，不能叫人白扫一次码
    new = await SklandLoginAPI.get_cred(await SklandLoginAPI.get_grant_code(user.access_token, 0))
    user.cred, user.cred_token = new.cred, new.token
    logger.info("Refreshed credentials using the saved access token")


def refresh_credentials[C: SkUser | CredentialState, **P, T](
    ask: Callable[Concatenate[C, P], Awaitable[T]],
) -> Callable[Concatenate[C, P], Awaitable[T]]:
    """token 过期就续期；续不了、或者登录也过期了，就用保存的凭证重新登录。新凭证改在 user 上，由调用方保存。"""

    @functools.wraps(ask)
    async def wrapper(user: C, *args: P.args, **kwargs: P.kwargs) -> T:
        try:
            try:
                return await ask(user, *args, **kwargs)
            except UnauthorizedException:
                user.cred_token = await SklandLoginAPI.refresh_token(user.cred)
                logger.info("Refreshed the credential token")
                return await ask(user, *args, **kwargs)
        except LoginException as e:
            await login_again(user, e)
            return await ask(user, *args, **kwargs)

    return wrapper
