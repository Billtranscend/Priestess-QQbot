"""新数据版本新增了什么，以及新生成的索引里哪些地方看起来不对。

都是对 index.json 的纯函数，用于群里的更新通知和给超级用户的私聊提醒。
"""

from __future__ import annotations

import re

from .data import ENDMIN, ENDMIN_BY_GENDER, LEADER, LISTED, NEW_SKILL_TYPE, RECORDED, STAGGER
from .facts import WORDS, Limits, limits

LIST_LIMIT = 12  # 群通知里每行最多列出的名字数
# 游戏里不会一条都没有的类别。基质不算：它读不懂时本来就留空，不能因此拦下整份索引
FILLED = ("weapons", "equip_sets", "equip_items", "leaders", "gacha_pools", "calendar.activities", "calendar.pools",
          "endgame.tower", "endgame.monument")


def _monument(series: dict) -> str:
    """丰碑和它的关卡；分级的丰碑再说有几个难度：暴君武装（三位一体、聂菲斯，各 8 个难度）。"""
    groups = series.get("groups", [])
    counts = {len(group.get("stages", [])) for group in groups}
    tiers = ""
    if groups and all(group.get("tiered") for group in groups) and len(counts) == 1:
        tiers = f"，{'各 ' if len(groups) > 1 else ''}{counts.pop()} 个难度"
    return f'{series.get("name", "")}（{"、".join(group.get("name", "") for group in groups)}{tiers}）'


def names(index: dict) -> dict[str, list[str]]:
    """类别 -> 名字，按索引自身的顺序。"""
    endgame = index.get("endgame") or {}
    monuments = [_monument(series) for series in endgame.get("monument", [])]
    return {
        "干员": [op.get("name", "") for op in (index.get("operators") or {}).values()],
        "武器": [weapon.get("name", "") for weapon in (index.get("weapons") or {}).values()],
        "套装": [equip_set.get("name", "") for equip_set in (index.get("equip_sets") or {}).values() if not equip_set.get("loose")],
        "战争回响": [group.get("name", "") for group in (endgame.get("tower") or {}).values()],
        "影拓丰碑": monuments,
    }


def added(old: dict, new: dict) -> dict[str, list[str]]:
    """新索引有而旧索引没有的名字。丰碑多了关卡就算新增，并列出它的全部关卡。"""
    before, after = names(old), names(new)
    return {kind: [name for name in after[kind] if name and name not in set(before.get(kind, ()))] for kind in after}


def emptied(old: dict, new: dict) -> list[str]:
    """旧索引里有内容、新索引里一条都没有的类别：是游戏数据换了字段名，不是真的没了。"""
    def rows(index: dict, category: str) -> dict | list:
        for key in category.split("."):
            index = index.get(key) or {}
        return index

    return [category for category in FILLED if rows(old, category) and not rows(new, category)]


def _joined(items: list[str]) -> str:
    shown = "、".join(items[:LIST_LIMIT])
    return shown if len(items) <= LIST_LIMIT else f"{shown} 等 {len(items)} 个"


def notice_lines(new_names: dict[str, list[str]]) -> list[str]:
    """群通知正文：每个有新内容的类别一行，最后说明怎么查。"""
    lines = [f"新增{kind}：{_joined(items)}" for kind, items in new_names.items() if items]
    examples = [f"/{new_names[kind][0]}" for kind in ("干员", "武器", "套装") if new_names.get(kind)]
    if examples:
        lines.append(f'现在就可以查：发送 /名称 查看资料卡，例如 {"、".join(examples)}')
    stage = next((new_names[kind][0].split("（")[0] for kind in ("战争回响", "影拓丰碑") if new_names.get(kind)), "")
    if stage:
        lines.append(f"关卡发 /敌人 {stage} 看机制和敌人属性")
    return lines


def _plain(html: str) -> str:
    return re.sub(r"<[^>]+>", "", html or "").strip()


