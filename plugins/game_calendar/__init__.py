"""终末地和明日方舟的活动日历及开放通知。

/zmd活动   /终末地活动 /zmd日历 ...        终末地：正在开放和即将开放的活动，以及卡池
/mrfz活动  /明日方舟活动 /粥活动 /舟日历 ... 明日方舟，内容同上
/活动      /日历                            两款游戏；先用按钮问看哪一款：其中一款，或两款都看；
                                            按钮发不出时直接发两款
/全部活动  /所有活动 /两款活动               两款游戏，不再询问
/活动通知预览 [明日方舟]  （超级用户）        下一个将开放活动的通知，只发到当前会话

每分钟看一次两边的日历：开放时间已过的活动，会在每个群发一张带截止时间的通知图。
几点开放就几点通知，半夜也一样。所有时间均为 Asia/Shanghai。

两款游戏都读游戏内的官方公告，再加上解包的游戏数据：终末地用图鉴索引里的日历，明日方舟用 arknights.py 读的数据表。
明日方舟还列「制作组通讯」里写着、只知道哪一旬的活动（services/ark_ahead.py），正式的公告出来就移走。
终末地还列下个版本开什么：来自官方的新版本导览页（services/guide.py），那一版的解包到了就撤下。
日历是一条时间线，哪天截止、哪天开启从上往下排（timeline.py 排时刻，render.py 画页面）。
每个游戏的图片都仿照该游戏自己的风格（themes.py），每个活动都显示该活动自己的横幅
（终末地：来自 AKEData 的游戏页签图；明日方舟：官方公告里的），
下载后存着；图鉴站的网址里没有版本，游戏更新后重新下载。
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx

from plugins import ef_theme
from plugins import endfield_wiki as wiki
from plugins import group_notice
from plugins.endfield_wiki import data as wiki_data
from plugins.shared import write_json
from plugins.skland.schemas.ef_gacha import EfGachaContentPool
from plugins.skland_ef_theme.gacha import weapon_banner
from plugins.skland_pools import POOL_CONTENT_URL, ef_gacha_pool_data
from plugins.skland_resource_resilience import renew_data
from priestess import Asked, Message, Work, answer, bot, command, finish, logger, on_message, send_buttons
from priestess.app import in_background, on_start, scheduler
from priestess.commands import COMMAND_ORDER
from priestess.paths import data_dir

from . import arknights, themes
from .render import WIDTH, Game, calendar_html, notice_html
from .schemas.arknights import Snapshot as ArkSnapshot
from .services import ark_ahead, ark_merge, ark_sources, guide, merge, sources
from .timeline import RENDER, coming_key, listed, open_now, soon_after, turned_permanent

CN = timezone(timedelta(hours=8))  # 北京时间
STATE_FILE = data_dir("game_calendar") / "announced.json"
ARKNIGHTS_FILE = data_dir("game_calendar") / "arknights.json"
ARKNIGHTS_NOTICES_FILE = data_dir("game_calendar") / "arknights_notices.json"
ARKNIGHTS_SOURCE = "ArknightsGameResource 游戏解包"
ENDFIELD_FILE = data_dir("game_calendar") / "endfield_sources.json"
ENDFIELD_REFRESH_MINUTES = 30
NOT_READY = "活动数据还没有同步好，请稍后再试"
NOT_DRAWN = "活动日历生成失败，请稍后再试"
POOL_ART_FILE = data_dir("game_calendar") / "endfield_pools.json"  # 卡池 id -> 官方卡池页返回的横幅 URL
POOL_ART_AGE, NO_ART_AGE = 6 * 3600, 3600  # 卡池页的一次结果保留多久；没有图的短一些：卡池可能刚开放，页面才认识它
ART_DIR = data_dir("game_calendar") / "img"  # 已下载的活动和卡池横幅
AHEAD_ART = ART_DIR / "ahead"  # 制作组通讯的横幅，用不到了的每半小时清一次
COMING_ART = ART_DIR / "coming"  # 下个版本的横幅，那一版的解包到了就整个删掉
ART_ATTEMPTS = 3
ART_SECONDS = 60  # 一次横幅请求从头到尾的上限：对方一点一点地发时 httpx 不算超时，出图和开放通知会一直等下去
ART_LIMIT = 4 * 1024 * 1024  # 字节；比这更大的不会是横幅
COLOR = re.compile(r"#[0-9a-fA-F]{6}")
SPRITE_NAME = re.compile(r"[A-Za-z0-9_]+")
REST = timedelta(minutes=5)  # 有群没发成时，隔这么久再补
GIVE_UP = timedelta(minutes=15)  # 别的群都收到了，补了这么久还不成的群就算了：后面的活动还等着通知
ARKNIGHTS_REFRESH_MINUTES = 30
NOTICES_SECONDS = 60  # 多久看一次方舟的公告列表；一次只有几 KB，新的、改过的才取正文
LATE_LIMIT = timedelta(hours=24)  # 晚于这个时间才发现的开放（停机、数据来迟）不再通知
# 群友可以写在 活动 / 日历 前面的词。
ENDFIELD_WORDS = ("zmd", "终末地", "终末", "endfield", "ef")
ARKNIGHTS_WORDS = ("mrfz", "明日方舟", "方舟", "arknights", "ark", "粥", "舟")
BOTH_WORDS = ("全部", "所有", "两款")  # 明说两款游戏都要：选择按钮的最后一个发的就是这个
COMMAND = re.compile(
    rf"^/\s*(?:(?P<endfield>{'|'.join(ENDFIELD_WORDS)})|(?P<arknights>{'|'.join(ARKNIGHTS_WORDS)})|(?P<both>{'|'.join(BOTH_WORDS)}))?\s*的?(?:活动日历|活动列表|活动|日历)\s*$",
    re.IGNORECASE,
)

# ── 数据 ────────────────────────────────────────────────────────────────


def _parse(value: str) -> datetime | None:
    try:
        return datetime.strptime(value, "%Y/%m/%d %H:%M:%S").replace(tzinfo=CN)
    except (TypeError, ValueError):
        return None


def _unique(rows: list[dict]) -> list[dict]:
    """每个 (名字, 开放时间) 一行：数据表里有些活动列了好几次。

    `key` 是通知用来识别活动的；`keys` 还有游戏数据里的编号，并进来的公告再加上它写的名字和时间。
    """
    result, seen = [], set()
    for row in sorted(rows, key=lambda a: a["start"]):
        key = merge.key(row["name"], row["start"])
        if key not in seen:
            seen.add(key)
            keys = {key}
            if row.get("id"):  # 游戏数据里的活动 id：开放时间推迟、改了名字，也认得是同一个活动，不再通知第二次
                keys.add(f'id:{row["id"]}')
            result.append({**row, "key": key, "keys": keys})
    return result


def _raw_endfield() -> dict:
    """从图鉴索引得到 {"activities", "pools", "source"}。"""
    loaded = wiki._resolver()
    index = loaded[0] if loaded else {}
    calendar = index.get("calendar") or {}
    rows = []
    for row in calendar.get("activities") or []:
        start = wiki_data.opens_at(row)
        if start and row.get("name"):
            tab, color = row.get("tab") or "", row.get("color") or ""
            rows.append(
                {
                    "name": row["name"], "id": row.get("id", ""), "kind": merge.kind_of(row.get("id", ""), row.get("tag") or ""), "start": start, "end": _parse(row.get("close", "")), "shop_end": _parse(row.get("shop_close", "")),
                    "art": wiki_data.activity_banner_url(tab) if SPRITE_NAME.fullmatch(tab) else "",
                    "color": color if COLOR.fullmatch(color) else "",
                }
            )
    pool_rows, known = [], index.get("gacha_pools") or {}
    for row in calendar.get("pools") or []:
        start, end = wiki_data.opens_at(row), _parse(row.get("close", ""))
        if start:  # 限定武器池"于 3 次特许寻访后结束"：结束时间排定之前为 None
            pool_rows.append(
                {"key": row.get("id", ""), "name": row["name"], "kind": "武器" if row.get("kind") == "weapon" else "角色", "up": row.get("up") or [], "start": start, "end": end, "link": row.get("link") or "",
                 "rerun": (known.get(row.get("id")) or {}).get("pool_type") == "rerun"}
            )
    _mark_originals(pool_rows)
    version_rows = calendar.get("versions") or []
    versions = [(_parse(row.get("open", "")), _parse(row.get("close", ""))) for row in version_rows]
    return {"activities": _unique(rows), "pools": pool_rows, "versions": versions, "version": index.get("version", ""),
            "reopens": max(filter(None, map(wiki_data.opens_at, version_rows)), default=None),
            "source": merge.AKE_SOURCE.format(version=index.get("version", ""))}


def _endfield() -> dict:
    raw, snapshot = _raw_endfield(), sources.load(ENDFIELD_FILE)
    data = merge.merge(raw, snapshot)
    data["pools"] = _pair_reruns(data["pools"])
    data["reopens"] = merge.reopens(snapshot.version, raw["reopens"])
    if guide.is_next(snapshot.guide, raw["version"], datetime.now(CN)):
        data["coming"] = snapshot.guide
    return data


def _mark_originals(pool_rows: list[dict]) -> None:
    """复刻池记下它复刻的那个卡池（同类、同 UP、最近一次）：复刻沿用原池的图，官方图出来之前先用原池的。"""
    for p in pool_rows:
        if p.get("rerun"):
            before = [q for q in pool_rows if not q.get("rerun") and (q["kind"], q["up"]) == (p["kind"], p["up"]) and q["end"] and q["end"] <= p["start"]]
            p["original"] = max(before, key=lambda q: q["start"])["key"] if before else ""


def _pair_reruns(pool_rows: list[dict]) -> list[dict]:
    """复刻的武器池和它的角色池同时结束：两者合为一行（武器池可以晚几天开，那一行里写明）。"""
    by_key = {p["key"]: p for p in pool_rows}
    paired = []
    for p in pool_rows:
        char = by_key.get(p.get("link", ""))
        if char and char["end"] == p["end"] and char["start"] <= p["start"] and "weapon" not in char:
            char["weapon"] = {"key": p["key"], "name": p["name"], "up": p["up"], "start": p["start"], "original": p.get("original", "")}
            paired.append(p)
    return [p for p in pool_rows if p not in paired]


def ark_pool_periods() -> list[tuple[str, int, int]]:
    """新寻访的表还没发布时，抽卡页用公告判断是否已经结束。"""
    snapshot = sources.load(ARKNIGHTS_NOTICES_FILE, ArkSnapshot, ark_sources.WHO)
    return [(event.name, int(event.start.timestamp()), int(event.end.timestamp()))
            for event in snapshot.events if event.pool and event.end]


def _arknights() -> dict:
    index, featured = arknights.load(ARKNIGHTS_FILE), arknights.featured()
    moment = lambda seconds: datetime.fromtimestamp(seconds, CN)
    rows = [
        {
            "name": a["name"], "id": a["id"], "kind": a["kind"], "start": moment(a["start"]), "end": moment(a["end"]), "art": "",
            "long": a["end"] - a["start"] > arknights.PERMANENT,
        }
        for a in index.get("game_activities") or []
    ]
    pool_rows = []
    for p in index.get("pools") or []:
        up, note = featured.get(p["id"], []), arknights.note_of(p.get("six") or [])
        kind, name = p["kind"], p["name"]
        yearly = "跨年欢庆" in kind
        if "rule" in p:  # 详情可能在游戏表之后才发布，不必等下个版本再改标签。
            rule = arknights.gacha_table_data.rules.get(p["id"], p["rule"])
            kind = rule.calendar_kind
            yearly = "跨年欢庆" in rule.group
            if name == p["kind"] and not yearly:
                name = kind
        if up or note or yearly:
            pool_rows.append({"key": p["id"], "name": name, "kind": kind, "up": up, "note": note,
                              "start": moment(p["start"]), "end": moment(p["end"]), "art": ""})
    data = {"activities": _unique(rows), "pools": pool_rows, "source": ARKNIGHTS_SOURCE}
    snapshot = sources.load(ARKNIGHTS_NOTICES_FILE, ArkSnapshot, ark_sources.WHO)
    merged = ark_merge.merge(data, snapshot)
    merged["ahead"] = ark_ahead.undated(snapshot.ahead, ((a["name"], a["kind"], a["start"].date()) for a in merged["activities"]), datetime.now(CN).date())
    return merged


ENDFIELD = Game("endfield", "终末地", "Endfield", "/zmd活动", _endfield, themes.ENDFIELD)
ARKNIGHTS = Game("arknights", "明日方舟", "Arknights", "/mrfz活动", _arknights, themes.ARKNIGHTS)
GAMES = (ENDFIELD, ARKNIGHTS)


# ── 图 ────────────────────────────────────────────────────────────────


async def _picture(html: str, height: int = 1) -> bytes:
    """height：图至少多高。"""
    return await ef_theme.render_page(html, WIDTH, height=height, template_path=wiki.DATA_DIR.as_uri())


async def _sprite(url: str) -> str:
    """图鉴站的活动图：网址里没有版本，和资料卡的图一起存，游戏更新后重新下载。

    有的图那边只存了全小写的文件名，表里却写着大写（幸运萝卜的 cardGame）：两种都试，存着的那种先来。
    """
    folder, _, name = url.rpartition("/")
    spellings = sorted(dict.fromkeys((name, name.lower())), key=lambda one: not (wiki.IMAGE_DIR / one).exists())
    missing: set[str] = set()
    for spelling in spellings * ART_ATTEMPTS:
        if spelling in missing:
            continue
        if src := await wiki._cached_image(f"{folder}/{spelling}", spelling, missing=missing):
            return src
    return ""


def _stored(url: str, folder: Path) -> Path:
    suffix = ".png" if url.lower().split("?")[0].endswith(".png") else ".jpg"
    return folder / (hashlib.sha1(url.encode()).hexdigest()[:20] + suffix)


def _keep_only(folder: Path, urls: list[str]) -> None:
    """只留这几张横幅，别的删掉。"""
    kept = {_stored(url, folder) for url in urls}
    for path in folder.glob("*"):
        if path not in kept:
            path.unlink(missing_ok=True)


async def _banner(url: str, folder: Path = ART_DIR) -> str:
    """横幅的 file:// URI，第一次用时下载；拿不到时为 ""（那一行就不显示横幅）。"""
    if url.startswith(wiki_data.IMAGE_BASE):
        return await _sprite(url)
    path = _stored(url, folder)
    if not path.exists() or not path.stat().st_size:
        for _ in range(ART_ATTEMPTS):  # 每次都新建连接：图鉴站有一个 CDN 节点有时不响应
            try:
                async with asyncio.timeout(ART_SECONDS), httpx.AsyncClient(
                        timeout=httpx.Timeout(30, connect=8), follow_redirects=True,
                        headers={"User-Agent": arknights.USER_AGENT}) as client:
                    response = await client.get(url)
                response.raise_for_status()
                kind = response.headers.get("content-type", "")
                if not kind.startswith("image/") or not 0 < len(response.content) <= ART_LIMIT:
                    return ""
                folder.mkdir(mode=0o700, parents=True, exist_ok=True)
                tmp = path.with_suffix(".part")
                tmp.write_bytes(response.content)
                tmp.replace(path)
                break
            except (httpx.HTTPError, TimeoutError):
                continue
            except Exception as e:  # 网址写坏、磁盘写不进：只少这一张横幅，日历和开放通知照常发
                logger.warning(f"Activity banner not stored: {type(e).__name__}")
                return ""
        else:
            logger.info("Activity banner unavailable; the row is drawn without it")
            return ""
    return path.as_uri()


