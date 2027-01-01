"""封禁：我不再理会这些人，他们的森空岛账号进封禁名单（谁也不能再绑定），绑着的账号连同角色、抽卡记录
和回响榜、配装里的记录删掉，不写备份，体检留下的备份里也去掉。每天夜里和启动时，把封禁名单上还绑着的账号删掉。

/封禁 @成员|群名片  （超级用户）列出找到的人，回复“确认”或序号后封禁

    erasing.py    删掉封禁的人还绑着的账号，和别处记着的
    commands.py   /封禁
"""

from __future__ import annotations

from loguru import logger

from priestess.app import on_start, scheduler

from . import commands as commands
from .erasing import erase_blocked as erase_blocked


@scheduler.scheduled_job("cron", hour=0, minute=9, id="erase_blocked")  # 赶在通关数据采集之前：它最早 00:10 开始
@on_start
async def _erase_blocked() -> None:
    try:
        await erase_blocked()
    except Exception as e:
        logger.warning(f"Skland blocked: accounts not checked ({type(e).__name__})")
