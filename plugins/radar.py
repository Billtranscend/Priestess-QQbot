"""两款开盒的养成统计共用的部件：百分数、还差什么、雷达图（几个角，一两条线，画成一段 SVG）。

颜色和字体由页面的 CSS 给：.radar .ring 网格，.a 前面那条线，.b 后面那条，.nm 角的名字，.va、.vb 两条线的百分数。
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass

NOTHING = "-"
RINGS = 4
TEXT_ABOVE, TEXT_BELOW = 58, 52  # 最上、最下的角外面留给字的高度


@dataclass(frozen=True, slots=True)
class Axis:
    """一个角：a、b 是两条线在这里的值，0 到 1；没有东西可算是 None。"""

    name: str
    a: float | None
    b: float | None


def average(values: Iterable[float | None]) -> float | None:
    """平均，None 不算；一个都没有是 None。"""
    counted = [value for value in values if value is not None]
    return sum(counted) / len(counted) if counted else None


def percent(value: float | None) -> str:
    """只有真的满了才写 100%；没有东西可算写 "-"。"""
    if value is None:
        return NOTHING
    return f"{min(99, round(value * 100)) if value < 1 else 100}%"


def lacking(items: Iterable[str]) -> str:
    """还差的几样，每一样不拆成两行。"""
    return " · ".join(f"<span>{item}</span>" for item in items)


def _point(n: int, count: int, radius: float) -> tuple[float, float]:
    """第 n 个角的方向上离中心 radius 的点，第一个角朝上，顺时针数。"""
    angle = math.tau * n / count - math.pi / 2
    return radius * math.cos(angle), radius * math.sin(angle)


def _polygon(radii: list[float], css: str) -> str:
    points = (_point(n, len(radii), radius) for n, radius in enumerate(radii))
    points = " ".join(f"{x:.1f},{y:.1f}" for x, y in points)
    return f'<polygon class="{css}" points="{points}"/>'


def _label(axis: Axis, x: float, y: float, behind: bool) -> str:
    """角的名字和下面的百分数：靠左的角向右对齐，靠右的向左；正上方的整个放在角上面，正下方的放在下面。"""
    upright = abs(x) < 1
    anchor = "middle" if upright else "start" if x > 0 else "end"
    shift = 0 if not upright else -16 if y < 0 else 12
    values = f'<tspan class="va">{percent(axis.a)}</tspan>'
    if behind:
        values += f'<tspan class="vb" dx="7">{percent(axis.b)}</tspan>'
    return (
        f'<g transform="translate({x:.1f},{y + shift:.1f})" text-anchor="{anchor}">'
        f'<text class="nm" y="-4">{axis.name}</text><text y="24">{values}</text></g>'
    )


def radar(axes: list[Axis], *, radius: float, width: float, gap: float = 26) -> str:
    """radius 是满值到中心的距离，gap 是名字离角多远；高度按角和字占的位置来。后面那条线一个值都没有就不画。"""
    count, behind = len(axes), any(axis.b is not None for axis in axes)
    corners = [_point(n, count, radius) for n in range(count)]
    names = [_point(n, count, radius + gap) for n in range(count)]
    rings = "".join(_polygon([radius * ring / RINGS] * count, "ring") for ring in range(1, RINGS + 1))
    spokes = "".join(f'<line class="ring" x2="{x:.1f}" y2="{y:.1f}"/>' for x, y in corners)
    front = [axis.a or 0.0 for axis in axes]
    dots = "".join(
        f'<circle class="dot" r="5" cx="{x * value:.1f}" cy="{y * value:.1f}"/>'
        for value, (x, y) in zip(front, corners))
    lines = _polygon([radius * value for value in front], "a")
    if behind:
        lines += _polygon([radius * (axis.b or 0.0) for axis in axes], "b")
    labels = "".join(_label(axis, x, y, behind) for axis, (x, y) in zip(axes, names))
    top = min(y for _, y in names) - TEXT_ABOVE
    height = max(y for _, y in names) + TEXT_BELOW - top
    return (
        f'<svg class="radar" width="{width}" height="{height:.0f}" viewBox="{-width / 2} {top:.0f} {width} {height:.0f}">'
        f"{rings}{spokes}{lines}{dots}{labels}</svg>"
    )
