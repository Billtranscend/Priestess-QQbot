"""/mrfz抽卡记录 的图：明日方舟终端风格（plugins/ark_theme）。

一张图只放一类卡池（限定池、常驻池、中坚池）。每个卡池一条竖着的时间线，分页和终末地的一样，
用 plugins/skland_ef_theme/gacha.py 的 paginate。页面在这里拼成 HTML（文字一律转义），
用 ef_theme.render_page 截图。

保底按游戏规则（PRTS「寻访规则」，和 heybox_import/ark_plan.py 一致）：
  标准寻访（常驻、限时、定向甄选）共用一条保底，中坚寻访和中坚甄选共用一条；
  限定、联动、跨年欢庆、归航和新手寻访每个卡池自己计，卡池结束就清零。
每个六星记下它用了多少抽，共用保底的卡池接着前面卡池垫的抽数算。
六星概率：连续 50 抽没有六星之后每抽加 2%（第 51 抽 4%，第 99 抽必出）。
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from html import escape
from operator import itemgetter
from typing import Any

from plugins import ark_theme
from plugins.ark_tables import DEFAULT_ODDS, KERNEL, Odds, PoolRule, gacha_table_data
from plugins.skland.services.gacha import ARK_SIX, ArkPool, Pull, ark_ups
from plugins.skland_ef_theme.gacha import Part, Sheet, Tally, paginate

CN = timezone(timedelta(hours=8))
FIVE = 4  # 官方的稀有度从 0 算起
LIMITED_KEY = "limited"
KINDS = ((LIMITED_KEY, "限定池"), ("standard", "常驻池"), ("kernel", "中坚池"))
TITLES = dict(KINDS)
SHARED_NOTE = "{}的保底在各期之间继承"
SINGLE_NOTE = "{}的保底每期单独计算，卡池结束清零"
SELECTION_NOTE = "，{}也接着算"
SEPARATE_NOTE = "{}单独计算"
PITY_LABEL = "{}保底"
LUCKY, UNLUCKY = 10, 70  # 不超过 10 抽出的标“超欧”，70 抽以上的标“超非”
FIRST_HEAD, LATER_HEAD, POOL_HEAD = 420, 220, 75  # 分页用的高度，CSS 像素，意思同 skland_ef_theme/gacha.py
UNLISTED_OPEN = 14 * 86400  # 游戏表里还没有的卡池：最后一抽在两周内就当它还开着


def rule_of(pool: ArkPool) -> int:
    """只在游戏表里还没有这个卡池时按同前缀的多数规则推断。"""
    return pool.rule if pool.opened or pool.rule == -1 else gacha_table_data.rules.guess(pool.pool_id)


def chance(missed: int, odds: Odds = DEFAULT_ODDS) -> float:
    """连续 missed 抽没有六星时，下一抽出六星的概率（%）。"""
    return min(100, odds.base + odds.step * max(0, missed - odds.soft + 1))


@lru_cache(maxsize=512)
def pulls_to_six(missed: int, odds: Odds = DEFAULT_ODDS) -> float:
    """连续 missed 抽没有六星时，平均还要几抽出六星。"""
    average = 1.0
    for count in range(odds.hard - 2, missed - 1, -1):
        average = 1 + (1 - chance(count, odds) / 100) * average
    return average


# ── 统计 ──────────────────────────────────────────────────────


@dataclass
class Six:
    """一个六星，以及这段保底里出的五星。"""

    char_id: str
    name: str
    ts: int
    at: int  # 这个卡池的第几抽
    pulls: int  # 用了多少抽（共用保底时含前面卡池垫的）
    up: bool | None  # 卡池有 UP 时是不是 UP；没有 UP 的卡池为 None
    new: bool
    fives: list[tuple[str, int]]  # （干员，个数），按出的先后
    batch: int = 1  # 同一次十连里出了几个六星
    lead: bool = False  # 那次十连里最后出的（图上排在最上面，标“十连 N 金”）


@dataclass
class PoolView:
    pool_id: str
    name: str
    rule: int
    opened: int
    closed: int
    up_six: list[str]
    policy: PoolRule = field(init=False)
    pulls: int = 0
    sixes: list[Six] = field(default_factory=list)
    carried: int = 0  # 第一抽之前，这条保底已经垫了多少
    left: int = 0  # 最后一抽之后已垫
    newest: int = 0  # 最后一抽的时间

    def __post_init__(self) -> None:
        self.policy = gacha_table_data.rules.get(self.pool_id, self.rule)

    @property
    def kind(self) -> str:
        return self.policy.kind

    @property
    def chain(self) -> str:
        return self.policy.group if self.shared else self.pool_id

    @property
    def shared(self) -> bool:
        return self.policy.shared

    def is_open(self, now: float) -> bool:
        if self.policy.beginner:
            return False
        if self.closed:
            return self.closed > now
        return now - self.newest < UNLISTED_OPEN

    @property
    def spooks(self) -> int:
        return sum(1 for six in self.sixes if six.up is False)


@dataclass
class Pity:
    label: str
    missed: int
    odds: Odds = DEFAULT_ODDS

    @property
    def chance(self) -> float:
        return chance(self.missed, self.odds)


@dataclass
class KindSummary:
    key: str
    pools: list[PoolView]
    pity: list[Pity]

    @property
    def title(self) -> str:
        return TITLES[self.key]

    @property
    def pulls(self) -> int:
        return sum(pool.pulls for pool in self.pools)

    @property
    def sixes(self) -> list[Six]:
        return [six for pool in self.pools for six in pool.sixes]

    @property
    def spooks(self) -> int:
        return sum(pool.spooks for pool in self.pools)

    @property
    def has_up(self) -> bool:
        return any(six.up is not None for six in self.sixes)

    @property
    def average(self) -> float | None:
        sixes = self.sixes
        return round(sum(six.pulls for six in sixes) / len(sixes), 1) if sixes else None


@dataclass
class Summary:
    pools: list[PoolView]  # 新卡池在前
    kinds: dict[str, KindSummary]
    since: int  # 最早一抽的时间
    imported: int  # 小黑盒导入的抽数

    @property
    def pulls(self) -> int:
        return sum(pool.pulls for pool in self.pools)


def summarize(grouped: list[ArkPool], now: float) -> Summary:
    """分好卡池的记录 -> 各卡池的六星、各类的统计和当前保底。"""
    views, chains = [], defaultdict(list)
    periods = None
    for pool in grouped:
        view = PoolView(pool.pool_id, pool.name, rule_of(pool), pool.opened, pool.closed, pool.up_six)
        view.newest = max(pull.ts for pull in pool.pulls)
        if not (pool.opened or pool.closed or view.policy.beginner):
            if periods is None:
                from plugins.game_calendar import ark_pool_periods  # 用到时再取：不依赖插件的加载顺序

                periods = ark_pool_periods()
            for name, start, end in periods:
                if pool.name == name and start <= view.newest <= end:
                    view.closed = end
                    break
        views.append(view)
        chains[view.chain] += [(pull, view) for pull in pool.pulls]
    left = {chain: _walk(sorted(items, key=itemgetter(0))) for chain, items in chains.items()}
    for view in views:
        _mark_batches(view)
    # 新开的在前；表里还没有的卡池按它最后一抽的时间排，正好和表里的卡池同一刻时排在后面
    views.sort(key=lambda v: (v.opened or v.newest, v.opened), reverse=True)
    kinds = {}
    for key, _ in KINDS:
        pools = [view for view in views if view.kind == key]
        if pools:
            kinds[key] = KindSummary(key, pools, _pity(pools, left, now))
    since = min((pull.ts for pool in grouped for pull in pool.pulls), default=0)
    imported = sum(1 for pool in grouped for pull in pool.pulls if pull.pos < 0)
    return Summary(views, kinds, since, imported)


def _walk(items: list[tuple[Pull, PoolView]]) -> int:
    """按时间走完一条保底，把六星记到各自的卡池；返回最后已垫的抽数。"""
    missed, fives, seen = 0, Counter(), set()
    for pull, view in items:
        if id(view) not in seen:
            seen.add(id(view))
            view.carried = missed
        missed += 1
        view.pulls += 1
        if pull.rarity == FIVE:
            fives[pull.item_id] += 1
        elif pull.rarity == ARK_SIX:
            up = (pull.item_id in view.up_six) if view.up_six else None
            view.sixes.append(Six(pull.item_id, pull.name, pull.ts, view.pulls, missed, up, pull.is_new, list(fives.items())))
            missed, fives = 0, Counter()
        view.left = missed
    return missed


def _mark_batches(view: PoolView) -> None:
    """同一次十连出了几个六星：都记下个数，最后出的那个（图上在最上面）标上“十连 N 金”。"""
    by_ts = Counter(six.ts for six in view.sixes)
    marked = set()
    for six in reversed(view.sixes):
        six.batch = by_ts[six.ts]
        if six.batch > 1 and six.ts not in marked:
            marked.add(six.ts)
            six.lead = True


def _pity(pools: list[PoolView], left: dict[str, int], now: float) -> list[Pity]:
    """这一类卡池现在的保底：共用的那条，加上还开着的、自己计保底的卡池。"""
    shared: dict[str, Pity] = {}
    for pool in pools:  # 同组有多期时，概率按最近一期
        if pool.shared and pool.chain not in shared:
            shared[pool.chain] = Pity(PITY_LABEL.format(pool.chain), left[pool.chain], pool.policy.odds)
    out = list(shared.values())
    out += [Pity(pool.name, pool.left, pool.policy.odds) for pool in pools if not pool.shared and pool.is_open(now)]
    return out


# ── 页面 ──────────────────────────────────────────────────────

CSS = """
img { display: block; }
i { font-style: normal; }
body { width: 860px; }
.page { padding: 20px; }
.red { color: var(--ak-red); }

