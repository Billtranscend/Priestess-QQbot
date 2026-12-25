"""逐表收录 PRTS 资料，只保留卡片用的最终数值和说明。"""

from __future__ import annotations

import json
import re
import time
from contextlib import suppress
from decimal import ROUND_HALF_UP, Decimal

import httpx
from loguru import logger

from .costs import PARTS, build_costs
from .schemas import Module, Operator, Skill

BASE = "https://torappu.prts.wiki/"
EXCEL = BASE + "gamedata/latest/excel/"
SCHEMA = 4
AMIYA = "char_002_amiya"
PROFESSION = {
    "PIONEER": "先锋", "WARRIOR": "近卫", "TANK": "重装", "SNIPER": "狙击",
    "CASTER": "术师", "MEDIC": "医疗", "SUPPORT": "辅助", "SPECIAL": "特种",
}
POSITION = {"MELEE": "近战位", "RANGED": "远程位"}
STATS = {
    "maxHp": "生命上限", "atk": "攻击", "def": "防御", "magicResistance": "法术抗性",
    "respawnTime": "再部署时间", "cost": "部署费用", "blockCnt": "阻挡数", "baseAttackTime": "攻击间隔",
}
BONUS = {
    "max_hp": "生命上限", "atk": "攻击", "def": "防御", "magic_resistance": "法术抗性",
    "respawn_time": "再部署时间", "cost": "部署费用", "block_cnt": "阻挡数", "attack_speed": "攻击速度",
}
RECOVERY = {
    "INCREASE_WITH_TIME": "自动回复", "INCREASE_WHEN_ATTACK": "攻击回复",
    "INCREASE_WHEN_TAKEN_DAMAGE": "受击回复", 8: "被动",
}
TRIGGER = {"MANUAL": "手动触发", "AUTO": "自动触发", "PASSIVE": "被动"}
MASTERY = "专精三"
LEVEL_SEVEN = "等级 7"
PHASES = ("精英零", "精英一", "精英二")
INITIAL = "初始"
LEVEL = "{level} 级"
TALENT_LEVEL = " {level} 级"
TRAIT_ADD = "特性追加"
TRAIT_UPDATE = "特性更新"
TALENT = "天赋"
PLACEHOLDER = re.compile(r"{(-?)([^{}:]+)(?::([^}]+))?}")


def version_label(manifest: str) -> str:
    """版本文件有好几行，给人看的只要最后一行的版本号。"""
    return manifest.splitlines()[-1].removeprefix("VersionControl:") if manifest else ""


class Tables(dict):
    """下载时按键临时取表，不缓存整表；离线构建可直接传普通字典。"""

    def __init__(self, client: httpx.Client, seconds: float) -> None:
        super().__init__()
        self.client = client
        self.deadline = time.monotonic() + seconds

    def fetch(self, name: str) -> bytes:
        """边收边看整次同步的期限：httpx 的超时只管两次收到数据之间，而线程从外面停不下来。"""
        body = bytearray()
        with self.client.stream("GET", EXCEL + name) as response:
            response.raise_for_status()
            for chunk in response.iter_bytes():
                if time.monotonic() > self.deadline:
                    raise TimeoutError
                body += chunk
        return bytes(body)

    def __missing__(self, key: str) -> dict:
        return json.loads(self.fetch(f"{key}.json"))


def describe(text: str, row: dict) -> str:
    """按游戏格式代入数值，键不区分大小写，负号作用于原值。"""
    values = {v["key"].lower(): v["value"] for v in row.get("blackboard") or []}
    values.setdefault("duration", row.get("duration"))

    def replace(match: re.Match[str]) -> str:
        sign, key, fmt = match.groups()
        value = Decimal(str(values[key.lower()]))
        if sign:
            value = -value
        if not fmt:
            return format(value.normalize(), "f")
        percent = fmt.endswith("%")
        places = len(fmt.rstrip("%").partition(".")[2])
        scaled = value * 100 if percent else value
        number = scaled.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)
        return str(number) + ("%" if percent else "")

    return PLACEHOLDER.sub(replace, text or "").replace("\\n", "\n")


