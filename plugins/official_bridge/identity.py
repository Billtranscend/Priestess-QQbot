"""官方机器人认识谁：plugins/skland_away 和 plugins/endfield_guide/echoes.py 按它判断一个号是不是这里的成员。"""

from __future__ import annotations

from .idmap import USER_BASE
from .state import idmap


def recognised(number: str | int) -> bool:
    """这个号是否是官方机器人认识的成员：以占位编号服务的成员，或已关联 OpenID 的 QQ 号。"""
    if not str(number).isdigit():
        return False
    row = idmap.user(int(number))
    return row is not None and (int(number) >= USER_BASE or bool(row["linked"]))
