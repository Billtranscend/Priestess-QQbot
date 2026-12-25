"""旧文件里写着的号码，启动时换成成员编号：号码会变，编号不会。

- 竞速成绩和配装（RACE）另写两份，名字前面加 member_，旧的两份不再动。旧的比新的还新，说明退回过旧版本、它又写过：
  那一份重新做。旧的两份留 KEPT 这么久就删：后来退出的、封禁的人也在里面，不能一直留着。
- 几份退出名单和冻结清单（LISTS、FROZEN）就在原来的文件里换，号码换成 o<成员编号>。
- 发到一半的通知（NOTICES）记着哪些群有了，绑定后的报告（REPORTS）记着告诉谁：也在原来的文件里换，换成 openid。

什么都不丢：认不出是谁的号码留在原处，只记个数。
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Iterable, Mapping
from pathlib import Path

from loguru import logger

from plugins import members_file
from plugins.shared import write_json
from priestess.qq.people import People

LISTS = ("endfield_guide/optout.json", "skland_gacha_rank/optout.json", "skland_gacha_rank/arknights_optout.json",
         "arknights_garrison/optout.json")
FROZEN = "endfield_guide/frozen.json"
RACE = ("endfield_guide/echoes.json", "endfield_guide/builds.json")
NOTICES = ("game_calendar/announced.json", "endfield_wiki/state.json")
REPORTS = "skland_bind_sign/pending.json"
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


def rewrite_lists(data: Path, owners: Mapping[str, int]) -> set[str]:
    """名单里的号码换成编号；返回还认不出是谁的那几个号码。"""
    return {number for name in (*LISTS, FROZEN) for number in _rewrite(data / name, owners)}


def rewrite_half_done(data: Path, people: People) -> None:
    """接着发的时候，认不出旧号码的话，有了的群会再收到一遍，等报告的人什么也等不到。"""
    def ids(groups: list) -> list[str]:
        known = (people.group_of(group) if isinstance(group, int) else group for group in groups)
        return [group for group in known if group]  # 我不在了的群，不会再发

    def by_openid(entry: dict) -> dict:
        if "qq" not in entry:
            return entry
        group = entry.get("group_id")
        rest = {key: value for key, value in entry.items() if key not in ("qq", "group_id")}
        return rest | {"person": people.person_of(entry["qq"]), "group": group and people.group_of(group)}

    for name in NOTICES:
        _change(data / name, lambda state: [
            notice.update({part: ids(notice[part]) for part in ("done", "sent") if part in notice})
            for notice in (*(state.get("sending") or {}).values(), state.get("pending_notice") or {})])
    _change(data / REPORTS, lambda waiting: waiting.update({owner: by_openid(entry) for owner, entry in waiting.items()}))


def _change(path: Path, change: Callable[[dict], object]) -> None:
    """改了才写回去。读不了、样子不对的不动，用它的插件自己会说。"""
    if not path.exists():
        return
    try:
        before = path.read_text("utf-8")
        change(now := json.loads(before))
        if now != json.loads(before):
            write_json(path, now, ensure_ascii=False)
            logger.info(f"Member keys: {path.parent.name}/{path.name}: what was half done is noted by openid now")
    except (OSError, ValueError, TypeError, AttributeError) as e:
        logger.error(f"Member keys: {path.parent.name}/{path.name} left as it is ({type(e).__name__})")


def _rewrite(path: Path, owners: Mapping[str, int]) -> set[str]:
    """读不了就不动它：用名单的地方也会报错，不会当成没有人退出。"""
    if not path.exists():
        return set()
    name = f"{path.parent.name}/{path.name}"
    try:
        if not isinstance(entries := json.loads(path.read_text("utf-8")), list):
            raise ValueError  # 手写错了样子的不动它：照着写回去，里面的记录就没了
        now = [_by_id(entry, owners) for entry in entries]
        if now != entries:
            write_json(path, now if path.name == Path(FROZEN).name else sorted({*now}), indent=1)
    except (OSError, ValueError, TypeError, AttributeError) as e:
        logger.error(f"Member keys: {name} left as it is ({type(e).__name__})")
        return set()
    left = {named(entry) for entry in now if named(entry).isdigit()}
    logger.info(f"Member keys: {name}: {len(entries)} entries, {len(left)} without a member")
    return left


def named(entry: object) -> str:
    """名单的一项写的是谁：退出名单的一项就是标记，冻结清单的写在 member 里。"""
    return str(entry.get("member", "")) if isinstance(entry, dict) else str(entry)


def _by_id(entry: object, owners: Mapping[str, int]) -> object:
    if (owner := owners.get(named(entry))) is None:
        return entry
    return entry | {"member": f"o{owner}"} if isinstance(entry, dict) else f"o{owner}"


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
