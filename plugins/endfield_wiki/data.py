"""同步 AKEData（https://www.akedata.wiki/），并为终末地图鉴查询生成精简索引。

该站在 data.akedata.wiki 上发布解包的游戏数据表。这里用条件请求轮询它的小清单文件，
版本变化时只下载需要的表，再精简成一份查询用的 index.json。

关卡敌人还需要数据表旁边的场景文件：刷怪配置（spawner）说明一关会刷出哪些敌人变体、
它们出生时带哪些 buff；buff 文件则说明这些 buff 对敌人属性的影响。

技能数值、后勤技能和敌人加成怎么算、怎么写，照 AKEData 网站的代码改写成 Python
（https://github.com/NagiYume/AKEDatabase，AGPL-3.0，见 THIRD_PARTY_NOTICES）。
"""

from __future__ import annotations

import ast
import asyncio
import hashlib
import json
import math
import operator
import re
import shutil
import time
from collections import Counter
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal
from functools import cache
from html import escape
from pathlib import Path
from typing import Any, NamedTuple
from urllib.parse import quote

import httpx
from loguru import logger
from pydantic import BaseModel, Field

from plugins.shared import write_json

from . import facts, upcoming
from .costs import build_costs

DATA_BASE = "https://data.akedata.wiki"
MANIFEST_URL = f"{DATA_BASE}/manifest.json"
MAPS_URL = "https://www.akedata.wiki/public/CH/maps.json"
ASSET_INDEX_URL = f"{DATA_BASE}/asset-sync-index.json"  # 列出 public/Json 下的所有文件
JSON_BASE = f"{DATA_BASE}/public/Json"
STAGE_FETCHES = 4  # 小关卡文件的并发下载数
SAFE_PATH = re.compile(r"^(?:SpawnerConfig/\w[\w.-]*|BuffData)/\w[\w.-]*\.json$")
IMAGE_BASE = f"{DATA_BASE}/public/images/assets/beyond/dynamicassets/gameplay/ui/sprites"
USER_AGENT = "QQBot-EndfieldWiki/1.0 (non-commercial group bot; data from AKEData)"
ESSENCE_TABLES = ("GemTable", "GemTagKeyToWeaponTable", "WorldEnergyPointGroupTable", "WorldEnergyPointTable")
COST_TABLES = ("CharBreakTable", "CharLevelUpTable", "ExpItemDataMap", "GameMechanicTable", "GemConst", "GemEnhanceTable", "ShopGoodsTable",
               "WeaponBreakThroughTemplateTable", "WeaponExpItemTable", "UsableItemChestTable")
# 名字、颜色和上限（facts.py）：缺了哪张，那几样用 maps.json 和代码里的
LOOK_TABLES = ("CharTypeTable", "CharProfessionTable", "SpaceshipRoomTypeTable", "DomainDataTable", "CharacterConst", "GlobalConst")
QUOTA_TABLES = ("CharGachaConst",)  # 角色池抽到各星级送多少武库配额
ORDER_TABLES = ("HighDifficultyGameTable", "HighDifficultyBossGameTable")  # 影拓丰碑各关在游戏里的先后
KIND_TABLES = ("DisplayEnemyTypeTable",)  # 敌人的分类叫什么
# 缺了这些表只影响基质查询、养成统计里的折合理智、名字颜色和上限、武库配额、丰碑各关的先后、敌人的分类和招式、下个版本的干员和武器、
# 活动的标签、理智恢复速度、文字的颜色和后勤技能，别的照样能收录，由建索引时统一告警
OPTIONAL_TABLES = (*ESSENCE_TABLES, *COST_TABLES, *LOOK_TABLES, *QUOTA_TABLES, *ORDER_TABLES, *KIND_TABLES,
                   *upcoming.TABLES, "ActivityTagTable", "DungeonConst", "RichTextStyleTable", "HyperlinkTextTable", "SpaceshipCharSkillTable",
                   "SpaceshipSkillTable", "EnemyAbilityDescTable", "SeasonTowerDungeonTable")
TABLES = (
    "I18nTextTable_CN",
    "CharacterTable",
    "CharGrowthTable",
    "CharacterPotentialTable",
    "PotentialTalentEffectTable",
    "SkillPatchTable",
    "CharWpnRecommendTable",
    "WeaponBasicTable",
    "WeaponUpgradeTemplateTable",
    *OPTIONAL_TABLES,
    "ItemTable",
    "AttributeShowConfigTable",
    "CompositeAttributeShowConfigTable",
    "EquipTable",
    "EquipSuitTable",
    "DungeonTable",
    "DungeonSeriesTable",
    "SeasonTowerTable",
    "SeasonTowerGameGroupTable",
    "TimeRangeTable",
    "EnemyTemplateDisplayInfoTable",
    "EnemyTable",
    "EnemyAttributeTemplateTable",
    "ActivityTable",
    "GachaCharPoolTable",
    "GachaWeaponPoolTable",
    "GachaCharPoolTypeTable",
    "GachaWeaponPoolTypeTable",
    "TextTable",
    "GachaCharPoolContentTable",
    "GachaWeaponPoolContentTable",
    "RewardTable",
)
INDEX_SCHEMA = 41  # 索引结构变动时加一，同一游戏版本也要重建。
ENDMIN = "chr_9000_endmin"  # 管理员的公用条目，游戏现在的文字和数值在这里
ENDMIN_BY_GENDER = ("chr_0002_endminm", "chr_0003_endminf")
EXTRA_GOAL_FILES = ("GameplayConfig/SubGameInstanceDataTable.json", "GameplayConfig/ScriptTaskExtraInfoTable.json")
# 卡池表的 `type` -> 游戏卡池页的 pool_type：特许寻访、启程寻访、基础寻访、辉光庆典、重构寻访。
# 不在这里的种类照样收录，pool_type 就是编号，由 changes.problems 提醒。
CHAR_POOL_TYPES = {0: "special", 1: "newbie", 2: "normal", 3: "extra", 4: "rerun"}
WEAPON_POOL_TYPES = {0: "normal", 1: "rerun"}
RATE_WHOLE = 1_000_000  # 卡池种类表里的概率按百万分之几写
# 敌人抗性的属性 id（AttributeShowConfigTable），按游戏内显示顺序。
ENEMY_RESISTANCES = ((94, "物理"), (98, "灼热"), (97, "电磁"), (96, "寒冷"), (95, "自然"), (99, "超域"))
RESISTANCE_FORM = "{value:0}"  # 单个属性里只有抗性是这样写的；旧式的抗性系数写成 {100-100*value:0}
# 森空岛的通关记录里难度只有字段名，竞速榜按这些名字存（endfield_guide/echoes.py）；和关卡名里写的不一样时由 changes.problems 提醒
RECORDED = {"战争回响": ("普通", "困难", "残酷"), "影拓丰碑": ("普通", "苦难")}
SKILL_TYPES = {0: "普通攻击", 1: "战技", 3: "连携技", 2: "终结技"}  # 这几张表里的叫法都是 facts.WORDS 里的，图上写游戏现在的
SKILL_ORDER = (0, 1, 3, 2)
NEW_SKILL_TYPE = "技能"  # SKILL_TYPES 里没有的种类
STAGGER = "重击失衡值"
COST_LABELS = {1: "技力消耗", 2: "所需终结技能量"}  # costValue 的含义，按技能组类型区分
ABILITIES = ("39", "40", "41", "42")  # 力量、敏捷、智识、意志
BASE_ATTRS = ("1", "2", "3", *ABILITIES)  # 干员卡上列的：生命值、攻击力、防御力和能力
ATTACK = "2"
FINAL = 9  # 属性叫什么按修正类型分：这一种是算完以后的数，例如“攻击力”；加在基础上的那种叫“基础攻击力”
EQUIP_PARTS = {0: "护甲", 1: "护手", 2: "配件"}
FLAWLESS_GEM = "item_gem_rarity_5"  # 森空岛给的无瑕基质大多是这个编号


def http_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(
        headers={"User-Agent": USER_AGENT, "Accept-Encoding": "gzip"},
        timeout=httpx.Timeout(120.0, connect=20.0),
        follow_redirects=True,
    )


async def fetch_manifest(client: httpx.AsyncClient) -> dict:
    """该站当前的版本列表。

    总是完整读取并绕过所有缓存：它只有几 KB，而拿它的 `latest` 和索引里的版本比较，
    是唯一不会被过时的 ETag 或 CDN 副本骗过的检查。
    """
    response = await client.get(MANIFEST_URL, headers={"Cache-Control": "no-cache", "Pragma": "no-cache"})
    response.raise_for_status()
    return response.json()


class StageIndex(NamedTuple):
    """本次资产索引 GET 的标签和关卡可能用到的文件摘要。"""

    tag: str
    files: dict[str, str]


async def download_tables(
    client: httpx.AsyncClient, table_path: str, target: Path, listing: StageIndex | None = None,
) -> dict:
    """下载一个版本的数据表，和不跟着版本号、另外发布的文件；返回后一种现在的样子，之后交给 changed 看换过没有。"""
    target.mkdir(parents=True, exist_ok=True)
    for name in TABLES:
        response = await client.get(f"{DATA_BASE}/{table_path}/{name}.json")
        if response.status_code == 404 and name in OPTIONAL_TABLES:  # 真的没有这张表；由建索引时统一告警
            continue
        response.raise_for_status()  # 只是一时没下到：这次不算，下一轮整个重来，不能当成没有这张表收录下去
        (target / f"{name}.json").write_bytes(response.content)
    response = await client.get(MAPS_URL, params={"t": int(time.time())})  # 不带 t 的回答写着能存七天，请求头里写 no-cache 不管用
    response.raise_for_status()
    (target / "maps.json").write_bytes(response.content)
    return {"maps": _etag(response), **await download_stage_data(client, target, listing)}


def _etag(response: httpx.Response) -> str:
    return response.headers.get("etag", "").removeprefix("W/")


async def _stage_index(client: httpx.AsyncClient, *, fresh: bool = False) -> StageIndex:
    response = await client.get(ASSET_INDEX_URL, params={"t": time.time_ns()} if fresh else None)
    response.raise_for_status()
    files = response.json()["datasets"]["json"]["files"]
    # 只有读完新刷怪配置才知道用哪些 buff，不能只留上次用过的文件。
    return StageIndex(_etag(response), {
        path: row.get("md5", "") if isinstance(row, dict) else "" for path, row in files.items()
        if path.startswith(("SpawnerConfig/", "BuffData/")) or path in EXTRA_GOAL_FILES
    })


def _mark(files: dict[str, str], wanted: list[str]) -> str:
    """资产索引里 wanted 这些文件现在是什么内容。以 / 结尾的是整个文件夹：里面多了、少了文件也算变了。"""
    names = set(wanted)
    used = sorted((path, digest) for path, digest in files.items()
                  if path in names or path[: path.rfind("/") + 1] in names)
    return hashlib.md5(json.dumps(used).encode()).hexdigest()


async def changed(
    client: httpx.AsyncClient, kept: dict, table_path: str = "", missing: tuple[str, ...] = (),
) -> tuple[bool, StageIndex | None]:
    """另外发布的文件在收录后换过没有，缺的可选表有没有补上。

    kept 是 download_tables 的返回值。资产索引整份有 19 MB，先只问 ETag；换的是用不到的文件时记下新的 ETag。
    """
    async def etag(url: str) -> str:
        response = await client.head(url, params={"t": int(time.time())})
        response.raise_for_status()
        return _etag(response)

    if (maps := await etag(MAPS_URL)) and maps != kept["maps"]:
        return True, None
    listing, tag = None, await etag(ASSET_INDEX_URL)
    if tag not in ("", kept["index"]):
        listing = await _stage_index(client)
        if listing.tag != tag:
            # 缓存里的旧清单可能缺整份刷怪配置，不能据此重建或推进检查时间。
            listing = await _stage_index(client, fresh=True)
            if listing.tag != tag:
                logger.warning("Endfield wiki: asset index tags still disagree after retry")
                return False, None
        if _mark(listing.files, kept["wanted"]) != kept["mark"]:
            return True, listing
        kept["index"] = listing.tag
    # 版本表不在资产索引里，单独补表不一定会换版本号。
    for name in missing if table_path else ():
        if (await client.head(f"{DATA_BASE}/{table_path}/{name}.json")).status_code == 200:
            return True, listing
    return False, None


