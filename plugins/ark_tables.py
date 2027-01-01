"""明日方舟的游戏数据：干员图鉴、卡池表和卡池详情。

改自 nonebot-plugin-skland 的 data_source.py 和 schemas/arknights/game_data.py（MIT，见 THIRD_PARTY_NOTICES）。

六张数据表来自 GitHub 上的 yuanyan3060/ArknightsGameResource；分支名来自模组表，性别、种族和职业、位置的中文名由 PRTS Wiki 补充。
卡池详情（UP 是谁）来自 weedy.prts.wiki。
这里管存在本地的那份：读进来，新数据检查合格才替换。什么时候更新、从哪里下载在 skland_resource_resilience。
这是普通模块（不是插件）。
"""

from __future__ import annotations

import json
import math
import os
import re
import time
from collections import Counter, defaultdict
from contextlib import suppress
from dataclasses import dataclass, replace
from functools import cached_property
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any

from loguru import logger
from pydantic import BaseModel

from plugins.skland.config import DATA_DIR, GACHA_DATA_PATH
from plugins.skland.errors import RequestException

CATALOG_FAILED = "明日方舟的干员资料还没准备好，请稍后再试"
POOL_TABLE = "gacha_table.json"
OPERATOR_TABLES = ("character_table.json", "char_patch_table.json", "uniequip_table.json", "handbook_info_table.json",
                   "handbook_team_table.json")
TABLES = (POOL_TABLE, *OPERATOR_TABLES)
PARTS = {  # 图鉴要用的这几部分都得是字典，不是就说明表换了结构
    "char_patch_table.json": ("patchChars", "infos"),
    "uniequip_table.json": ("charEquip", "equipDict"),
    "handbook_info_table.json": ("handbookDict",),
}
GOLD, EXP = "4001", "exp"  # 龙门币；经验不是物品，编号是自己起的
CATALYST, MODULE_BLOCK = "32001", "mod_unlock_token"  # 芯片助剂，模组数据块
BLUE = 3  # 材料的稀有度：1 白 2 绿 3 蓝 4 紫 5 金
PROFESSION_NAMES = {"PIONEER": "先锋", "WARRIOR": "近卫", "TANK": "重装", "SNIPER": "狙击",
                    "CASTER": "术师", "MEDIC": "医疗", "SUPPORT": "辅助", "SPECIAL": "特种"}
POSITION_NAMES = {"MELEE": "近战位", "RANGED": "远程位"}
PROFILE_FIELD = re.compile(r"【(性别|种族)】([^\r\n]+)")
COVERAGE = 0.75  # PRTS 的资料至少要认得图鉴里这么多的干员，少了就是查询结果不全
BROKEN = (OSError, ValueError, TypeError, KeyError, AttributeError)  # 文件读写不了，或者内容和预期的不一样

Table = dict[str, Any]


# ── 卡池 ───────────────────────────────────────────────────────


STANDARD, KERNEL, LIMITED = "标准寻访", "中坚寻访", "限定寻访"
LINKAGE, NEW_YEAR, RETURN, BEGINNER = "联动寻访", "跨年欢庆寻访", "归航寻访", "新手寻访"
# 整套表暂不可用时，先保住独立保底与中坚的分类；其余前缀共用标准保底。
EMPTY_PREFIXES = {
    "LIMITED_": 1, "LINKAGE_": 2, "ATTAIN_": 3, "CLASSIC_ATTAIN_": 7, "CLASSIC_DOUBLE_": 10,
    "FESCLASSIC_": 6, "CLASSIC_": 4, "RETURN_": 11,
}
SELECTION = re.compile(r"【([^】]*甄选)】")
GROUP = re.compile(r"该寻访为【([^】]+)】")
RESET = re.compile(r"该次数(不?)会因为[^。]*?清零")
ODDS = re.compile(r"连续(\d+)次[^。]*?原本的?(\d+(?:\.\d+)?)%提升至(\d+(?:\.\d+)?)%.*?每次提高(\d+(?:\.\d+)?)%", re.S)
UNKNOWN_POOL = "寻访分类无法识别（规则 {}）"
UNKNOWN_PITY = "寻访保底说明无法识别（规则 {}）"
CHANGED_PITY = "寻访六星概率或保底有变化（规则 {}）"
UNKNOWN_STARS = "出现了 {}★ 的干员"


