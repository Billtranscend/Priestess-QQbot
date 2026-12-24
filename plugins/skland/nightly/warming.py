"""零点前按签到的顺序和出口先把 token 续上，签到那一轮就只剩签到的请求。"""

from __future__ import annotations

import asyncio
from collections import Counter
from datetime import datetime, timedelta

from loguru import logger
from nonebot.exception import MatcherException

from ..api import SklandLoginAPI
from ..pace import BLOCK_SECONDS, ExitStopped, paced_by
from ..services.sign import BEIJING
from . import accounts, workers
from .accounts import AccountRead
from .rounds import signing_now
from .workers import API_PER_MINUTE, AccountQueue

WARM_UNTIL = (0, 4)
WARM_WORKERS = 20  # 每个出口同时刷新的账号数，刷新慢时也跟得上限速
WARM_SLACK = 1.5  # 按名义用时的一倍半再加一次拦截的时长提前开始：森空岛在零点前变慢、中途被拦一次也刷得完


def _warm_plan(now: datetime, count: int) -> tuple[float, float]:
    """返回开始前的等待秒数和距收手的秒数。无时区的时间按北京时间算。"""
    now = now.replace(tzinfo=BEIJING) if now.tzinfo is None else now.astimezone(BEIJING)
    until = now.replace(hour=WARM_UNTIL[0], minute=WARM_UNTIL[1], second=0, microsecond=0)
    if until <= now:
        until += timedelta(days=1)
    remaining = (until - now).total_seconds()
    # token 实测能用 40 分钟出头。预刷新和签到按同样的顺序、同样的限速走，WARM_AT 刷的到签到时约 35 分钟；
    # 账号少、用不满这段时间时晚一点再刷。
    # 各出口同时刷新，count 取账号最多的那个出口的账号数。
    lead = count * 60 / API_PER_MINUTE * WARM_SLACK + BLOCK_SECONDS
    return max(0.0, remaining - lead), remaining


async def _warm_account(account: AccountRead) -> bool | None:
    """只续期 token，返回是否保存成功。排队期间已解绑的账号返回 None，跳过不计。"""
    if account is None:
        return None
    if isinstance(account, type):
        return False
    token = await SklandLoginAPI.refresh_token(account.cred)
    if not isinstance(token, str) or not token:
        return False
    if token == account.cred_token:
        return True
    before = account.cred, account.cred_token
    account.cred_token = token
    return await accounts.store_refresh(account, before, "Token warm-up")


async def warm_tokens() -> Counter[str]:
    """在签到前按签到顺序预刷新，来不及的留给签到轮。"""
    stats: Counter[str] = Counter(refreshed=0, failed=0, left=0)
    try:
        loop = asyncio.get_running_loop()
        started = loop.time()
        todo, _, _ = await accounts.accounts_to_sign()
        live, _ = await workers.live_exits()
        if not signing_now.locked():  # 不能清掉正在跑的 /全体签到 的统计和降速
            for route in live:
                route.pace.reset()
        queues = workers.exit_queues(todo, live)
        sizes = [len(queue.indices) for queue in queues.values()]
        wait, remaining = _warm_plan(datetime.now(BEIJING), max(sizes))
        deadline = loop.time() + remaining
        if todo and wait and not signing_now.locked():
            await asyncio.sleep(wait)

        async def consume(queue: AccountQueue) -> None:
            pace = paced_by.get()
            while queue.indices and loop.time() < deadline and not signing_now.locked() and not pace.stuck:
                if not queue.ready:
                    await queue.fill(todo)
                    continue  # 读完再检查截止时间和签到锁。
                account_id = todo[queue.indices.popleft()]
                try:
                    saved = await _warm_account(queue.ready.pop(account_id))
                except ExitStopped:
                    stats["left"] += 1
                    break
                except MatcherException:
                    raise
                except Exception:
                    saved = False
                if saved is not None:
                    stats["refreshed" if saved else "failed"] += 1

        await workers.run_workers(queues, WARM_WORKERS, consume)
        stats["left"] += sum(len(queue.indices) for queue in queues.values())
        blocks = sum(route.pace.blocks for route in live)
        logger.info(
            f"Token warm-up: {stats['refreshed']} refreshed, {stats['failed']} not refreshed, "
            f"{stats['left']} left for the sign round, {blocks} block(s), {loop.time() - started:.0f} s"
            f"{workers.exit_suffix(sizes)}"
        )
    except MatcherException:
        raise
    except Exception as e:
        logger.warning(f"Token warm-up: stopped ({type(e).__name__})")
    return stats
