"""/zmd抽卡记录 和 /zmd抽卡记录更新：本项目的终末地抽卡页面。

nonebot-plugin-skland 0.7.2 把页面换成了每次查询都同步、在浏览器里切成固定高度分页的版本。
本项目保留成员熟悉的行为：

  /zmd抽卡记录        显示已保存的记录（快，不请求游戏服务器）；
  /zmd抽卡记录更新    先拉取新的官方记录（读法和每晚的同步相同，plugins/skland_auto_gacha），再显示；
  /zmd抽卡记录 武器池  只看一类卡池（限定池、武器池、其他卡池；选项 -k）；

用本地的终末地模板绘制（抽数里程碑的赠礼、免费十连、记录开始的日期）。只有数据访问方式跟随
上游：记录属于某个角色（`character_id`），这个角色是成员的默认角色，或者用 -r 选的角色。

一张图只放一类卡池：
  限定池和武器池     放得下就一列卡池，太高了就分成两列，再到三列，
                      三列仍放不下就分页（限定池 1/2、2/2 ……）；
  其他卡池            常驻池（一次性的新手池放在它下面）以及以后出现的其他类型，
                      每类一列，一张图三列。

限定池包含所有可能出限定干员的卡池：限定寻访、辉光庆典（联合寻访）和重构寻访，最新的在前。
限定寻访里当期 UP 干员算 UP；辉光庆典和重构寻访里每个限定干员都算 UP（plugins/skland_limited.py），
卡池卡片和限定池的统计数字都是这样算。

重构寻访（复刻卡池，卡池 id 为 "rerun_chr_..."）分组后单独一个列表，而不是算进常驻池。
复刻武器池（"rerun_wpn_..."）同样从常驻池挪到武器池里。
“放得下”是指成图的像素高度（MAX_HEIGHT_PX）。各卡池的高度先在浏览器里测量：页面排好版但不绘制。

记录一次只显示一类的一页，默认第一页。点图后的按钮翻页，也可以发 /zmd抽卡记录 武器池 第2页。
不带参数的指令什么都不画：它回答记录里每一类卡池各一个按钮，
另有一个拉取最新记录的按钮；选中的那一类会被画出来，其他类的按钮跟在下面。看别人的记录
（/zmd抽卡记录 @群友）也一样，只是引用指令回复、没有拉取按钮；按钮里放不了真的 @，带一个编号认人
（plugins.strict_command.code_for）。快捷指令按整句匹配、接不住后面的 @ 和编号，
这两种写法由下面的 others_command 另接。

上游的处理函数作为模块属性被替换（上游每次调用都会重新查找它），它的 `efgacha` 子指令找回了
0.7.2 去掉的 `-u` 选项，并支持 -k 和 -p。
"""

from __future__ import annotations

import asyncio
import contextlib
import functools
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

from nonebot import logger, on_command
from nonebot.adapters import Bot, Event, Message
from nonebot.exception import MatcherException
from nonebot.matcher import current_matcher
from nonebot.params import CommandArg
from playwright.async_api import TimeoutError as PageTimeout
from nonebot_plugin_alconna import Args, At, Match, Option, UniMessage, command_manager
from nonebot_plugin_alconna.consts import ALCONNA_RESULT
from nonebot_plugin_orm import async_scoped_session
from nonebot_plugin_skland import render
from nonebot_plugin_skland.api import SklandAPI
from nonebot_plugin_skland.commands import endfield as upstream_endfield
from nonebot_plugin_skland.commands.selection import check_user_character
from nonebot_plugin_skland.compact import open_html_page, template_to_html
from nonebot_plugin_skland.config import TEMPLATES_DIR, config
from nonebot_plugin_skland.data_source import ef_gacha_pool_data
from nonebot_plugin_skland.db_handler import get_character_gacha_records
from nonebot_plugin_skland.exception import SklandException
from nonebot_plugin_skland.filters import format_timestamp_md
from nonebot_plugin_skland.matcher import skland_command
from nonebot_plugin_skland.model import SkUser
from nonebot_plugin_skland.schemas.endfield.gacha.pool import EfGachaPoolInfo
from nonebot_plugin_skland.schemas.endfield.gacha.statistics import EfGroupedGachaRecord
from nonebot_plugin_skland.schemas import CRED
from nonebot_plugin_skland.services.auth import CredentialState, refresh_credentials
from nonebot_plugin_skland.services.gacha import group_ef_gacha_records
from nonebot_plugin_user import UserSession, get_user
from sqlalchemy import update as sql_update

from plugins import ef_theme, skland_limited
from plugins.quick_buttons import PAGE_COMMANDS, PAGE_POSITION, page_row, plain, send_buttons
from plugins.shared import heybox_hint, heybox_hints_left
from plugins.skland_pools import POOL_CONTENT_URL
from plugins.strict_command import AT_TO_VIEW, CODE_EXPIRED, MENTION_NOT_SEEN, about_kind, about_member, code_for, member_of, member_or_number, typed_mention

