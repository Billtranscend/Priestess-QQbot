"""一轮签到：各出口同时签，出错的最后重签一遍，写下结果和日志。"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from itertools import batched

from loguru import logger
from nonebot.exception import MatcherException

from ..errors import says_expired
from ..pace import Pace, paced_by
from ..schemas.sign import SignCacheEntry
from ..services import sign
from . import accounts, notices, signing, workers
from .signing import SignWork
from .workers import AccountQueue

SIGN_WORKERS = 20  # 每个出口同时签到的账号数；请求速度由 API_PER_MINUTE 封顶，账号多不会更快被拦
SIGN_GAMES = ("arknights", "endfield")
signing_now = asyncio.Lock()  # 同一时间只有一轮签到


@dataclass
class SignRound:
    """一轮签到的结果（/全体签到 据此回一条）：各游戏的签到条目（和签到缓存里的一样），没签的账号数，出错的次数。"""

    entries: dict[str, list] = field(default_factory=dict)
    paused: int = 0  # 疑似已离开的成员的账号
    broken: int = 0  # 一个角色或整个账号出错没签成


@dataclass
class SignBatch:
    """一遍的结果和分配情况，paces 在同一轮的两遍之间共享。"""

    signed: list[dict[str, list]]
    work: list[SignWork]
    sizes: list[int]
    down: int
    paces: set[Pace]


async def run_daily_sign(*games: str, tell: bool = False) -> SignRound:
    """每晚签到（/全体签到 也用它），不指定游戏时两款一轮签完。

    预刷新和签到都按账号 id 分配出口，每个出口最多 SIGN_WORKERS 个账号同时签，等网络时不占数据库连接，
    先方舟后终末地，第二款游戏用第一款签到时刚刷新的 token，同一个账号不会被两轮同时刷新；处理完一个账号就保存。
    每个出口用自己的 Pace 限制包括刷新在内的 /api/v1 请求，出错或因登录过期以外的原因失败的账号最后重签一遍。
    疑似已离开的成员不签。
    结果按账号原来的顺序分别写进各游戏的签到缓存（/全体签到详情 照这个顺序列出）。
    tell 为真时（00:05 的定时任务），超级用户自己的账号说登录已过期，就私聊告诉他（见 notices.py）。
    """
    games = games or SIGN_GAMES
    async with signing_now:  # /全体签到 赶上每晚那一轮：等它签完再签（都是“请勿重复签到”），同一个账号不会被两轮同时刷新
        return await _sign_round(games, tell)


async def _sign_batch(
    todo: list[int], games: tuple[str, ...], *, paces: set[Pace] | None = None,
    retry: list[set[int] | None] | None = None,
) -> SignBatch:
    """每遍都重新探测，首遍途中掉线或一直被拦的出口上的账号重签时改走可用出口。"""
    live, down = await workers.live_exits()
    # 两遍的出口可能不同，每个限速器只在本轮第一次用到时清统计。
    if paces is None:
        paces = set()
    for route in live:
        if route.pace not in paces:
            route.pace.reset()
            paces.add(route.pace)
    signed: list[dict[str, list]] = [{} for _ in todo]
    work = [SignWork() for _ in todo]

    async def consume(queue: AccountQueue) -> None:
        pace = paced_by.get()
        while queue.indices and not pace.stuck:
            if not queue.ready:
                await queue.fill(todo, games, retry)
                continue  # 等数据库期间出口可能已停用。
            index = queue.indices.popleft()
            if retry is not None:
                work[index] = SignWork(pending=retry[index])
            job = work[index]
            signed[index] = await signing.sign_games(queue.ready.pop(todo[index]), games, job)
            if retry is not None and job.missed and not job.attempted:
                # 已领取但还在等首个请求的账号也可以换出口，不重复已发出的补签。
                retry[index] = job.pending
                queue.indices.appendleft(index)

    left = list(range(len(todo)))
    sizes: list[int] = []
    while True:
        live = [route for route in live if not route.pace.stuck]
        if not live:
            break
        queues = workers.exit_queues(todo, live, left)
        if not sizes:
            sizes = [len(queue.indices) for queue in queues.values()]
        await workers.run_workers(queues, SIGN_WORKERS, consume)
        left = [index for queue in queues.values() for index in queue.indices]
        if retry is None or not left:
            break
    if left:
        logger.warning(f"Nightly sign-in: an exit kept being blocked, {len(left)} account(s) not reached in this pass")
    return SignBatch(signed, work, sizes, down, paces)


def _other_failures(signed: dict[str, list]) -> int:
    """登录过期以外的失败才重签，也才计入拦截提醒。"""
    return sum(signing.retryable(entry) for entries in signed.values() for entry in entries)


def _merge_sign_entries(first: list[SignCacheEntry], second: list[SignCacheEntry]) -> list[SignCacheEntry]:
    """合并一个账号一款游戏的两遍结果，保留首遍奖励和角色顺序，补签才有的角色排在后面。"""
    merged = {entry["character_id"]: entry for entry in first}
    for entry in second:
        key = entry["character_id"]
        if key not in merged or (entry["result"] != signing.NOT_SIGNED and sign.sign_failed(merged[key]["result"])):
            merged[key] = entry
    return list(merged.values())


def _sign_failures(entries: list) -> str:
    """结束日志里没签上的角色数，按登录过期和其他原因分开；没有就是空串。"""
    said = [entry.get("result") for entry in entries]
    failed = [text for text in said if sign.sign_failed(text)]
    if not failed:
        return ""
    expired = sum(map(says_expired, failed))
    counts = {"login expired": expired, "other": len(failed) - expired}
    return f", {len(failed)} failed (" + ", ".join(f"{reason} {n}" for reason, n in counts.items() if n) + ")"


async def _sign_again(todo: list[int], games: tuple[str, ...], batch: SignBatch) -> int:
    """只补签首遍未完成的角色，返回真正开始补签的账号数。"""
    again = [
        i for i, job in enumerate(batch.work)
        if not batch.signed[i] or job.pending or (job.pending is None and job.errors)
    ]
    if not again:
        return 0
    retry = await _sign_batch(
        [todo[i] for i in again], games, paces=batch.paces, retry=[batch.work[i].pending for i in again],
    )
    for i, result, job in zip(again, retry.signed, retry.work):
        first = batch.work[i]
        if not result or (job.errors and not job.attempted):
            continue
        if first.pending is not None:  # 只有两遍都没有发出请求的角色才计入未处理数。
            job.missed.intersection_update(first.missed)
        batch.signed[i] = {
            game: _merge_sign_entries(batch.signed[i].get(game, []), result.get(game, [])) for game in games
        }
        # 补签抛异常时保留首遍的失败，不能再把同一角色算作额外出错一次。
        if job.errors:
            job.errors.difference_update(entry["character_id"] for group in batch.signed[i].values() for entry in group)
        batch.work[i] = job
    return sum(job.attempted for job in retry.work)


async def _sign_round(games: tuple[str, ...], tell: bool) -> SignRound:
    """run_daily_sign 的正文，拿着 signing_now 跑。"""
    loop = asyncio.get_running_loop()
    started = loop.time()
    todo, own, present = await accounts.once_reachable(lambda: accounts.accounts_to_sign(tell))
    paused = len(present) - len(todo)
    batch = await _sign_batch(todo, games)
    signed = batch.signed
    again = 0
    try:
        again = await _sign_again(todo, games, batch)
    except MatcherException:
        raise
    except Exception as e:  # 重签只是补救：它自己出错时，第一遍签到的结果照样写下去
        logger.warning(f"Nightly sign-in: second pass failed ({type(e).__name__})")

    # 两遍都没领到：按角色记占位，好算出没签上的角色数。
    for indices in batched((i for i, result in enumerate(signed) if not result), workers.SIGN_READ_SIZE):
        read = await accounts.read_accounts({todo[i]: batch.work[i].pending for i in indices}, games)
        for i in indices:
            signed[i] = await signing.sign_games(read[todo[i]], games, batch.work[i], cache_only=True)
    missed = sum(len(job.missed) for job in batch.work)
    report = SignRound(paused=paused, broken=sum(len(job.errors) for job in batch.work))
    for game in games:  # 占位不写进签到结果：成员看到的和没签过一样，这些角色记作出错
        roles = [entry for account in signed for entry in account.get(game, [])]
        report.entries[game] = [entry for entry in roles if entry.get("result") != signing.NOT_SIGNED]
        report.broken += len(roles) - len(report.entries[game])
    for game in games:
        entries = report.entries[game]
        try:
            sign.write_sign_cache(game, entries)
        except Exception as e:  # 磁盘满等：已经签上了，只是 /全体签到详情 看不到
            logger.error(f"Nightly sign-in ({game}): results not saved ({type(e).__name__})")
        last = game == games[-1]  # 出错的次数两款合计，只记在最后一行
        logger.info(
            f"Nightly sign-in ({game}): {len(entries)} roles done" + _sign_failures(entries)
            + (f", {report.broken} ended with an error" if last and report.broken else "")
            + (f"; {paused} account(s) of members who seem to have left paused" if paused else "")
        )
    refreshes = sum(pace.counts["refresh"] for pace in batch.paces)
    blocks = sum(pace.blocks for pace in batch.paces)
    logger.info(
        f"Nightly sign-in: {len(todo)} accounts in {loop.time() - started:.0f} s, "
        f"{refreshes} token refreshes, {blocks} block(s), {again} account(s) signed again"
        f"{workers.exit_suffix(batch.sizes)}" + (f"; {missed} role(s) unprocessed" if missed else "")
    )
    if tell:
        if blocks:
            await notices.tell_blocked(_other_failures(report.entries) + report.broken, blocks)
        if batch.down:
            await notices.tell_notice(notices.EXIT_DOWN.format(n=batch.down), "exit")
        try:
            await notices.tell_own_expiry(own, todo, signed, present)
        except MatcherException:
            raise
        except Exception as e:  # 私聊不成不影响签到
            logger.warning(f"Nightly sign-in: the superuser's own expired login not told ({type(e).__name__})")
    return report
