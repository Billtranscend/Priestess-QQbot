"""/mrfz抽卡记录 的图：明日方舟终端风格（plugins/ark_theme），版式照 /zmd抽卡记录。

一张图只放一类卡池（限定池、常驻池、中坚池）。卡池多了先分成两列、三列，再分到几张图里，
排法和高度上限沿用 plugins/skland_ef_theme/gacha.py 的 arrange。页面在这里拼成 HTML（文字一律转义），
用 ef_theme.render_page 截图。

保底按游戏规则（PRTS「寻访规则」，和 heybox_import/ark_plan.py 一致）：
  标准寻访（常驻、限时、定向甄选）共用一条保底，中坚寻访和中坚甄选共用一条；
  限定、联动、跨年欢庆、归航和新手寻访每个卡池自己计，卡池结束就清零。
每个六星记下它用了多少抽，共用保底的卡池接着前面卡池垫的抽数算。
六星概率：连续 50 抽没有六星之后每抽加 2%（第 51 抽 4%，第 99 抽必出）。
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from html import escape
from operator import itemgetter

from plugins import ark_theme
from plugins.ark_tables import DEFAULT_ODDS, KERNEL, Odds, PoolRule, gacha_table_data
from plugins.skland.services.gacha import ARK_SIX, ArkPool, Pull

CN = timezone(timedelta(hours=8))
FIVE = 4  # 官方的稀有度从 0 算起
KINDS = (("limited", "限定池"), ("standard", "常驻池"), ("kernel", "中坚池"))
TITLES = dict(KINDS)
SHARED_NOTE = "{}的保底在各期之间继承"
SINGLE_NOTE = "{}的保底每期单独计算，卡池结束清零"
SELECTION_NOTE = "，{}也接着算"
SEPARATE_NOTE = "{}单独计算"
PITY_LABEL = "{}保底"
LUCKY, UNLUCKY = 10, 70  # 不超过 10 抽出的标“超欧”，70 抽以上的标“超非”
COLUMN_COUNTS = (1, 3)  # 一列放得下就一列，放不下直接排三列（不排两列：图短一些）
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
            view.sixes.append(Six(pull.item_id, pull.name, pull.ts, missed, up, pull.is_new, list(fives.items())))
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
.page { padding: 18px; }

/* header plate */
.ak-head.gh { padding: 14px 22px 26px 30px; }
.ak-head.gh .k { display: flex; flex-wrap: wrap; align-items: center; gap: 6px 12px; font-size: 12px; letter-spacing: 3px; }
.ak-head.gh .sheet { display: inline-flex; align-items: stretch; font-family: var(--ak-cjk); font-size: 14px; font-weight: 900;
  letter-spacing: 0; line-height: 20px; text-transform: none; }
.ak-head.gh .sheet b { padding: 0 9px; background: var(--ak-blue); color: #fff; }
.ak-head.gh .sheet i { font-style: normal; font-family: var(--ak-num); font-weight: 700; padding: 0 7px; border: 1px solid var(--ak-blue);
  color: var(--ak-blue); letter-spacing: 1px; line-height: 18px; }
.ak-head.gh .code { top: 14px; right: 22px; font-size: 12px; }
.ak-head.gh .code b { font-size: 38px; line-height: 1.05; }
.ak-head.gh .code b small { font-family: var(--ak-cjk); font-size: 16px; font-weight: 700; color: var(--ak-blue); margin-left: 4px; letter-spacing: 0; }
.ak-head.gh .code .split { display: flex; justify-content: flex-end; gap: 14px; margin-top: 4px; font-family: var(--ak-cjk);
  font-size: 12px; letter-spacing: 0; color: var(--ak-sub); }
.ak-head.gh .code .split i { font-style: normal; font-family: var(--ak-num); font-weight: 700; font-size: 18px; color: #fff; margin-left: 4px; }
.who { display: flex; gap: 14px; align-items: center; margin-top: 12px; }
.who .avatar { position: relative; width: 56px; height: 56px; flex: none; border: 1px solid var(--ak-line-2); background: var(--ak-panel-2); }
.who .avatar img { width: 54px; height: 54px; object-fit: cover; }
.who .avatar .lv { position: absolute; right: -7px; bottom: -7px; min-width: 26px; height: 18px; padding: 0 4px; background: #101012;
  border: 1px solid var(--ak-blue); font-family: var(--ak-num); font-weight: 700; font-size: 14px; line-height: 16px; text-align: center; color: #fff; }
.who h1 { margin-top: 0; font-size: 26px; line-height: 1.15; }
.who p { margin-top: 5px; display: flex; gap: 8px; align-items: center; white-space: nowrap; }
.who .uid { font-family: var(--ak-num); font-size: 16px; letter-spacing: .5px; }

/* note bar */
.note { display: flex; flex-wrap: wrap; align-items: center; gap: 3px 14px; margin-top: 10px; padding: 6px 12px; background: var(--ak-panel);
  border: 1px solid var(--ak-line); border-left: 4px solid var(--ak-blue); font-size: 12px; line-height: 17px; color: var(--ak-sub); }
.note b { color: #fff; font-weight: 900; }

/* summary tile */
.stats { display: flex; gap: 10px; margin-top: 12px; }
.stat { flex: 1 1 0; min-width: 0; display: flex; flex-direction: column; background: var(--ak-panel); border: 1px solid var(--ak-line);
  border-top: 2px solid var(--ak-blue); padding: 8px 12px 10px; }
.stat h4 { display: flex; align-items: center; gap: 7px; font-size: 14px; font-weight: 900; color: #fff; }
.stat h4:before { content: ""; width: 4px; height: 13px; background: var(--ak-blue); }
.stat .big { margin-top: 4px; font-family: var(--ak-num); font-weight: 700; font-size: 34px; line-height: 1.05; color: #fff; }
.stat .big small { font-family: var(--ak-cjk); font-size: 13px; font-weight: 400; color: var(--ak-sub); margin-left: 3px; }
.stat .kv { display: flex; gap: 8px; margin-top: 6px; }
.stat .kv > div { flex: 1 1 0; }
.stat .kv b { display: block; font-family: var(--ak-num); font-weight: 700; font-size: 20px; line-height: 1.1; white-space: nowrap; color: #fff; }
.stat .kv b i { font-style: normal; color: var(--ak-faint); margin: 0 2px; }
.stat .kv small { display: block; font-size: 11px; color: var(--ak-sub); white-space: nowrap; }
.six { color: var(--r6); }
.spook { color: var(--ak-red); }
.pity-meter { margin-top: 8px; }
.pity-meter .pl { display: flex; justify-content: space-between; align-items: baseline; gap: 6px; font-size: 11px; color: var(--ak-sub); margin-bottom: 3px; }
.pity-meter .pl span:first-child { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.pity-meter .pl span:last-child { font-family: var(--ak-num); font-weight: 700; font-size: 15px; color: #fff; white-space: nowrap; }
.pity-meter .pl span:last-child em { font-style: normal; font-size: 12px; color: var(--ak-sub); margin-left: 4px; }
.meter { height: 7px; background: #1b1b1e; border: 1px solid var(--ak-line-2); }
.meter u { display: block; height: 100%; }
.ahead { display: flex; justify-content: space-between; gap: 8px; margin-top: 3px; font-size: 12px; line-height: 18px; color: var(--ak-sub); white-space: nowrap; }
.ahead b { font-family: var(--ak-num); font-size: 15px; color: #fff; }
.ahead span:last-child { color: var(--ak-faint); }
.stat .rule { margin-top: 7px; font-size: 10px; line-height: 1.4; color: var(--ak-faint); }

/* pool columns */
.cols { display: flex; gap: 10px; align-items: flex-start; margin-top: 14px; }
.col { flex: 0 0 var(--col); min-width: 0; display: flex; flex-direction: column; gap: 10px; }
.col > h3 { display: flex; align-items: center; gap: 8px; padding: 7px 12px; font-size: 16px; font-weight: 900; color: #fff; white-space: nowrap;
  background: linear-gradient(90deg, #2c2c30, var(--ak-panel) 70%); border: 1px solid var(--ak-line); }
.col > h3:before { content: ""; width: 4px; height: 15px; background: var(--ak-blue); }

/* one pool */
.pool { background: var(--ak-panel); border: 1px solid var(--ak-line); }
.pool .ph { position: relative; display: flex; align-items: center; gap: 8px; padding: 7px 8px 7px 13px; background: #101012;
  border-bottom: 1px solid var(--ak-line-2); }
.pool .ph:before { content: ""; position: absolute; left: 0; top: 0; bottom: 0; width: 4px; background: var(--ak-blue); }
.pool.limited .ph:before { background: var(--r6); }
.pool .pn { flex: 1 1 auto; min-width: 0; }
.pool .pn b { display: block; font-size: 14px; font-weight: 900; line-height: 1.25; color: #fff; }
.pool .pn .d { display: block; margin-top: 1px; font-family: var(--ak-num); font-weight: 600; font-size: 11px; letter-spacing: .5px; color: var(--ak-faint); }
.pool .up { display: flex; align-items: center; gap: 3px; margin-top: 4px; flex-wrap: wrap; }
.pool .up span { font-family: var(--ak-num); font-weight: 700; font-size: 11px; line-height: 14px; padding: 0 4px; background: var(--ak-blue-2);
  border: 1px solid var(--ak-blue); color: #fff; }
.pool .up img { width: 20px; height: 20px; object-fit: cover; background: var(--ak-panel-2); border: 1px solid var(--ak-line-2); }
.pool .pc { flex: none; display: flex; align-items: baseline; gap: 2px; padding: 1px 7px; background: var(--ak-blue-2); border: 1px solid var(--ak-blue); color: #fff; }
.pool .pc b { font-family: var(--ak-num); font-weight: 700; font-size: 20px; line-height: 1.1; }
.pool .pc small { font-size: 11px; }
.pool .ps { display: flex; border-bottom: 1px solid var(--ak-line-2); background: var(--ak-panel-2); }
.pool .ps > div { flex: 1 1 0; text-align: center; padding: 5px 4px 4px; }
.pool .ps > div + div { border-left: 1px solid var(--ak-line); }
.pool .ps b { display: block; font-family: var(--ak-num); font-weight: 700; font-size: 19px; line-height: 1.1; color: #fff; }
.pool .ps b i { font-style: normal; color: var(--ak-faint); margin: 0 2px; }
.pool .ps small { display: block; font-size: 11px; color: var(--ak-sub); }
.pool .tint { padding: 5px 8px; border-bottom: 1px solid var(--ak-line); font-size: 14px; font-weight: 700; line-height: 20px; color: #fff; }
.pool .tint i { display: inline-block; padding: 0 8px; margin-right: 7px; font-style: normal; background: rgba(255,138,31,.22); border: 1px solid var(--r6); }

/* six-star rows, newest on top */
.rec { padding: 5px 8px 6px; border-top: 1px solid var(--ak-line); }
.recs > .rec:first-child { border-top: 0; }
.rec.multi { background: rgba(255,138,31,.10); }
.rec.lead { border-left: 3px solid var(--r6); padding-left: 5px; }
.rec .grp { margin-bottom: 3px; }
.rec .grp span { display: inline-block; font-size: 14px; font-weight: 700; line-height: 20px; padding: 0 8px; background: var(--r6); color: #101012; }
.rec.carry { padding: 4px 8px; font-size: 11px; color: var(--ak-faint); border-top: 1px dashed var(--ak-line-2); }
.rec.none { padding: 8px; font-size: 12px; color: var(--ak-faint); }
.rr { display: flex; gap: 8px; align-items: flex-start; }
.ra { flex: none; width: 34px; display: flex; flex-direction: column; align-items: center; }
.ra .av { width: 34px; height: 34px; object-fit: cover; background: var(--ak-panel-2); border: 1px solid var(--ak-line-2); border-bottom: 3px solid var(--r6); }
.ra .date { margin-top: 1px; font-family: var(--ak-num); font-weight: 600; font-size: 11px; line-height: 12px; color: var(--ak-faint); }
.rb { flex: 1 1 auto; min-width: 0; display: flex; flex-direction: column; gap: 3px; }
.rn { display: flex; align-items: center; gap: 4px; flex-wrap: wrap; }
.rn b { font-size: 14px; line-height: 17px; font-weight: 900; color: #fff; margin-right: 2px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; max-width: 100%; }
.t { display: inline-block; font-size: 10px; line-height: 13px; padding: 0 4px; border: 1px solid var(--ak-line-2); color: var(--ak-sub); white-space: nowrap; }
.t.up { background: var(--ak-blue-2); border-color: var(--ak-blue); color: #fff; font-family: var(--ak-num); font-weight: 700; font-size: 11px; }
.t.spk { background: var(--ak-red); border-color: var(--ak-red); color: #fff; }
.t.new { font-family: var(--ak-num); font-weight: 700; font-size: 11px; color: var(--ak-yellow); border-color: var(--ak-yellow); }
.t.lucky { border-color: var(--ak-green); color: var(--ak-green); }
.t.unlucky { border-color: var(--ak-red); color: var(--ak-red); }

/* pulls bar: blue = before soft pity, yellow = soft pity (51+), red = 71+ */
.bar { height: 17px; display: flex; align-items: center; min-width: 44px; }
.bar span { font-family: var(--ak-num); font-weight: 700; font-size: 14px; line-height: 15px; padding: 0 5px; white-space: nowrap; color: #fff; }
.lo { background: var(--ak-blue-2); border: 1px solid var(--ak-blue); }
.mid { background: #8a6d10; border: 1px solid var(--ak-yellow); }
.hi { background: #8c2a1c; border: 1px solid var(--ak-red); }
.meter u.lo { background: var(--ak-blue); } .meter u.mid { background: var(--ak-yellow); } .meter u.hi { background: var(--ak-red); }
.fives { display: flex; flex-wrap: wrap; gap: 3px; }
.fives div { position: relative; }
.fives img { width: 22px; height: 22px; object-fit: cover; background: var(--ak-panel-2); border: 1px solid var(--ak-line-2); border-bottom: 2px solid var(--r5); }
.fives span { position: absolute; right: 0; bottom: 0; min-width: 10px; height: 10px; line-height: 10px; text-align: center;
  font-family: var(--ak-num); font-weight: 700; font-size: 9px; background: #101012; color: #fff; }

/* one column: the header and the tiles stack */
.page.narrow .ak-head.gh { padding: 14px 14px 24px 22px; }
.page.narrow .ak-head.gh .code { position: static; text-align: left; margin-top: 10px; }
.page.narrow .ak-head.gh .code b { display: inline-block; margin-left: 8px; font-size: 28px; }
.page.narrow .ak-head.gh .code .split { justify-content: flex-start; flex-wrap: wrap; gap: 2px 12px; font-size: 11px; }
.page.narrow .ak-head.gh .code .split i { font-size: 15px; }
.page.narrow .ak-head.gh .k { font-size: 11px; letter-spacing: 1.2px; }
.page.narrow .who h1 { font-size: 22px; word-break: break-all; }
.page.narrow .who .uid { font-size: 15px; letter-spacing: 0; }
.page.narrow .note { font-size: 11px; line-height: 16px; padding: 6px 10px; }
.page.narrow .ak-foot { flex-direction: column; align-items: flex-start; gap: 2px; }
"""
RARITY_VARS = f":root {{ --r6: {ark_theme.RARITY_COLOR[6]}; --r5: {ark_theme.RARITY_COLOR[5]}; }}"


