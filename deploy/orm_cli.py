"""先加载本项目的模型，再调用 nonebot-plugin-orm 自带的命令行。

    .venv/bin/python deploy/orm_cli.py upgrade                                    把数据库升到最新
    .venv/bin/python deploy/orm_cli.py revision -m "说明" --branch-label skland    改了 plugins/skland/model.py：生成迁移

--branch-label 是模型所在插件的名字（skland、members）。
"""

import os
import sys
from contextlib import suppress
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
os.chdir(ROOT)  # .env 和数据目录都以项目根目录为基准
sys.path.insert(0, str(ROOT))

import bot  # noqa: E402, F401
import nonebot_plugin_orm as orm  # noqa: E402
from alembic.util import CommandError  # noqa: E402
from nonebot_plugin_orm.__main__ import main  # noqa: E402

from plugins.members.migrations import fc352174a592_tables as members  # noqa: E402
from plugins.skland.migrations import c8d95f314a62_tables as skland  # noqa: E402

REPLACED = {"nonebot_plugin_skland": skland, "nonebot_plugin_user": members}  # 旧包 -> 接着它的编号往下走的迁移

if __name__ == "__main__":
    # 从旧包换过来的部署，数据目录里还存着它那个和我们同号的迁移。两个都在，以后加的迁移就跑不了
    for package, ours in REPLACED.items():
        for twin in orm._data_dir.glob(f"migrations/{package}/{ours.revision}_*.py"):
            with suppress(OSError):  # 没有权限删，也不妨碍现在有的迁移
                twin.unlink()
    try:
        main()
    except CommandError as error:  # 命令行自己不接这种错误，会甩出一大段堆栈
        # 数据库停在旧包更早的迁移，数据目录里又没有它的脚本：alembic 只会说找不到这个编号
        for ours in REPLACED.values():
            if any(old in str(error) for old in ours.PACKAGE_REVISIONS):
                sys.exit(ours.TOO_OLD)
        sys.exit(str(error))