def goal_gaps(index: dict) -> list[str]:
    """最高难度还没有增辉条件的战争回响关卡。"""
    return [
        group.get("name", "?")
        for group in ((index.get("endgame") or {}).get("tower") or {}).values()
        if group.get("stages") and not group["stages"][-1].get("extra_goal")
    ]


def _facts(index: dict) -> list[str]:
    """上限和叫法（facts.py）哪些没读到、改了，沿用的是代码里写着的。"""
    found = [f"数据表 {name} 没有下到" for name in index.get("missing_tables", [])]
    if "limits" in index:
        found += [
            f"游戏的上限读不懂了：{field.description}，先按 {field.default} 算"
            for name, field in Limits.model_fields.items() if name not in index["limits"]]
        if (now := len(limits(index).slots)) != (known := len(Limits().slots)):
            found.append(f"装备位置有 {now} 个，名片和养成统计只认 {known} 个")
    if "words" in index:
        found += [f"游戏里找不到「{said}」这个叫法了，图上还是这么写" for said in WORDS if said not in index["words"]]
        found += [f"图上的「{said}」现在写成「{now}」：游戏改了叫法，或者那一条文字换了用处，请看一眼" for said, now in index["words"].items() if now != said]
    if index.get("new_gems"):
        found.append(f"出了 {'、'.join(map(str, index['new_gems']))} 星的基质，比蚀刻要喂的还高：能不能蚀刻、折合多少理智请看一眼")
    if index.get("flawless_gems") == []:
        found.append("认不出哪些基质能蚀刻了，折合理智先只认原来的那个编号")
    return found


def _prices(index: dict) -> list[str]:
    costs = index.get("training_costs")
    if not costs:
        return ["养成的材料表读不懂了，养成统计里没有折合理智"]
    chests = costs.get("materials", {}).get("chests")
    return [
        *(["高阶培养自选箱读不懂了，养成统计里没有算它"] if chests == {} else []),
        *(f"没有本给「{item}」，折合理智没有算它" for item in costs.get("unpriced", [])),
        *(f"有一类要花理智的本（{kind}）没有算进折合理智的价钱" for kind in costs.get("other_stages", [])),
    ]


def _nameless(op: dict) -> list[str]:
    """干员的哪几样没有名字：出了新的职业、属性、舱室，对照表里还没有。"""
    kinds = {"职业": "profession", "武器类型": "weapon_type", "属性": "element", "主能力": "main_attr", "副能力": "sub_attr"}
    rooms = ["后勤技能的舱室"] if any(not slot.get("room") for slot in op.get("logistics", [])) else []
    return [kind for kind, key in kinds.items() if not op.get(key)] + rooms


def _equipment(index: dict) -> list[str]:
    found: list[str] = []
    gaps: dict[str, str] = {}  # 缺什么 → 第一件缺它的。出了新词条、新地区，往往几十件一起缺，各说一次就够
    for equip_set in (index.get("equip_sets") or {}).values():
        if equip_set.get("effects", 1) > 1:
            found.append(f'套装「{equip_set["name"]}」有 {equip_set["effects"]} 段效果，卡片只写了第一段')
        for piece in equip_set.get("pieces", []):
            for name, key in (("部位", "part"), ("产地", "domain"), ("基础属性", "defense")):
                if not piece.get(key):
                    gaps.setdefault(f"没有{name}", piece["name"])
            for attr in piece.get("attrs", []):
                if not attr["name"] or not attr["base"]:
                    gaps.setdefault(f'的词条「{attr["name"] or "?"}」不知道怎么写', piece["name"])
    return found + [f"有装备{gap}，例如「{piece}」" for gap, piece in gaps.items()]