def _md(ts: int) -> str:
    return datetime.fromtimestamp(ts, CN).strftime("%m-%d") if ts else ""


def _span(pool: PoolView) -> str:
    if not pool.opened:
        return ""
    end = datetime.fromtimestamp(pool.closed, CN) if pool.closed else None
    start = datetime.fromtimestamp(pool.opened, CN)
    return start.strftime("%Y.%m.%d") + (end.strftime(" - %m.%d") if end and end.year == start.year else end.strftime(" - %Y.%m.%d") if end else "")


def _level(pulls: int, odds: Odds) -> str:
    return "hi" if pulls > UNLUCKY else "mid" if pulls > odds.soft else "lo"


def _img(url: str, cls: str = "") -> str:
    return f'<img src="{escape(url)}"{f" class={chr(34)}{cls}{chr(34)}" if cls else ""}>'


def _six_row(six: Six, avatar, odds: Odds) -> str:
    tags = []
    if six.up is True:
        tags.append('<span class="t up">UP</span>')
    elif six.up is False:
        tags.append('<span class="t spk">歪</span>')
    if six.new:
        tags.append('<span class="t new">NEW</span>')
    if six.pulls <= LUCKY:
        tags.append('<span class="t lucky">超欧</span>')
    elif six.pulls >= UNLUCKY:
        tags.append('<span class="t unlucky">超非</span>')
    width = min(100, 18 + six.pulls / odds.hard * 82)
    fives = "".join(f'<div>{_img(avatar(char_id))}{f"<span>{count}</span>" if count > 1 else ""}</div>' for char_id, count in six.fives)
    group = f'<div class="grp"><span>十连 {six.batch} 金</span></div>' if six.lead else ""
    classes = "rec" + (" multi" if six.batch > 1 else "") + (" lead" if six.lead else "")
    return (
        f'<div class="{classes}">{group}<div class="rr">'
        f'<div class="ra">{_img(avatar(six.char_id), "av")}<span class="date">{_md(six.ts)}</span></div>'
        f'<div class="rb"><div class="rn"><b>{escape(six.name)}</b>{"".join(tags)}</div>'
        f'<div class="bar {_level(six.pulls, odds)}" style="width: {width:.1f}%"><span>{six.pulls}抽</span></div>'
        + (f'<div class="fives">{fives}</div>' if fives else "")
        + "</div></div></div>"
    )


