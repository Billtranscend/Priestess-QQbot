"""逐表收录 PRTS 资料，只保留卡片用的最终数值和说明。"""

from __future__ import annotations

import json
import re
import time
from contextlib import suppress
from decimal import ROUND_HALF_UP, Decimal

import httpx
from loguru import logger

from plugins.ark_tables import BADGE, POSITION_NAMES, PROFESSION_NAMES, module_type, numeral

from . import costs as prices
from .costs import PARTS, build_costs
from .schemas import CharMeta, DropMatrix, Module, Operator, Skill

BASE = "https://torappu.prts.wiki/"
EXCEL = BASE + "gamedata/latest/excel/"
SCHEMA = 6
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
MASTERY = "专精{}"
SKILL_LEVEL = "等级 {}"
PHASE = "精英{}"
BLUE_STALE = "明日方舟的蓝材料掉率不全或折算总价变化过大，养成统计沿用上次的单价。"
BLUE_ESTIMATE = "明日方舟的蓝材料掉率暂时不可用，养成统计先按加工站权重估价。"
NEW_PRICE = "明日方舟凭证区的{}标价从 {} 变为 {}，养成统计已使用新价格。"
NEW_STAGE = "明日方舟新增资源关 {}，请核对掉落数量。折合理智暂用已核对的关卡。"
NEW_MATERIAL = "明日方舟新增材料{}，还没有折合理智的价格，已按数量单列。"
UNRECOGNIZED = "明日方舟资料库里出现了不认识的{} {}（{}），请核对。"
INITIAL = "初始"
LEVEL = "{level} 级"
TALENT_LEVEL = " {level} 级"
TRAIT_ADD = "特性追加"
TRAIT_UPDATE = "特性更新"
TALENT = "天赋"
PLACEHOLDER = re.compile(r"{(-?)([^{}:]+)(?::([^}]+))?}")


def phase_name(phase: int) -> str:
    return PHASE.format(numeral(phase))


def version_label(manifest: str) -> str:
    """版本文件有好几行，给人看的只要最后一行的版本号。"""
    return manifest.splitlines()[-1].removeprefix("VersionControl:") if manifest else ""


class Tables(dict):
    """下载时按键临时取表，不缓存整表；离线构建可直接传普通字典。"""

    def __init__(self, client: httpx.Client, seconds: float) -> None:
        super().__init__()
        self.client = client
        self.previous: dict = {}
        self.deadline = time.monotonic() + seconds

    def fetch(self, name: str) -> bytes:
        """边收边看整次同步的期限：httpx 的超时只管两次收到数据之间，而线程从外面停不下来。"""
        body = bytearray()
        url = name if name.startswith("https://") else EXCEL + name
        with self.client.stream("GET", url) as response:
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
        unlock = phase_name(int(phase.rsplit("_", 1)[-1]))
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


def _label(labels: dict, key: str | int, kind: str, subject: str, warnings: dict[str, str]) -> str:
    if key not in labels:
        warnings.setdefault(f"{kind}/{key}", UNRECOGNIZED.format(kind, key, subject))
        return ""
    return labels[key]


def _operator(cid: str, op: Operator, owner: str, warnings: dict[str, str]) -> dict:
    phase = op.phases[-1]
    base = phase["attributesKeyFrames"][-1]["data"]
    bonus = op.favorKeyFrames[-1]["data"]
    stats = {k: base[k] + bonus.get(k, 0) for k in STATS}
    profession = _label(PROFESSION_NAMES, op.profession, "职业", op.name, warnings) or op.profession
    position = _label(POSITION_NAMES, op.position, "位置", op.name, warnings) or op.position
    trait = max(op.trait["candidates"], key=_unlock) if op.trait else {}
    return {
        "id": cid, "owner": owner, "eng": op.appellation,
        "name": f"{op.name}({profession})" if owner != cid else op.name,
        "rarity": int(op.rarity.rsplit("_", 1)[-1]),
        "profession": profession, "icon": op.profession.lower(), "branch": op.subProfessionId,
        "position": position, "tags": op.tagList or [], "obtain": op.itemObtainApproach or "",
        "team": [op.nationId, op.groupId, op.teamId], "displayNumber": op.displayNumber,
        "maxPhase": len(op.phases) - 1, "maxPotentialLevel": op.maxPotentialLevel,
        "trait": describe(trait.get("overrideDescripton") or op.description, trait),
        "stats": stats, "maxLevel": phase["maxLevel"], "range": phase["rangeId"],
        "talents": _talents(op.talents or []), "skills": [s["skillId"] for s in op.skills],
        "maxSkill": 1 + len(op.allSkillLvlup),
        "modules": [], "potentials": [r["description"] for r in op.potentialRanks],
    }