def _signatures(index: dict) -> list[str]:
    """专武是照推荐推断的：开过池的六星，专武都该是某个武器池的 UP，也不会有两位是同一把。管理员的不进池。"""
    pools = (index.get("gacha_pools") or {}).values()
    featured = {pool.get("up6_name") for pool in pools if pool.get("pool_gacha_type") == "weapon"}
    released = {row.get("name") for pool in pools if pool.get("pool_gacha_type") == "char" for row in pool.get("all", [])}
    owners: dict[str, list[str]] = {}
    for cid, op in (index.get("operators") or {}).items():
        if op.get("signature_weapon") and op.get("name") in released and cid not in (ENDMIN, *ENDMIN_BY_GENDER):
            owners.setdefault(((index.get("weapons") or {}).get(op["signature_weapon"]) or {}).get("name", "?"), []).append(op["name"])
    return [
        f'{"、".join(names)} 的专武推断成「{weapon}」，多半不对' for weapon, names in owners.items() if len(names) > 1 or weapon not in featured
    ]


def _useful(old: dict, new: dict) -> list[str]:
    """哪些能力给他加攻击力是从天赋说明里读的：新干员读出了主、副以外的，老干员读得和上一版不一样，都请人看一眼。"""
    before, found = old.get("operators") or {}, []
    for cid, op in (new.get("operators") or {}).items() if before else ():
        own = [op.get("main_attr"), op.get("sub_attr")]
        usual, now = before[cid].get("useful_attrs") if cid in before else own, op.get("useful_attrs", own)
        if usual and set(now) != set(usual):
            found.append(f'「{op.get("name", "?")}」加攻击力的能力照天赋说明读成了 {"、".join(now)}，精锻照这样算，请看一眼对不对')
    return found


# 卡池规则里抽卡记录要用的几项：缺了就按代码里存着的算（plugins/skland/services/gacha.py 的 rule_of）
RULE_PARTS = {
    "char": {"limit": "保底次数", "sure": "必得 UP 的次数", "shared": "保底带不带到下一期", "chance": "出六星的概率",
             "soft": "出六星的概率", "step": "出六星的概率", "most": "一共能抽几次", "earned": "送的武库配额"},
    "weapon": {"limit": "保底次数", "cost": "要花的武库配额"},
}


def pool_gaps(index: dict) -> list[str]:
    """卡池里抽卡记录和日历还不会读的：没见过的种类、读不到的规则、查不到开放时间的池。同一种卡池只说一次。"""
    dated = {pool.get("id") for pool in (index.get("calendar") or {}).get("pools") or []}
    found = []
    for pool_id, pool in (index.get("gacha_pools") or {}).items():
        side, rule, name = pool.get("pool_gacha_type", ""), pool.get("rule") or {}, pool.get("pool_name", "?")
        what = "武器申领" if side == "weapon" else "角色寻访"
        if pool.get("pool_type", "").isdigit():  # 名字在 data.CHAR_POOL_TYPES 里的都不是数字
            found.append(f"出现了新的一种{what}（编号 {pool['pool_type']}{'，' if rule.get('name') else ''}{rule.get('name', '')}）："
                         "抽卡记录要去问它的写法、保底和 UP 怎么算，都要看一眼")
        found += [f"{what}{label}读不到了，抽卡记录先按以前的数算" for part, label in RULE_PARTS.get(side, {}).items() if part not in rule]
        if pool.get("up_ids") and "constant" not in pool_id and pool_id not in dated:  # 常驻的武器池也有 UP，本来就没有时间
            found.append(f"卡池「{name}」查不到什么时候开放")
    return list(dict.fromkeys(found))


