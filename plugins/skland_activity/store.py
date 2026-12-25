"""活跃档要记的东西：data/skland_activity/activity.sqlite3（一个 SQLite 文件，deploy/daily_backup.py 每天带上它）。

- roles：每个角色第一次、最近一次读到状态的时间和最后在线时间（角色按 skland_characters 的 id）；
- sanity：角色哪天最后在线时理智不到一半（这一天按最后在线的时间算，不按读的时间）；
- commands：谁（openid）哪天发过哪款游戏的指令。
理智和指令只留 KEEP_DAYS 天；不再绑定的角色每天删一次。不存令牌、昵称和游戏 id。
"""

from __future__ import annotations

import sqlite3
from datetime import date, timedelta
from pathlib import Path

from .status import Status
from .tiers import COMMAND_WINDOW, SANITY_WINDOW, Member, day_of

KEEP_DAYS = 14
FRESH = 6 * 3600  # 这么久以内读到的状态才算这一晚的（01:08 那一轮用 00:30 同步时读到的）
SCHEMA = """
CREATE TABLE IF NOT EXISTS roles (role INTEGER PRIMARY KEY, game TEXT NOT NULL, first_read REAL NOT NULL,
                                  read_at REAL, last_online INTEGER) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS sanity (role INTEGER NOT NULL, day TEXT NOT NULL, spent INTEGER NOT NULL, PRIMARY KEY (role, day)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS commands (person TEXT NOT NULL, game TEXT NOT NULL, day TEXT NOT NULL,
                                     PRIMARY KEY (person, game, day)) WITHOUT ROWID;
"""


class Store:
    def __init__(self, path: Path) -> None:
        self.path = path
        self._db: sqlite3.Connection | None = None

    def _connect(self) -> sqlite3.Connection:
        """一直开着的一个连接，第一次用时打开。WAL 加 synchronous=FULL：每次提交都先落盘再返回，落盘次数比回滚日志少。"""
        if self._db is None:
            new = not self.path.exists()
            self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            db = sqlite3.connect(self.path, timeout=5)
            if new:
                self.path.chmod(0o600)
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("PRAGMA synchronous=FULL")
            db.executescript(SCHEMA)
            self._db = db
        return self._db

    def seen(self, game: str, role: int, status: Status | None, now: float) -> None:
        """这一晚读到了这个角色的状态；status 为 None 是没读到：什么都不记（没读到的不算读过的天数）。"""
        if status is None:
            return
        with self._connect() as db:
            db.execute("INSERT INTO roles (role, game, first_read) VALUES (?, ?, ?) ON CONFLICT (role) DO NOTHING", (role, game, now))
            db.execute("UPDATE roles SET read_at = ?, last_online = ? WHERE role = ?", (now, status.last_online, role))
            if status.spent is not None:
                db.execute("INSERT INTO sanity VALUES (?, ?, ?) ON CONFLICT (role, day) DO UPDATE SET spent = max(spent, excluded.spent)",
                           (role, day_of(status.last_online).isoformat(), int(status.spent)))

    def command(self, person: str, game: str, now: float) -> None:
        with self._connect() as db:
            db.execute("INSERT OR IGNORE INTO commands VALUES (?, ?, ?)", (person, game, day_of(now).isoformat()))

    def member(self, game: str, roles: list[int], openids: list[str], now: float,
               fresh: dict[int, Status | None] | None = None) -> Member:
        """一个成员（roles 是他这款游戏的角色，openids 是他的每个 QQ）定档用的数据。

        fresh 是这一晚刚读到的状态（每个角色一项，没读到为 None）；不给时用存着的、FRESH 以内读到的。
        有角色这一晚没有状态时 last_online 为 None：当作在线过。"""
        since = (day_of(now) - timedelta(days=max(SANITY_WINDOW, COMMAND_WINDOW))).isoformat()
        db = self._connect()
        marks = ",".join("?" * len(roles))
        rows = db.execute(f"SELECT role, first_read, read_at, last_online FROM roles WHERE role IN ({marks})", roles).fetchall() if roles else []
        spent = db.execute(f"SELECT DISTINCT day FROM sanity WHERE role IN ({marks}) AND spent = 1 AND day >= ?", (*roles, since)).fetchall() if roles else []
        his = ",".join("?" * len(openids))
        used = db.execute(f"SELECT DISTINCT day FROM commands WHERE game = ? AND person IN ({his}) AND day >= ?",
                          (game, *openids, since)).fetchall() if openids else []
        if fresh is None:
            known = {role: last for role, _, read_at, last in rows if read_at is not None and now - read_at <= FRESH and last is not None}
            latest = [known.get(role) for role in roles]
        else:
            latest = [None if fresh.get(role) is None else fresh[role].last_online for role in roles]
        first = min((first_read for _, first_read, _, _ in rows), default=None)
        return Member(first_read=first, spent_days=frozenset(date.fromisoformat(d) for d, in spent),
                      command_days=frozenset(date.fromisoformat(d) for d, in used),
                      last_online=max(latest) if latest and None not in latest else None)

    def prune(self, alive: set[int], now: float) -> int:
        """删掉不再绑定的角色和 KEEP_DAYS 天以前的理智、指令记录；返回删掉的角色数。alive 为空时不删角色（多半是没读到）。"""
        cutoff = (day_of(now) - timedelta(days=KEEP_DAYS)).isoformat()
        with self._connect() as db:
            gone = [role for role, in db.execute("SELECT role FROM roles") if role not in alive] if alive else []
            db.executemany("DELETE FROM roles WHERE role = ?", [(role,) for role in gone])
            db.executemany("DELETE FROM sanity WHERE role = ?", [(role,) for role in gone])
            db.execute("DELETE FROM sanity WHERE day < ?", (cutoff,))
            db.execute("DELETE FROM commands WHERE day < ?", (cutoff,))
        return len(gone)