def pool_card(pool: PoolView, avatar, now: float) -> str:
    ended = not pool.shared and 0 < pool.closed <= now  # 自己计保底的卡池结束后清零
    up = "".join(_img(avatar(char_id)) for char_id in pool.up_six)
    up_html = f'<div class="up"><span>UP</span>{up}</div>' if up else ""
    span = _span(pool)
    six_label = "6★/歪" if pool.up_six else "6★"
    spooks = f'<i>/</i><span class="spook">{pool.spooks}</span>' if pool.up_six else ""
    rows = [_six_row(six, avatar, pool.policy.odds) for six in reversed(pool.sixes)]
    if pool.shared and pool.carried:
        rows.append(f'<div class="rec carry">接着前面卡池已垫的 {pool.carried} 抽算</div>')
    if not pool.sixes:
        rows.insert(0, '<div class="rec none">没有六星</div>')
    tint = '<div class="tint"><i>橙底</i>十连多金</div>' if any(six.batch > 1 for six in pool.sixes) else ""
    return (
        f'<div class="pool {pool.kind}"><div class="ph"><div class="pn"><b>{escape(pool.name)}</b>'
        + (f'<span class="d">{span}</span>' if span else "")
        + f'{up_html}</div><div class="pc"><b>{pool.pulls}</b><small>抽</small></div></div>'
        f'<div class="ps"><div><b><span class="six">{len(pool.sixes)}</span>{spooks}</b><small>{six_label}</small></div>'
        f'<div><b>{pool.left}</b><small>{"结束时已垫" if ended else "已垫"}</small></div></div>{tint}'
        f'<div class="recs">{"".join(rows)}</div></div>'
    )


