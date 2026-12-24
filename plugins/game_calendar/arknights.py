"""游戏数据表里的明日方舟活动和卡池，给日历用。

表来自 yuanyan3060/ArknightsGameResource：活动用 activity_table.json，卡池用 gacha_table.json，时间是 unix 秒。
表要等游戏更新后才有新活动，通常是开放当天，写的又常是维护前的整点：提前知道、开放时间写得准的是官方公告
（services/ark_sources.py），两边由 services/ark_merge.py 合在一起。
常驻的标准寻访和中坚寻访，UP 干员官方只画在图里，用 PRTS 保存的卡池详情（weedy.prts.wiki），这部分可有可无。

磁盘上保存一份小索引，仓库的版本文件变化时重建。
一起生成的还有 /本周任务 用的每周内容（`weekly`）：周常任务（mission_table）、
剿灭作战轮换（campaign_table，关卡名取自 stage_table）和保全派驻赛季（climb_tower_table）。

持续一年的模式（集成战略、生息演算、卫戍协议·规程……）不显示，只在新开时显示：开放前一周和开放后
NEW_MODE 时间内。只凭持续时间识别，所以以后再有这类模式也不用手动处理。
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from collections.abc import Awaitable, Callable
from pathlib import Path

import httpx
from nonebot import logger

from plugins.shared import write_json

RAW = "https://raw.githubusercontent.com/yuanyan3060/ArknightsGameResource"
VERSION_URL = f"{RAW}/refs/heads/main/version"
ACTIVITY_URL = f"{RAW}/main/gamedata/excel/activity_table.json"
GACHA_URL = f"{RAW}/main/gamedata/excel/gacha_table.json"
POOL_DETAIL_URL = "https://weedy.prts.wiki/gacha_table.json"
WEEKLY_URLS = {name: f"{RAW}/main/gamedata/excel/{name}.json" for name in ("mission_table", "campaign_table", "climb_tower_table", "stage_table")}
FETCH_LIMIT = 300  # 秒：一次请求从头到尾的上限；最大的表约 20 MB，平时几秒
# 连不上、太慢、回的不是 JSON，或者内容换了写法：坏的那一部分留着旧内容，别的部分照常更新
BROKEN = (httpx.HTTPError, TimeoutError, ValueError, TypeError, LookupError, AttributeError)
SAME_MOMENT = 300  # 秒：数据表和公告给同一活动的时间通常相同
SAME_DAY = 12 * 3600  # ……维护日除外：数据表写 07:00，公告写 12:00
USER_AGENT = "QQBot-GameCalendar/1.0 (non-commercial QQ group bot; activity calendar)"
KEEP_ENDED = 30 * 86400  # 结束超过这么久的活动不保留
MAX_AGE = 12 * 3600  # 至少隔这么久重建一次：卡池详情的出现与游戏版本无关
PERMANENT = 180 * 86400  # 开放时间比这更长的卡池（归航寻访……）不算限时
NEW_MODE = 7 * 86400  # 持续一年的模式在开放后保留这么久（日历在开放前后一周内显示它）
GENERIC_POOL_NAME = "适合多种场合的强力干员"
# 活动类型前缀 -> 类型标签。
KINDS = (
    ("CHECKIN", "签到"), ("LOGIN", "签到"), ("BLESS", "签到"), ("PRAY", "签到"), ("UNIQUE", "签到"),
    ("MINISTORY", "故事集"), ("TYPE_MAINSS", "主线"), ("TYPE_ACT", "活动"), ("VEC_BREAK", "矢量突破"),
    ("BOSS_RUSH", "引航者"), ("AUTOCHESS", "卫戍协议"), ("ENEMY_DUEL", "争锋频道"), ("MULTIPLAY", "多人"),
    ("ROGUE", "集成战略"), ("SANDBOX", "生息演算"), ("SWITCH", "合作"),
)
# 卡池 id 前缀 -> 卡池类型；什么都没匹配上的 id 跳过（新手池和回归池）。
POOL_KINDS = (
    ("FESCLASSIC", "中坚甄选"), ("CLASSIC", "中坚寻访"), ("LIMITED", "限定寻访"), ("LINKAGE", "联动寻访"),
    ("SPECIAL", "定向甄选"), ("DOUBLE", "标准寻访"), ("SINGLE", "标准寻访"), ("NORM", "标准寻访"),
)


def _kind(activity_type: str, replicate: bool, activity_id: str = "") -> str:
    label = next((label for prefix, label in KINDS if activity_type.startswith(prefix)), "")
    if not label and "autochess" in activity_id:  # 卫戍协议的行类型是 DEFAULT
        label = "卫戍协议"
    return f"{label}·复刻" if replicate and label == "活动" else label


def _pool_note(row: dict, names: dict[str, str]) -> str:
    """没有固定 UP 的卡池在 dynMeta 里列出的 6 星干员（2026 年感谢庆典卡池，规则类型 12）。
    否则为空：这样的卡池不显示（中坚甄选和未公布的 UP 都不显示）。"""
    listed = [names.get(char_id, "") for char_id in (row.get("dynMeta") or {}).get("charIdList") or []]
    listed = [name for name in listed if name]
    return f"6★：{'、'.join(listed)}" if listed else ""


def featured(pool_details: dict, names: dict[str, str]) -> dict[str, list[str]]:
    """PRTS 的卡池详情里，每个卡池 id 的 6 星 UP 干员。"""
    up = {}
    for pool in pool_details.get("gachaPoolClient") or []:
        groups = (((pool.get("gachaPoolDetail") or {}).get("detailInfo") or {}).get("upCharInfo") or {}).get("perCharList") or []
        six = [names.get(char_id, "") for group in groups if group.get("rarityRank") == 5 for char_id in group.get("charIdList") or []]
        up[pool.get("gachaPoolId")] = [name for name in six if name]
    return up


def build(activity_table: dict, gacha_table: dict, up: dict[str, list[str]], names: dict[str, str],
          now: float) -> tuple[list[dict], list[dict]]:
    """从游戏数据表得到 (活动, 卡池)：正在进行、即将开始或最近结束的。"""
    activities = [
        {"id": row["id"], "name": row["name"], "kind": _kind(row.get("type", ""), bool(row.get("isReplicate")), row["id"]), "start": row["startTime"], "end": row["endTime"]}
        for row in (activity_table.get("basicInfo") or {}).values()
        if row.get("name") and row.get("startTime") and row.get("endTime", 0) > now - KEEP_ENDED
        and (row["endTime"] - row["startTime"] <= PERMANENT or row["startTime"] >= now - NEW_MODE)
    ]
    pools = []
    for row in gacha_table.get("gachaPoolClient") or []:
        kind = next((label for prefix, label in POOL_KINDS if str(row.get("gachaPoolId", "")).startswith(prefix)), "")
        start, end = row.get("openTime") or 0, row.get("endTime") or 0
        if not kind or not start or end <= now - KEEP_ENDED or end - start > PERMANENT:
            continue
        name = row.get("gachaPoolName") or ""
        pools.append({"id": row["gachaPoolId"], "name": kind if not name or name == GENERIC_POOL_NAME else name, "kind": kind, "up": up.get(row["gachaPoolId"], []),
                      "note": _pool_note(row, names), "start": start, "end": end})
    return sorted(activities, key=lambda a: a["start"]), sorted(pools, key=lambda p: p["start"])


async def _fetch(client: httpx.AsyncClient, url: str, params: dict | None = None) -> httpx.Response:
    """httpx 的超时只管两次收到数据之间隔多久，对方一点一点地发就永远不超时，所以整次请求另有上限。"""
    async with asyncio.timeout(FETCH_LIMIT):
        return (await client.get(url, params=params)).raise_for_status()


def plain(name: str) -> str:
    """用于比较的名字：只留文字，这样 感谢庆典2026限时签到活动（公告）也能对上 感谢庆典限时签到（数据表）。"""
    return "".join(ch for ch in name if ch.isalnum() and not ch.isdigit()).lower()


def build_weekly(missions: dict, campaigns: dict, towers: dict, stages: dict) -> dict:
    """按类型分组的周常任务（每类一行，含档位和分数）、剿灭作战轮换和保全派驻赛季。"""
    kinds: dict[str, dict] = {}
    for row in sorted((m for m in missions.get("missions", {}).values() if m.get("type") == "WEEKLY"), key=lambda m: m.get("sortId", 0)):
        text = row.get("description", "")
        kind = kinds.setdefault(re.sub(r"\d+", "{}", text, count=1), {"counts": [], "points": 0})
        if number := re.search(r"\d+", text):
            kind["counts"].append(int(number.group()))
        kind["points"] += row.get("periodicalPoint", 0)
    lines = []
    for template, kind in kinds.items():
        counts = sorted(kind["counts"])
        amount = f"{counts[0]}–{counts[-1]}" if len(counts) > 1 else str(counts[0]) if counts else ""
        lines.append({"desc": template.format(amount) if "{}" in template else template, "points": kind["points"]})
    now = time.time()
    rewards = [r for r in missions.get("weeklyRewards", {}).values() if r.get("beginTime", 0) <= now <= r.get("endTime", 0)]
    rotations = [
        {"stage": (stages.get(r.get("stageId", "")) or {}).get("name", ""), "open": r.get("startTs", 0), "close": r.get("endTs", 0)}
        for r in campaigns.get("campaignRotateStageOpenTimes", [])
    ]
    seasons = [{"name": s.get("name", ""), "open": s.get("startTs", 0), "close": s.get("endTs", 0)} for s in towers.get("seasonInfos", {}).values()]
    return {
        "missions": lines,
        "mission_count": sum(len(k["counts"]) or 1 for k in kinds.values()),
        "points": sum(line["points"] for line in lines),
        "goal": sum(r.get("periodicalPointCost", 0) for r in rewards),
        "annihilation": rotations,
        "sss": seasons,
    }


def load(cache_file: Path) -> dict:
    try:
        return json.loads(cache_file.read_text("utf-8"))
    except (OSError, ValueError):
        return {}


def _operator_names(character_table: Path) -> dict[str, str]:
    """从本地保存的干员表得到 干员 id -> 名字；表不存在时为空。"""
    try:
        return {char_id: row.get("name", "") for char_id, row in json.loads(character_table.read_text("utf-8")).items()}
    except (OSError, ValueError):
        return {}


async def refresh(cache_file: Path, character_table: Path, on_new_version: Callable[[], Awaitable[None]]) -> str:
    """把索引更新到最新。返回做了什么（什么都没做时为 "unchanged"）。

    游戏数据出了新版本，先等 on_new_version 把别的页面用的那几张表也更新了：新干员的名字要从里面查，
    卡池页、欧非榜、开盒也不用等到第二天早上的检查。"""
    cached = load(cache_file)
    now, done = time.time(), []
    async with httpx.AsyncClient(timeout=httpx.Timeout(90, connect=20), follow_redirects=True, headers={"User-Agent": USER_AGENT}) as client:
        version = (await _fetch(client, VERSION_URL)).text.strip()
        if cached.get("version") != version:
            await on_new_version()
        if cached.get("version") != version or "game_activities" not in cached or now - cached.get("fetched", 0) >= MAX_AGE:
            names = _operator_names(character_table)
            try:
                up = featured((await _fetch(client, POOL_DETAIL_URL)).json(), names)
            except BROKEN:
                up = {}  # 卡池照样列出，只是没有 UP 干员
            try:
                tables = [(await _fetch(client, url)).json() for url in (ACTIVITY_URL, GACHA_URL)]
                activities, pools = build(*tables, up, names, now)
            except BROKEN as e:
                logger.warning(f"Arknights calendar: game data not rebuilt, the old one is kept: {type(e).__name__}")
            else:
                # 一条都没有，多半是表换了字段名。真没有的话留着旧的也不碍事：过了结束时间就不会显示
                if not activities or not pools:
                    logger.warning(f"Arknights calendar: the new tables hold {len(activities)} activities and "
                                   f"{len(pools)} pools, the old list is kept for the empty one")
                activities = activities or cached.get("game_activities") or []
                pools = pools or cached.get("pools") or []
                cached.update(version=version, fetched=now, game_activities=activities, pools=pools)
                done.append(f"game data {version}: {len(activities)} activities, {len(pools)} pools")
        if (cached.get("weekly") or {}).get("version") != version:  # stage_table 约 20 MB：每个游戏版本只下一次
            try:
                tables = {name: (await _fetch(client, url)).json() for name, url in WEEKLY_URLS.items()}
                weekly = build_weekly(tables["mission_table"], tables["campaign_table"], tables["climb_tower_table"], tables["stage_table"].get("stages", {}))
                cached["weekly"] = {"version": version, **weekly}
                done.append(f"weekly: {len(weekly['missions'])} mission kinds")
            except (httpx.HTTPError, TimeoutError, ValueError) as e:  # 保留旧的每周部分；下次再请求
                done.append(f"weekly unavailable ({type(e).__name__})")
            except BROKEN as e:  # 表换了写法，再下一遍也一样读不懂：保留旧的，等下一个游戏版本
                logger.warning(f"Arknights calendar: weekly tables of {version} not understood: {type(e).__name__}")
                cached["weekly"] = {**(cached.get("weekly") or {}), "version": version}
                done.append(f"weekly unreadable ({type(e).__name__})")
    if not done:
        return "unchanged"
    kept = {name: cached[name] for name in ("version", "fetched", "game_activities", "pools", "weekly") if name in cached}
    cache_file.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    write_json(cache_file, kept, ensure_ascii=False)
    return "; ".join(done)