def stage_gaps(index: dict) -> list[str]:
    """关卡里的敌人少了什么。聂菲斯这样由关卡脚本放出来的首领本来就没有刷怪配置，所以要一大半都没有才算不对。"""
    endgame = index.get("endgame") or {}
    groups = [*(endgame.get("tower") or {}).values(), *(group for series in endgame.get("monument") or [] for group in series.get("groups", []))]
    foes = [foe for group in groups for stage in group.get("stages", []) for foe in stage.get("enemies", [])]
    found = []
    if endgame.get("missing_buffs"):  # 不写是哪几个：文件是一批批来的，写了每来一批就要再说一次
        found.append("关卡里有些敌人的加成文件还没有，敌人数值先不算它们，文件到了会自己补上")
    if sum(bool(foe.get("plain")) for foe in foes) * 2 > len(foes):
        found.append("一大半关卡敌人对不上刷怪配置，敌人数值没有算关卡加成")
    for mode, known in RECORDED.items():
        steps = [stage.get("difficulty") for group in groups if group.get("mode") == mode and not group.get("tiered") for stage in group.get("stages", [])]
        if new := [step for step in dict.fromkeys(steps) if step not in known]:
            found.append(f"{mode}出现了没见过的难度「{'、'.join(map(str, new))}」，竞速榜还读不到它的通关记录")
    series: dict[str, set[str | None]] = {}  # 一组战争回响、一个丰碑 -> 它有的难度
    for group in groups:
        series.setdefault(group.get("series") or group.get("name", "?"), set()).update(stage.get("difficulty") for stage in group.get("stages", []))
    if plain := [name for name, steps in series.items() if steps == {"普通"}]:
        found.append(f"{_joined(plain)}只读得到「普通」一个难度：关卡名没写难度的都算普通，多半是游戏换了写法")
    return found


ENEMY_KINDS = ("普通敌人", "精英敌人", "进阶敌人", *LISTED)  # 看过了的分类；/敌人 的名单只收 LISTED 那两种


def leader_gaps(index: dict) -> list[str]:
    """/敌人 的名单和领袖敌人的挑战有哪里读不到了。"""
    kinds, leaders = (index.get("enemy_kinds") or {}).values(), index.get("leaders") or []
    found = [f"敌人多了一种分类「{kind}」，/敌人 的名单还没有收" for kind in kinds if kind not in ENEMY_KINDS]
    if lost := [kind for kind in LISTED if kind not in kinds]:
        found.append(f"敌人的分类里找不到{_joined(lost)}了，/敌人 的名单先按以前的编号认")
    if not any(leader.get("challenge") for leader in leaders if leader.get("kind") == LEADER):  # 头目敌人的挑战是另一种
        found.append("领袖敌人自己的挑战一个都读不到了，/敌人 只有满级的数值")
    return found


def essence_gaps(index: dict) -> list[str]:
    """基质的表读不懂时整份是空的，成员只会看到“还没准备好”；4 星以上的武器都装得了基质。"""
    if not (essence := index.get("essence")):
        return ["基质的表读不懂了，/基质 查不了"]
    lost = [weapon.get("name", "?") for wid, weapon in (index.get("weapons") or {}).items()
            if weapon.get("rarity", 0) >= 4 and wid not in essence.get("weapons", {})]
    found = [f"{len(lost)} 把武器认不出要哪几个基质词条：{_joined(lost)}"] if lost else []
    unread = essence.get("unread") or []
    return found + ([f"{len(unread)} 个淤积点读不懂，/基质 没有列出来：{_joined(unread)}"] if unread else [])


def calendar_gaps(index: dict) -> list[str]:
    calendar = index.get("calendar") or {}
    found = [f"游戏内日历的阶段「{time_id}」不知道是哪个活动的，它在 /zmd活动 上可能写成商店关门那天才结束"
             for time_id in calendar.get("unread_stages") or []]
    if not calendar.get("versions"):
        found.append("读不到每个版本什么时候结束，日历上开到版本结束的活动没有截止时间")
    return found


def _lost_stagger(skill: dict) -> bool:
    """普通攻击的说明里写着失衡，数值表里却没有重击失衡值：那一行是从说明的写法里找出来的。"""
    return (skill.get("kind") == 0 and "失衡" in _plain(skill.get("desc", ""))
            and not any(row.get("label") == STAGGER for row in skill.get("table", [])))