def _unlock(row: dict) -> tuple[str, int]:
    cond = row["unlockCondition"]
    return cond["phase"], cond["level"]


def _talents(groups: list[dict]) -> list[dict]:
    result = []
    for group in groups:
        rows = [r for r in group["candidates"] or [] if not r["isHideTalent"] and r["description"]]
        if not (base := [r for r in rows if r["requiredPotentialRank"] == 0]):
            continue
        best = max(base, key=_unlock)
        phase, level = _unlock(best)
        unlock = PHASES[int(phase[-1])]
        if level > 1:
            unlock += TALENT_LEVEL.format(level=level)
        talent = {"name": best["name"], "text": describe(best["description"], best), "phase": unlock}
        higher = [r for r in rows if r["requiredPotentialRank"] and _unlock(r) >= _unlock(best)]
        if higher:
            enhanced = max(higher, key=lambda r: (_unlock(r), r["requiredPotentialRank"]))
            talent.update(potential=enhanced["requiredPotentialRank"] + 1,
                          enhanced=describe(enhanced["description"], enhanced))
        result.append(talent)
    return result


def _operator(cid: str, op: Operator, patch: bool) -> dict:
    phase = op.phases[-1]
    base = phase["attributesKeyFrames"][-1]["data"]
    bonus = op.favorKeyFrames[-1]["data"]
    stats = {k: base[k] + (bonus[k] if k in ("maxHp", "atk", "def") else 0) for k in STATS}
    profession = PROFESSION[op.profession]
    trait = max(op.trait["candidates"], key=_unlock) if op.trait else {}
    return {
        "id": cid, "owner": AMIYA if patch else cid, "eng": op.appellation,
        "name": f"{op.name}({profession})" if patch else op.name, "rarity": int(op.rarity[-1]),
        "profession": profession, "icon": op.profession.lower(), "branch": op.subProfessionId,
        "position": POSITION[op.position], "tags": op.tagList or [], "obtain": op.itemObtainApproach or "",
        "team": [op.nationId, op.groupId, op.teamId], "displayNumber": op.displayNumber,
        "maxPhase": len(op.phases) - 1, "maxPotentialLevel": op.maxPotentialLevel,
        "trait": describe(trait.get("overrideDescripton") or op.description, trait),
        "stats": stats, "maxLevel": phase["maxLevel"], "range": phase["rangeId"],
        "talents": _talents(op.talents or []), "skills": [s["skillId"] for s in op.skills],
        "modules": [], "potentials": [r["description"] for r in op.potentialRanks],
    }


def _skill(sid: str, skill: Skill) -> dict:
    last = skill.levels[-1]
    sp = last["spData"]
    return {
        "id": sid, "icon": skill.iconId or sid, "name": last["name"],
        "level": MASTERY if len(skill.levels) > 7 else LEVEL_SEVEN,
        "recovery": RECOVERY[sp["spType"]], "trigger": TRIGGER[last["skillType"]],
        "initial": sp["initSp"], "cost": sp["spCost"], "duration": last["duration"],
        "text": describe(last["description"], last),
    }


def _modules(ops: dict, table: dict) -> None:
    for op in ops.values():
        op["branch"] = table["subProfDict"][op["branch"]]["subProfessionName"]
    for mid, raw in table["equipDict"].items():
        if raw["typeIcon"] == "original":
            continue
        mod = Module.model_validate(raw)
        if op := ops.get(mod.tmplId or mod.charId):
            op["modules"].append({"id": mid, "icon": mod.typeIcon, "type": mod.typeIcon.upper(),
                                  "name": mod.uniEquipName})


