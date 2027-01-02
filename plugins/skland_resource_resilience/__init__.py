"""游戏数据和图片什么时候更新；超级用户的 /资源更新。

数据：明日方舟的数据表（ark_data.py）和终末地的卡池表（plugins/skland_ef_pools）。启动时只读磁盘上的，启动以后
再在后台联网检查：先等检查的话，全部做完前机器人连不上 QQ，而结果几乎总是“已是最新”。磁盘上缺文件或读不出来
（全新部署）时才先等联网检查。之后每天 09:00 检查一次，/资源更新 随时可以检查。

图片（pictures.py）：启动以后只比版本号（一个很小的请求），版本变了才下载；每天清晨那次还按目录树补缺，
版本没变也能补回丢失和零字节的文件。
"""

from __future__ import annotations

import asyncio

from plugins import skland_ef_pools
from plugins.ark_tables import gacha_table_data
from plugins.command_words import alone
from plugins.skland.errors import RequestException
from plugins.skland_pools import ef_gacha_pool_data
from priestess import command, finish, logger
from priestess.app import in_background, on_start, scheduler

from . import ark_data, pictures
from .download import open_client

ARK_UPDATED = "明日方舟数据资源更新成功，版本: {}"
ARK_CURRENT = "明日方舟数据资源已是最新"
ARK_FAILED = "明日方舟数据资源更新失败: {}"
POOLS_UPDATED = "终末地卡池数据更新成功，共 {} 个卡池"
POOLS_CURRENT = "终末地卡池数据已是最新，共 {} 个卡池"
POOLS_FAILED = "终末地卡池数据更新失败: {}"
UPDATING = "数据资源正在更新，请稍后再试"
ROUND_SECONDS = 600  # 一轮图片最多用这么久
CHECK_DELAY = 10  # 启动后多少秒联网检查：等启动的其他步骤做完，机器人连上 QQ

_data = asyncio.Lock()
_images = asyncio.Lock()


async def update_data(
    *, refresh_profiles: bool = True, expected_version: str | None = None,
) -> tuple[list[str], ark_data.Revision | None]:
    """返回两项检查的答复和本轮核实的方舟提交。一项失败不影响另一项。"""
    if _data.locked():
        return [UPDATING], None
    said = []
    revision = None
    async with _data:
        try:
            async with open_client() as client:
                changed, revision = await ark_data.update(client, refresh_profiles, expected_version)
            said.append(ARK_UPDATED.format(gacha_table_data.version) if changed else ARK_CURRENT)
        except RequestException as e:
            logger.warning(f"Arknights data update failed: {e}")
            said.append(ARK_FAILED.format(e))
        try:
            changed = await skland_ef_pools.load()
            said.append((POOLS_UPDATED if changed else POOLS_CURRENT).format(len(ef_gacha_pool_data.pool_table)))
        except RequestException as e:
            logger.warning(f"Endfield pool data update failed: {e}")
            said.append(POOLS_FAILED.format(e))
    logger.info(f"Skland data checked: {'; '.join(said)}")
    return said, revision


async def check_data(refresh_profiles: bool = True, *, expected_version: str | None = None) -> ark_data.Revision | None:
    """后台和定时的数据检查：出错只记日志。"""
    try:
        _, revision = await update_data(refresh_profiles=refresh_profiles, expected_version=expected_version)
        return revision
    except Exception as e:
        logger.warning(f"Skland data check failed: {type(e).__name__}")
        return None


async def renew_data(expected_version: str) -> ark_data.Revision | None:
    """活动日历先看到了新版本：查完再回来。别处正在检查时等它查完，不再查一遍。"""
    if not _data.locked():
        return await check_data(refresh_profiles=False, expected_version=expected_version)
    async with _data:
        return None


async def check_images(repair: bool = False) -> None:
    """repair：版本没变也按目录树补缺；已缓存的图片按目录树的内容编号核对。"""
    if _images.locked():
        return
    async with _images:
        try:
            async with asyncio.timeout(ROUND_SECONDS), open_client() as client:
                await pictures.Round(client).run(repair)
        except Exception as e:  # 后台任务和定时任务的异常没人接
            reason = str(e) if isinstance(e, RequestException) else type(e).__name__
            logger.warning(f"Skland image resource check failed: {reason}")


@on_start
async def _load_at_startup() -> None:
    complete = gacha_table_data.load_local()
    complete = ef_gacha_pool_data.load_local() and complete
    if complete:
        logger.info("Skland data loaded from local cache; the online check runs after startup")
    else:
        logger.info("Skland local data incomplete; checking online before startup")
        await check_data(refresh_profiles=False)
    in_background(_check_after_startup(data=complete), "Skland resources: the check after startup")


async def _check_after_startup(data: bool) -> None:
    """data：数据还没有联网检查过；启动时已经检查过的，只看图片。"""
    await asyncio.sleep(CHECK_DELAY)
    if data:
        await check_data(refresh_profiles=False)
    await check_images()


@command("资源更新", rule=alone, owners_only=True)
async def update_now() -> None:
    said, _ = await update_data()
    await finish("\n".join(said))


scheduler.add_job(check_data, "cron", hour=9, timezone="Asia/Shanghai", id="skland_game_data", misfire_grace_time=3600,
                  replace_existing=True)
scheduler.add_job(check_images, "cron", kwargs={"repair": True}, hour=4, minute=40, timezone="Asia/Shanghai",
                  id="skland_image_resources", misfire_grace_time=3600, replace_existing=True)
