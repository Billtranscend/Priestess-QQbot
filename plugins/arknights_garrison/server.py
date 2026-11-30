"""/卫戍统计：本赛季全服（所有绑定用户里机器人读到过的对局）的卫戍协议统计。纯函数，不涉及 nonebot 和网络。

所有人都算，没有退出选项（所有者定的）；图上只有合计，不出现任何人。为了一两个人的数字不单独露出来：
- 记录到的人不到 MIN_PLAYERS 个时不出图；
- 策略要至少 MIN_GAMES 局、MIN_PLAYERS 个人用过，而且没有一个人占了这个策略一半以上的局（TOP_SHARE），才列出；
- 发指令的人自己的那一栏只和列出的策略比。
“人”按成员算（owner_of：角色 -> 成员），一个成员绑了几个明日方舟角色也只算一个；对不上成员的角色各算一个。
数据是 season.History 里存的对局摘要：森空岛一次只给最近 100 局，存之前的对局没有；“完成”是 completeState 为 1，不是名次。
"""

from __future__ import annotations

from dataclasses import dataclass

from .season import _layers, _well_formed

MIN_GAMES, MIN_PLAYERS = 200, 10
TOP_SHARE = 0.5
TOP_BONDS = 5
MINE = 5  # 自己那一栏最多比几个策略


@dataclass(frozen=True)
class Band:
    band: str
    games: int
    players: int
    wins: int
    boss: int  # Boss 击杀次数合计

    @property
    def rate(self) -> float:
        return 100 * self.wins / self.games if self.games else 0.0

    @property
    def boss_per_game(self) -> float:
        return self.boss / self.games if self.games else 0.0


@dataclass(frozen=True)
class Mine:
    band: str
    games: int
    wins: int
    server: Band | None  # 全服这个策略（没列出时为 None）

    @property
    def rate(self) -> float:
        return 100 * self.wins / self.games if self.games else 0.0


@dataclass(frozen=True)
class Server:
    players: int
    games: int
    wins: int
    seconds: int | None  # 平均一局多少秒；没有起止时间完整的对局时为 None
    bands: list[Band]  # 列出的策略，局数多的在前，同局数时完成率高的在前
    bonds: list[tuple[str, int]]  # 完成的对局里最常见的盟约（叠过层的）和局数
    mine: list[Mine]  # 发指令的人最常用的策略（compare 填上）；没有他的对局时为空

    @property
    def rate(self) -> float:
        return 100 * self.wins / self.games if self.games else 0.0


def summarize(everyone: dict[str, dict[str, list]], owner_of: dict[str, int] | None = None) -> Server:
    """everyone：角色（哈希）-> 本赛季记录到的对局。owner_of：角色 -> 成员，用来按人数（对不上的角色各算一人）。"""
    owner_of = owner_of or {}
    totals: dict[str, list] = {}  # 策略 -> [局数, 完成, Boss, {人: 局数}]
    bonds: dict[str, int] = {}
    people: set = set()
    games = wins = seconds = timed = 0
    for role, records in everyone.items():
        entries = [entry for entry in records.values() if _well_formed(entry)]
        if not entries:
            continue
        person = owner_of.get(role, role)
        people.add(person)
        for entry in entries:
            start, end, band, done, killed = entry[:5]
            done = int(done == 1)
            games += 1
            wins += done
            if 0 < start <= end:
                seconds += end - start
                timed += 1
            if band:
                row = totals.setdefault(band, [0, 0, 0, {}])
                row[0] += 1
                row[1] += done
                row[2] += killed
                row[3][person] = row[3].get(person, 0) + 1
            if done:
                for bond in {bond for bond, layer in _layers(entry) if layer > 0}:  # 从没叠过层的（如绝技）不算
                    bonds[bond] = bonds.get(bond, 0) + 1
    shown = sorted(
        (Band(band, row[0], len(row[3]), row[1], row[2]) for band, row in totals.items()
         if row[0] >= MIN_GAMES and len(row[3]) >= MIN_PLAYERS and max(row[3].values()) <= row[0] * TOP_SHARE),
        key=lambda b: (-b.games, -b.rate),
    )
    top_bonds = sorted(bonds.items(), key=lambda kv: (-kv[1], kv[0]))[:TOP_BONDS]
    return Server(len(people), games, wins, seconds // timed if timed else None, shown, top_bonds, [])


def compare(server: Server, records: dict[str, list] | None) -> Server:
    """加上发指令的人自己用得最多的几个策略（局数多的在前，同局数时完成率高的在前），各配上全服列出的数字。"""
    listed = {b.band: b for b in server.bands}
    counts: dict[str, list[int]] = {}
    for entry in (records or {}).values():
        if _well_formed(entry) and entry[2]:
            row = counts.setdefault(entry[2], [0, 0])
            row[0] += 1
            row[1] += int(entry[3] == 1)
    rows = sorted(counts.items(), key=lambda kv: (-kv[1][0], -kv[1][1] / kv[1][0], kv[0]))[:MINE]
    mine = [Mine(band, n, w, listed.get(band)) for band, (n, w) in rows]
    return Server(server.players, server.games, server.wins, server.seconds, server.bands, server.bonds, mine)
