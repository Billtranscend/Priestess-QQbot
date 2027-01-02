"""/zmd抽卡记录 和 /zmd抽卡记录更新：终末地的抽卡页面。

  /zmd抽卡记录        显示已保存的记录（快，不请求游戏服务器）；
  /zmd抽卡记录更新    先拉取新的官方记录（读法和每晚的同步相同，plugins/skland_auto_gacha），再显示；
  /zmd抽卡记录 武器池  只看一类卡池（限定池、武器池、其他卡池）；
  /zmd抽卡记录 庄方宜  只看一位限定干员（或者一把专武，常驻干员的也行）的 UP 卡池，复刻的也在里面；
  /zmd抽卡记录 辉光庆典  只看叫这个名字的卡池，写一部分也行。

页面上还有抽数里程碑的赠礼、免费十连和记录开始的日期。记录属于某个角色（`character_id`）：
成员的默认角色，或者用「角色2」选的角色。

一张图只放一类卡池。每个卡池是一条竖着的时间线，从上往下由新到旧，一行一个六星，左边是这个卡池的第几抽，
右边是这个六星用了多少抽。放不下就分页，一个卡池总是整个在一张图里（paginate）。
其他卡池是常驻池，一次性的新手池放在它下面。

限定池包含所有可能出限定干员的卡池：限定寻访、辉光庆典（联合寻访）和重构寻访，最新的在前。
卡池怎么分类、保底怎么累计、什么算 UP、各个平均怎么算，都在 plugins/skland/services/gacha.py。
各行画多高写在 Row.height，页面照着画，所以分页时不用先在浏览器里量。

记录一次只显示一类的一页，默认第一页。点图后的按钮翻页，也可以发 /zmd抽卡记录 武器池 第2页。
不带参数的指令什么都不画：它回答记录里每一类卡池各一个按钮，
另有一个拉取最新记录的按钮；选中的那一类会被画出来，其他类的按钮跟在下面。看别人的记录
（/zmd抽卡记录 @群友）也一样，只是引用指令回复、没有拉取按钮；按钮里放不了真的 @，带一个编号认人
（plugins/command_words.py 的 code_for）。
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import functools
import hashlib
import time
from collections import Counter, defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from itertools import groupby
from pathlib import Path
from types import SimpleNamespace
from typing import Any, NamedTuple

import httpx
from playwright.async_api import TimeoutError as PageTimeout

from plugins import ef_theme
from plugins.command_words import NOT_LIMITED, PullsAsked, asks_pulls, ending, name_not_found, pools_called, pulls_asked, role_index, with_role
from plugins.members import MemberId, member_id
from plugins.shared import OLDER_PULLS, heybox_hint, heybox_hints_left
from plugins.skland import render
from plugins.skland.api import SklandAPI
from plugins.skland.db_handler import keep_renewed
from plugins.skland.errors import SklandException
from plugins.skland.replies import OTHER_RESCAN, check_user_character, refused
from plugins.skland.schemas.account import CRED
from plugins.skland.schemas.ef_gacha import EfGachaContentPool
from plugins.skland.services.auth import CredentialState, refresh_credentials
from plugins.skland.services.gacha import (
    EF_SIX, WEAPON, Carried, EfPool, EfRecord, Pull, ef_pulls_to_up, group_ef_gacha_records, limited_ups, mark_ups,
    read_pulls, up_pools,
)
from plugins.skland_pools import POOL_CONTENT_URL, ef_gacha_pool_data, record_page
from plugins.skland_roles import look_at_others
from priestess import Asked, AsyncSession, answer, command, escaped, finish, logger, send_buttons
from priestess.buttons import PAGE_COMMANDS, PAGE_POSITION, page_row
from priestess.paths import data_dir
from priestess.qq.outbox import NotSent

LOCAL_DIR = Path(__file__).with_name("templates")
TEMPLATE = "ef_gacha.html.jinja2"
PAGE_WIDTH, SCALE = 860, 1.5  # CSS 像素、设备缩放：这么宽的图在手机上不放大也看得清
# 分页用的高度，CSS 像素：一张图最高多少，第一张和后面几张的页头（第一张还有说明和统计数字），一个卡池除了各行以外
# 占多少。页头是按多数记录量的，说明多折一行时图就高一点，不影响画对。
TALLEST, FIRST_HEAD, LATER_HEAD, POOL_HEAD = 2400, 370, 200, 74
CN = timezone(timedelta(hours=8))
NO_RECORDS = "暂无抽卡记录，请先发送 /zmd抽卡记录更新 拉取数据"
OTHER_NO_RECORDS = "对方还没有保存的终末地抽卡记录"
NONE_FETCHED = "已拉取，暂时没有抽卡记录"
NO_TOKEN = "这个角色所属的森空岛账号没有保存登录凭证，无法拉取抽卡记录。请重新发送 /skl绑定 扫码"
FETCHED = "已拉取最新记录，新增 {} 条"
SYNC_FAILED = "抽卡记录拉取失败，请稍后再试。如果一直失败，可能是登录凭证过期了，重新发送 /skl绑定 扫码即可"
NOT_DRAWN = "抽卡记录图片生成失败，请稍后再试"
NOT_ON_RECORD = "没有「{}」的抽卡记录，可以看的有：{}"
WEAPON_ONLY = "{}没当过限定 UP，专武{}有自己的武器池"  # 常驻干员的专武只在各自的常设武器池里出
NOT_PULLED, OTHER_NOT_PULLED = "记录里没有{}的 UP 卡池", "对方的记录里没有{}的 UP 卡池"


# ── 时间线上的各行 ─────────────────────────────────────────────

FIVE = 5
UNLISTED_OPEN = 14 * 86400  # 资料库和官方公告里都没有的卡池：最后一抽在两周内就当它还开着


def _gift_rules() -> dict[str, list[dict]]:
    """卡池 id -> 里程碑赠礼，来自 wiki 索引（plugins.endfield_wiki.data.build_gacha_gifts）。"""
    with contextlib.suppress(Exception):
        from plugins import endfield_wiki  # 用到时才导入：不依赖插件的加载顺序

        loaded = endfield_wiki._resolver()
        return ((loaded[0] if loaded else {}).get("calendar") or {}).get("gifts") or {}
    return {}


def _closings() -> dict[str, float]:
    """卡池什么时候结束：wiki 索引里的按 id；官方公告里的按名字，资料库晚收录几小时的时候用。还没排定的不在里面。"""
    closings = {}
    with contextlib.suppress(Exception):
        from plugins import game_calendar  # 用到时才导入：它要用这个文件里的 weapon_banner

        official = game_calendar.sources.load(game_calendar.ENDFIELD_FILE).official
        closings |= {event.title: event.end.timestamp() for event in official if event.pool and event.end}
    with contextlib.suppress(Exception):
        from plugins import endfield_wiki  # 用到时才导入：不依赖插件的加载顺序

        pools = (endfield_wiki._resolver()[0].get("calendar") or {}).get("pools") or []
        closings |= {pool["id"]: datetime.strptime(pool["close"], "%Y/%m/%d %H:%M:%S").replace(tzinfo=CN).timestamp() for pool in pools if pool.get("close")}
    return closings


def ahead(line: Carried, closings: dict[str, float], now: float) -> tuple[str, int, int] | None:
    """（说的是哪一期，平均再抽几次拿到 UP，最多几次）；不知道谁是 UP、这种卡池没有必得 UP 的次数时没有。

    最近抽的这一期还开着、当期 UP 还没出的，已经抽了的算在必得的那 120 抽里；免费十连里出的不算，那次必得还在。
    当期 UP 已经出了的，说的是下一期：必得一期只有一次。别的按新开的一期算，小保底接着算。
    """
    which, sure = "", line.rule.sure
    if not sure:
        return None
    if line.pools:
        latest = line.pools[0]
        if not latest.up_six:
            return None
        if (closings.get(latest.pool_id) or closings.get(latest.name) or latest.newest + UNLISTED_OPEN) > now:
            if any(pull.item_id == latest.up_six[0] and not pull.is_free for pull in latest.pulls):
                which = "下一期"
            elif latest.paid < sure:
                sure -= latest.paid
    return which, round(ef_pulls_to_up(line.pity, sure, line.rule, record_page().up_rate)), sure


def gifts_of(rules: list[dict], paid: int) -> dict[int, list[dict]]:
    """第几个付费抽触发了哪些赠礼。隔一段抽数就送一次的，轮流给出各项。"""
    gifts: dict[int, list[dict]] = defaultdict(list)
    for rule in rules:
        step = rule["every"] or paid + 1  # 只送一次的是 0：一步就跨到最后面
        for n, at in enumerate(range(rule["at"], paid + 1, step)):
            gifts[at].append(rule["items"][n % len(rule["items"])])
    return gifts


@dataclass(slots=True)
class Row:
    """时间线上的一行：一个六星，一次没出六星的免费十连（没有 pull），一件赠礼，或者最后一个六星之后又垫了多少抽（waiting）。"""

    ts: int
    pull: Pull | None = None
    gift: dict | None = None
    free: bool = False
    waiting: bool = False
    at: int = 0  # 这个卡池的第几抽；免费十连不算抽数，是 0
    count: int = 0  # 这个六星用了多少抽，或者垫了多少抽
    fives: list[tuple[str, int]] = field(default_factory=list)  # 这一段里的（五星，个数），按 id 排
    sixes: int = 1  # 同一次十连里出了几个六星
    last: bool = True  # 是其中最后出的：图上在最上面，“十连 N 金”标在它旁边

    @property
    def height(self) -> int:
        """这一行画多高，CSS 像素。"""
        return 36 if self.waiting else 44 if self.free or self.gift else 57


def _free_rows(ts: int, pulls: list[Pull]) -> list[Row]:
    """一次免费十连：有几个六星就有几行，五星都记在第一行。"""
    fives = sorted(Counter(pull.item_id for pull in pulls if pull.rarity == FIVE).items())
    sixes = [pull for pull in pulls if pull.rarity == EF_SIX] or [None]
    return [
        Row(ts, pull, free=True, fives=[] if n else fives, sixes=len(sixes), last=pull is sixes[-1])
        for n, pull in enumerate(sixes)
    ]


def rows_of(pool: EfPool, gifts: dict[int, list[dict]]) -> list[Row]:
    """一个卡池的各行，从早到晚。抽数从上一个付费抽出的六星之后数起，只数这个卡池里的；武器池每一期重新数。"""
    rows, fives, count, paid, restarts = [], Counter(), 0, 0, pool.restarts
    for ts, group in groupby(pool.pulls, key=lambda pull: pull.ts):
        pulls = list(group)
        if free := [pull for pull in pulls if pull.is_free]:
            rows += _free_rows(ts, free)
        sixes = [pull for pull in pulls if pull.rarity == EF_SIX and not pull.is_free]
        for pull in pulls:
            if pull.is_free:
                continue
            count, paid = 1 if pull in restarts else count + 1, paid + 1
            if pull.rarity == FIVE:
                fives[pull.item_id] += 1
            elif pull.rarity == EF_SIX:
                last = pull is sixes[-1]
                rows.append(Row(ts, pull, at=paid, count=count, fives=sorted(fives.items()), sixes=len(sixes), last=last))
                count, fives = 0, Counter()
            rows += [Row(ts, gift=gift, at=paid) for gift in gifts.get(paid, ())]
    return rows


def timeline(pool: EfPool, gifts: dict[int, list[dict]]) -> list[Row]:
    """图上从上到下的各行：由新到旧，最上面是还没出六星的抽数（刚出了六星就没有这一行）。"""
    rows = rows_of(pool, gifts)[::-1]
    return [Row(pool.newest, waiting=True, at=pool.paid, count=pool.pity), *rows] if pool.pity else rows


# ── 图片 ───────────────────────────────────────────────────────


class Part(NamedTuple):
    """图上的一个卡池，和它从上到下的各行。"""

    pool: Any  # EfPool，明日方舟的是 PoolView
    rows: list


@dataclass(slots=True, frozen=True)
class Tally:
    """只看一位 UP、或者只看几个卡池时的统计数字：在这几个卡池里抽了多少，抽到几个。"""

    pools: int
    pulls: int
    got: int
    spooks: int
    free: int = 0  # 抽到的里面有几个是免费十连出的：没花抽数，算平均时不算
    missed: int = 0  # 最后一个六星之后垫的，数六星时算平均不算它们，和其他卡池那一页一样

    @property
    def average(self) -> float | None:
        return (self.pulls - self.missed) / (self.got - self.free) if self.got > self.free else None


@dataclass(slots=True)
class Sheet:
    """一张图。"""

    title: str  # 哪一类卡池，或者只看的是谁、哪个卡池
    parts: list[Part]
    number: int = 1
    total: int = 1
    tally: Tally | None = None  # 只看一位 UP、只看几个卡池时才有
    picked: Sequence = ()  # 只看几个卡池时是那几个，每张图上都是全部

    @property
    def part(self) -> str:
        """一类卡池要好几张图时为 "1/2" 这样的编号。"""
        return f"{self.number}/{self.total}" if self.total > 1 else ""

    @property
    def label(self) -> str:
        return f"{self.title} {self.part}".strip()


def paginate(
    parts: list[Part], first: int = FIRST_HEAD, later: int = LATER_HEAD, head: int = POOL_HEAD,
) -> list[list[Part]]:
    """各卡池从上往下排进几张图里，明日方舟的页面也用它（它的页头高一些）。

    卡池不断开：剩下的地方放不下整个卡池，就放到下一张。一个卡池自己就比一张图高的，那张图长一些。
    """
    pages, room = [[]], TALLEST - first
    for part in parts:
        height = head + sum(row.height for row in part.rows)
        if pages[-1] and height > room:
            pages.append([])
            room = TALLEST - later
        pages[-1].append(part)
        room -= height
    return pages


def _templates(record: EfRecord, sheet: Sheet, *, avatar_url: str, nickname: str, role_id: str) -> dict[str, Any]:
    return {
        "avatar_url": avatar_url,
        "nickname": nickname,
        "role_id": role_id,
        "record": record,
        "ahead": lambda line: ahead(line, _closings(), time.time()),
        "view": sheet,
        "ef_css": ef_theme.css(),
    }


def item_icon(item_id: str) -> str:
    """干员（chr_…）或武器（wpn_…）的图片，地址用资料库的拼法，和资料卡始终一致。图来自 AKEData，新版本上线当天就有。
    武器的图片名取自 wiki 索引（有几个和 id 不同）。"""
    from plugins import endfield_wiki  # 用到时才导入：不依赖插件的加载顺序
    from plugins.endfield_wiki import data as wiki_data

    if not item_id.startswith("wpn_"):
        return wiki_data.char_icon_url(item_id)
    icon = item_id
    with contextlib.suppress(Exception):
        icon = endfield_wiki._resolver()[0]["weapons"].get(item_id, {}).get("icon") or item_id
    return wiki_data.weapon_icon_url(icon)


# 武器池可能没有横幅图（up6_image 为空：1.6 的月映申领和细枝申领）。这时游戏自己的记录页面用两部分拼出来，
# 这里也一样：默认的横条（weapon-banner-background），再把卡池的 up6_banner（一张 254x254 的武器图，
# 内容 API 也会返回）按那个页面 CSS 的位置叠上去（left 68.98%、top -21.92%、横条的 22.07% x 173.97%）。
# 保存在 data/skland_ef_theme/pool_art，横条的地址见 plugins/skland_pools.py 的 RecordPage。
BANNER_SIZE = (1151, 146)


def _art_dir() -> Path:
    path = data_dir("skland_ef_theme") / "pool_art"
    path.mkdir(parents=True, exist_ok=True)
    return path


def compose_banner(background: bytes, artwork: bytes) -> bytes:
    """按游戏记录页面的画法拼出的横幅图。"""
    import io

    from PIL import Image

    w, h = BANNER_SIZE
    strip = Image.open(io.BytesIO(background)).convert("RGBA").resize((w, h), Image.LANCZOS)
    size = (round(w * 0.220678), round(h * 1.739726))
    weapon = Image.open(io.BytesIO(artwork)).convert("RGBA").resize(size, Image.LANCZOS)
    top = round(h * 0.219178)  # 图片从横条上方这么远的地方开始
    strip.alpha_composite(weapon.crop((0, top, size[0], top + h)), (round(w * 0.689835), 0))
    out = io.BytesIO()
    strip.save(out, "WEBP", quality=92)
    return out.getvalue()


PICTURE_STARTS = (b"\x89PNG", b"\xff\xd8\xff", b"RIFF", b"GIF8")  # PNG、JPEG、WebP、GIF 文件的开头


async def _fetch(client: httpx.AsyncClient, url: str, cache: Path | None = None) -> bytes:
    if cache and cache.exists() and (kept := cache.read_bytes()).startswith(PICTURE_STARTS):
        return kept
    async with asyncio.timeout(60):  # httpx 的读超时不限制整张图的下载时间
        response = await client.get(url)
        response.raise_for_status()
    if not response.content.startswith(PICTURE_STARTS):  # 图源出故障时用 200 回的网页或空内容：存下来就再也不会重新下载
        raise ValueError("not a picture")
    if cache:
        cache.with_suffix(".tmp").write_bytes(response.content)
        cache.with_suffix(".tmp").replace(cache)
    return response.content


async def weapon_banner(client, pool_id: str, up6_banner: str) -> Path:
    """没有横幅图的武器池按游戏记录页面的画法拼出的横幅文件，拼过就直接用；武器图换了地址就重拼，旧的删掉。"""
    folder = _art_dir()
    cached = folder / f"{pool_id}.{hashlib.sha1(up6_banner.encode()).hexdigest()[:12]}.webp"
    if not cached.exists():
        address = record_page().background
        background = await _fetch(client, address, folder / address.rpartition("/")[2])
        banner = await asyncio.to_thread(compose_banner, background, await _fetch(client, up6_banner))
        cached.with_suffix(".tmp").write_bytes(banner)
        cached.with_suffix(".tmp").replace(cached)
        for path in {*folder.glob(f"{pool_id}.*")} - {cached}:  # 同时有人在画同一张时，它可能已经在了
            path.unlink(missing_ok=True)
        logger.info(f"Endfield pool banner drawn for {pool_id} from the official up6_banner")
    return cached


async def _pool_art(pools: list[EfPool], server_id: str, cutouts: dict[str, str]) -> None:
    """只补这一页缺的武器横幅。每池单独限时，一张没取完也得继续画后面的。"""
    wanted = [pool for pool in pools if not pool.banner]
    if not wanted:
        return
    async with httpx.AsyncClient(timeout=httpx.Timeout(20, connect=5), follow_redirects=True) as client:
        for pool in wanted:
            try:
                async with asyncio.timeout(60):
                    weapon = cutouts.get(pool.pool_id)
                    if weapon is None:  # 空串是卡池页已经答过但没有图
                        params = {"pool_id": pool.pool_id, "server_id": server_id, "lang": "zh-cn"}
                        response = await client.get(POOL_CONTENT_URL, params=params)
                        data = EfGachaContentPool.model_validate((response.json().get("data") or {}).get("pool") or {})
                        if data.up6_image:
                            pool.banner = data.up6_image
                            continue
                        weapon = data.up6_banner
                    if weapon:
                        picture = (await weapon_banner(client, pool.pool_id, weapon)).read_bytes()
                        pool.banner = "data:image/webp;base64," + base64.b64encode(picture).decode()
            except Exception as e:
                logger.warning(f"Endfield weapon banner unavailable: {type(e).__name__}")


def month_day(ts: int) -> str:
    return datetime.fromtimestamp(ts, CN).strftime("%m-%d")


def day(ts: int) -> str:
    return datetime.fromtimestamp(ts, CN).strftime("%Y-%m-%d")


FILTERS = {"month_day": month_day, "day": day, "item_icon": item_icon}
LIMITED, WEAPONS, OTHERS = KINDS = ("限定池", "武器池", "其他卡池")  # 图片的标题，也是指令后面能写的卡池类型


def _by_kind(record: EfRecord) -> dict[str, list[EfPool]]:
    """图片的标题 -> 这类卡池，按显示顺序；没抽过的种类不在里面。"""
    kinds = {LIMITED: record.limited, WEAPONS: record.weapon, OTHERS: [*record.standard, *record.beginner]}
    return {title: pools for title, pools in kinds.items() if pools}


def kinds_of(record: EfRecord) -> list[str]:
    """记录里有哪几类卡池（图片的标题），按显示顺序。"""
    return list(_by_kind(record))


def plan(record: EfRecord, kind: str, gifts: dict[str, dict[int, list[dict]]], item_id: str = "", picked: Sequence[EfPool] = ()) -> list[Sheet]:
    """这一类卡池的图；没抽过这一类时是空的。gifts：卡池 id -> 第几抽触发了哪些赠礼。
    item_id：只看它的 UP 卡池；picked：只看这几个卡池。这时 kind 是它的名字、卡池的名字。"""
    pools = picked or (up_pools(record, item_id) if item_id else _by_kind(record).get(kind, []))
    parts = [Part(pool, timeline(pool, gifts.get(pool.pool_id, {}))) for pool in pools]
    pages = paginate(parts) if parts else []
    tally = _tally(pools, item_id) if item_id or picked else None
    return [Sheet(kind, shown, number, len(pages), tally, picked) for number, shown in enumerate(pages, 1)]


def _tally(pools: Sequence[EfPool], item_id: str) -> Tally:
    """抽到的：item_id 是谁就数谁；空着就数当期 UP，一个 UP 都没有的卡池（基础寻访）数六星。"""
    with_up = [pool for pool in pools if pool.up_six]
    got = [pull for pool in pools for pull in pool.pulls if pull.rarity == EF_SIX
           and (pull.item_id == item_id if item_id else pull.item_id in pool.up_six or not with_up)]
    return Tally(len(pools), sum(pool.paid for pool in pools), len(got), sum(pool.spooks for pool in with_up), sum(pull.is_free for pull in got),
                 0 if with_up else sum(pool.pity for pool in pools))


async def render_one(
    record: EfRecord, *, kind: str, page: int | None, avatar_url: str, nickname: str, role_id: str,
    server_id: str, cutouts: dict[str, str], item_id: str = "",
    picked: Sequence[EfPool] = (),
) -> tuple[Sheet, bytes, int, int]:
    """只画所选的一页，返回排版、图片、实际页码和总页数。这一类里得有卡池。"""
    try:
        rules = _gift_rules()
        gifts = {pool.pool_id: gifts_of(rules.get(pool.pool_id, []), pool.paid) for pool in record.pools}
    except Exception as e:  # 页面照样渲染，只是没有赠礼那几行
        logger.warning(f"Endfield gacha page: gifts unavailable: {type(e).__name__}")
        gifts = {}
    sheets = plan(record, kind, gifts, item_id, picked)
    sheet = sheets[min(max(page or 1, 1), len(sheets)) - 1]
    await _pool_art([part.pool for part in sheet.parts if part.pool.kind == WEAPON], server_id, cutouts)
    image = await render.template_to_pic(
        LOCAL_DIR, TEMPLATE, width=PAGE_WIDTH, scale=SCALE, filters=FILTERS,
        **_templates(record, sheet, avatar_url=avatar_url, nickname=nickname, role_id=role_id))
    return sheet, image, sheet.number, sheet.total


# ── 指令 ────────────────────────────────────────────────────────


def kind_menu(
    kinds: list[str], suffix: str, total: int, fetched: int | None, *, own: bool
) -> tuple[str, list[list[tuple[str, str]]]]:
    """还没画任何东西之前给成员的选项：记录里每类卡池一个按钮，外加一个拉取最新记录的按钮，
    刚拉取过时（`fetched` 是新增的记录数）和看群友的记录时（只有本人能拉取）除外。
    `suffix`：按钮指令的结尾，自己的是角色序号，群友的是编号（见 command_words.code_for）。"""
    said = f"{FETCHED.format(fetched)}。" if fetched is not None else f"共 {total} 抽，"
    rows = [[(kind, f"/zmd抽卡记录 {kind}{suffix}") for kind in kinds]]
    if fetched is None and own:
        rows.append([("拉取最新记录", f"/zmd抽卡记录更新{suffix}")])
    return f"**抽卡记录** {said}选一个卡池查看", rows


async def _wanted_up(wanted: PullsAsked) -> tuple[str, str, str]:
    """（干员或武器的正式名字，编号，""）。认不出、没当过限定 UP 的是（"", "", 原因）：先看有没有叫这个的卡池，没有才说。
    只写了一个数字、又没人叫这个的不回应；常驻干员的专武有自己的武器池时给个按钮过去；都到此为止。"""
    from plugins import endfield_wiki  # 用到时才导入：不依赖插件的加载顺序

    name = wanted.name
    if (found := endfield_wiki.resolve_query(name)) is None or name.isdigit() and not found[0].exact:
        if name.isdigit():
            await finish()
        return "", "", name_not_found(name, "干员或武器")
    result, label = found
    if result.kind == "candidates":
        await finish(endfield_wiki.LOOKUP_CANDIDATES.format(names="、".join(result.candidates)), reply_to=True)
    if result.id in (ups := limited_ups()):
        return label, result.id, ""
    weapon, its_name = _counterpart(result.id)
    if result.kind != "operator" or weapon not in ups:
        return "", "", NOT_LIMITED.format(label or name)
    said, there = WEAPON_ONLY.format(label, its_name), f"/zmd抽卡记录 {its_name}{ending('endfield', wanted)}"
    await send_buttons(escaped(said), [[(f"{its_name}的卡池", there)]], fallback=f"{said}：{there}")
    await finish()


def _counterpart(item_id: str) -> tuple[str, str]:
    """这位干员的专武，或者这把武器是谁的专武：编号和名字，没有时都是空的。"""
    from plugins import endfield_wiki  # 用到时才导入：不依赖插件的加载顺序

    index = endfield_wiki._index() or {}
    operators, weapons = index.get("operators") or {}, index.get("weapons") or {}
    if item_id in operators:
        weapon = operators[item_id].get("signature_weapon") or ""
        return weapon, weapons.get(weapon, {}).get("name", "")
    return next(((one_id, one["name"]) for one_id, one in operators.items() if one.get("signature_weapon") == item_id), ("", ""))


def _partner(item_id: str, record: EfRecord) -> str:
    """只看一位 UP 时，图后面的按钮去谁那里：干员去他的专武，武器去它的干员。那一边的 UP 卡池没抽过时是空的。"""
    other, name = _counterpart(item_id)
    return name if other and up_pools(record, other) else ""


async def _fill_pools(record: EfRecord, server_id: str) -> dict[str, str]:
    """统计前补全所有池的 UP，留下本服武器图地址，选好页再拼图。"""
    pools = (*record.limited, *record.weapon)
    fetched = {}
    for pool in pools:
        if ef_gacha_pool_data.get_pool(pool.pool_id) is None:
            try:
                content = (await SklandAPI.get_ef_gacha_content(pool.pool_id, server_id)).pool
                if content.model_fields_set:  # 空对象无法确认有没有图，显示这一页时还可以补查
                    fetched[pool.pool_id] = content
            except Exception as e:
                logger.warning(f"Endfield pool metadata unavailable: {type(e).__name__}")
    # 等卡池页和头像时本地表都可能更新，读图和 mark_ups 之间不能让出执行权。
    cutouts = {}
    for pool in pools:
        content = ef_gacha_pool_data.get_pool(pool.pool_id)
        if content is None:
            if (content := fetched.get(pool.pool_id)) is None:
                continue
            pool.up_six = content.up_six_char_ids
        if content.up6_banner or pool.pool_id in fetched:
            cutouts[pool.pool_id] = content.up6_banner
        pool.banner = content.up6_image or content.rotate_image or content.mail_banner
    mark_ups(record)
    return cutouts


async def show(owner: int, session: AsyncSession, wanted: PullsAsked, *, update: bool = False) -> None:
    """意外出错、图没交上去时，至少告诉成员没成功（不能一声不响）。截图超时由 plugins/skland/render.py 说过了，这里不再重复。"""
    try:
        await _show(owner, session, wanted, update=update)
    except PageTimeout:
        raise
    except Exception as e:
        if isinstance(e, NotSent) and not e.picture:  # 话没送到不算没画成：再说一句也送不到
            raise
        logger.warning(f"Endfield gacha page failed: {type(e).__name__}")
        await answer(NOT_DRAWN, reply_to=True)


_created: dict[tuple[int, str], float] = {}  # 角色 → 建号时间（不会变，取到一次就记住）
AVATAR_TTL = 1800  # 秒：取到的头像这么久之内接着用（看完一个卡池接着看下一个，不再取角色卡）
_avatars: dict[tuple[int, str], tuple[str, float]] = {}  # 角色 → （头像，取到时的 time.monotonic()）


async def _avatar_of(role_card, key: tuple[int, str], fresh: bool = False) -> tuple[str, float | None]:
    """（头像，建号时间）：AVATAR_TTL 秒内取到过头像就接着用，没有（或 fresh）才取角色卡。日志记这次是取的还是接着用的。"""
    now = time.monotonic()
    kept = _avatars.get(key)
    if not fresh and kept is not None and now - kept[1] < AVATAR_TTL:
        logger.info(f"Endfield gacha: avatar reused ({int(now - kept[1])} s old)")
        return kept[0], _created.get(key)
    avatar_url, created = await role_card()
    logger.info(f"Endfield gacha: avatar fetched in {time.monotonic() - now:.1f} s" + ("" if avatar_url else " (none)"))
    if avatar_url:
        for old in [k for k, (_, at) in _avatars.items() if now - at >= AVATAR_TTL]:
            del _avatars[old]
        _avatars[key] = (avatar_url, time.monotonic())
    return avatar_url, created


async def _role_card(
    session: AsyncSession, credentials: CredentialState, account_id: int, remote_user_id: str, role_id: str,
    server_id: str, character_id: int,
) -> tuple[str, float | None]:
    """（头像，建号时间），取自森空岛的角色卡，建号时间记下来；令牌刷新过就存回去。取不到时为（""，None）。"""

    @refresh_credentials
    async def card(state: CredentialState):
        return await SklandAPI.endfield_card(
            CRED(cred=state.cred, token=state.cred_token), user_id=remote_user_id, role_id=role_id, server_id=server_id)

    began = (credentials.cred, credentials.cred_token)
    avatar_url, created = "", None
    try:
        if remote_user_id and role_id:
            base = (await card(credentials)).base
            avatar_url = base.avatarUrl
            if base.createTime.isdigit():
                created = int(base.createTime) / (1000 if int(base.createTime) > 10**11 else 1)
    except Exception as e:  # 头像只是装饰；成员要的是记录
        logger.warning(f"Endfield profile unavailable: {type(e).__name__}")
    finally:
        await keep_renewed(session, account_id, began, (credentials.cred, credentials.cred_token), "Endfield gacha")
    if created is not None:
        _created[(character_id, role_id)] = created
    return avatar_url, created


async def _pull_new(owner_id: int, role: SimpleNamespace, login: CredentialState) -> int:
    """拉取并保存这个角色的新记录，返回新增的条数；拉取不了就说原因，到此为止。"""
    if not login.access_token:
        await finish(NO_TOKEN, at_sender=True)
    from plugins import skland_auto_gacha  # 用到时才导入：不依赖插件的加载顺序

    try:
        added = await skland_auto_gacha.sync_role(owner_id, role, login.access_token)
    except SklandException as e:
        logger.warning(f"Endfield gacha update failed: {type(e).__name__}")
        await finish(await refused(e, login, role) or SYNC_FAILED, at_sender=True)
    if isinstance(added, str):  # 拉取期间解绑了，或者换了绑定
        logger.warning(f"Endfield gacha update not saved: {added}")
        await finish(SYNC_FAILED, at_sender=True)
    # 和排队的同步一样：小黑盒导入据此重建，绑定后的报告据此作数
    await skland_auto_gacha.tell_listeners(owner_id, "success", added, True)
    return added


async def _show(viewer_id: int, session: AsyncSession, wanted: PullsAsked, *, update: bool) -> None:
    """一次只画一类卡池。没指定时先发菜单，按钮发不出就画第一类。

    菜单通常不用头像。给本人补小黑盒提醒时，缺建号时间才取角色卡。
    """
    own, kind, item_id, reason, picked = wanted.at is None, wanted.kind, "", "", []
    if wanted.name:
        kind, item_id, reason = await _wanted_up(wanted)
    target_id = viewer_id if own else await member_id(wanted.at)
    selected = await check_user_character(target_id, viewer_id, session, app_code="endfield", role_index=wanted.role)
    if selected is None:  # 原因已经发给成员了
        return
    user, character = selected
    # 从这里开始只用普通值：在发出任何请求之前读事务就结束了。
    account_id, owner_id, remote_user_id = user.id, user.owner_id, user.skland_user_id
    credentials = CredentialState(user.access_token, user.cred, user.cred_token)
    character_id, uid = character.id, character.uid
    role_id, server_id, nickname = character.role_id, character.channel_master_id, character.nickname
    await session.rollback()

    new_count = None
    if update:
        role = SimpleNamespace(
            id=character_id, uid=uid, channel_master_id=server_id, role_id=role_id, app_code="endfield",
            nickname=nickname)
        new_count = await _pull_new(owner_id, role, credentials)
    record = group_ef_gacha_records(await read_pulls(character_id, session))
    await session.rollback()
    if not (kinds := kinds_of(record)):
        text = NONE_FETCHED if update else NO_RECORDS if own else OTHER_NO_RECORDS
        if own and wanted.role is None and (rows := await look_at_others(session, viewer_id, "endfield", "/zmd抽卡记录", with_pulls=True)):
            await send_buttons(text, rows, fallback=text, stay=True)
            return
        await finish(text, reply_to=True)
    older = "" if record.imported or not own else OLDER_PULLS
    if reason:
        listed = {name for pool in ef_gacha_pool_data.pool_table.values() for name in (pool.pool_name, pool.rule.name if pool.rule else "")}
        kind, picked = await pools_called(
            wanted.name, record.pools, lambda pool: (pool.name, pool.rule.name), listed, reason=reason, own=own, older=older)
    if not (menu := kind is None):
        if not item_id and not picked and kind not in kinds:
            await finish(NOT_ON_RECORD.format(kind, "、".join(kinds)), reply_to=True)
        cutouts = await _fill_pools(record, server_id)
        if item_id and not up_pools(record, item_id):
            await finish((NOT_PULLED if own else OTHER_NOT_PULLED).format(kind) + older, reply_to=True)
    # 小黑盒提醒只对看自己记录的人说，还没说满次数时要看建号时间（角色卡上，取到过就记着）
    hinting = own and not record.imported and heybox_hints_left(character_id)
    role_card = functools.partial(
        _role_card, session, credentials, account_id, remote_user_id, role_id, server_id, character_id)
    key = (character_id, role_id)
    created = _created.get(key)
    # 菜单只为提醒的建号时间取角色卡（那时现取）；画卡池页时头像 AVATAR_TTL 秒内取过就接着用
    card = await _avatar_of(role_card, key, fresh=menu) if not menu or (hinting and created is None) else None
    avatar_url, created = card or ("", created)
    hint = heybox_hint(record.since, created, character_id) if hinting else ""
    suffix = ending("endfield", wanted)
    characters, weapons = (sum(pool.total for pool in pools) for pools in (record.chars, record.weapon))
    if kind is None:
        title, rows = kind_menu(kinds, suffix, record.paid, new_count, own=own)
        # 无文字兜底：按钮被拒时下面改画第一类，其他类在图后用文字列出
        if await send_buttons(title + (f"\n{escaped(hint)}" if hint else ""), rows):
            logger.info(f"Endfield gacha: kinds offered {kinds}, {characters + weapons} pulls, {new_count or 0} new")
            return
        kind = kinds[0]
        if card is None:
            avatar_url, _ = await _avatar_of(role_card, key)
        cutouts = await _fill_pools(record, server_id)
    sheet, image, number, total = await render_one(
        record, kind=kind, page=wanted.page, avatar_url=avatar_url, nickname=nickname, role_id=role_id, item_id=item_id,
        server_id=server_id, cutouts=cutouts, picked=picked)
    await answer(image, at_sender=own, reply_to=not own)
    try:  # 图已经发出去了：后面补的一句和按钮发不出时只记一条，不再说“生成失败”
        partner = _partner(item_id, record) if item_id else ""
        await _follow_picture(kinds, sheet.title, number, total, suffix, hint, None if own else target_id, partner)
    except Exception as e:
        logger.warning(f"Endfield gacha: what follows the picture not sent: {type(e).__name__}")
    logger.info(
        f"Endfield gacha page sent: {characters + weapons} pulls "
        f"(characters {characters} + weapons {weapons}), {new_count or 0} new, "
        f"{sheet.title}, {len(sheet.parts)} pools, page {number}/{total}"
    )


async def _follow_picture(
    kinds: list[str], shown: str, number: int, total: int, suffix: str, hint: str, other: int | None, partner: str,
) -> None:
    """图后面的翻页、其他卡池和拉取按钮。other：看的是哪位群友，他的登录过期了就先说一句（记录停在过期之前）。
    partner：只看一位 UP 时，他的专武，或者这把武器是谁的专武。"""
    if other is not None:
        from plugins import skland_auto_gacha  # 用到时才导入：不依赖插件的加载顺序

        if skland_auto_gacha.login_lost(other):
            await answer(OTHER_RESCAN, reply_to=True)
    title = f"**抽卡记录** 当前：{shown}"
    rows = page_row(number, total, lambda i: f"/zmd抽卡记录 {shown} 第{i}页{suffix}")
    said = []
    if rows:
        title += PAGE_POSITION.format(number, total)
        said.append(PAGE_COMMANDS + "　".join(command for _, command in rows[0]))
    if partner:
        rows.append([(f"{partner}的卡池", f"/zmd抽卡记录 {partner}{suffix}")])
        said.append(f"{partner}的卡池：{rows[-1][0][1]}")
    others = [(name, f"/zmd抽卡记录 {name}{suffix}") for name in kinds if name != shown]
    if others:
        rows.append(others)
        said.append("其他卡池：" + "　".join(command for _, command in others))
    if other is None:
        rows.append([("拉取最新记录", f"/zmd抽卡记录更新{suffix}")])
    if hint:
        title += f"\n{escaped(hint)}"
        said.append(hint)
    if rows:
        await send_buttons(title, rows, fallback="\n".join(said))


def _still_syncing(owner: int) -> str:
    from plugins.skland_bind_sign import still_syncing  # 在本插件之后加载

    return still_syncing(owner, "ef")


@command("zmd抽卡记录", "终末地抽卡记录", "ef抽卡记录", rule=asks_pulls("endfield", KINDS))
async def show_pulls(asked: Asked, owner: MemberId, session: AsyncSession) -> None:
    wanted = pulls_asked(asked, "endfield", KINDS)
    if wanted.refusal:
        await finish(wanted.refusal, reply_to=True)
    if wanted.at is None and (wait := _still_syncing(owner)):
        await finish(wait, at_sender=True)
    await show(owner, session, wanted)


@command("zmd抽卡记录更新", "终末地抽卡记录更新", "ef抽卡记录更新", rule=with_role)
async def fetch_pulls(asked: Asked, owner: MemberId, session: AsyncSession) -> None:
    if wait := _still_syncing(owner):
        await finish(wait, at_sender=True)
    await show(owner, session, PullsAsked(role=role_index(asked)), update=True)
