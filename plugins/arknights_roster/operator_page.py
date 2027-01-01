"""一位干员练满还差什么，分技能、模组和其余项目列出每一步。"""

from __future__ import annotations

from html import escape

from plugins.ark_tables import BADGE, numeral
from plugins.open_box import lacking, percent, price, rounded_price
from plugins.skland.schemas.ark_card import ArkCard
from plugins.skland.schemas.ark_training import ArkBackpack

from . import tiles, training_page as page
from .materials import BOOKS, DEVICE, GOLD, STRIP, Need, Workshop, elite
from .sanity import ELITE, LEVEL, MASTERY, MODULE, SKILL, Block
from .training import ELITE_LABEL, MASTERED, MASTERED_SKILLS, Training

UNCOUNTED = "没算进练满"
MAXED = "已练满"
AFTER = "合完还缺"
SPLIT_ELITE = "紫、金拆成蓝材料"
SPLIT_CHIP = "双芯片拆成芯片组"
BY_SANITY = "按理智从多到少"
NEEDED = "所需材料"
NEEDED_NOTE = "黄字：够了；黄条：背包里有的，暗的是还能合成的"
STEP_NOTE = "黄字：只练这一个，练到这一步背包里够"
OTHERS_NOTE = "黄字：只练这一样，背包里够"
SPECIAL = "（特限的不算）"
UNPRICED = "数据增补条、增补仪没有关卡给，没算理智"
CRAFT_RULE = "合成只算加工站的，合成费在龙门币里，副产物没算；作战记录按经验折成高级的{}"
BOOKS_RULE = "，还缺的技巧概要折成卷3"
TRAINED = "练满＝满级"
SKILL_RULE = "、技能 {} 级"
MASTERY_RULE = "、{}个技能专{}"
TWO = "两"
MODULE_RULE = "、一个{}级模组"
CHOSEN = "；挑的是练得最高的，一样高的挑省的"
LEFT = "练满还差约<b>{}</b>理智"
HAVE = "有<i>{}</i>"
EQUIVALENT = "折合"
CRAFTABLE = "能合<i>{}</i>"
MASTERY_TITLE = "技能专精"
MODULE_STEP = "{}级"
OTHERS = "其他没满的"
SKILL_LEVELS = "技能 {} → {} 级"
LEVELS = "等级 {} → {}"
EVOLVED = "精{} {}"

CSS = """
.mine { position: relative; margin-top: 7px; display: grid; align-content: center; min-height: 176px;
  padding: 12px 24px 14px 196px; overflow: hidden;
  background: var(--ak-panel); border: 1px solid var(--ak-line); }
.mine > img, .mine > .ph { position: absolute; left: 0; top: -74px; width: 188px; height: 376px; object-fit: cover;
  -webkit-mask-image: linear-gradient(90deg, #000 66%, transparent 99%); }
.mine h2 { font-size: 40px; line-height: 50px; color: #fff; }
.mine h2 b { margin-left: 16px; font: 700 38px/50px var(--ak-num); color: var(--ak-sub); }
.mine p { display: flex; align-items: baseline; gap: 9px; font-size: 22px; line-height: 40px; color: #c9c9ce;
  white-space: nowrap; }
.mine p strong { font-size: 28px; line-height: 46px; color: #fff; }
.mine p strong.ok { color: var(--ak-yellow); }
.mine p b { font: 700 31px/40px var(--ak-num); color: #fff; }
.mine p b.last { font-size: 42px; line-height: 46px; }
.mine p .gap { width: 16px; }

.steps { display: grid; grid-template-columns: repeat(var(--n), minmax(0, 1fr)); gap: 1px; padding: 1px;
  background: var(--ak-line); }
.steps > div { padding: 11px 13px 8px; background: var(--ak-panel); }
.steps header { display: grid; grid-template-columns: auto minmax(0, 1fr); column-gap: 12px; align-items: center;
  min-height: 71px; padding-bottom: 9px; }
.steps header h4 { overflow: hidden; font-size: 23px; line-height: 31px; color: #fff; white-space: nowrap;
  text-overflow: ellipsis; }
.steps header p { display: flex; align-items: baseline; font: 600 21px/30px var(--ak-num); color: #9fd6f3;
  white-space: nowrap; }
.steps header p i { margin-left: auto; font: 400 20px/30px var(--ak-cjk); color: #c9c9ce; }
.steps header p .ok { color: var(--ak-yellow); font: 700 21px/30px var(--ak-cjk); }
.steps header p .done { color: var(--ak-sub); font: 400 20px/30px var(--ak-cjk); }
.steps .stp { display: grid; grid-template-columns: 46px minmax(0, 1fr); align-items: center; padding: 4px 0;
  border-top: 1px solid var(--ak-line); }
.steps .stp > b { font-size: 20px; font-weight: 400; color: #c9c9ce; white-space: nowrap; }
.steps .stp > div { display: flex; flex-wrap: wrap; gap: 0 9px; }
.steps .stp .m { min-width: 74px; font-size: 23px; line-height: 40px; }
.steps .stp .m img { width: 38px; height: 38px; }
.steps .mats { display: flex; flex-wrap: wrap; gap: 0 16px; padding-top: 4px; border-top: 1px solid var(--ak-line); }
.steps .mats .m { font-size: 23px; line-height: 40px; }
.steps .mats .m img { width: 38px; height: 38px; }
.steps .long { grid-column: 1 / -1; display: grid; grid-template-columns: 320px minmax(0, 1fr); column-gap: 24px;
  align-items: center; }
.steps .long header { grid-row: 1 / span 3; min-height: 0; padding-bottom: 3px; }
.steps .long .stp { grid-column: 2; grid-template-columns: 64px minmax(0, 1fr); }
.steps .long .stp:nth-child(2), .steps .long .mats { border-top: 0; }
.steps .long .stp > div { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 0; }
"""