@dataclass(frozen=True)
class Odds:
    soft: int = 50
    base: float = 2
    step: float = 2

    @property
    def hard(self) -> int:
        return self.soft + math.ceil((100 - self.base) / self.step)


DEFAULT_ODDS = Odds()


@dataclass(frozen=True)
class PoolRule:
    group: str
    shared: bool
    odds: Odds = DEFAULT_ODDS
    beginner: int = 0
    selection: str = ""
    collaboration: bool = False

    @property
    def label(self) -> str:
        """联动池只合并显示名，保底仍按各自的真实组名连接。"""
        return LINKAGE if self.collaboration else self.group

    @property
    def calendar_kind(self) -> str:
        """跨年欢庆·中坚的保底组名也是卡池名，日历标签用大类。"""
        return self.selection or (KERNEL if self.kind == "kernel" else self.label)

    @property
    def kind(self) -> str:
        if "中坚" in self.label:
            return "kernel"
        return "limited" if self.label in (LIMITED, LINKAGE, NEW_YEAR) else "standard"


class PoolMeta(BaseModel):
    chooseRuleConst: str | None = None
    detailInfo: str | None = None

    @property
    def selection(self) -> str:
        match = SELECTION.search(self.chooseRuleConst or self.detailInfo or "")
        return match[1] if match else ""


class GachaTable(BaseModel):
    """卡池表的一行。"""

    gachaPoolId: str
    gachaPoolName: str
    openTime: int
    endTime: int
    gachaRuleType: int
    gachaTimes: int = 0
    dynMeta: PoolMeta | None = None


class PerChar(BaseModel):
    rarityRank: int
    charIdList: list[str]


class UpCharInfo(BaseModel):
    perCharList: list[PerChar]


class Availability(BaseModel):
    rarityRank: int
    totalPercent: float | None = None


class Available(BaseModel):
    perAvailList: list[Availability] = []


class GachaObject(BaseModel):
    param: str | None = None


class GachaDetailInfo(BaseModel):
    upCharInfo: UpCharInfo | None = None
    availCharInfo: Available | None = None
    gachaObjList: list[GachaObject] | None = None

    @cached_property
    def text(self) -> str:
        return re.sub(r"<[^>]*>|\s+", "", "".join(obj.param or "" for obj in self.gachaObjList or ()))

    @cached_property
    def group(self) -> str:
        match = GROUP.search(self.text)
        return match[1] if match else ""

    def odds(self) -> Odds | None:
        rates = self.availCharInfo.perAvailList if self.availCharInfo else []
        rate = next((row.totalPercent for row in rates if row.rarityRank == 5), None)
        if not (match := ODDS.search(self.text)):
            return None
        base, first, step = map(float, match.groups()[1:])
        if not (0 < base < 100 and step > 0 and math.isclose(base + step, first)):
            return None
        if rate is not None and not math.isclose(rate * 100, base):
            return None
        return Odds(int(match[1]), base, step)


class GachaDetail(BaseModel):
    detailInfo: GachaDetailInfo


class GachaDetails(BaseModel):
    """没有固定 UP 的卡池没有 upCharInfo。"""

    gachaPoolDetail: GachaDetail
    gachaPoolId: str


def _pools(table: Table) -> list[GachaTable]:
    rows = table.get("gachaPoolClient")
    if not isinstance(rows, list) or not rows:
        raise ValueError("no pools")
    pools = [GachaTable(**row) for row in rows]
    for row in table.get("newbeeGachaPoolClient") or ():
        if not isinstance(row, dict):
            continue
        pid, times = row.get("gachaPoolId"), row.get("gachaTimes")
        if not isinstance(pid, str) or not pid.strip() or type(times) is not int or times <= 0:
            continue
        # 轮播时间不是角色的可抽时间，记录还可能只剩后半段。
        pools.append(GachaTable(gachaPoolId=pid, gachaPoolName=BEGINNER, gachaRuleType=-1,
                                openTime=0, endTime=0, gachaTimes=times))
    return pools


def generic_name(names: list[str]) -> str:
    top = Counter(names).most_common(1)
    return top[0][0] if top and top[0][1] * 2 > len(names) else ""


