"""登录：扫码、换凭证、续期，以及查抽卡记录要用的角色凭证。

改自 nonebot-plugin-skland 的 api/login.py（MIT，见 THIRD_PARTY_NOTICES）。
"""

from __future__ import annotations

import time
from typing import Any

import httpx

from plugins import skland_exits as exits

from ..errors import LoginException, RequestException, RoleGone
from ..schemas.account import CRED
from .sending import HEADERS, V1, data_of, read_answer, retried

APP_CODE = "4ca99fa6b56cc2ba"
WEB_APP_CODE = "be36d44aa36bfb5b"
ACCOUNT_URL = "https://as.hypergryph.com"
NO_SUCH_ROLE = 109  # 账号服务的 status：该角色不存在

renewed: dict[str, tuple[float, str]] = {}  # cred → 上次是什么时候拿到 token 的、拿到的是哪个；一个登录一条，重启清空


def _checked(response: httpx.Response, failed: str) -> dict[str, Any]:
    """鹰角账号的几个服务用 status 和 msg 说明成败，森空岛用 code 和 message。"""
    payload = read_answer(response, failed)
    if status := payload.get("status", payload.get("code")):
        kind = RoleGone if status == NO_SUCH_ROLE else RequestException
        raise kind(f"{failed}：{payload.get('msg') or payload.get('message')}")
    return payload


def _data(response: httpx.Response, failed: str, *needed: str) -> dict[str, Any]:
    return data_of(_checked(response, failed), failed, *needed)


class SklandLoginAPI:
    @staticmethod
    @retried()
    async def get_grant_code(token: str, grant_type: int) -> str:
        """grant_type 为 0 时返回森空岛认证代码，为 1 时返回官网通行证 token。"""
        response = await exits.Requests().post(
            f"{ACCOUNT_URL}/user/oauth2/v2/grant",
            json={"appCode": APP_CODE if grant_type == 0 else WEB_APP_CODE, "token": token, "type": grant_type},
            headers=HEADERS,
        )
        field = "code" if grant_type == 0 else "token"
        return _data(response, "使用token获得认证代码失败", field)[field]

    @staticmethod
    @retried(lanes=("api",))
    async def get_cred(grant_code: str) -> CRED:
        response = await exits.Requests().post(
            f"{V1}/user/auth/generate_cred_by_code", json={"code": grant_code, "kind": 1}, headers=HEADERS,
        )
        data = _data(response, "获得cred失败", "cred", "token")
        renewed[data["cred"]] = time.time(), data["token"]
        return CRED(cred=data["cred"], token=data["token"], userId=data.get("userId"))

    @staticmethod
    @retried(lanes=("api", "refresh"))
    async def refresh_token(cred: str) -> str:
        """森空岛不给续（登录也过期了）时抛 LoginException；它这样回答时状态码是 401，内容照样是 JSON。"""
        failed = "刷新token失败"
        response = await exits.Requests().get(f"{V1}/auth/refresh", headers={**HEADERS, "cred": cred})
        if response.status_code != httpx.codes.UNAUTHORIZED:
            response.raise_for_status()  # 防火墙的拦截页、服务器出错：和连不上一样，隔一会儿再试
        payload = read_answer(response, failed)
        if payload.get("code"):
            raise LoginException(f"{failed}：{payload.get('message')}")
        token = data_of(payload, failed, "token")["token"]
        renewed[cred] = time.time(), token
        return token

    @staticmethod
    @retried()
    async def get_scan() -> str:
        response = await exits.Requests().post(f"{ACCOUNT_URL}/general/v1/gen_scan/login", json={"appCode": APP_CODE})
        return _data(response, "获取登录二维码失败", "scanId")["scanId"]

    @staticmethod
    @retried(attempts=1)
    async def get_scan_status(scan_id: str) -> str:
        """等扫码的循环每两秒问一次，把 RequestException 当作“还没扫码”，所以这里不重试。"""
        response = await exits.Requests().get(f"{ACCOUNT_URL}/general/v1/scan_status", params={"scanId": scan_id})
        return _data(response, "获取二维码 scanCode 失败", "scanCode")["scanCode"]

    @staticmethod
    @retried()
    async def get_token_by_scan_code(scan_code: str) -> str:
        response = await exits.Requests().post(
            f"{ACCOUNT_URL}/user/auth/v1/token_by_scan_code", json={"scanCode": scan_code},
        )
        return _data(response, "获取token失败", "token")["token"]

    @staticmethod
    @retried()
    async def get_role_token_by_uid(uid: str, grant_code: str) -> str:
        response = await exits.Requests().post(
            "https://binding-api-account-prod.hypergryph.com/account/binding/v1/u8_token_by_uid",
            json={"uid": uid, "token": grant_code},
            headers={"content-type": "application/json"},
        )
        return _data(response, "获取role token失败", "token")["token"]

    @staticmethod
    @retried()
    async def get_ak_cookie(role_token: str) -> str:
        """明日方舟官网的 cookie，查抽卡记录时要带。"""
        response = await exits.Requests().post(
            "https://ak.hypergryph.com/user/api/role/login",
            headers={"content-type": "application/json", "accept": "application/json"},
            json={"token": role_token},
        )
        _checked(response, "获取cookie失败")
        cookie = response.cookies.get("ak-user-center")
        if not cookie:
            raise RequestException("获取cookie失败：未能获取到 ak-user-center cookie")
        return cookie
