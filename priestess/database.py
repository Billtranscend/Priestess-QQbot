"""主数据库：表的底子和会话，启动时的核对，和升级。

    class Thing(Model): __tablename__ = "thing"        写在插件的 model.py；改了就在旁边的 migrations/ 里加一个脚本
    async with get_session() as session: ...           用完就关，没有提交的都不算
    await ready()                                       启动时第一件事：库和代码对得上才往下走
    await upgrade(); await downgrade("编号")             把库升到最新，或者退回到一个迁移（deploy/orm_cli.py）

没说用哪个库（use）就是 data/nonebot_plugin_orm/db.sqlite3：位置是早先用的包定的，换了的话，已经部署的机器人打开的就是一个空库。
"""

from __future__ import annotations

import sys
from collections.abc import Callable, Iterable, Iterator
from pathlib import Path
from pprint import pformat
from typing import Any

from alembic.autogenerate import compare_metadata, produce_migrations, render_python_code
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.runtime.environment import EnvironmentContext
from alembic.script import ScriptDirectory
from alembic.util import CommandError
from loguru import logger
from sqlalchemy import URL, Connection, MetaData, event, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine
from sqlalchemy.orm import DeclarativeBase

from .paths import data_dir

BEHIND = "the database is not at the latest migration, run: .venv/bin/python deploy/orm_cli.py upgrade"
NEWER = BEHIND + (". It also names migrations this version does not know ({unknown}): if a newer version has used it, "
                  "take it back with the code of that version first (deploy/orm_cli.py downgrade)")
DIFFERENT = "the tables are not what the models say:\n{found}"