def _meter(pity: Pity) -> str:
    hard = pity.odds.hard
    average = pulls_to_six(pity.missed, pity.odds)
    return (
        f'<div class="pity-meter"><div class="pl"><span>{escape(pity.label)}</span><span>{pity.missed}/{hard}<em>下一抽 {pity.chance:g}%</em></span></div>'
        f'<div class="meter"><u class="{_level(pity.missed, pity.odds)}" style="width: {min(100, pity.missed / hard * 100):.0f}%"></u></div>'
        f'<div class="ahead"><span>平均再抽 <b>{average:.0f}</b> 抽出六星</span><span>最多 {max(1, hard - pity.missed)}</span></div></div>'
    )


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


def tile(kind: KindSummary) -> str:
    sixes = len(kind.sixes)
    spooks = f'<i>/</i><span class="spook">{kind.spooks}</span>' if kind.has_up else ""
    average = "-" if kind.average is None else f"{kind.average}"
    return (
        f'<div class="stat"><h4>{kind.title}</h4><div class="big">{kind.pulls}<small>抽</small></div>'
        f'<div class="kv"><div><b><span class="six">{sixes}</span>{spooks}</b><small>{"6★/歪" if kind.has_up else "6★"}</small></div>'
        f'<div><b>{average}</b><small>平均几抽一个6★</small></div></div>'
        + "".join(_meter(pity) for pity in kind.pity)
        + f'<div class="rule">{escape(rule_note(kind))}</div></div>'
    )


