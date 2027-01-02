"""最后的号码：更早的版本按号码（QQ 号，或者自己编的）记人，这一版只认 openid 和成员编号。

把号码换成编号的是 with-numbers 标签那一版，它启动时换。它没有启动过的话，数据库和人名册里的号码一删，那些文件就再也没人
换得了：所以升级数据库和第一次启动之前都先看一遍（untranslated）。剩下的号码谁也不认得，第一次启动时收拾掉（put_away），
以后的启动什么也不做。

没有人会再从 with-numbers 那一版升上来的时候，这个文件、__init__.py 启动时的那一步、迁移 5c1f0e7ab392 里用到它的那一句可以一起去掉。
迁移本身要留着：每个数据库都记着它的编号。
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Collection, Iterator, Mapping
from contextlib import closing, contextmanager
from pathlib import Path

from loguru import logger

from plugins.shared import write_json
from priestess.qq.events import OPENID_LENGTH
from priestess.qq.people import SCHEMA

from .lists import marked

LISTS = ("official_bridge/blocked.json", "endfield_guide/optout.json", "endfield_guide/frozen.json",
         "skland_gacha_rank/optout.json", "skland_gacha_rank/arknights_optout.json", "arknights_garrison/optout.json")
RACE = ("endfield_guide/echoes.json", "endfield_guide/builds.json")  # 按编号记的在旁边，名字前面多个 member_
REGISTER = "official_bridge/idmap.sqlite3"
COMMANDS = "skland_activity/activity.sqlite3"
PEOPLE = ("users", "groups", "members", "departed")  # 人名册里不能少一行的几张表

GO_BACK = """\
{what}
这些要由 with-numbers 标签那一版来换，这一版已经不认号码，所以什么都没有改。先换到那一版，启动一次，再换回来：
  .venv/bin/python deploy/orm_cli.py downgrade c8d95f314a62
  .venv/bin/python deploy/orm_cli.py downgrade fc352174a592
  git checkout with-numbers
  .venv/bin/python bot.py       （日志里出现 Application startup complete. 就可以按 Ctrl+C 停掉）
  git checkout -
  .venv/bin/python deploy/orm_cli.py upgrade"""
IN_FILE = "{} 里还有按号码记的，或者读不了"
WRONG_DATABASE = "The lists name members, the database has not a single one: is it the right one? Nothing was changed"


# ── 都换过了没有 ─────────────────────────────────────────────────


def untranslated(data: Path, bound: Collection[str] = ()) -> list[str]:
    """哪些文件还没有换过，各说一句。bound 是数据库里记着的号码；谁也不认得的号码没有人换得了，不算。"""
    known = {*bound, *_registered(data / REGISTER)}
    return [IN_FILE.format(name) for name in LISTS if _names(data / name, known)] + [
        IN_FILE.format(name) for name in RACE if _waiting(data / name)]


def _registered(path: Path) -> dict[str, str]:
    """号码 -> openid，人名册里还记着的。"""
    if not _numbered(path):
        return {}
    with closing(sqlite3.connect(path)) as db:
        found = db.execute("SELECT uid, openid FROM users WHERE openid != ''")
        return {str(number): person for number, person in found}


def _numbered(path: Path) -> bool:
    """人名册还有号码那一列。"""
    if not path.exists():
        return False
    with closing(sqlite3.connect(path)) as db:
        return "uid" in _columns(db, "users")


def _columns(db: sqlite3.Connection, table: str) -> list[str]:
    return [name for _, name, *_ in db.execute(f"PRAGMA table_info({table})")]


def _entries(path: Path) -> list:
    return json.loads(path.read_text("utf-8")) if path.exists() else []


def _who(entry: object) -> str:
    """名单的一项写的是谁：冻结清单的一项，写在 member 里。"""
    return str(entry.get("member", "") if isinstance(entry, dict) else entry)


def _is_number(who: str) -> bool:
    return who.isdecimal() and len(who) < OPENID_LENGTH


def _names(path: Path, known: set[str]) -> bool:
    """名单里写着有人认得的号码。读不了的也算：看不出里面有没有。"""
    try:
        return any(_is_number(who) and who in known for who in map(_who, _entries(path)))
    except (OSError, ValueError, TypeError):
        return True


def _waiting(old: Path) -> bool:
    """按编号记的那一份还没有，或者按号码记的比它新。"""
    new = old.with_name(f"member_{old.name}")
    return old.exists() and not (new.exists() and new.stat().st_mtime_ns >= old.stat().st_mtime_ns)


# ── 第一次启动 ──────────────────────────────────────────────────


def over(data: Path) -> bool:
    """收拾过了：人名册最后才换样子，它没有号码了，别的也就都没有了。"""
    return not _numbered(data / REGISTER)


def put_away(data: Path, members: Collection[int]) -> None:
    """members 是现在的全部成员。做到一半断了，下次启动从头再来一遍；做不成就抛出，不能启动。"""
    if what := untranslated(data):
        raise RuntimeError(GO_BACK.format(what="\n".join(what)))
    if not members and any(marked(_who(entry)) for name in LISTS for entry in _entries(data / name)):
        raise RuntimeError(WRONG_DATABASE)  # 照着空的库收拾，退出过的人就都从名单上去掉了
    for name in LISTS:
        _clear(data / name, members)
    for old in filter(Path.exists, (data / name for name in RACE)):
        old.unlink()
        logger.info(f"Last numbers: {old.name}, kept by number, is gone; member_{old.name} stays")
    if (data / COMMANDS).exists():
        _by_openid(data / COMMANDS, _registered(data / REGISTER))
    _new_shape(data / REGISTER)


def _clear(path: Path, members: Collection[int]) -> None:
    """名单里去掉写着号码的，和写着已经没有了的成员的；手写错了别的什么，不替他删。"""
    if not path.exists():
        return
    entries = _entries(path)
    kept = [entry for entry in entries if not _is_nobody(_who(entry), members)]
    if len(kept) < len(entries):
        write_json(path, kept, indent=1)
    logger.info(f"Last numbers: {path.parent.name}/{path.name}: "
                f"{len(entries) - len(kept)} of {len(entries)} entries were nobody's and are gone")


def _is_nobody(who: str, members: Collection[int]) -> bool:
    return _is_number(who) or (member := marked(who)) is not None and member not in members


@contextmanager
def _rewriting(path: Path) -> Iterator[sqlite3.Connection]:
    """一次改完，中途出错就一点也不改。改完整理一遍：删掉的还留在文件的空页里，整理了才真的没有了。"""
    with closing(sqlite3.connect(path, isolation_level=None)) as db:
        db.execute("BEGIN IMMEDIATE")
        yield db
        db.execute("COMMIT")
        db.execute("VACUUM")
        db.execute("PRAGMA wal_checkpoint(TRUNCATE)")


def _by_openid(path: Path, people: Mapping[str, str]) -> None:
    """活跃档记着谁哪天发过指令，留 14 天，早些天的还写着号码。换成他的 openid：去掉的话，他像是好久没来过，要隔几晚才读一次。"""
    with _rewriting(path) as db:
        if "number" not in _columns(db, "commands"):
            return
        rows = db.execute("SELECT number, game, day FROM commands")
        days = {(people.get(who, who), game, day) for who, game, day in rows}
        kept = [one for one in days if not _is_number(one[0])]
        db.execute("DELETE FROM commands")
        db.execute("ALTER TABLE commands RENAME COLUMN number TO person")
        db.executemany("INSERT INTO commands VALUES (?, ?, ?)", kept)
    logger.info(f"Last numbers: {path.name}: "
                f"{len(days) - len(kept)} of {len(days)} days of commands were nobody's and are gone")


def _new_shape(path: Path) -> None:
    """人名册的两张表照现在的样子重建，没有号码那几列；很早以前按群号存的名单、没有人再看的笔记也去掉。

    前后的行数对不上就抛出，一点也不改。"""
    with _rewriting(path) as db:
        before = _rows(db)
        for table in ("users", "groups"):
            db.execute(f"ALTER TABLE {table} RENAME TO old_{table}")
        for statement in SCHEMA.split(";"):  # executescript 会先提交
            db.execute(statement)
        for table in ("users", "groups"):
            kept = ", ".join(name for name in _columns(db, table) if name in _columns(db, f"old_{table}"))
            db.execute(f"INSERT INTO {table} ({kept}) SELECT {kept} FROM old_{table}")
            db.execute(f"DROP TABLE old_{table}")
        for table in ("roster", "unlisted"):
            db.execute(f"DROP TABLE IF EXISTS {table}")
        db.execute("DELETE FROM meta WHERE key != 'groups_checked_at' AND key NOT LIKE 'everyone:%'")
        if (after := _rows(db)) != before:
            raise RuntimeError(f"{path.name}: {before} rows before, {after} after. Nothing was changed")
    logger.info(f"Last numbers: the register has none any more, every row is still there: {after}")


def _rows(db: sqlite3.Connection) -> dict[str, int]:
    return {table: db.execute(f"SELECT count(*) FROM {table}").fetchone()[0] for table in PEOPLE}
