"""欧非榜的图：每个榜前十和后十，两款游戏同一套标记，各用自己的样式（Look）。"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from html import escape
from typing import TYPE_CHECKING
from zoneinfo import ZoneInfo

from .ranking import Board, Luck, luck_text

if TYPE_CHECKING:
    from .ranking import Game

TOP = 10  # 欧 / 非每张表的行数
HERE = "<s>本群</s>"
BY_LUCK = "按欧气排：平均几抽出一个\u00a0UP，抽数越少越欧，出过的\u00a0UP\u00a0越多越算数"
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
    first, second = ("平均几抽一个 UP", "") if board.by_average else ("欧气", '<td class="avg">平均抽数</td>')
    return f'<tr class="heads"><td class="rk"></td><td class="nm"></td><td class="val">{first}</td>{second}<td class="cnt">UP 数</td></tr>'


def _rows(board: Board, entries: list, luck: Luck, requester: int | None) -> str:
    """按显示的顺序，每张表从 1 数起；平均抽数和 UP 数都一样的并列。"""
    rows, place, before = [], 0, None
    for shown, e in enumerate(entries, 1):
        numbers = board.avg(e), board.count(e)
        place, before = place if numbers == before else shown, numbers
        average = f"{board.avg(e):.1f}"
        value, second = (average, "") if board.by_average else (luck_text(luck.of(*numbers)), f'<td class="avg">{average}</td>')
        rows.append(
            f'<tr class="p{place}{" me" if e.owner == requester else ""}"><td class="rk"><span>{place}</span></td><td class="nm">{_name(e)}</td>'
            f'<td class="val"><b>{value}</b></td>{second}<td class="cnt">{board.count(e)}</td></tr>')
    return "".join(rows)


def _tables(look: Look, board: Board, ranked: list, requester: int | None) -> str:
    """某个榜最欧的十人和最非的十人，并排显示；上榜不到二十人时两张表各列一半，同一个人不会两边都有。"""

    luck = board.luck(ranked)
    half = min(TOP, -(-len(ranked) // 2))
    # 并列的人多到一张表放不下时，先放查询的人：他那一行写着前十名里的名次，表里就得有他
    ordered = sorted(ranked, key=lambda e: (-board.score(e, luck), -board.count(e), e.owner != requester))
    lucky = ordered[:half]
    unlucky = sorted(ordered[half:], key=lambda e: (board.score(e, luck), -board.count(e), e.owner != requester))[:TOP]

    def table(title: str, kind: str, entries: list) -> str:
        return (
            f'<div class="{look.sec} {kind}"><h3>{board.pool} · {title}<small>{kind.upper()} · TOP {len(entries)}</small></h3>'
            f'<table class="{"plain" if board.by_average else "luck"}">{_heads(board)}{_rows(board, entries, luck, requester)}</table></div>'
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
    luck = board.luck(ranked)
    place = 1 + sum((-board.score(e, luck), -board.count(e)) < (-board.score(me, luck), -board.count(me)) for e in ranked)
    mine = "" if board.by_average else f"<span>欧气 <b>{luck_text(board.score(me, luck))}</b>，</span>"
    return (
        f"<div><span>{label}第 <b>{place}</b> / <i>{len(ranked)}</i> 名，</span>{mine}"
        f"<span>平均 <b>{board.avg(me):.1f}</b> 抽出{board.target}（共 <i>{board.count(me)}</i> {board.measure}）</span>"
        f"<span>{_beats(board, ranked, luck, me)}</span></div>"
    )


def _beats(board: Board, ranked: list, luck: Luck, me) -> str:
    """“，比 x% 的人欧”：榜上其他人里没他欧的占比，保留一位小数（向下取）；榜上只有他一人时为空。"""
    others = [e for e in ranked if e is not me]
    if not others:
        return ""
    lower = sum(board.score(e, luck) < board.score(me, luck) for e in others)
    tenths = lower * 1000 // len(others)
    return f"，比 <b>{tenths // 10}.{tenths % 10}%</b> 的人欧"


def _average(board: Board, ranked: list) -> float:
    """平均 UP 抽数：上榜所有人合起来算（总抽数 ÷ 总 UP 数），和欧气用的全服平均是同一个数。"""
    return board.luck(ranked).mean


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


def _how(look: Look, boards: list[tuple[Board, Luck]]) -> str:
    """欧气怎么算：公式，以及这次用到的两个基准数，谁都能自己算一遍。"""
    numbers = "".join(
        f"<div>{b.pool}：全服平均 <b>{luck.mean:.1f}</b> 抽，正常波动 <b>{luck.spread:.1f}</b> 抽</div>" for b, luck in boards
    )
    return f"""<div class="{look.sec} how"><h3>欧气怎么算<small>HOW IT WORKS</small></h3>