UNRECOGNIZED = PoolRule(STANDARD, False)


def _fallback(number: int) -> PoolRule:
    """刚开池、详情还没发布，也没有同类可参考。"""
    if number in (1, 2, 3):
        return PoolRule((LIMITED, LINKAGE, NEW_YEAR)[number - 1], False)
    if number in (4, 6, 7, 10):
        return PoolRule("跨年欢庆·中坚" if number == 7 else KERNEL, number != 7)
    if number == 11:
        return PoolRule(RETURN, False)
    return PoolRule(STANDARD, True) if number in (0, 5, 8, 9, 12) else UNRECOGNIZED


class PoolRules:
    """详情可能比游戏表晚到；两份有任一份换新，都重新按本期说明和同类多数整理。"""

    def __init__(self, pools: list[GachaTable], details: list[GachaDetails]) -> None:
        self.pools, self.details = pools, details
        self.generic = generic_name([p.gachaPoolName for p in pools if not p.gachaTimes])
        self.counted: dict[str, tuple[str, ...]] | None = None
        self._problems: set[str] = set()
        self._unlisted: list[GachaTable] = []
        self.by_id: dict[str, PoolRule] = {}
        by_type: dict[int, Counter[PoolRule]] = defaultdict(Counter)
        prefixes: dict[str, Counter[int]] = defaultdict(Counter)
        info = {row.gachaPoolId: row.gachaPoolDetail.detailInfo for row in details}
        for pool in pools:
            pid, number = pool.gachaPoolId, pool.gachaRuleType
            if pool.gachaTimes:
                self.by_id[pid] = PoolRule(BEGINNER, False, beginner=pool.gachaTimes)
                continue
            if prefix := re.match(r"(.+?_)(?=\d)", pid):
                prefixes[prefix[1]][number] += 1
            if pid in info:
                rule = self._read(number, info[pid])
                self.by_id[pid] = rule
                by_type[number][rule] += 1
        self.by_type = {n: choices.most_common(1)[0][0] for n, choices in by_type.items()}
        for pool in pools:
            rule = self.get(pool.gachaPoolId, pool.gachaRuleType)
            if rule is UNRECOGNIZED:
                self._unlisted.append(pool)
            if pool.dynMeta and pool.dynMeta.selection:
                self.by_id[pool.gachaPoolId] = replace(rule, selection=pool.dynMeta.selection)
        self.prefixes = {p: prefixes[p].most_common(1)[0][0] for p in sorted(prefixes, key=len, reverse=True)}

    @property
    def problems(self) -> set[str]:
        """详情可能比表晚发布，等到开池再提醒；期间表未必会换新。"""
        now = time.time()
        return self._problems | {UNKNOWN_POOL.format(p.gachaRuleType) for p in self._unlisted if p.openTime <= now}

    def _read(self, number: int, info: GachaDetailInfo) -> PoolRule:
        group, reset, odds = info.group, RESET.search(info.text), info.odds()
        if number != 2 and group not in (STANDARD, LIMITED, NEW_YEAR, RETURN) and "中坚" not in group:
            self._problems.add(UNKNOWN_POOL.format(number))
            if number in (1, 3):
                group = _fallback(number).group
        if not (reset and odds and info.group):
            self._problems.add(UNKNOWN_PITY.format(number))
        if odds and odds != DEFAULT_ODDS:
            self._problems.add(CHANGED_PITY.format(number))
        return PoolRule(group or _fallback(number).group, bool(reset[1]) if reset else _fallback(number).shared,
                        odds or DEFAULT_ODDS, collaboration=number == 2)

    def guess(self, pid: str) -> int:
        prefixes = self.prefixes if self.pools else EMPTY_PREFIXES
        return next((n for prefix, n in prefixes.items() if pid.startswith(prefix)), 0)

    def get(self, pid: str, number: int) -> PoolRule:
        return self.by_id.get(pid) or self.by_type.get(number) or _fallback(number)


# ── 干员图鉴 ───────────────────────────────────────────────────


BADGE = "original"
GREEK = {"D": "Δ", "A": "α", "B": "β", "G": "γ", "E": "ε", "Z": "ζ"}


