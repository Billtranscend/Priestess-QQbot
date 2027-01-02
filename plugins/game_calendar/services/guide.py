"""下个版本开什么：官方的「新版本导览」网页。前瞻节目播出后换成新一版，数据是从游戏的表里导出来的，编号和解包一样。

页面是一个脚本，内容整块写在 JSON.parse('…') 里；只把那一块当数据读，不执行脚本。那一版的解包一到，就全用解包和公告的。
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator, Mapping
from datetime import datetime, timedelta
from typing import Any

from ..schemas.endfield import CN, Coming, Guide

PARSED = re.compile(r"JSON\.parse\('((?:[^'\\]|\\.)*)'\)", re.S)
MARK = '"meta":{"version"'  # 有好几块 JSON，开头写着版本的那一块才是内容
ESCAPE = re.compile(r"\\(x[0-9a-fA-F]{2}|u[0-9a-fA-F]{4}|.)", re.S)
LETTERS = {"n": "\n", "t": "\t", "r": "\r"}
FORMATS = ("%Y/%m/%d %H:%M:%S", "%Y/%m/%d %H:%M")
PICTURE = re.compile(r'"([\w.]+\.thumbnail)":(?:\w+\.p\+"([^"]+)"|([\w$]+)(?=[,}]))')
UNTIL_UPDATE, FOREVER = "beforeUpdate", "alwaysAvailable"
OUTFIT = "干员服装"  # 免费的网页会写明，别的只有名字


class Unreadable(ValueError):
    """页面换了写法，找不到内容。"""


def _letter(match: re.Match[str]) -> str:
    code = match[1]
    return chr(int(code[1:], 16)) if len(code) > 1 else LETTERS.get(code, code)


def _content(script: str) -> dict[str, Any]:
    for block in PARSED.finditer(script):
        if MARK in block[1][:200]:
            return json.loads(ESCAPE.sub(_letter, block[1]))
    raise Unreadable


def _cn(words: Any) -> str:
    return (words.get("zh-cn") or "").strip() if isinstance(words, Mapping) else ""


def _moment(value: str | None) -> datetime | None:
    """和公告一样：写到 xx:59 的，这一分钟也算在内。"""
    text = (value or "").replace("-", "/").replace("T", " ")
    for form in FORMATS:
        try:
            found = datetime.strptime(text, form).replace(second=0, tzinfo=CN)
        except ValueError:
            continue
        return found + timedelta(minutes=1) if found.minute == 59 else found
    return None


def _pictures(script: str, folder: str) -> dict[str, str]:
    """小图的编号 -> 地址。写法可能变，找不到的那一项就没有图。"""
    found = {}
    for key, path, name in PICTURE.findall(script):
        if name and (kept := re.search(rf'(?<![\w$.]){re.escape(name)}=\w+\.p\+"([^"]+)"', script)):
            path = kept[1]
        if path:
            found[key] = folder + path
    return found


def _span(times: Mapping[str, Any] | None, opens: datetime) -> dict[str, Any]:
    """一更新就开的不写开始；写着「版本更新前结束」的，网页上的日子不准，只记到版本结束。"""
    server = (times or {}).get("cn") or {}
    start, ending = _moment(server.get("openTime")), server.get("endTimeDisplay")
    dated, at_update = ending not in (UNTIL_UPDATE, FOREVER), bool(server.get("startsAfterUpdate")) or start == opens
    return {"start": None if at_update else start, "at_update": at_update,
            "end": _moment(server.get("closeTime")) if dated else None,
            "through": ending == UNTIL_UPDATE}


def _rows(content: Mapping[str, Any], art: Mapping[str, str], opens: datetime) -> Iterator[Coming]:
    picture = lambda one: art.get((one.get("thumbnail") or {}).get("assetKey", ""), "")
    for part, category in (("characters", "operator"), ("weapons", "arsenal")):
        for one in content.get(part) or []:
            if name := _cn(one.get("gachaPoolName")):  # 有的武器没写在哪个池里
                yield Coming(id=one.get("gachaPoolId") or one["id"], category=category, title=name, up=[_cn(one["name"])],
                             art=picture(one), **_span(one.get("gachaTimeByServer"), opens))
    for one in content.get("gameplay") or []:
        if (name := _cn(one.get("name"))) and (tags := [tag for tag in map(_cn, one.get("tags") or []) if tag]):  # 没有类型的，页面自己也不列
            yield Coming(id=one["id"], category="limited", title=name, kind=tags[0].removesuffix("活动"),
                         art=picture(one), **_span(one.get("timeByServer"), opens))
    for one in content.get("outfits") or []:
        if name := _cn(one.get("name")):  # 网页没写哪天上架，跟着版本列
            yield Coming(id=one["id"], category="outfit", title=name, kind=_cn(one.get("availabilityLabel")) or OUTFIT, at_update=True,
                         up=[who for who in [_cn(one.get("characterName"))] if who], art=picture(one))


def read(script: str, address: str) -> Guide:
    content = _content(script)
    major, minor = map(int, re.fullmatch(r"v(\d+)d(\d+)", content["meta"]["version"]).groups())
    loading = content.get("loading") or {}
    opens = _moment((((loading.get("timeByServer") or {}).get("cn")) or {}).get("openTime"))
    if not opens:
        raise Unreadable
    title = re.match(r"「([^」]+)」", _cn(loading.get("afterVersionUpdate")))
    rows = [row for row in _rows(content, _pictures(script, address.rpartition("/")[0] + "/"), opens) if row.start or row.at_update]
    if not rows:
        raise Unreadable
    return Guide(version=(major, minor), title=title[1] if title else "", opens=opens, rows=rows)


def is_next(guide: Guide | None, version: str, now: datetime) -> bool:
    """解包还没到那一版。解包一直没来的话，那一版开了一天以后也不再提前写。"""
    current = tuple(map(int, re.findall(r"\d+", version)[:2]))
    return bool(guide and current and guide.version > current and now < guide.opens + timedelta(days=1))