def _changes(parts: list[dict]) -> list[dict]:
    changes = []
    for part in parts:
        traits = part["overrideTraitDataBundle"]["candidates"]
        if traits:
            row = traits[-1]
            extra = row.get("additionalDescription")
            if text := extra or row.get("overrideDescripton"):
                changes.append({"label": TRAIT_ADD if extra else TRAIT_UPDATE, "text": describe(text, row)})
        talents = [r for r in part["addOrOverrideTalentDataBundle"]["candidates"] or []
                   if r.get("upgradeDescription") and not r.get("isHideTalent")]
        if talents:
            row = max(talents, key=lambda r: (_unlock(r), -r["requiredPotentialRank"]))
            label = f'{TALENT} · {row["name"]}' if row.get("name") else TALENT
            changes.append({"label": label, "text": describe(row["upgradeDescription"], row)})
    return changes


def _effects(ops: dict, table: dict) -> None:
    for op in ops.values():
        for mod in op["modules"]:
            phase = next(p for p in table[mod["id"]]["phases"] if p["equipLevel"] == 3)
            mod.update(
                bonus={BONUS[v["key"]]: v["value"] for v in phase["attributeBlackboard"]},
                changes=_changes(phase["parts"]),
            )


def _logistics(ops: dict, table: dict) -> None:
    for op in ops.values():
        op["logistics"] = []
        for slot in table["chars"].get(op["owner"], {}).get("buffChar", []):
            if not slot["buffData"]:
                continue
            best = slot["buffData"][-1]
            buff = table["buffs"][best["buffId"]]
            cond = best["cond"]
            phase = int(cond["phase"][-1])
            unlock = PHASES[phase] if phase else INITIAL if cond["level"] <= 1 else LEVEL.format(level=cond["level"])
            op["logistics"].append({
                "unlock": unlock,
                "room": table["rooms"][buff["roomType"]]["name"],
                "name": buff["buffName"], "text": describe(buff["description"], buff),
            })


def _skills(ops: dict, table: dict) -> None:
    for op in ops.values():
        op["skills"] = [_skill(sid, Skill.model_validate(table[sid])) for sid in op["skills"]]


def _ranges(ops: dict, table: dict) -> None:
    for op in ops.values():
        op["range"] = [[g["row"], g["col"]] for g in table[op["range"]]["grids"]]


def training_costs(kept: dict[str, dict]) -> dict:
    """养成折合的理智（costs.py）。只有养成统计用：材料表换了写法就空着，不能因此拦下整份资料库。"""
    try:
        return build_costs(kept.__getitem__)
    except (LookupError, TypeError, ValueError, AttributeError) as e:
        logger.warning(f"Arknights wiki: training costs not built ({type(e).__name__}: {str(e)[:120]})")
        return {}


def build_index(tables: dict) -> dict:
    """每个步骤只持有当前一张表，先用占位的编号，后续各表补全。"""
    kept: dict[str, dict] = {}

    def table(name: str) -> dict:
        """取一张表，折算理智要的几项顺手留下：整表不留着，以后再取就得重新下载。"""
        whole = tables[name]
        with suppress(LookupError, TypeError, AttributeError):  # 换了写法：折算时缺了这一张，就算不出来
            kept[name] = PARTS[name](whole)
        return whole

    ops = {cid: _operator(cid, Operator.model_validate(row), False)
           for cid, row in table("character_table").items()
           if row["profession"] not in ("TOKEN", "TRAP") and not row["isNotObtainable"]}
    ops.update({cid: _operator(cid, Operator.model_validate(row), True)
                for cid, row in table("char_patch_table")["patchChars"].items()})
    _skills(ops, tables["skill_table"])
    _modules(ops, table("uniequip_table"))
    _effects(ops, tables["battle_equip_table"])
    _ranges(ops, tables["range_table"])
    _logistics(ops, table("building_data"))
    teams = {k: v["powerName"] for k, v in tables["handbook_team_table"].items()}
    for op in ops.values():
        op["team"] = " / ".join(teams[k] for k in op["team"] if k in teams)
    styles = table("gamedata_const")["richTextStyles"]
    colors = {k: m[1] if (m := re.search(r"color=(#[0-9a-fA-F]{6,8})", v)) else "" for k, v in styles.items()}
    return {"schema": SCHEMA, "operators": ops, "colors": colors, "training_costs": training_costs(kept)}
