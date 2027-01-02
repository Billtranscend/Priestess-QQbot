"""游戏数据表里的明日方舟活动和卡池，给日历用。

表来自 yuanyan3060/ArknightsGameResource：活动用 activity_table.json，卡池用 gacha_table.json，时间是 unix 秒。
表要等游戏更新后才有新活动，通常是开放当天，写的又常是维护前的整点：提前知道、开放时间写得准的是官方公告
（services/ark_sources.py），两边由 services/ark_merge.py 合在一起。
常驻的标准寻访和中坚寻访，UP 干员官方只画在图里，用 plugins/ark_tables.py 里那份卡池详情（来自 weedy.prts.wiki），
详情比新版本出得晚，所以画的时候现查。

磁盘上保存一份小索引，仓库的版本文件变化时重建。

持续一年的模式（集成战略、生息演算、卫戍协议·规程……）不显示，只在新开时显示：开放前一周和开放后
NEW_MODE 时间内。只凭持续时间识别，所以以后再有这类模式也不用手动处理。
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from collections.abc import Awaitable, Callable, Iterable
from pathlib import Path

import httpx
from loguru import logger

from plugins.ark_tables import gacha_table_data, generic_name
from plugins.shared import write_json
from plugins.skland.schemas.garrison import GarrisonIndex
from plugins.skland.services.gacha import ark_ups
from plugins.skland_resource_resilience.ark_data import Revision
from plugins.skland_resource_resilience.download import one_word

REPO = "yuanyan3060/ArknightsGameResource"
RAW = f"https://raw.githubusercontent.com/{REPO}"
VERSION_URL = f"{RAW}/refs/heads/main/version"
COMMIT_URL = f"https://api.github.com/repos/{REPO}/git/ref/heads/main"
TABLES = ("activity_table.json", "gacha_table.json")
FETCH_LIMIT = 300  # 秒：一次请求从头到尾的上限，平时几秒
# 连不上、太慢、回的不是 JSON，或者内容换了写法：坏的那一部分留着旧内容，别的部分照常更新
BROKEN = (httpx.HTTPError, TimeoutError, ValueError, TypeError, LookupError, AttributeError)
SAME_MOMENT = 300  # 秒：数据表和公告给同一活动的时间通常相同
SAME_DAY = 12 * 3600  # ……维护日除外：数据表写 07:00，公告写 12:00
USER_AGENT = "QQBot-GameCalendar/1.0 (non-commercial QQ group bot; activity calendar)"
KEEP_ENDED = 30 * 86400  # 结束超过这么久的活动不保留
PERMANENT = 180 * 86400  # 开放时间比这更长的卡池（归航寻访……）不算限时
NEW_MODE = 7 * 86400  # 持续一年的模式在开放后保留这么久（日历在开放前后一周内显示它）
SCHEMA = 4  # 缓存的版本号必须同时对应活动和卡池，不能信任可能混用两版的索引。
GARRISON_ISSUE = "卫戍协议活动表或敌人图鉴无法读取，请核对游戏表"
ACTIVITY_WORDS = (("签到", "签到"), ("登录", "签到"), ("合作", "合作"), ("纪念", "纪念"))
QUOTED_NAME = re.compile(r'「[^」]*」|【[^】]*】|“[^”]*”|『[^』]*』|《[^》]*》|"[^"]*"')
# 活动类型前缀 -> 类型标签。
KINDS = (
    ("CHECKIN", "签到"), ("LOGIN", "签到"), ("BLESS", "签到"), ("PRAY", "签到"), ("UNIQUE", "签到"),
    ("MINISTORY", "故事集"), ("TYPE_MAINSS", "主线"), ("TYPE_ACT", "活动"), ("VEC_BREAK", "矢量突破"),
    ("BOSS_RUSH", "引航者"), ("AUTOCHESS", "卫戍协议"), ("ENEMY_DUEL", "争锋频道"), ("MULTIPLAY", "多人"),
    ("ROGUE", "集成战略"), ("SANDBOX", "生息演算"),
)


def garrison_index(table: dict, handbook: dict) -> GarrisonIndex:
    """图鉴编号与战斗编号可能不同，名字和图标都按图鉴取。"""
    bosses = table["autoChessData"]["bossInfoDict"]
    enemies = {bid: row["handbookEnemyId"] for bid, row in bosses.items() if row.get("handbookEnemyId")}
    names = {eid: row["name"] for eid, row in handbook["enemyData"].items() if eid in enemies.values() and row.get("name")}
    if not names or not table["activity"]["AUTOCHESS"]:
        raise ValueError("empty garrison tables")
    index = GarrisonIndex(enemies=enemies, names=names, activities=table["activity"]["AUTOCHESS"])
    for versions in index.activities.values():
        for version in versions.values():
            version.max_level = max(version.shopLevelDisplayDataDict, default=0)
    return index


def activity_word(text: str) -> str:
    """引号内是活动的专名，不能用来判断活动类型。"""
    outside = QUOTED_NAME.sub(" ", text)
    return next((label for word, label in ACTIVITY_WORDS if word in outside), "")


def _kind(activity_type: str, replicate: bool, activity_id: str = "", name: str = "") -> str:
    if word := activity_word(name):
        return word
    label = next((label for prefix, label in KINDS if activity_type.startswith(prefix)), "")
    if not label and "autochess" in activity_id:  # 卫戍协议的行类型是 DEFAULT
        label = "卫戍协议"
    return f"{label}·复刻" if replicate and label == "活动" else label


def _named(char_ids: Iterable[str]) -> list[str]:
    """干员的名字，查大家共用的那张表；表里还没有的不算。"""
    operators = gacha_table_data.operator_catalog.by_id
    return [operators[char_id].name for char_id in char_ids if char_id in operators]


def featured() -> dict[str, list[str]]:
    """每个卡池 id 的 6 星 UP 干员。"""
    return {pool_id: _named(six) for pool_id, six in ark_ups().items()}


def note_of(six: list[str]) -> str:
    """没有固定 UP 的卡池自己列出的 6 星干员（2026 年感谢庆典卡池，规则类型 12）。没有的是空的。"""
    names = _named(six)
    return f"6★：{'、'.join(names)}" if names else ""


def build(activity_table: dict, gacha_table: dict, now: float) -> tuple[list[dict], list[dict]]:
    """从游戏数据表得到 (活动, 卡池)：正在进行、即将开始或最近结束的。"""
    activities = [
        {"id": row["id"], "name": row["name"], "start": row["startTime"], "end": row["endTime"],
         "kind": _kind(row.get("type", ""), bool(row.get("isReplicate")), row["id"], row["name"])}
        for row in (activity_table.get("basicInfo") or {}).values()
        if row.get("name") and row.get("startTime") and row.get("endTime", 0) > now - KEEP_ENDED
        and (row["endTime"] - row["startTime"] <= PERMANENT or row["startTime"] >= now - NEW_MODE)
    ]
    pools = []
    rows = gacha_table.get("gachaPoolClient") or []
    rules = gacha_table_data.rules
    generic = rules.generic or generic_name([row.get("gachaPoolName") or "" for row in rows])
    for row in rows:
        start, end = row.get("openTime") or 0, row.get("endTime") or 0
        if not start or end <= now - KEEP_ENDED or end - start > PERMANENT:
            continue
        pid = row["gachaPoolId"]
        number = row.get("gachaRuleType", rules.guess(pid))
        policy = rules.get(pid, number)
        kind = policy.calendar_kind
        name = row.get("gachaPoolName") or ""
        pools.append({"id": pid, "name": kind if not name or name == generic else name, "kind": kind,
                      "six": (row.get("dynMeta") or {}).get("charIdList") or [], "start": start, "end": end,
                      "rule": number})
    return sorted(activities, key=lambda a: a["start"]), sorted(pools, key=lambda p: p["start"])


async def _fetch(client: httpx.AsyncClient, url: str) -> httpx.Response:
    """httpx 的超时只管两次收到数据之间隔多久，对方一点一点地发就永远不超时，所以整次请求另有上限。"""
    async with asyncio.timeout(FETCH_LIMIT):
        return (await client.get(url)).raise_for_status()


def plain(name: str) -> str:
    """用于比较的名字：只留文字，这样 感谢庆典2026限时签到活动（公告）也能对上 感谢庆典限时签到（数据表）。"""
    return "".join(ch for ch in name if ch.isalnum() and not ch.isdigit()).lower()


def load(cache_file: Path) -> dict:
    try:
        return json.loads(cache_file.read_text("utf-8"))
    except (OSError, ValueError):
        return {}


async def refresh(cache_file: Path, on_new_version: Callable[[str], Awaitable[Revision | None]]) -> str:
    """把索引更新到最新。返回做了什么（什么都没做时为 "unchanged"）。

    游戏数据出了新版本，先等 on_new_version 把大家共用的那几张表也更新了：
    卡池页、欧非榜、开盒不用等到第二天早上的检查。"""
    cached = load(cache_file)
    async with httpx.AsyncClient(timeout=httpx.Timeout(90, connect=20), follow_redirects=True, headers={"User-Agent": USER_AGENT}) as client:
        version = one_word((await _fetch(client, VERSION_URL)).content)
        if cached.get("version") == version and cached.get("schema") == SCHEMA:
            return "unchanged"
        revision = await on_new_version(version)
        try:
            # 从认准的提交取：网址写 main 的话，CDN 可能还给几分钟前的旧表，配着新版本号存下来，到下个版本才会再取
            if revision and revision.version == version:
                commit, gacha = revision.commit, revision.pools
            else:
                commit = (await _fetch(client, COMMIT_URL)).json()["object"]["sha"]
                if revision and commit == revision.commit:
                    return "unchanged"
                # 等过资源锁或共用表更新失败时也要核对，提交接口可能还停在旧版本。
                if one_word((await _fetch(client, f"{RAW}/{commit}/version")).content) != version:
                    return "unchanged"
                gacha = None
            base = f"{RAW}/{commit}/gamedata/excel"
            activity = (await _fetch(client, f"{base}/{TABLES[0]}")).json()
            if gacha is None:
                gacha = (await _fetch(client, f"{base}/{TABLES[1]}")).json()
            activities, pools = build(activity, gacha, time.time())
        except BROKEN as e:
            logger.warning(f"Arknights calendar: game data not rebuilt, the old one is kept: {type(e).__name__}")
            return "unchanged"
        garrison = cached.get("garrison", {})
        issue = False
        if activity.get("autoChessData"):
            try:
                handbook = await _fetch(client, f"{base}/enemy_handbook_table.json")
                garrison = garrison_index(activity, handbook.json()).model_dump(mode="json")
            except (httpx.HTTPError, TimeoutError) as e:
                logger.warning(f"Arknights calendar: handbook request failed: {type(e).__name__}")
                version = ""  # 请求失败才重试；已发布的坏表反复下载也不会变好
            except BROKEN as e:
                logger.warning(f"Arknights calendar: garrison tables unreadable: {type(e).__name__}")
                issue = True
        else:
            issue = True
    # 一条都没有，多半是表换了字段名。真没有的话留着旧的也不碍事：过了结束时间就不会显示
    if not activities or not pools:
        logger.warning(f"Arknights calendar: the new tables hold {len(activities)} activities and "
                       f"{len(pools)} pools, the old list is kept for the empty one")
        version = ""  # 沿用旧列表时还没收齐，下一轮继续检查。
    activities = activities or cached.get("game_activities") or []
    pools = pools or cached.get("pools") or []
    cache_file.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    write_json(cache_file, {"schema": SCHEMA, "version": version, "game_activities": activities, "pools": pools,
                            "garrison": garrison, "garrison_issue": issue}, ensure_ascii=False)
    return f"game data {version}: {len(activities)} activities, {len(pools)} pools"