async def _banners(wanted: list[tuple[str, str, Path]]) -> dict[str, str]:
    """同一活动会出现在几组里，多个活动也会借同一张图。按网址取一次，保留每个键。"""
    folders = {}
    for _, url, folder in wanted:
        if not url or folders.setdefault(url, folder) == folder:
            continue
        # 通讯和活动的缓存分开清理，同一张图可能只剩后一份。
        path = _stored(url, folder)
        if path.is_file() and path.stat().st_size:
            folders[url] = folder
    found = await asyncio.gather(*(_banner(url, folder) for url, folder in folders.items()))
    pictures = dict(zip(folders, found))
    return {key: pictures[url] for key, url, _ in wanted if pictures.get(url)}


def _pool_cache() -> dict:
    try:
        return json.loads(POOL_ART_FILE.read_text("utf-8"))
    except (OSError, ValueError):
        return {}


async def _endfield_pool_url(pool_id: str, render: bool = False, *, cutouts: dict[str, str] | None = None) -> str:
    """终末地卡池的横幅，或武器自身的透明图（render）。本轮取回的透明图留给同一行拼图。"""
    known = ef_gacha_pool_data.get_pool(pool_id)
    local = ""
    if known:
        local = known.up6_banner if render else known.up6_image or known.rotate_image
    cache = _pool_cache()
    answer = cache.get(pool_id)
    if answer and time.time() - answer["ts"] < (POOL_ART_AGE if answer.get("url") or answer.get("render") else NO_ART_AGE):
        cached = answer.get("render" if render else "url", "")
        if cached and local and cached != local:
            try:
                if ef_gacha_pool_data.path.stat().st_mtime > answer["ts"]:
                    return local
            except OSError:  # 无法确认表更新过，沿用有效缓存
                pass
        return cached or local
    if local:
        return local
    url = render_url = ""
    try:
        async with asyncio.timeout(ART_SECONDS), httpx.AsyncClient(timeout=20) as client:
            response = await client.get(POOL_CONTENT_URL, params={"lang": "zh-cn", "pool_id": pool_id, "server_id": "1"})
        pool = EfGachaContentPool.model_validate((response.json().get("data") or {}).get("pool") or {})
        url, render_url = pool.up6_image or pool.rotate_image, pool.up6_banner
        if cutouts is not None and render_url:
            cutouts[pool_id] = render_url
        cache[pool_id] = {"url": url, "render": render_url, "ts": time.time()}
        POOL_ART_FILE.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        write_json(POOL_ART_FILE, cache, ensure_ascii=False)
    except OSError as e:  # 已经问到了，只是记不下来：这次照用，下次再问
        logger.warning(f"Pool banner address not stored: {type(e).__name__}")
    except Exception as e:  # 不记下来：下次再问
        logger.info(f"Pool banner address unavailable: {type(e).__name__}")
        return ""
    return render_url if render else url


