"""每晚签到：23:30 起先续 token，零点一过一轮签完两款游戏，按批读取账号，每个账号刷了凭证就单独保存。

/全体签到 也用这一轮；成员自己的 /zmd签到、绑定之后的那次用 sign_accounts。超级用户自己的账号在零点那轮
说登录已过期时私聊告诉他一次，重新签上之前不再说。

    accounts.py   要处理哪些账号，读凭证和角色，存回刷新过的凭证
    workers.py    账号分给各个出口，每个出口的限速器和队列
    signing.py    签一个账号
    rounds.py     一整轮，和出错的重签一遍
    notices.py    私聊超级用户的几句话
    warming.py    零点前的预刷新
"""

from __future__ import annotations

from datetime import datetime, time, timedelta

from loguru import logger

from priestess.app import on_start, scheduler

from ..services import sign
from ..services.sign import BEIJING
from .rounds import SIGN_GAMES as SIGN_GAMES
from .rounds import run_daily_sign as run_daily_sign
from .rounds import signing_now
from .signing import sign_accounts as sign_accounts
from .warming import WARM_AT, warm_seconds
from .warming import warm_tokens as warm_tokens

SIGN_AT = time(0, 0, 30)  # 森空岛零点换日；晚半分钟：那边的钟慢一点时，零点整签的会算在昨天头上
CATCH_UP_AFTER = 60  # 启动后多少秒补签，等机器人先连上 QQ
CATCH_UP = "skland_sign_catch_up"
WARM_AFTER_START = 20

scheduler.add_job(run_daily_sign, "cron", kwargs={"tell": True}, hour=SIGN_AT.hour, minute=SIGN_AT.minute, second=SIGN_AT.second,
                  timezone="Asia/Shanghai", id="skland_nightly_sign", misfire_grace_time=1800, replace_existing=True)
scheduler.add_job(warm_tokens, "cron", hour=WARM_AT[0], minute=WARM_AT[1], timezone="Asia/Shanghai",
                  id="skland_token_warmup", misfire_grace_time=300, replace_existing=True)


def _sign_missed(now: datetime) -> bool:
    """今天该签的那一轮没有写完结果：到点时机器人没在运行，或签到中途停了。"""
    due = datetime.combine(now.astimezone(BEIJING), SIGN_AT, BEIJING)
    results = [sign.results_file(game) for game in SIGN_GAMES]
    return now >= due and any(not path.exists() or path.stat().st_mtime < due.timestamp() for path in results)


@on_start
async def _catch_up_sign() -> None:
    """定时任务只记在内存里，错过了不会自己补。已经签上的角色再签一次没有影响。"""
    now = datetime.now(BEIJING)
    if _sign_missed(now):
        logger.warning("Nightly sign-in: today's round is missing or unfinished, starting it now")
        scheduler.add_job(run_daily_sign, "date", kwargs={"tell": True}, run_date=now + timedelta(seconds=CATCH_UP_AFTER),
                          id=CATCH_UP, replace_existing=True)
    elif warm_seconds(now) and not sign_under_way():
        scheduler.add_job(warm_tokens, "date", run_date=now + timedelta(seconds=WARM_AFTER_START),
                          id="skland_token_warmup_catch_up", replace_existing=True)


def sign_under_way() -> bool:
    """签到那一轮正在签，或者启动后的补签已经排上。每晚的抽卡同步等它签完：两边各限各的速，一起问会超过防火墙的数。"""
    return signing_now.locked() or scheduler.get_job(CATCH_UP) is not None
