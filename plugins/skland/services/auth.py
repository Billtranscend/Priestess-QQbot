"""凭证过期时刷新后再问一次；已经知道过期了的，先刷新再问。

改自 nonebot-plugin-skland 的 services/auth.py（MIT，见 THIRD_PARTY_NOTICES）。
"""

from __future__ import annotations

import contextlib
import functools
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Concatenate

from loguru import logger

from ..api import SklandLoginAPI
from ..api.login import renewed
from ..errors import LoginException, UnauthorizedException, says_expired
from ..model import SkUser

TOKEN_LIVES = 40 * 60  # 秒：token 能用这么久，实测再多一点点
STARTED = time.monotonic()  # 启动以后没续过的 token，至少有这么旧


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


def _outdated(cred: str) -> bool:
    """手里的 token 该是过期了。看错了也只是多续一次。"""
    return time.monotonic() - renewed.get(cred, STARTED) >= TOKEN_LIVES


def refresh_credentials[C: SkUser | CredentialState, **P, T](
    ask: Callable[Concatenate[C, P], Awaitable[T]],
) -> Callable[Concatenate[C, P], Awaitable[T]]:
    """token 过期就续期；续不了、或者登录也过期了，就用保存的凭证重新登录。新凭证改在 user 上，由调用方保存。

    肯定过期了的不拿去问：一次注定被拒的请求，成员多等三分之一秒，全员的采集多占三分之一的限速名额。
    """

    @functools.wraps(ask)
    async def wrapper(user: C, *args: P.args, **kwargs: P.kwargs) -> T:
        try:
            if not _outdated(user.cred):
                with contextlib.suppress(UnauthorizedException):
                    return await ask(user, *args, **kwargs)
            user.cred_token = await SklandLoginAPI.refresh_token(user.cred)
            logger.info("Refreshed the credential token")
            return await ask(user, *args, **kwargs)
        except LoginException as e:
            await login_again(user, e)
            return await ask(user, *args, **kwargs)

    return wrapper