LOCAL_DIR = Path(__file__).with_name("templates")
TEMPLATE = "ef_gacha.html.jinja2"
COLUMN_WIDTH, COLUMN_GAP, PAGE_PADDING = 250, 10, 18  # CSS 像素；卡池卡片总是这么宽
MAX_COLUMNS = 3
# 按列数决定的设备缩放：窄图画得大一些，在手机上仍然清晰。
SCALE = {1: 2.5, 2: 2.0, 3: 1.5}
# 发送的图片最大高度，按绘制后的像素算。WebP 每边上限 16383 像素；卡池很多的成员的页面
# 几周来都差不多这么高，发到 QQ 没问题。
MAX_HEIGHT_PX = 15000
# 其他卡池那张图的各列，每列是叠放其中的 (类型, 标题) 列表；这里没列出的类型，以它的卡池名单独一列。
OTHER_COLUMNS = ((("standard", "常驻池"), ("beginner", "新手池")),)
CN = timezone(timedelta(hours=8))
PAGE_HELP = "查看该类卡池的第几页"
NO_RECORDS = "暂无抽卡记录，请先发送 /zmd抽卡记录更新 拉取数据"
OTHER_NO_RECORDS = "对方还没有保存的终末地抽卡记录"
NO_TOKEN = "这个角色所属的森空岛账号没有保存登录凭证，无法拉取抽卡记录。请重新发送 /skl绑定 扫码"
FETCHED = "已拉取最新记录，新增 {} 条"
SYNC_FAILED = "抽卡记录拉取失败，请稍后再试。如果一直失败，可能是登录凭证过期了，重新发送 /skl绑定 扫码即可"


# ── 上游没有数据的模板值 ───────────────────────────


def _gift_rules() -> dict:
    """卡池 id -> 里程碑赠礼，来自 wiki 索引（plugins.endfield_wiki.data.build_gacha_gifts）。"""
    with contextlib.suppress(Exception):
        from plugins import endfield_wiki

        loaded = endfield_wiki._resolver()
        return ((loaded[0] if loaded else {}).get("calendar") or {}).get("gifts") or {}
    return {}


def gacha_extras(record) -> dict:
    """每个卡池的赠礼，以及记录从哪里开始。

    ef_gifts：{卡池 id: {n: [赠礼]}}：该卡池第 n 次付费抽卡触发的赠礼。
    """
    rules = _gift_rules()
    gifts: dict[str, dict[int, list]] = {}
    first, imported = None, 0
    for pool in record.all_pools:
        for group in pool.records:
            first = group.gacha_ts if first is None else min(first, group.gacha_ts)
            imported += sum(1 for pull in group.pulls if pull.seq_id < 0)  # 由 heybox_import 重建的行
        paid = pool.paid_pulls
        for rule in rules.get(pool.pool_id, []):
            at, n = rule["at"], 0
            while at <= paid:
                gifts.setdefault(pool.pool_id, {}).setdefault(at, []).append({**rule["items"][n % len(rule["items"])], "at": at})
                if not rule["every"]:
                    break
                at, n = at + rule["every"], n + 1
    return {
        "ef_gifts": gifts,
        "ef_since": datetime.fromtimestamp(first, CN).strftime("%Y-%m-%d") if first else "",
        "ef_imported": imported,
    }


# ── 记录：上游的分组，加以修正 ─────────────────────────


class Record(EfGroupedGachaRecord):
    """上游分好组的记录（重构寻访已单独成组），限定池的统计改为三类合在一起。"""

    # 限定池的统计数字：限定寻访、辉光庆典和重构寻访合在一起；共享的小保底沿用上游的（只算限定寻访）

    @property
    def limited_pools(self) -> list[EfGachaPoolInfo]:
        return sorted(self.special_pools + self.joint_pools + self.rerun_pools, key=_newest, reverse=True)

    @property
    def paid_total(self) -> int:
        """不含免费十连的总抽数：记录页的 TOTAL 和选卡池的菜单都用它。"""
        return sum(pool.paid_pulls for pool in self.all_pools)

    @property
    def special_total_six(self) -> int:
        return sum(pool.total_six_stars for pool in self.limited_pools)

    @property
    def special_total_spook(self) -> int:
        return sum(pool.total_six_spook or 0 for pool in self.limited_pools)  # 不知道 UP 的卡池（None）不计歪

    @property
    def special_up_avg(self) -> float | None:
        return skland_limited.up_avg(self.special_pools, self.joint_pools + self.rerun_pools)

    # 武器池：沿用 0.7.2 的算法和属性名（模板在用），见 skland_limited

    @property
    def weapon_total_spook(self) -> int:
        return sum(p.total_six_stars - skland_limited.up_count([p]) for p in self.weapon_pools)

    @property
    def weapon_up_count(self) -> int:
        return skland_limited.up_count(self.weapon_pools)

    @property
    def weapon_up_avg(self) -> float:
        return skland_limited.weapon_up_avg(self.weapon_pools)

    @property
    def weapon_pity(self) -> int:
        return skland_limited.weapon_pity(self.weapon_pools)

    @property
    def rerun_pity(self) -> int:
        """重构寻访的 80 抽保底，像限定寻访一样在它的各个卡池之间继承。"""
        return skland_limited.pity(self.rerun_pools)