def _summary(one: Training, need: Need | None) -> str:
    name = escape(one.card.entry.name)
    heading = f"<h2>{name}<b>{percent(one.total)}</b></h2>"
    if not need:  # 没有材料可列，至少写清还差什么
        text = f"<p>{page.FREE.format(name)}</p>" if one.card.entry.name in one.limits.costs.get("free", ()) else ""
        text += f"<p>{lacking(one.missing) or MAXED}</p>"
    elif not need.items:
        text = f"<p>{MAXED}</p>"
    elif need.shop.with_bag:
        full, covered, still = page.deducted(need)
        text = f'<p>{LEFT.format(full)}<span class="gap"></span>{covered}</p><p>{still}</p>'
    else:
        full = f"{rounded_price(need.sanity):,.0f}"
        text = f"<p>{LEFT.format(full)}</p>"
    return f'<div class="mine">{page._picture(one)}{heading}{text}</div>'


def _after(need: Need) -> str:
    balance = need.balance
    notes = []
    if any(map(elite, balance.short)):
        notes.append(SPLIT_ELITE)
    if need.doubled():
        notes.append(SPLIT_CHIP)
    if len(balance.worth) > 1:
        notes.append(BY_SANITY)
    cells = [page.cell(need.shop, k, balance.short[k]) for k in balance.ordered()]
    return page.title(AFTER, "；".join(notes)) + page.grid(cells)


def _needed(need: Need) -> str:
    cells = []
    for key in need.ordered():
        count = need.items[key]
        if not need.shop.with_bag:
            cells.append(page.cell(need.shop, key, count))
            continue
        have, made = need.have[key]
        text = (EQUIVALENT if key == need.shop.record else "") + HAVE.format(page.count(have))
        if made:
            text += CRAFTABLE.format(made)
        bar = min(have / count, 1), made / count
        cells.append(page.cell(need.shop, key, count, f"<small>{text}</small>", bar, need.ready(key)))
    return page.title(NEEDED, NEEDED_NOTE if need.shop.with_bag else "") + page.grid(cells)


def _header(picture: str, name: str, need: Need, upto: Need, counted: bool = True) -> str:
    """价钱只写这一步的；背包够不够连前面的步骤一起算，和下面的黄字一致。"""
    if not need.items:
        text = f'<span class="done">{MAXED}</span>'
    elif need.shop.with_bag and not upto.balance.short:
        text = f'<span class="ok">{page.ENOUGH}</span>'
    elif upto.only_fee:  # 三个技能并排时放不下还差多少
        text = page.ONLY.format(escape(need.shop.items[GOLD]["name"]))
    else:
        text = price(need.sanity)
    note = f"<i>{UNCOUNTED}</i>" if need.items and not counted else ""
    return f"<header>{picture}<div><h4>{escape(name)}</h4><p>{text}{note}</p></div></header>"


def _materials(step: Need, upto: Need) -> str:
    return "".join(page.material(step.shop, k, step.items[k], upto.ready(k)) for k in step.ordered())