TIERS = "ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩⅪⅫ"  # 分级丰碑的级别，写在关卡名末尾
TIER = re.compile(f"([{TIERS}])$")


def split_stage_name(name: str) -> tuple[str, str]:
    """游戏的关卡名 -> (关卡, 级别)。

    分级的丰碑写成「凶行揭明·三位一体Ⅷ」：关卡是带级别的那一段去掉级别，即「三位一体」。
    其他关卡名「·」后面是难度之类的后缀（森空岛的「关一·苦难」），关卡取第一段，级别为空。
    """
    parts = [part.strip() for part in name.split("·")]
    for i, part in enumerate(parts):
        if tier := TIER.search(part):
            return part[: tier.start()].strip() or (parts[i - 1] if i else ""), tier.group(1)
    return parts[0], ""


def difficulty_of(name: str) -> str:
    """关卡名里写着的难度：分级丰碑的级别，或者最后一个「·」后面的字（白刃穿水·残酷）；什么都没写的是普通。"""
    return split_stage_name(name)[1] or (name.rpartition("·")[2].strip() if "·" in name else "普通")


def build_monument(series: dict, dungeons: dict, text, stage, order: dict[str, int]) -> list[dict]:
    """影拓丰碑：按 sortId 排列的丰碑，各自的关卡和难度。

    同一关的几个难度是几个关卡 id，关卡名一样、后面的难度不同；order 是各个关卡 id 在丰碑里排第几（难度从低到高），
    还没有的照 includeDungeonIds 的先后。分级的丰碑一个丰碑的几关登记成几个同名系列，这里合回一个丰碑。
    """
    monument: list[dict] = []
    for series_id, row in sorted(series.items(), key=lambda kv: kv[1].get("sortId", 0)):
        if row.get("gameCategory") != "dungeon_highdifficulty":
            continue
        name = text(row.get("name"))
        named: dict[str, dict] = {}  # 关卡名 -> 它的关卡组
        for stage_id in sorted(row.get("includeDungeonIds", []), key=lambda i: order.get(i, math.inf)):
            full = text(dungeons.get(stage_id, {}).get("dungeonName"))
            stage_name, tier = split_stage_name(full)
            group = named.setdefault(stage_name or stage_id, {"id": stage_id, "name": stage_name, "mode": "影拓丰碑", "series": name, "stages": []})
            if tier:
                group["tiered"] = True
            group["stages"].append(stage(stage_id, difficulty_of(full)))
        groups = list(named.values())
        same = next((entry for entry in monument if entry["name"] == name), None)
        if same:
            _merge_groups(same["groups"], groups)
        else:
            monument.append({"id": series_id, "name": name, "groups": groups})
    for group in (g for entry in monument for g in entry["groups"] if g.get("tiered")):
        group["stages"].sort(key=lambda s: TIERS.index(s["difficulty"]))
    return monument


def _merge_groups(into: list[dict], groups: list[dict]) -> None:
    """同名系列的关卡并进来：同名的分级关卡接上它的级别，其他同名关卡（例如复刻）只留第一个。"""
    for group in groups:
        same = next((g for g in into if g["name"] == group["name"]), None)
        if same is None:
            into.append(group)
        elif same.get("tiered") and group.get("tiered"):
            same["stages"] += group["stages"]


def endgame_stage_ids(series: dict, tower_groups: dict) -> list[str]:
    stage_ids = [star["gameId"] for group in tower_groups.values() for star in group.get("stars", {}).values() if star.get("gameId")]
    for row in series.values():
        if row.get("gameCategory") == "dungeon_highdifficulty":
            stage_ids += row.get("includeDungeonIds", [])
    return stage_ids


async def download_stage_data(client: httpx.AsyncClient, target: Path, listing: StageIndex | None = None) -> dict:
    """高难场景的刷怪配置，以及其中敌人出生时带的所有 buff。返回要用哪些文件（没有的也在里面）和它们现在的内容。"""

    def table(name: str) -> dict:
        return json.loads((target / f"{name}.json").read_text("utf-8"))

    dungeons, enemies = table("DungeonTable"), table("EnemyTable")
    stage_ids = [s for s in endgame_stage_ids(table("DungeonSeriesTable"), table("SeasonTowerGameGroupTable")) if s in dungeons]
    scenes = {dungeons[s].get("sceneId") for s in stage_ids}
    if listing is None:
        listing = await _stage_index(client)
    files = listing.files
    limit = asyncio.Semaphore(STAGE_FETCHES)

    async def fetch(path: str) -> dict:
        # 无关条目的元数据损坏不影响收录，实际用到的文件必须有摘要。
        digest = files[path]
        if not isinstance(digest, str) or not digest:
            raise ValueError("invalid stage file digest")
        async with limit:
            # 不带 v 的回答对方存一小时：刚换过的文件会拿到旧的那份，之后却当成已经换好了
            response = await client.get(f"{JSON_BASE}/{quote(path)}", params={"v": digest})
            response.raise_for_status()
        out = target / path
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(response.content)
        return response.json()

    paths = [p for p in files if SAFE_PATH.match(p) and p.startswith("SpawnerConfig/") and p.split("/")[1] in scenes]
    configs = await asyncio.gather(*(fetch(p) for p in paths))
    enemy_ids = {e for s in stage_ids for e in dungeons[s].get("enemyIds", [])}
    buff_ids = set()
    for config in configs:
        for entry in config.get("enemyLibrary") or []:
            enemy_ids.add(entry.get("enemyId"))
            buff_ids.update(b.get("buffId") for b in entry.get("bornBuffList") or [])
    for enemy_id in enemy_ids:
        buff_ids.update(enemies.get(enemy_id, {}).get("bornBuffs") or [])
    buffs = [f"BuffData/{b}.json" for b in sorted(filter(None, buff_ids))]
    await asyncio.gather(*(fetch(p) for p in buffs if p in files and SAFE_PATH.match(p)))
    await asyncio.gather(*(fetch(p) for p in EXTRA_GOAL_FILES if p in files))
    wanted = [*(f"SpawnerConfig/{scene}/" for scene in sorted(filter(None, scenes))), *buffs, *EXTRA_GOAL_FILES]
    return {"index": listing.tag, "wanted": wanted, "mark": _mark(files, wanted)}


# ── 描述文字格式化 ─────────────────────────────────────────────────────

_BIN_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv}