def _newest(pool) -> int:
    return max((group.gacha_ts for group in pool.records), default=0)


def regroup(grouped: EfGroupedGachaRecord) -> Record:
    """上游的分组换成 Record（同样的各组卡池）。"""
    return Record(**{name: list(getattr(grouped, name)) for name in type(grouped).model_fields})


# ── 图片 ───────────────────────────────────────────────────────


@dataclass
class Section:
    title: str
    pools: list


@dataclass
class Column:
    sections: list[Section]


@dataclass
class Sheet:
    """一张图。"""

    kind: str  # "special" | "weapon" | "other"
    title: str
    columns: list[Column]
    tiles: tuple[str, ...] = ()
    part: str = ""  # 一类卡池需要好几张图时为 "1/2" 这样的编号
    scale: float = 0.0  # 设备缩放；没有指定时按列数决定（同一组图片共用一个）
    label: str = field(init=False, default="")

    def __post_init__(self) -> None:
        self.label = f"{self.title} {self.part}".strip()
        self.scale = self.scale or SCALE[min(len(self.columns), MAX_COLUMNS)]

    @property
    def width(self) -> int:
        return len(self.columns) * COLUMN_WIDTH + (len(self.columns) - 1) * COLUMN_GAP

    @property
    def page_width(self) -> int:
        return self.width + 2 * PAGE_PADDING

    @property
    def col_width(self) -> int:
        return COLUMN_WIDTH

    @property
    def padding(self) -> int:
        return PAGE_PADDING


def _kind(pool) -> str:
    """武器按实际抽到的归类，所有能出限定干员的卡池都算限定池；其余用上游的分类。"""
    if pool.pool_type == "weapon":
        return "weapon"
    return "special" if skland_limited.is_limited(pool) else pool.pool_category


def _split(heights: list[float], columns: int) -> list[list[int]]:
    """把连续的卡池分成 `columns` 段，让最高的一段尽可能矮。"""
    def runs(cap: float) -> list[list[int]]:
        out, total = [[]], 0.0
        for i, h in enumerate(heights):
            if out[-1] and total + COLUMN_GAP + h > cap:
                out.append([])
                total = 0.0
            total += h + (COLUMN_GAP if len(out[-1]) else 0)
            out[-1].append(i)
        return out

    low, high = max(heights), sum(heights) + COLUMN_GAP * len(heights)
    for _ in range(40):
        middle = (low + high) / 2
        low, high = (low, middle) if len(runs(middle)) <= columns else (middle, high)
    return runs(high)


def arrange(heights: list[float], chrome: float, counts: tuple[int, ...] = tuple(range(1, MAX_COLUMNS + 1))) -> list[list[list[int]]]:
    """一类卡池的：图片 -> 列 -> 卡池编号。

    `heights`：各卡池卡片的高度（CSS 像素），按显示顺序；`chrome`：页面上其他所有部分。
    按 `counts` 依次试列数：图片能保持在 MAX_HEIGHT_PX 以下就一列，否则两列，再否则三列；再多的卡池
    接着放到更多的三列图片里。单个卡池比整张图还高时，仍然单独占一列。
    """
    for columns in counts:
        runs = _split(heights, columns)
        tallest = max(sum(heights[i] for i in run) + COLUMN_GAP * (len(run) - 1) for run in runs)
        if (chrome + tallest) * SCALE[len(runs)] <= MAX_HEIGHT_PX or len(heights) == 1:
            return [runs]
    room = MAX_HEIGHT_PX / SCALE[MAX_COLUMNS] - chrome
    runs, total = [[]], 0.0
    for i, h in enumerate(heights):
        if runs[-1] and total + COLUMN_GAP + h > room:
            runs.append([])
            total = 0.0
        total += h + (COLUMN_GAP if runs[-1] else 0)
        runs[-1].append(i)
    return [runs[i : i + MAX_COLUMNS] for i in range(0, len(runs), MAX_COLUMNS)]


def _templates(record, sheet: Sheet, *, avatar_url: str, nickname: str, role_id: str, extras: dict) -> dict:
    return {
        "avatar_url": avatar_url,
        "record": record,
        "character": SimpleNamespace(nickname=nickname, role_id=role_id),
        "view": sheet,
        "ef_fonts": ef_theme.fonts_css(),
        **extras,
    }


# 干员和武器图片来自 AKEData：新版本上线当天它就有新图，而插件自己的来源（endfieldtools.dev）
# 在 1.6 上线当天对祀和玉中身还返回 404。地址用资料库的拼法，和资料卡始终一致。


def item_icon(item_id: str) -> str:
    """干员（chr_…）或武器（wpn_…）的图片；武器的图片名取自 wiki 索引（有几个和 id 不同）。"""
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
# 保存在 data/skland_ef_theme/pool_art。
WEAPON_BANNER_BG = "https://web.hycdn.cn/endfield/webview/_gacha/assets/img/weapon-banner-background.108fcc.png"
BANNER_SIZE = (1151, 146)
POOL_ART: dict[str, str] = {}  # 卡池 id -> 横幅图的 data: URL


