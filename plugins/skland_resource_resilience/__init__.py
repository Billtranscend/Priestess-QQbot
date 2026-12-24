"""游戏数据和图片什么时候更新；超级用户的 /资源更新。

数据：明日方舟的数据表（ark_data.py）和终末地的卡池表（plugins/skland_ef_pools）。启动时只读磁盘上的，启动完成（ready）
后再在后台联网检查：先等检查的话，全部做完前机器人连不上 QQ，而结果几乎总是“已是最新”。磁盘上缺文件或读不出来
（全新部署）时才先等联网检查。之后每天 09:00 检查一次，/资源更新 随时可以检查。

图片（pictures.py）：启动完成后只比版本号（一个很小的请求），版本变了才下载；每天清晨那次还按目录树补缺，
版本没变也能补回丢失和零字节的文件。
"""

from __future__ import annotations

import asyncio

from nonebot import get_driver, logger, on_command, require
from nonebot.exception import MatcherException
from nonebot.permission import SUPERUSER
from nonebot.plugin import PluginMetadata

require("nonebot_plugin_apscheduler")
require("plugins.skland")
require("plugins.skland_ef_pools")

from nonebot_plugin_apscheduler import scheduler  # noqa: E402

from plugins import skland_ef_pools  # noqa: E402
from plugins.ark_tables import gacha_table_data  # noqa: E402
from plugins.skland.errors import RequestException  # noqa: E402
from plugins.skland_pools import ef_gacha_pool_data  # noqa: E402
from plugins.strict_command import alone  # noqa: E402

from . import ark_data, pictures  # noqa: E402
from .download import open_client  # noqa: E402

__plugin_meta__ = PluginMetadata(
    name="Skland resource resilience",
    description="游戏数据和图片资源：启动时先用本地的，之后在后台检查更新。",
    usage="超级用户：/资源更新 立即检查游戏数据。",
    type="application",
)

ARK_UPDATED = "明日方舟数据资源更新成功，版本: {}"
ARK_CURRENT = "明日方舟数据资源已是最新"
ARK_FAILED = "明日方舟数据资源更新失败: {}"
POOLS_UPDATED = "终末地卡池数据更新成功，共 {} 个卡池"
POOLS_CURRENT = "终末地卡池数据已是最新，共 {} 个卡池"
POOLS_FAILED = "终末地卡池数据更新失败: {}"
UPDATING = "数据资源正在更新，请稍后再试"
ROUND_SECONDS = 600  # 一轮图片最多用这么久

_data_checked = False  # 启动时已经联网检查过数据，启动完成后只补图片
_tasks: set[asyncio.Task] = set()
_data = asyncio.Lock()
_images = asyncio.Lock()


async def update_data(*, refresh_profiles: bool = True) -> list[str]:
    """联网检查两项数据，返回各自的结果；一项失败不影响另一项。正在检查时只回一句。"""
    if _data.locked():
        return [UPDATING]
    said = []
    async with _data:
        try:
            async with open_client() as client:
                changed = await ark_data.update(client, refresh_profiles)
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
    return said


async def check_data(refresh_profiles: bool = True) -> None:
    """后台和定时的数据检查：出错只记日志。"""
    try:
        await update_data(refresh_profiles=refresh_profiles)
    except MatcherException:
        raise
    except Exception as e:
        logger.warning(f"Skland data check failed: {type(e).__name__}")


async def renew_data() -> None:
    """活动日历先看到了新版本：查完再回来。别处正在检查时等它查完，不再查一遍。"""
    if not _data.locked():
        return await check_data(refresh_profiles=False)
    async with _data:
        pass


async def check_images(repair: bool = False) -> None:
    """repair：版本没变也按目录树补缺；已有的图片两种情况都不重下。"""
    if _images.locked():
        return
    async with _images:
        try:
            async with asyncio.timeout(ROUND_SECONDS), open_client() as client:
                await pictures.Round(client).run(repair)
        except MatcherException:
            raise
        except Exception as e:  # 后台任务和定时任务的异常没人接
            reason = str(e) if isinstance(e, RequestException) else type(e).__name__
            logger.warning(f"Skland image resource check failed: {reason}")


async def _load_at_startup() -> None:
    global _data_checked
    complete = gacha_table_data.load_local()
    if ef_gacha_pool_data.load_local() and complete:
        logger.info("Skland data loaded from local cache; the online check runs after startup")
        return
    logger.info("Skland local data incomplete; checking online before startup")
    await check_data(refresh_profiles=False)
    _data_checked = True


async def _check_after_startup() -> None:
    async def check() -> None:
        if not _data_checked:
            await check_data(refresh_profiles=False)
        await check_images()

    task = asyncio.get_running_loop().create_task(check())
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


update_command = on_command("资源更新", rule=alone, permission=SUPERUSER, priority=5, block=True)


@update_command.handle()
async def _() -> None:
    await update_command.finish("\n".join(await update_data()))


_driver = get_driver()
_driver.on_startup(_load_at_startup)
_driver._lifespan.on_ready(_check_after_startup)  # driver 没有公开的 on_ready
scheduler.add_job(check_data, "cron", hour=9, timezone="Asia/Shanghai", id="skland_game_data", misfire_grace_time=3600,
                  replace_existing=True)
scheduler.add_job(check_images, "cron", kwargs={"repair": True}, hour=4, minute=40, timezone="Asia/Shanghai",
                  id="skland_image_resources", misfire_grace_time=3600, replace_existing=True)
