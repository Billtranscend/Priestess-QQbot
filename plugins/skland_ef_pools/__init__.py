"""终末地的卡池表（plugins/skland_pools.py）由 AKEData 解包数据生成，新卡池往往开放前几天就认得出来。

endfield_wiki 跟随 AKEData，在索引里构建 `gacha_pools`。这里的卡池表就是把它叠加在磁盘上保存的那份之上（同一个文件，
所以游戏从自己表里去掉的卡池仍然认识）：名称、类型、UP 和阵容以 AKEData 为准，只有文件里才有的东西（横幅图、额外字段）
保留。横幅图不在游戏的表里：没有图的卡池会去游戏的公开卡池页面查，最多每 ART_RETRY 秒查一次（页面不认识这个卡池、
也就是还没开放时为 UNKNOWN_RETRY）。页面正常回答却没有横幅的（例如武器池只有 up6_banner 那张武器图）连同 up6_banner
存进表里，并记下当时 wiki 索引的版本（CHECKED）：重启后也记得，资料库出了新版本才再问一次，那时真有新图也能补上。
页面不认识已经结束的卡池，它们的图只有存过的表里才有，所以随代码带一份（banners.json），给表里还没有图的卡池用；
其中早期的地址来自 GitHub 上的 FrostN0v0/EndfieldGachaPoolTable。

启动完成后、每天早上和 /资源更新 时由 skland_resource_resilience 调用 load（本地缓存不全时在启动过程中）；
之后每 REFRESH_MINUTES 分钟，在 wiki 索引有变化或缺图时刷新。全新部署要等 endfield_wiki 收录完第一次才有索引：那几分钟
卡池表是空的，抽卡记录照样能看（逐个问游戏的卡池页），欧非榜会说卡池数据还在加载。
"""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path

import httpx
from nonebot import logger, require
from nonebot.plugin import PluginMetadata

require("nonebot_plugin_apscheduler")
require("plugins.skland")
require("plugins.endfield_wiki")

from nonebot_plugin_apscheduler import scheduler

from plugins import endfield_wiki
from plugins.shared import write_json
from plugins.skland.errors import RequestException
from plugins.skland_pools import POOL_CONTENT_URL, ef_gacha_pool_data

__plugin_meta__ = PluginMetadata(
    name="Skland Endfield pools",
    description="终末地卡池表由 AKEData 解包数据生成，新卡池在数据解包后即可识别。",
    usage="无指令，自动生效。",
    type="application",
)

ART_FIELDS = ("up6_image", "rotate_image")
BANNER = "up6_banner"  # 武器自身的图（透明底），不是横幅
SHIPPED_ART = Path(__file__).with_name("banners.json")  # 卡池 id -> 上面三样图里有的
CHECKED = "art_checked"  # 卡池页正常回答但确实没有横幅时，当时 wiki 索引的版本
ART_RETRY = 3600
UNKNOWN_RETRY = 6 * 3600
POOL_UNKNOWN = 40402  # 卡池页面对它不显示的卡池给出的回答
REFRESH_MINUTES = 10
ART_LIMIT = 600  # 秒：一轮要图的上限；httpx 的超时管不住一点一点发数据的服务器
NO_INDEX = "终末地资料库还没有建好，建好后我会自动补上"

_lock = asyncio.Lock()
_next_ask: dict[str, float] = {}  # 卡池 id -> 什么时候可以再去要它的图
_seen: dict = {"index": None, "version": ""}  # 上次构建卡池表时 wiki 索引的 mtime 和版本


def _read(path) -> dict:
    try:
        data = json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _index_mtime() -> float | None:
    try:
        return endfield_wiki.INDEX_FILE.stat().st_mtime
    except OSError:
        return None


def _without_art(pools: dict, version: str) -> list[str]:
    """该去卡池页要图的卡池：没有横幅、这个索引版本里还没确认过、也没在等下一次重试。"""
    now = time.time()
    return [
        p for p, entry in sorted(pools.items())
        if not any(entry.get(f) for f in ART_FIELDS) and entry.get(CHECKED) != version and _next_ask.get(p, 0) <= now
    ]


