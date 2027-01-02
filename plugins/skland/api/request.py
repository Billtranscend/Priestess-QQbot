"""查询和签到。返回的数据都先过 schemas/ 里的模型。

改自 nonebot-plugin-skland 的 api/request.py（MIT，见 THIRD_PARTY_NOTICES）。
"""

from __future__ import annotations

import json
from typing import Any
from urllib.parse import urlencode

import httpx

from plugins import skland_exits as exits

from ..errors import LoginException, NotPlayed, RequestException, SklandUnreachable, UnauthorizedException
from ..schemas.account import CRED, BindingApp
from ..schemas.ark_card import ArkCard
from ..schemas.ark_gacha import GachaCate, GachaResponse
from ..schemas.ark_training import ArkBackpack
from ..schemas.ef_card import EndfieldCard
from ..schemas.ef_gacha import EfCharGachaResponse, EfGachaContentResponse, EfWeaponGachaResponse, Ledger
from ..schemas.ef_training import Backpack
from ..schemas.ef_weapons import Arsenal
from ..schemas.garrison import GarrisonData, GarrisonResources
from ..schemas.rogue import RogueData
from ..schemas.sign import ArkSignResponse, EndfieldSignResponse
from .sending import V1, data_of, parsed, read_answer, retried, signed_headers

ENDFIELD = "https://zonai.skland.com/web/v1/game/endfield"
GARRISON = "https://zonai.skland.com/api/ms/game/arknights/garrison"
ARK_GACHA = "https://ak.hypergryph.com/user/api/inquiry/gacha"
EF_GACHA = "https://ef-webview.hypergryph.com/api"
EF_LEDGER = "https://customer-service.hypergryph.com/api/center/open/v1/endfield/game_logs/currency"
CODES = {10000: UnauthorizedException, 10002: LoginException}  # 续期能救回来的，和要重新换凭证的


def _checked(response: httpx.Response, failed: str) -> dict[str, Any]:
    payload = read_answer(response, failed)
    if code := payload.get("code"):
        raise CODES.get(code, RequestException)(f"{failed}：{payload.get('message')}")
    return payload


def _data(response: httpx.Response, failed: str) -> dict[str, Any]:
    return data_of(_checked(response, failed), failed)


async def _signed_get(cred: CRED, url: str, extra: dict[str, str] | None = None) -> httpx.Response:
    return await exits.Requests().get(url, headers=lambda: signed_headers(cred, url) | (extra or {}))


async def _garrison(cred: CRED, path: str, query: dict[str, str], failed: str) -> dict[str, Any]:
    """卫戍协议不自动重试：每天的统计会把连不上的成员最后统一再读一遍。"""
    url = f"{GARRISON}/{path}" + (f"?{urlencode(query)}" if query else "")
    try:
        response = await _signed_get(cred, url)
        payload = _checked(response, failed)
        response.raise_for_status()
    except httpx.HTTPError as e:
        raise SklandUnreachable(f"{failed}：网络请求失败") from e
    return data_of(payload, failed)