async def _original_url(pool: dict, render: bool = False) -> str:
    return await _endfield_pool_url(pool["original"], render) if pool.get("original") else ""


async def _pool_banners(
    game: Game, pool_rows: list[dict], other: list[tuple[str, str, Path]] | None = None,
) -> dict[str, str]:
    """卡池和同页活动一起取图，以便共用公告横幅。"""
    cutouts = {}
    if game.key == "endfield":
        pool_rows = [p for p in pool_rows if not p["key"].startswith(merge.EXTRA)]  # 没有游戏卡池 id，查不到横幅
        # 逐个请求：每个结果都写进同一个缓存文件
        urls = [await _endfield_pool_url(p["key"], cutouts=cutouts) or await _original_url(p) for p in pool_rows]
    else:
        urls = [p.get("art", "") for p in pool_rows]
    keys, drawn = [p["key"] for p in pool_rows], {}
    for p, url in zip(pool_rows, list(urls)):
        if game.key == "endfield" and (weapon := p.get("weapon")):
            keys.append(weapon["key"] + RENDER)
            urls.append(await _endfield_pool_url(weapon["key"], render=True) or await _original_url(weapon, render=True))
        elif game.key == "endfield" and not url:
            cutout = cutouts.get(p["key"]) or await _endfield_pool_url(p["key"], render=True)
            if cutout:
                drawn[p["key"]] = await _weapon_banner(p["key"], cutout)
    wanted = [(key, url, ART_DIR) for key, url in zip(keys, urls) if url and url.startswith("https://")]
    art = await _banners((other or []) + wanted)
    return art | {key: src for key, src in drawn.items() if src}


