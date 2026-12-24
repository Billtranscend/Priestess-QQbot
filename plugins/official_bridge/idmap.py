"""官方机器人桥接的 OpenID <-> 编号映射。

官方 API 从不给出 QQ 号或群号：每个用户和群都是一个只对本机器人有意义的 OpenID。本项目的其他
部分（用户表、群插件的 JSON 文件、SUPERUSERS）都以编号为键，所以每个 OpenID 都分到一个编号：

- 首次见到时分配的*虚拟*编号（占位编号），取自 QQ 账号不可能用到的号段；或者
- OpenID 关联上之后，成员真实的 QQ 号 / 群真实的群号，此后存在该号下的数据重新归其所有。

人和群本身（名字、好友、谁在哪个群、谁退了群）按 OpenID 记，规矩都在 priestess/qq/people.py；这里只加编号，和
早先按 QQ 号保存的名单表。
"""

from __future__ import annotations

import json
import sqlite3
import time
from collections.abc import Iterable
from pathlib import Path

from nonebot import logger

from priestess.qq.people import SELF, People

# QQ 号和群号都是 32 位的；比这更大的数不会和真实号码冲突。
USER_BASE = 9 * 10**9
GROUP_BASE = 8 * 10**9
BASES = {"users": USER_BASE, "groups": GROUP_BASE}

_ROSTER = """
CREATE TABLE IF NOT EXISTS roster (
    gid INTEGER NOT NULL,
    uid INTEGER NOT NULL,
    nickname TEXT NOT NULL DEFAULT '',
    card TEXT NOT NULL DEFAULT '',
    role TEXT NOT NULL DEFAULT 'member',
    joined_at REAL NOT NULL DEFAULT 0,
    PRIMARY KEY (gid, uid)
);
"""


