"""已绑定群友的干员配装，用于图鉴卡片上的使用统计。

游戏里没有推荐装备表，所以卡片展示群友实际在用的配装。
每天的采集（echoes.EchoStore.collect）还会读取每位群友的森空岛名片，对等级穿得上最高档装备（min_level）的干员
记下潜能、身上的四件装备、所属套装，以及每件装备三个词条各精锻了几次。只展示汇总结果。每个套装展示
群友最常穿的整套配装（四件一起穿的组合，所以确实有人这么穿；按部位各取最常见的话，可能拼出一套没人穿的配装），
以及这几件装备上每个词条的平均精锻次数。
6 星干员按潜能分组展示（POTENTIAL_GROUPS：低潜能的群友常把一个套装凑满四件，
高潜能的会换掉一件来换更好的主属性），每组取最常用的套装；其他干员潜能大多本来就满了，按最常用的
TOP_SETS 个套装展示。两种都在这里算好，由图鉴卡片按稀有度挑选。
同一张名片还列出角色拥有的所有干员，记下名字：/zmd开盒 未拥有 靠它认出活动送的干员已经实装，不进卡池的武器看有没有人拿着。
"""

from __future__ import annotations

import math
import threading
from collections import Counter
from collections.abc import Callable
from pathlib import Path

from plugins import members_file

CARD_URL = "https://zonai.skland.com/web/v1/game/endfield/card/detail"
SLOTS = ("bodyEquip", "armEquip", "firstAccessory", "secondAccessory")
SLOT_LABELS = ("护甲", "护手", "配件")  # 两个配件槽可以互换：按一对计数
MIN_LEVEL = 70  # 以前存的配装文件没写是从几级算起的，那时是这个数
SET_PIECES = 3  # 激活套装效果所需件数，资料库里没有这一套时用
MIN_SAMPLE = 3  # 配装数少于这个就没有参考意义
TOP_SETS = 3  # 每个干员列出的套装数，最常用的在前
TOP_WEAPONS = 3  # 每个干员列出的武器数
REFINE_SLOTS = 3  # 每件装备的词条数；每个词条精锻 0-3 次
BUILD_SCHEMA = 7  # 2：每件装备的精锻等级，3–5：每个角色的持有名单，6：只留默认角色有哪些干员，7：拿着的武器
POTENTIAL_GROUPS = (("0-3 潜", 0, 3), ("4 潜以上", 4, math.inf))  # （标签，最低潜能，最高潜能）


def _equip_sets() -> list[dict]:
    from plugins import endfield_wiki  # 用到时再取：不依赖插件的加载顺序

    return [row for row in ((endfield_wiki._index() or {}).get("equip_sets") or {}).values() if not row.get("loose")]


def min_level() -> int:
    """统计从几级的干员算起：最高档装备几级能穿。等级更低的还穿着过渡装备。图上写的「Lv… 以上」也是这个数。"""
    from plugins import endfield_wiki
    from plugins.endfield_wiki.facts import limits

    return limits(endfield_wiki._index()).gear_level


def extract(detail: dict) -> dict[str, dict]:
    """从名片的 `detail` 得到 干员名 -> {"pot", "weapon": 武器名, "equips": [每个部位为 [装备, 套装, [精锻等级 x3]] 或 None]}。"""
    chars: dict[str, dict] = {}
    lowest = min_level()
    for char in detail.get("chars") or []:
        name, level = (char.get("charData") or {}).get("name"), int(char.get("level") or 0)
        if not name or level < lowest:
            continue
        equips = []
        for slot in SLOTS:
            equip = char.get(slot) or {}
            data, enhance = equip.get("equipData") or {}, equip.get("enhance") or {}
            refine = [int(enhance.get(str(index)) or 0) for index in range(1, REFINE_SLOTS + 1)]
            equips.append([data["name"], (data.get("suit") or {}).get("name") or "", refine] if data.get("name") else None)
        if any(equips):
            weapon = ((char.get("weapon") or {}).get("weaponData") or {}).get("name") or ""
            chars[name] = {"pot": int(char.get("potentialLevel") or 0), "weapon": weapon, "equips": equips}
    return chars