async def _weapon_banner(pool_id: str, cutout: str) -> str:
    """卡池页没有横幅（月映申领）：和抽卡记录页一样，官方的武器横幅底图叠上武器图。拿不到时为 ""。"""
    try:
        async with asyncio.timeout(ART_SECONDS), httpx.AsyncClient(
                timeout=httpx.Timeout(30, connect=8), follow_redirects=True,
                headers={"User-Agent": arknights.USER_AGENT}) as client:
            return (await weapon_banner(client, pool_id, cutout)).as_uri()
    except Exception:
        logger.info("Weapon pool banner unavailable; the row is drawn without it")
        return ""


async def calendar_picture(game: Game, now: datetime, data: dict | None = None) -> bytes:
    if data is None:
        data = game.load()
    activities, pools = listed(data, now)
    wanted = [(a["key"], a.get("art", ""), ART_DIR) for a in activities]
    wanted.extend((row.banner, row.banner, AHEAD_ART) for row in data.get("ahead", []) if row.banner)
    if coming_up := data.get("coming"):
        wanted.extend((coming_key(row), row.art, COMING_ART) for row in coming_up.rows if row.art)
    art = await _pool_banners(game, pools, wanted)
    return await _picture(calendar_html(game, now, art, data))


async def notice_picture(game: Game, opened: list[dict], now: datetime, data: dict | None = None) -> bytes:
    if data is None:
        data = game.load()
    rows = opened + open_now(data["activities"], now) + soon_after(data, now)
    art = await _banners([(a["key"], a.get("art", ""), ART_DIR) for a in rows])
    return await _picture(notice_html(game, opened, now, art, data), height=600)


