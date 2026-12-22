"""终末地的卡池表和游戏里卡池页的接口。这是普通模块（不是插件）：表由 skland_ef_pools 更新，别处只查。"""

from __future__ import annotations

import json
from typing import Any

from nonebot import logger

from plugins.skland.config import DATA_DIR
from plugins.skland.schemas.ef_gacha import EfGachaContentPool

# 游戏内卡池页用的内容接口（公开，无需登录）：skland_ef_pools、skland_ef_theme、game_calendar 都从这里取卡池图
POOL_CONTENT_URL = "https://ef-webview.hypergryph.com/api/content"


class PoolTable:
    """卡池 id -> 名称、类型、UP 和阵容。全新部署的头几分钟是空的，查的人都要应付得来。"""

    def __init__(self) -> None:
        self.path = DATA_DIR / "endfield" / "GachaPoolTable.json"
        self.pool_table: dict[str, EfGachaContentPool] = {}

    @staticmethod
    def parse(raw: Any) -> dict[str, EfGachaContentPool]:
        """空的、有卡池没名字的都不是能用的表，抛 ValueError。"""
        if not isinstance(raw, dict) or not raw:
            raise ValueError("no pools")
        if any(not isinstance(pool, dict) or not pool.get("pool_name") for pool in raw.values()):
            raise ValueError("pools without a name")
        return {pool_id: EfGachaContentPool(**pool) for pool_id, pool in raw.items()}

    def load_local(self) -> bool:
        """启动时读磁盘上的表；没有或者读不出来时返回 False。"""
        try:
            self.pool_table = self.parse(json.loads(self.path.read_bytes()))
        except (OSError, ValueError, TypeError) as e:
            logger.warning(f"Endfield pool table not usable: {type(e).__name__}")
            return False
        return True

    def get_pool(self, pool_id: str) -> EfGachaContentPool | None:
        return self.pool_table.get(pool_id)


ef_gacha_pool_data = PoolTable()
