"""干员名字和外号查找，以及两个资料库共用入口的取舍。"""

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from plugins.endfield_wiki.lookup import Result

MAX_CANDIDATES = 6
MAX_NAME = 32  # 英文外号最长 26 个字符，给空格和后缀留余量。
FORM = re.compile(r"[·(]")  # 凯尔希·思衡托、阿米娅(近卫)：这前面是和别的干员共用的名字
ALTER = re.compile(r"char_1\d{3}_(\w+)[2-9]")  # 异格干员的编号，去掉最后的数字和本体的一样
ALTERED = ("异格{}", "异{}")


@dataclass(frozen=True)
class Choice:
    name: str
    cid: str = ""  # 只有明日方舟的选项需要干员编号
    result: Result | None = None
    alone: str = ""  # 名字和别的干员共用时，怎么写才只查到这一位

    @property
    def written(self) -> str:
        """写了就只查到这一位的名字。"""
        return self.alone or self.name


@dataclass(frozen=True)
class Matches:
    choices: tuple[Choice, ...] = ()
    exact: bool = False
    candidates: bool = False


def _originals(operators: dict) -> dict[str, str]:
    """异格干员的名字 → 本体的。凛御银灰看名字的结尾，维娜·维多利亚这样的看编号：她是 siege2，推进之王是 siege。"""
    names = {op["name"] for op in operators.values()}
    keys = {cid.split("_", 2)[-1]: op["name"] for cid, op in operators.items()}
    found = {}
    for cid, op in operators.items():
        name = op["name"]
        if match := ALTER.fullmatch(cid):
            endings = (name[n:] for n in range(1, len(name)) if name[n:] in names)
            found[name] = next(endings, "") or keys.get(match[1], "")
    return {name: original for name, original in found.items() if original}


class Resolver:
    """同一个键可能对应多名干员，按干员去重。"""

    def __init__(self, index: dict, aliases: dict) -> None:
        try:
            # 用到时再取：不依赖插件的加载顺序
            from plugins.endfield_wiki.lookup import FUZZY_CUTOFF, normalize, to_pinyin
        except Exception:  # 终末地包缺失或加载失败时仍能按名字和外号查询。
            self.normalize = str.casefold
            self.pinyin = lambda _: set()
            self.cutoff = 0.8
        else:
            self.normalize = normalize
            self.pinyin = to_pinyin
            self.cutoff = FUZZY_CUTOFF
        self.keys: dict[str, set[Choice]] = {}
        self.sounds: dict[str, set[Choice]] = {}
        first = {op["name"]: FORM.split(op["name"], maxsplit=1)[0] for op in index["operators"].values()}
        shared = {common for name, common in first.items() if name != common and common in first}
        originals = _originals(index["operators"])
        names = {}
        for cid, op in index["operators"].items():
            name = op["name"]
            alone = f"{name}({op['profession']})" if name in shared else ""
            names[name] = Choice(name, cid, alone=alone)
            altered = [word.format(originals[name]) for word in ALTERED] if name in originals else []
            for key in (name, alone, op["eng"], *altered, *aliases.get("operators", {}).get(name, [])):
                self._add(key, names[name])
            if first[name] in shared:  # 只写共用的名字时几位都算，让成员选；读音还是只认本人
                self.keys.setdefault(self.normalize(first[name]), set()).add(names[name])
        for key, targets in aliases.get("ambiguous", {}).items():
            for name in targets:
                if name in names:
                    self._add(key, names[name])

    def _add(self, key: str, choice: Choice) -> None:
        word = self.normalize(key)
        if not word or choice in self.keys.get(word, ()):
            return
        self.keys.setdefault(word, set()).add(choice)
        if len(word) >= 2:
            for sound in self.pinyin(word):
                self.sounds.setdefault(sound, set()).add(choice)

    def resolve(self, name: str, named: bool = False, exact_only: bool = False) -> Matches:
        """直接发名字时只认精确键。"""
        if len(name) > MAX_NAME:
            return Matches()
        word = self.normalize(name)
        if len(word) > MAX_NAME:
            return Matches()
        if word in self.keys:
            return Matches(tuple(sorted(self.keys[word], key=lambda c: c.name)), exact=True)
        if not named or exact_only or len(word) < (3 if word.isascii() else 2):
            return Matches()
        prefix = {c for k, choices in self.keys.items() if k.startswith(word) for c in choices}
        if len(prefix) == 1:
            return Matches(tuple(prefix))
        sounds = {c for s in self.pinyin(word) for c in self.sounds.get(s, ())}
        if len(sounds) == 1:
            return Matches(tuple(sounds))
        close = difflib.get_close_matches(word, self.keys, n=len(self.keys) or 1, cutoff=self.cutoff)
        similar = {c for k in close for c in self.keys[k]}
        if len(similar) == 1:
            return Matches(tuple(similar))
        if 2 <= len(prefix) <= MAX_CANDIDATES:
            return Matches(tuple(sorted(prefix, key=lambda c: c.name)), candidates=True)
        return Matches()


def endfield(found: tuple[Result, str] | None) -> Matches:
    """只把可以打开卡片的单项和候选送入合并逻辑。"""
    if not found:
        return Matches()
    result, name = found
    if result.kind == "candidates":
        return Matches(tuple(Choice(n) for n in result.candidates), candidates=True)
    if not name:
        return Matches()
    return Matches((Choice(name, result=result),), exact=result.exact)


def decide(ark: Matches, ef: Matches, named: bool) -> Matches:
    """先精确，再唯一近似，最后才列候选。直接发名字且只剩终末地时让后面的规则接手。"""
    if not named and not ark.exact:
        return Matches()
    exact = ark.exact or ef.exact
    hits = tuple(c for side in (ark, ef) if side.exact == exact and not side.candidates for c in side.choices)
    if hits:
        return Matches(hits, exact=exact)
    if named:
        options = (ark.choices + ef.choices)[:MAX_CANDIDATES]
        return Matches(options, candidates=bool(options))
    return Matches()
