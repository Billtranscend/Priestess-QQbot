"""明日方舟的游戏数据：干员图鉴、卡池表和卡池详情。

改自 nonebot-plugin-skland 的 data_source.py 和 schemas/arknights/game_data.py（MIT，见 THIRD_PARTY_NOTICES）。

六张数据表来自 GitHub 上的 yuanyan3060/ArknightsGameResource；干员的分支名、性别和种族来自 PRTS Wiki，表里没有或者
只夹在档案文字里；卡池详情（UP 是谁）来自 weedy.prts.wiki。
这里管存在本地的那份：读进来，新数据检查合格才替换。什么时候更新、从哪里下载在 skland_resource_resilience。
这是普通模块（不是插件）。
"""

from __future__ import annotations

import json
import os
import re
import time
from contextlib import suppress
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any

from nonebot import logger
from pydantic import BaseModel

from plugins.skland.config import DATA_DIR, GACHA_DATA_PATH
from plugins.skland.errors import RequestException

CATALOG_FAILED = "加载干员目录失败，请尝试同步游戏数据: {}"
POOL_TABLE = "gacha_table.json"
OPERATOR_TABLES = ("character_table.json", "char_patch_table.json", "uniequip_table.json", "handbook_info_table.json",
                   "handbook_team_table.json")
TABLES = (POOL_TABLE, *OPERATOR_TABLES)
PARTS = {  # 图鉴要用的这几部分都得是字典，不是就说明表换了结构
    "char_patch_table.json": ("patchChars", "infos"),
    "uniequip_table.json": ("charEquip", "equipDict"),
    "handbook_info_table.json": ("handbookDict",),
}
PROFESSION_NAMES = {"PIONEER": "先锋", "WARRIOR": "近卫", "TANK": "重装", "SNIPER": "狙击",
                    "CASTER": "术师", "MEDIC": "医疗", "SUPPORT": "辅助", "SPECIAL": "特种"}
POSITION_NAMES = {"MELEE": "近战位", "RANGED": "远程位"}
PROFILE_FIELD = re.compile(r"【(性别|种族)】([^\r\n]+)")
COVERAGE = 0.75  # PRTS 的资料至少要认得图鉴里这么多的干员，少了就是查询结果不全
BROKEN = (OSError, ValueError, TypeError, KeyError, AttributeError)  # 文件读写不了，或者内容和预期的不一样

Table = dict[str, Any]


# ── 卡池 ───────────────────────────────────────────────────────


class GachaTable(BaseModel):
    """卡池表的一行。"""

    gachaPoolId: str
    gachaPoolName: str
    openTime: int
    endTime: int
    gachaRuleType: int


class PerChar(BaseModel):
    rarityRank: int
    charIdList: list[str]


class UpCharInfo(BaseModel):
    perCharList: list[PerChar]


class GachaDetailInfo(BaseModel):
    upCharInfo: UpCharInfo | None = None


class GachaDetail(BaseModel):
    detailInfo: GachaDetailInfo


class GachaDetails(BaseModel):
    """一个卡池的 UP 干员，分星级列出；没有固定 UP 的卡池没有 upCharInfo。"""

    gachaPoolDetail: GachaDetail
    gachaPoolId: str


def _pools(table: Table) -> list[GachaTable]:
    rows = table.get("gachaPoolClient")
    if not isinstance(rows, list) or not rows:
        raise ValueError("no pools")
    return [GachaTable(**row) for row in rows]


# ── 干员图鉴 ───────────────────────────────────────────────────


class OperatorCatalogModule(BaseModel):
    id: str
    type_icon: str


class OperatorCatalogEntry(BaseModel):
    """图鉴里的一名干员；升变后的阿米娅各算一名。"""

    char_id: str
    name: str
    appellation: str
    profession: str
    rarity: int  # 从 0 算起
    sort_id: int  # 实装的先后，越大越新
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

    @classmethod
    def fallback(cls, char_id: str) -> OperatorCatalogEntry:
        """成员已经有、图鉴还没收录的干员，只知道编号。"""
        return cls(char_id=char_id, name=char_id, appellation="", profession="", rarity=5, sort_id=-1)


Operators = tuple[OperatorCatalogEntry, ...]


@dataclass(frozen=True)
class OperatorCatalog:
    """全部干员，新实装的在前。"""

    entries: Operators = ()

    @cached_property
    def by_id(self) -> dict[str, OperatorCatalogEntry]:
        return {entry.char_id: entry for entry in self.entries}


