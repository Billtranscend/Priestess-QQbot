"""零点前按签到的顺序和出口先把 token 续上，签到那一轮就只剩签到的请求。"""

from __future__ import annotations

import asyncio
from collections import Counter
from datetime import datetime

from loguru import logger

from ..api import SklandLoginAPI
from ..pace import ExitStopped, paced_by
from ..services.sign import BEIJING
from . import accounts, workers
from .accounts import AccountRead
from .rounds import signing_now
from .workers import AccountQueue

WARM_AT = (23, 30)  # 依赖令牌在每小时 20 分统一失效的规律，不能提前到 23:20 之前。
WARM_UNTIL = (23, 59)  # 为零点签到留出限速余量。
WARM_WORKERS = 20  # 每个出口同时刷新的账号数，刷新慢时也跟得上限速


def warm_seconds(now: datetime) -> float:
    """预热窗口内距收手的秒数。窗口外不刷，延迟到次日的任务也一样。"""
    now = now.replace(tzinfo=BEIJING) if now.tzinfo is None else now.astimezone(BEIJING)
    if (now.hour, now.minute) < WARM_AT:
        return 0.0
    until = now.replace(hour=WARM_UNTIL[0], minute=WARM_UNTIL[1], second=0, microsecond=0)
    return max(0.0, (until - now).total_seconds())


async def _warm_account(account: AccountRead, remaining: float) -> bool | None:
    """只续期 token，返回是否保存成功。排队期间已解绑的账号返回 None，跳过不计。"""
    if account is None:
        return None
    if isinstance(account, type):
        return False
    # 限速和拦截后的重试也可能跨过截止时间。已经刷到的令牌仍要存完。
    async with asyncio.timeout(remaining):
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
    from . import sign_under_way  # 包初始化时还在登记预热和补签。

    stats: Counter[str] = Counter(refreshed=0, failed=0, left=0)
    try:
        loop = asyncio.get_running_loop()
        started = loop.time()
        deadline = started + warm_seconds(datetime.now(BEIJING))
        todo, _, _ = await accounts.accounts_to_sign()
        if loop.time() >= deadline or sign_under_way():
            stats["left"] = len(todo)
            return stats
        live, _ = await workers.live_exits()
        if not signing_now.locked():  # 不能清掉正在跑的 /全体签到 的统计和降速
            for route in live:
                route.pace.reset()
        queues = workers.exit_queues(todo, live)
        sizes = [len(queue.indices) for queue in queues.values()]

        async def consume(queue: AccountQueue) -> None:
            pace = paced_by.get()
            while queue.indices and loop.time() < deadline and not signing_now.locked() and not pace.stuck:
                if not queue.ready:
                    await queue.fill(todo)
                    continue  # 读完再检查截止时间和签到锁。
                account_id = todo[queue.indices.popleft()]
                try:
                    saved = await _warm_account(queue.ready.pop(account_id), deadline - loop.time())
                except (ExitStopped, TimeoutError):
                    stats["left"] += 1
                    break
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
    except Exception as e:
        logger.warning(f"Token warm-up: stopped ({type(e).__name__})")
    return stats
