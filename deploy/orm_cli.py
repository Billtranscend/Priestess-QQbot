"""升级数据库，机器人停着的时候用。

    .venv/bin/python deploy/orm_cli.py upgrade            升到最新
    .venv/bin/python deploy/orm_cli.py downgrade 编号      撤掉这个迁移之后的：退回旧版本之前，先用新版本的代码做
    .venv/bin/python deploy/orm_cli.py differences        改了 model.py 以后：新迁移的 upgrade() 里该写的几行
"""

import asyncio
import importlib
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
os.chdir(ROOT)  # .env 和数据目录都以项目根目录为基准
sys.path.insert(0, str(ROOT))

from alembic.util import CommandError  # noqa: E402

from plugins.members.migrations import fc352174a592_tables as members  # noqa: E402
from plugins.skland.migrations import c8d95f314a62_tables as skland  # noqa: E402
from priestess import app, database, settings  # noqa: E402


async def main(what: str, *revision: str) -> None:
    match what, revision:
        case "upgrade", ():
            await database.upgrade()
            print("The database is at the latest migration.")
        case "downgrade", (to,):
            await database.downgrade(to)
            print(f"The database is at {to}.")
        case "differences", ():
            print(await database.differences() or "The tables are what the models say.")
        case _:
            sys.exit(__doc__)


if __name__ == "__main__":
    app.put_together(settings.read())
    for model in sorted([*ROOT.glob("plugins/*/model.py"), *ROOT.glob("local_plugins/*/model.py")]):
        importlib.import_module(".".join(model.relative_to(ROOT).with_suffix("").parts))
    try:
        asyncio.run(main(*sys.argv[1:] or [""]))
    except CommandError as error:
        # 数据库还停在早先用的包更早的迁移：alembic 只会说找不到这个编号
        too_old = (ours.TOO_OLD for ours in (members, skland) if any(old in str(error) for old in ours.PACKAGE_REVISIONS))
        sys.exit(next(too_old, str(error)))