def numeral(n: int) -> str:
    """精英阶段和专精等级用中文数字。"""
    return "零一二三四五六七八九十"[n] if 0 <= n <= 10 else str(n)


def module_type(type_icon: str) -> str:
    """游戏里把型号末尾的一部分字母写成希腊字母。"""
    line, dash, branch = type_icon.upper().rpartition("-")
    return f"{line}{dash}{GREEK.get(branch, branch)}"


class OperatorCatalogModule(BaseModel):
    id: str
    type_icon: str
    special: bool = False


class OperatorCatalogEntry(BaseModel):
    """图鉴里的一名干员；升变后的阿米娅各算一名。"""

    char_id: str
    name: str
    appellation: str
    profession: str
    rarity: int  # 从 0 算起
    sort_id: int  # 实装的先后，越大越新
    profession_id: str = ""
    max_potential: int = 5
    sub_profession_id: str = ""
    sub_profession_name: str = ""
    position: str = ""
    power_ids: frozenset[str] = frozenset()
    powers: frozenset[str] = frozenset()
    gender: str = ""
    races: frozenset[str] = frozenset()
    tags: frozenset[str] = frozenset()
    skill_ids: tuple[str, ...] = ()
    modules: tuple[OperatorCatalogModule, ...] = ()


Operators = tuple[OperatorCatalogEntry, ...]


@dataclass(frozen=True)
class OperatorCatalog:
    """全部干员，新实装的在前。"""

    entries: Operators = ()
    module_types: tuple[tuple[str, bool], ...] = ()  # 型号和是否特限，按游戏的先后

    @cached_property
    def by_id(self) -> dict[str, OperatorCatalogEntry]:
        return {entry.char_id: entry for entry in self.entries}

    @cached_property
    def top_stars(self) -> int:
        return max((6, *(entry.rarity + 1 for entry in self.entries)))

    @cached_property
    def names(self) -> frozenset[str]:
        return frozenset(entry.name for entry in self.entries)


@dataclass(frozen=True, slots=True)
class OperatorProfile:
    """PRTS 上一名干员的资料。"""

    profession: str = ""
    position: str = ""
    gender: str = ""
    races: frozenset[str] = frozenset()


NO_PROFILE = OperatorProfile()  # PRTS 还没有收录


def _gender(text: str) -> str:
    text = text.strip()
    if text in {"男", "男性", "male"}:
        return "男"
    if text in {"女", "女性", "女士", "female"}:
        return "女"
    return "其他" if text else ""


def _races(text: str) -> frozenset[str]:
    """拆开“卡特斯/奇美拉”；各种不公开、不明的写法并成 未公开 和 未知。"""
    races = set()
    for race in filter(None, map(str.strip, re.split(r"[/／、]", text))):
        if "不公开" in race:
            race = "未公开"
        elif race == "不明" or race.startswith("未知"):
            race = "未知"
        races.add(race)
    return frozenset(races)


def _handbook_profile(record: Table) -> dict[str, str]:
    """干员档案的文字里写的性别和种族，各取第一次出现的；多半在第一节，找齐了就不看后面的长文。"""
    found: dict[str, str] = {}
    for section in record.get("storyTextAudio") or ():
        for story in section.get("stories") or ():
            for field, value in PROFILE_FIELD.findall(story.get("storyText") or ""):
                found.setdefault(field, value)
        if len(found) == 2:
            break
    return found


def _text(row: Table, key: str) -> str:
    """这一行没有这一项，或者不是文字时为空：一名干员的一项写坏了，不至于整张表都不能用。"""
    value = row.get(key)
    return value if isinstance(value, str) else ""


def _modules(char_id: str, table: Table) -> tuple[OperatorCatalogModule, ...]:
    rows = ((key, table["equipDict"].get(key)) for key in table["charEquip"].get(char_id) or ())
    return tuple(OperatorCatalogModule(id=key, type_icon=row.get("typeIcon") or BADGE,
                                       special=row.get("isSpecialEquip", False))
                 for key, row in rows if row is not None)


def _power_ids(row: Table) -> frozenset[str]:
    """所属的国家、组织和小队。"""
    power = row.get("mainPower") or row
    return frozenset(str(power[key]) for key in ("nationId", "groupId", "teamId") if power.get(key))