def _art_dir() -> Path:
    import nonebot_plugin_localstore as store

    path = store.get_data_dir("skland_ef_theme") / "pool_art"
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


async def _fetch(client, url: str, cache: Path | None = None) -> bytes:
    if cache and cache.exists():
        return cache.read_bytes()
    response = await client.get(url)
    response.raise_for_status()
    if cache:
        cache.with_suffix(".tmp").write_bytes(response.content)
        cache.with_suffix(".tmp").replace(cache)
    return response.content


async def weapon_banner(client, pool_id: str, up6_banner: str) -> Path:
    """没有横幅图的武器池按游戏记录页面的画法拼出的横幅文件，拼过就直接用。"""
    cached = _art_dir() / f"{pool_id}.webp"
    if not cached.exists():
        background = await _fetch(client, WEAPON_BANNER_BG, cached.parent / "weapon-banner-background.png")
        banner = await asyncio.to_thread(compose_banner, background, await _fetch(client, up6_banner))
        cached.with_suffix(".tmp").write_bytes(banner)
        cached.with_suffix(".tmp").replace(cached)
        logger.info(f"Endfield pool banner drawn for {pool_id} from the official up6_banner")
    return cached


async def _pool_art(pools, server_id: str) -> None:
    """为没有横幅图的武器池填好 POOL_ART。"""
    import base64

    import httpx

    wanted = [p for p in pools if not p.up6_img and p.pool_type == "weapon" and p.pool_id not in POOL_ART]
    if not wanted:
        return
    folder = _art_dir()
    async with httpx.AsyncClient(timeout=httpx.Timeout(20, connect=5), follow_redirects=True) as client:
        for pool in wanted:
            cached = folder / f"{pool.pool_id}.webp"
            if not cached.exists():
                response = await client.get(POOL_CONTENT_URL, params={"pool_id": pool.pool_id, "server_id": server_id, "lang": "zh-cn"})
                data = (response.json().get("data") or {}).get("pool") or {}
                if data.get("up6_image"):
                    pool.up6_img = data["up6_image"]  # 卡池表生成之后才公布的
                    continue
                if not data.get("up6_banner"):
                    continue
                await weapon_banner(client, pool.pool_id, data["up6_banner"])
            POOL_ART[pool.pool_id] = "data:image/webp;base64," + base64.b64encode(cached.read_bytes()).decode()


def pool_art(pool_id: str) -> str:
    return POOL_ART.get(pool_id, "")


FILTERS = {"format_timestamp_md": format_timestamp_md, "ef_charId_to_avatarUrl": item_icon, "ef_pool_art": pool_art}
_MEASURE = """async () => {
  await document.fonts.ready;
  const pools = [...document.querySelectorAll('.pool')].map(e => e.getBoundingClientRect().height);
  return {total: document.documentElement.scrollHeight, pools};
}"""


async def measure(record, sheet: Sheet, **context) -> tuple[list[float], float]:
    """（每个卡池卡片的高度，页面其余部分的高度），所有卡池放在同一列时测量。"""
    html = await template_to_html(str(LOCAL_DIR), TEMPLATE, filters=FILTERS, **_templates(record, sheet, **context))
    viewport = {"width": sheet.page_width, "height": 1}
    async with open_html_page(html, template_path=LOCAL_DIR.as_uri(), wait_until="domcontentloaded", device_scale_factor=1, viewport=viewport, base_url=TEMPLATES_DIR.as_uri()) as page:
        sizes = await page.evaluate(_MEASURE)
    heights = [float(h) for h in sizes["pools"]]
    return heights, float(sizes["total"]) - sum(heights) - COLUMN_GAP * max(0, len(heights) - 1)


# 按高度排版的两类：(类型, 图片标题, 统计块)；其余类型都放进 OTHER_TITLE 那几张图
MEASURED = (("special", "限定池", ("special",)), ("weapon", "武器池", ("weapon", "arsenal")))
OTHER_TITLE = "其他卡池"


def _by_kind(record, begin: int | None, limit: int | None) -> dict[str, list]:
    """类型 -> 卡池，按显示顺序。"""
    by_kind: dict[str, list] = {}
    for pool in record.all_pools:
        by_kind.setdefault(_kind(pool), []).append(pool)
    if "special" in by_kind:  # 限定寻访、辉光庆典和重构寻访来自三个列表
        by_kind["special"].sort(key=_newest, reverse=True)
    if begin is not None or limit is not None:  # -b / -l 仍然按每类分别数卡池
        by_kind = {kind: pools[begin or 0 : limit] for kind, pools in by_kind.items()}
    return by_kind


def kinds_of(record, *, begin: int | None = None, limit: int | None = None) -> list[str]:
    """记录里有的卡池类型（图片的标题），按显示顺序；和 plan 画出的一样，但不用浏览器。"""
    by_kind = _by_kind(record, begin, limit)
    kinds = [title for kind, title, _ in MEASURED if by_kind.pop(kind, None)]
    return kinds + [OTHER_TITLE] if any(by_kind.values()) else kinds


