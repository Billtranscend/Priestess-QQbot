"""为机器人的 SQLite 数据库打开外键约束。

SQLite 默认忽略外键，除非每个连接都执行 `PRAGMA foreign_keys=ON`。
解绑账号时只删账号这一行，账号下的角色、默认角色和抽卡记录交给 `ON DELETE CASCADE` 删除。
不开这个 pragma，这些行就会留下来；而 SQLite 会复用最大的行 id，之后新绑定的角色可能继承陌生人的抽卡记录。

迁移时反过来，必须关着：迁移会重建表，约束开着时删掉旧表，会把它下面各张表的数据一起级联删光。
所以等 nonebot-plugin-orm 的启动检查做完才打开（检查时会问要不要当场升级）；deploy/orm_cli.py 不启动机器人，一直关着。

在所有用到数据库的插件之前加载：它们的启动钩子跑起来时，外键已经打开。
"""

from __future__ import annotations

import sqlite3

from nonebot import get_driver, logger, require
from nonebot.plugin import PluginMetadata
from sqlalchemy import event, text
from sqlalchemy.engine import Engine

require("nonebot_plugin_orm")  # 它的启动检查在这时登记，排在下面的启动钩子前面
from nonebot_plugin_orm import get_session

__plugin_meta__ = PluginMetadata(
    name="SQLite foreign keys",
    description="为机器人的 SQLite 数据库开启外键约束，解绑时角色与抽卡记录随账号一并删除。",
    usage="无指令，自动生效。",
    type="application",
)

_enforced = False


@event.listens_for(Engine, "connect")
def _enable_foreign_keys(dbapi_connection, connection_record) -> None:
    raw = getattr(dbapi_connection, "driver_connection", dbapi_connection)  # aiosqlite 包着 sqlite3 的连接
    raw = getattr(raw, "_conn", raw)
    if not _enforced or not isinstance(raw, sqlite3.Connection):
        return
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute("PRAGMA foreign_keys=ON")
    finally:
        cursor.close()


@get_driver().on_startup
async def enforce() -> None:
    """从这里起每个新连接都打开外键；打不开就不让机器人启动。"""
    global _enforced
    _enforced = True
    async with get_session() as session:
        if session.bind.dialect.name != "sqlite":
            return
        await session.bind.dispose()  # 在这之前打开的连接没有外键，不留在池里
        enabled = (await session.execute(text("PRAGMA foreign_keys"))).scalar()
    if not enabled:
        raise RuntimeError("SQLite foreign keys could not be enabled; unbinding would leave orphaned records")
    logger.info("SQLite foreign keys: on")