def note(summary: Summary) -> str:
    if not summary.since:
        return ""
    since = datetime.fromtimestamp(summary.since, CN).strftime("%Y-%m-%d")
    more = (f"含小黑盒导入 {summary.imported} 抽（只记六星、五星和抽数）" if summary.imported
            else "官方接口只提供最近几个月的记录，更早的抽数没有计入，第一个六星的抽数可能偏少；发送 /导入小黑盒 可补全")
    return f'<div class="note"><b>记录自 {since} 起</b><span>{more}</span></div>'


def head(
    summary: Summary, sheet, *, avatar_url: str, level: int | str, nickname: str, server: str, uid: str,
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
        f'<div class="code">TOTAL<b>{summary.pulls}<small>抽</small></b><div class="split">{split}</div></div></div>'
    )


def page_html(
    summary: Summary, sheet, *, avatar, avatar_url: str, level, nickname: str, server: str, uid: str, now: float,
) -> str:
    """一张图：`sheet` 是 skland_ef_theme.gacha.Sheet（kind 为 KINDS 的键，各列的 Section.pools 是 PoolView）。"""
    columns = "".join(
        '<div class="col">' + "".join(f"<h3>{escape(section.title)}</h3>" + "".join(pool_card(pool, avatar, now) for pool in section.pools) for section in column.sections) + "</div>"
        for column in sheet.columns
    )
    tiles = f'<div class="stats">{tile(summary.kinds[sheet.kind])}</div>' if sheet.tiles else ""
    narrow = " narrow" if len(sheet.columns) == 1 else ""
    return (
        f'<!doctype html><html><head><meta charset="utf-8"><style>{ark_theme.css()}{RARITY_VARS}{CSS}'
        f":root {{ --col: {sheet.col_width}px; }}</style></head><body class=\"ak\">"
        f'<div class="page{narrow}" style="width: {sheet.page_width}px; padding: {sheet.padding}px;">'
        + head(summary, sheet, avatar_url=avatar_url, level=level, nickname=nickname, server=server, uid=uid)
        + note(summary) + tiles + f'<div class="cols">{columns}</div>'
        + ark_theme.foot(f"数据来源 森空岛 · 生成时间 {datetime.fromtimestamp(now, CN):%Y-%m-%d %H:%M}")
        + "</div></body></html>"
    )