class IdMap(People):
    def __init__(self, path: Path) -> None:
        used = path.with_name(f"{path.name}.used")  # 发过编号的记号：库没了的话，从头再发就会把别人的编号发给新来的
        if used.exists() and not (path.is_file() and path.stat().st_size):
            raise RuntimeError(f"official bridge: {path.name} is missing or empty, but numbers were given out from it before. "
                               "Not starting: they would be given out a second time. "
                               f"Restore it from a backup; delete {used.name} only to start over")
        super().__init__(path)
        self._db.executescript(_ROSTER)
        try:
            used.touch()
        except OSError as e:
            logger.warning(f"official bridge: {used.name} not written ({type(e).__name__})")

    @property
    def people(self) -> People:
        """给只认 OpenID 的代码用：还是同一个对象、同一个连接，新来的人照样有编号。这里的 group、groups 是按编号取整行的，
        从这一份问到的才是 People 里的那两个。"""
        return super()

    def _number(self, table: str, column: str) -> int:
        """一个从未分配过的占位编号。

        持有者关联到真实号码后空出来的编号不能再给别人：原持有者存在它下面的东西（用户表里的
        绑定、订阅）会变成新来者的。所以记下最后分配的编号，而不是根据当前谁持有什么来推算。
        """
        base, key = BASES[table], f"last_{table}_{column}"
        row = self._db.execute(f"SELECT MAX({column}) FROM {table} WHERE {column} > ?", (base,)).fetchone()
        number = max(row[0] or base, int(self.meta(key) or 0)) + 1
        self.set_meta(key, str(number))
        return number

    # 用户

    def skip_numbers(self, last: int) -> None:
        """用户表里已经发到了这个编号，以后只发比它大的。映射表从旧备份恢复过时，它自己不知道后来又发了哪些；
        没进用户表的编号（只在封禁、退出名单上的）也不知道，所以多跳过一些。"""
        if last > max(USER_BASE, int(self.meta("last_users_uid") or 0)):
            self.set_meta("last_users_uid", str(last + 1000))

    def user_id(self, openid: str, nickname: str | None = None, friend: bool = False) -> int:
        """他的编号，头一回见到的发一个；顺带记下新名字和好友（见 People.touch_person）。"""
        row = self.user_by_openid(openid)
        if row is None or nickname or friend:  # 只问编号时不再多查一遍：列群成员要逐人问，一个群就有成百上千人
            self.touch_person(openid, nickname, friend)
        return (row or self.user_by_openid(openid))["uid"]

    def user_openid(self, uid: int) -> str | None:
        row = self._db.execute("SELECT openid FROM users WHERE uid = ?", (int(uid),)).fetchone()
        return row["openid"] if row else None

    def user(self, uid: int) -> sqlite3.Row | None:
        return self._db.execute("SELECT * FROM users WHERE uid = ?", (int(uid),)).fetchone()

    def user_by_openid(self, openid: str) -> sqlite3.Row | None:
        return self._db.execute("SELECT * FROM users WHERE openid = ?", (openid,)).fetchone()

    def _numbers(self, openids: Iterable[str]) -> dict[str, int]:
        """这些人的编号。没有编号的（只有退群记录、从没见过的人）不在里面。"""
        rows = self._db.execute("SELECT openid, uid FROM users WHERE openid IN (SELECT value FROM json_each(?))",
                                (json.dumps([*openids]),))
        return {row["openid"]: row["uid"] for row in rows}

    def names_under(self, uid: int) -> set[str]:
        """这个编号在各处用过的昵称和群名片。"""
        openid = self.user_openid(uid)
        rows = self._db.execute("SELECT nickname, card FROM roster WHERE uid = ?", (int(uid),))
        return (self.names_of(openid) if openid else set()) | {name for row in rows for name in row if name}

    def numbers_named(self, name: str) -> set[int]:
        """昵称或群名片正好是 name 的编号。"""
        if not name:
            return set()
        rows = self._db.execute("SELECT uid FROM roster WHERE nickname = ? OR card = ?", (name, name))
        return {*self._numbers(self.named(name)).values(), *(uid for (uid,) in rows)}

    # 群

    def group_id(self, openid: str) -> int:
        """这个群的编号，头一回见到的发一个；记着停用的重新算在用（见 People.touch_group）。"""
        self.touch_group(openid)
        return self.group_by_openid(openid)["gid"]

    def group_openid(self, gid: int) -> str | None:
        row = self._db.execute("SELECT openid FROM groups WHERE gid = ?", (int(gid),)).fetchone()
        return row["openid"] if row else None

    def group(self, gid: int) -> sqlite3.Row | None:
        return self._db.execute("SELECT * FROM groups WHERE gid = ?", (int(gid),)).fetchone()

    def groups(self, active_only: bool = True) -> list[sqlite3.Row]:
        where = " WHERE active = 1" if active_only else ""
        return self._db.execute(f"SELECT * FROM groups{where} ORDER BY gid").fetchall()

    def group_by_openid(self, openid: str) -> sqlite3.Row | None:
        return self._db.execute("SELECT * FROM groups WHERE openid = ?", (openid,)).fetchone()

    set_group_muted = People.mute  # 桥接里的叫法

    def link_group(self, openid: str, gid: int) -> None:
        gid = int(gid)
        self._db.execute("BEGIN IMMEDIATE")
        try:
            holder = self._db.execute("SELECT openid FROM groups WHERE gid = ?", (gid,)).fetchone()
            if holder is not None and holder["openid"] != openid:
                self._db.execute(
                    "UPDATE groups SET gid = ?, linked = 0, updated_at = ? WHERE openid = ?",
                    (self._number("groups", "gid"), time.time(), holder["openid"]),
                )
            self._db.execute(
                "INSERT INTO groups (openid, gid, linked, updated_at) VALUES (?, ?, 1, ?) "
                "ON CONFLICT(openid) DO UPDATE SET gid = excluded.gid, linked = 1, updated_at = excluded.updated_at",
                (openid, gid, time.time()),
            )
            self._db.execute("COMMIT")
        except BaseException:
            self._db.execute("ROLLBACK")
            raise

    def forget_group(self, openid: str) -> int | None:
        """同 People.forget_group，返回它原来的编号；没有记着它时是 None。"""
        row = self.group_by_openid(openid)
        return int(row["gid"]) if super().forget_group(openid) else None

    def _forget(self, openid: str) -> None:
        """连同名单表里这个群的：先删，靠群的那一行才找得到它的编号。"""
        gid = self.group_by_openid(openid)["gid"]
        self._db.execute("DELETE FROM roster WHERE gid = ?", (gid,))
        for kept in ("roster_taken", "roster_final"):
            self.drop_meta(f"{kept}:{gid}")
        super()._forget(openid)

    # 群里见过的成员

    def known_in(self, group: str) -> set[str]:
        """记录里这个群的人：见过的成员，和名单表上已认出的人（按 OpenID）。"""
        rows = self._db.execute("SELECT u.openid FROM groups g JOIN roster r ON r.gid = g.gid "
                                "JOIN users u ON u.uid = r.uid AND u.linked = 1 WHERE g.openid = ?", (group,))
        return super().known_in(group) | {openid for (openid,) in rows}

    def count_known(self, group_openid: str, gid: int, self_id: int) -> int:
        """群人数：和 Bridge._members_known 列出的一样多（不看退群标记），但不逐人取资料：读全过名单的群一个就有成百上千人。"""
        return self._db.execute(
            "SELECT (SELECT COUNT(*) FROM members WHERE group_openid = ?1 AND openid != ?2) + "
            "(SELECT COUNT(*) FROM roster r WHERE r.gid = ?3 AND r.uid != ?4 AND r.uid NOT IN ("
            "SELECT u.uid FROM members m JOIN users u ON u.openid = m.openid WHERE m.group_openid = ?1 AND m.openid != ?2))",
            (group_openid, SELF, int(gid), int(self_id)),
        ).fetchone()[0]

    def departed_uids(self, group_openid: str) -> set[int]:
        """该群已退群成员现在的编号。认出的人是 QQ 号，名单表（roster）里按 QQ 号记的同一个人也就对得上。"""
        rows = self._db.execute("SELECT u.uid FROM departed d JOIN users u ON u.openid = d.openid WHERE d.group_openid = ?", (group_openid,))
        return {row["uid"] for row in rows}

    # 谁在场

    def present_numbers(self) -> set[str]:
        """还能证明在场的人现在的编号（字符串）：People.present 里的人，和名单表上还算在场的号。不联网、不写库。"""
        return {str(uid) for uid in (*self._numbers(self.present()).values(), *self._present_on_rosters())}

    def numbers_last_present(self, numbers: Iterable[str]) -> dict[str, float]:
        """这些编号最后一次能证明在场是什么时候：见 People.last_present；名单表上还算在场的号，是现在。
        没有任何痕迹的不在结果里。不联网、不写库。"""
        wanted = {int(number) for number in numbers if str(number).isdigit()}
        rows = self._db.execute("SELECT openid, uid FROM users WHERE uid IN (SELECT value FROM json_each(?))",
                                (json.dumps([*wanted]),))
        uids = {row["openid"]: row["uid"] for row in rows}
        last, now = {uids[openid]: at for openid, at in self.last_present(uids).items()}, time.time()
        for uid in wanted & self._present_on_rosters():
            last[uid] = max(now, last.get(uid, now))
        return {str(uid): at for uid, at in last.items()}

    def _present_on_rosters(self) -> set[int]:
        """活跃群名单表上的号，除非它已认出、而认出的 OpenID 在那个群有退群标记。"""
        rows = self._db.execute(
            "SELECT r.uid FROM roster r JOIN groups g ON g.gid = r.gid AND g.active = 1 "
            "WHERE NOT EXISTS (SELECT 1 FROM users u JOIN departed d "
            "ON d.openid = u.openid AND d.group_openid = g.openid WHERE u.uid = r.uid AND u.linked = 1)")
        return {uid for (uid,) in rows}

    # 名单表：一些群早先保存下来的完整成员名单（按 QQ 号），不再更新；和见过的成员一起算作群成员

    def roster(self, gid: int) -> list[sqlite3.Row]:
        return self._db.execute("SELECT * FROM roster WHERE gid = ?", (int(gid),)).fetchall()

    def roster_member(self, gid: int, uid: int) -> sqlite3.Row | None:
        return self._db.execute("SELECT * FROM roster WHERE gid = ? AND uid = ?", (int(gid), int(uid))).fetchone()