def _add_shipped_art(pools: dict) -> None:
    """表里还没有图的卡池先用随代码带的；已经有的不动。"""
    for pool_id, art in _read(SHIPPED_ART).items():
        entry = pools.get(pool_id)
        if entry is not None and not any(entry.get(f) for f in ART_FIELDS):
            entry.update({f: url for f, url in art.items() if not entry.get(f)})


async def _add_art(pools: dict, version: str) -> None:
    async with httpx.AsyncClient(timeout=20) as client:
        for pool_id in _without_art(pools, version):
            _next_ask[pool_id] = time.time() + ART_RETRY
            try:
                response = await client.get(
                    POOL_CONTENT_URL, params={"lang": "zh-cn", "pool_id": pool_id, "server_id": "1"})
                answer = response.json()
            except (httpx.HTTPError, ValueError) as e:
                logger.warning(f"Endfield pool art not fetched: {type(e).__name__}")
                continue
            if not isinstance(answer, dict):  # 不是预期的回答：这个池的图下次再取
                continue
            if answer.get("code") == POOL_UNKNOWN:
                _next_ask[pool_id] = time.time() + UNKNOWN_RETRY
            page = (answer.get("data") or {}).get("pool") or {}
            found = {f: page[f] for f in (*ART_FIELDS, BANNER)
                     if isinstance(page.get(f), str) and page[f].startswith("https://")}
            pools[pool_id].update(found)
            if not answer.get("code") and page and not any(f in found for f in ART_FIELDS):
                pools[pool_id][CHECKED] = version  # 卡池页认识它，就是没有横幅：同一版本内不必每小时、每次重启再问


def _write(path, pools: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    write_json(path, pools, ensure_ascii=False, separators=(",", ":"))


async def refresh() -> bool:
    """用 wiki 索引和文件重建卡池表；文件有变化时返回 True。"""
    async with _lock:
        path = ef_gacha_pool_data.path
        mtime = _index_mtime()
        index = endfield_wiki._index() or {}  # 和资料库查询共用同一份按修改时间缓存的索引
        version = index.get("version", "")
        built = index.get("gacha_pools") or {}
        old = _read(path)
        pools = {pool_id: dict(entry) for pool_id, entry in old.items() if isinstance(entry, dict)}
        for pool_id, entry in built.items():
            pools[pool_id] = {**pools.get(pool_id, {}), **entry}
        for pool_id, entry in pools.items():  # 没有名字的一行会让整张表读不出来：先用 id 代替
            if not entry.get("pool_name"):
                entry["pool_name"] = pool_id
        _add_shipped_art(pools)
        try:
            async with asyncio.timeout(ART_LIMIT):
                await _add_art(pools, version)
        except TimeoutError:  # 图以后再要，新卡池先进表
            logger.warning(f"Endfield pool art not finished in {ART_LIMIT}s, the table is updated without the rest")
        parsed = ef_gacha_pool_data.parse(pools)  # 表坏了会抛 ValueError：保留已加载的那份
        changed = pools != old
        if changed:
            _write(path, pools)
            new = sorted(set(pools) - set(old))
            logger.info(f"Endfield pool table: {len(pools)} pools" + (f", new {', '.join(new)}" if new else ""))
        ef_gacha_pool_data.pool_table = parsed
        _seen.update(index=mtime, version=version)
        return changed


async def load() -> bool:
    """更新卡池表，有变化时返回 True。更新不了时抛 RequestException，已加载的表照用。"""
    if not (endfield_wiki._index() or {}).get("gacha_pools") and not _read(ef_gacha_pool_data.path):
        raise RequestException(NO_INDEX)
    try:
        return await refresh()
    except Exception as e:
        raise RequestException(type(e).__name__) from e


@scheduler.scheduled_job("interval", minutes=REFRESH_MINUTES, id="skland_ef_pools_refresh", max_instances=1,
                         coalesce=True)
async def _refresh_when_needed() -> None:
    if _index_mtime() == _seen["index"] and not _without_art(_read(ef_gacha_pool_data.path), _seen["version"]):
        return
    try:
        await refresh()
    except (OSError, ValueError, TypeError) as e:
        logger.warning(f"Endfield pool table not refreshed: {type(e).__name__}")