def _check(tables: dict[str, Table]) -> None:
    """换了写法、认不出来的表不能用，抛 ValueError。"""
    for name in OPERATOR_TABLES:
        if not tables[name] or any(not isinstance(tables[name].get(part), dict) for part in PARTS.get(name, ())):
            raise ValueError(f"unexpected structure: {name}")
    if any(not isinstance(row.get("name"), str) for row in tables["character_table.json"].values()):
        raise ValueError("characters without a name")
    if any(not isinstance(team, dict) for team in tables["handbook_team_table.json"].values()):
        raise ValueError("unexpected structure of a team")


def _operators(tables: dict[str, Table]) -> OperatorCatalog:
    """数据表里成员能拿到的干员，按表里的先后。"""
    _check(tables)
    equip = tables["uniequip_table.json"]
    branches = equip.get("subProfDict", {})
    patches, teams = tables["char_patch_table.json"], tables["handbook_team_table.json"]
    handbook = tables["handbook_info_table.json"]["handbookDict"]
    order = {char_id: index for index, char_id in enumerate(handbook)}
    # 升变后的形态有自己的编号，档案和实装先后都记在本人名下
    owners = {form: char_id for char_id, info in patches["infos"].items() for form in info.get("tmplIds") or ()}
    obtainable = {char_id: row for char_id, row in tables["character_table.json"].items()
                  if char_id.startswith("char_") and not row.get("isNotObtainable")}
    entries = []
    for char_id, row in (obtainable | patches["patchChars"]).items():
        job, position, branch = (_text(row, key) for key in ("profession", "position", "subProfessionId"))
        rarity = row.get("rarity")
        if job in ("TOKEN", "TRAP"):
            continue
        # 新职业和更高星级要照表收下，缺少代号或星级本身写坏的行无法使用。
        if not job or type(rarity) is not int or rarity < 0:
            logger.warning("Arknights catalog skipped an operator with invalid profession or rarity")
            continue
        owner, power_ids = owners.get(char_id, char_id), _power_ids(row)
        written = _handbook_profile(handbook.get(owner) or {})
        entries.append(OperatorCatalogEntry(
            char_id=char_id, name=_text(row, "name") or char_id, appellation=_text(row, "appellation"),
            profession=PROFESSION_NAMES.get(job, job), profession_id=job, rarity=rarity, sort_id=order.get(owner, -1),
            max_potential=row.get("maxPotentialLevel", 5), sub_profession_id=branch,
            sub_profession_name=branches.get(branch, {}).get("subProfessionName") or branch,
            position=POSITION_NAMES.get(position, position), power_ids=power_ids,
            powers=frozenset((teams.get(power) or {}).get("powerName") or power for power in power_ids),
            gender=_gender(written.get("性别", "")), races=_races(written.get("种族", "")),
            tags=frozenset(row.get("tagList") or ()),
            skill_ids=tuple(skill["skillId"] for skill in row.get("skills") or () if skill.get("skillId")),
            modules=_modules(char_id, equip),
        ))
    if not entries:
        raise ValueError("no operators")
    types = sorted(equip.get("equipTypeInfos", ()), key=lambda t: t.get("sortId", 0))
    return OperatorCatalog(tuple(entries), tuple(
        (module_type(t["uniEquipTypeName"]), t["isSpecial"]) for t in types if not t["isInitial"]
    ))


def _catalog(operators: OperatorCatalog, profiles: dict[str, OperatorProfile]) -> OperatorCatalog:
    """新实装的排前面。PRTS 还没收录的干员用游戏表。"""
    entries = []
    for entry in operators.entries:
        profile = profiles.get(entry.char_id, NO_PROFILE)
        position = entry.position if entry.position in POSITION_NAMES.values() else profile.position or entry.position
        entries.append(entry.model_copy(update={
            "profession": PROFESSION_NAMES.get(entry.profession_id, profile.profession or entry.profession),
            "position": position,
            "gender": profile.gender or entry.gender, "races": profile.races or entry.races,
        }))
    ordered = sorted(entries, key=lambda entry: (-entry.sort_id, entry.char_id))
    return OperatorCatalog(tuple(ordered), operators.module_types)


# ── 读写文件 ───────────────────────────────────────────────────


def _read(path: Path) -> Any:
    return json.loads(path.read_bytes())