async def _measured_sheets(record, kind: str, title: str, tiles: tuple[str, ...], pools: list, **context) -> list[Sheet]:
    """限定池或武器池：先在浏览器里量出各卡池的高度，再分列、分图。"""
    try:
        heights, chrome = await measure(record, Sheet(kind, title, [Column([Section(title, pools)])], tiles), **context)
        pictures = arrange(heights, chrome) if len(heights) == len(pools) else [[list(range(len(pools)))]]
    except Exception as e:  # 一列很高也仍然是一张正确的图
        logger.warning(f"Endfield gacha page: layout not measured ({type(e).__name__}: {e})")
        pictures = [[list(range(len(pools)))]]
    sheets = []
    for n, runs in enumerate(pictures, 1):
        columns = [Column([Section(title if not i else f"{title} 续", [pools[j] for j in run])]) for i, run in enumerate(runs)]
        several = len(pictures) > 1  # 这种情况下每张图都按三列定尺寸，最后一张也是
        sheets.append(Sheet(kind, title, columns, tiles if n == 1 else (), f"{n}/{len(pictures)}" if several else "", SCALE[MAX_COLUMNS] if several else 0.0))
    return sheets


def _other_sheets(by_kind: dict[str, list]) -> list[Sheet]:
    """其余类型：OTHER_COLUMNS 里的叠成一列，其他每类一列，一张图三列。"""
    others: list[tuple[tuple[str, ...], Column]] = []  # (列里的类型, 列)
    for stacked in OTHER_COLUMNS:
        sections = [(kind, Section(title, by_kind.pop(kind))) for kind, title in stacked if by_kind.get(kind)]
        if sections:
            others.append((tuple(kind for kind, _ in sections), Column([section for _, section in sections])))
    others += [((), Column([Section(pools[0].pool_name, pools)])) for pools in by_kind.values() if pools]
    groups = [others[i : i + MAX_COLUMNS] for i in range(0, len(others), MAX_COLUMNS)]
    return [
        Sheet("other", OTHER_TITLE, [column for _, column in group], tuple(kind for kinds, _ in group for kind in kinds), f"{n}/{len(groups)}" if len(groups) > 1 else "")
        for n, group in enumerate(groups, 1)
    ]


async def plan(record, *, begin: int | None = None, limit: int | None = None, kind: str | None = None, **context) -> list[Sheet]:
    """这份记录的图片，按发送顺序排列；给了 `kind`（图片标题）时只排那一类，也只测量那一类。"""
    by_kind = _by_kind(record, begin, limit)
    sheets: list[Sheet] = []
    for key, title, tiles in MEASURED:
        pools = by_kind.pop(key, [])
        if pools and kind in (None, title):
            sheets += await _measured_sheets(record, key, title, tiles, pools, **context)
    return sheets + _other_sheets(by_kind) if kind in (None, OTHER_TITLE) else sheets


async def render_sheet(record, sheet: Sheet, **context) -> bytes:
    # render.template_to_pic 在调用时才查找：skland_compact_images 会把图片转成 WebP。
    return await render.template_to_pic(
        template_path=str(LOCAL_DIR),
        template_name=TEMPLATE,
        templates=_templates(record, sheet, **context),
        filters=FILTERS,
        pages={"viewport": {"width": sheet.page_width, "height": 1}, "base_url": TEMPLATES_DIR.as_uri()},
        device_scale_factor=sheet.scale,
        screenshot_timeout=config.render_timeout,
    )


async def render_one(
    record: Record, *, kind: str, page: int | None, avatar_url: str, nickname: str, role_id: str,
    begin: int | None = None, limit: int | None = None,
) -> tuple[Sheet, bytes, int, int] | None:
    """量完这一类卡池才能确定页数，只渲染所选页，返回排版、图片、实际页码和总页数。"""
    try:
        extras = gacha_extras(record)
    except MatcherException:
        raise
    except Exception as e:  # 页面照样渲染，只是没有那些标记
        logger.warning(f"Endfield gacha page: extras unavailable: {type(e).__name__}")
        extras = {"ef_gifts": {}, "ef_since": "", "ef_imported": 0}
    context = {"avatar_url": avatar_url, "nickname": nickname, "role_id": role_id, "extras": extras}
    sheets = await plan(record, begin=begin, limit=limit, kind=kind, **context)
    if not sheets:
        return None
    total = len(sheets)
    number = min(max(page or 1, 1), total)
    sheet = sheets[number - 1]
    return sheet, await render_sheet(record, sheet, **context), number, total


# ── 指令 ────────────────────────────────────────────────────────


def _update_requested() -> bool:
    matcher = current_matcher.get(None)
    result = getattr(matcher.state.get(ALCONNA_RESULT), "result", None) if matcher else None
    return bool(result and result.find("efgacha.update"))


KINDS = (*(title for _, title, _ in MEASURED), OTHER_TITLE)  # 图片的标题，也是 -k 接受的值