# ── 排版和出图 ────────────────────────────────────────────────

_MEASURE = """async () => {
  await document.fonts.ready;
  const pools = [...document.querySelectorAll('.pool')].map(e => e.getBoundingClientRect().height);
  return {total: document.documentElement.scrollHeight, pools};
}"""


def avatar_ids(pools: list[PoolView]) -> set[str]:
    """这些卡池的图上要用到的干员头像。"""
    ids = {char_id for pool in pools for char_id in pool.up_six}
    for pool in pools:
        for six in pool.sixes:
            ids.add(six.char_id)
            ids.update(char_id for char_id, _ in six.fives)
    return ids


async def measure(html: str, width: int) -> tuple[list[float], float]:
    """（每个卡池卡片的高度，页面其余部分的高度）：所有卡池放在同一列时，在浏览器里排好版但不截图。"""
    from pathlib import Path

    from plugins import browser
    from plugins.skland_ef_theme.gacha import COLUMN_GAP

    async with browser.new_page(viewport={"width": width, "height": 1}) as page:
        await page.goto(Path.cwd().as_uri())  # file:// 页面才能加载本地字体
        await page.set_content(html, wait_until="domcontentloaded")
        sizes = await page.evaluate(_MEASURE)
    heights = [float(h) for h in sizes["pools"]]
    return heights, float(sizes["total"]) - sum(heights) - COLUMN_GAP * max(0, len(heights) - 1)


async def sheets(summary: Summary, key: str, draw, pools: list[PoolView] | None = None) -> list:
    """一类卡池的图（`pools` 默认是这一类全部卡池）：先量各卡池的高度，再按 arrange 分列、分图。
    `draw(sheet)` 给出这张图的 HTML。"""
    from loguru import logger

    from plugins.skland_ef_theme.gacha import MAX_COLUMNS, SCALE, Column, Section, Sheet, arrange

    kind = summary.kinds[key]
    pools, title = pools if pools is not None else kind.pools, kind.title
    whole = Sheet(key, title, [Column([Section(title, pools)])], (key,))
    try:
        heights, chrome = await measure(draw(whole), whole.page_width)
        pictures = arrange(heights, chrome, COLUMN_COUNTS) if len(heights) == len(pools) else [[list(range(len(pools)))]]
    except Exception as e:  # 一列很高也仍然是一张正确的图
        logger.warning(f"Arknights gacha page: layout not measured ({type(e).__name__})")
        pictures = [[list(range(len(pools)))]]
    several = len(pictures) > 1  # 这时每张图都按三列定尺寸，最后一张也是
    return [
        Sheet(key, title, [Column([Section(title if not i else f"{title} 续", [pools[j] for j in run])]) for i, run in enumerate(runs)],
              (key,) if n == 1 else (), f"{n}/{len(pictures)}" if several else "", SCALE[MAX_COLUMNS] if several else 0.0)
        for n, runs in enumerate(pictures, 1)
    ]