def _safe_eval(expr: str, values: dict[str, float]) -> float:
    """只对数字和已知变量名做 +-*/ 四则运算求值。"""

    def walk(node: ast.AST) -> float:
        if isinstance(node, ast.Expression):
            return walk(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return float(node.value)
        if isinstance(node, ast.Name):
            return values[node.id.lower()]
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
            return -walk(node.operand)
        if isinstance(node, ast.BinOp) and type(node.op) in _BIN_OPS:
            return _BIN_OPS[type(node.op)](walk(node.left), walk(node.right))
        raise ValueError("unsupported expression")

    return walk(ast.parse(expr, mode="eval"))


def _format_number(value: float, fmt: str) -> str:
    if "%" in fmt:
        decimals = len(fmt.split(".")[1].rstrip("%")) if "." in fmt else 0
        return f"{value * 100:.{decimals}f}%"
    if "." in fmt:
        return f"{value:.{len(fmt.split('.')[1])}f}"
    if "0" in fmt:
        return str(round(value))
    return f"{value:g}"


def fill_placeholders(text: str, values: dict[str, float]) -> str:
    def replace(match: re.Match) -> str:
        expr, _, fmt = match.group(1).partition(":")
        try:
            return _format_number(_safe_eval(expr.replace(" ", ""), values), fmt.strip())
        except (KeyError, ValueError, SyntaxError, ZeroDivisionError):
            return "?"

    return re.sub(r"\{([^{}]+)\}", replace, text)


def strip_live_values(text: str) -> str:
    """去掉显示玩家自己小队数值的括号部分，例如 智识值({floor:deck_wisd:0})。"""
    return re.sub(r"[（(][^（）()]*\{floor:[^{}]+\}[^（）()]*[）)]", "", text)


# 游戏的战斗文本样式（RichTextStyleTable，ba.*）：每个标签一种颜色、分三个变体，状态类术语
# 还带图标（TermIcon/…）。由 build_index 填充；卡片按游戏里的样子绘制。
RICH_STYLES: dict[str, dict[str, str]] = {}


def parse_rich_styles(table: dict) -> dict[str, dict[str, str]]:
    out = {}
    for tag, row in table.items():
        if not tag.startswith("ba."):
            continue
        pre = row.get("preDef") or [""]
        definition = pre[0]  # 第一种是配深色页面的（寒冷用 #30d6e0 而不是 #009cad）
        color = re.search(r"<color=(#[0-9a-fA-F]{6})>", definition)
        icon = re.search(r'<image="TermIcon/([^"]+)"', definition)
        out[tag] = {"color": color.group(1).lower() if color else "", "icon": icon.group(1) if icon else ""}
    return out


def rich_class(name: str) -> str:
    """样式名要写进 class 属性和样式表：只留字母、数字、_ 和 -，别的字符能把它们截断。"""
    return "s-" + re.sub(r"[^\w-]", "-", name)


# <#term> 链接（法术附着、自然脆弱…）的样式来自 HyperlinkTextTable：用它自己的图标（iconPath）和
# 一个 RichTextStyleTable 条目的颜色（richTextId）；没有 richTextId 的术语在游戏里就是普通文字（消耗）。
TERM_STYLES: dict[str, dict[str, str]] = {}


def parse_term_styles(table: dict, styles: dict[str, dict[str, str]]) -> dict[str, dict[str, str]]:
    out = {}
    for term, row in table.items():
        icon = row.get("iconPath") or ""
        out[term] = {"color": styles.get(row.get("richTextId") or "", {}).get("color", ""),
                     "icon": icon.split("/", 1)[1] if icon.startswith("TermIcon/") else ""}
    return out


def term_class(name: str) -> str:
    return "h-" + re.sub(r"[^\w-]", "-", name)


def rich_to_html(text: str) -> str:
    """把游戏富文本（<@style>..</>、<#term>..</>、\\n）转成安全的 HTML。游戏表里的战斗样式
    用它的颜色绘制，前面加上术语图标；没有样式的术语用技能名的蓝色。"""
    out, stack, pos = [], [], 0
    for match in re.finditer(r"<([@#])([^<>]*)>|</>|<image[^>]*>", text):
        out.append(escape(text[pos : match.start()]))
        pos = match.end()
        token = match.group(0)
        if token == "</>":
            if stack:
                out.append("</span>")
                stack.pop()
        elif token.startswith("<image"):
            continue
        else:
            kind, name = match.group(1), match.group(2)
            style = RICH_STYLES.get(name)
            term = TERM_STYLES.get(name) if kind == "#" else None
            icon = ""
            if term is not None:
                cls = f"rt {term_class(name)}" if term["color"] or term["icon"] else "plain"
                icon = f'<i class="ti ti-{escape(term["icon"])}"></i>' if term["icon"] else ""
            elif "info" in name:
                cls = "info"
            elif "vup" in name or "num" in name:
                cls = "up"
            elif "vdown" in name:
                cls = "down"
            elif style and (style["color"] or style["icon"]):
                cls = f"rt {rich_class(name)}"
                icon = f'<i class="ti ti-{style["icon"]}"></i>' if style["icon"] else ""
            elif kind == "#":
                cls = "rt s-term"
            else:
                cls = "key"
            out.append(f'<span class="{cls}">{icon}')
            stack.append(cls)
    out.append(escape(text[pos:]))
    out.extend("</span>" for _ in stack)
    return "".join(out).replace("\\n", "<br>").replace("\n", "<br>")


# ── 生成索引 ───────────────────────────────────────────────────────────


def _ap_seconds(constants: dict) -> float:
    duration, points = constants.get("staminaRecoverDuration"), constants.get("staminaRecoverValue")
    if isinstance(duration, (float, int)) and isinstance(points, (float, int)) and duration > 0 and points > 0:
        return duration / points
    return 0


def build_index(table_dir: Path, version: dict, out_file: Path) -> dict[str, int]:
    def load(name: str) -> Any:
        return json.loads((table_dir / f"{name}.json").read_text("utf-8"))

    @cache
    def look(name: str) -> dict:
        return load(name) if (table_dir / f"{name}.json").exists() else {}

    i18n = load("I18nTextTable_CN")
    RICH_STYLES.clear()
    RICH_STYLES.update(parse_rich_styles(look("RichTextStyleTable")))
    TERM_STYLES.clear()
    TERM_STYLES.update(parse_term_styles(look("HyperlinkTextTable"), RICH_STYLES))

    def text(obj: Any) -> str:
        if isinstance(obj, dict):
            return i18n.get(str(obj.get("id")), "") or obj.get("text", "") or ""
        return obj if isinstance(obj, str) else ""

    game = {"limits": facts.build_limits(look), "words": facts.build_words(look, text)}
    most, words = facts.limits(game), facts.words(game)
    maps = facts.with_game_names(load("maps"), look, text) | {"words": words}
    chars, growth = look("CharacterTable"), look("CharGrowthTable")
    ship_chars, ship_skills = look("SpaceshipCharSkillTable"), look("SpaceshipSkillTable")

    def logistics(cid: str) -> list[dict]:
        """后勤技能，与 AKEData 角色页一致：每个槽位一项，含各等级（α/β/γ）及解锁提示。"""
        slots: dict[str, dict] = {}
        for entry in (ship_chars.get(cid) or {}).get("skillList") or []:
            skill = ship_skills.get(entry.get("skillId"))
            if not skill:
                continue
            name = text(skill.get("talentName"))
            slot = slots.setdefault(name, {"name": name, "room": maps["room_type_map"].get(str(skill.get("roomType")), ""), "icon": skill.get("icon", ""), "levels": []})
            slot["levels"].append({"postfix": skill.get("skillNamePostfix", ""), "desc": rich_to_html(text(skill.get("desc"))), "unlock": text(entry.get("unlockHint"))})
        return list(slots.values())

    potentials, effects = load("CharacterPotentialTable"), load("PotentialTalentEffectTable")
    skills, recommend = load("SkillPatchTable"), load("CharWpnRecommendTable")
    weapons_basic, upgrades, items = load("WeaponBasicTable"), load("WeaponUpgradeTemplateTable"), look("ItemTable")
    attr_keys = maps["ATTR_MAP_EN"]
    param_keys = maps["param_type_map"]

    def attr_name(attr: str) -> str:
        return maps["shown"].get((attr, FINAL), ("", ""))[0] or maps["ATTR_MAP"].get(attr, "")

    def effect_values(effect: dict) -> dict[str, float]:
        values: dict[str, float] = {}
        for data in effect.get("dataList", []):
            for holder in ("attachBuff", "attachSkill"):
                for entry in data.get(holder, {}).get("blackboard", []):
                    values[entry["key"].lower()] = entry["value"]
            bb = data.get("skillBbModifier", {})
            if bb.get("bbKey"):
                values[bb["bbKey"].lower()] = bb.get("floatValue", 0.0)
            attr = data.get("attrModifier", {})
            if attr.get("attrType"):
                key = attr_keys.get(str(attr["attrType"]), "")
                if key:
                    values[key.lower()] = attr.get("attrValue", 0.0)
            param = data.get("skillParamModifier", {})
            if param.get("paramType"):
                values[param_keys.get(str(param["paramType"]), "").lower()] = param.get("paramValue", 0.0)
        return values

    def max_level_values(skill_ids: list[str]) -> dict[str, float]:
        values: dict[str, float] = {}
        for skill_id in skill_ids:
            bundle = skills.get(skill_id, {}).get("SkillPatchDataBundle", [])
            if bundle:
                top = bundle[-1]
                for entry in top.get("blackboard", []):
                    values[entry["key"].lower()] = entry["value"]  # 同组中靠后的技能优先，与 AKEData 网站一致
                values.setdefault("cooldown", top.get("coolDown", 0.0))
                values.setdefault("costvalue", top.get("costValue", 0.0))
        return values

    colours = {row.get("damageType"): f'#{row["color"]}' for row in look("CharTypeTable").values() if row.get("color")}

    def icon_colour(group: dict) -> str:
        """游戏给这个技能的图标上什么颜色：技能记着伤害属性的编号，颜色在游戏的属性表里，出了新属性也查得到。
        组里有几个技能时按第一个，和 AKEData 网站一致。"""
        first = skills.get(next(iter(group.get("skillIdList", [])), ""), {}).get("SkillPatchDataBundle", [])
        return colours.get(first[0].get("iconBgType") or 0, "") if first else ""

    def level_number(value: float) -> str:
        return f"{value:g}"

    def level_table(group: dict, form_names: dict[str, str], talent_effects: list[dict]) -> list[dict]:
        """技能组各等级数值表的行，生成方式与 AKEData 角色页相同。

        消耗和冷却取自组内第一个技能；其余行是组内每个技能在游戏里显示的命名数值
        （subDescDataList），按原顺序排列。只在干员某一种形态下生效的数值
        会带上该形态的名字。
        """
        skill_ids = group.get("skillIdList", [])
        bundles = [bundle for skill_id in skill_ids if (bundle := skills.get(skill_id, {}).get("SkillPatchDataBundle", []))]
        if not bundles:
            return []
        shown = slice(most.mastery_from - 2, most.skill)  # facts.skill_columns 的那几级
        rows: list[dict] = []
        cost = [patch.get("costValue") or 0 for patch in bundles[0]]
        cooldown = [patch.get("coolDown") or 0 for patch in bundles[0]]
        kind = group.get("skillGroupType")
        if any(cost):
            rows.append({"label": words.get(COST_LABELS.get(kind), "消耗"), "values": [level_number(v) for v in cost[shown]]})
        cooldown_label = f'{words["冷却时间"]}（秒）'
        if any(cooldown):
            if kind == 3 and len(form_names) > 1:
                # 天赋可能只在一种形态下缩短连携技的冷却。
                for form_id, form_name in form_names.items():
                    sums, seen = {2: 0.0, 4: 0.0}, set()
                    for effect in talent_effects:
                        for item in effect.get("dataList", []):
                            param = item.get("skillParamModifier") or {}
                            if param.get("paramType") not in (2, 4) or param.get("modifyType") != 1:
                                continue
                            if param.get("skillId") not in skill_ids or form_id not in (item.get("activeCondition") or []):
                                continue
                            sums[param["paramType"]] += param.get("paramValue") or 0.0
                            seen.add(param["paramType"])
                    shift = sums[4] if 4 in seen else sums[2] if 2 in seen else 0.0
                    rows.append({"label": f"{form_name} · {cooldown_label}", "values": [level_number(v + shift) for v in cooldown[shown]]})
            else:
                rows.append({"label": cooldown_label, "values": [level_number(v) for v in cooldown[shown]]})
        stagger = re.search(r"\{\s*(\w+)[^{}]*\}(?:</>)?点失衡", text(group.get("desc"))) if kind == 0 else None
        if stagger:
            # 重击的失衡值只写在描述里（"重击会造成{poise:0}点失衡"）；它每级的数值
            # 就是填进描述的那个值（组内最后一个设置它的技能）。
            key = stagger.group(1).lower()
            poise = [next((e["value"] for b in reversed(bundles) for e in b[level].get("blackboard", []) if e["key"].lower() == key), None)
                     for level in range(len(bundles[0]))]
            if all(v is not None for v in poise):
                rows.append({"label": STAGGER, "values": [level_number(v) for v in poise[shown]]})
        for bundle in bundles:
            named: dict[tuple, dict] = {}
            for level, patch in enumerate(bundle):
                occurrence: dict[tuple, int] = {}
                for sub in patch.get("subDescDataList", []):
                    name = text(sub.get("name"))
                    if not name:
                        continue
                    form_id = sub.get("conditionId") or ""
                    nth = occurrence.get((form_id, name), 0)
                    occurrence[(form_id, name)] = nth + 1
                    row = named.setdefault(
                        (form_id, name, nth),
                        {"label": f"{form_names[form_id]} · {name}" if form_id in form_names else name, "values": [""] * len(bundle)},
                    )
                    row["values"][level] = str(sub.get("desc") or "")
            rows += [{"label": row["label"], "values": row["values"][shown]} for row in named.values()]
        return rows

    # 专武：每个 6★ 干员第一档推荐里的第一把（已对照社区攻略核实）。
    signature = {
        cid: rec["weaponIds1"][0]
        for cid, rec in recommend.items()
        if chars.get(cid, {}).get("rarity") == 6 and rec.get("weaponIds1")
    }

    operators: dict[str, dict] = {}
    for cid, char in chars.items():
        name = text(char.get("name"))
        if not name:
            continue
        grow = growth.get(cid, {})
        levels = [{str(a["attrType"]): a["attrValue"] for a in row["Attribute"]["attrs"]} for row in char.get("attributes", [])]
        top = next((a for a in levels if round(a.get("0", 0)) == most.level), max(levels, key=lambda a: a.get("0", 0)) if levels else {})
        stats = [(attr_name(key), round(top[key])) for key in BASE_ATTRS if round(top.get(key, 0))]  # 没有的不列：现在谁都没有基础防御力

        # 每个天赋的最高节点，用于取决于干员形态的效果
        top_talents: dict = {}
        for node in grow.get("talentNodeMap", {}).values():
            info = node.get("passiveSkillNodeInfo") or {}
            if node.get("nodeType") != 4 or not info.get("talentEffectId"):
                continue
            best = top_talents.get(info.get("index"))
            if best is None or (info.get("level", 0), info.get("breakStage", 0)) > (best.get("level", 0), best.get("breakStage", 0)):
                top_talents[info.get("index")] = info
        talent_effects = [effects[info["talentEffectId"]] for info in top_talents.values() if info["talentEffectId"] in effects]

        skill_rows = []
        groups = sorted(grow.get("skillGroupMap", {}).values(), key=lambda g: SKILL_ORDER.index(g.get("skillGroupType", 0)) if g.get("skillGroupType") in SKILL_ORDER else 9)
        for group in groups:
            values = max_level_values(group.get("skillIdList", []))
            # 技能在干员的两种形态下可能写法不同（诀：阵诀·智 / 阵诀·意）；
            # 这时通用描述可能为空，内容全写在各形态里。
            forms = [
                {
                    "name": text(group.get(f"conditionName{n}")),
                    "when": rich_to_html(strip_live_values(text(group.get(f"conditionDesc{n}"))).removeprefix("/*").removesuffix("*/").strip()),
                    # 简短的形态文字开头会再写一遍形态名（"阵诀·智：\n- ..."），这里已经作为标题了
                    "desc": rich_to_html(fill_placeholders(
                        re.sub(r"^<@[^<>]*>%s</>[：:]\n" % re.escape(text(group.get(f"conditionName{n}"))), "", text(group.get(f"conditionPostDesc{n}"))), values)),
                }
                for n in (1, 2)
                if group.get(f"conditionId{n}")
            ]
            skill_rows.append(
                {
                    "kind": group.get("skillGroupType"),
                    "type": words.get(SKILL_TYPES.get(group.get("skillGroupType")), NEW_SKILL_TYPE),
                    "max_level": max((len(skills.get(sid, {}).get("SkillPatchDataBundle", [])) for sid in group.get("skillIdList", [])), default=0),
                    "name": text(group.get("name")),
                    "desc": rich_to_html(fill_placeholders(text(group.get("desc")), values)),
                    "forms": [form for form in forms if form["desc"]],
                    "table": level_table(
                        group, {group[f"conditionId{n}"]: text(group.get(f"conditionName{n}")) for n in (1, 2) if group.get(f"conditionId{n}")}, talent_effects
                    ),
                    "icon": group.get("icon", ""),
                    "colour": icon_colour(group),
                }
            )

        talents: dict[str, dict] = {}
        for node in grow.get("talentNodeMap", {}).values():
            info = node.get("passiveSkillNodeInfo", {})
            effect = effects.get(info.get("talentEffectId", ""))
            if not effect:
                continue
            tname = text(info.get("name"))
            if tname not in talents or info.get("level", 0) >= talents[tname]["level"]:
                talents[tname] = {
                    "level": info.get("level", 0),
                    "index": info.get("index", 0),
                    "name": tname,
                    "desc": rich_to_html(fill_placeholders(text(effect.get("desc")), effect_values(effect))),
                }

        potential_rows = []
        for bundle in potentials.get(cid, {}).get("potentialUnlockBundle", []):
            effect = effects.get(bundle.get("potentialEffectId", ""), {})
            potential_rows.append(
                {
                    "level": bundle.get("level"),
                    "name": text(bundle.get("name")),
                    "desc": rich_to_html(fill_placeholders(text(effect.get("desc")), effect_values(effect))),
                }
            )

        own = [attr_name(str(char.get(key))) for key in ("mainAttrType", "subAttrType")]
        operators[cid] = {
            "id": cid,
            "name": name,
            "eng": char.get("engName", ""),
            "rarity": char.get("rarity", 0),
            "profession": maps["profession_id_map"].get(str(char.get("profession")), ""),
            "weapon_type": maps["weapon_id_map"].get(str(char.get("weaponType")), ""),
            "element": maps["char_type_map"].get(char.get("charTypeId", ""), ""),
            "main_attr": own[0],
            "sub_attr": own[1],
            "useful_attrs": useful_abilities(own, [attr_name(key) for key in ABILITIES], attr_name(ATTACK), [t["desc"] for t in talents.values()]),
            "stat_level": round(top.get("0", 0)),
            "stats": stats,
            "skills": skill_rows,
            "talents": sorted(talents.values(), key=lambda t: t["index"]),
            "potentials": potential_rows,
            "logistics": logistics(cid),
            "signature_weapon": signature.get(cid),
            "recommended": [w for w in recommend.get(cid, {}).get("weaponIds1", [])],
        }

    if current := operators.get(ENDMIN):  # 男、女两个条目里是旧文字，天赋的数值也是空的
        for cid in ENDMIN_BY_GENDER:
            if own := operators.get(cid):
                own["talents"] = current["talents"]
                for skill, shown in zip(own["skills"], current["skills"]):
                    skill["desc"] = shown["desc"]

    owner_of = {wid: cid for cid, wid in signature.items() if not cid.startswith("chr_9000")}
    weapons: dict[str, dict] = {}
    for wid, basic in weapons_basic.items():
        item = items.get(wid, {})
        name = text(item.get("name"))
        if not name:
            continue
        curve = upgrades.get(basic.get("levelTemplateId", ""), {}).get("list", [])
        max_atk = max((row.get("baseAtk", 0) for row in curve), default=0)
        skill_rows = []
        for skill_id in basic.get("weaponSkillList", []):
            bundle = skills.get(skill_id, {}).get("SkillPatchDataBundle", [])
            if not bundle:
                continue
            levels = []
            for rank in bundle:
                values = {e["key"].lower(): e["value"] for e in rank.get("blackboard", [])}
                levels.append(rich_to_html(fill_placeholders(text(rank.get("description")), values)))
            own = skill_id == basic.get("weaponPotentialSkill")  # 这把武器自己的被动，不是基质也有的词条
            skill_rows.append({"name": text(bundle[0].get("skillName")), "own": own, "levels": levels})
        owner = owner_of.get(wid)
        weapons[wid] = {
            "id": wid,
            "name": name,
            "eng": text(basic.get("engName")),
            "rarity": basic.get("rarity", 0),
            "type": maps["weapon_id_map"].get(str(basic.get("weaponType")), ""),
            "max_atk": max_atk,
            "max_lv": basic.get("maxLv", 0),
            "icon": item.get("iconId") or wid,
            "deco": text(item.get("decoDesc")),
            "owner": operators[owner]["name"] if owner in operators else "",
            "skills": skill_rows,
        }

    essence = build_essence(load, text, weapons=weapons)
    soon = _upcoming(look, text, maps, operators, weapons, essence.get("terms", {}))
    for ready, part in ((operators, "operators"), (weapons, "weapons")):
        for one in soon.get(part, {}).keys() & ready.keys():
            del ready[one]
    index = {
        "schema": INDEX_SCHEMA,
        "ap_seconds": _ap_seconds(look("DungeonConst")),
        "rich_styles": dict(RICH_STYLES),
        "rich_terms": dict(TERM_STYLES),
        **game,
        "missing_tables": [name for name in TABLES if not (table_dir / f"{name}.json").exists()],
        "elements": {
            text(row.get("name")): {"color": f'#{row["color"]}'.lower() if row.get("color") else "", "icon": row.get("icon", "")}
            for row in look("CharTypeTable").values()},
        "professions": {text(row.get("name")): row.get("iconId", "") for row in look("CharProfessionTable").values()},
        "domains": maps["DOMAIN_MAP"],
        "flawless_gems": flawless_gems(look),
        "new_gems": new_gems(look),
        "unread_attributes": unread_attributes(table_dir, maps),
        "equip_sets": build_equip_sets(load, text, maps),
        "equip_items": build_equip_items(load, text, maps),
        "endgame": build_endgame(look, text, maps, table_dir),
        "leaders": build_leaders(look, text, most.level),
        "enemy_kinds": enemy_kinds(look, text),
        "calendar": build_calendar(load, text),
        "gacha_pools": build_gacha_pools(look, text),
        "essence": essence,
        "upcoming": soon,
        "training_costs": training_costs(load, text),
        "version": version.get("id", ""),
        "operators": operators,
        "weapons": weapons,
    }
    write_json(out_file, index)
    stages = [s for g in index["endgame"]["tower"].values() for s in g["stages"]]
    stages += [s for m in index["endgame"]["monument"] for g in m["groups"] for s in g["stages"]]
    foes = [foe for s in stages for foe in s["enemies"]]
    # "foes_plain" 应该接近零：突然变大说明刷怪文件和关卡对不上了。
    return {"operators": len(operators), "weapons": len(weapons), "foes": len(foes), "foes_plain": sum(1 for f in foes if f.get("plain"))}


def _upcoming(*tables: Any) -> dict[str, Any]:
    """下个版本的干员和武器；表读不懂时当作还没有放出来，别的照样收录。"""
    try:
        return upcoming.build(*tables)
    except Exception as e:
        logger.warning(f"Endfield wiki upcoming operators unavailable: {type(e).__name__}")
        return {}


TERMS = {"buff": "特殊增益", "goal": "增辉"}  # 文字表里找不到时，endgame_terms 用的说法


def extra_goals(load, text, table_dir: Path) -> dict[str, str]:
    """战争回响关卡 id -> 它的附加挑战目标（增辉条件），查找方式与游戏自己的关卡页相同。

    SubGameInstanceDataTable 给出关卡的脚本和额外任务，ScriptTaskExtraInfoTable 给出该任务的文本键，
    TextTable 给出文字。森空岛上同样含义的 `additionalChallengeTarget` 总是空的。
    """
    if not all((table_dir / path).is_file() for path in EXTRA_GOAL_FILES):
        return {}
    games = load("GameplayConfig/SubGameInstanceDataTable").get("dataTable") or {}
    tasks = load("GameplayConfig/ScriptTaskExtraInfoTable").get("dataTable") or {}
    labels = load("TextTable")
    goals = {}
    for stage_id, game in games.items():
        extra = game.get("extraTasks") or []
        if game.get("gameMechanicsType") != "DungeonSeasonTower" or not extra:
            continue
        script = str(game.get("bindScriptId"))
        info = next((scripts[script][extra[0].get("taskId")] for scripts in tasks.values() if extra[0].get("taskId") in scripts.get(script, {})), None)
        if info is None:
            continue
        aims = [aim.get("description") or {} for aim in (info.get("trackingInfoDict") or {}).values()]
        key = (info.get("singleDescription") or {}).get("key") or next((aim.get("key") for aim in aims if aim.get("key")), "")
        goal = re.sub(r"<[^<>]*>", "", text(labels.get(key))).strip()
        if goal:
            goals[stage_id] = goal
    return goals


def endgame_terms(load, text) -> dict[str, str]:
    """战争回响里几样东西的叫法：关卡给的加成，和达成附加挑战目标以后的评级（它没有单独的一条文字，只写在说明的标签里）。"""
    said = load("TextTable")

    def line(key: str) -> str:
        return text(said.get(key))

    rated = re.search(r"获得<@gd\.key>(.+?)</>", line("guide_text_season_tower_dungeon_4"))
    return {"buff": line("ui_seasontowerdungeonentrypanel_specialmechanic") or TERMS["buff"],
            "goal": rated[1].strip("「」") if rated else line("ui_seasontowerdungeonentrypanel_extratarget") or TERMS["goal"]}


def build_endgame(load, text, maps: dict, table_dir: Path) -> dict:
    """战争回响（赛季塔）和影拓丰碑（高难系列）的关卡索引。"""
    dungeons, series = load("DungeonTable"), load("DungeonSeriesTable")
    enemies = load("EnemyTemplateDisplayInfoTable")
    enemy_rows, enemy_attrs = load("EnemyTable"), load("EnemyAttributeTemplateTable")
    tower_groups, tower_seasons, tower_buffs = load("SeasonTowerGameGroupTable"), load("SeasonTowerTable"), load("SeasonTowerDungeonTable")
    time_ranges = load("TimeRangeTable")
    attr_ids = {name: int(key) for key, name in maps["ATTR_MAP_EN"].items()}
    attr_names = {int(key): _plain_name(maps, key) or name for key, name in maps["ATTR_MAP"].items() if str(key).isdigit()}
    formulas = {name: int(key) for key, name in maps["MODIFIER_TYPE_MAP"].items()}
    scene_use = Counter(
        (dungeons[s].get("sceneId"), level)
        for s in endgame_stage_ids(series, tower_groups)
        if s in dungeons
        for level in set(dungeons[s].get("enemyLevels", []))
    )
    spawner_cache: dict[str, list[dict]] = {}
    buff_cache: dict[str, dict] = {}
    missing_buffs: set[str] = set()
    goals = extra_goals(load, text, table_dir)

    def base_name(stage_id: str) -> str:
        return text(dungeons.get(stage_id, {}).get("dungeonName")).split("·")[0].strip()

    def spawners(scene: str) -> list[dict]:
        if scene not in spawner_cache:
            folder = table_dir / "SpawnerConfig" / scene
            spawner_cache[scene] = [json.loads(p.read_text("utf-8")) for p in sorted(folder.glob("*.json"))] if scene and folder.is_dir() else []
        return spawner_cache[scene]

    def effects(buff_id: str, blackboard: list | None = None) -> tuple[list[dict], dict[int, float]]:
        if buff_id not in buff_cache:
            file = table_dir / "BuffData" / f"{buff_id}.json"
            buff_cache[buff_id] = json.loads(file.read_text("utf-8")) if file.is_file() else {}
            if buff_id and not file.is_file():
                missing_buffs.add(buff_id)
        return buff_effects(buff_cache[buff_id], blackboard, attr_ids, formulas)

    def template_of(enemy_id: str) -> str:
        return enemy_rows.get(enemy_id, {}).get("templateId") or enemy_id

    def buff(buff_id: str) -> dict:
        effects(buff_id)
        return buff_cache[buff_id]

    def scenery(entry: dict) -> bool:
        """刷出来时没有血条：属于关卡机制，不是要击败的敌人。"""
        born = list(enemy_rows.get(entry["enemyId"], {}).get("bornBuffs") or []) + [b.get("buffId", "") for b in entry.get("bornBuffList") or []]
        return any(hides_health_bar(buff(buff_id)) for buff_id in born)

    def display(enemy_id: str) -> tuple[str, str]:
        probe = template_of(enemy_id)
        name = text(enemies.get(probe, {}).get("name"))
        if not name:  # 表里没有这一行：关卡专用变体会加后缀，例如 eny_0118_klhog_hdg026
            probe = enemy_id
            while probe and not (name := text(enemies.get(probe, {}).get("name"))):
                probe = probe.rpartition("_")[0] if probe.count("_") > 2 else ""
        return (name, probe) if name else (enemy_id, "")

    def spawned(row: dict, pairs: list[tuple[str, int]]) -> list[dict]:
        """本关的刷怪库条目：敌人变体、等级，以及出生时带的 buff。"""
        scene, levels = row.get("sceneId", ""), {level for _, level in pairs}
        templates = {template_of(enemy_id) for enemy_id, _ in pairs}
        shared = any(scene_use[(scene, level)] > 1 for level in levels)
        library = []
        for config in spawners(scene):
            used = {
                action.get("libraryKey")
                for wave in (config.get("waveMap") or {}).values()
                for group in (wave.get("groupMap") or {}).values()
                for action in (group.get("actionMap") or {}).values()
            } - {None, ""}
            entries = [e for e in config.get("enemyLibrary") or [] if e.get("enemyLevel") in levels and (not used or e.get("key") in used)]
            # 所有战争回响关卡共用一个场景；在那里只有当本关列出了它会刷的全部敌人时，
            # 才认为这个刷怪点属于本关。
            if shared and any(template_of(e["enemyId"]) not in templates for e in entries):
                continue
            library += entries
        return library

    def stage(stage_id: str, difficulty: str) -> dict:
        row = dungeons.get(stage_id, {})
        pairs = list(dict.fromkeys(zip(row.get("enemyIds", []), row.get("enemyLevels", []))))
        listed = {enemy_id for enemy_id, _ in pairs}
        # 场景物件在各难度下等级不变，所以在整个场景里查找。
        props = [e for config in spawners(row.get("sceneId", "")) for e in config.get("enemyLibrary") or [] if scenery(e)]
        library = [e for e in spawned(row, pairs) if not scenery(e)]
        rows: dict[tuple[str, int], tuple[str, list[dict]]] = {}  # (变体, 等级) -> (显示为哪个敌人, 它的刷怪条目)
        taken = []
        for enemy_id, level in pairs:
            same_level = [e for e in library if e["enemyLevel"] == level]
            # 关卡列出的要么是具体变体，要么只是这些变体所源自的普通敌人。
            found = [e for e in same_level if e["enemyId"] == enemy_id] or [
                e for e in same_level if e["enemyId"] not in listed and template_of(e["enemyId"]) == template_of(enemy_id)
            ]
            taken += found
            if not found and any(template_of(e["enemyId"]) == template_of(enemy_id) for e in props):
                continue  # 游戏里列出了，但它在关卡里只是场景物件
            for variant in list(dict.fromkeys(e["enemyId"] for e in found)) or [enemy_id]:
                rows[(variant, level)] = (enemy_id, [e for e in found if e["enemyId"] == variant])
        for entry in library:  # 会被刷出，但不在关卡的敌人列表里
            if not any(entry is e for e in taken):
                rows.setdefault((entry["enemyId"], entry["enemyLevel"]), (entry["enemyId"], []))[1].append(entry)
        foes = []
        for (variant, level), (shown, entries) in rows.items():
            born: list[dict] = []
            for entry in entries:  # 与 AKEData 网站一样每个变体一行：汇总它所有刷出点的 buff，每个 buff 只列一次
                born += [b for b in entry.get("bornBuffList") or [] if b.get("buffId") not in {x.get("buffId") for x in born}]
            name, icon = display(shown)
            enemy = enemy_rows.get(variant, {})
            own = [effects(b) for b in enemy.get("bornBuffs") or []]
            placed = [effects(b.get("buffId", ""), b.get("blackboard")) for b in born]
            foe = {"name": name, "icon": icon, "level": level, **enemy_stats(enemy, enemy_attrs, level, own + placed)}
            # 上面的数值里已经包含的加成：敌人变体自带的加成（"born"）
            # 和关卡刷怪点额外加的（"buff"）。
            born_notes = modifier_notes(list(enemy.get("attrModifiers") or []) + [m for mods, _ in own for m in mods], attr_names)
            buff_notes = modifier_notes([m for mods, _ in placed for m in mods], attr_names) + override_notes(placed, attr_names)
            if born_notes:
                foe["born"] = born_notes
            if buff_notes:
                foe["buff"] = buff_notes
            if not entries:  # 不是刷怪点放的（战斗中召唤的）：只算敌人自身数值
                foe["plain"] = True
            if foe not in foes:
                foes.append(foe)
        buff = text(tower_buffs.get(stage_id, {}).get("specialBuffDesc"))
        params = {p["key"].lower(): p["value"] for p in row.get("paramList") or [] if "key" in p}
        return {
            "id": stage_id,
            "difficulty": difficulty,
            "recommend_lv": row.get("recommendLv", 0),
            "feature": rich_to_html(fill_placeholders(text(row.get("featureDesc")), params)),
            "special_buff": rich_to_html(fill_placeholders(buff, params)) if buff else "",
            "extra_goal": goals.get(stage_id, ""),
            "enemies": foes,
        }

    tower = {}
    for group_id, group in tower_groups.items():
        stars = group.get("stars", {})
        first = stars.get("1", {}).get("gameId", group_id)
        played = [stars[k]["gameId"] for k in sorted(stars) if stars[k].get("gameId")]
        tower[group_id] = {
            "id": group_id,
            "name": base_name(first),
            "mode": "战争回响",
            "stages": [stage(stage_id, difficulty_of(text(dungeons.get(stage_id, {}).get("dungeonName")))) for stage_id in played],
        }

    seasons = []
    for season_id, season in sorted(tower_seasons.items(), key=lambda kv: int(kv[0])):
        weeks = []
        for week_id, week in sorted(season.get("weeks", {}).items(), key=lambda kv: int(kv[0])):
            ranges = time_ranges.get(f"time_activity_seasontower_season_{season_id}_week_{week_id}", {}).get("timeRangeList", [])
            weeks.append(
                {
                    "week": int(week_id),
                    "name": text(week.get("weekShowName")),
                    "groups": week.get("includeGameIdList", []),
                    "open": ranges[0]["openTime"] if ranges else "",
                    "close": ranges[0]["closeTime"] if ranges else "",
                }
            )
        seasons.append({"id": int(season_id), "name": text(season.get("name")), "weeks": weeks})

    placed = [game for name in ORDER_TABLES for row in load(name).values() for game in row.get("gameList") or []]
    order = {game["gameId"]: game["sortId"] for game in placed if game.get("gameId") and game.get("sortId") is not None}
    monument = build_monument(series, dungeons, text, stage, order)
    return {"tower": tower, "tower_seasons": seasons, "monument": monument, "missing_buffs": sorted(missing_buffs),
            "terms": endgame_terms(load, text)}


def _blackboard(rows: list | None) -> dict[str, float]:
    """Blackboard 行把数值存在几个带类型的键之一下。"""
    values = {}
    for row in rows or []:
        values[row.get("key")] = next((row[k] for k in ("valueFloat", "valueDouble", "valueInt", "valueLong", "value") if row.get(k) is not None), 0.0)
    return values


def buff_effects(buff: dict, blackboard: list | None, attr_ids: dict[str, int], formulas: dict[str, int]) -> tuple[list[dict], dict[int, float]]:
    """buff 持续期间对其持有者属性的作用：(修正项, 原始值覆盖)。

    修正项的格式同 EnemyTable.attrModifiers。覆盖项直接替换原始属性值，
    关卡就是这样把所有元素抗性拉平到同一个值的。`blackboard`
    是刷怪点传入、用来替代 buff 默认值的数值。
    """
    values = {**_blackboard(buff.get("blackboard")), **_blackboard(blackboard)}

    def number(param: dict) -> float:
        if param.get("useBlackboardKey") and param.get("blackboardKey"):
            return values.get(param["blackboardKey"], param.get("value", 0.0))
        return param.get("value", 0.0)

    modifiers = []
    for mod in (buff.get("attributeModifier") or {}).get("attributeModifiers") or []:
        attr, formula = attr_ids.get(mod.get("attributeType")), formulas.get(mod.get("formulaItem"))
        if attr is not None and formula is not None:
            modifiers.append({"attrType": attr, "modifierType": formula, "attrValue": number(mod.get("param") or {})})
    overrides = {}
    for event in buff.get("buffEventAction") or []:
        if event.get("buffEvent") != "DuringBuffEnable":
            continue
        for group in event.get("actions") or []:
            for action in group.get("actionData") or []:
                if "OverrideRawAttributeAction" not in action.get("$type", ""):
                    continue
                for item in action.get("attributeOverrides") or []:
                    attr = attr_ids.get(item.get("attributeType"))
                    if attr is not None:
                        overrides[attr] = number(item.get("overrideValue") or {})
    return modifiers, overrides


# modifierType -> 运算，先后和叠加方式都照 AKEData 网站（ake-stats.js），群友拿那边的数字核对：
# 同一步的百分比先加起来，再乘 (1 + 总和)；倍率一个个乘。
OVERRIDE = 9  # 直接换成这个数，最先算
MODIFIER_STEPS = ((5, "add"), (6, "percent"), (7, "add"), (8, "factor"), (0, "add"), (1, "percent"), (3, "add"), (4, "factor"))
MODIFIER_KINDS = {OVERRIDE: "set", **dict(MODIFIER_STEPS)}
LEGACY_RESISTANCES = {80, 81, 82, 83, 84, 85}  # *DmgResistScalar：该网站的加成说明里不列这些
BALANCED_RESISTANCES = (94, 95, 96, 97, 98)  # 关卡会拉平到同一值的五种属性（超域保持原样）
FIXED = "{} 固定为 {}"


def hides_health_bar(buff: dict) -> bool:
    """强制隐藏持有者血条的永久 buff。"""
    return buff.get("lifeType") == "Infinity" and any(
        "ForceHideHeadBarAction" in action.get("$type", "")
        for event in buff.get("buffEventAction") or []
        if event.get("buffEvent") == "DuringBuffEnable"
        for group in event.get("actions") or []
        for action in group.get("actionData") or []
    )


def modified(value: float, modifiers: list[dict], attr: int) -> float:
    """应用某一项属性的修正项（见 MODIFIER_STEPS）。"""
    amounts: dict[int, list[float]] = {}
    for mod in modifiers:
        if mod.get("attrType") == attr:
            amounts.setdefault(mod.get("modifierType"), []).append(mod.get("attrValue", 0.0))
    if OVERRIDE in amounts:
        value = amounts[OVERRIDE][-1]
    for kind, step in MODIFIER_STEPS:
        if step == "percent":
            value *= max(1 + sum(amounts.get(kind, ())), 0)
        elif step == "factor":
            value *= math.prod(amounts.get(kind, ()))
        else:
            value += sum(amounts.get(kind, ()))
    return value


def _plain_name(maps: dict, attr: str) -> str:
    """游戏里这个属性的叫法；没有的是空的。倒着写的不用：表里的承伤系数，游戏显示成「伤害减免」{1-value}，配上原来的数值意思就反了。"""
    name, form = maps["shown"].get((attr, FINAL), ("", ""))
    return name if re.match(r"\{value[:}]", form) else ""


def _number(value: float) -> str:
    return f"{value:.4f}".rstrip("0").rstrip(".")


def modifier_notes(modifiers: list[dict], attr_names: dict[int, str]) -> list[str]:
    """把属性修正写成 "生命值 +60%" / "失衡值上限 +40"，每种属性每种类型一条。

    分组与 AKEData 网站相同，属性照游戏的叫法：倍率相乘后也显示为百分比，其余的直接相加。
    """
    merged: dict[tuple[int, int], float] = {}
    for mod in modifiers:
        key, amount = (mod.get("attrType"), mod.get("modifierType")), mod.get("attrValue", 0.0)
        if key[0] in LEGACY_RESISTANCES or key[0] not in attr_names or key[1] not in MODIFIER_KINDS:
            continue
        step = MODIFIER_KINDS[key[1]]
        if key not in merged or step == "set":
            merged[key] = amount
        elif step == "factor":
            merged[key] *= amount
        else:
            merged[key] += amount
    notes = []
    for (attr, kind), amount in merged.items():
        step = MODIFIER_KINDS[kind]
        if step == "set":
            notes.append(FIXED.format(attr_names[attr], _number(amount)))
            continue
        amount = amount - 1 if step == "factor" else amount
        shown = f"{_number(amount * 100)}%" if step in ("percent", "factor") else _number(amount)
        notes.append(f"{attr_names[attr]} {'+' if amount > 0 else ''}{shown}")
    return notes


def override_notes(effects: list[tuple[list[dict], dict[int, float]]], attr_names: dict[int, str]) -> list[str]:
    """关卡直接设定的原始属性；被拉平的元素抗性合成一行。"""
    overrides = {attr: value for _, sets in effects for attr, value in sets.items()}
    levelled = {overrides.get(attr) for attr in BALANCED_RESISTANCES}
    notes = []
    if len(levelled) == 1 and None not in levelled:
        notes.append(f"属性抗性统一为 {_number(levelled.pop())}")
        overrides = {attr: value for attr, value in overrides.items() if attr not in BALANCED_RESISTANCES}
    return notes + [FIXED.format(attr_names[attr], _number(value)) for attr, value in overrides.items() if attr in attr_names]


def enemy_stats(row: dict, templates: dict, level: int, effects: list[tuple[list[dict], dict[int, float]]] | tuple = ()) -> dict:
    """敌人在关卡等级下的生命 / 攻击 / 防御 / 失衡值上限和非零抗性。

    计入敌人自身的 attrModifiers，以及它在关卡中出生时所带 buff 的 `effects`（见 buff_effects）。
    全关卡范围的 buff（special_buff 文字）不计入。
    """
    template = templates.get(row.get("attrTemplateId", ""), {})
    per_level = template.get("levelDependentAttributes") or []
    if not 0 < level <= len(per_level):
        return {}
    base = {a["attrType"]: a["attrValue"] for a in (template.get("levelIndependentAttributes") or {}).get("attrs", [])}
    base.update({a["attrType"]: a["attrValue"] for a in per_level[level - 1]["attrs"]})
    from_buffs = []
    for modifiers, overrides in effects:
        from_buffs += modifiers
        base.update(overrides)

    def value(attr: int) -> int:
        """变体自带的修正全部算完，再算 buff 的。"""
        own = modified(base.get(attr, 0.0), row.get("attrModifiers") or [], attr)
        return round(modified(own, from_buffs, attr))

    stats = {key: value(attr) for attr, key in ((1, "hp"), (2, "atk"), (3, "def"), (20, "poise"))}
    stats["res"] = [[label, amount] for attr, label in ENEMY_RESISTANCES if (amount := value(attr))]
    return stats


LEADER = "领袖敌人"
LISTED = {LEADER: "2", "头目敌人": "4"}  # /敌人 的名单收哪几种；读不到分类表时按后面的编号认
BOSS_CHALLENGE = "dungeon_bossrush"  # 危境遗影 / 延影 / 祸影 / 狂影：每档一个关卡，enemyLevels 给出该档的等级


def enemy_kinds(load, text) -> dict[str, str]:
    """敌人的分类：EnemyTemplateDisplayInfoTable.displayType 的编号 -> 游戏里的叫法。"""
    return {kind: text(row.get("name")) for kind, row in load("DisplayEnemyTypeTable").items()}


def build_leaders(load, text, top_level: int) -> list[dict]:
    """所有领袖敌人和头目敌人，含特性，以及它在首领挑战各档等级下的默认属性。

    默认指敌人自身属性模板在该等级下的数值，与 AKEData 敌人页显示的一致；
    关卡额外加的（刷怪点 buff）归 /敌人 关卡名 管。这些敌人出生时带的 buff
    没有属性修正（1.6.3 核对过）。没有自己挑战的敌人
    （是别的战斗的一个阶段或一部分）按玩家的等级上限显示。
    """
    displays, rows, templates = load("EnemyTemplateDisplayInfoTable"), load("EnemyTable"), load("EnemyAttributeTemplateTable")
    abilities, dungeons = load("EnemyAbilityDescTable"), load("DungeonTable")
    numbers = {name: kind for kind, name in enemy_kinds(load, text).items()}
    listed = {numbers.get(name, usual): name for name, usual in LISTED.items()}
    # 「危境再现·罗丹」：前面是这种挑战的名字
    challenges = {stage_id: text(row.get("name")).split("·")[0].strip() for row in load("DungeonSeriesTable").values()
                  if row.get("gameCategory") == BOSS_CHALLENGE for stage_id in row.get("includeDungeonIds") or []}
    template_of = {enemy_id: row.get("templateId") or enemy_id for enemy_id, row in rows.items()}
    tiers: dict[str, list[tuple[str, dict, int]]] = {}
    for dungeon_id, dungeon in sorted(dungeons.items()):
        if dungeon.get("dungeonCategory") != BOSS_CHALLENGE:
            continue
        for enemy_id, level in zip(dungeon.get("enemyIds") or [], dungeon.get("enemyLevels") or []):
            tiers.setdefault(template_of.get(enemy_id, enemy_id), []).append((dungeon_id, dungeon, int(level)))
    leaders = []
    for template, display in displays.items():
        if (kind := listed.get(str(display.get("displayType")))) is None:
            continue
        row = rows.get(template) or {"attrTemplateId": template}
        levels = [
            {"tier": text(d.get("dungeonLevelDesc")), "stage": text(d.get("dungeonName")), "level": level, **enemy_stats(row, templates, level)}
            for _, d, level in tiers.get(template, [])
        ] or [{"tier": "", "stage": "", "level": top_level, **enemy_stats(row, templates, top_level)}]
        leaders.append({
            "id": template,
            "name": text(display.get("name")),
            "kind": kind,
            "desc": text(display.get("description")),
            "traits": [t for a in display.get("abilityDescIds") or [] if (t := text((abilities.get(a) or {}).get("description")))],
            "challenge": bool(tiers.get(template)),
            "challenge_name": next((name for stage_id, *_ in tiers.get(template, []) if (name := challenges.get(stage_id))), ""),
            "levels": levels,
        })
    return leaders


def enemy_icon_url(enemy_id: str) -> str:
    return f"{IMAGE_BASE}/monstericonbig/{enemy_id}.png"


def opens_at(row: dict) -> datetime | None:
    """build_calendar 的一个活动或卡池什么时候开放；没写、写法不对时是 None。
    和新版本一起开的，表里写的都是换版那天 07:00（别的都不在这个钟点）：那时还在停服维护，正午才进得去。
    维护延长时，日历和开放通知再照公告改（plugins/game_calendar/services/merge.py）。"""
    try:
        start = datetime.strptime(row["open"], "%Y/%m/%d %H:%M:%S").replace(tzinfo=timezone(timedelta(hours=8)))
    except (KeyError, TypeError, ValueError):
        return None
    return start.replace(hour=12) if start.hour == 7 else start


def _activity_tag(ids: list[str], tags: dict, text: Callable[[Any], str]) -> str:
    """同一活动也会标注“含试用干员”等说明，优先选活动类型。"""
    fallback = ""
    for tag in ids:
        row = tags.get(tag) if isinstance(tag, str) and isinstance(tags, dict) else None
        if not isinstance(row, dict):
            continue
        label = re.sub(r"<@[^>]*>|</>", "", text(row.get("name")) or "").strip()
        short = label.removesuffix("活动").strip()
        if not short or short == "限时":
            continue
        if label.endswith("活动"):
            return short
        fallback = fallback or short
    return fallback


def build_calendar(load: Callable[[str], dict], text: Callable[[Any], str]) -> dict:
    """活动、卡池和通行证每周任务，以及它们的开始/结束时间（Asia/Shanghai）。"""
    ranges = load("TimeRangeTable")
    chars, items = load("CharacterTable"), load("ItemTable")  # 武器名在 ItemTable 里

    def window(*time_ids: str) -> tuple[str, str] | None:
        for time_id in time_ids:
            spans = (ranges.get(time_id) or {}).get("timeRangeList") or []
            if time_id and spans and spans[0].get("openTime"):
                return spans[0]["openTime"], spans[0].get("closeTime", "")
        return None

    def stamp(value: str) -> datetime | None:
        try:
            return datetime.strptime(value, "%Y/%m/%d %H:%M:%S")
        except (TypeError, ValueError):
            return None

    rows = load("ActivityTable")
    # 游戏内活动日历上的各个阶段：time_<活动 id>_stage_<n>calendar。活动表里那一行有时晚几天才来，
    # 所以有 time_<活动 id> 的也算认得；都对不上的是换了写法，由 changes.problems 提醒
    stages: dict[str, list[str]] = {}
    unread_stages = []
    for time_id in ranges:
        if time_id.endswith("calendar"):
            found = re.fullmatch(r"time_(.+)_stage_\d+calendar", time_id)
            if found and (found[1] in rows or f"time_{found[1]}" in ranges):
                stages.setdefault(found[1], []).append(time_id)
            else:
                unread_stages.append(time_id)

    def calendar_close(activity_id: str) -> str:
        """游戏内活动日历显示的结束时间：它的最后一个阶段。危机合约的作战随版本结束，之后只有它的商店（机密圣所）开到活动关闭。"""
        closes = [span[1] for time_id in stages.get(activity_id, []) if (span := window(time_id)) and stamp(span[1])]
        return max(closes, key=stamp, default="")

    try:
        tags = load("ActivityTagTable") or {}
    except (KeyError, OSError, ValueError):
        tags = {}
    activities = []
    for activity_id, row in rows.items():
        span, name = window(row.get("timeId", "")), text(row.get("name"))
        if span and name:
            # tab / colour：游戏在活动页签上显示的横幅（sprites/activity/<tab>.png）及其强调色
            entry = {"id": activity_id, "name": name, "open": span[0], "close": span[1], "tab": row.get("tabImg") or "", "color": row.get("tabImgColor") or ""}
            if tag := _activity_tag(row.get("tagIds") or [], tags, text):
                entry["tag"] = tag
            staged = calendar_close(activity_id)
            if staged and stamp(span[1]) and stamp(staged) < stamp(span[1]):
                entry.update(close=staged, shop_close=span[1])  # 日历结束之后剩下的只有兑换
            shown = window(row.get("recommendTime", ""))
            if not span[1] and shown and stamp(shown[0]):
                # 有新关卡的常驻活动（密境行者）：新关卡开放前列为即将开启，开放时通知，
                # 仍然没有结束时间，所以不会一直留在正在开放里
                entry.update(name=f"{name}·新关卡", open=shown[0])
            activities.append(entry)

    pools = []
    char_pools, recommended = load("GachaCharPoolTable"), load("CharWpnRecommendTable")
    reruns = {  # 专武 -> 复刻它主人的角色池
        recommended[char_id]["weaponIds1"][0]: pool_id
        for pool_id, row in char_pools.items() if CHAR_POOL_TYPES.get(row.get("type")) == "rerun"
        for char_id in row.get("upCharIds") or [] if (recommended.get(char_id) or {}).get("weaponIds1")
    }
    for kind, table, up_key, names in (("char", "GachaCharPoolTable", "upCharIds", chars), ("weapon", "GachaWeaponPoolTable", "upWeaponIds", items)):
        for pool_id, row in load(table).items():
            link = ""
            if kind == "weapon" and WEAPON_POOL_TYPES.get(row.get("type")) == "rerun":
                # 细枝申领（rerun_wpn_tangtang）没有自己的时间：它跟着复刻同一位干员的角色池（rerun_chr_tangtang，
                # GachaPoolNodeRerun_1_6_3 -> time_rerun_1_6_3）一起开放；官方卡池页也写了那个池
                link = next((reruns[weapon] for weapon in row.get(up_key) or [] if weapon in reruns), "")
            prefab = re.search(r"Node([A-Z][a-z]+)_(\d+_\d+_\d+)$", (char_pools[link] if link else row).get("uiPrefab") or "")
            drawn = f"time_{prefab[1].lower()}_{prefab[2]}" if prefab else ""
            span = window(
                f"time_{pool_id.replace('weponbox', 'weaponbox')}",
                # 复刻武器池的 clientTopTimeId 只是它在申领页置顶的时间（上一个武器池结束后），
                # 官方公告里它和角色复刻池同时开放
                drawn if link else "",
                row.get("clientTopTimeId", ""),
                drawn,
                f"time_weaponbox_{prefab[2]}" if prefab and link else "",
            )
            # 常驻卡池（常驻、新手、常驻武器池）没有结束时间。限定武器池（有置顶时间的）"于 3 次特许寻访后结束"，
            # 后面的卡池排定之前也只有开放时间，close 为空，照样收录
            if not span or not (span[1] or kind == "weapon" and row.get("clientTopTimeId")):
                continue
            up = [text(names.get(i, {}).get("name")) or i for i in row.get(up_key) or []]
            pools.append({"id": pool_id, "kind": kind, "name": text(row.get("name")), "up": up, "open": span[0], "close": span[1], "link": link})

    versions = [{"open": span[0], "close": span[1]} for time_id in ranges if time_id.startswith("time_version_") and (span := window(time_id))]
    return {
        "activities": activities, "pools": pools, "versions": versions, "unread_stages": unread_stages,
        "gifts": build_gacha_gifts(load, text),
    }


class _GemTerm(BaseModel):
    tag_id: str = Field(alias="tagId", min_length=1)
    name: dict | str = Field(alias="tagName")
    kind: int = Field(alias="termType", ge=0, le=2)
    sort: int = Field(alias="sortOrder")


class _GemWeapons(BaseModel):
    ids: list[str] = Field(alias="list")


class _PointGroup(BaseModel):
    primary: list[str] = Field(alias="primAttrTermIds")
    secondary: list[str] = Field(alias="secAttrTermIds")
    skills: list[str] = Field(alias="skillTermIds")
    icon: str = Field(pattern=r"^\w*$")
    ticket: str | None = Field(None, alias="gemCustomItemId")
    levels: dict[str, str] = Field(alias="worldLevel2GameMechanicsIdMap", min_length=1)


class _EnergyPoint(BaseModel):
    name: dict | str = Field(alias="gameName")
    stamina: int = Field(alias="costStamina", ge=0)


class _EssenceTables(BaseModel):
    gems: dict[str, _GemTerm] = Field(min_length=1)
    combinations: dict[str, _GemWeapons] = Field(min_length=1)
    groups: dict[str, _PointGroup] = Field(min_length=1)
    points: dict[str, _EnergyPoint] = Field(min_length=1)


def _build_essence_points(tables: _EssenceTables, items: dict, text: Callable[[Any], str], unread: list[str]) -> list[dict]:
    """读不懂的那一个记进 unread、不列，别的照样能查。"""
    points = []
    for gid, group in tables.groups.items():
        point = tables.points.get(group.levels[max(group.levels, key=int)])
        name = text(point.name).split("·", 1)[-1].strip() if point else ""
        columns = [[tid for tid in column if tid in tables.gems] for column in (group.primary, group.secondary, group.skills)]
        # 合并三栏前校验类型，避免词条落在错误的栏里也算命中。
        if not name or any(tables.gems[tid].kind != kind for kind, column in enumerate(columns) for tid in column):
            unread.append(name or gid)
            continue
        ids = [tid for column in columns for tid in sorted(column, key=lambda tid: tables.gems[tid].sort)]
        item = items.get(group.ticket) or {}
        ticket = text(item["name"]) if item.get("name") else ""
        points.append({
            "id": gid, "name": name, "icon": group.icon, "ticket": ticket,
            "stamina": point.stamina, "terms": ids,
        })
    return points


def whole(terms: list[str], known: dict[str, dict]) -> bool:
    """基础、附加、技能三条词条是不是都认得，先后也对：少一条就算不出去哪刷。"""
    return [known[term]["type"] for term in terms] == [0, 1, 2]


def _build_essence_weapons(tables: _EssenceTables, terms: dict[str, dict], weapons: dict | None) -> dict[str, list[str]]:
    """词条认不全的武器不收，由 changes.essence_gaps 说出来。"""
    tags = {gem.tag_id: tid for tid, gem in tables.gems.items()}
    result = {}
    for key, group in tables.combinations.items():
        own = [tags[tag] for tag in key.split("+") if tag in tags]
        if whole(own, terms):
            result |= {wid: own for wid in group.ids if weapons is None or wid in weapons}
    return result


def build_essence(load: Callable[[str], Any], text: Callable[[Any], str], *, weapons: dict | None = None) -> dict:
    """基质表单独校验，缺表或字段变化时仍能生成其他资料卡。"""
    try:
        tables = _EssenceTables.model_validate({
            "gems": load("GemTable"), "combinations": load("GemTagKeyToWeaponTable"),
            "groups": load("WorldEnergyPointGroupTable"), "points": load("WorldEnergyPointTable"),
        }, strict=True)
        tables.gems = {tid: gem for tid, gem in tables.gems.items() if text(gem.name)}  # 还没有名字的当作还没出
        terms = {tid: {"name": text(gem.name), "type": gem.kind, "sort": gem.sort} for tid, gem in tables.gems.items()}
        unread: list[str] = []
        points = _build_essence_points(tables, load("ItemTable"), text, unread)
        if not terms or not points:
            raise ValueError("no essence terms or points")
        return {"terms": terms, "points": points, "weapons": _build_essence_weapons(tables, terms, weapons), "unread": unread}
    except Exception as e:
        logger.warning(f"Endfield wiki essence unavailable: {type(e).__name__}")
        return {}


def essence_points(essence: dict, weapon_ids: list[str]) -> list[dict]:
    """按命中武器数降序排列，同数保留淤积点的原顺序。"""
    required = [set(essence["weapons"][wid]) for wid in weapon_ids]
    rows = []
    for point in essence["points"]:
        available = set(point["terms"])
        rows.append({"point": point, "hits": [terms <= available for terms in required]})
    return sorted(rows, key=lambda row: sum(row["hits"]), reverse=True)


def useful_abilities(own: list[str], abilities: list[str], attack: str, talents: list[str]) -> list[str]:
    """哪几项能力给他加攻击力：主、副能力，和天赋说明里同一句话写着能加攻击力的，例如“每点智识和意志都会使攻击力额外+0.15%”。

    表里没有专门的字段，只能读说明；新干员读出别的能力时 changes.problems 请人看一眼。
    """
    sentences = [said for desc in talents for said in re.split(r"[。；]|<br>", desc) if attack in said]
    return [name for name in abilities if name in own or any(name in said for said in sentences)]


def flawless_gems(look: Callable[[str], dict]) -> list[str]:
    """喂得了的基质，也就是能蚀刻的：物品表里的基质，星级够 GemConst 写的那么高。"""
    items, enough = look("ItemTable"), look("GemConst").get("enhanceCostGemRarity")
    kind = (items.get(FLAWLESS_GEM) or {}).get("type")
    if not enough or kind is None:
        return []
    return sorted(item for item, row in items.items() if row.get("type") == kind and row.get("rarity", 0) >= enough)


def new_gems(look: Callable[[str], dict]) -> list[int]:
    """比现在蚀刻要喂的还高的基质星级：能不能蚀刻、拿哪种去喂、折合多少理智，都要重新看一遍。"""
    items, enough = look("ItemTable"), look("GemConst").get("enhanceCostGemRarity")
    kind = (items.get(FLAWLESS_GEM) or {}).get("type")
    if not enough or kind is None:
        return []
    return sorted({row["rarity"] for row in items.values() if row.get("type") == kind and row.get("rarity", 0) > enough})


def unread_attributes(table_dir: Path, maps: dict) -> list[str]:
    """敌人的数值里我不认识的：关卡里他们带的 buff 用到的属性和算法（buff_effects 跳过了），和 ENEMY_RESISTANCES 里没有的抗性。"""
    said = "".join(file.read_text("utf-8") for file in sorted((table_dir / "BuffData").glob("*.json")))
    formulas = {name for key, name in maps["MODIFIER_TYPE_MAP"].items() if int(key) in MODIFIER_KINDS}
    listed = {str(attr) for attr, _ in ENEMY_RESISTANCES}
    return sorted(
        set(re.findall(r'"attributeType"\s*:\s*"(\w+)"', said)) - set(maps["ATTR_MAP_EN"].values())
        | set(re.findall(r'"formulaItem"\s*:\s*"(\w+)"', said)) - formulas
        | {name for (attr, kind), (name, form) in maps["shown"].items() if kind == FINAL and form == RESISTANCE_FORM and attr not in listed})


def training_costs(load: Callable[[str], Any], text: Callable[[Any], str]) -> dict:
    """养成折合的理智（costs.py）。只有养成统计用：材料表换了写法就空着，不能因此拦下整份索引。"""
    try:
        load = cache(load)  # 商店的一千多件东西各查一次奖励表，每次都重读要一分钟
        costs = build_costs(load, text)
        items = load("ItemTable") if costs["unpriced"] else {}
        return costs | {"unpriced": [text((items.get(item) or {}).get("name")) or item for item in costs["unpriced"]]}
    except (OSError, LookupError, TypeError, ValueError, AttributeError) as e:
        logger.warning(f"Endfield wiki: training costs not built ({type(e).__name__}: {str(e)[:120]})")
        return {}


def _pool_rule(row: dict, name: str) -> dict:
    """卡池种类表的一行 -> 这种卡池的规则，字段和 EfPoolRule 一样。表里没有的不写，读的一方有默认值。"""
    rises, steps, chance = row.get("star6RatePromotePullCount"), row.get("star6RatePromoteValue"), row.get("star6BaseRate")
    rule = {
        "name": name or None, "limit": row.get("softGuarantee"), "sure": row.get("hardGuarantee"),
        "shared": row.get("shareSoftGuarantee"), "most": row.get("maxPullCount"),
        "chance": None if chance is None else chance / RATE_WHOLE,
        # 表里写的是从第几抽起概率开始加（66），规则里记的是在那之前垫了几抽（65）
        "soft": None if rises is None else rises[0] - 1 if rises else 0,
        "step": None if steps is None else steps[0] / RATE_WHOLE if steps else 0,
    }
    return {key: value for key, value in rule.items() if value is not None}


def _quota_rewards(load) -> list[int]:
    """角色池抽到一个四、五、六星各送多少武库配额；读不到时是空的。"""
    const, rewards = load("CharGachaConst"), load("RewardTable")
    bundles = [(rewards.get(const.get(f"weaponCoinRewardIdOfStar{star}")) or {}).get("itemBundles") or [{}] for star in (4, 5, 6)]
    counts = [bundle[0].get("count") for bundle in bundles]
    return counts if all(counts) else []


def build_gacha_pools(load, text) -> dict:
    """卡池 id -> 卡池，字段和游戏卡池页的回答同名（按 EfGachaContentPool 读；不含横幅图：由 plugins/skland_ef_pools 补上）。

    {"pool_gacha_type": "char" | "weapon", "pool_name", "pool_type", "up6_name", "up_ids", "mail_banner", "rule", "all": [{"id", "name", "rarity"}]}
    `all` 是该池能出的所有内容，取自内容表；up6_name 是第一个 UP 干员或武器，up_ids 是全部 UP 的编号，
    mail_banner 是游戏邮件里这一期的横幅（只有角色池有）。
    """
    chars, items, earned = load("CharacterTable"), load("ItemTable"), _quota_rewards(load)
    prices = {goods.get("weaponGachaPoolId"): goods.get("price") for goods in load("ShopGoodsTable").values()}
    pools = {}
    for kind, table, content, types, up_key, id_key, names in (
        ("char", "GachaCharPoolTable", "GachaCharPoolContentTable", CHAR_POOL_TYPES, "upCharIds", "charId", chars),
        ("weapon", "GachaWeaponPoolTable", "GachaWeaponPoolContentTable", WEAPON_POOL_TYPES, "upWeaponIds", "itemId", items),
    ):
        contents, rules = load(content), load(table.replace("Pool", "PoolType"))
        for pool_id, row in load(table).items():
            lineup = (contents.get(pool_id) or {}).get("list") or []
            if not lineup:
                continue
            number = row.get("type")
            type_row = rules.get(str(number)) or {}
            rule = _pool_rule(type_row, text(type_row.get("name")))
            if kind == "char" and earned:
                rule["earned"] = earned
            if prices.get(pool_id):
                rule["cost"] = prices[pool_id]
            up = [text((names.get(i) or {}).get("name")) for i in row.get(up_key) or []]
            pools[pool_id] = {
                "pool_gacha_type": kind,
                "pool_name": text(row.get("name")) or pool_id,  # 新池偶尔还没有名字：先用 id，免得整张表解析失败
                "pool_type": types.get(number, "" if number is None else str(number)),  # 空的：抽卡记录看编号开头认
                "up6_name": next((name for name in up if name), ""),
                "up_ids": row.get(up_key) or [],
                "mail_banner": f"{IMAGE_BASE}/gachapool/{row['mailBannerImage']}.png" if row.get("mailBannerImage") else "",
                "rule": rule,
                "all": [{"id": m[id_key], "name": text((names.get(m[id_key]) or {}).get("name")), "rarity": m.get("starLevel", 0)} for m in lineup],
            }
    return pools


def build_gacha_gifts(load, text) -> dict:
    """卡池 id -> 在该池抽到一定次数时游戏直接赠送的东西（不是抽出来的）。

    每项为 {"at": 第一次赠送时的抽数, "every": 间隔（一次性的为 0）,
    "items": [{"name", "icon"}]}；重复赠送的会轮流给出各项（武器池：补给箱、UP 武器、补给箱……）。
    次数按该池中付费的抽数算；免费十连不计。
    `icon` 是赠品所代表的干员 / 武器 id（如果有）。
    """
    rewards, items = load("RewardTable"), load("ItemTable")

    def gift(reward_id: str) -> dict | None:
        bundles = (rewards.get(reward_id) or {}).get("itemBundles") or []
        item_id = bundles[0].get("id", "") if bundles else ""
        name = text((items.get(item_id) or {}).get("name"))
        if not name:
            return None
        count = bundles[0].get("count", 1)
        icon = item_id if item_id.startswith("wpn_") else item_id.removeprefix("item_charpotentialup_") if item_id.startswith("item_charpotentialup_") else ""
        return {"name": f"{name}×{count}" if count > 1 else name, "icon": icon}

    def entry(at: int, every: int, reward_ids: list[str]) -> dict | None:
        found = [g for g in map(gift, reward_ids) if g]
        return {"at": at, "every": every, "items": found} if at > 0 and found and len(found) == len(reward_ids) else None

    result: dict[str, list] = {}
    for table, type_table in (("GachaCharPoolTable", "GachaCharPoolTypeTable"), ("GachaWeaponPoolTable", "GachaWeaponPoolTypeTable")):
        types = load(type_table)
        for pool_id, row in load(table).items():
            rule = types.get(str(row.get("type"))) or {}
            every = rule.get("intervalAutoRewardPerPullCount") or 0
            entries = [
                entry(rule.get("intervalAutoRewardStartPullCount", 0) + every, every, row.get("intervalAutoRewardIds") or []) if every else None,
                entry(rule.get("onceRewardIdPullCount") or 0, 0, [row.get("onceRewardId") or ""]),
                entry(rule.get("onceRewardId2PullCount") or 0, 0, [row.get("onceRewardId2") or ""]),
                *(entry(at, 0, [reward_id]) for at, reward_id in zip(rule.get("cumulativeRewardsPullCount") or [], row.get("cumulativeRewardIds") or [])),
            ]
            if any(entries):
                result[pool_id] = sorted((e for e in entries if e), key=lambda e: e["at"])
    return result


def _equip_value(value: float, form: str) -> str:
    """照游戏的写法写出数值，只是小数和 AKEData 网站一样留两位。写法读不懂的空着：写错了看不出来。"""
    expression, _, digits = form.strip("{}").partition(":")
    try:
        shown = _safe_eval(expression, {"value": value})
    except (KeyError, ValueError, SyntaxError):
        return ""
    return f"{_two_decimals(shown * 100)}%" if "%" in digits else _two_decimals(shown).removesuffix(".00")


def _two_decimals(value: float) -> str:
    """和 AKEData 网站一样保留两位小数：正好一半时进位（format 会取偶数）。"""
    return str(Decimal(value).quantize(Decimal("0.01"), ROUND_HALF_UP))


def _equip_attr(mod: dict, maps: dict) -> dict:
    """装备上的一个词条：叫什么，没精锻和锻满时是多少。"""
    composite, attr = mod.get("compositeAttr") or "", str(mod.get("attrType"))
    name, form = maps["shown"].get((composite or attr, mod.get("modifierType")), ("", ""))
    enhanced = mod.get("enhancedAttrValues") or []
    return {
        "name": name or maps["COMPOSITE_NAME_MAP"].get(composite) or maps["ATTR_MAP"].get(attr, ""),
        "base": _equip_value(mod.get("attrValue", 0.0), form),
        "max": _equip_value(enhanced[-1], form) if enhanced else "",
    }


def _equip_attrs(equip: dict, maps: dict) -> list[dict]:
    """一件装备的三个可精锻词条，按游戏内顺序（attrIndex 1..3）。"""
    return [_equip_attr(mod, maps) for mod in equip.get("displayAttrModifiers") or []]


def build_equip_items(load, text, maps) -> dict:
    """按名字列出每件装备（套装件和散件）：图标和词条名，用于配装统计。"""
    equips, items = load("EquipTable"), load("ItemTable")
    result: dict[str, dict] = {}
    for equip_id, equip in equips.items():
        item = items.get(equip_id, {})
        name = text(item.get("name"))
        if name:
            result.setdefault(name, {"icon": item.get("iconId") or equip_id, "attrs": [a["name"] for a in _equip_attrs(equip, maps)]})
    return result


def build_equip_sets(load, text, maps) -> dict:
    """装备套装：三件套效果，以及每件装备在满强化前后的词条。"""
    equips, items, skills = load("EquipTable"), load("ItemTable"), load("SkillPatchTable")
    sets: dict[str, dict] = {}
    for set_id, row in load("EquipSuitTable").items():
        rules = row.get("list") or [{}]
        rule = rules[0]
        name = text(rule.get("suitName"))
        bundle = skills.get(rule.get("skillID", ""), {}).get("SkillPatchDataBundle", [])
        if not name or not bundle:
            continue
        rank = bundle[min(max(rule.get("skillLv", 1), 1), len(bundle)) - 1]
        values = {e["key"].lower(): e["value"] for e in rank.get("blackboard", [])}
        pieces = [p for equip_id in row.get("equipList") or [] if (p := _equip_piece(equip_id, equips, items, text, maps))]
        if not pieces:
            continue
        _sort_pieces(pieces)
        sets[set_id] = {
            "id": set_id,
            "name": name,
            "count": rule.get("equipCnt", 3),
            "effects": len(rules),  # 卡片只写第一段，游戏出了两段的由 changes.problems 报
            "effect": rich_to_html(fill_placeholders(text(rank.get("description")), values)),
            "rarity": pieces[0]["rarity"],
            "level": max(p["level"] for p in pieces),
            "domain": pieces[0]["domain"],
            "pieces": pieces,
        }
    sets.update(build_loose_series(equips, items, text, maps))
    return sets


def _equip_piece(equip_id: str, equips: dict, items: dict, text, maps: dict) -> dict | None:
    equip, item = equips.get(equip_id), items.get(equip_id, {})
    name = text(item.get("name"))
    if not equip or not name:
        return None
    main = _equip_attr(equip.get("displayBaseAttrModifier") or {}, maps)
    return {
        "id": equip_id,
        "name": name,
        "kind": equip.get("partType", len(EQUIP_PARTS)),
        "part": maps["words"].get(EQUIP_PARTS.get(equip.get("partType")), ""),
        "rarity": item.get("rarity", 0),
        "level": equip.get("minWearLv", 0),
        "icon": item.get("iconId") or equip_id,
        "main_attr": main["name"],  # 现在都是防御力
        "defense": main["base"],
        "domain": maps["DOMAIN_MAP"].get(equip.get("domainId", ""), ""),
        "attrs": _equip_attrs(equip, maps),
    }


def _sort_pieces(pieces: list[dict]) -> None:
    pieces.sort(key=lambda p: (-p["rarity"], p["kind"], p["id"]))


def build_loose_series(equips: dict, items: dict, text, maps: dict) -> dict:
    """散件（不属于套装），按游戏物品 id 的方式分系列：item_equip_t4_parts_wuling02_hand_01 -> …_wuling02。

    每个系列像套装一样存储，带 `loose: True` 且没有效果，所以 /涉渊护手 能打开它。系列名取装备名
    最常见的两字前缀（涉渊、纾难、矿场）；几个系列共用同一前缀时再加上等级。
    """
    groups: dict[str, list[dict]] = {}
    for equip_id, equip in equips.items():
        if not equip.get("suitID") and (piece := _equip_piece(equip_id, equips, items, text, maps)):
            groups.setdefault(re.sub(r"_[a-z]+_\d+$", "", equip_id), []).append(piece)
    found = []
    for series_id, pieces in sorted(groups.items()):
        _sort_pieces(pieces)
        prefix = Counter(p["name"][:2] for p in pieces).most_common(1)[0][0]
        found.append((series_id, prefix, pieces))
    shared = Counter(prefix for _, prefix, _ in found)
    series = {}
    for series_id, prefix, pieces in found:
        level = max(p["level"] for p in pieces)
        name = prefix if shared[prefix] == 1 else f"{prefix} Lv{level}"
        series[f"loose:{series_id}"] = {
            "id": f"loose:{series_id}", "name": name, "loose": True, "count": 0, "effect": "",
            "rarity": pieces[0]["rarity"], "level": level, "domain": pieces[0]["domain"], "pieces": pieces,
        }
    return series


def activity_banner_url(tab: str) -> str:
    return f"{IMAGE_BASE}/activity/{tab}.png"


def item_icon_url(icon_id: str) -> str:
    return f"{IMAGE_BASE}/itemicon/{icon_id}.png"


def skill_icon_url(icon_id: str) -> str:
    return f"{IMAGE_BASE}/skillicon/{icon_id}.png"


def logistics_icon_url(icon_id: str) -> str:
    return f"{IMAGE_BASE}/spaceship/spaceshipskillicon/{icon_id}.png"


def term_icon_url(icon: str) -> str:
    return f"{IMAGE_BASE}/termicon/{icon}.png"


def element_icon_url(icon_id: str) -> str:
    return f"{IMAGE_BASE}/elementicon/{icon_id}.png"


def profession_icon_url(icon_id: str) -> str:
    return f"{IMAGE_BASE}/charprofessionicon/{icon_id}.png"


def char_icon_url(char_id: str) -> str:
    return f"{IMAGE_BASE}/charremoteicon/icon_{char_id}.png"


def coming_icon_url(char_id: str) -> str:
    """还没实装的干员只有这一种头像。"""
    return f"{IMAGE_BASE}/charicon/icon_{char_id}.png"


def weapon_icon_url(icon_id: str) -> str:
    return f"{IMAGE_BASE}/itemiconbig/{icon_id}.png"


def remove_tree(path: Path) -> None:
    shutil.rmtree(path, ignore_errors=True)