@dataclass(frozen=True, slots=True)
class OperatorProfile:
    """PRTS 上一名干员的资料。"""

    branch_name: str = ""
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
    return tuple(OperatorCatalogModule(id=key, type_icon=row.get("typeIcon") or "original")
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


def _operators(tables: dict[str, Table]) -> Operators:
    """数据表里成员能拿到的干员，按表里的先后。表里没有分支的中文名，先空着。"""
    _check(tables)
    patches, teams = tables["char_patch_table.json"], tables["handbook_team_table.json"]
    handbook = tables["handbook_info_table.json"]["handbookDict"]
    order = {char_id: index for index, char_id in enumerate(handbook)}
    # 升变后的形态有自己的编号，档案和实装先后都记在本人名下
    owners = {form: char_id for char_id, info in patches["infos"].items() for form in info.get("tmplIds") or ()}
    obtainable = {char_id: row for char_id, row in tables["character_table.json"].items()
                  if char_id.startswith("char_") and not row.get("isNotObtainable")}
    entries = []
    for char_id, row in (obtainable | patches["patchChars"]).items():
        profession, position = PROFESSION_NAMES.get(_text(row, "profession")), _text(row, "position")
        if profession is None or row.get("rarity") not in range(6):
            continue
        owner, power_ids = owners.get(char_id, char_id), _power_ids(row)
        written = _handbook_profile(handbook.get(owner) or {})
        entries.append(OperatorCatalogEntry(
            char_id=char_id, name=_text(row, "name") or char_id, appellation=_text(row, "appellation"),
            profession=profession, rarity=row["rarity"], sort_id=order.get(owner, -1),
            sub_profession_id=_text(row, "subProfessionId"),
            position=POSITION_NAMES.get(position, position), power_ids=power_ids,
            powers=frozenset((teams.get(power) or {}).get("powerName") or power for power in power_ids),
            gender=_gender(written.get("性别", "")), races=_races(written.get("种族", "")),
            tags=frozenset(row.get("tagList") or ()),
            skill_ids=tuple(skill["skillId"] for skill in row.get("skills") or () if skill.get("skillId")),
            modules=_modules(char_id, tables["uniequip_table.json"]),
        ))
    if not entries:
        raise ValueError("no operators")
    return tuple(entries)


def _branch_names(operators: Operators, profiles: dict[str, OperatorProfile]) -> dict[str, list[str]]:
    """分支编号 -> PRTS 上的叫法，正常只有一种。"""
    names: dict[str, list[str]] = {}
    for entry in operators:
        name = profiles.get(entry.char_id, NO_PROFILE).branch_name
        if name and entry.sub_profession_id and name not in names.setdefault(entry.sub_profession_id, []):
            names[entry.sub_profession_id].append(name)
    return names


def _catalog(operators: Operators, profiles: dict[str, OperatorProfile]) -> OperatorCatalog:
    """补上 PRTS 的资料，新实装的排前面。PRTS 还没收录的干员：分支用同分支干员的叫法，性别和种族用档案里写的。"""
    names = _branch_names(operators, profiles)
    entries = []
    for entry in operators:
        profile, branch = profiles.get(entry.char_id, NO_PROFILE), entry.sub_profession_id
        entries.append(entry.model_copy(update={
            "sub_profession_name": profile.branch_name or next(iter(names.get(branch, ())), branch),
            "gender": profile.gender or entry.gender, "races": profile.races or entry.races,
        }))
    return OperatorCatalog(tuple(sorted(entries, key=lambda entry: (-entry.sort_id, entry.char_id))))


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
        self.operator_catalog = OperatorCatalog()
        self._version_path = DATA_DIR / "version"
        self._details_path = DATA_DIR / "gacha_details.json"
        self._profiles_path = DATA_DIR / "operator_metadata.json"
        self._profiles: dict[str, OperatorProfile] = {}
        self._operators: Operators = ()  # 只有数据表里的内容，还没补上 PRTS 的资料：资料每天更新，不必每次重读几张大表
        self._loaded: dict[str, tuple[int, int]] = {}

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
        return {row["char_id"]: OperatorProfile(row["branch_name"], row["gender"], frozenset(row["races"]))
                for row in _read(self._profiles_path)["operators"]}

    def _read_details(self) -> None:
        try:
            self.gacha_details = self._parse_gacha_details(_read(self._details_path))
        except BROKEN as e:
            logger.warning(f"Arknights pool details not usable: {type(e).__name__}")

    def _use(self, pools: list[GachaTable], operators: Operators, version: str | None) -> None:
        self.gacha_table, self.version, self._loaded = pools, version, _stamp()
        self._operators, self.operator_catalog = operators, _catalog(operators, self._profiles)

    def load_operator_catalog(self) -> OperatorCatalog:
        """启动时六张表没能一起读进来、又没连上网时，单独读图鉴要用的那几张：也许只有卡池表坏了。"""
        try:
            operators = _operators({name: _read(GACHA_DATA_PATH / name) for name in OPERATOR_TABLES})
            catalog = _catalog(operators, self._profiles)
        except BROKEN as e:
            raise RequestException(CATALOG_FAILED.format(type(e).__name__)) from e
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
        """rows 是 PRTS 查询结果的各行。认得的干员太少，或者同一个分支有两种叫法，都说明结果不对。"""
        profiles = {row["char_id"].strip(): OperatorProfile(
            (row.get("branch") or "").strip(), _gender(row.get("gender") or ""), _races(row.get("race") or ""),
        ) for row in rows}
        if len(profiles) < len(rows) or "" in profiles:
            raise ValueError("operators without an id or listed twice")
        known = sum(entry.char_id in profiles for entry in self._operators)
        if known < max(1, int(len(self._operators) * COVERAGE)):
            raise ValueError(f"only {known} of {len(self._operators)} operators")
        for branch, names in _branch_names(self._operators, profiles).items():
            if len(names) > 1:
                raise ValueError(f"branch {branch} is called {' and '.join(names)}")
        stored = None
        with suppress(*BROKEN):  # 和磁盘上的比，不和内存里的比：文件丢了、写坏了也要补上
            stored = self._read_profiles()
        if changed := profiles != stored:  # 文件里还记着取到的时间，写进去就总算是有变化
            _replace_files({self._profiles_path: _json_bytes({"fetched_at": int(time.time()), "operators": [
                {"char_id": char_id, "branch_name": profile.branch_name, "gender": profile.gender,
                 "races": sorted(profile.races)} for char_id, profile in profiles.items()]})})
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