def _json_bytes(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()


def _replace_files(files: dict[Path, bytes]) -> bool:
    """一起换掉几个文件，内容没变的不动；有文件变了时返回 True。

    新内容和旧内容都先写成临时文件，磁盘写满时正式的文件还没动过；换到一半换不下去，就把换过的换回来，再抛 OSError。
    """
    temporary: list[Path] = []

    def stage(path: Path, content: bytes) -> Path:
        with NamedTemporaryFile(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp", delete=False) as file:
            temporary.append(Path(file.name))
            file.write(content)
        return temporary[-1]

    staged: dict[Path, tuple[Path, Path | None]] = {}  # 要换的文件 -> 新内容，旧内容（以前没有时为 None）
    replaced: list[Path] = []
    try:
        for path, content in files.items():
            before = path.read_bytes() if path.exists() else None
            if before != content:
                path.parent.mkdir(parents=True, exist_ok=True)
                staged[path] = stage(path, content), None if before is None else stage(path, before)
        for path, (after, _) in staged.items():
            os.replace(after, path)
            replaced.append(path)
    except OSError:
        for path in replaced:
            if before := staged[path][1]:
                os.replace(before, path)
            else:
                path.unlink()
        raise
    finally:
        for path in temporary:
            path.unlink(missing_ok=True)
    return bool(staged)


def _remove_leftovers() -> None:
    """换文件时进程被杀掉，临时文件会留下来，新旧两份有十几 MB。"""
    for path in (*DATA_DIR.glob(".*.tmp"), *GACHA_DATA_PATH.glob(".*.tmp")):
        with suppress(OSError):
            path.unlink()


def _stamp() -> dict[str, tuple[int, int]]:
    """几张表的文件现在的样子。和读进来时不同，就是被删掉或者写坏了，要重新下载。"""
    found = {}
    for name in TABLES:
        with suppress(FileNotFoundError):
            info = (GACHA_DATA_PATH / name).stat()
            found[name] = info.st_mtime_ns, info.st_size
    return found


# ── 数据 ───────────────────────────────────────────────────────


class ArkTables:
    """大家都读 gacha_table_data 这一份。更新时整份换成新的，不改里面的内容。"""

    def __init__(self) -> None:
        self.version: str | None = None  # 六张表的版本；还没读进来时为 None
        self.gacha_table: list[GachaTable] = []
        self.gacha_details: list[GachaDetails] = []
        self._rules = PoolRules([], [])
        self.operator_catalog = OperatorCatalog()
        self._version_path = DATA_DIR / "version"
        self._details_path = DATA_DIR / "gacha_details.json"
        self._profiles_path = DATA_DIR / "operator_metadata.json"
        self._profiles: dict[str, OperatorProfile] = {}
        self._operators = OperatorCatalog()  # 只有数据表里的内容，还没补上 PRTS 的资料：资料每天更新，不必每次重读几张大表
        self._loaded: dict[str, tuple[int, int]] = {}

    @property
    def rules(self) -> PoolRules:
        if self._rules.pools is not self.gacha_table or self._rules.details is not self.gacha_details:
            self._rules = PoolRules(self.gacha_table, self.gacha_details)
        return self._rules

    def problems(self) -> set[str]:
        """新的职业和位置由资料库同步时去说（plugins/arknights_wiki），这里不重复。"""
        top = self.operator_catalog.top_stars
        return self.rules.problems | ({UNKNOWN_STARS.format(top)} if top > 6 else set())

    def load_local(self) -> bool:
        """启动时读磁盘上的数据，六张表要么全用、要么全不用。缺了什么或坏了什么时返回 False：要先联网补上。
        卡池详情可有可无，没有就等启动后的检查去取。"""
        _remove_leftovers()
        try:
            self._profiles = self._read_profiles()
        except BROKEN as e:
            logger.warning(f"Arknights operator profiles not usable: {type(e).__name__}")
        self._read_details()
        version = ""
        with suppress(OSError, ValueError):  # 版本号读不出来，几张表还是好的
            version = self._version_path.read_text("utf-8").strip()
        try:
            tables = {name: _read(GACHA_DATA_PATH / name) for name in TABLES}
            self._use(_pools(tables[POOL_TABLE]), _operators(tables), version or None)
        except BROKEN as e:
            logger.warning(f"Arknights game tables not usable: {type(e).__name__}")
            return False
        return bool(version and self._profiles)

    def _read_profiles(self) -> dict[str, OperatorProfile]:
        return {row["char_id"]: OperatorProfile(row.get("profession", ""), row.get("position", ""),
                                                row["gender"], frozenset(row["races"]))
                for row in _read(self._profiles_path)["operators"]}

    def _read_details(self) -> None:
        try:
            self.gacha_details = self._parse_gacha_details(_read(self._details_path))
        except BROKEN as e:
            logger.warning(f"Arknights pool details not usable: {type(e).__name__}")

    def _use(self, pools: list[GachaTable], operators: OperatorCatalog, version: str | None) -> None:
        self.gacha_table, self.version, self._loaded = pools, version, _stamp()
        self._operators, self.operator_catalog = operators, _catalog(operators, self._profiles)

    def load_operator_catalog(self) -> OperatorCatalog:
        """启动时六张表没能一起读进来、又没连上网时，单独读图鉴要用的那几张：也许只有卡池表坏了。"""
        try:
            operators = _operators({name: _read(GACHA_DATA_PATH / name) for name in OPERATOR_TABLES})
            catalog = _catalog(operators, self._profiles)
        except BROKEN as e:
            logger.warning(f"Arknights operator tables not usable: {type(e).__name__}")
            raise RequestException(CATALOG_FAILED) from e
        self._operators, self.operator_catalog = operators, catalog
        return catalog

    def is_current(self, version: str) -> bool:
        return version == self.version and _stamp() == self._loaded

    @property
    def has_profiles(self) -> bool:
        return bool(self._profiles)

    # 下面三个收下载来的新数据，检查合格才写进磁盘、换进内存，文件有变化时返回 True；不合格或者写不进时抛 BROKEN 里的错误

    def replace_tables(self, tables: dict[str, Table], version: str) -> bool:
        pools, operators = _pools(tables[POOL_TABLE]), _operators(tables)
        files = {GACHA_DATA_PATH / name: _json_bytes(table) for name, table in tables.items()}
        # 版本号最后换：前面几张没换完就断电的话，下次启动还会再下载
        changed = _replace_files(files | {self._version_path: version.encode()})
        self._use(pools, operators, version)
        return changed

    def replace_profiles(self, rows: list[Table]) -> bool:
        """rows 是 PRTS 查询结果的各行。认得的干员太少说明结果不全。"""
        profiles = {row["char_id"].strip(): OperatorProfile(
            _text(row, "profession").strip(), _text(row, "position").strip(),
            _gender(row.get("gender") or ""), _races(row.get("race") or ""),
        ) for row in rows}
        if len(profiles) < len(rows) or "" in profiles:
            raise ValueError("operators without an id or listed twice")
        known = sum(entry.char_id in profiles for entry in self._operators.entries)
        if known < max(1, int(len(self._operators.entries) * COVERAGE)):
            raise ValueError(f"only {known} of {len(self._operators.entries)} operators")
        stored = None
        with suppress(*BROKEN):  # 和磁盘上的比，不和内存里的比：文件丢了、写坏了也要补上
            stored = self._read_profiles()
        if changed := profiles != stored:  # 比内容，不比文件：查询没有指定先后，只是先后变了不算有变化
            _replace_files({self._profiles_path: _json_bytes({"operators": [
                {"char_id": char_id, "profession": profile.profession, "position": profile.position,
                 "gender": profile.gender, "races": sorted(profile.races)} for char_id, profile in profiles.items()]})})
        self._profiles, self.operator_catalog = profiles, _catalog(self._operators, profiles)
        return changed

    @staticmethod
    def _parse_gacha_details(raw: Table) -> list[GachaDetails]:
        rows = raw.get("gachaPoolClient")
        if not isinstance(rows, list) or not rows:
            raise ValueError("no pool details")
        return [GachaDetails(**row) for row in rows]

    def replace_details(self, raw: Table) -> bool:
        details = self._parse_gacha_details(raw)
        changed = _replace_files({self._details_path: _json_bytes(raw)})
        self.gacha_details = details
        return changed


gacha_table_data = ArkTables()