def owned(detail: dict) -> list[str]:
    """名片 `detail` 上所有干员（不限等级）的名字。"""
    return sorted({name for char in detail.get("chars") or [] if (name := (char.get("charData") or {}).get("name"))})


def held(members: dict, exclude: set[int] = frozenset()) -> set[str]:
    """至少有一个人拥有的干员。"""
    return {name for owner, member in members.items() if owner not in exclude for name in member.get("owned") or []}


def wielded(members: dict, exclude: set[int] = frozenset()) -> set[str]:
    """至少有一个人给干员装着的武器。"""
    return {weapon for owner, member in members.items() if owner not in exclude
            for build in (member.get("chars") or {}).values() if (weapon := build.get("weapon"))}


def weapons(members: dict, exclude: set[int] = frozenset()) -> dict[str, dict]:
    """干员 -> {"n": 给他装着武器的人数, "top": [(武器, 人数)，最多的 TOP_WEAPONS 把]}；不到 MIN_SAMPLE 人的不算。"""
    carried: dict[str, Counter] = {}
    for owner, member in members.items():
        if owner not in exclude:
            for name, build in (member.get("chars") or {}).items():
                if weapon := build.get("weapon"):
                    carried.setdefault(name, Counter())[weapon] += 1
    return {name: {"n": counts.total(), "top": counts.most_common(TOP_WEAPONS)}
            for name, counts in carried.items() if counts.total() >= MIN_SAMPLE}


def _set_block(rows: list[tuple], suit: str, out_of: int) -> dict:
    """`rows`（潜能, 套装, 配装, 装备）中套装 `suit` 最常见的整套配装：{"set", "set_count", "n": out_of, "count", "pieces"}。"""
    in_set = [row for row in rows if row[1] == suit]
    loadouts = Counter(row[2] for row in in_set)
    # 穿的人最多的；并列时取装备件数更多的配装
    loadout, count = max(loadouts.items(), key=lambda item: (item[1], sum(bool(n) for n in (item[0][0], item[0][1], *item[0][2]))))
    refines: dict[str, list[list[int]]] = {}
    for row in in_set:
        if row[2] == loadout:
            for equip in row[3]:
                if equip:
                    refines.setdefault(equip[0], []).append(equip[2])
    pieces = []
    for slot, piece in ((SLOT_LABELS[0], loadout[0]), (SLOT_LABELS[1], loadout[1]), *((SLOT_LABELS[2], n) for n in loadout[2])):
        if piece:
            worn = refines.get(piece) or []
            average = [round(sum(levels[i] for levels in worn) / len(worn), 1) for i in range(REFINE_SLOTS)] if worn else None
            pieces.append({"slot": slot, "name": piece, "refine": average})
    return {"set": suit, "set_count": len(in_set), "n": out_of, "count": count, "pieces": pieces}


def aggregate(members: dict, exclude: set[int] = frozenset()) -> dict:
    """对激活了套装效果的配装做统计：{"operators": {name: {n, builds, by_potential}}, "sets": {name: {n, operators}}}，
    再加上 "weapons"（见 weapons()）。

    `builds`：该干员全部 `n` 份配装中最常用的 TOP_SETS 个套装，每个是一个 _set_block。
    `by_potential`：POTENTIAL_GROUPS 每组一项，{"group", "n": 该组配装数}，组内有配装时再加上
    最常用套装的 _set_block。
    """
    needed = {row["name"]: row["count"] for row in _equip_sets()}  # 套装 -> 几件生效
    rows_of: dict[str, list[tuple]] = {}  # 干员 -> [(潜能, 套装, 配装, 装备)]
    by_set: dict[str, Counter] = {}
    for owner, member in members.items():
        if owner in exclude:
            continue
        for name, build in (member.get("chars") or {}).items():
            suits = Counter(e[1] for e in build["equips"] if e and e[1])
            active = next((s for s, count in suits.most_common(1) if count >= needed.get(s, SET_PIECES)), None)
            if active is None:
                continue
            by_set.setdefault(active, Counter())[name] += 1
            names = [equip[0] if equip else "" for equip in build["equips"]]
            loadout = (names[0], names[1], tuple(sorted(n for n in names[2:] if n)))
            rows_of.setdefault(name, []).append((int(build["pot"]), active, loadout, build["equips"]))
    operators = {}
    for name, rows in rows_of.items():
        top = [_set_block(rows, suit, len(rows)) for suit, _ in Counter(row[1] for row in rows).most_common(TOP_SETS)]
        groups = []
        for label, low, high in POTENTIAL_GROUPS:
            group = [row for row in rows if low <= row[0] <= high]
            block = {"group": label, "n": len(group)}
            if group:
                block.update(_set_block(group, Counter(row[1] for row in group).most_common(1)[0][0], len(group)))
            groups.append(block)
        operators[name] = {"n": len(rows), "builds": top, "by_potential": groups}
    sets = {
        name: {"n": sum(counter.values()), "operators": [(op, count, len(rows_of[op])) for op, count in counter.most_common(8)]}
        for name, counter in by_set.items()
    }
    return {"operators": operators, "sets": sets, "weapons": weapons(members, exclude)}


