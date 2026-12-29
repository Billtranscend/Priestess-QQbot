"""欧非榜的图：每个榜前十和后十，两款游戏同一套标记，各用自己的样式（Look）。"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from html import escape
from typing import TYPE_CHECKING
from zoneinfo import ZoneInfo

from .ranking import EVEN, Board

if TYPE_CHECKING:
    from .ranking import Game

TOP = 10  # 欧 / 非每张表的行数
HERE = "<s>本群</s>"
BY_EVEN = f"按折合抽数排：都当成出了\u00a0{EVEN}\u00a0个\u00a0UP\u00a0来比，平均几抽出一个，越少越欧"
BY_AVERAGE = "按平均几抽出一个\u00a0UP\u00a0排（抽数\u00a0÷\u00a0UP\u00a0数），一样时\u00a0UP\u00a0多的在前"


@dataclass(frozen=True)
class Look:
    """一款游戏的图的样式：主题的部件，加上本插件的 CSS（两款游戏的 CSS 用同样的类名）。"""

    css: str  # 整页的 CSS
    body: str  # <body> 的 class
    sec: str  # 分区面板的 class
    head: Callable[[str, str, str, str], str]  # (英文标题, 标题, 副标题, 日期) -> 标题板
    foot: Callable[[str], str]
    width: int
    scale: float
    quality: int


def _name(entry) -> str:
    """名字和「本群」标记；名字太长时只截名字（CSS 的 td.nm em），标记始终完整。"""
    return f"<div><em>{escape(entry.name)}</em>{HERE if entry.local else ''}</div>"


def _heads(board: Board) -> str:
    """列名：第一列是排名的依据，用大字。"""
    first, second = ("平均几抽一个 UP", "") if board.by_average else ("折合抽数", '<td class="avg">实际平均</td>')
    return f'<tr class="heads"><td class="rk"></td><td class="nm"></td><td class="val">{first}</td>{second}<td class="cnt">UP 数</td></tr>'


def _rows(board: Board, entries: list, mean: float, requester: int | None) -> str:
    """按显示的顺序，每张表从 1 数起；平均抽数和 UP 数都一样的并列。"""
    rows, place, before = [], 0, None
    for shown, e in enumerate(entries, 1):
        numbers = board.avg(e), board.count(e)
        place, before = place if numbers == before else shown, numbers
        average = "" if board.by_average else f'<td class="avg">{board.avg(e):.1f}</td>'
        rows.append(
            f'<tr class="p{place}{" me" if e.owner == requester else ""}"><td class="rk"><span>{place}</span></td><td class="nm">{_name(e)}</td>'
            f'<td class="val"><b>{board.pulls(e, mean):.1f}</b></td>{average}<td class="cnt">{board.count(e)}</td></tr>')
    return "".join(rows)


def _tables(look: Look, board: Board, ranked: list, requester: int | None) -> str:
    """某个榜最欧的十人和最非的十人，并排显示；上榜不到二十人时两张表各列一半，同一个人不会两边都有。"""

    mean = board.mean(ranked)
    half = min(TOP, -(-len(ranked) // 2))
    # 并列的人多到一张表放不下时，先放查询的人：他那一行写着前十名里的名次，表里就得有他
    ordered = sorted(ranked, key=lambda e: (board.pulls(e, mean), -board.count(e), e.owner != requester))
    lucky = ordered[:half]
    unlucky = sorted(ordered[half:], key=lambda e: (-board.pulls(e, mean), -board.count(e), e.owner != requester))[:TOP]

    def table(title: str, kind: str, entries: list) -> str:
        return (
            f'<div class="{look.sec} {kind}"><h3>{board.pool} · {title}<small>{kind.upper()} · TOP {len(entries)}</small></h3>'
            f'<table{' class="plain"' if board.by_average else ""}>{_heads(board)}{_rows(board, entries, mean, requester)}</table></div>'
        )

    return f'<div class="pair">{table("欧皇榜", "lucky", lucky)}{table("非酋榜", "unlucky", unlucky)}</div>'


def _mine(board: Board, ranked: list, entries: list, requester: int | None) -> str:
    """一行字，写出查询者在某个榜上的名次；没有保存的记录时为空。"""
    if not any(e.owner == requester for e in entries):
        return ""
    label = f"你的{board.pool}排名："
    me = next((e for e in ranked if e.owner == requester), None)
    if me is None:
        return f"<div>{label}<em>{board.unranked}</em></div>"
    mean = board.mean(ranked)
    place = 1 + sum((board.pulls(e, mean), -board.count(e)) < (board.pulls(me, mean), -board.count(me)) for e in ranked)
    kind, actual = ("平均", "") if board.by_average else ("折合", f"实际平均 {board.avg(me):.1f} 抽，")
    return (
        f"<div><span>{label}第 <b>{place}</b> / <i>{len(ranked)}</i> 名，</span>"
        f"<span>{kind} <b>{board.pulls(me, mean):.1f}</b> 抽出{board.target}（{actual}共 <i>{board.count(me)}</i> {board.measure}）</span>"
        f"<span>{_beats(board, ranked, mean, me)}</span></div>"
    )


def _beats(board: Board, ranked: list, mean: float, me) -> str:
    """“，比 x% 的人欧”：榜上其他人里没他欧的占比，保留一位小数（向下取）；榜上只有他一人时为空。"""
    others = [e for e in ranked if e is not me]
    if not others:
        return ""
    worse = sum(board.pulls(e, mean) > board.pulls(me, mean) for e in others)
    tenths = worse * 1000 // len(others)
    return f"，比 <b>{tenths // 10}.{tenths % 10}%</b> 的人欧"


# 公式用 MathML 排（浏览器自带，和 LaTeX 排出来的一样：分数线、随内容伸长的根号、上标）
def _t(words: str) -> str:
    return f"<mtext>{words}</mtext>"


def _o(sign: str) -> str:
    return f"<mo>{sign}</mo>"


def _sqrt(inside: str) -> str:
    return f"<msqrt><mrow>{inside}</mrow></msqrt>"


def _frac(top: str, bottom: str) -> str:
    return f"<mfrac><mrow>{top}</mrow><mrow>{bottom}</mrow></mfrac>"


def _math(body: str, block: bool = True) -> str:
    return f'<math{" display=\"block\"" if block else ""}><mrow>{body}</mrow></math>'


def _how(look: Look, boards: list[tuple[Board, list]]) -> str:
    """折合抽数怎么算：公式，以及拿每个榜第一名的数字算一遍。"""
    examples = ""
    for board, ranked in boards:
        mean = board.mean(ranked)
        if board.pulls(first := ranked[0], mean) == 1:  # 算到 1 抽以下的，式子对不上
            continue
        examples += (
            f"<div>{board.pool}第 1 名：{mean:.1f} − ({mean:.1f} − {board.avg(first):.1f}) × √({board.count(first)} ÷ {EVEN})"
            f" ≈ <b>{board.pulls(first, mean):.1f}</b></div>")
    return f"""<div class="{look.sec} how"><h3>折合抽数怎么算<small>HOW IT WORKS</small></h3>