# ── 开放通知 ────────────────────────────────────────────────────────────


_unsaved: dict[str, dict] | None = None  # 没能写进磁盘的状态：下一轮检查接着用它，发过的群不会再收到一遍


def _load_state() -> dict[str, dict]:
    """announced：每个游戏已经通知过的 key；sending：正在群发的通知（它的 key 和已经发过的群），重启后接着发。"""
    if _unsaved is not None:
        return _unsaved
    try:
        saved = json.loads(STATE_FILE.read_text("utf-8"))
    except (OSError, ValueError):
        saved = {}
    return {part: saved.get(part) if isinstance(saved.get(part), dict) else {} for part in ("announced", "sending")}


def _save_state(state: dict[str, dict]) -> None:
    STATE_FILE.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    announced = {game: sorted(keys) for game, keys in state["announced"].items()}
    write_json(STATE_FILE, {"announced": announced, "sending": state["sending"]}, ensure_ascii=False)


def _save_progress(state: dict[str, dict]) -> None:
    """群发途中用这个：磁盘写不进去也要接着发，记在内存里，之后每轮检查再写。"""
    global _unsaved
    try:
        _save_state(state)
        _unsaved = None
    except OSError as e:
        _unsaved = state
        logger.warning(f"Activity notice progress not written: {type(e).__name__}")


