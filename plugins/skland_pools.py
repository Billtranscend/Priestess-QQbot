"""终末地的卡池表、游戏里卡池页的接口，和抽卡记录页的脚本里写着的规则。

这是普通模块（不是插件）：两样都由 skland_ef_pools 更新，别处只查。
"""

from __future__ import annotations

import json
from functools import cache
from typing import Any

from loguru import logger
from pydantic import BaseModel, Field

from plugins.skland.config import DATA_DIR
from plugins.skland.schemas.ef_gacha import RECORD_KINDS, EfGachaContentPool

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


RECORD_PAGE_FILE = DATA_DIR / "endfield" / "RecordPage.json"


class RecordPage(BaseModel):
    """游戏里抽卡记录那个网页的脚本里写着的；默认值是还没读到过时用的。"""

    script: str = ""  # 读过的脚本的地址
    kinds: dict[str, str] = Field(default_factory=lambda: dict(RECORD_KINDS))  # 角色卡池的种类 -> 问记录时的写法
    background: str = "https://web.hycdn.cn/endfield/webview/_gacha/assets/img/weapon-banner-background.108fcc.png"  # 武器池横幅的底图
    numbers: dict[str, str] = Field(default_factory=dict)  # 概率和保底的次数
    rules: dict[str, str] = Field(default_factory=dict)  # 说明概率和保底的几段话
    untold: str = ""  # 还没能告诉超级用户的话

    @property
    def up_rate(self) -> float:
        """角色池出六星时，是当期 UP 的概率。"""
        return float(self.numbers.get("CHAR_UP_RATE_6", "50%").rstrip("%")) / 100


@cache
def record_page() -> RecordPage:
    """最近一次读到的；skland_ef_pools/official_page.py 存了新的以后清掉缓存。"""
    try:
        return RecordPage.model_validate_json(RECORD_PAGE_FILE.read_bytes())
    except FileNotFoundError:
        return RecordPage()
    except (OSError, ValueError) as e:
        logger.warning(f"Endfield record page notes not usable: {type(e).__name__}")
        return RecordPage()