/* 标签：UP 是黄底，歪是灰底，其余只有边框 */
.t { flex: none; padding: 0 5px; font-size: 14px; font-weight: 400; line-height: 18px; white-space: nowrap; background: var(--ak-line-2); color: #fff; }
.t.up { background: var(--ak-yellow); color: #101012; font-family: var(--ak-num); font-weight: 700; }
.t.line { background: none; box-shadow: inset 0 0 0 1px var(--ak-line-2); color: var(--ak-ink); }
.t.good { background: none; box-shadow: inset 0 0 0 1px var(--ak-green); color: var(--ak-green); }
.t.bad { background: none; box-shadow: inset 0 0 0 1px var(--ak-red); color: var(--ak-red); }
.t.ten { background: none; box-shadow: inset 0 0 0 1px var(--r6); color: var(--r6); }

/* 页头 */
.ak-head.gh { padding: 16px 24px 28px 34px; }
.gh .k { display: flex; align-items: center; gap: 12px; }
.gh .sheet { display: inline-flex; font-family: var(--ak-cjk); font-size: 17px; font-weight: 900; letter-spacing: 0; line-height: 24px; text-transform: none; }
.gh .sheet b { padding: 0 11px; background: var(--ak-blue); color: #fff; }
.gh .sheet i { padding: 0 8px; border: 1px solid var(--ak-blue); color: var(--ak-blue); line-height: 22px; font-family: var(--ak-num); font-weight: 700; }
.gh .who { display: flex; gap: 18px; align-items: center; margin-top: 14px; }
.gh .avatar { position: relative; flex: none; width: 60px; height: 60px; border: 1px solid var(--ak-line-2); background: var(--ak-panel-2); }
.gh .avatar img { width: 58px; height: 58px; object-fit: cover; }
.gh .avatar .lv { position: absolute; right: -8px; bottom: -7px; min-width: 28px; height: 20px; padding: 0 4px; background: #101012;
  border: 1px solid var(--ak-blue); font-family: var(--ak-num); font-weight: 700; font-size: 16px; line-height: 18px; text-align: center; color: #fff; }
.ak-head.gh h1 { max-width: 484px; margin: 0; font-size: 30px; line-height: 1.15; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.ak-head.gh .who p { margin-top: 5px; display: flex; gap: 8px; align-items: center; font-family: var(--ak-num); font-size: 18px; }
.gh .ak-tag { font-family: var(--ak-cjk); font-size: 14px; }
.ak-head.gh .code { top: 44px; right: 24px; font-size: 15px; }
.ak-head.gh .code b { display: inline; margin: 0 4px 0 8px; font-size: 36px; }
.gh .split { margin-top: 2px; font-family: var(--ak-cjk); letter-spacing: 0; color: var(--ak-sub); }
.gh .split i { margin-left: 4px; font-family: var(--ak-num); font-weight: 700; font-size: 18px; color: #fff; }
.gh .split span + span { margin-left: 12px; }

/* 说明和统计数字 */
.note { margin-top: 12px; padding: 8px 14px; background: var(--ak-panel); border: 1px solid var(--ak-line); border-left: 4px solid var(--ak-blue);
  font-size: 15px; line-height: 22px; color: var(--ak-sub); }
.note b { color: #fff; }
.sum { display: flex; flex-wrap: wrap; margin-top: 12px; background: var(--ak-panel); border: 1px solid var(--ak-line); border-top: 2px solid var(--ak-blue); overflow: hidden; }
.sum > div { flex: 1 0 auto; padding: 9px 16px 11px; box-shadow: -1px 0 var(--ak-line); font-size: 15px; color: var(--ak-sub); white-space: nowrap; }
.sum b { display: block; margin-top: 1px; font-family: var(--ak-num); font-weight: 700; font-size: 28px; line-height: 1.2; color: #fff; }
.sum b small { margin-left: 5px; font-family: var(--ak-cjk); font-size: 15px; font-weight: 400; color: var(--ak-sub); }
.sum b span { font-size: 28px; }

/* 卡池的标题 */
.pool { margin-top: 14px; padding-bottom: 6px; background: var(--ak-panel); border: 1px solid var(--ak-line); }
.ph { position: relative; display: flex; align-items: center; gap: 8px; height: 48px; margin-bottom: 5px; padding: 0 18px 0 20px; background: #101012; border-bottom: 1px solid var(--ak-line-2); }
.ph:before { content: ""; position: absolute; left: 0; top: 0; bottom: 0; width: 5px; background: var(--ak-blue); }
.pool.limited .ph:before { background: var(--r6); }
.ph > * { flex: none; }
.ph h3 { flex: 0 1 auto; min-width: 0; font-size: 20px; font-weight: 900; color: #fff; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.ph .d { margin: 3px 4px 0 2px; font-family: var(--ak-num); font-size: 15px; color: var(--ak-sub); }
.ph img { width: 26px; height: 26px; object-fit: cover; background: var(--ak-panel-2); border: 1px solid var(--ak-line-2); }
.ph p { margin-left: auto; font-size: 16px; color: #d0d0d0; white-space: nowrap; }
.ph p b { font-family: var(--ak-num); font-size: 21px; color: #fff; }
.ph p b.red { color: var(--ak-red); }
.ph p span { margin-left: 14px; }

/* 时间线：左边第几抽和日期，中间的轴，右边是谁、用了几抽。轴上的菱形只说是不是 UP，轴的颜色只说欧非 */
.st { display: flex; align-items: center; padding-right: 18px; }
.st + .st { background: linear-gradient(var(--ak-line), var(--ak-line)) 148px 0 / calc(100% - 166px) 1px no-repeat; }
.st.multi { background-color: rgba(255, 138, 31, .10); }
.at { flex: none; width: 104px; text-align: right; font-size: 14px; line-height: 22px; color: var(--ak-sub); }
.at b { font-family: var(--ak-num); font-weight: 700; font-size: 22px; color: #fff; }
.at p { font-family: var(--ak-num); font-size: 15px; line-height: 16px; color: var(--ak-sub); }
.ax { flex: none; position: relative; align-self: stretch; width: 44px; }
.ax:before { content: ""; position: absolute; left: 21px; top: 0; bottom: 0; width: 3px; background: var(--ak-line-2); }
.early .ax:before { background: var(--ak-green); }
.late .ax:before { background: var(--ak-red); }
.ph + .st .ax:before { top: 50%; }
.st:last-child .ax:before { bottom: 50%; }
.ax i { position: absolute; left: 14px; top: 50%; width: 17px; height: 17px; margin-top: -9px; background: var(--ak-panel); border: 3px solid #8a8a90; transform: rotate(45deg); }
.up .ax i { background: var(--ak-yellow); border-color: var(--ak-yellow); box-shadow: 0 0 0 3px var(--ak-panel); }
.now .ax:before { background: repeating-linear-gradient(180deg, var(--ak-line-2) 0 5px, transparent 5px 9px); }
.now .ax i { left: 17px; width: 12px; height: 12px; margin-top: -6px; border: 0; border-radius: 50%; background: var(--ak-faint); }
.av { flex: none; width: 50px; height: 50px; object-fit: cover; background: var(--ak-panel-2); border-bottom: 3px solid var(--r6); }
.nm { flex: 1; min-width: 0; padding-left: 14px; overflow: hidden; }
.nm h4 { display: flex; align-items: center; gap: 6px; font-size: 18px; font-weight: 700; line-height: 22px; white-space: nowrap; color: #fff; }
.nm h4 .t:first-of-type { margin-left: 4px; }
.fives { display: flex; gap: 4px; margin-top: 3px; }
.fives div { position: relative; }
.fives img { width: 24px; height: 24px; object-fit: cover; background: var(--ak-panel-2); }
.fives b { position: absolute; right: 0; bottom: 0; min-width: 13px; text-align: center; font-family: var(--ak-num); font-size: 13px; line-height: 14px; background: #101012; color: #fff; }
.cost { flex: none; font-size: 15px; color: var(--ak-sub); white-space: nowrap; }
.cost b { margin: 0 5px 0 8px; font-family: var(--ak-num); font-weight: 700; font-size: 32px; line-height: 1; color: #fff; }
.early .cost b { color: var(--ak-green); }
.late .cost b { color: var(--ak-red); }
.wait { font-size: 16px; color: var(--ak-sub); }
.wait b { font-family: var(--ak-num); font-size: 22px; color: #fff; }
"""
RARITY_VARS = f":root {{ --r6: {ark_theme.RARITY_COLOR[6]}; }}"


def _md(ts: int) -> str:
    return datetime.fromtimestamp(ts, CN).strftime("%m-%d") if ts else ""


def _span(pool: PoolView) -> str:
    if not pool.opened:
        return ""
    end = datetime.fromtimestamp(pool.closed, CN) if pool.closed else None
    start = datetime.fromtimestamp(pool.opened, CN)
    return start.strftime("%Y.%m.%d") + (end.strftime(" - %m.%d") if end and end.year == start.year else end.strftime(" - %Y.%m.%d") if end else "")


def _img(url: str, cls: str = "") -> str:
    return f'<img src="{escape(url)}"{f" class={chr(34)}{cls}{chr(34)}" if cls else ""}>'


@dataclass(slots=True)
class Row:
    """时间线上的一行：一个六星。没有 six 的，at 有数的是还没出六星的抽数，at 是 0 的是从前面卡池接着算的抽数。"""

    six: Six | None = None
    at: int = 0  # 这个卡池的第几抽
    missed: int = 0

    @property
    def height(self) -> int:
        """这一行画多高，CSS 像素。"""
        return 57 if self.six else 36


def timeline(pool: PoolView) -> list[Row]:
    """一个卡池从上到下的各行，由新到旧。"""
    rows = [Row(six, six.at) for six in reversed(pool.sixes)]
    if pool.left:
        rows.insert(0, Row(at=pool.pulls, missed=pool.left))
    if pool.shared and pool.carried:
        rows.append(Row(missed=pool.carried))
    return rows


def _at(row: Row) -> str:
    return f"第 <b>{row.at}</b> 抽" if row.at else ""


def _six_row(row: Row, avatar) -> str:
    six, tags, look = row.six, [], ["st"]
    if six.up:
        tags.append('<span class="t up">UP</span>')
        look.append("up")
    elif six.up is False:
        tags.append('<span class="t">歪</span>')
    if six.new:
        tags.append('<span class="t line">NEW</span>')
    if six.pulls <= LUCKY:
        tags.append('<span class="t good">超欧</span>')
        look.append("early")
    elif six.pulls >= UNLUCKY:
        tags.append('<span class="t bad">超非</span>')
        look.append("late")
    if six.batch > 1:
        look.append("multi")
    if six.lead:
        tags.append(f'<span class="t ten">十连 {six.batch} 金</span>')
    fives = "".join(f'<div>{_img(avatar(char_id))}{f"<b>{count}</b>" if count > 1 else ""}</div>' for char_id, count in six.fives)
    return (
        f'<div class="{" ".join(look)}" style="height: {row.height}px"><div class="at">{_at(row)}<p>{_md(six.ts)}</p></div><div class="ax"><i></i></div>'
        f'{_img(avatar(six.char_id), "av")}<div class="nm"><h4>{escape(six.name)}{"".join(tags)}</h4>'
        + (f'<div class="fives">{fives}</div>' if fives else "")
        + f'</div><div class="cost">用了<b>{six.pulls}</b>抽</div></div>'
    )


def _missed_row(row: Row, ended: bool) -> str:
    said = (f"接着前面卡池已垫的 <b>{row.missed}</b> 抽算" if not row.at else f"结束时已垫 <b>{row.missed}</b> 抽" if ended
            else f"已垫 <b>{row.missed}</b> 抽，还没出六星")
    return (
        f'<div class="st now" style="height: {row.height}px"><div class="at">{_at(row)}</div><div class="ax"><i></i></div>'
        f'<div class="wait">{said}</div></div>'
    )


def pool_block(part: Part, avatar, now: float) -> str:
    pool = part.pool
    ended = not pool.shared and 0 < pool.closed <= now  # 自己计保底的卡池结束后清零
    span = _span(pool)
    up = "".join(_img(avatar(char_id)) for char_id in pool.up_six)
    spooks = f'<span>歪 <b{" class=red" if pool.spooks else ""}>{pool.spooks}</b></span>' if pool.up_six else ""
    rows = "".join(_six_row(row, avatar) if row.six else _missed_row(row, ended) for row in part.rows)
    return (
        f'<div class="pool {pool.kind}"><div class="ph"><h3>{escape(pool.name)}</h3>'
        + (f'<span class="d">{span}</span>' if span else "")
        + (f'<span class="t up">UP</span>{up}' if up else "")
        + f'<p>共 <b>{pool.pulls}</b> 抽<span>6★ <b>{len(pool.sixes)}</b></span>{spooks}</p></div>{rows}</div>'
    )


def _tile(label: str, value: object, unit: str = "", *lines: str) -> str:
    return (f"<div>{escape(label)}<b>{value}{f'<small>{unit}</small>' if unit else ''}</b>"
            + "".join(f"<p>{line}</p>" for line in lines) + "</div>")


def _pity_tile(pity: Pity) -> str:
    hard = pity.odds.hard
    return _tile(pity.label, pity.missed, f"/ {hard}", f"平均再抽 {pulls_to_six(pity.missed, pity.odds):.0f} 抽出六星",
                 f"下一抽 {pity.chance:g}%，最多 {max(1, hard - pity.missed)} 抽")


def rule_note(kind: KindSummary) -> str:
    """按本类的规则列出继承、清零的寻访，联动各期只列一次。"""
    rules = [rule for rule in gacha_table_data.rules.by_id.values() if rule.kind == kind.key]
    rules.extend(pool.policy for pool in kind.pools)
    shared = dict.fromkeys(r.label for r in rules if r.shared)
    single = dict.fromkeys(r.label for r in rules if not r.shared)
    notes = []
    if shared:
        note = SHARED_NOTE.format("、".join(shared))
        selections = dict.fromkeys(r.selection for r in rules if r.shared and r.group == KERNEL and r.selection)
        if selections:
            note += SELECTION_NOTE.format("、".join(selections))
        notes.append(note)
    if single:
        names = "、".join(name.removesuffix("寻访") for name in single) + "寻访" if all(
            name.endswith("寻访") for name in single) else "、".join(single)
        notes.append((SEPARATE_NOTE if shared else SINGLE_NOTE).format(names))
    return "；".join(notes)


def numbers(kind: KindSummary, label: str = "") -> str:
    """这一类卡池的统计数字。label：只看几个卡池时抽数前面写什么，空的写这一类的名字。"""
    spooks = f'<small>/</small> <span{" class=red" if kind.spooks else ""}>{kind.spooks}</span>' if kind.has_up else ""
    return (
        '<div class="sum">' + (_tile("卡池", len(kind.pools), "个") if label and len(kind.pools) > 1 else "") + _tile(label or kind.title, kind.pulls, "抽")
        + _tile("6★ / 歪" if kind.has_up else "6★", f"{len(kind.sixes)}{spooks}")
        + _tile("6★平均", "-" if kind.average is None else kind.average, "抽")
        + "".join(_pity_tile(pity) for pity in kind.pity) + "</div>"
    )


def tallied(sheet: Sheet) -> str:
    """只看一位 UP 时的统计数字。"""
    tally = sheet.tally
    return (
        '<div class="sum">' + _tile(f"{sheet.title}的限定池", tally.pools, "个") + _tile("抽数", tally.pulls, "抽") + _tile("抽到", tally.got, "个")
        + _tile("歪", tally.spooks, "个") + _tile("平均抽到 1 个", "-" if tally.average is None else f"{tally.average:.1f}", "抽") + "</div>"
    )


def note(summary: Summary, kinds: Iterable[KindSummary]) -> str:
    if not summary.since:
        return ""
    since = datetime.fromtimestamp(summary.since, CN).strftime("%Y-%m-%d")
    more = (f"含小黑盒导入 {summary.imported} 抽（只记六星、五星和抽数）" if summary.imported
            else "官方接口只提供最近几个月的记录，更早的抽数没有计入，第一个六星的抽数可能偏少；发送 /导入小黑盒 可补全")
    return (f'<div class="note"><b>记录自 {since} 起</b>，{more}。每个卡池从上往下，由新到旧。{escape('；'.join(map(rule_note, kinds)))}</div>')


def head(
    summary: Summary, sheet: Sheet, *, avatar_url: str, level: int | str, nickname: str, server: str, uid: str,
) -> str:
    split = "".join(f"<span>{TITLES[key]}<i>{kind.pulls}</i></span>" for key, kind in summary.kinds.items())
    part = f"<i>{escape(sheet.part)}</i>" if sheet.part else ""
    level_html = f'<span class="lv">{escape(str(level))}</span>' if level != "" else ""
    return (
        f'<div class="ak-head gh"><span class="ak-corner tl"></span>'
        f'<div class="k"><span>Arknights · Headhunting Record</span><span class="sheet"><b>{escape(sheet.title)}</b>{part}</span></div>'
        f'<div class="who"><div class="avatar">{_img(avatar_url) if avatar_url else ""}{level_html}</div>'
        f'<div><h1>{escape(nickname)}</h1><p><span class="ak-tag b">{escape(server)}</span>'
        f'<span class="uid">UID {escape(uid)}</span></p></div></div>'
        f'<div class="code">TOTAL<b>{summary.pulls}</b>抽<div class="split">{split}</div></div></div>'
    )


def page_html(
    summary: Summary, key: str, sheet: Sheet, *, avatar, avatar_url: str, level, nickname: str, server: str, uid: str, now: float,
) -> str:
    """一张图。`key` 是 KINDS 的键。"""
    kinds, counted = [summary.kinds[key]], ""
    if sheet.picked:  # 只看几个卡池时，他们是哪几类就写哪几类的保底规则
        kinds = [KindSummary(one, [pool for pool in sheet.picked if pool.kind == one], []) for one in dict.fromkeys(pool.kind for pool in sheet.picked)]
        counted = numbers(KindSummary(key, sheet.picked, []), "抽数")
    return (
        f'<!doctype html><html><head><meta charset="utf-8"><style>{ark_theme.css()}{RARITY_VARS}{CSS}</style></head><body class="ak"><div class="page">'
        + head(summary, sheet, avatar_url=avatar_url, level=level, nickname=nickname, server=server, uid=uid)
        + (note(summary, kinds) + (counted or (tallied(sheet) if sheet.tally else numbers(*kinds))) if sheet.number == 1 else "")
        + "".join(pool_block(part, avatar, now) for part in sheet.parts)
        + ark_theme.foot(f"数据来源 森空岛 · 生成时间 {datetime.fromtimestamp(now, CN):%Y-%m-%d %H:%M}")
        + "</div></body></html>"
    )


# ── 分页 ──────────────────────────────────────────────────────


def avatar_ids(sheet: Sheet) -> set[str]:
    """这张图上要用到的干员头像。"""
    ids = {char_id for part in sheet.parts for char_id in part.pool.up_six}
    for six in (row.six for part in sheet.parts for row in part.rows if row.six):
        ids |= {six.char_id, *(char_id for char_id, _ in six.fives)}
    return ids


def _sheets(title: str, pools: list[PoolView], **only: Any) -> list[Sheet]:
    pages = paginate([Part(pool, timeline(pool)) for pool in pools], FIRST_HEAD, LATER_HEAD, POOL_HEAD)
    return [Sheet(title, parts, number, len(pages), **only) for number, parts in enumerate(pages, 1)]


def sheets(kind: KindSummary) -> list[Sheet]:
    """一类卡池的各张图。"""
    return _sheets(kind.title, kind.pools)


def sheets_picked(pools: list[PoolView], title: str) -> list[Sheet]:
    """只看这几个卡池的各张图。"""
    return _sheets(title, pools, picked=pools)


def pool_names() -> set[str]:
    """游戏表里写得出名字的卡池和各种寻访的叫法。多数标准、中坚寻访在表里是同一句通用的话，不算。"""
    rules = gacha_table_data.rules
    kinds = {name for rule in rules.by_id.values() for name in (rule.label, rule.selection)}
    return (kinds | {pool.gachaPoolName for pool in gacha_table_data.gacha_table}) - {rules.generic, ""}


def limited_ups() -> set[str]:
    """当过限定池 UP 的六星：限定寻访和联动寻访。和限定干员同期 UP 的常驻干员也在里面。"""
    kinds = {pool.gachaPoolId: gacha_table_data.rules.get(pool.gachaPoolId, pool.gachaRuleType).kind for pool in gacha_table_data.gacha_table}
    return {char_id for pool_id, ups in ark_ups().items() if kinds.get(pool_id) == LIMITED_KEY for char_id in ups}


def sheets_of(kind: KindSummary, char_id: str, name: str) -> list[Sheet]:
    """限定池里 UP 有他的那几个，各张图；没抽过时是空的。"""
    pools = [pool for pool in kind.pools if char_id in pool.up_six]
    if not pools:
        return []
    got = sum(1 for pool in pools for six in pool.sixes if six.char_id == char_id)
    tally = Tally(len(pools), sum(pool.pulls for pool in pools), got, sum(pool.spooks for pool in pools))
    return _sheets(name, pools, tally=tally)