def _kind_requested() -> str | None:
    matcher = current_matcher.get(None)
    result = getattr(matcher.state.get(ALCONNA_RESULT), "result", None) if matcher else None
    value = result.query("efgacha.kind.kind") if result else None
    return str(value) if value else None


def _page_requested() -> int | None:
    matcher = current_matcher.get(None)
    result = getattr(matcher.state.get(ALCONNA_RESULT), "result", None) if matcher else None
    value = result.query("efgacha.page.page") if result else None
    return int(value) if value is not None else None


def kind_menu(
    kinds: list[str], suffix: str, total: int, fetched: int | None = None, *, own: bool = True
) -> tuple[str, list[list[tuple[str, str]]]]:
    """还没画任何东西之前给成员的选项：记录里每类卡池一个按钮，外加一个拉取最新记录的按钮，
    刚拉取过时（`fetched` 是新增的记录数）和看群友的记录时（只有本人能拉取）除外。
    `suffix`：按钮指令的结尾，自己的是角色序号，群友的是编号（见 strict_command.code_for）。"""
    title = f"**抽卡记录** {FETCHED.format(fetched)}。选一个卡池查看" if fetched is not None else f"**抽卡记录** 共 {total} 抽，选一个卡池查看"
    rows = [[(kind, f"/zmd抽卡记录 {kind}{suffix}") for kind in kinds]]
    if fetched is None and own:
        rows.append([("拉取最新记录", f"/zmd抽卡记录更新{suffix}")])
    return title, rows


async def _pool_marks(gacha_data, server_id: str) -> None:
    """有 UP 的卡池的 UP 干员 / 武器：先查本地表，查不到再问游戏的 API。"""
    pools = gacha_data.special_pools + gacha_data.joint_pools + gacha_data.weapon_pools + gacha_data.rerun_pools
    for pool in pools:
        local_pool = ef_gacha_pool_data.get_pool(pool.pool_id)
        if local_pool:
            pool.up_six_chars = local_pool.up_six_char_ids
            pool.up6_img = local_pool.up6_image or local_pool.rotate_image
            pool.up6_name = local_pool.up_six_display_name
            continue
        try:
            content = await SklandAPI.get_ef_gacha_content(pool.pool_id, server_id)
            pool.up_six_chars = content.pool.up_six_char_ids
            pool.up6_img = content.pool.up6_image or content.pool.rotate_image
            pool.up6_name = content.pool.up_six_display_name
        except Exception as e:
            logger.warning(f"Endfield pool metadata unavailable: {type(e).__name__}")
    try:
        await _pool_art(pools, server_id)
    except Exception as e:  # 卡片画出来没有横幅图
        logger.warning(f"Endfield pool art unavailable: {type(e).__name__}")


async def ef_gacha_history_handler(user_session: UserSession, *args, **kwargs) -> None:
    """出图或发送意外出错时，至少告诉成员没成功（不能一声不响）。森空岛的错误照旧交给上游；
    截图超时由 skland_compact_images 说过了，这里不再重复。"""
    try:
        await _ef_gacha_history(user_session, *args, **kwargs)
    except (MatcherException, SklandException, PageTimeout):
        raise
    except Exception as e:
        logger.warning(f"Endfield gacha page failed: {type(e).__name__}")
        await UniMessage.text("抽卡记录图片生成失败，请稍后再试").send(reply_to=True)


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


async def _role_card(session, credentials: CredentialState, account: tuple[int, int], remote_user_id: str, role_id: str, server_id: str, character_id: int) -> tuple[str, float | None]:
    """（头像，建号时间），取自森空岛的角色卡，建号时间记下来；令牌刷新过就存回去。取不到时为（""，None）。"""

    @refresh_credentials
    async def card(state: CredentialState):
        return await SklandAPI.endfield_card(CRED(cred=state.cred, token=state.cred_token), user_id=remote_user_id, role_id=role_id, server_id=server_id)

    original = (credentials.cred, credentials.cred_token)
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
        if (credentials.cred, credentials.cred_token) != original:
            account_id, owner_id = account
            await session.execute(
                sql_update(SkUser)
                .where(SkUser.id == account_id, SkUser.owner_id == owner_id)
                .values(cred=credentials.cred, cred_token=credentials.cred_token)
                .execution_options(synchronize_session=False)
            )
            await session.commit()
    if created is not None:
        _created[(character_id, role_id)] = created
    return avatar_url, created


