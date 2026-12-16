"""卫戍榜活动的奖杯涨幅、排名、定格、领奖和通知。"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from time import time
from zoneinfo import ZoneInfo

import nonebot_plugin_localstore as store
from nonebot import logger, on_message
from nonebot.adapters.onebot.v11 import Bot, MessageEvent, MessageSegment, PrivateMessageEvent
from nonebot.exception import MatcherException
from nonebot.rule import Rule
from nonebot_plugin_apscheduler import scheduler
from nonebot_plugin_skland.model import SkUser
from nonebot_plugin_skland.schemas.arknights.garrison import GarrisonData, GarrisonRecord
from pydantic import BaseModel, StrictBool, StrictInt

from plugins.shared import first_bot, write_json

from . import live

BEIJING = ZoneInfo("Asia/Shanghai")
EVENT_START = datetime(2026, 12, 18, tzinfo=BEIJING)
EVENT_END = datetime(2026, 12, 20, 14, tzinfo=BEIJING)
CLAIM_UNTIL = datetime(2026, 12, 25, 10, tzinfo=BEIJING)
WINNERS = 20
ROLES_FILE = store.get_plugin_data_file("event_roles.json")
WINNERS_FILE = store.get_plugin_data_file("event_winners.json")
CODES_FILE = store.get_plugin_data_file("event_codes.json")
CLAIMS_FILE = store.get_plugin_data_file("event_claims.json")
NOTIFIED_FILE = store.get_plugin_data_file("event_notified.json")

BOARD_COMMANDS = "/卫戍榜 | /卫戍榜 更新 | /卫戍榜 退出 | /卫戍榜 加入"
BOARD_USAGE = f"用法：{BOARD_COMMANDS}"
EVENT_USAGE = f"{BOARD_USAGE} | /卫戍榜 活动 | /卫戍榜 领奖"
EVENT_SOON = "卫戍榜活动 12 月 18 日（周五）0:00 开始，到时候发 /卫戍榜 活动 看这段时间谁的奖杯涨得最多。"
FINAL_PENDING = "正在统计最终结果，十分钟后再来看。"
BOARD_FAILED = "卫戍榜生成失败，请稍后再试"
BANNER_SOON = (
    '<div class="event"><div class="t">卫戍榜活动<small>前 20 名各得一张 30 元月卡</small></div>'
    '<p>比 <b>12 月 18 日（周五）0:00</b> 到 <b>12 月 20 日（周日）14:00</b> 新拿到的奖杯，涨得最多的前 20 名获奖。<br>'
    '大家从同一起点比：下面的榜按总奖杯排，活动开始后发 <b>/卫戍榜 活动</b> 看活动榜。<br>'
    '奖品以 <b>30 元支付宝口令红包</b>发放。名单核对后，获奖的博士加我为好友，私聊我发送 '
    '<b>/卫戍榜 领奖</b> 领取。</p></div>'
)
BANNER_LIVE = (
    '<div class="event"><div class="t">卫戍榜活动进行中<small>前 20 名各得一张 30 元月卡</small></div>'
    '<p>比 <b>12 月 18 日（周五）0:00</b> 到 <b>12 月 20 日（周日）14:00</b> 新拿到的奖杯，涨得最多的前 20 名获奖。<br>'
    '下面的榜按总奖杯排；活动榜发 <b>/卫戍榜 活动</b> 查看，发 <b>/卫戍榜 更新</b> 刷新自己的成绩。<br>'
    '奖品以 <b>30 元支付宝口令红包</b>发放。名单核对后，获奖的博士加我为好友，私聊我发送 '
    '<b>/卫戍榜 领奖</b> 领取。</p></div>'
)
BANNER_AFTER = (
    '<div class="event"><div class="t">卫戍榜活动已结束<small>比 12 月 18 日 0:00 到 20 日 14:00 新拿到的奖杯</small></div>'
    '<p>获奖名单发 <b>/卫戍榜 活动</b> 查看。获奖的 20 位博士：加我为好友，私聊我发送 <b>/卫戍榜 领奖</b> '
    '领取 30 元支付宝口令红包，名单核对完成后开放。<br>'
    '领取截止 <b>12 月 25 日（周五）10:00</b>。想知道自己有没有获奖，也可以发 <b>/卫戍榜 领奖</b> 问我。</p></div>'
)
GROUP_CLAIM = "领奖请先加我为好友，再私聊我发送 /卫戍榜 领奖，口令只在私聊里发。"
NOT_YET = "活动以 12 月 20 日 14:00 的榜单为准，获奖名单核对完成后再来领。"
CLAIM_CLOSED = "卫戍榜活动的领奖已经结束。"
WON = "恭喜，你是卫戍榜活动第 {rank} 名！你的 30 元支付宝口令红包：{code}\n在支付宝里搜索「口令红包」，输入口令就能领取。"
NOT_WON = "这次卫戍榜活动你没有进前 20 名（你是第 {rank} 名）。"
NOT_ON_BOARD = "活动期间没有你的成绩，这次没有获奖。"
NOTICE = "你在卫戍榜活动中获得第 {rank} 名！私聊我发送 /卫戍榜 领奖 领取 30 元支付宝口令红包。"
GROUP_NOTICE = "你在卫戍榜活动中获得第 {rank} 名！加我为好友后，私聊我发送 /卫戍榜 领奖 领取 30 元支付宝口令红包。"


def banner(now: float) -> str:
    """按出图时间选择活动横幅。"""
    if now < EVENT_START.timestamp():
        return BANNER_SOON
    if now < EVENT_END.timestamp():
        return BANNER_LIVE
    return BANNER_AFTER if now < CLAIM_UNTIL.timestamp() else ""


def trophies_at(
    records: list[GarrisonRecord], t: float, career_trophies: int | None, now: float,
) -> int | None:
    """取 t 之前的奖杯数，records 是 live._games 去重并排好序的本赛季对局。"""
    for game in reversed(records):
        if game.gameEndTs < t:
            return game.trophyAfter
    if not records or live.official_cutoff(records, career_trophies, now) == t:
        return career_trophies
    # 满百局时，最早一局之前可能还有已经看不到的对局。
    return records[0].trophyBefore if len(records) < 100 else None


class EventRole(BaseModel):
    owner: int
    name: str
    start: int | None = None
    end: int | None
    games: int
    wins: int
    at: float


class EventRow(BaseModel):
    owner: int
    name: str
    gain: int
    games: int
    wins: int
    end: int


def note_role(user: SkUser, uid: str, data: GarrisonData, activity: str, history: dict[str, list]) -> None:
    """同步读写同一份角色表，避免并行统计的几个协程互相覆盖。"""
    now = time()
    begin, finish = EVENT_START.timestamp(), EVENT_END.timestamp()
    if not begin <= now < finish + 3600:
        return
    try:
        roles = _read(ROLES_FILE)
        games = live._games(data.history.records, activity)
        trophies = data.career.totalTrophyCnt
        start = roles.get(uid, {}).get("start")
        if start is None:
            start = trophies_at(games, begin, trophies, now)
        # 赛季摘要按对局去重，能保留已经滑出最近百局的场次和完成状态。
        states = [done for _, ended, _, done, *_ in history.values() if begin <= ended < finish]
        role = EventRole(
            owner=user.owner_id, name=data.gameUserInfo.name, start=start,
            end=trophies_at(games, min(now, finish), trophies, now),
            games=len(states), wins=states.count(1), at=now,
        )
        roles[uid] = role.model_dump(exclude={"start"} if start is None else None)
        write_json(ROLES_FILE, roles)
    except MatcherException:
        raise
    except Exception as e:
        logger.warning(f"Garrison event role not saved ({type(e).__name__})")


def _roles() -> list[EventRole]:
    return [EventRole(**role) for role in _read(ROLES_FILE).values()]


def event_standings(
    ids: dict[int, set[str]], optout: set[str], *, roles: list[EventRole] | None = None,
) -> list[EventRow]:
    """角色按活动规则一起排序，每人只留排在最前面的一个。"""
    candidates = []
    for role in _roles() if roles is None else roles:
        if role.owner not in ids or ids[role.owner] & optout or role.start is None or role.end is None:
            continue
        candidates.append(EventRow(
            owner=role.owner, name=role.name, gain=role.end - role.start,
            games=role.games, wins=role.wins, end=role.end,
        ))
    best: dict[int, EventRow] = {}
    for row in sorted(candidates, key=lambda r: (-r.gain, -r.wins, r.games, r.name)):
        best.setdefault(row.owner, row)
    return list(best.values())


def _in_period() -> bool:
    return EVENT_END.timestamp() <= time() < CLAIM_UNTIL.timestamp()


def freeze_due() -> bool:
    return _in_period() and not WINNERS_FILE.exists()


_freezing = asyncio.Lock()
_full_count: asyncio.Future[bool] | None = None


@contextmanager
def track_count(multi_only: bool) -> Iterator[None]:
    """在统计锁内把本轮成败交给等候定格的任务，个人更新和多角色补读都不能代替全员统计。"""
    global _full_count
    if multi_only or time() >= CLAIM_UNTIL.timestamp():
        yield
        return
    _full_count = asyncio.get_running_loop().create_future()
    succeeded = False
    try:
        yield
        succeeded = True
    finally:
        _full_count.set_result(succeeded)
        _full_count = None


async def _count() -> bool:
    from . import collect

    # collect 自己持有 _collecting，不能在外面再拿同一把锁。
    if _full_count is not None:
        return await asyncio.shield(_full_count)
    try:
        await collect()
        return True
    except MatcherException:
        raise
    except Exception as e:
        logger.warning(f"Garrison event count failed ({type(e).__name__})")
        return False


@scheduler.scheduled_job(
    "date", run_date=EVENT_END, timezone="Asia/Shanghai", misfire_grace_time=3600, id="arknights_garrison_freeze",
)
async def freeze_after_count() -> None:
    """定时任务和重启补跑可能同时到达，只让一个统计和定格。"""
    from . import _bound_ids, _load_optout, load_board

    if _freezing.locked() or not freeze_due():
        return
    async with _freezing:
        try:
            count_ok = await _count()
            counted_at, _ = load_board()
            ids = await _bound_ids()
            optout = _load_optout()
            roles = _roles()
            rows = event_standings(ids, optout, roles=roles)
            places = {row.owner: i for i, row in enumerate(rows, 1)}
            unknown = {
                r.owner for r in roles if r.start is None and r.owner not in places
                and r.owner in ids and not ids[r.owner] & optout
            }
            winners = [
                dict(rank=i, **row.model_dump(exclude={"end"}), numbers=sorted(ids[row.owner]))
                for i, row in enumerate(rows[:WINNERS], 1)
            ]
            if not freeze_due():
                return
            write_json(WINNERS_FILE, {
                "frozen_at": time(), "counted_at": counted_at, "count_ok": count_ok, "confirmed": False,
                "winners": winners, "places": places, "rows": [row.model_dump() for row in rows],
                "unknown_start": len(unknown),
            }, indent=2)
            logger.info(f"Garrison event frozen: {len(rows)} ranked, {len(winners)} winners, {len(unknown)} unknown")
        except MatcherException:
            raise
        except Exception as e:
            logger.warning(f"Garrison event freeze failed ({type(e).__name__})")


class Winner(BaseModel):
    owner: StrictInt
    rank: StrictInt
    numbers: set[str]


class Results(BaseModel):
    confirmed: StrictBool
    winners: list[Winner]
    places: dict[str, int]
    rows: list[EventRow]


def _read(path: Path) -> dict:
    """记录不存在时从空表开始，损坏时不能当空表覆盖。"""
    try:
        data = json.loads(path.read_text("utf-8-sig"))
    except FileNotFoundError:
        return {}
    if not isinstance(data, dict):
        raise ValueError
    return data


@lru_cache(maxsize=1)
def _results(path: Path, mtime_ns: int, inode: int) -> Results:
    """核对名单时可能就地修改或整个换文件，号码集合只在文件变动后重建。"""
    return Results(**_read(path))


def _snapshot() -> Results | None:
    try:
        stat = WINNERS_FILE.stat()
        return _results(WINNERS_FILE, stat.st_mtime_ns, stat.st_ino)
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as e:
        logger.warning(f"Garrison event results unavailable ({type(e).__name__})")
        return None


def _confirmed() -> Results | None:
    results = _snapshot() if _in_period() else None
    return results if results and results.confirmed else None


async def show(bot: Bot, event: MessageEvent, owner: int, now: float) -> None:
    """名单定格后即可查榜，发口令和提醒仍要等核对通过。"""
    from . import UniMessage, _bound_ids, _load_optout, _names, ef_theme, garrison_board, render

    if now < EVENT_START.timestamp():
        await garrison_board.finish(EVENT_SOON)
    try:
        final = now >= EVENT_END.timestamp()
        counted = ""
        if final:
            results = _snapshot()
            if results is None:
                await garrison_board.finish(FINAL_PENDING)
            rows = results.rows
            names, _ = await _names(bot, event, rows)
        else:
            ids = await _bound_ids()
            roles = _roles()
            rows = event_standings(ids, _load_optout(), roles=roles)
            if roles:
                counted = datetime.fromtimestamp(max(role.at for role in roles), BEIJING).strftime("%m 月 %d 日 %H:%M")
            names, _ = await _names(bot, event, rows, ids=ids)
        page = render.event_board(rows, names, owner, counted, final=final, winners=WINNERS)
        image = await ef_theme.render_page(page, render.BOARD_WIDTH, scale=render.SCALE, quality=render.QUALITY)
        await UniMessage.image(raw=image).send(reply_to=True)
    except MatcherException:
        raise
    except Exception as e:
        logger.warning(f"Garrison event board failed ({type(e).__name__})")
        await garrison_board.finish(BOARD_FAILED)


def _codes(size: int) -> list[str] | None:
    try:
        CODES_FILE.chmod(0o600)
        codes = _read(CODES_FILE).get("codes")
        if isinstance(codes, list) and len(codes) >= size and all(isinstance(c, str) and c.strip() for c in codes):
            return codes
    except FileNotFoundError:
        pass
    except (OSError, ValueError) as e:
        logger.warning(f"Garrison event codes unavailable ({type(e).__name__})")
    return None


def _reply(owner: int) -> tuple[str, int | None]:
    """只在确实发口令时返回获奖名次，供发送成功后记账。"""
    if time() >= CLAIM_UNTIL.timestamp():
        return CLAIM_CLOSED, None
    results = _confirmed()
    if results is None or (codes := _codes(len(results.winners))) is None:
        return NOT_YET, None
    for i, winner in enumerate(results.winners):
        if winner.owner == owner:
            return WON.format(rank=winner.rank, code=codes[i]), winner.rank
    rank = results.places.get(str(owner))
    return (NOT_WON.format(rank=rank) if rank else NOT_ON_BOARD), None


async def claim(bot: Bot, event: MessageEvent, owner: int) -> None:
    if not isinstance(event, PrivateMessageEvent):
        await bot.send(event, GROUP_CLAIM, at_sender=True)
        return
    text, rank = _reply(owner)
    try:
        await bot.send(event, MessageSegment.text(text))
    except MatcherException:
        raise
    except Exception as e:
        # 平台的报错可能带着整条私聊内容。
        logger.warning(f"Garrison event private reply failed ({type(e).__name__})")
        return
    if rank is None:
        return
    logger.info(f"Garrison event code sent to winner #{rank}")
    try:
        claims = _read(CLAIMS_FILE)
        if str(owner) not in claims:
            claims[str(owner)] = time()
            write_json(CLAIMS_FILE, claims)
    except (OSError, ValueError) as e:
        logger.warning(f"Garrison event claim not saved ({type(e).__name__})")


def _pending(owner: int, channel: str) -> bool:
    return str(owner) not in _read(CLAIMS_FILE) and owner not in _read(NOTIFIED_FILE).get(channel, [])


def _mark(owner: int, channel: str) -> None:
    # 等待发送时另一种提醒也可能写入，不能用发送前的旧记录覆盖。
    notified = _read(NOTIFIED_FILE)
    notified.setdefault(channel, []).append(owner)
    write_json(NOTIFIED_FILE, notified)


@scheduler.scheduled_job("interval", minutes=5, id="arknights_garrison_notify", max_instances=1)
async def notify_winners() -> None:
    """每人只尝试一轮私聊，所有号码都不通也不再重试。"""
    results = _confirmed()
    if results is None or (bot := first_bot()) is None:
        return
    pause = False
    try:
        for winner in results.winners:
            if not _pending(winner.owner, "private"):
                continue
            attempted = False
            for number in sorted(winner.numbers):
                if pause:
                    await asyncio.sleep(2)
                    pause = False
                if _confirmed() is not results:
                    return
                if not _pending(winner.owner, "private"):
                    break
                attempted = pause = True
                try:
                    await bot.send_private_msg(user_id=int(number), message=NOTICE.format(rank=winner.rank))
                    break
                except MatcherException:
                    raise
                except Exception as e:
                    logger.warning(f"Garrison event private notice failed ({type(e).__name__})")
            if attempted or not winner.numbers:
                _mark(winner.owner, "private")
    except (OSError, ValueError, TypeError, AttributeError) as e:
        logger.warning(f"Garrison event notification records unavailable ({type(e).__name__})")


async def _claim_open() -> bool:
    """领奖期名单核对后才接手消息，平时不给每条消息多记两行日志。"""
    return _confirmed() is not None


# 排在指令前面、不拦：获奖的人多半是来发指令的
reminder = on_message(rule=Rule(_claim_open), priority=1, block=False)
_reminding: set[int] = set()


@reminder.handle()
async def remind(bot: Bot, event: MessageEvent) -> None:
    results = _confirmed()
    if results is None:
        return
    winner = next((w for w in results.winners if str(event.user_id) in w.numbers), None)
    if winner is None or winner.owner in _reminding or "领奖" in event.get_plaintext():
        return
    _reminding.add(winner.owner)
    try:
        if not _pending(winner.owner, "reminded"):
            return
        if isinstance(event, PrivateMessageEvent):
            await bot.send(event, NOTICE.format(rank=winner.rank))
        else:
            await bot.send(event, GROUP_NOTICE.format(rank=winner.rank), at_sender=True)
        _mark(winner.owner, "reminded")
    except MatcherException:
        raise
    except Exception as e:
        logger.warning(f"Garrison event reminder failed ({type(e).__name__})")
    finally:
        _reminding.discard(winner.owner)