<div class="eq">{_math(_t("折合抽数") + _o("=") + _t("全服平均") + _o("−") + _o("(") + _t("全服平均") + _o("−") + _t("他的平均") + _o(")") + _o("×") + _sqrt(_t(f"UP 数 ÷ {EVEN}")))}</div>
<div class="eq">{_math(_t("全服平均") + _o("=") + _frac(_o("∑") + _t("每人的抽数"), _o("∑") + _t("每人的 UP 数")))}</div>
<p>UP 出得越多，平均数越靠得住：出了四十个还比别人省二十抽，比只出四个就省二十抽难得多。所以把大家都折合成出了 {EVEN} 个 UP 来比：不到 {EVEN} 个的，和全服平均的差距缩小；超过 {EVEN} 个的，差距放大；正好 {EVEN} 个的，就是他的实际平均。最少算 1 抽。</p>
<div class="nums">{examples}</div></div>"""


def _scope(game: Game) -> str:
    """近期榜算的是哪几个池。"""
    return "".join(f"<div>{pool}：{' 和 '.join(f'<em>{escape(each.label)}</em>' for each in chosen)}</div>" for pool, chosen in game.recent.items() if chosen)


def render_overview(game: Game, entries: list, requester: int | None, recent: bool = False) -> str | None:
    """这款游戏的每个榜（recent：近期榜），各列前十和后十；主榜上一个能排名的人都没有时为 None。"""
    listed = game.recent_boards if recent else game.boards
    boards = [(b, ranked) for b in listed if (ranked := b.ranked(entries))]
    if not boards or boards[0][0] is not listed[0]:
        return None
    look = game.look
    tiles = "".join(
        f'<div>{b.pool}上榜<b>{len(ranked)}</b></div><div class="hl">{b.pool}平均 UP 抽数<br><b>{b.mean(ranked):.1f}</b></div>'
        for b, ranked in boards
    )
    if len(boards) == 1:
        tiles += f"<div>有抽卡记录<b>{len(entries)}</b></div>"
    mine = "".join(_mine(b, ranked, entries, requester) for b, ranked in boards)
    how = BY_AVERAGE if recent else BY_EVEN
    subtitle = f"{f'{game.scope}；' if recent else ''}所有绑定用户一起排名，不分群；{how}；每个榜只列前\u00a0{TOP}\u00a0名和后\u00a0{TOP}\u00a0名"
    today = f"{datetime.now(ZoneInfo('Asia/Shanghai')):%y-%m-%d}"
    return (
        f'<!doctype html><html><head><meta charset="utf-8"><style>{look.css}</style></head><body class="{look.body}">'
        + look.head(f"{game.code} · Headhunting Luck Board", f"{game.name} · <em>{'近期' if recent else ''}欧非榜</em>", subtitle, today)
        + (f'<div class="scope">{_scope(game)}</div>' if recent else "")
        + f'<div class="summary">{tiles}</div>'
        + (f'<div class="mine">{mine}</div>' if mine else "")
        + "".join(_tables(look, b, ranked, requester) for b, ranked in boards)
        + ("" if recent else _how(look, boards))
        + look.foot(
            f"{game.recent_basis if recent else game.basis}<br>"
            "榜单不分群：本群成员显示群名片并标有「本群」，其他人显示游戏内的角色名<br>"
            f"不想上榜可发送 {game.command} 退出，重新加入发送 {game.command} 加入"
        )
        + "</body></html>"
    )