class SklandAPI:
    @staticmethod
    @retried()
    async def get_binding(cred: CRED) -> list[BindingApp]:
        failed = "获取绑定角色失败"
        data = _data(await _signed_get(cred, f"{V1}/game/player/binding"), failed)
        return parsed(list[BindingApp], data.get("list"), failed)

    @staticmethod
    @retried()
    async def get_user_ID(cred: CRED) -> str:
        failed = "获取账号 userId 失败"
        data = _data(await _signed_get(cred, f"{V1}/user/teenager"), failed)
        return data_of(data, failed, "userId", at="teenager")["userId"]

    @staticmethod
    @retried(lanes=("api",))
    async def ark_sign(cred: CRED, uid: str, channel_master_id: str) -> ArkSignResponse:
        failed = f"角色 {uid} 签到失败"
        url = f"{V1}/game/attendance"
        body = json.dumps({"uid": uid, "gameId": channel_master_id})
        response = await exits.Requests().post(
            url, headers={**signed_headers(cred, url, body), "Content-Type": "application/json"}, content=body,
        )
        return parsed(ArkSignResponse, _data(response, failed), failed)

    @staticmethod
    @retried()
    async def endfield_sign(cred: CRED, role_id: str, server_id: str) -> EndfieldSignResponse:
        failed = f"角色 {role_id} 终末地签到失败"
        url = f"{ENDFIELD}/attendance"
        response = await exits.Requests().post(url, headers={
            **signed_headers(cred, url), "Content-Type": "application/json", "sk-game-role": f"3_{role_id}_{server_id}",
        })
        return parsed(EndfieldSignResponse, _data(response, failed), failed)

    @staticmethod
    @retried()
    async def ark_card(cred: CRED, uid: str) -> ArkCard:
        failed = "获取明日方舟角色卡片失败"
        response = await _signed_get(cred, f"{V1}/game/player/info?uid={uid}")
        return parsed(ArkCard, _data(response, failed), failed)

    @staticmethod
    @retried()
    async def ark_bag(cred: CRED, *, uid: str) -> ArkBackpack:
        failed = "获取明日方舟背包失败"
        response = await _signed_get(cred, f"{V1}/game/cultivate/player?{urlencode({'uid': uid})}")
        return parsed(ArkBackpack, _data(response, failed), failed)

    @staticmethod
    @retried()
    async def get_rogue(cred: CRED, uid: str, topic_id: str) -> RogueData:
        failed = "获取肉鸽数据失败"
        url = f"{V1}/game/arknights/rogue?uid={uid}&targetUserId={cred.userId}&topicId={topic_id}"
        return parsed(RogueData, _data(await _signed_get(cred, url), failed), failed)

    @staticmethod
    @retried()
    async def endfield_card(
        cred: CRED, *, user_id: str, role_id: str, server_id: str, model: type[EndfieldCard] = EndfieldCard,
    ) -> EndfieldCard:
        failed = "获取终末地角色卡片失败"
        url = f"{ENDFIELD}/card/detail?roleId={role_id}&serverId={server_id}&userId={user_id}"
        return parsed(model, _data(await _signed_get(cred, url), failed).get("detail"), failed)

    @staticmethod
    @retried()
    async def endfield_bag(cred: CRED, *, role_id: str, server_id: str) -> Backpack:
        failed = "获取终末地背包失败"
        url = f"{ENDFIELD}/calculate/user-game-data"
        response = await _signed_get(cred, url, {"sk-game-role": f"3_{role_id}_{server_id}"})
        return parsed(Backpack, _data(response, failed), failed)

    @staticmethod
    @retried()
    async def endfield_weapons(cred: CRED, *, role_id: str, server_id: str) -> set[str]:
        """账号里有的武器，都是森空岛自己的编号。"""
        failed = "获取终末地武器失败"
        url = f"{ENDFIELD}/team/user-game-data?roleId={role_id}&serverId={server_id}"
        arsenal = parsed(Arsenal, _data(await _signed_get(cred, url), failed).get("userGameData"), failed)
        return {number for number, weapon in arsenal.userWeapons.items() if weapon.owned}

    @staticmethod
    async def ark_garrison(cred: CRED, *, uid: str, activity_id: str) -> GarrisonData:
        """没打过的角色，对局历史是空的，抛 NotPlayed。"""
        failed = "获取卫戍协议战绩失败"
        data = await _garrison(cred, "info", {"uid": uid, "activityId": activity_id}, failed)
        if data.get("history") is None:
            raise NotPlayed(f"{failed}：没有对局记录")
        return parsed(GarrisonData, data, failed)

    @staticmethod
    async def ark_garrison_resources(cred: CRED) -> GarrisonResources:
        """当前赛季的资源表。"""
        failed = "获取卫戍协议资源失败"
        data = await _garrison(cred, "resource", {}, failed)
        return parsed(GarrisonResources, data, failed)

    @staticmethod
    @retried()
    async def get_gacha_categories(uid: str, role_token: str, token: str, ak_cookie: str) -> list[GachaCate]:
        failed = "获取抽卡类别失败"
        response = await exits.Requests().get(
            f"{ARK_GACHA}/cate?uid={uid}",
            headers={"X-Account-Token": token, "X-Role-Token": role_token}, cookies={"ak-user-center": ak_cookie},
        )
        return parsed(list[GachaCate], _checked(response, failed).get("data") or [], failed)

    @staticmethod
    @retried()
    async def get_gacha_history(
        uid: str, role_token: str, token: str, ak_cookie: str, category: str,
        gachaTs: str | None = None, pos: int | None = None,
    ) -> GachaResponse:
        """明日方舟抽卡记录的一页；gachaTs 和 pos 是上一页给的位置。"""
        failed = "获取抽卡记录失败"
        params: dict[str, Any] = {"uid": uid, "category": category, "size": 100}
        if gachaTs is not None and pos is not None:
            params |= {"gachaTs": gachaTs, "pos": pos}
        response = await exits.Requests().get(
            f"{ARK_GACHA}/history", params=params,
            headers={"X-Account-Token": token, "X-Role-Token": role_token}, cookies={"ak-user-center": ak_cookie},
        )
        return parsed(GachaResponse, _data(response, failed), failed)

    @staticmethod
    @retried()
    async def get_ef_gacha_history(
        pool_type: str, server_id: str, role_token: str, seq_id: str | None = None,
    ) -> EfCharGachaResponse | EfWeaponGachaResponse:
        """终末地抽卡记录的一页。pool_type 是 RECORD_KINDS 里的写法，空的是武器池；seq_id 是上一页给的位置。"""
        failed = "获取终末地抽卡记录失败"
        params = {"token": role_token, "server_id": server_id, "lang": "zh-cn"}
        if pool_type:
            params["pool_type"] = pool_type
        if seq_id is not None:
            params["seq_id"] = seq_id
        response = await exits.Requests().get(f"{EF_GACHA}/record/{'char' if pool_type else 'weapon'}", params=params)
        return parsed(EfCharGachaResponse if pool_type else EfWeaponGachaResponse, _data(response, failed), failed)

    @staticmethod
    @retried()
    async def endfield_held(kind: int, server_id: str, role_token: str) -> int | None:
        """一种货币还剩多少：近 90 天的收支里最新一笔之后的数，一笔都没有时是 None。"""
        failed = "获取终末地货币失败"
        response = await exits.Requests().post(
            EF_LEDGER, json={"limit": 1, "currencyType": kind, "changeType": 0},
            headers={"x-hg-language": "zh-cn", "x-role-token": role_token, "x-role-server-id": server_id},
        )
        movements = parsed(Ledger, _data(response, failed), failed).movements
        return movements[0].after if movements else None

    @staticmethod
    @retried()
    async def get_ef_gacha_content(pool_id: str, server_id: str) -> EfGachaContentResponse:
        """卡池内容（UP 角色）。"""
        failed = "获取终末地卡池内容失败"
        response = await exits.Requests().get(
            f"{EF_GACHA}/content", params={"pool_id": pool_id, "server_id": server_id, "lang": "zh-cn"},
        )
        return parsed(EfGachaContentResponse, _data(response, failed), failed)
