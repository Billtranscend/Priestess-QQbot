"""基于 AKEData 的终末地干员 / 武器 / 装备套装查询，附带数据更新通知。

/zmd干员 名字       只查终末地，支持以下各类查询
/<干员或昵称>       干员卡，例如 /提丰 /plk /小庄（/提丰配装 也行：卡上有配装统计）
/<干员或昵称>专武   专武卡，例如 /提丰专武
/<武器或简称>       武器卡，例如 /寒夜幽影 /寒夜
/<套装或装备名>     装备套装卡，例如 /险关 /潮涌手甲
/基质 武器或干员名   这把武器的基质去哪个重度能量淤积点刷，一次最多三把
/资料库更新          （SUPERUSER）立即强制同步数据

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

from nonebot import get_driver, logger, on_command, on_message, require
from nonebot.adapters.onebot.v11 import Message, MessageEvent
from nonebot.exception import MatcherException
from nonebot.matcher import Matcher
from nonebot.params import CommandArg
from nonebot.permission import SUPERUSER
from nonebot.plugin import PluginMetadata
from nonebot.typing import T_State

require("nonebot_plugin_apscheduler")
require("nonebot_plugin_htmlrender")
require("nonebot_plugin_localstore")

import nonebot_plugin_localstore as store
from nonebot_plugin_alconna import UniMessage
from nonebot_plugin_apscheduler import scheduler

from plugins import ef_theme
from plugins.shared import first_bot, prepare_text, tell_superusers, unprompted_refused, write_json
from plugins.strict_command import strict

from . import changes, data, render
from .lookup import MAX_NAME, Resolver, Result, normalize

__plugin_meta__ = PluginMetadata(
    name="Endfield wiki",
    description="基于 AKEData 的终末地干员、武器、装备套装资料卡，可按昵称查，有新干员或武器时发通知。",
    usage="/zmd干员 提丰  /提丰专武  /寒夜幽影",
    type="application",
)

DATA_DIR = store.get_plugin_data_dir()
INDEX_FILE = DATA_DIR / "index.json"
STATE_FILE = DATA_DIR / "state.json"
IMAGE_DIR = DATA_DIR / "img"
ALIASES_FILE = Path(__file__).with_name("aliases.json")
GOAL_RETRY_SECONDS = 6 * 3600
IMAGE_LIMIT = 60  # 秒：一张小图从头到尾的上限；取不到时资料卡照发，只少这张图
SYNC_LIMIT = 30 * 60  # 秒：一次收录的上限，平时几分钟。一直不结束的话，之后每一轮和手动更新都排在它后面
SYNC_MINUTES = 10  # 只是一个小请求；游戏更新日新数据通常在北京时间 06:00-07:00 左右出现
NOTICE_HOURS = 24  # 更新通知记下后最多补发这么久；之后还没发成的群不再发
WHO = "Endfield wiki"  # 私聊超级用户失败时写日志用
MANIFEST_FAILURES_BEFORE_ALERT = 3  # 数据站点暂时连不上不值得发消息
NOTIFY_GAP = 3.0
ESSENCE_MAX = 3
ESSENCE_COMMAND = "基质"
ESSENCE_ALIASES = {"基质查询", "刷基质"}
ESSENCE_NOT_FOUND = "没找到叫「{name}」的武器，换个名字试试，比如 /基质 寒夜幽影"
ESSENCE_NONE = "{name} 没有基质词条（3 星武器装不了基质）"
ESSENCE_TOO_MANY = "一次最多查 3 把武器"
ESSENCE_USAGE = "发 /基质 武器名，看这把武器的基质去哪个重度能量淤积点刷。一次最多写 3 把，比如 /基质 寒夜幽影 宏愿；也可以写干员名查他的专武。"
ESSENCE_NO_DATA = "基质数据还没准备好，请稍后再试"
ZMD_USAGE = "发 /zmd干员 名字 查终末地的资料，外号也行，比如 /zmd干员 提丰。"
ZMD_NOT_READY = "终末地的资料还没准备好，请稍后再试"
ZMD_NOT_FOUND = "没找到叫「{name}」的终末地资料，换个名字或外号试试。"
LOOKUP_CANDIDATES = "找到多个结果：{names}\n请输入更完整的名字"
LOOKUP_NO_SIGNATURE = "{name} 没有专属武器"
LOOKUP_RECOMMENDED = "，推荐武器：{names}"
RENDER_FAILED = "资料图生成失败，请稍后再试"

_sync_lock = asyncio.Lock()
_notice_lock = asyncio.Lock()  # 一轮更新通知要发两三分钟，这期间再同步（例如手动 /资料库更新）不会重发
_cache: dict = {"mtime": None, "index": None, "key": None, "resolver": None}
_background: set[asyncio.Task] = set()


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
        _cache.update(key=key, resolver=Resolver(index, _read_json(ALIASES_FILE, {})))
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




async def _cached_image(url: str, name: str) -> str:
    try:
        path = IMAGE_DIR / name
        if not path.exists() or not path.stat().st_size:
            IMAGE_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
            async with asyncio.timeout(IMAGE_LIMIT), data.http_client() as client:
                response = await client.get(url, timeout=20)
                response.raise_for_status()
            # 存下的图不会再下载：图源出故障时用 200 回的网页或空内容不能存
            if not response.content or not response.headers.get("content-type", "").startswith("image/"):
                raise ValueError("not a picture")
            tmp = path.with_name(f"{path.name}.{os.getpid()}.{time.monotonic_ns()}.part")  # 两个请求同时下载同一张也不会互相删掉
            tmp.write_bytes(response.content)
            tmp.replace(path)
        return path.as_uri()
    except MatcherException:
        raise
    except Exception as e:
        logger.warning(f"Endfield wiki image unavailable: {type(e).__name__}")
        return ""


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
        result = resolver._find(word, ("operator",))
    else:
        result = resolver.resolve(name)
    if result is None:
        return None
    return result, resolver.labels.get((result.kind, result.id), "")


async def _lookup_rule(event: MessageEvent, state: T_State) -> bool:
    text = event.get_plaintext().strip()
    if not text.startswith("/") or len(text) > 30:
        return False
    # 名字匹配会去掉空格并容许错字，带参数的指令也可能误中。
    if text.split(maxsplit=1)[0][1:] in {ESSENCE_COMMAND, *ESSENCE_ALIASES}:
        return False
    loaded = _resolver()
    if not loaded:
        return False
    result = loaded[1].resolve(text[1:])
    if result is None:
        return False
    state["wiki_result"] = result
    return True


def _builds() -> tuple[dict, int]:
    """endfield_guide 保存的群友配装统计（该插件或其数据缺失时为空）。"""
    with contextlib.suppress(Exception):
        from plugins import endfield_guide
        from plugins.endfield_guide import builds

        return endfield_guide.build_store.stats(endfield_guide.echo_store.optout()), builds.MIN_SAMPLE
    return {"operators": {}, "sets": {}}, 3


def _loose_usage(series: dict) -> dict | None:
    """谁穿着某个散件系列的装备，依据 endfield_guide 保存的群友配装。"""
    with contextlib.suppress(Exception):
        from plugins import endfield_guide

        return endfield_guide.build_store.wearers({p["name"] for p in series["pieces"]}, endfield_guide.echo_store.optout())
    return None


def _partners(operator_id: str) -> dict | None:
    """该干员在群友高难通关中的队友，由 endfield_guide 保存（没有数据时为 None）。"""
    with contextlib.suppress(Exception):
        from plugins import endfield_guide

        return endfield_guide.team_partners().get(operator_id)
    return None


def _lookup_message(index: dict, result: Result) -> str:
    if result.kind == "candidates":
        return LOOKUP_CANDIDATES.format(names="、".join(result.candidates))
    if result.kind == "no_signature":
        op = index["operators"][result.id]
        rec = "、".join(index["weapons"][w]["name"] for w in op.get("recommended", []) if w in index["weapons"])
        return LOOKUP_NO_SIGNATURE.format(name=op["name"]) + (LOOKUP_RECOMMENDED.format(names=rec) if rec else "")
    return ""


async def _weapon_icon(weapon: dict) -> str:
    return await _cached_image(data.weapon_icon_url(weapon["icon"]), f"wpn_{weapon['icon']}.png")


async def _send_page(html: str) -> None:
    image = await ef_theme.render_page(html, render.WIDTH, template_path=DATA_DIR.as_uri(), cache=True)
    await UniMessage.image(raw=image).send()


lookup = on_message(rule=_lookup_rule, priority=95, block=True)


@lookup.handle()
async def _handle_lookup(state: T_State) -> None:
    await send_result(state["wiki_result"], lookup)


zmd_operator = on_command("zmd干员", aliases={"终末地干员"}, rule=strict, priority=5, block=True)


@zmd_operator.handle()
async def _handle_zmd(arg: Message = CommandArg()) -> None:
    name = arg.extract_plain_text().strip()
    if not name:
        await zmd_operator.finish(ZMD_USAGE)
    found = resolve_query(name)
    if not found:
        if len(name) <= MAX_NAME and _resolver() is None:
            await zmd_operator.finish(ZMD_NOT_READY)
        await zmd_operator.finish(ZMD_NOT_FOUND.format(name=re.sub(r"\d{5,}", "<id>", name[:MAX_NAME])))
    await send_result(found[0], zmd_operator)


async def send_result(result: Result, matcher: type[Matcher]) -> None:
    """直接查名字和指定游戏时共用同一套文字回答和出图处理。"""
    index, _ = _resolver()
    version = index.get("version", "")

    if message := _lookup_message(index, result):
        await matcher.finish(message)

    try:
        render.RICH_CSS = await rich_css(index)
        if result.kind == "weapon":
            weapon = index["weapons"][result.id]
            icon = await _weapon_icon(weapon)
            html = render.weapon_html(weapon, icon, version, result.note)
        elif result.kind == "equip_set":
            equip_set = index["equip_sets"][result.id]
            stats, min_sample = _builds()
            srcs = await asyncio.gather(*(_cached_image(data.equip_icon_url(p["icon"]), f"eq_{p['icon']}.png") for p in equip_set["pieces"]))
            icons = {p["id"]: src for p, src in zip(equip_set["pieces"], srcs)}
            usage = _loose_usage(equip_set) if equip_set.get("loose") else stats["sets"].get(equip_set["name"])
            html = render.equip_set_html(equip_set, icons, version, usage, min_sample, result.note)
        else:
            op = index["operators"][result.id]
            icon = await _cached_image(data.char_icon_url(op["id"]), f"chr_{op['id']}.png")
            sig = index["weapons"].get(op.get("signature_weapon") or "", {}).get("name", "")
            stats, min_sample = _builds()
            builds = stats["operators"].get(op["name"])
            items = index.get("equip_items", {})
            listed = (builds.get("by_potential") if op.get("rarity") == 6 else builds.get("builds")) or [] if builds else []
            worn = {p["name"]: None for build in listed for p in build.get("pieces", [])}
            names = [name for name in worn if name in items]
            srcs = await asyncio.gather(*(_cached_image(data.equip_icon_url(items[n]["icon"]), f"eq_{items[n]['icon']}.png") for n in names))
            pieces = {n: {"src": src, "attrs": items[n]["attrs"]} for n, src in zip(names, srcs)}
            ship = [slot["icon"] for slot in op.get("logistics", []) if slot.get("icon")]
            ship_srcs = await asyncio.gather(*(_cached_image(data.logistics_icon_url(i), f"ship_{i}.png") for i in ship))
            team = _partners(op["id"])
            mates = sorted({cid for cid, _ in (team or {}).get("mates", [])} | {cid for ids, _ in (team or {}).get("teams", []) for cid in ids} - {op["id"]})
            mate_srcs = await asyncio.gather(*(_cached_image(data.char_icon_url(c), f"chr_{c}.png") for c in mates))
            names = {cid: o["name"] for cid, o in index["operators"].items()}
            html = render.operator_html(op, icon, version, sig, builds, min_sample, pieces, dict(zip(ship, ship_srcs)),
                                        team, {c: {"src": s, "name": names.get(c, "")} for c, s in zip(mates, mate_srcs)})
        await _send_page(html)
    except MatcherException:
        raise
    except Exception as e:
        logger.warning(f"Endfield wiki render failed: {type(e).__name__}")
        await matcher.finish(RENDER_FAILED)


essence = on_command(ESSENCE_COMMAND, aliases=ESSENCE_ALIASES, rule=strict, priority=5, block=True)


async def _essence_html(index: dict, selected: dict[str, str]) -> str:
    version = index.get("version", "")
    info = index["essence"]
    # 词条和本地图片只用于本次渲染，不改缓存里的武器和淤积点。
    weapons = [dict(index["weapons"][wid], terms=info["weapons"][wid]) for wid in selected]
    rows = data.essence_points(info, list(selected))
    if len(weapons) > 1:
        icons = await asyncio.gather(*(_weapon_icon(w) for w in weapons))
        return render.essence_multi_html(weapons, dict(zip(selected, icons)), info["terms"], rows, version)

    hits = [row for row in rows if row["hits"][0]]
    names = sorted({row["point"]["icon"] for row in hits if row["point"]["icon"]})
    srcs = await asyncio.gather(*(_cached_image(data.enemy_icon_url(n), f"enemy_{n}.png") for n in names))
    icons = dict(zip(names, srcs))
    for row in hits:
        row["icon_src"] = icons.get(row["point"]["icon"], "")
    weapon = weapons[0]
    icon = await _weapon_icon(weapon)
    return render.essence_weapon_html(weapon, icon, info["terms"], rows, version, selected[weapon["id"]])


@essence.handle()
async def _handle_essence(arg: Message = CommandArg()) -> None:
    names = re.findall(r"[^\s，,、]+", arg.extract_plain_text())
    if not names:
        await essence.finish(ESSENCE_USAGE)
    if len(names) > ESSENCE_MAX:
        await essence.finish(ESSENCE_TOO_MANY)
    loaded = _resolver()
    if not loaded or not loaded[0].get("essence"):
        await essence.finish(ESSENCE_NO_DATA)
    index, resolver = loaded
    selected: dict[str, str] = {}
    for name in names:
        result = resolver.weapon_for(name)
        if not result or (result.kind == "weapon" and result.id not in index["weapons"]):
            await essence.finish(ESSENCE_NOT_FOUND.format(name=re.sub(r"\d{5,}", "<id>", name)))
        if message := _lookup_message(index, result):
            await essence.finish(message)
        if result.id not in index["essence"]["weapons"]:
            await essence.finish(ESSENCE_NONE.format(name=index["weapons"][result.id]["name"]))
        selected[result.id] = result.note or selected.get(result.id, "")

    try:
        render.RICH_CSS = await rich_css(index)
        await _send_page(await _essence_html(index, selected))
    except MatcherException:
        raise
    except Exception as e:
        logger.warning(f"Endfield wiki essence render failed: {type(e).__name__}")
        await essence.finish(RENDER_FAILED)


# ── 数据同步和更新通知 ─────────────────────────────────────────────────


async def _notify_all_groups(
    version: dict, previous: str, new_names: dict[str, list[str]], done: list[int] | None = None, saved: Callable[[], None] = lambda: None
) -> bool:
    """新数据一进索引就发送，不管几点（数据都是一大早出来的）。发完了（或者不用发）时返回 True；
    机器人不在线、群列表读不到、或者有群发送失败而这一轮一个群都没送达时返回 False，下一轮同步再发。

    只在版本新增了干员或武器时才发：只新增套装或关卡，
    或只改了数值和文字的版本，照常收录，但不在群里通知。

    done 里的群（重启前已经发过或拒收过）跳过；送达或拒收的群随即加进 done，再调用 saved 记下来。
    """
    if not (new_names.get("干员") or new_names.get("武器")):
        logger.info(f"Endfield wiki: {version['id']} adds no operator or weapon, no group notice")
        return True
    bot = first_bot()
    if bot is None:
        logger.warning("Endfield wiki: no bot online, update notice postponed")
        return False
    published = version.get("publishedAt", "")[:10]
    message = "\n".join([f"AKEData 终末地解包数据已更新\n{previous} → {version['id']}（{published}）", *changes.notice_lines(new_names)])
    try:
        groups = await bot.get_group_list()
    except Exception as e:
        logger.warning(f"Endfield wiki: group list not read ({type(e).__name__}), update notice postponed")
        return False
    done = [] if done is None else done
    skip = set(done)
    left = [group for group in groups if group["group_id"] not in skip]
    logger.info(f"Endfield wiki update notice started for {version['id']}: {len(left)} of {len(groups)} groups to go")
    outcomes = {"sent": 0, "refused": 0, "failed": 0}
    for group in left:
        outcome = await _send_notice(bot, group["group_id"], message)
        outcomes[outcome] += 1
        if outcome != "failed":  # 发送失败的群不记，下一轮只给它们补发
            done.append(group["group_id"])
            saved()
        if outcome != "refused":  # 被拒的群什么也没收到，不用为它等发送间隔
            await asyncio.sleep(NOTIFY_GAP)
    logger.info(f"Endfield wiki update notice sent to {outcomes['sent']} of {len(groups)} groups "
                f"({outcomes['refused']} do not take pushes, {outcomes['failed']} failed)")
    return bool(outcomes["sent"]) or not outcomes["failed"]


async def _send_notice(bot, group_id: int, message: str) -> str:
    """给一个群发更新通知："sent"；群不让机器人主动发言 "refused"；失败了隔一会再试一次还不行 "failed"。"""
    for attempt in range(2):
        if attempt:
            await asyncio.sleep(NOTIFY_GAP)
        try:
            await (first_bot() or bot).send_group_msg(group_id=group_id, message=message)  # 发送期间连接可能已经重建
            return "sent"
        except Exception as e:
            if unprompted_refused(e):
                return "refused"
            logger.warning(f"Endfield wiki notice failed for one group: {type(e).__name__}")
    return "failed"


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
        if expired and first_bot() is None:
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


async def _sync(force: bool) -> str:
    async with _sync_lock:
        DATA_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
        state = _read_json(STATE_FILE, {})
        async with data.http_client() as client:
            current = _index()  # 与查资料共用的缓存：每 10 分钟检查一次，不必每次重新解析整份索引
            outdated = current is None or current.get("schema", 1) < data.INDEX_SCHEMA
            current = current or {}
            # 增辉条件的文件和数据表分开发布，可能晚一些才出。
            late_goals = changes.goal_gaps(current) and time.time() - state.get("synced_at", 0) >= GOAL_RETRY_SECONDS
            # 手写的活动名改了：同一个版本也要重建，日历才跟得上
            renamed = (current.get("calendar") or {}).get("named", {}) != data.activity_names(DATA_DIR)
            force = force or outdated or bool(late_goals) or renamed
            manifest = await data.fetch_manifest(client)
            latest = next(v for v in manifest["versions"] if v["id"] == manifest["latest"])
            previous = state.get("version")
            if latest["id"] == previous and not force:  # 没有索引时 outdated 已经要求重建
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
                await data.download_tables(client, latest["tableCfgPath"], table_dir)
                counts = await asyncio.to_thread(data.build_index, table_dir, latest, building)
                new_index = await asyncio.to_thread(_read_json, building, {})
                # 先看一眼再替换：AKEData 改了字段名时，可能建出一份几乎是空的索引，那样所有查询都会没反应
                before = len(old_index.get("operators") or {})
                if not counts["operators"] or counts["operators"] < before * 0.8:
                    raise ValueError(f"the new index has {counts['operators']} operators (was {before}); the old one is kept")
                if gone := changes.emptied(old_index, new_index):
                    raise ValueError(f"the new index has nothing left in {', '.join(gone)}; the old one is kept")
                found = changes.problems(new_index)
                unseen = [item for item in found if item not in set(state.get("problems", []))]
                saved = {"version": latest["id"], "published": latest.get("publishedAt", ""),
                         "synced_at": time.time(), "problems": found}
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


@get_driver().on_startup
async def _startup_sync() -> None:
    async def run() -> None:
        await asyncio.sleep(30)
        await _scheduled_sync()

    task = asyncio.get_running_loop().create_task(run())
    _background.add(task)
    task.add_done_callback(_background.discard)


force_sync = on_command("资料库更新", rule=strict, permission=SUPERUSER, priority=5, block=True)


@force_sync.handle()
async def _() -> None:
    try:
        message = await sync(force=True)
    except Exception as e:
        message = f"同步失败：{type(e).__name__}"
    await force_sync.finish(message)