<div class="eq">{_math(_t("欧气") + _o("=") + _frac(_o("(") + _t("全服平均") + _o("−") + _t("他的平均") + _o(")") + _o("×") + _sqrt(_t("UP 数")), _t("正常波动")))}</div>
<div class="eq">{_math(_t("全服平均") + _o("=") + _frac(_o("∑") + _t("每人的抽数"), _o("∑") + _t("每人的 UP 数")))}</div>
<div class="eq">{_math("<msup><mrow>" + _t("正常波动") + "</mrow><mn>2</mn></msup>" + _o("=") + _frac(_o("∑") + _t("UP 数") + _o("×") + "<msup><mrow>" + _o("(") + _t("全服平均") + _o("−") + _t("他的平均") + _o(")") + "</mrow><mn>2</mn></msup>", _t("上榜人数")))}</div>
<p>正常波动是从榜上所有人的数字算出来的：每个人的平均离全服平均差多少，平方后乘他的 UP 数，全部加起来除以上榜人数，得到的是正常波动的平方，开平方就是正常波动。
这样全体的欧气以 0 为中心、上下大约差 1：0 是平均水平，越大越欧，越小越非；+2 以上已经很少见，+3 以上极少见，负数同理。
乘上 {_math(_sqrt(_t('UP 数')), block=False)} 是因为 UP 越多，平均数越稳：二十个 UP 一直比平均少用二十多抽，和四个 UP 平均少用六十抽一样难得。</p>
<div class="nums">{numbers}</div></div>"""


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
        f'<div>{b.pool}上榜<b>{len(ranked)}</b></div><div class="hl">{b.pool}平均 UP 抽数<br><b>{_average(b, ranked):.1f}</b></div>'
        for b, ranked in boards
    )
    if len(boards) == 1:
        tiles += f"<div>有抽卡记录<b>{len(entries)}</b></div>"
    mine = "".join(_mine(b, ranked, entries, requester) for b, ranked in boards)
    how = BY_AVERAGE if recent else BY_LUCK
    subtitle = f"{f'{game.scope}；' if recent else ''}所有绑定用户一起排名，不分群；{how}；每个榜只列前\u00a0{TOP}\u00a0名和后\u00a0{TOP}\u00a0名"
    today = f"{datetime.now(ZoneInfo('Asia/Shanghai')):%y-%m-%d}"
    return (
        f'<!doctype html><html><head><meta charset="utf-8"><style>{look.css}</style></head><body class="{look.body}">'
        + look.head(f"{game.code} · Headhunting Luck Board", f"{game.name} · <em>{'近期' if recent else ''}欧非榜</em>", subtitle, today)
        + (f'<div class="scope">{_scope(game)}</div>' if recent else "")
        + f'<div class="summary">{tiles}</div>'
        + (f'<div class="mine">{mine}</div>' if mine else "")
        + "".join(_tables(look, b, ranked, requester) for b, ranked in boards)
        + ("" if recent else _how(look, [(b, b.luck(ranked)) for b, ranked in boards]))
        + look.foot(
            f"{game.recent_basis if recent else game.basis}<br>"
            "榜单不分群：本群成员显示群名片并标有「本群」，其他人显示游戏内的角色名<br>"
            f"不想上榜可发送 {game.command} 退出，重新加入发送 {game.command} 加入"
        )
        + "</body></html>"
    )