def _operators(characters: dict, labels: dict[str, str], warnings: dict[str, str]) -> dict:
    ops = {}
    for cid, row in characters.items():
        if not cid.startswith("char_") or row["isNotObtainable"] or row["profession"] in ("TOKEN", "TRAP"):
            continue
        op = Operator.model_validate(row)
        ops[cid] = _operator(cid, op, cid, warnings)
        # 潜能说明只有一条属性时才能把属性编号和中文名对应起来。
        for rank in op.potentialRanks:
            attrs = (rank.get("buff") or {}).get("attributes") or {}
            mods = attrs.get("attributeModifiers") or []
            if len(mods) != 1 or not (attr := mods[0].get("attributeType")):
                continue
            if match := re.fullmatch(r"(.+?)[+-][0-9.]+%?", rank["description"]):
                labels.setdefault(str(attr).lower(), match[1])
    return ops


def _forms(ops: dict, patch: dict, meta: CharMeta, warnings: dict[str, str]) -> None:
    """升变共用持有数据，异格只共用查找时的名字。"""
    for info in patch["infos"].values():
        owner = info["default"]
        if owner in ops:
            ops[owner]["hasForms"] = len(info["tmplIds"]) > 1
        for cid in info["tmplIds"]:
            if cid != owner:
                ops[cid] = _operator(cid, Operator.model_validate(patch["patchChars"][cid]), owner, warnings)
                ops[cid]["hasForms"] = True
                if owner in ops:
                    ops[cid]["original"] = ops[owner]["name"]
    for owner, group in meta.spCharGroups.items():
        if owner in ops:
            for cid in group:
                if cid != owner and cid in ops:
                    ops[cid]["original"] = ops[owner]["name"]


def _skill(sid: str, skill: Skill, base: int, warnings: dict[str, str]) -> dict:
    last = skill.levels[-1]
    sp = last["spData"]
    mastery = max(0, len(skill.levels) - base)
    return {
        "id": sid, "icon": skill.iconId or sid, "name": last["name"],
        "maxMastery": mastery,
        "level": MASTERY.format(numeral(mastery)) if mastery else SKILL_LEVEL.format(len(skill.levels)),
        "recovery": _label(RECOVERY, sp["spType"], "技力回复方式", last["name"], warnings),
        "trigger": _label(TRIGGER, last["skillType"], "技能触发方式", last["name"], warnings),
        "initial": sp["initSp"], "cost": sp["spCost"], "duration": last["duration"],
        "text": describe(last["description"], last),
    }


