"""检查明日方舟的数据有没有新的，下载下来交给 plugins/ark_tables.py 检查和保存。

改自 nonebot-plugin-skland 的 data_source.py（MIT，见 THIRD_PARTY_NOTICES）。
"""

from __future__ import annotations

import re
from collections.abc import Awaitable
from typing import Any

from httpx import AsyncClient
from nonebot import logger

from plugins.ark_tables import BROKEN, TABLES, gacha_table_data
from plugins.skland.errors import RequestException

from .download import API, RAW, fetch, json_object, one_word

TABLES_FAILED = "更新明日方舟游戏数据失败: {}"
DETAILS_URL = "https://weedy.prts.wiki/gacha_table.json"
PRTS_URL = "https://prts.wiki/api.php"
PRTS_ROWS = 500  # 一页最多给这么多行
PRTS_PAGES = 10
PRTS_QUERY = {
    "action": "cargoquery", "format": "json", "tables": "chara,chara_extra_info", "where": "chara.charIndex>0",
    "fields": "chara.charId=char_id,chara.subProfession=branch,chara_extra_info.sex=gender,chara_extra_info.race=race",
    "join_on": "chara._pageName=chara_extra_info._pageName", "limit": PRTS_ROWS,
}


async def update(client: AsyncClient, refresh_profiles: bool) -> bool:
    """有变化时返回 True。数据表更新不了时抛 RequestException，旧的照用。
    refresh_profiles：数据表没有新版本，也重新取一遍 PRTS 上的干员资料。"""
    changed = await _update_tables(client)
    if refresh_profiles or changed or not gacha_table_data.has_profiles:
        changed |= await _supplement("operator profiles", _update_profiles(client))
    return await _supplement("pool details", _update_details(client)) or changed


async def _update_tables(client: AsyncClient) -> bool:
    try:
        # 先认准分支现在的提交，后面都从这个提交取：取到一半仓库更新了，几张表也还对得上
        base = f"{RAW}/{await fetch(client, f'{API}/git/ref/heads/main', _commit)}"
        version = await fetch(client, f"{base}/version", one_word)
        if gacha_table_data.is_current(version):
            return False
        logger.info(f"Arknights game tables: downloading {version}, had {gacha_table_data.version}")
        tables = {name: await fetch(client, f"{base}/gamedata/excel/{name}", json_object) for name in TABLES}
        return gacha_table_data.replace_tables(tables, version)
    except (RequestException, *BROKEN) as e:
        reason = str(e) if isinstance(e, RequestException) else type(e).__name__
        raise RequestException(TABLES_FAILED.format(reason)) from e


def _commit(content: bytes) -> str:
    commit = json_object(content)["object"]["sha"]
    if re.fullmatch(r"[0-9a-f]{40}", commit) is None:
        raise ValueError("not a commit")
    return commit


async def _supplement(what: str, work: Awaitable[bool]) -> bool:
    """干员资料和卡池详情只是补充：没拿到或者不对，就接着用旧的。"""
    try:
        return await work
    except (RequestException, *BROKEN) as e:
        logger.warning(f"Arknights {what} not updated: {type(e).__name__}: {str(e).partition(chr(10))[0]}")
        return False


async def _update_profiles(client: AsyncClient) -> bool:
    rows: list[dict[str, Any]] = []
    for page in range(PRTS_PAGES):
        answer = await fetch(client, PRTS_URL, json_object, params={**PRTS_QUERY, "offset": page * PRTS_ROWS})
        found = answer.get("cargoquery") or []
        rows += [row["title"] for row in found]
        if len(found) < PRTS_ROWS:
            break
    return gacha_table_data.replace_profiles(rows)


async def _update_details(client: AsyncClient) -> bool:
    return gacha_table_data.replace_details(await fetch(client, DETAILS_URL, json_object))
