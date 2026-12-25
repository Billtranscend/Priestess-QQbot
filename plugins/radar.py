"""两款开盒的养成统计共用的部件：雷达图（几个角，两条线，画成一段 SVG）、百分数、还差什么。

颜色和字体由页面的 CSS 给：.radar .ring 网格，.a 前面那条线，.b 后面那条，.nm 角的名字，.va、.vb 两条线的百分数。
"""

from __future__ import annotations

import math
from dataclasses import dataclass

RINGS = 4
TEXT_ABOVE, TEXT_BELOW = 58, 52  # 最上、最下的角外面留给字的高度


@dataclass(frozen=True, slots=True)
class Axis:
    """一个角：a、b 是两条线在这里的值，0 到 1。"""

    name: str
    a: float
    b: float


def percent(value: float) -> str:
    """只有真的满了才写 100%。"""
    return f"{min(99, round(value * 100)) if value < 1 else 100}%"


def lacking(items: list[str]) -> str:
    """还差的几样，每一样不拆成两行。"""
    return " · ".join(f"<span>{item}</span>" for item in items)


def _point(n: int, count: int, radius: float) -> tuple[float, float]:
    """第 n 个角的方向上离中心 radius 的点，第一个角朝上，顺时针数。"""
    angle = math.tau * n / count - math.pi / 2
    return radius * math.cos(angle), radius * math.sin(angle)


def _polygon(radii: list[float], css: str) -> str:
    points = " ".join("{:.1f},{:.1f}".format(*_point(n, len(radii), radius)) for n, radius in enumerate(radii))
    return f'<polygon class="{css}" points="{points}"/>'


def _label(axis: Axis, x: float, y: float) -> str:
    """角的名字和下面的两个百分数：靠左的角向右对齐，靠右的向左；正上方的整个放在角上面，正下方的放在下面。"""
    upright = abs(x) < 1
    anchor = "middle" if upright else "start" if x > 0 else "end"
    shift = 0 if not upright else -16 if y < 0 else 12
    return (
        f'<g transform="translate({x:.1f},{y + shift:.1f})" text-anchor="{anchor}"><text class="nm" y="-4">{axis.name}</text>'
        f'<text y="24"><tspan class="va">{percent(axis.a)}</tspan><tspan class="vb" dx="7">{percent(axis.b)}</tspan></text></g>'
    )


def radar(axes: list[Axis], *, radius: float, width: float, gap: float = 26) -> str:
    """radius 是满值到中心的距离，gap 是名字离角多远；高度按角和字占的位置来。"""
    count = len(axes)
    corners = [_point(n, count, radius) for n in range(count)]
    names = [_point(n, count, radius + gap) for n in range(count)]
    rings = "".join(_polygon([radius * ring / RINGS] * count, "ring") for ring in range(1, RINGS + 1))
    spokes = "".join(f'<line class="ring" x2="{x:.1f}" y2="{y:.1f}"/>' for x, y in corners)
    dots = "".join(
        f'<circle class="dot" r="5" cx="{x * axis.a:.1f}" cy="{y * axis.a:.1f}"/>' for axis, (x, y) in zip(axes, corners))
    lines = _polygon([radius * axis.a for axis in axes], "a") + _polygon([radius * axis.b for axis in axes], "b")
    labels = "".join(_label(axis, x, y) for axis, (x, y) in zip(axes, names))
    top, bottom = min(y for _, y in names) - TEXT_ABOVE, max(y for _, y in names) + TEXT_BELOW
    return (
        f'<svg class="radar" width="{width}" height="{bottom - top:.0f}" viewBox="{-width / 2} {top:.0f} {width} {bottom - top:.0f}">'
        f"{rings}{spokes}{lines}{dots}{labels}</svg>"
    )
