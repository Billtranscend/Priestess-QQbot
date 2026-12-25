"""日志：一行一件事，写到标准输出，由 systemd 收着。

每行的样子不能改：deploy/restart_when_idle.py 靠它们知道谁在办什么。出错时只记调用栈，不记变量的值：那里面有成员的编号和登录凭据。
"""

from __future__ import annotations

import logging
import sys

from loguru import logger

FORMAT = "<g>{time:MM-DD HH:mm:ss}</g> [<lvl>{level}</lvl>] <c><u>{name}</u></c> | {message}"
STANDARD = {logging.DEBUG, logging.INFO, logging.WARNING, logging.ERROR, logging.CRITICAL}  # loguru 也叫这几个名字


class _Forwarded(logging.Handler):
    """别的库经标准库的 logging 记的，也写成我们这样的一行。"""

    def emit(self, record: logging.LogRecord) -> None:
        try:
            level = record.levelname if record.levelno in STANDARD else record.levelno
            logger.patch(lambda line: line.update(name=record.name)).opt(exception=record.exc_info).log(level, record.getMessage())
        except Exception:  # 别的库写错了自己的日志，不能连累正在做的事
            self.handleError(record)


def set_up(level: str | int = "INFO") -> None:
    logger.remove()
    logger.add(sys.stdout, level=level, format=FORMAT, diagnose=False)
    logging.basicConfig(handlers=[_Forwarded()], level=logging.WARNING, force=True)
