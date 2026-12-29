"""终末地账号里的全部武器（森空岛配队工具 endfield/team/user-game-data 的回答）。角色卡上只有装在干员身上的。"""

from __future__ import annotations

from pydantic import BaseModel


class OwnedWeapon(BaseModel):
    owned: bool = False


class Arsenal(BaseModel):
    userWeapons: dict[str, OwnedWeapon]  # 森空岛自己的武器编号 → 有没有
