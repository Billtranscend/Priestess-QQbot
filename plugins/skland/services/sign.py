"""森空岛签到，以及每轮签到结果的文件。

改自 nonebot-plugin-skland 的 services/sign.py（MIT，见 THIRD_PARTY_NOTICES）。
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from pydantic import TypeAdapter, ValidationError

from plugins.shared import write_json

from ..api import SklandAPI
from ..config import CACHE_DIR
from ..errors import SignCacheFormatError, SklandException
from ..model import Character, SkUser
from ..schemas.account import CRED
from ..schemas.sign import ArkSignResponse, EndfieldSignResponse, SignCache, SignCacheEntry, SignGame
from .auth import refresh_credentials

BEIJING = timezone(timedelta(hours=8))
FILES = {"arknights": "sign_result.json", "endfield": "endfield_sign_result.json"}  # deploy/restart_when_idle.py 也看它们
UNREADABLE = "签到结果文件已损坏，请等待下一次自动签到或重新执行全体签到"
RESULTS = TypeAdapter(SignCache)


@refresh_credentials
async def _sign(user: SkUser, character: Character, game: SignGame) -> ArkSignResponse | EndfieldSignResponse:
    cred = CRED(cred=user.cred, token=user.cred_token)
    if game == "arknights":
        return await SklandAPI.ark_sign(cred, character.uid, character.channel_master_id)
    return await SklandAPI.endfield_sign(cred, character.role_id, character.channel_master_id)


async def sign_character(user: SkUser, character: Character, game: SignGame) -> SignCacheEntry:
    """签一个角色。result 是森空岛给的奖励，没签成时是原因。"""
    try:
        result = (await _sign(user, character, game)).model_dump()
    except SklandException as e:
        result = f"接口请求失败,{e}"
    return {
        "owner_id": user.owner_id, "character_id": character.id, "nickname": character.nickname,
        "role_id": character.role_id, "server_id": character.channel_master_id, "server_name": character.server_name,
        "result": result,
    }


def sign_failed(result: object) -> bool:
    """这个结果算不算没签上：是字符串、又不是“请勿重复签到”（今天已经签过）。"""
    return isinstance(result, str) and "请勿重复签到" not in result


def results_file(game: SignGame) -> Path:
    return CACHE_DIR / FILES[game]


def write_sign_cache(game: SignGame, entries: list[SignCacheEntry]) -> None:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    # 不缩进：写缩进时 json 只有慢的那条路，一千多个角色的结果要卡住机器人几十毫秒
    write_json(results_file(game), {"timestamp": f"{datetime.now(BEIJING):%Y-%m-%d %H:%M}", "data": entries})


def read_sign_cache(game: SignGame) -> SignCache | None:
    """上一轮的结果；还没有签过为 None，文件读不懂时抛 SignCacheFormatError。"""
    try:
        return RESULTS.validate_python(json.loads(results_file(game).read_text("utf-8")))
    except FileNotFoundError:
        return None
    except (OSError, ValueError, ValidationError) as e:
        raise SignCacheFormatError(UNREADABLE) from e