def wearers(members: dict, names: set[str], exclude: set[int] = frozenset()) -> dict:
    """至少穿了 `names` 中一件的配装：{"n", "operators": [(干员, 穿着的份数, 该干员全部配装数)]}。

    用于不属于任何套装的散件，它们不在 aggregate() 的套装统计里。
    """
    wearing, totals = Counter(), Counter()
    for owner, member in members.items():
        if owner in exclude:
            continue
        for name, build in (member.get("chars") or {}).items():
            totals[name] += 1
            wearing[name] += any(e and e[0] in names for e in build["equips"])
    wearing = +wearing
    return {"n": sum(wearing.values()), "operators": [(op, count, totals[op]) for op, count in wearing.most_common(8)]}


class BuildStore:
    def __init__(self, data_file: Path) -> None:
        self.data_file = data_file
        self._summed: dict[Callable, tuple] = {}
        self._summing = threading.Lock()  # 几张卡同时要时，只算一遍

    def load(self) -> dict:
        try:
            return members_file.read(self.data_file)
        except (OSError, ValueError):
            return {"members": {}}

    def current(self, data: dict | None = None) -> bool:
        """采集时复用已加载的快照，启动后检查时才单独读文件。游戏出了更高一档的装备，也要所有人重读。"""
        if data is None:
            data = members_file.head(self.data_file) or self.load()
        return data.get("schema") == BUILD_SCHEMA and data.get("min_level", MIN_LEVEL) == min_level()

    @staticmethod
    def snapshot(members: dict) -> dict:
        return {"schema": BUILD_SCHEMA, "min_level": min_level(), "members": members}

    def save(self, members: dict) -> None:
        self._write(self.snapshot(members))

    def _write(self, data: dict) -> None:
        members_file.prepare(self.data_file, data).replace(self.data_file)

    def forget(self, owners: set[int]) -> int:
        """删掉这些成员的配装（封禁）；返回删了几个。调用方持有 EchoStore.builds_lock。"""
        if not members_file.holds(self.data_file, owners):
            return 0
        data = self.load()
        gone = [owner for owner in owners if data["members"].pop(owner, None) is not None]
        if gone:
            self._write(data)  # 版本号照旧：其余的人没有重读过
        return len(gone)

    def wearers(self, names: set[str], exclude: set[int] = frozenset()) -> dict:
        return wearers(self.load().get("members") or {}, names, exclude)

    def held(self, exclude: set[int] = frozenset()) -> set[str]:
        return self._sum(held, exclude)

    def wielded(self, exclude: set[int] = frozenset()) -> set[str]:
        return self._sum(wielded, exclude)

    def stats(self, exclude: set[int] = frozenset()) -> dict:
        return self._sum(aggregate, exclude)

    def _sum[T](self, compute: Callable[[dict, set[int]], T], exclude: set[int]) -> T:
        """汇总结果；文件或退出名单变化时重新计算。"""
        try:
            key = self.data_file.stat().st_mtime, frozenset(exclude)
        except OSError:
            return compute({}, exclude)
        with self._summing:
            if self._summed.get(compute, (None,))[0] != key:
                self._summed[compute] = key, compute(self.load().get("members") or {}, exclude)
            return self._summed[compute][1]