async def _ef_gacha_history(
    user_session: UserSession,
    session: async_scoped_session,
    begin: Match[int],
    limit: Match[int],
    target: Match[At | int],
    bot: Bot,
    *,
    role_index: int | None = None,
    kind: str | None = None,
    page: int | None = None,
) -> None:
    update = _update_requested()
    if target.available and not isinstance(target.result, At):  # 号码（/skland efgacha 12345）：只认 @，也不为随手写的号码建成员
        await UniMessage.text(AT_TO_VIEW).send(reply_to=True)
        return
    viewer_id = user_session.user_id  # 回滚之后成员对象就过期了，再读编号会 MissingGreenlet：开头先取成普通值
    target_id = (await get_user(user_session.platform, str(target.result.target))).id if target.available else viewer_id
    selected = await check_user_character(target_id, user_session, session, app_code="endfield", role_index=role_index)
    if selected is None:  # 原因已经发给成员了
        return
    user, character = selected
    # 从这里开始只用普通值：在发出任何请求之前读事务就结束了。
    account_id, owner_id, remote_user_id = user.id, user.owner_id, user.skland_user_id
    credentials = CredentialState(user.access_token, user.cred, user.cred_token)
    character_id, uid = character.id, character.uid
    role_id, server_id, nickname = character.role_id, character.channel_master_id, character.nickname
    await session.rollback()

    new_count = 0
    if update:
        if not credentials.access_token:
            await UniMessage(NO_TOKEN).send(at_sender=True)
            return
        from plugins import heybox_import, skland_auto_gacha  # 用到时才导入：不依赖插件的加载顺序

        synced = SimpleNamespace(id=character_id, uid=uid, channel_master_id=server_id, role_id=role_id)
        try:
            new_count = await skland_auto_gacha.sync_role(owner_id, synced, credentials.access_token)
        except SklandException as e:
            logger.warning(f"Endfield gacha update failed: {type(e).__name__}")
            await UniMessage(SYNC_FAILED).send(at_sender=True)
            return
        if isinstance(new_count, str):  # 拉取期间解绑了，或者换了绑定
            logger.warning(f"Endfield gacha update not saved: {new_count}")
            await UniMessage(SYNC_FAILED).send(at_sender=True)
            return
        if new_count:  # 新行不经过 ORM：导入的小黑盒行照样按新的官方行重建
            heybox_import.official_rows_added(character_id)
    records = await get_character_gacha_records(character_id, session)
    earliest, imported = min((r.gacha_ts for r in records), default=None), any((r.pos or 0) < 0 for r in records)  # 会话结束前先取出来
    gacha_data = regroup(group_ef_gacha_records(records))
    await session.rollback()
    if not gacha_data.total_pulls:
        await UniMessage.text("已拉取，暂时没有抽卡记录" if update else OTHER_NO_RECORDS if target.available else NO_RECORDS).send(reply_to=True)
        return
    kind = kind or _kind_requested()
    if page is None:
        page = _page_requested()
    # 自己的、群友的记录都一次只显示一类卡池，
    # 不带类型的指令回答可选的类型：选中之前什么都不画，也用不到卡池图和头像。
    own = not target.available
    menu = kind is None
    # 小黑盒提醒只对看自己记录的人说，还没说满次数时要看建号时间（角色卡上，取到过就记着）
    hinting = own and earliest is not None and not imported and heybox_hints_left(character_id)
    role_card = functools.partial(_role_card, session, credentials, (account_id, owner_id), remote_user_id, role_id, server_id, character_id)
    key = (character_id, role_id)
    created = _created.get(key)
    # 菜单只为提醒的建号时间取角色卡（那时现取）；画卡池页时头像 AVATAR_TTL 秒内取过就接着用
    card = await _avatar_of(role_card, key, fresh=menu) if not menu or (hinting and created is None) else None
    avatar_url, created = card or ("", created)
    hint = heybox_hint(earliest, imported, "endfield", created, character_id) if hinting else ""
    role = f" 角色{role_index}" if role_index is not None else ""
    # 按钮里放不了真的 @：看群友的记录时按钮带编号，编号记着是谁、哪个角色
    suffix = role if own else f" #{code_for('endfield', str(target.result.target), role_index)}"
    span = dict(begin=begin.result if begin.available else None, limit=limit.result if limit.available else None)
    kinds = kinds_of(gacha_data, **span)
    if not kinds:
        await UniMessage.text(NO_RECORDS).send(reply_to=True)
        return
    if kind is None:
        title, rows = kind_menu(kinds, suffix, gacha_data.paid_total, new_count if update else None, own=own)
        # 无文字兜底：按钮被拒时下面改画第一类，其他类在图后用文字列出
        if await send_buttons(title + (f"\n{plain(hint)}" if hint else ""), rows):
            logger.info(f"Endfield gacha: kinds offered {kinds}, {gacha_data.total_pulls} pulls, {new_count} new")
            return
        kind = kinds[0]
        if card is None:
            avatar_url, _ = await _avatar_of(role_card, key)
    await _pool_marks(gacha_data, server_id)
    skland_limited.mark(gacha_data.limited_pools)
    picture = await render_one(
        gacha_data, kind=kind, page=page, avatar_url=avatar_url, nickname=nickname, role_id=role_id, **span
    )
    if picture is None:
        await UniMessage.text(f"没有「{kind}」的抽卡记录，可以看的有：{'、'.join(kinds)}").send(reply_to=True)
        return
    sheet, image, number, total = picture
    await UniMessage.image(raw=image).send(at_sender=own, reply_to=not own)
    try:  # 图已经发出去了：后面补的一句和按钮发不出时只记一条，不再说“生成失败”
        if target_id != viewer_id:  # 对方的记录停在登录过期之前（/skland efgacha @自己 不算对方）
            from plugins import skland_auto_gacha  # 用到时才导入：不依赖插件的加载顺序
            from plugins.skland_shortcuts import OTHER_RESCAN

            if skland_auto_gacha.login_lost(target_id):
                await UniMessage.text(OTHER_RESCAN).send(reply_to=True)
        shown = sheet.title
        title = f"**抽卡记录** 当前：{shown}"
        rows = page_row(number, total, lambda i: f"/zmd抽卡记录 {shown} 第{i}页{suffix}")
        said = []
        if rows:
            title += PAGE_POSITION.format(number, total)
            said.append(PAGE_COMMANDS + "　".join(command for _, command in rows[0]))
        others = [(name, f"/zmd抽卡记录 {name}{suffix}") for name in kinds if name != shown]
        if others:
            rows.append(others)
            said.append("其他卡池：" + "　".join(command for _, command in others))
        if own:
            rows.append([("拉取最新记录", f"/zmd抽卡记录更新{role}")])
        if hint:
            title += f"\n{plain(hint)}"
            said.append(hint)
        if rows:
            await send_buttons(title, rows, fallback="\n".join(said))
    except MatcherException:
        raise
    except Exception as e:
        logger.warning(f"Endfield gacha: what follows the picture not sent: {type(e).__name__}")
    logger.info(
        f"Endfield gacha page sent: {gacha_data.total_pulls} pulls "
        f"(characters {gacha_data.char_total_pulls} + weapons {gacha_data.weapon_total_pulls}), {new_count} new, "
        f"{sheet.label} x{len(sheet.columns)}, page {number}/{total}"
    )