def _tracks(one: Training, shop: Workshop, blocks: list[Block]) -> str:
    if not blocks:
        return ""
    op = one.limits.operators.get(one.card.entry.char_id, {})
    if blocks[0].kind == MASTERY:
        heading, entries, label = MASTERY_TITLE, "skills", MASTERED
    else:
        heading, entries, label = MODULE, "modules", MODULE_STEP
    names = {entry["id"]: entry.get("name", "") for entry in op.get(entries, ())}
    panels = []
    for block in blocks:
        need = Need(block.needed, shop)
        head = _header(page.track_tile(one, block), names.get(block.key, ""), need, need, block.counted)
        rows = []
        for number, step, upto in block.cumulative():
            mats = _materials(Need(step, shop), Need(upto, shop))
            rows.append(f'<div class="stp"><b>{label.format(numeral(number))}</b><div>{mats}</div></div>')
        css = "long" if len(blocks) == 1 else ""
        panels.append(f'<div class="{css}">{head}{"".join(rows)}</div>')
    note = STEP_NOTE if shop.with_bag and any(block.steps for block in blocks) else ""
    return page.title(heading, note) + f'<div class="steps" style="--n:{len(blocks)}">{"".join(panels)}</div>'


def _others(one: Training, shop: Workshop) -> str:
    caps, phase = one.limits.caps[one.stars], one.card.character.evolvePhase
    rows = []
    for block in one.worth.of(ELITE):
        for number, step, upto in block.cumulative():
            picture = f'<span class="sk wide">{tiles._img(tiles.rank_icon("elite", number))}</span>'
            rows.append((picture, ELITE_LABEL.format(numeral(number)), Need(step, shop), Need(upto, shop)))
    for block in one.worth.of(SKILL):
        need = Need(block.needed, shop)
        rows.append((page.skill_tile(one, block), SKILL_LEVELS.format(block.now, one.limits.skill), need, need))
    for block in one.worth.of(LEVEL):
        need = Need(block.needed, shop)
        top = len(caps) - 1
        name = LEVELS.format(block.now, caps[-1])
        if phase < top:
            name = LEVELS.format(EVOLVED.format(numeral(phase), block.now), EVOLVED.format(numeral(top), caps[-1]))
        rows.append((page.level_tile(one, block), name, need, need))
    if not rows:
        return ""
    panels = []
    for n, (picture, name, cost, upto) in enumerate(rows):
        css = "long" if n == len(rows) - 1 and len(rows) % 2 else ""
        panels.append(f'<div class="{css}">{_header(picture, name, cost, upto)}'
                      f'<div class="mats">{_materials(cost, upto)}</div></div>')
    heading = page.title(OTHERS, OTHERS_NOTE if shop.with_bag else "")
    return heading + f'<div class="steps" style="--n:2">{"".join(panels)}</div>'


def _rules(one: Training, need: Need) -> list[str]:
    caps = one.limits
    rule = TRAINED
    if one.skill is not None:
        rule += SKILL_RULE.format(caps.skill)
    if one.masterable:
        count = min(one.masterable, MASTERED_SKILLS)
        rule += MASTERY_RULE.format(TWO if count == 2 else numeral(count), numeral(caps.mastery))
    if one.modules:
        rule += MODULE_RULE.format(numeral(caps.module))
        if any(m.special and m.type_icon.casefold() != BADGE for m in one.card.entry.modules):
            rule += SPECIAL
    if one.masterable > MASTERED_SKILLS or one.modules > 1:
        rule += CHOSEN
    lines = [rule]
    if need.items:
        lines.append(page.SANITY_RULE)
        if need.shop.with_bag:
            lines.append(CRAFT_RULE.format(BOOKS_RULE if need.balance.short[BOOKS[-1]] else ""))
    if need.items[STRIP] or need.items[DEVICE]:
        lines.append(UNPRICED)
    return lines


def operator_html(card: ArkCard, one: Training, bag: ArkBackpack | None = None) -> str:
    """单人的合计包含和其他形态共用的部分，各个技能和模组分别试算背包。"""
    shop = Workshop(one.limits.costs["materials"], bag)
    need = Need(one.worth.needed(alone=True), shop) if one.worth else None
    body = [_summary(one, need)]
    rules = []
    if need:
        if shop.with_bag and need.balance.short:
            body.append(_after(need))
        if need.items:
            body.append(_needed(need))
        for kind in (MASTERY, MODULE):
            body.append(_tracks(one, shop, one.worth.of(kind)))
        body.append(_others(one, shop))
        rules = _rules(one, need)
    return page.page_html(card, one.card.entry.name, "".join(body), rules, page.MATERIAL_CSS + CSS)