def due(items: list[dict], announced: set[str], now: datetime) -> tuple[list[dict], set[str]]:
    """从 merge.notices 整理好的活动里选出现在要通知的活动和不通知、直接记为已处理的 key。

    后一种是开放太久才发现的、限时转成常驻的，和通知过的活动后来多出来的名字、时间：另一个来源也有了它，以后只剩那一个来源时也认得。
    """
    known = [a for a in items if a["keys"] & announced or turned_permanent(a, items)]
    started = [a for a in items if a["start"] <= now and a not in known]
    fresh = [a for a in started if now - a["start"] < LATE_LIMIT and (a["end"] is None or now < a["end"])]
    known += [a for a in started if a not in fresh]
    return fresh, {key for a in known for key in a["keys"]} - announced


_check_lock = asyncio.Lock()
_resting: dict[str, datetime] = {}  # 游戏 → 上一轮有群没发成，到这时再补


async def _check_game(game: Game, state: dict[str, dict], now: datetime) -> None:
    data = game.load()
    items = merge.notices(data["activities"])
    if not items:  # 数据还没同步
        return
    if game.key not in state["announced"]:  # 这个游戏第一次运行：已经开放的都算旧消息
        state["announced"][game.key] = sorted({key for a in items if a["start"] <= now for key in a["keys"]})
        _save_state(state)
        logger.info(f"Activity notices armed for {game.key}: activities that are already open will not be announced")
        return
    announced = set(state["announced"][game.key])
    fresh, stale = due(items, announced, now)
    record = state["sending"].get(game.key)
    if record and not any(a["keys"] & set(record["keys"]) for a in fresh):  # 没发完的那一轮已经过时：只记为已通知
        stale |= set(record["keys"])
        del state["sending"][game.key]
        record = None
    if stale:
        announced |= stale
        state["announced"][game.key] = sorted(announced)
        _save_state(state)
    if not fresh or now < _resting.get(game.key, now) or not bot.online:
        return
    if record and record.get("sent"):  # 重启前已经送达了一些群：只发那一轮的活动，已经发过的群跳过
        fresh = [a for a in fresh if a["keys"] & set(record["keys"])]
    else:  # 还没有哪个群收到的那一轮作废：这期间新开的活动并进同一张图；拒收过的群照旧跳过
        refused = list(record["done"]) if record else []
        record = state["sending"][game.key] = {
            "keys": sorted({key for a in fresh for key in a["keys"]}), "done": refused, "sent": [], "since": now.isoformat(),
        }
        _save_state(state)
    started = time.time()
    image = await notice_picture(game, fresh, now, data)
    logger.info(f"Activity notice started for {len(fresh)} {game.key} activities, {len(record['done'])} groups already done")
    stats = await group_notice.to_groups(image, record["done"], lambda: _save_progress(state), record["sent"])
    late = now - datetime.fromisoformat(record.setdefault("since", now.isoformat())) >= GIVE_UP
    # 群列表是空的不算发过；有肯定没发成的（断线、平台出错），过一会只给它们补
    if any(stats.values()) and (not stats.get(group_notice.FAILED) or late and record["sent"]):
        state["announced"][game.key] = sorted(announced | set(record["keys"]))
        del state["sending"][game.key]
        _save_state(state)
    else:
        _resting[game.key] = now + REST
    logger.info(f"Activity notice for {len(fresh)} {game.key} activities sent in {time.time() - started:.0f}s: {dict(stats)}")