others_command = on_command("zmd抽卡记录", aliases={"终末地抽卡记录", "ef抽卡记录"}, rule=member_or_number, priority=5, block=True)


@others_command.handle()
async def _(event: Event, user_session: UserSession, session: async_scoped_session, bot: Bot, arg: Message = CommandArg()) -> None:
    """/zmd抽卡记录 @群友（可再带角色序号）；@ 自己就是看自己的。只写号码的，告诉他要 @。
    看群友记录时按钮带编号认出是谁、哪个角色，翻页时页码在编号前面。"""
    asked, kind, page = about_member(arg), None, None
    if asked is None and (picked := about_kind(arg)) is not None:
        kind, code, page = picked
        if (asked := member_of("endfield", code)) is None:
            await UniMessage.text(CODE_EXPIRED).send(reply_to=True)  # 查别人的：引用指令回复
            await others_command.finish()
    if asked is None:
        await others_command.finish(MENTION_NOT_SEEN if typed_mention(arg) else AT_TO_VIEW)
    at, role_index = asked
    nothing = Match(None, False)
    target = nothing if at == event.get_user_id() else Match(At("user", at), True)
    await ef_gacha_history_handler(
        user_session, session, nothing, nothing, target, bot, role_index=role_index, kind=kind, page=page
    )


# ── 安装 ───────────────────────────────────────────────────────

_upstream_handler = upstream_endfield.ef_gacha_history_handler
if getattr(_upstream_handler, "_local_gacha_page", False):
    raise RuntimeError("Endfield gacha page already installed")
ef_gacha_history_handler._local_gacha_page = True
upstream_endfield.ef_gacha_history_handler = ef_gacha_history_handler

_efgacha = next(option for option in skland_command.options if getattr(option, "name", "") == "efgacha")
if not any("update" in getattr(option, "aliases", ()) or getattr(option, "name", "") == "--update" for option in _efgacha.options):
    with command_manager.update(skland_command):
        _efgacha.options.append(Option("-u|--update|update", help_text="先从官方接口拉取最新记录再展示"))
if not any(getattr(option, "name", "") == "--kind" for option in _efgacha.options):
    with command_manager.update(skland_command):
        _efgacha.options.append(Option("-k|--kind|kind", Args["kind", str], help_text="只看一种卡池：限定池、武器池、其他卡池"))
if not any(getattr(option, "name", "") == "--page" for option in _efgacha.options):
    with command_manager.update(skland_command):
        _efgacha.options.append(Option("-p|--page|page", Args["page", int], help_text=PAGE_HELP))


def verify() -> None:
    """启动时检查处理函数以及更新、卡池和页码选项。"""
    if upstream_endfield.ef_gacha_history_handler is not ef_gacha_history_handler:
        raise RuntimeError("Endfield gacha page handler was replaced")
    prefix = next(iter(skland_command.prefixes), "")
    if not skland_command.parse(f"{prefix}skland efgacha -u").find("efgacha.update"):
        raise RuntimeError("Endfield gacha -u option is not active")
    if skland_command.parse(f"{prefix}skland efgacha -k {KINDS[1]}").query("efgacha.kind.kind") != KINDS[1]:
        logger.warning("Endfield gacha -k option is not active: a kind of pool cannot be asked for by name")
    if skland_command.parse(f"{prefix}skland efgacha -k {KINDS[1]} -p 2").query("efgacha.page.page") != 2:
        logger.warning("Endfield gacha -p option is not active: a page cannot be requested")