def problems(index: dict, old: dict | None = None) -> list[str]:
    """游戏数据用到了这段代码还不会读的东西的迹象：卡片上会出现空白或缺漏。old 是上一份索引，有的地方要和它比。"""
    found: list[str] = []
    for kind, minimum in (("operators", 1), ("weapons", 1), ("equip_sets", 1)):
        if len(index.get(kind) or {}) < minimum:
            found.append(f"索引里没有任何{ {'operators': '干员', 'weapons': '武器', 'equip_sets': '套装'}[kind] }")
    found += [f"战争回响「{name}」读不到增辉条件" for name in goal_gaps(index)]
    found += [
        f'战争回响「{season.get("name", "?")}」第 {week.get("week", "?")} 周没有开放时间'
        for season in (index.get("endgame") or {}).get("tower_seasons") or [] for week in season.get("weeks", []) if not week.get("open")]
    found += [f"敌人的数值用到了我不认识的「{name}」，/敌人 没有算它" for name in index.get("unread_attributes", [])]
    found += _facts(index) + _prices(index) + _equipment(index) + _signatures(index) + _useful(old or {}, index) + pool_gaps(index)
    found += stage_gaps(index) + leader_gaps(index) + calendar_gaps(index) + essence_gaps(index)
    highest = limits(index).skill
    odd: dict[str, str] = {}  # 技能哪里不寻常 → 第一个这样的：多半是所有干员一起变，各说一次就够
    for op in (index.get("operators") or {}).values():
        who = f'干员「{op.get("name", "?")}」'
        if nameless := _nameless(op):
            found.append(f"{who}的{'、'.join(nameless)}没有名字")
        if not op.get("skills"):
            found.append(f"{who}没有任何技能")
        for skill in op.get("skills", []):
            if skill.get("type") == NEW_SKILL_TYPE:
                odd.setdefault("是我不认识的一种", f'{who}的「{skill.get("name", "?")}」')
            if skill.get("max_level", highest) != highest:
                odd.setdefault(f'练得到 {skill["max_level"]} 级，别的是 {highest} 级', f'{who}的「{skill.get("name", "?")}」')
            if _lost_stagger(skill):
                found.append(f"{who}的普通攻击说明里有失衡，数值表里却没有{STAGGER}")
            if not skill.get("icon") or not skill.get("colour"):
                found.append(f'{who}的{skill.get("type", "技能")}「{skill.get("name", "?")}」没有图标或图标的颜色')
            texts = [skill.get("desc", "")] + [form.get("desc", "") for form in skill.get("forms", [])]
            if not any(_plain(t) for t in texts):
                found.append(f'{who}的{skill.get("type", "技能")}「{skill.get("name", "?")}」没有说明')
            elif any("{" in _plain(t) or "?" in _plain(t) for t in texts):
                found.append(f'{who}的{skill.get("type", "技能")}「{skill.get("name", "?")}」有没填上的数值')
        for label, rows in (("天赋", op.get("talents", [])), ("潜能", op.get("potentials", []))):
            for row in rows:
                if not _plain(row.get("desc", "")):
                    found.append(f'{who}的{label}「{row.get("name", "?")}」没有说明')
                elif "{" in _plain(row["desc"]) or "?" in _plain(row["desc"]):
                    found.append(f'{who}的{label}「{row.get("name", "?")}」有没填上的数值')
    found += [f"有技能{what}，例如{example}" for what, example in odd.items()]
    for weapon in (index.get("weapons") or {}).values():
        for skill in weapon.get("skills", []):
            levels = skill.get("levels", [])
            if not levels or not all(_plain(level) for level in levels):
                found.append(f'武器「{weapon.get("name", "?")}」的技能「{skill.get("name", "?")}」没有说明')
            elif any("{" in _plain(level) or "?" in _plain(level) for level in levels):
                found.append(f'武器「{weapon.get("name", "?")}」的技能「{skill.get("name", "?")}」有没填上的数值')
    return list(dict.fromkeys(found))  # 两个管理员条目的文字相同，去重