@scheduler.scheduled_job("cron", second=5, timezone="Asia/Shanghai", id="game_calendar_notice")
async def _check() -> None:
    if _check_lock.locked():
        return
    async with _check_lock:
        state = _load_state()
        if _unsaved is not None:
            _save_progress(state)
        for game in GAMES:
            try:
                await _check_game(game, state, datetime.now(CN))
            except Exception as e:
                logger.warning(f"Activity notice check failed for {game.key}: {type(e).__name__}")


_arknights_lock = asyncio.Lock()  # 启动刷新也走这里，读版本到写缓存之间不能插进另一轮


@scheduler.scheduled_job("interval", minutes=ARKNIGHTS_REFRESH_MINUTES, id="game_calendar_arknights")
async def _refresh_arknights() -> None:
    _keep_only(AHEAD_ART, [row.banner for row in sources.load(ARKNIGHTS_NOTICES_FILE, ArkSnapshot, ark_sources.WHO).ahead])
    try:
        async with _arknights_lock:
            outcome = await arknights.refresh(ARKNIGHTS_FILE, renew_data)
    except Exception as e:
        code = f" {e.response.status_code}" if isinstance(e, httpx.HTTPStatusError) else ""  # 是限流还是服务器出错，看码才知道
        logger.warning(f"Arknights calendar data not refreshed: {type(e).__name__}{code}")
        return
    if outcome != "unchanged":
        logger.info(f"Arknights calendar data {outcome}")
    from plugins.arknights_garrison import render, view  # 用到时再取：不依赖插件的加载顺序

    try:
        issues = arknights.gacha_table_data.problems() | view.problems(view.game_index(), max(render.TIER_ICONS, default=0))
        await ark_sources.check_table(ARKNIGHTS_NOTICES_FILE, arknights.load(ARKNIGHTS_FILE), datetime.now(CN), issues)
    except Exception as e:
        logger.warning(f"Arknights calendar data checks failed: {type(e).__name__}")


