"""我认识的人和群：见过谁、叫什么、谁是好友、谁在哪个群，我在哪些群、哪些群关着主动发言。

平台不说群里都有谁（成员名单要另开权限），所以消息、事件和名单里见到的都记下来，单独存在一个小 SQLite 文件里，
重启不丢。人和群只用 openid 认。
"""

from __future__ import annotations

import json
import sqlite3
import time
from collections.abc import Collection, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .events import Role

SELF = "@self"  # 更早的版本在成员表里记过我自己：现在不写了，留着的行要跳过

# 改这里的表，已有的文件不会跟着变：要另外换成新的样子
SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    openid TEXT PRIMARY KEY,
    nickname TEXT NOT NULL DEFAULT '',
    friend INTEGER NOT NULL DEFAULT 0,
    updated_at REAL NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS groups (
    openid TEXT PRIMARY KEY,
    name TEXT NOT NULL DEFAULT '',
    updated_at REAL NOT NULL DEFAULT 0,
    muted_at REAL NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS members (
    group_openid TEXT NOT NULL,
    openid TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'member',
    nickname TEXT NOT NULL DEFAULT '',
    joined_at REAL NOT NULL DEFAULT 0,
    last_seen REAL NOT NULL DEFAULT 0,
    PRIMARY KEY (group_openid, openid)
);
CREATE TABLE IF NOT EXISTS departed (
    group_openid TEXT NOT NULL,
    openid TEXT NOT NULL,
    left_at REAL NOT NULL DEFAULT 0,
    PRIMARY KEY (group_openid, openid)
);
CREATE INDEX IF NOT EXISTS members_by_openid ON members (openid);
"""

GONE = "{file} is missing or empty, but it was in use before. Not starting: restore it from a backup; delete {used} only to start over"

# 两条规矩，几处查询共用（members 写作 m，users 写作 u）：没有退群记录的，还在那个群里；称呼一个人，先用他在群里的名片
_STILL_IN = "NOT EXISTS (SELECT 1 FROM departed d WHERE d.group_openid = m.group_openid AND d.openid = m.openid)"
_NAME = "COALESCE(NULLIF(m.nickname, ''), u.nickname, '')"


@dataclass(frozen=True, slots=True)
class Group:
    """我在的一个群。"""

    id: str = field(repr=False)
    name: str = field(repr=False)  # 还没向平台问到时是空的
    muted: bool  # 关着「机器人主动发言」


@dataclass(frozen=True, slots=True)
class Member:
    """在一个群里的人。"""

    id: str = field(repr=False)
    name: str = field(repr=False)  # 同 People.name_of


class People:
    """整个机器人只开一个。"""

    # 秒：已经记着的成员再发言时，last_seen 最多隔这么久重写一次（看它的有 last_present 和进群时改不改身份）
    seen_every = 600.0

    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        used = path.with_name(f"{path.name}.used")  # 用过的记号：库没了的话，我在哪些群、谁在群里、谁是好友就都不知道了
        if used.exists() and not (path.is_file() and path.stat().st_size):
            raise RuntimeError(GONE.format(file=path.name, used=used.name))
        self._db = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        if used.exists() and not self._db.execute("SELECT 1 FROM sqlite_master WHERE name = 'users'").fetchone():
            raise RuntimeError(GONE.format(file=path.name, used=used.name))  # 机器人没停就复制的，表还在旁边的 -wal 里
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("PRAGMA synchronous=NORMAL")  # 不必每次提交都等硬盘：停电时最多少记最后几笔，库不会坏
        self._db.executescript(SCHEMA)
        used.touch()

    def close(self) -> None:
        self._db.close()

    @contextmanager
    def transaction(self) -> Iterator[None]:
        """里面的多次写入合成一次提交（一次写盘）。里面不能再调用自己开事务的 forget_group。"""
        self._db.execute("BEGIN IMMEDIATE")
        try:
            yield
            self._db.execute("COMMIT")
        except BaseException:
            if self._db.in_transaction:  # 提交也会失败：不能把事务开着留下，否则之后写的重启都会丢
                self._db.execute("ROLLBACK")
            raise

    def meta(self, key: str) -> str | None:
        row = self._db.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else None

    def set_meta(self, key: str, value: str) -> None:
        self._db.execute("INSERT INTO meta (key, value) VALUES (?, ?) "
                         "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, value))

    # ── 人 ─────────────────────────────────────────────────────

    def touch_person(self, person: str, name: str | None = None, friend: bool = False) -> None:
        """见到一个人：头一回就记下，之后有新名字、成了好友才写。friend 为假只是不知道，不会把好友改回去（见 unfriend）。"""
        row = self._db.execute("SELECT nickname, friend FROM users WHERE openid = ?", (person,)).fetchone()
        if row is None:
            self._db.execute("INSERT INTO users (openid, nickname, friend, updated_at) VALUES (?, ?, ?, ?)",
                             (person, name or "", int(friend), time.time()))
        elif friend and not row["friend"]:
            self._db.execute("UPDATE users SET nickname = ?, friend = 1, updated_at = ? WHERE openid = ?",
                             (name or row["nickname"], time.time(), person))
        elif name and name != row["nickname"]:
            # 只是名字变了不算露面：被 @、名单、引用里都会带来新名字，updated_at 是 last_present 的一项
            self._db.execute("UPDATE users SET nickname = ? WHERE openid = ?", (name, person))

    def nameless_friends(self) -> list[str]:
        """不知道叫什么的好友。"""
        return [person for (person,) in self._db.execute("SELECT openid FROM users WHERE friend = 1 AND nickname = ''")]

    def is_friend(self, person: str) -> bool:
        row = self._db.execute("SELECT friend FROM users WHERE openid = ?", (person,)).fetchone()
        return row is not None and bool(row["friend"])

    def unfriend(self, person: str) -> None:
        """他删了我这个好友：不再算好友（只在私聊里用我的人还在不在，看的就是这个）。"""
        self._db.execute("UPDATE users SET friend = 0, updated_at = ? WHERE openid = ? AND friend = 1",
                         (time.time(), person))

    def name_of(self, person: str, group: str = "") -> str:
        """怎么称呼他：在这个群里的名片，没有就用昵称；都不知道是空的。"""
        return self._db.execute(
            f"SELECT {_NAME} FROM (SELECT :person AS openid) p LEFT JOIN users u ON u.openid = p.openid "
            "LEFT JOIN members m ON m.group_openid = :group AND m.openid = p.openid",
            {"person": person, "group": group}).fetchone()[0]

    def names_of(self, person: str) -> set[str]:
        """他在各处用过的昵称和群名片。"""
        rows = self._db.execute("SELECT nickname FROM users WHERE openid = :person "
                                "UNION SELECT nickname FROM members WHERE openid = :person", {"person": person})
        return {name for (name,) in rows if name}

    def named(self, name: str) -> set[str]:
        """昵称或群名片正好是 name 的人。"""
        if not name:
            return set()
        rows = self._db.execute(
            "SELECT openid FROM users WHERE nickname = :name "
            "UNION SELECT openid FROM members WHERE nickname = :name AND openid != :me", {"name": name, "me": SELF})
        return {person for (person,) in rows}

    # ── 群 ─────────────────────────────────────────────────────

    def touch_group(self, group: str) -> None:
        """在一个群里见到了什么：头一回就记下。"""
        if self._db.execute("SELECT 1 FROM groups WHERE openid = ?", (group,)).fetchone() is None:
            self._db.execute("INSERT INTO groups (openid, updated_at) VALUES (?, ?)", (group, time.time()))

    def note_group(self, group: str, *, name: str) -> None:
        """记下向平台查到的群名；没变就不写。"""
        self._db.execute("UPDATE groups SET name = ? WHERE openid = ? AND name IS NOT ?", (name, group, name))

    def mute(self, group: str, muted: bool) -> None:
        """这个群关了还是开着「机器人主动发言」（表里记的是最近一次关的时间，开着是 0）。"""
        self._db.execute("UPDATE groups SET muted_at = ? WHERE openid = ?", (time.time() if muted else 0, group))

    def muted(self, group: str) -> bool:
        row = self._db.execute("SELECT muted_at FROM groups WHERE openid = ?", (group,)).fetchone()
        return row is not None and bool(row["muted_at"])

    def group(self, group: str) -> Group | None:
        """这个群；我不在里面时是 None。"""
        return next(iter(self.groups("WHERE openid = ?", group)), None)

    def groups(self, only: str = "", *values: Any) -> list[Group]:
        """我在的群。"""
        rows = self._db.execute(f"SELECT openid, name, muted_at FROM groups {only}", values)
        return [Group(row["openid"], row["name"], bool(row["muted_at"])) for row in rows]

    def open_groups(self) -> set[str]:
        """我能主动往里发的群。没有主动发过、不知道开没开的也算。"""
        return {group.id for group in self.groups() if not group.muted}

    def groups_of(self, people: Collection[str], *, admins_only: bool = False) -> list[Group]:
        """这些人还在的群。按群表顺序，每群只列一次。"""
        if not people:
            return []
        admins = " AND m.role IN ('owner', 'admin')" if admins_only else ""
        return self.groups(
            "WHERE openid IN (SELECT m.group_openid FROM members m "
            f"WHERE m.openid IN (SELECT value FROM json_each(?)) AND {_STILL_IN}{admins}) ORDER BY rowid",
            json.dumps([*people]),
        )

    def forget_group(self, group: str) -> bool:
        """我不在这个群了（被移出或群已解散）：删掉关于它的一切，返回原来有没有记着它。
        再被拉进来时，它会是一个全新的群。"""
        if self._db.execute("SELECT 1 FROM groups WHERE openid = ?", (group,)).fetchone() is None:
            return False
        with self.transaction():
            self._forget(group)
        return True

    def _forget(self, group: str) -> None:
        """要在一个事务里做完：只删掉一半的话，剩下的人会一直挂在一个没有了的群上。"""
        # 删掉之前，把这个群能证明的最后一次在场留给 last_present：退了群的是退群那时，其他人是现在
        self._db.execute(
            "UPDATE users SET updated_at = MAX(updated_at, COALESCE("
            "(SELECT left_at FROM departed WHERE group_openid = :group AND openid = users.openid), :now)) "
            "WHERE openid IN (SELECT openid FROM members WHERE group_openid = :group "
            "UNION SELECT openid FROM departed WHERE group_openid = :group)", {"group": group, "now": time.time()})
        for table in ("members", "departed"):
            self._db.execute(f"DELETE FROM {table} WHERE group_openid = ?", (group,))
        self._db.execute("DELETE FROM groups WHERE openid = ?", (group,))

    # ── 群里见过的人 ───────────────────────────────────────────────

    def touch_member(self, group: str, person: str, role: str | None = None, nickname: str | None = None,
                     joined_at: float | None = None, seen: bool = False, listed: bool = False,
                     at: float | None = None) -> bool:
        """记录群里的一个成员：`seen` 表示刚发过言，`listed` 表示平台说他就在群里（他拉我进来的），两者都不是时是在 @ 里遇到的。
        `at` 是那条消息的时间。不知道身份时 `role` 给 None：空串会把记着的盖掉。

        成员是新的，或名字、身份、入群时间有变化，立刻写。只是又发了一次言时按 seen_every 节流：
        每条群消息都走到这里，而每次写入都要等硬盘确认。
        记着已退群的人这样露了面，就是又在群里了：去掉那条记录，不受节流影响（只被 @ 到不算）；
        给了 `at` 时，要晚于记下的退群时间才算（见 clear_departed）。返回是否因此去掉了一条。
        """
        back = (seen or listed) and self.clear_departed(group, person, at)
        row = self._member(group, person)
        if row is not None:
            unchanged = (
                (role is None or role == row["role"])
                and (not nickname or nickname == row["nickname"])
                and (not joined_at or joined_at <= 0 or joined_at == row["joined_at"])
            )
            if unchanged and (not seen or time.time() - (row["last_seen"] or 0) < self.seen_every):
                return back
        last_seen = time.time() if seen else 0
        self._db.execute(
            "INSERT INTO members (group_openid, openid, role, nickname, joined_at, last_seen) "
            "VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(group_openid, openid) DO UPDATE SET "
            "role = COALESCE(?, role), nickname = COALESCE(NULLIF(?, ''), nickname), "
            "joined_at = CASE WHEN ? > 0 THEN ? ELSE joined_at END, last_seen = MAX(last_seen, ?)",
            (group, person, role or "member", nickname or "", joined_at or 0, last_seen,
             role, nickname or "", joined_at or 0, joined_at or 0, last_seen),
        )
        return back

    def _member(self, group: str, person: str) -> sqlite3.Row | None:
        """记着的整行，退了群的也还在。"""
        return self._db.execute("SELECT * FROM members WHERE group_openid = ? AND openid = ?", (group, person)).fetchone()

    def members_of(self, group: str) -> list[Member]:
        """现在在群里的人：见过、没有退群的。没有我自己。"""
        rows = self._db.execute(
            f"SELECT m.openid, {_NAME} AS name FROM members m LEFT JOIN users u ON u.openid = m.openid "
            f"WHERE m.group_openid = ? AND m.openid != ? AND {_STILL_IN}", (group, SELF))
        return [Member(row["openid"], row["name"]) for row in rows]

    def role_in(self, group: str, person: str) -> Role:
        """他在群里的身份；退了群的、没见过的是空的。"""
        row = self._db.execute(f"SELECT role FROM members m WHERE m.group_openid = ? AND m.openid = ? AND {_STILL_IN}",
                               (group, person)).fetchone()
        return _role(row["role"]) if row is not None else ""

    # ── 进群、退群 ────────────────────────────────────────────────
    # 平台说退了群的成员：members 里的行不删，只另记一笔，名单、身份、present 和 last_present 就不再把他算在这个群里。
    # 他再进群、再发言时去掉。
    # 平台的事件会晚到、会颠倒：先后只看它们各自写的时间，不看谁先收到。不在记录里的群（比如我刚被移出的）由调用方先挡住。

    def joined(self, group: str, person: str, at: float) -> bool:
        """平台说他在 at 那时进了群。返回他是不是因此不再算退了群的；比记下的退群还早的进群，什么都不写。"""
        back = self.clear_departed(group, person, after=at, ties=True)
        if self.has_departed(group, person):
            return False
        row = self._member(group, person)
        if row is None or back or at > row["last_seen"]:
            # 重新进群的只能是普通成员，原来记着的管理员身份作废；名字还不知道
            self.touch_person(person)
            self.touch_member(group, person, "member", joined_at=max(at, row["joined_at"] if row is not None else 0))
        elif at > row["joined_at"]:  # 他在那之后已经发过言：身份不动，进群时间照记，晚到的退群要和它比
            self.touch_member(group, person, joined_at=at)
        return back

    def left(self, group: str, person: str, at: float) -> bool:
        """平台说他在 at 那时退了群。返回记下了没有：他在那之后又进过群的不记，是这个事件到晚了。"""
        row = self._member(group, person)
        if row is not None and at < row["joined_at"] <= time.time():
            return False
        self.mark_departed(group, person, at)
        return True

    def mark_departed(self, group: str, person: str, at: float | None = None) -> None:
        self._db.execute(
            "INSERT INTO departed (group_openid, openid, left_at) VALUES (?, ?, ?) "
            # 晚到的旧退群不把时间往回拉
            "ON CONFLICT(group_openid, openid) DO UPDATE SET left_at = MAX(left_at, excluded.left_at)",
            (group, person, at or time.time()),
        )

    def clear_departed(self, group: str, person: str, after: float | None = None, ties: bool = False) -> bool:
        """去掉退群记录，返回去掉了没有。给了 after（发言、进群的时间）时，只有晚于记下的退群时间才去掉：退群前发的、
        却在退群事件之后才到的消息不算回来。`ties` 为真时同一秒也算晚于（进群：平台的时间只到秒，同一秒里退了又进的人
        应当在群里）。先读：每条群消息都走到这里，绝大多数人没有这条记录，不必写盘。"""
        row = self._db.execute("SELECT left_at FROM departed WHERE group_openid = ? AND openid = ?",
                               (group, person)).fetchone()
        if row is None or (after is not None and (after < row["left_at"] if ties else after <= row["left_at"])):
            return False
        self._db.execute("DELETE FROM departed WHERE group_openid = ? AND openid = ?", (group, person))
        return True

    def has_departed(self, group: str, person: str) -> bool:
        return self._db.execute("SELECT 1 FROM departed WHERE group_openid = ? AND openid = ?",
                                (group, person)).fetchone() is not None

    # ── 谁在场 ───────────────────────────────────────────────────

    def present(self) -> set[str]:
        """还能证明在场的人：我在的群里见过、没从那个群退掉的，和我的好友。没露过面的看不到：不在这里不等于已经走了。"""
        rows = self._db.execute(
            "SELECT m.openid FROM members m JOIN groups g ON g.openid = m.group_openid "
            f"WHERE m.openid != ? AND {_STILL_IN} UNION SELECT openid FROM users WHERE friend = 1", (SELF,))
        return {person for (person,) in rows}

    def last_present(self, ids: Iterable[str]) -> dict[str, float]:
        """这些人最后一次能证明在场是什么时候：现在就在场（口径同 present）的是现在；否则取最晚的一次：
        发言、退群、加删好友、他在的群没了，或者头一回见到他。没有任何痕迹的不在结果里，只记着退过群、从没见过的也不在。"""
        rows = self._db.execute(
            "WITH asked AS (SELECT value FROM json_each(:ids)) SELECT openid, MAX(at) FROM ("
            "SELECT openid, CASE WHEN friend = 1 THEN :now ELSE updated_at END AS at FROM users WHERE openid IN asked "
            f"UNION ALL SELECT m.openid, CASE WHEN g.openid IS NOT NULL AND {_STILL_IN} THEN :now ELSE m.last_seen END "
            "FROM members m LEFT JOIN groups g ON g.openid = m.group_openid WHERE m.openid IN asked "
            "UNION ALL SELECT openid, left_at FROM departed WHERE openid IN asked AND openid IN (SELECT openid FROM users)"
            ") GROUP BY openid", {"ids": json.dumps([*ids]), "now": time.time()})
        return {person: float(at) for person, at in rows}


def _role(stored: str) -> Role:
    """在群里的人至少是普通成员：平台没说清楚时按这个算。"""
    return stored if stored in ("owner", "admin") else "member"
