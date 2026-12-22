"""森空岛的数据和图片放在哪里。

文件夹叫 nonebot_plugin_skland 是历史原因：每晚的签到结果、下载过的游戏数据和几千张图片都在里面，换名字就要全部重下。
"""

from __future__ import annotations

import nonebot_plugin_localstore as store

FOLDER = "nonebot_plugin_skland"
CACHE_DIR = store.get_cache_dir(FOLDER)
DATA_DIR = store.get_data_dir(FOLDER)
GACHA_DATA_PATH = DATA_DIR / "gamedata" / "excel"  # 明日方舟的数据表，plugins/ark_tables.py 写