@scheduler.scheduled_job("interval", seconds=NOTICES_SECONDS, id="game_calendar_arknights_notices")
async def _refresh_arknights_notices() -> None:
    try:
        await ark_sources.refresh(ARKNIGHTS_NOTICES_FILE, datetime.now(CN))
    except Exception as e:
        logger.warning(f"Arknights calendar notices: {type(e).__name__}")


@scheduler.scheduled_job("interval", minutes=ENDFIELD_REFRESH_MINUTES, id="game_calendar_endfield")
async def _refresh_endfield() -> None:
    try:
        await sources.refresh(ENDFIELD_FILE, _raw_endfield, datetime.now(CN))
        if not sources.load(ENDFIELD_FILE).guide:
            wiki_data.remove_tree(COMING_ART)
    except Exception as e:
        logger.warning(f"Endfield calendar refresh: {type(e).__name__}")


async def _startup_refresh() -> None:
    await _refresh_arknights_notices()
    await _refresh_arknights()
    await _refresh_endfield()


@on_start
async def _first_refresh() -> None:
    in_background(_startup_refresh(), "Game calendar: the first refresh")


# ── 指令 ────────────────────────────────────────────────────────────────


def calendar_choice() -> tuple[str, list[list[tuple[str, str]]]]:
    """两款游戏共用的指令先用按钮问的选项：单看某一款，或两款一起。"""
    return "**活动日历** 看哪一款？", [[("明日方舟：终末地", ENDFIELD.command), ("明日方舟", ARKNIGHTS.command)], [("一起看", f"/{BOTH_WORDS[0]}活动")]]


async def _drop(tasks: list[asyncio.Task]) -> None:
    """中途出错时还没用上的图：停掉并等它收尾，不留下没人取的异常。"""
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)


@on_message(COMMAND_ORDER)
def calendar(message: Message) -> Work | None:
    """游戏的叫法有十几种，大小写、中间空不空格都行，一条条列成指令太多：和指令一起问，自己认。"""
    alone = not message.mentions and not message.files
    return show_calendar(found.groupdict()) if alone and (found := COMMAND.match(message.text)) else None


async def show_calendar(words: dict[str, str | None]) -> None:
    named = [game for game in GAMES if words.get(game.key)]
    # 没指明游戏：先用按钮问看哪个。日历本身就是最终回答，下面不再挂按钮。
    # 无文字兜底：按钮发不出时不用先问，下面直接发两款游戏的日历
    if not named and not words.get("both") and await send_buttons(*calendar_choice()):
        return
    asked = named or list(GAMES)
    ready = [(game, data) for game in asked if (data := game.load())["activities"]
             or (game.key == "endfield" and any(p.get("extra") for p in data.get("pools", [])))]
    if not ready:
        await finish(NOT_READY)
    now = datetime.now(CN)
    drawing = [asyncio.create_task(calendar_picture(game, now, data)) for game, data in ready]
    try:
        for task in drawing:
            try:
                picture = await task
            except Exception as e:
                logger.warning(f"Game calendar render failed: {type(e).__name__}")
                await finish(NOT_DRAWN)
            await answer(picture)
    finally:
        await _drop(drawing)


@command("活动通知预览", owners_only=True)
async def preview_notice(asked: Asked) -> None:
    game = ARKNIGHTS if any(word in asked.text.lower() for word in ARKNIGHTS_WORDS) else ENDFIELD
    now = datetime.now(CN)
    data = game.load()
    items = merge.notices(data["activities"])
    coming = [a for a in items if a["start"] > now]
    sample = [a for a in coming if a["start"] == coming[0]["start"]] if coming else open_now(items, now)[-1:]
    if not sample:
        await finish("没有可预览的活动")
    moment = max(now, sample[0]["start"])  # 显示成开放那一刻的样子
    await answer(await notice_picture(game, sample, moment, data))
