"""竞速成绩和配装：旧版本按号码记，启动时换成按成员编号记。号码会变，编号不会。

另写两份，名字前面加 member_，旧的两份不再动。旧的比新的还新，说明退回过旧版本、它又写过：那一份重新做。
什么都不丢：认不出是谁的号码留在旧文件里，只记个数。退回旧版本时把新成绩带回去，见 deploy/member_keys.py。
旧的两份留 KEPT 这么久就删：后来退出的、封禁的人也在里面，不能一直留着。

几份退出名单和冻结清单不用换：里面写着的号码，读的时候就认得是哪个成员（marked）。
"""

from __future__ import annotations

import time
from collections.abc import Iterable, Mapping
from pathlib import Path

from loguru import logger

from plugins import members_file

RACE = ("endfield_guide/echoes.json", "endfield_guide/builds.json")
KEPT = 14 * 86400  # 秒，从旧版本最后一次写它算起；旧版本每晚都写


def bring_up_to_date(data: Path, owners: Mapping[str, int]) -> None:
    """data：各插件的数据文件夹在哪；owners：号码 -> 成员编号。换不了时抛出，这时一份都还没换上。"""
    made: list[tuple[Path, Path, str]] = []
    try:
        for old in filter(Path.exists, (data / name for name in RACE)):
            if _behind(old):
                made.append(_translate(old, owners))
            elif time.time() - old.stat().st_mtime > KEPT:
                old.unlink()
                logger.info(f"Member keys: {old.name} was kept long enough and is gone")
    except BaseException:
        for tmp, *_ in made:
            tmp.unlink(missing_ok=True)
        raise
    for tmp, new, line in made:  # 都写好了才一起换上
        tmp.replace(new)
        logger.info(line)


def strangers(numbers: Iterable[str], owners: Mapping[str, int]) -> int:
    """几个号码不是任何成员的。"""
    return sum(number not in owners for number in numbers)


def beside(old: Path) -> Path:
    """按编号记的那一份。"""
    return old.with_name(f"member_{old.name}")


def by_owner(members: Mapping[str, dict], owners: Mapping[str, int]) -> dict[int, dict]:
    """号码 -> 数据 换成 成员编号 -> 数据，次序不变。一个人记在两个号码下面时，留后读到的那份。"""
    found: dict[int, dict] = {}
    for number, member in members.items():
        owner = owners.get(number)
        if owner is not None and (owner not in found or member.get("ts", 0) > found[owner].get("ts", 0)):
            found[owner] = member
    return found


def _behind(old: Path) -> bool:
    """还没有按编号记的那一份，或者旧的比它新。"""
    new = beside(old)
    return not new.exists() or new.stat().st_mtime_ns < old.stat().st_mtime_ns


def _translate(old: Path, owners: Mapping[str, int]) -> tuple[Path, Path, str]:
    """写好新文件的临时文件；返回它、它该放的地方，和要记的那一行。"""
    try:
        data = members_file.read(old, key=str)
    except (OSError, ValueError) as e:
        raise RuntimeError(f"Member keys: {old.name} cannot be read ({type(e).__name__}). Nothing was written; "
                           "put a good copy in its place, or move it away to collect everybody again") from None
    before = data["members"]
    unknown = strangers(before, owners)
    if unknown * 2 > len(before):
        raise RuntimeError(f"Member keys: {unknown} of the {len(before)} people in {old.name} are not in the bind table"
                           ". Nothing was written; is this the right database?")
    data["members"] = by_owner(before, owners)
    merged = len(before) - unknown - len(data["members"])
    line = (f"Member keys: {old.name}: {len(before)} entries, {len(data['members'])} translated, "
            f"{merged} under a second number, {unknown} without a member")
    return members_file.prepare(beside(old), data), beside(old), line
