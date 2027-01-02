"""基于 AKEData 的终末地干员 / 武器 / 装备套装查询，附带数据更新通知。

/zmd干员 名字       只查终末地，支持以下各类查询
/<干员或昵称>       干员卡，例如 /提丰 /plk /小庄（/提丰配装 也行：卡上有配装统计）
/<干员或昵称>专武   专武卡，例如 /提丰专武；没有专武的是推荐武器
/<武器或简称>       武器卡，例如 /寒夜幽影 /寒夜
/<套装或装备名>     装备套装卡，例如 /险关 /潮涌手甲
/基质 武器或干员名   这把武器的基质去哪个重度能量淤积点刷，一次最多三把
/资料库更新          （SUPERUSER）立即强制同步数据

游戏提前放出来的下个版本的干员和武器也能查：干员是一张前瞻卡，武器是去哪刷基质；正式的资料一到就换成正式的卡（upcoming.py）。

直接发名字时先由 arknights_wiki 处理跨游戏选择，仅命中终末地时由这里接手。
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import re
import time
from pathlib import Path
from typing import Callable

import httpx

from plugins import ef_theme, group_notice
from plugins.shared import prepare_text, tell_superusers, write_json
from priestess import Asked, Message, Work, answer, bot, command, finish, logger, on_message
from priestess.app import in_background, on_start, scheduler
from priestess.paths import data_dir

from . import changes, data, facts, render
from .lookup import MAX_NAME, OPERATORS, RECOMMENDED_NOTE, Resolver, Result, normalize

DATA_DIR = data_dir("endfield_wiki")
INDEX_FILE = DATA_DIR / "index.json"
STATE_FILE = DATA_DIR / "state.json"
IMAGE_DIR = DATA_DIR / "img"
COMING_IMAGES = IMAGE_DIR / "coming"  # 前瞻卡自己的图，每次收录都清空：实装以后用不到了
ALIASES_FILE = Path(__file__).with_name("aliases.json")
SHARED_ALIASES = Path(__file__).parents[1] / "arknights_wiki" / "aliases.json"  # 两款游戏同名的干员，外号也通用
LATE_FILES_SECONDS = 3600  # 收录之后隔这么久才看另外发布的文件换过没有：对方是一批批传的，每来一批就重建一次太费
IMAGE_LIMIT = 60  # 秒：一张小图从头到尾的上限；取不到时资料卡照发，只少这张图
RENEW_LIMIT = 10  # 秒：手里有旧图、只是去换新的时候，最多等这么久
SYNC_LIMIT = 30 * 60  # 秒：一次收录的上限，平时几分钟。一直不结束的话，之后每一轮和手动更新都排在它后面
SYNC_MINUTES = 10  # 只是一个小请求；游戏更新日新数据通常在北京时间 06:00-07:00 左右出现
NOTICE_HOURS = 24  # 更新通知记下后最多补发这么久；之后还没发成的群不再发
WHO = "Endfield wiki"  # 私聊超级用户失败时写日志用
MANIFEST_FAILURES_BEFORE_ALERT = 3  # 数据站点暂时连不上不值得发消息
ESSENCE_MAX = 3
ESSENCE_NOT_FOUND = "没找到叫「{name}」的武器，换个名字试试，比如 /基质 寒夜幽影"
ESSENCE_NONE = "{name} 没有基质词条"
ESSENCE_STARS = "（{stars} 星武器装不了基质）"
ESSENCE_TOO_MANY = "一次最多查 3 把武器"
ESSENCE_USAGE = "发 /基质 武器名，看这把武器的基质去哪个重度能量淤积点刷。一次最多写 3 把，比如 /基质 寒夜幽影 宏愿；也可以写干员名查他的专武。"
ESSENCE_COMING = "前瞻：还没实装的武器"
ESSENCE_UNKNOWN = "{name} 还没实装，词条也没公布全，暂时算不出去哪刷"
ESSENCE_NO_DATA = "基质数据还没准备好，请稍后再试"
ZMD_USAGE = "发 /zmd干员 名字 查终末地的资料，外号也行，比如 /zmd干员 提丰。"
ZMD_NOT_READY = "终末地的资料还没准备好，请稍后再试"
ZMD_NOT_FOUND = "没找到叫「{name}」的终末地资料，换个名字或外号试试。"
LOOKUP_CANDIDATES = "找到多个结果：{names}\n请输入更完整的名字"
LOOKUP_NO_WEAPON = "{name}还没有推荐武器"
ESSENCE_RECOMMENDED = "{name}的推荐武器：{names}。看基质请发 /基质 {first}"
RENDER_FAILED = "资料图生成失败，请稍后再试"
SYNC_FAILED = "同步失败：{}"

_sync_lock = asyncio.Lock()
_notice_lock = asyncio.Lock()  # 一轮更新通知要发两三分钟，这期间再同步（例如手动 /资料库更新）不会重发
_cache: dict = {"mtime": None, "index": None, "key": None, "resolver": None}


def _read_json(path: Path, default):
    """文件不在或读不懂时返回 default：每轮同步都要先读，抛错的话坏掉的文件就再也没有机会重写了。"""
    try:
        return json.loads(path.read_text("utf-8")) if path.exists() else default
    except ValueError as e:
        logger.warning(f"Endfield wiki: {path.name} is unreadable: {type(e).__name__}")
        return default


def _index() -> dict | None:
    """磁盘上的 index.json，变化时重新读；没有或读不懂时为 None，下一轮同步会重建。
    同步和卡池表只要它：解析器建不起来（例如旧结构的索引）也照样能用。"""
    if not INDEX_FILE.exists():
        return None
    mtime = INDEX_FILE.stat().st_mtime_ns
    if _cache["mtime"] != mtime:
        _cache.update(mtime=mtime, index=_read_json(INDEX_FILE, None), key=None)
    return _cache["index"]


def _resolver() -> tuple[dict, Resolver] | None:
    """索引 + 解析器；磁盘上的 index.json 或 aliases.json 变化时重建。"""
    index = _index()
    if index is None:
        return None
    key = (_cache["mtime"], ALIASES_FILE.stat().st_mtime_ns)
    if _cache["key"] != key:
        shared = _read_json(SHARED_ALIASES, {}).get("operators", {})
        _cache.update(key=key, resolver=Resolver(index, _read_json(ALIASES_FILE, {}), shared))
    return index, _cache["resolver"]


_rich_css_cache: dict[str, str] = {}


async def rich_css(index: dict) -> str:
    """这份索引对应的游戏文字颜色和术语图标的 CSS（图标与其他卡片图片一样缓存）；
    endfield_guide 的关卡页和敌人页也会用到。"""
    key = f'{index.get("version", "")}|{index.get("schema", "")}'  # 同一版本因 schema 升级重建时样式也会变
    if key not in _rich_css_cache:
        styles, terms = index.get("rich_styles", {}), index.get("rich_terms", {})
        names = sorted({s["icon"] for s in [*styles.values(), *terms.values()] if s.get("icon")})
        srcs = await asyncio.gather(*(_cached_image(data.term_icon_url(n), f"term_{n}.png") for n in names))
        css = render.rich_css(styles, dict(zip(names, srcs)), terms)
        if all(srcs):  # 有图标没下载到：这次先用，不留着，下一张卡再试
            _rich_css_cache.clear()
            _rich_css_cache[key] = css
        return css
    return _rich_css_cache[key]


async def _cached_image(url: str, name: str, *, missing: set[str] | None = None) -> str:
    """图片缺失、为空或比索引旧时下载，同一编号的图可能换样。更新失败时仍用已有的非空图片。"""
    path = IMAGE_DIR / name
    kept = path.exists() and path.stat().st_size > 0
    try:
        if not kept or (INDEX_FILE.exists() and path.stat().st_mtime < INDEX_FILE.stat().st_mtime):
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            async with asyncio.timeout(RENEW_LIMIT if kept else IMAGE_LIMIT), data.http_client() as client:
                response = await client.get(url, timeout=20)
                response.raise_for_status()
            # 图源出故障时也可能返回 200，不能让网页或空内容覆盖旧图。
            if not response.content or not response.headers.get("content-type", "").startswith("image/"):
                raise ValueError("not a picture")
            tmp = path.with_name(f"{path.name}.{os.getpid()}.{time.monotonic_ns()}.part")  # 两个请求同时下载同一张也不会互相删掉
            tmp.write_bytes(response.content)
            tmp.replace(path)
        return path.as_uri()
    except Exception as e:
        if missing is not None and isinstance(e, httpx.HTTPStatusError) and e.response.status_code == 404:
            missing.add(name)
        logger.warning(f"Endfield wiki image unavailable{', the old one is used' if kept else ''}: {type(e).__name__}")
        return path.as_uri() if kept else ""


# ── 查询 ───────────────────────────────────────────────────────────────


def resolve_query(name: str, operators_only: bool = False) -> tuple[Result, str] | None:
    """同时返回原查询结果和按钮要用的正式名字。"""
    if len(name) > MAX_NAME:
        return None
    loaded = _resolver()
    if not loaded:
        return None
    resolver = loaded[1]
    if operators_only:
        word = normalize(name)
        if len(word) > MAX_NAME:
            return None
        result = resolver._find(word, OPERATORS)
    else:
        result = resolver.resolve(name)
    if result is None:
        return None
    return result, resolver.labels.get((result.kind, result.id), "")


@on_message(95)  # 排在明日方舟的（94）后面
def _look(message: Message) -> Work | None:
    text = message.text
    if not text.startswith("/") or len(text) > 30:
        return None
    if (loaded := _resolver()) is None or (result := loaded[1].resolve(text[1:])) is None:
        return None
    return send_result(result)


def _builds() -> tuple[dict, int]:
    """endfield_guide 保存的群友配装统计（该插件或其数据缺失时为空）。"""
    with contextlib.suppress(Exception):
        from plugins import endfield_guide
        from plugins.endfield_guide import builds

        return endfield_guide.build_store.stats(endfield_guide.echo_store.optout()), builds.MIN_SAMPLE
    return {"operators": {}, "sets": {}, "weapons": {}}, 3


def _recommended(index: dict, op: dict, stats: dict) -> tuple[dict[str, int], int]:
    """给一位干员推荐的武器（id → 多少人给他装着），和一共统计了几个人：群友装备最多的几把。
    统计到的人还太少时是游戏自己推荐的几把，人数都是 0。"""
    counted, ids = stats["weapons"].get(op["name"]), _resolver()[1].weapon_by_name
    if counted and (top := {ids[name]: count for name, count in counted["top"] if name in ids}):
        return top, counted["n"]
    return {w: 0 for w in op.get("recommended", []) if w in index["weapons"]}, 0


def _loose_usage(series: dict) -> dict | None:
    """谁穿着某个散件系列的装备，依据 endfield_guide 保存的群友配装。"""
    with contextlib.suppress(Exception):
        from plugins import endfield_guide

        return endfield_guide.build_store.wearers({p["name"] for p in series["pieces"]}, endfield_guide.echo_store.optout())
    return None


async def _partners(operator_id: str) -> dict | None:
    """该干员在群友高难通关中的队友，由 endfield_guide 保存（没有数据时为 None）。"""
    with contextlib.suppress(Exception):
        from plugins import endfield_guide

        return (await endfield_guide.team_partners()).get(operator_id)
    return None


async def _lookup_message(index: dict, result: Result) -> str:
    """只用文字回答的：名字对上了好几个；写的是没有专武的干员（查基质只认专武，告诉他该查哪把）。"""
    if result.kind == "candidates":
        return LOOKUP_CANDIDATES.format(names="、".join(result.candidates))
    if result.kind == "no_signature":
        op = index["operators"][result.id]
        names = [index["weapons"][w]["name"] for w in _recommended(index, op, (await asyncio.to_thread(_builds))[0])[0]]
        if not names:
            return LOOKUP_NO_WEAPON.format(name=op["name"])
        return ESSENCE_RECOMMENDED.format(name=op["name"], names="、".join(names), first=names[0])
    if (weapon := _coming(index, "weapons").get(result.id)) and not data.whole(weapon["terms"], (index.get("essence") or {}).get("terms", {})):
        return ESSENCE_UNKNOWN.format(name=weapon["name"])
    return ""


def _coming(index: dict, part: str) -> dict[str, dict]:
    """还没实装的，part 是 operators 或 weapons。"""
    return (index.get("upcoming") or {}).get(part) or {}


async def _coming_html(index: dict, op: dict) -> str:
    info, armoury = index.get("essence") or {"terms": {}, "points": [], "weapons": {}}, _coming(index, "weapons") | index["weapons"]
    # 给他列的武器有的早就实装了：词条照旧查
    weapons = [{"terms": info["weapons"].get(wid, [])} | armoury[wid] for wid in op["weapons"] if wid in armoury]
    whole = {w["id"]: w for w in weapons if data.whole(w["terms"], info["terms"])}
    points = data.essence_points({**info, "weapons": {wid: w["terms"] for wid, w in whole.items()}}, [*whole])
    for nth, weapon in enumerate(whole.values()):
        weapon["points"] = [row["point"]["name"] for row in points if row["hits"][nth]]
    pictures = {op["id"]: data.coming_icon_url(op["id"]), **{need["icon"]: data.item_icon_url(need["icon"]) for need in op["needs"] if need["icon"]}}
    srcs = await asyncio.gather(*(_cached_image(url, f"{COMING_IMAGES.name}/{key}.png") for key, url in pictures.items()), *map(_weapon_icon, weapons))
    icons = dict(zip([*pictures, *(w["icon"] for w in weapons)], srcs))
    return render.coming_operator_html(op, weapons, icons, info["terms"], index.get("version", ""))


async def _weapon_icon(weapon: dict) -> str:
    return await _cached_image(data.weapon_icon_url(weapon["icon"]), f"wpn_{weapon['icon']}.png")


async def _draw(html: str) -> bytes:
    return await ef_theme.render_page(html, render.WIDTH, height=1, template_path=DATA_DIR.as_uri(), cache=True)


@command("zmd干员", "ef干员", "终末地干员")
async def zmd_operator(asked: Asked) -> None:
    name = asked.text
    if not name:
        await finish(ZMD_USAGE)
    found = resolve_query(name)
    if not found:
        if len(name) <= MAX_NAME and _resolver() is None:
            await finish(ZMD_NOT_READY)
        await finish(ZMD_NOT_FOUND.format(name=re.sub(r"\d{5,}", "<id>", name[:MAX_NAME])))
    await send_result(found[0])


async def send_result(result: Result) -> None:
    """直接查名字和指定游戏时共用同一套文字回答和出图处理。arknights_wiki 选中终末地的，也由这里回答。"""
    index, _ = _resolver()
    version = index.get("version", "")

    if result.kind == "no_signature":
        op = index["operators"][result.id]
        if first := next(iter(_recommended(index, op, (await asyncio.to_thread(_builds))[0])[0]), None):
            result = Result(kind="weapon", id=first, note=RECOMMENDED_NOTE.format(name=op["name"]))
    if message := await _lookup_message(index, result):
        await answer(message)
        return

    try:
        render.RICH_CSS = await rich_css(index)
        if result.kind == "coming":
            html = await _coming_html(index, index["upcoming"]["operators"][result.id])
        elif result.id in _coming(index, "weapons"):  # 数值还没有，知道的只有词条和去哪刷
            html = await _essence_html(index, {result.id: result.note})
        elif result.kind == "weapon":
            weapon = index["weapons"][result.id]
            icon = await _weapon_icon(weapon)
            html = render.weapon_html(weapon, icon, version, result.note)
        elif result.kind == "equip_set":
            equip_set = index["equip_sets"][result.id]
            stats, min_sample = await asyncio.to_thread(_builds)
            srcs = await asyncio.gather(*(_cached_image(data.item_icon_url(p["icon"]), f"eq_{p['icon']}.png") for p in equip_set["pieces"]))
            icons = {p["id"]: src for p, src in zip(equip_set["pieces"], srcs)}
            if equip_set.get("loose"):
                usage = await asyncio.to_thread(_loose_usage, equip_set)  # 每次都要读配装的整个文件
            else:
                usage = stats["sets"].get(equip_set["name"])
            html = render.equip_set_html(equip_set, icons, version, usage, min_sample, result.note, index)
        else:
            op = index["operators"][result.id]
            icon = await _cached_image(data.char_icon_url(op["id"]), f"chr_{op['id']}.png")
            stats, min_sample = await asyncio.to_thread(_builds)
            sig = index["weapons"].get(op.get("signature_weapon") or "", {}).get("name", "")
            carried, carriers = _recommended(index, op, stats)
            held = [index["weapons"][w] for w in carried]
            weapons = [{"name": w["name"], "rarity": w["rarity"], "count": carried[w["id"]], "own": w["id"] == op.get("signature_weapon"), "src": src}
                       for w, src in zip(held, await asyncio.gather(*map(_weapon_icon, held)))]
            builds = stats["operators"].get(op["name"])
            items = index.get("equip_items", {})
            listed = (builds.get("by_potential") if op.get("rarity") == 6 else builds.get("builds")) or [] if builds else []
            worn = {p["name"]: None for build in listed for p in build.get("pieces", [])}
            names = [name for name in worn if name in items]
            srcs = await asyncio.gather(*(_cached_image(data.item_icon_url(items[n]["icon"]), f"eq_{items[n]['icon']}.png") for n in names))
            pieces = {n: {"src": src, "attrs": items[n]["attrs"]} for n, src in zip(names, srcs)}
            ship = [slot["icon"] for slot in op.get("logistics", []) if slot.get("icon")]
            ship_srcs = await asyncio.gather(*(_cached_image(data.logistics_icon_url(i), f"ship_{i}.png") for i in ship))
            used = [skill["icon"] for skill in op["skills"] if skill.get("icon")]
            used_srcs = await asyncio.gather(*(_cached_image(data.skill_icon_url(i), f"skill_{i}.png") for i in used))
            team = await _partners(op["id"])
            mates = sorted({cid for cid, _ in (team or {}).get("mates", [])} | {cid for ids, _ in (team or {}).get("teams", []) for cid in ids} - {op["id"]})
            mate_srcs = await asyncio.gather(*(_cached_image(data.char_icon_url(c), f"chr_{c}.png") for c in mates))
            names = {cid: o["name"] for cid, o in index["operators"].items()}
            html = render.operator_html(op, icon, version, sig, (weapons, carriers), builds, min_sample, pieces, dict(zip(ship, ship_srcs)),
                                        team, {c: {"src": s, "name": names.get(c, "")} for c, s in zip(mates, mate_srcs)},
                                        dict(zip(used, used_srcs)), index)
        image = await _draw(html)
    except Exception as e:
        logger.warning(f"Endfield wiki render failed: {type(e).__name__}")
        await answer(RENDER_FAILED)
        return
    await answer(image)


def _no_essence(index: dict, weapon: dict) -> str:
    """这把武器没有基质词条。同星级的别的武器也都没有，才说这个星级装不了：新武器可能只是词条还没认出来。"""
    others = {index["weapons"][wid]["rarity"] for wid in index["essence"]["weapons"] if wid in index["weapons"]}
    return ESSENCE_NONE.format(name=weapon["name"]) + ("" if weapon["rarity"] in others else ESSENCE_STARS.format(stars=weapon["rarity"]))


async def _essence_html(index: dict, selected: dict[str, str]) -> str:
    version = index.get("version", "")
    coming = _coming(index, "weapons")
    info = index["essence"] | {"weapons": {wid: w["terms"] for wid, w in coming.items()} | index["essence"]["weapons"]}
    known = coming | index["weapons"]
    # 词条和本地图片只用于本次渲染，不改缓存里的武器和淤积点。
    weapons = [dict(known[wid], terms=info["weapons"][wid]) for wid in selected]
    rows = data.essence_points(info, list(selected))
    if len(weapons) > 1:
        icons = await asyncio.gather(*(_weapon_icon(w) for w in weapons))
        return render.essence_multi_html(weapons, dict(zip(selected, icons)), info["terms"], rows, version)

    hits = [row for row in rows if row["hits"][0]]
    names = sorted({row["point"]["icon"] for row in hits if row["point"]["icon"]})
    srcs = await asyncio.gather(*(_cached_image(data.enemy_icon_url(n), f"{n}.png") for n in names))
    icons = dict(zip(names, srcs))
    for row in hits:
        row["icon_src"] = icons.get(row["point"]["icon"], "")
    weapon = weapons[0]
    icon = await _weapon_icon(weapon)
    return render.essence_weapon_html(weapon, icon, info["terms"], rows, version,
                                      "　".join(filter(None, (selected[weapon["id"]], ESSENCE_COMING if weapon.get("coming") else ""))), facts.words(_index()))


@command("基质", "基质查询", "刷基质")
async def essence(asked: Asked) -> None:
    names = re.findall(r"[^\s，,、]+", asked.text)
    if not names:
        await finish(ESSENCE_USAGE)
    if len(names) > ESSENCE_MAX:
        await finish(ESSENCE_TOO_MANY)
    loaded = _resolver()
    if not loaded or not loaded[0].get("essence"):
        await finish(ESSENCE_NO_DATA)
    index, resolver = loaded
    selected: dict[str, str] = {}
    for name in names:
        result = resolver.weapon_for(name)
        known = index["weapons"] | _coming(index, "weapons")
        if not result or (result.kind == "weapon" and result.id not in known):
            await finish(ESSENCE_NOT_FOUND.format(name=re.sub(r"\d{5,}", "<id>", name)))
        if message := await _lookup_message(index, result):
            await finish(message)
        if result.kind == "coming":  # 没有专武的：他的卡上写着可用的武器去哪刷
            await send_result(result)
            return
        if result.id not in index["essence"]["weapons"] and result.id not in _coming(index, "weapons"):
            await finish(_no_essence(index, index["weapons"][result.id]))
        selected[result.id] = result.note or selected.get(result.id, "")

    try:
        render.RICH_CSS = await rich_css(index)
        image = await _draw(await _essence_html(index, selected))
    except Exception as e:
        logger.warning(f"Endfield wiki essence render failed: {type(e).__name__}")
        await finish(RENDER_FAILED)
    await answer(image)


# ── 数据同步和更新通知 ─────────────────────────────────────────────────


async def _notify_all_groups(
    version: dict, previous: str, new_names: dict[str, list[str]], done: list[str] | None = None, saved: Callable[[], None] = lambda: None
) -> bool:
    """新数据一进索引就发送，不管几点（数据都是一大早出来的）。发完了（或者不用发）时返回 True；
    机器人不在线、或者有群肯定没发成时返回 False，下一轮同步再给它们发。

    只在版本新增了干员或武器时才发：只新增套装或关卡，
    或只改了数值和文字的版本，照常收录，但不在群里通知。

    done 里的群（重启前已经发过、正在发或拒收过）跳过，见 plugins/group_notice.py。
    """
    if not (new_names.get("干员") or new_names.get("武器")):
        logger.info(f"Endfield wiki: {version['id']} adds no operator or weapon, no group notice")
        return True
    if not bot.online:
        logger.warning("Endfield wiki: not connected, update notice postponed")
        return False
    published = version.get("publishedAt", "")[:10]
    message = "\n".join([f"AKEData 终末地解包数据已更新\n{previous} → {version['id']}（{published}）", *changes.notice_lines(new_names)])
    logger.info(f"Endfield wiki update notice started for {version['id']}")
    outcomes = await group_notice.to_groups(message, [] if done is None else done, saved)
    return not outcomes[group_notice.FAILED]


def _same_notice(stored: dict | None, pending: dict) -> bool:
    """是不是同一条通知（不看发送进度 done 和开始补发的时间 since）。"""
    return ({k: v for k, v in (stored or {}).items() if k not in ("done", "since")}
            == {k: v for k, v in pending.items() if k not in ("done", "since")})


_unwritten: dict = {}  # notice：发送进度没能写进 state 的那条通知，下一轮以它为准，发过的群不会再收到一遍


def _save_done(pending: dict) -> None:
    """把已经发过的群写进 state 里的这条通知；那里已经换成新版本的通知时不写。磁盘写不进去时不能停下群发。"""
    state = _read_json(STATE_FILE, {})
    if _same_notice(state.get("pending_notice"), pending):
        state["pending_notice"] = pending
        try:
            write_json(STATE_FILE, state)
            _unwritten.clear()
        except OSError as e:
            _unwritten["notice"] = pending
            logger.warning(f"Endfield wiki: notice progress not written: {type(e).__name__}")


async def _deliver_pending() -> None:
    """state 里还没发出去的更新通知（版本收录之后才记下的），发出去后删掉。已经在发的时候直接跳过；
    重启前发了一半的，只发给还没发过的群。"""
    if _notice_lock.locked():
        return
    async with _notice_lock:
        state = _read_json(STATE_FILE, {})
        pending = state.get("pending_notice")
        if not pending:
            return
        if _same_notice(_unwritten.get("notice"), pending):
            pending = _unwritten["notice"]
        done = pending.setdefault("done", [])
        if "since" not in pending:
            pending["since"] = time.time()
            _save_done(pending)
        expired = time.time() - pending["since"] > NOTICE_HOURS * 3600
        if expired and not bot.online:
            return  # 放弃要私聊超级用户：机器人回来后的那一轮再放弃
        if expired:
            logger.warning(f"Endfield wiki: update notice for {pending['version'].get('id')} given up after {NOTICE_HOURS} h, {len(done)} groups done")
            await tell_superusers(f"终末地资料库的更新通知补发了 {NOTICE_HOURS} 小时还有群没发出去，不再重试", WHO)
        if expired or await _notify_all_groups(pending["version"], pending["previous"], pending["new_names"], done, lambda: _save_done(pending)):
            async with _sync_lock:
                state = _read_json(STATE_FILE, {})
                if _same_notice(state.get("pending_notice"), pending):
                    state.pop("pending_notice")
                    write_json(STATE_FILE, state)


async def sync(force: bool = False) -> str:
    """检查并收录新版本；之后把还没发出去的更新通知发掉（上一轮没发成的也在这时补发）。
    收录失败（AKEData 连不上）时也照样补发：补发的期限才是按真正跑过的轮次算的。"""
    try:
        async with asyncio.timeout(SYNC_LIMIT):  # httpx 的超时管不住一点一点发数据的服务器
            return await _sync(force)
    finally:
        await _deliver_pending()


async def _late_files(
    client: httpx.AsyncClient, state: dict, table_path: str, current: dict,
) -> tuple[bool, data.StageIndex | None]:
    """同一个版本里，可选表晚到或另外发布的文件换过要重建。问不到时当作没换，下一轮再问。"""
    kept = state.get("files")
    if not kept or time.time() - state.get("synced_at", 0) < LATE_FILES_SECONDS:
        return False, None
    before = kept["index"]
    try:
        late = await data.changed(client, kept, table_path, tuple(current.get("missing_tables") or []))
    except (httpx.HTTPError, LookupError, ValueError) as e:
        logger.warning(f"Endfield wiki: files outside the tables not checked: {type(e).__name__}")
        return False, None
    if kept["index"] != before:
        write_json(STATE_FILE, {**_read_json(STATE_FILE, {}), "files": kept})  # 重读：这期间群发可能又记下了几个发过的群
    return late


async def _sync(force: bool) -> str:
    async with _sync_lock:
        DATA_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
        state = _read_json(STATE_FILE, {})
        async with data.http_client() as client:
            current = _index()  # 与查资料共用的缓存：每 10 分钟检查一次，不必每次重新解析整份索引
            outdated = current is None or current.get("schema", 1) < data.INDEX_SCHEMA
            current = current or {}
            force = force or outdated
            manifest = await data.fetch_manifest(client)
            latest = next(v for v in manifest["versions"] if v["id"] == manifest["latest"])
            previous = state.get("version")
            listing = None
            if latest["id"] == previous == current.get("version") and not force:
                late, listing = await _late_files(client, state, latest.get("tableCfgPath", ""), current)
                if not late:
                    return f"已是最新版本 {previous}"
            if previous and latest.get("publishedAt", "") < state.get("published", "") and not force:
                # CDN 偶尔给出过期的清单：不退回旧版本（否则回到新版本时又会把同一批新内容通知一遍）
                return f"清单里的 {latest['id']} 比已收录的 {previous} 旧，不处理"
            _failures["building"] = latest["id"]  # 从这里开始失败就意味着新版本没能收录
            old_index = current
            table_dir = DATA_DIR / "tables_tmp"
            data.remove_tree(table_dir)
            building = INDEX_FILE.with_name("index.building.json")
            try:
                files = await data.download_tables(client, latest["tableCfgPath"], table_dir, listing)
                del listing
                build = asyncio.create_task(asyncio.to_thread(data.build_index, table_dir, latest, building))
                try:
                    counts = await asyncio.shield(build)
                except asyncio.CancelledError:
                    # 取消协程停不下写线程。即使再次取消，也要等它退出才能清理临时文件、让下一轮接手。
                    done = asyncio.gather(build, return_exceptions=True)
                    while not done.done():
                        with contextlib.suppress(asyncio.CancelledError):
                            await asyncio.shield(done)
                    raise
                new_index = await asyncio.to_thread(_read_json, building, {})
                # 先看一眼再替换：AKEData 改了字段名时，可能建出一份几乎是空的索引，那样所有查询都会没反应
                before = len(old_index.get("operators") or {})
                if not counts["operators"] or counts["operators"] < before * 0.8:
                    raise ValueError(f"the new index has {counts['operators']} operators (was {before}); the old one is kept")
                if gone := changes.emptied(old_index, new_index):
                    raise ValueError(f"the new index has nothing left in {', '.join(gone)}; the old one is kept")
                found = changes.problems(new_index, old_index)
                unseen = [item for item in found if item not in set(state.get("problems", []))]
                saved = {"version": latest["id"], "published": latest.get("publishedAt", ""),
                         "synced_at": time.time(), "problems": found, "files": files}
                if previous and previous != latest["id"]:  # 通知先记下来，发出去之后才删：发送失败也不会丢
                    # 旧索引坏了就不知道新增了什么：当作没有，不能把全部干员都当成新增通知一遍
                    new_names = changes.added(old_index or new_index, new_index)
                    saved["pending_notice"] = {
                        "version": latest, "previous": previous, "new_names": new_names, "since": time.time()}
                elif pending := _read_json(STATE_FILE, {}).get("pending_notice"):  # 重读：重建期间群发可能又记下了几个发过的群
                    saved["pending_notice"] = pending
                # 两个文件一起换：索引换了而 state 没写成（磁盘满）的话，下一轮和新索引比不出新增，群通知就再也不发了
                state_file = prepare_text(STATE_FILE, (json.dumps(saved, ensure_ascii=False),))
                building.replace(INDEX_FILE)
                state_file.replace(STATE_FILE)
                data.remove_tree(COMING_IMAGES)
            finally:
                data.remove_tree(table_dir)
                building.unlink(missing_ok=True)
        _cache.update(mtime=INDEX_FILE.stat().st_mtime_ns, index=new_index, key=None)  # 下一次查询不用再读
        _failures["building"] = None  # 新版本已经收录：之后再出错（例如发通知）不是“没能重建”
        logger.info(f"Endfield wiki index built for {latest['id']}: {counts}")
    if unseen:
        logger.warning(f"Endfield wiki: {len(unseen)} new gaps in the cards after building {latest['id']}")
        await tell_superusers(
            f"终末地资料库已更新到 {latest['id']}，但有 {len(unseen)} 处资料卡内容不完整，多半是游戏数据用了新的写法，需要改代码：\n"
            + "\n".join(f"· {item}" for item in unseen[:15])
            + (f"\n……共 {len(unseen)} 处" if len(unseen) > 15 else ""),
            WHO,
        )
    return f"已同步 {latest['id']}（干员 {counts['operators']}，武器 {counts['weapons']}）"


_failures: dict = {"count": 0, "alerted": False, "building": None, "at": 0.0}
FAILING_RETRY = 3600  # 连续失败三次以上后，多久才再试一次


async def _sync_failed(error: Exception) -> None:
    """每轮连续失败只告诉超级用户一次：新版本没能生成时立即通知，只是检查失败时过几次再通知。"""
    _failures["count"] += 1
    _failures["at"] = time.time()
    building = _failures["building"]
    if _failures["alerted"] or (building is None and _failures["count"] < MANIFEST_FAILURES_BEFORE_ALERT):
        return
    _failures["alerted"] = True
    reason = f"{type(error).__name__}: {str(error)[:120]}"
    current = _read_json(STATE_FILE, {}).get("version", "无")
    if building:
        text = (f"终末地资料库更新失败：发现新版本 {building}，但没有重建成功（{reason}）。\n"
                f"群里查到的仍是旧版本 {current} 的资料，新版本的群通知也还没有发。")
    else:
        text = f"终末地资料库已连续 {_failures['count']} 次检查不到 AKEData 的数据版本（{reason}），目前资料停在 {current}。"
    await tell_superusers(text + f"\n机器人每 {SYNC_MINUTES} 分钟会自动重试，也可以发 /资料库更新 手动重试；恢复后会再告诉你。", WHO)


async def _sync_succeeded() -> None:
    recovered = _failures["alerted"]
    _failures.update(count=0, alerted=False, building=None)
    if recovered:
        await tell_superusers(f"终末地资料库同步已恢复，当前版本 {_read_json(STATE_FILE, {}).get('version', '未知')}。", WHO)


@scheduler.scheduled_job("interval", minutes=SYNC_MINUTES, id="endfield_wiki_sync")
async def _scheduled_sync() -> None:
    # 连续失败时放慢：每次失败都要重新下载几十张表，数据一直坏着的话不必每 10 分钟下一遍
    if _failures["count"] >= 3 and time.time() - _failures.get("at", 0) < FAILING_RETRY:
        return
    _failures["building"] = None
    try:
        logger.info(f"Endfield wiki check: {await sync()}")  # 每次检查都留一行日志：之后能查到某个版本是什么时候第一次看到的
    except Exception as e:
        logger.warning(f"Endfield wiki sync failed: {type(e).__name__}: {e}")
        with contextlib.suppress(Exception):
            await _sync_failed(e)
    else:
        with contextlib.suppress(Exception):
            await _sync_succeeded()


async def _first_sync() -> None:
    await asyncio.sleep(30)
    await _scheduled_sync()


@on_start
def _startup_sync() -> None:
    in_background(_first_sync(), "Endfield wiki: the first check")


@command("资料库更新", owners_only=True)
async def force_sync() -> None:
    try:
        message = await sync(force=True)
    except Exception as e:
        message = SYNC_FAILED.format(type(e).__name__)
    await finish(message)
