"""文件和表里存的还是号码（桥接编的占位编号、早先认出的 QQ 号和群号）；收和发都用平台的编号。搬过来的插件在这里换。

存着的全部换成平台的编号以后，这个文件就没有用了。
"""

from __future__ import annotations

import sys
from typing import Any


def _register() -> Any:
    return sys.modules["plugins.official_bridge"].idmap  # 用到时再取：不依赖插件的加载顺序


def of_group(group: str) -> int:
    """这个群存在哪个号码下。"""
    return _register().group_id(group)


def of_person(person: str) -> int:
    """这个人存在哪个号码下。"""
    return _register().user_id(person)


def group(number: int | str) -> str | None:
    """这个号码是哪个群；机器人不在的群是 None。"""
    return _register().group_openid(int(number))


def person(number: int | str) -> str | None:
    """这个号码是谁；没和官方机器人说过话的号码是 None。"""
    return _register().user_openid(int(number))