def _modules(ops: dict, table: dict) -> None:
    for op in ops.values():
        op["branch"] = table["subProfDict"].get(op["branch"], {}).get("subProfessionName") or op["branch"]
    for mid, raw in table["equipDict"].items():
        if raw["typeIcon"].casefold() == BADGE:
            continue
        mod = Module.model_validate(raw)
        if op := ops.get(mod.tmplId or mod.charId):
            op["modules"].append({"id": mid, "icon": mod.typeIcon, "type": module_type(mod.typeIcon),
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


def _effects(ops: dict, table: dict, labels: dict[str, str], warnings: dict[str, str]) -> None:
    for op in ops.values():
        for mod in op["modules"]:
            phase = max(table[mod["id"]]["phases"], key=lambda p: p["equipLevel"])
            mod.update(
                maxLevel=phase["equipLevel"],
                bonus={name: v["value"] for v in phase["attributeBlackboard"]
                       if (name := _label(labels, v["key"], "模组属性", op["name"], warnings))},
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
            phase = int(cond["phase"].rsplit("_", 1)[-1])
            unlock = phase_name(phase) if phase else INITIAL
            if not phase and cond["level"] > 1:
                unlock = LEVEL.format(level=cond["level"])
            op["logistics"].append({
                "unlock": unlock,
                "room": table["rooms"][buff["roomType"]]["name"],
                "name": buff["buffName"], "text": describe(buff["description"], buff),
            })


def _skills(ops: dict, table: dict, warnings: dict[str, str]) -> None:
    for op in ops.values():
        op["skills"] = [_skill(sid, Skill.model_validate(table[sid]), op["maxSkill"], warnings)
                        for sid in op["skills"]]


def _ranges(ops: dict, table: dict) -> None:
    for op in ops.values():
        op["range"] = [[g["row"], g["col"]] for g in table[op["range"]]["grids"]]


def training_costs(kept: dict[str, dict]) -> dict:
    """养成折合的理智（costs.py）。只有养成统计用：材料表换了写法就空着，不能因此拦下整份资料库。"""
    try:
        return build_costs(kept.__getitem__)
    except (LookupError, TypeError, ValueError, AttributeError, ArithmeticError) as e:
        logger.warning(f"Arknights wiki: training costs not built ({type(e).__name__})")
        return {}


def _supplement(tables: Tables, kept: dict, exp_items: dict, warnings: dict[str, str]) -> dict:
    """不同来源可能晚于游戏表更新。取不到完整的掉落量时沿用上次的关卡和数量。"""
    result = tables.previous.copy()
    stages, items = kept["stage_table"], kept["item_table"]
    latest = stages["latest"]
    try:
        given = prices.experience(tables.fetch(prices.STAGES), stages, exp_items)
        if given > 0:
            result["exp"] = [latest["wk_kc"], given]
    except (httpx.HTTPError, ValueError, LookupError, TypeError) as e:
        logger.warning(f"Arknights wiki experience drops unavailable: {type(e).__name__}")
    try:
        matrix = DropMatrix.model_validate_json(tables.fetch(prices.MATRIX))
    except (httpx.HTTPError, ValueError, LookupError, TypeError) as e:
        logger.warning(f"Arknights wiki drops unavailable: {type(e).__name__}")
        matrix = None
    if matrix is not None:
        try:
            result["books"] = [latest["wk_fly"], prices.book_yields(matrix, stages)]
        except (ValueError, LookupError, TypeError) as e:
            logger.warning(f"Arknights wiki book drops unavailable: {type(e).__name__}")
    try:
        old = result.get("shop", prices.ASKED)
        result["shop"] = prices.shop_prices(tables.fetch(prices.STORE), items)
        for key, value in result["shop"].items():
            if value != old[key]:
                warnings[f"{key}/{value}"] = NEW_PRICE.format(items[key]["name"], old[key], value)
    except (httpx.HTTPError, ValueError, LookupError, TypeError) as e:
        logger.warning(f"Arknights wiki shop prices unavailable: {type(e).__name__}")
    stages.update(result)
    if matrix is not None:
        try:
            result["blue"] = stages["blue"] = prices.checked_blue(kept, exp_items, matrix)
            return result
        except (ValueError, LookupError, ArithmeticError, TypeError, AttributeError) as e:
            logger.warning(f"Arknights wiki blue prices unavailable: {type(e).__name__}")
    warnings["blue"] = BLUE_STALE if result.get("blue") else BLUE_ESTIMATE
    return result


def build_index(tables: dict) -> dict:
    """每个步骤只持有当前一张表，先用占位的编号，后续各表补全。"""
    kept: dict[str, dict] = {}

    def table(name: str) -> dict:
        """取一张表，折算理智要的几项顺手留下：整表不留着，以后再取就得重新下载。"""
        whole = tables[name]
        with suppress(LookupError, TypeError, AttributeError, ValueError, ArithmeticError):  # 换了写法：折算时缺了这一张，就算不出来
            kept[name] = PARTS[name](whole)
        return whole

    warnings: dict[str, str] = {}
    labels = BONUS.copy()
    ops = _operators(table("character_table"), labels, warnings)
    _forms(ops, table("char_patch_table"), CharMeta.model_validate(tables["char_meta_table"]), warnings)
    _skills(ops, tables["skill_table"], warnings)
    _modules(ops, table("uniequip_table"))
    _effects(ops, tables["battle_equip_table"], labels, warnings)
    _ranges(ops, tables["range_table"])
    building = table("building_data")
    _logistics(ops, building)
    rooms = {key: room["name"] for key, room in building["rooms"].items()}
    refresh = max((p["refreshTimes"] for p in building.get("hireData", {}).get("phases", [])), default=3)
    del building
    teams = {k: v["powerName"] for k, v in tables["handbook_team_table"].items()}
    for op in ops.values():
        op["team"] = " / ".join(teams[k] for k in op["team"] if k in teams)
    const = table("gamedata_const")
    styles = const["richTextStyles"]
    colors = {k: m[1] if (m := re.search(r"color=(#[0-9a-fA-F]{6,8})", v)) else "" for k, v in styles.items()}
    minutes = const.get("playerApRegenSpeed")
    limits = {
        "elite": max(map(len, const["maxLevel"])) - 1,
        "skill": max(op["maxSkill"] for op in ops.values()),
        "mastery": max((s["maxMastery"] for op in ops.values() for s in op["skills"]), default=0),
        "module": max((m["maxLevel"] for op in ops.values() for m in op["modules"]), default=0),
        "refresh": refresh,
    }
    # 这两张表只影响开盒的单项上限，读不到时由使用处沿用默认值。
    with suppress(httpx.HTTPError, LookupError, ValueError, TypeError):
        trust = tables["favor_table"]["favorFrames"][-1]["data"]["percent"]
        if isinstance(trust, int) and trust > 0:
            limits["trust"] = trust
    with suppress(httpx.HTTPError, LookupError, ValueError, TypeError):
        clues = tables["clue_data"]["clueTypes"]
        if isinstance(clues, (dict, list)) and clues:
            limits["clues"] = len(clues)
    extra = tables.previous if isinstance(tables, Tables) else {}
    table("stage_table")
    exp_items = table("item_table").get("expItems", {})
    if "stage_table" in kept:
        stage = kept["stage_table"]["latest"]["wk_toxic"]
        if stage != prices.VOUCHERS[0]:
            warnings[stage] = NEW_STAGE.format(stage)
        if isinstance(tables, Tables) and "item_table" in kept:
            extra = _supplement(tables, kept, exp_items, warnings)
    costs = training_costs(kept)
    for key, name in costs.get("supplements", {}).items():
        if key not in {"mod_update_token_1", "mod_update_token_2"}:
            warnings[key] = NEW_MATERIAL.format(name)
    return {"schema": SCHEMA, "operators": ops, "colors": colors, "training_costs": costs,
            "limits": limits, "rooms": rooms, "ap_seconds": minutes * 60 if isinstance(minutes, (float, int)) and minutes > 0 else None,
            "warnings": warnings, "resources": extra}
