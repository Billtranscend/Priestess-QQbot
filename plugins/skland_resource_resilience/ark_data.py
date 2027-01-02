"""检查明日方舟的数据有没有新的，下载下来交给 plugins/ark_tables.py 检查和保存。

改自 nonebot-plugin-skland 的 data_source.py（MIT，见 THIRD_PARTY_NOTICES）。
"""

from __future__ import annotations

import re
from collections.abc import Awaitable
from typing import Any, NamedTuple

from httpx import AsyncClient
from loguru import logger

from plugins.ark_tables import BROKEN, POOL_TABLE, TABLES, gacha_table_data
from plugins.shared import tell_superusers
from plugins.skland.config import GACHA_DATA_PATH
from plugins.skland.errors import RequestException

from .download import API, RAW, fetch, json_object, one_word

BAD_LIST = "明日方舟公招名单的格式无法识别，请核对卡池表。能读到上一份名单时，我会继续用它。"
_list_alerted: bool | None = None  # None 表示名单可读，False 表示提醒还没送达
TABLES_FAILED = "更新明日方舟游戏数据失败: {}"
DETAILS_URL = "https://weedy.prts.wiki/gacha_table.json"
PRTS_URL = "https://prts.wiki/api.php"
PRTS_ROWS = 500  # 一页最多给这么多行
PRTS_PAGES = 10
PRTS_QUERY = {
    "action": "cargoquery", "format": "json", "tables": "chara,chara_extra_info", "where": "chara.charIndex>0",
    "fields": ("chara.charId=char_id,chara.profession=profession,chara.position=position,"
               "chara_extra_info.sex=gender,chara_extra_info.race=race"),
    "join_on": "chara._pageName=chara_extra_info._pageName", "limit": PRTS_ROWS,
}


class Revision(NamedTuple):
    """同一提交的版本和本轮下载的卡池表。日历需要未裁剪的 dynMeta。"""

    commit: str
    version: str
    pools: dict | None = None


async def update(
    client: AsyncClient, refresh_profiles: bool, expected_version: str | None = None,
) -> tuple[bool, Revision]:
    """返回是否有变化和已核实的提交。数据表更新不了时抛 RequestException，旧的照用。
    refresh_profiles：数据表没有新版本，也重新取一遍 PRTS 上的干员资料。"""
    changed, revision = await _update_tables(client, expected_version)
    if refresh_profiles or changed or not gacha_table_data.has_profiles:
        changed |= await _supplement("operator profiles", _update_profiles(client))
    return await _supplement("pool details", _update_details(client)) or changed, revision


def _check_recruitment(table: dict) -> bool:
    """公招各项相互引用，任何一项读不懂就整组沿用旧数据。"""
    # 用到时再取：不依赖插件的加载顺序
    from plugins.arknights_recruit.data import validate_recruitment
    from plugins.arknights_recruit.schemas import RecruitTable

    try:
        validate_recruitment(RecruitTable.model_validate(table))
        return True
    except BROKEN:
        try:
            previous = json_object((GACHA_DATA_PATH / POOL_TABLE).read_bytes())
            validate_recruitment(RecruitTable.model_validate(previous))
            keys = [field.alias or name for name, field in RecruitTable.model_fields.items()]
            table.update({key: previous[key] for key in keys})
        except BROKEN:
            pass
        return False


async def _update_tables(client: AsyncClient, expected_version: str | None) -> tuple[bool, Revision]:
    global _list_alerted
    if _list_alerted is False:
        _list_alerted = await tell_superusers(BAD_LIST, "Arknights recruit")
    try:
        # 先认准分支现在的提交，后面都从这个提交取：取到一半仓库更新了，几张表也还对得上
        commit = await fetch(client, f"{API}/git/ref/heads/main", _commit)
        base = f"{RAW}/{commit}"
        version = await fetch(client, f"{base}/version", one_word)
        # 日历读到的分支版本可能比提交接口新，不能让滞后的提交覆盖本地表。
        if (expected_version is not None and version != expected_version) or gacha_table_data.is_current(version):
            return False, Revision(commit, version)
        logger.info(f"Arknights game tables: downloading {version}, had {gacha_table_data.version}")
        tables = {name: await fetch(client, f"{base}/gamedata/excel/{name}", json_object) for name in TABLES}
        pools = tables[POOL_TABLE].copy()  # 公招校验可能用本地名单替换顶层字段
        valid = _check_recruitment(tables[POOL_TABLE])
        changed = gacha_table_data.replace_tables(tables, version)
        if valid:
            _list_alerted = None
        elif _list_alerted is None:
            _list_alerted = await tell_superusers(BAD_LIST, "Arknights recruit")
        return changed, Revision(commit, version, pools)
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
