"""保存的登录还能不能用：和 auth.py 不同，要分清森空岛拒绝的原因，才能决定解不解绑账号。

每周体检逐个账号问（plugins/skland_health），/skl绑定 也先问一次。错误码和说法都留着，不变成异常。
"""

from __future__ import annotations

import asyncio
import contextvars
from typing import Any

import httpx

from plugins import skland_exits as exits

from ..api import APP_CODE, HEADERS, signed_headers
from ..errors import says_expired
from ..model import SkUser
from ..schemas.account import CRED

BASE = "https://zonai.skland.com/api/v1"
CLIENT = exits.Requests(address=None, timeout=20, paced=True)  # 体检固定走默认出口，不继承签到任务的地址。
BINDING_URL = f"{BASE}/game/player/binding"
REFRESH_URL = f"{BASE}/auth/refresh"
CRED_URL = f"{BASE}/user/auth/generate_cred_by_code"
GRANT_URL = "https://as.hypergryph.com/user/oauth2/v2/grant"
EXPIRED = "登录已过期"  # 当场解绑的账号状态
DOUBTFUL = "续期被拒、授权说登录已过期"  # 续期的回答说不清：连续两个周一都这样才解绑


class NetworkError(Exception):
    """重试后仍连不上森空岛；这不说明账号有任何问题。"""


async def ask(method: str, url: str, **kwargs: Any) -> dict:
    last = "error"
    for attempt in range(3):
        try:
            response = await CLIENT.request(method, url, **kwargs)
            payload = response.json()
            if isinstance(payload, dict):
                return payload
            last = "bad payload"
        except (httpx.HTTPError, ValueError) as e:
            last = type(e).__name__
        if attempt < 2:  # 最后一次失败后直接放弃，不等
            await asyncio.sleep(3 * (attempt + 1))
    raise NetworkError(last)


async def signed_get(url: str, user: SkUser, extra: dict | None = None) -> dict:
    cred = CRED(cred=user.cred, token=user.cred_token)
    return await ask("GET", url, headers={**signed_headers(cred, url), **(extra or {})})


async def _refresh_token(user: SkUser) -> tuple[object, str] | None:
    """续期 cred_token：成功返回 None，否则返回森空岛的（错误码，说法）。"""
    payload = await ask("GET", REFRESH_URL, headers={**HEADERS, "cred": user.cred})
    token = (payload.get("data") or {}).get("token")
    if payload.get("code") == 0 and token:
        user.cred_token = token
        return None
    return payload.get("code"), str(payload.get("message") or "")


async def _regrant(user: SkUser) -> tuple[bool, str, str]:
    """用保存的登录凭证重新换 cred：（成功与否，森空岛的说法，没成功的那一步 "grant" 或 "cred"）。"""
    if not user.access_token:
        return False, "没有保存登录凭证", "grant"
    grant = await ask(
        "POST", GRANT_URL, json={"appCode": APP_CODE, "token": user.access_token, "type": 0}, headers=HEADERS
    )
    code = (grant.get("data") or {}).get("code")
    if grant.get("status") != 0 or not code:
        return False, str(grant.get("msg") or grant.get("message") or grant.get("status")), "grant"
    payload = await ask("POST", CRED_URL, json={"code": code, "kind": 1}, headers=HEADERS)
    data = payload.get("data") or {}
    if payload.get("code") != 0 or not data.get("cred") or not data.get("token"):
        return False, str(payload.get("message") or payload.get("code")), "cred"
    user.cred, user.cred_token = data["cred"], data["token"]
    return True, "", ""


steps_said: contextvars.ContextVar[dict | None] = contextvars.ContextVar("skland_health_trace", default=None)


async def login(user: SkUser) -> tuple[str, list | None]:
    """返回 ("ok", 绑定列表；回答里没有列表时为 None) 或 (原因, None)。森空岛要求时续期 cred_token / cred。
    体检时（steps_said 里有字典）记下每一步森空岛的回答（错误码和说法的开头，不含号码），删账号时写进备份。"""
    trace = steps_said.get()
    trace = {} if trace is None else trace
    code = None
    for _ in range(3):
        payload = await signed_get(BINDING_URL, user)
        code = trace["binding"] = payload.get("code")
        if code == 0:
            return "ok", (payload.get("data") or {}).get("list")
        refused = None
        if code == 10000:
            refused = await _refresh_token(user)
            if refused is None:
                continue
            trace["refresh"] = [refused[0], refused[1][:24]]
        if code in (10000, 10002):
            granted, said, step = await _regrant(user)
            if granted:
                continue
            trace[step] = said[:24]
            # 授权成功就说明登录还在，换 cred 那一步的报错永远不算过期；限流、繁忙之类的回答说明不了什么，下次再查
            if step != "grant" or not says_expired(said):
                return f"续期没有成功：{said[:24]}", None
            # 授权说登录已过期：绑定列表说 cred 失效（10002），或续期也被拒得明白，才是定论
            if code == 10002 or refused[0] in (10000, 10002) or says_expired(refused[1]):
                return EXPIRED, None
            return DOUBTFUL, None
        break
    return f"接口错误 {code}", None