class Model(DeclarativeBase):
    metadata = MetaData(naming_convention={  # 已有的库里就叫这些名字，核对时按名字比
        "ix": "ix_%(column_0_label)s", "uq": "uq_%(table_name)s_%(column_0_name)s",
        "ck": "ck_%(table_name)s_%(constraint_name)s", "pk": "pk_%(table_name)s",
        "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    })


# ── 会话 ──────────────────────────────────────────────────────

_engine: AsyncEngine | None = None


def use(url: str | URL = "", **options: Any) -> AsyncEngine:
    """接下来用这个库。options 照 create_async_engine 的（连接池多大）。"""
    global _engine
    options["hide_parameters"] = True  # 报错的文字里不带参数：那里面有成员的编号和登录凭据
    _engine = create_async_engine(url or f"sqlite+aiosqlite:///{data_dir('nonebot_plugin_orm') / 'db.sqlite3'}", **options)
    return _engine


def engine() -> AsyncEngine:
    return _engine or use()


def get_session(**how: Any) -> AsyncSession:
    """how 照 AsyncSession 的（expire_on_commit、autoflush）。"""
    return AsyncSession(engine(), **how)


# ── 启动 ──────────────────────────────────────────────────────

async def ready() -> None:
    """库的版本、表的样子和代码不一致就抛出：带着错的表跑，会写坏成员的数据。"""
    async with engine().connect() as connection:
        if wrong := await connection.run_sync(_wrong):
            raise RuntimeError(f"Database: {wrong}")
    if engine().dialect.name == "sqlite":
        await _keep_foreign_keys()
    logger.info(f"Database: {engine().dialect.name}, up to date")


def _wrong(connection: Connection) -> str:
    context, scripts = _compared(connection), _scripts()
    if {*scripts.get_heads()} - {*(now := context.get_current_heads())}:
        unknown = _unknown(scripts, now)
        return NEWER.format(unknown=", ".join(unknown)) if unknown else BEHIND
    found = compare_metadata(context, Model.metadata)
    return DIFFERENT.format(found=pformat(found)) if found else ""


async def _keep_foreign_keys() -> None:
    """SQLite 默认不管外键，要每个连接自己打开：解绑时只删账号那一行，它的角色和抽卡记录靠外键跟着删。

    核对完才打开：升级时会重建表，开着的话，删旧表会把挂在它下面的数据一起删光。
    """
    event.listen(engine().sync_engine, "connect", _foreign_keys_on)
    await engine().dispose()  # 之前打开的连接没有外键，不留在池里
    async with engine().connect() as connection:
        if not await connection.scalar(text("PRAGMA foreign_keys")):
            raise RuntimeError("Database: foreign keys cannot be switched on, unbinding would leave records behind")


def _foreign_keys_on(connection: Any, _: Any) -> None:
    cursor = connection.cursor()
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.close()


# ── 升级 ──────────────────────────────────────────────────────

async def upgrade() -> None:
    """把还没跑过的迁移按次序跑完。只在命令行里用：这时外键是关着的。"""
    async with engine().connect() as connection:
        await connection.run_sync(_migrate, lambda scripts, now: scripts._upgrade_revs("heads", now))


async def downgrade(revision: str) -> None:
    """把这个迁移之后的都倒着撤掉：要退回旧版本时，先用新版本的代码做这一步。"""
    async with engine().connect() as connection:
        await connection.run_sync(_migrate, lambda scripts, now: scripts._downgrade_revs(revision, now))


async def differences() -> str:
    """库和模型差在哪，写成迁移脚本 upgrade() 里的那几行；没有差别是空的。"""
    async with engine().connect() as connection:
        return await connection.run_sync(_as_code)


def _migrate(connection: Connection, steps: Callable[[ScriptDirectory, Any], Any]) -> None:
    """没有脚本的那几个编号不管：是别的插件留下的，它的表照旧放着。"""
    scripts = _scripts()
    with EnvironmentContext(Config(), scripts, fn=lambda now, _: steps(scripts, now)) as environment:
        environment.configure(connection=connection, target_metadata=Model.metadata, transactional_ddl=True)
        with environment.begin_transaction():
            # SQLite 默认不为 DDL 开事务，autocommit=False 时却已经开了。以驱动为准，确保索引和版本一起回滚。
            if connection.dialect.name == "sqlite" and not connection.connection.driver_connection.in_transaction:
                connection.exec_driver_sql("BEGIN")
            now = (context := environment.get_context()).get_current_heads()
            if unknown := _unknown(scripts, now):
                if any(branch.isdisjoint(now) for branch in _branches(scripts)):  # 有一支一个编号都没记着：是更新的版本换掉了它
                    raise CommandError(NEWER.format(unknown=", ".join(unknown)))
                logger.warning(f"Database: no script here for {', '.join(unknown)}, the tables of that plugin are left alone")
                context.get_current_heads = lambda: tuple(one for one in now if one not in unknown)
            environment.run_migrations()


def _unknown(scripts: ScriptDirectory, now: Iterable[str]) -> list[str]:
    """库里记着、这里却没有脚本的迁移编号。"""
    return sorted({*now}.difference(*_branches(scripts)))


def _branches(scripts: ScriptDirectory) -> list[set[str]]:
    """每一支的迁移编号。脚本说是自己前身的（PACKAGE_REVISIONS）也算：那是库太旧，不能当成别人的放过去。"""
    return [{one for script in scripts.iterate_revisions(head, "base")
             for one in (script.revision, *getattr(script.module, "PACKAGE_REVISIONS", ()))} for head in scripts.get_heads()]


def _as_code(connection: Connection) -> str:
    steps = produce_migrations(_compared(connection), Model.metadata).upgrade_ops
    return "" if steps is None or steps.is_empty() else render_python_code(steps)


def _compared(connection: Connection) -> MigrationContext:
    """拿来比的只有我们的表：没有模型的那些是别的程序的，或者本机的插件这时没装。"""
    def ours(_: Any, name: str | None, kind: str, in_database: bool, model: Any) -> bool:
        return not (kind == "table" and in_database and model is None)

    return MigrationContext.configure(connection, opts={"include_object": ours})


def _scripts() -> ScriptDirectory:
    return ScriptDirectory(str(Path(__file__).parent), version_locations=sorted({*_migration_folders()}))


def _migration_folders() -> Iterator[str]:
    """每个写了模型的插件，migrations/ 就在 model.py 旁边。"""
    for mapper in Model.registry.mappers:
        if (folder := Path(str(sys.modules[mapper.class_.__module__].__file__)).with_name("migrations")).is_dir():
            yield str(folder)
