"""战绩图上的内容：森空岛的战绩、资源表和本赛季记录到的对局，一次算成要写的名字和数字。卫戍榜的一行也从这里取。

官方生涯的奖杯和场次加上官方截止之后结束的对局（live.py）；常用策略、常用盟约、Boss 击杀和游戏时长按本赛季记录到的对局算
（season.py）。对局一次能有 100 局，每局十来个干员，只在要画时才算（View.records）。

改自 nonebot-plugin-skland 的 schemas/arknights/garrison.py（MIT，见 THIRD_PARTY_NOTICES）。
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from html import unescape
from typing import NamedTuple
from urllib.parse import quote

from plugins.skland.schemas.garrison import (
    GarrisonAbilityInfo, GarrisonBandInfo, GarrisonBondInfo, GarrisonBossInfo, GarrisonCareer, GarrisonChess,
    GarrisonChessInfo, GarrisonData, GarrisonEquipInfo, GarrisonRecord, GarrisonRecordBoss, GarrisonResource,
    GarrisonResources, GarrisonTitleInfo, GarrisonVersion,
)

from .live import after_official
from .season import Season, official_bands, summarize

PREFERENCES = 5  # 常用策略、常用盟约各列几个
MODES = {"SINGLE": "独立", "MULTI": "联合", "LOCAL": "教学模拟"}
SERVERS = {"1": "官服", "2": "bilibili服"}
PLATED, PLAIN = "彩标", "普通标"
PLATED_AT, PLAIN_AT = 6, 3  # 同一个策略完成几次模拟得镀层的、普通的标识
RATINGS = {"COIN": "资金管理", "KILL": "补救能力", "DAMAGE": "领袖挑战", "BOND": "盟约理解", "CHAR": "人力调度", "EQUIP": "装备活用"}
NORMAL_TITLES, SPECIAL_TITLES, OTHER_TITLES = "普通称号", "特殊称号", "其他称号"
BOSS_NAMES = {
    "enemy_1521_dslily": "盐风主教昆图斯",
    "enemy_1559_vtlionk": "阿利斯泰尔，帝国余晖",
    "enemy_2054_smdeer": "“萨米的意志”",
    "enemy_2124_dyjsfg": "矩兽",
    "enemy_9013_acstmk": "假想敌：胄",
    "enemy_9013_acstmk_2": "假想敌：胄",
    "enemy_9017_achunt": "假想敌：铳",
    "enemy_9017_achunt_2": "假想敌：铳",
    "enemy_9021_acduml": "假想敌：管",
    "enemy_9021_acduml_2": "假想敌：管",
    "enemy_9029_acfnc": "假想敌：械",
    "enemy_9035_acspider": "假想敌：茧",
    "enemy_9037_aceel": "假想敌：鳍",
}
BOSS_ICON = "https://raw.githubusercontent.com/yuanyan3060/ArknightsGameResource/main/enemy/{}.png"

SCOPE = "本赛季记录到 {} 局"
NO_RECORDS = "暂无战绩记录"
NO_BEST = "暂无数据"
NO_TIME = "未知"
NO_DURATION = "未提供"
NO_STRATEGY = "未提供策略"
NO_DIFFICULTY = "未提供难度"
NO_OPERATOR = "未知干员"
NO_SEASON = "未知赛季"
ELITE, COMMON, NO_RANK = "精锐", "普通", "未知"
ALL_GAMES, FAVORED_GAMES = "战绩记录", "收藏战绩"
NO_SUCH_GAME = "{}编号超出范围：共 {total} 条，请选择 1..{total} 中的编号"

_GAME_TAG = re.compile(r"<@[^>]*>|</>|</?(?:color|size|font|sprite)(?:=[^>]*)?>", re.IGNORECASE)
_TAG = re.compile(r"<([^<>]*)>")
_HTML_TAG = re.compile(r"/?(?:a|b|br|div|em|i|img|p|s|span|strong|u|script|style)(?:\s.*|/)?$", re.IGNORECASE)
_TITLE_PICTURE = re.compile(r"comment_icon_[1-6](?:_[0-2])?")


def plain(text: str) -> str:
    """去掉游戏和网页的标签。别的尖括号里是文字：成对的只去掉括号，落单的换成〈〉。"""
    text = _GAME_TAG.sub("", unescape(text).replace("\\n", "\n"))
    text = _TAG.sub(lambda match: "" if _HTML_TAG.fullmatch(match[1]) else match[1], text)
    return text.replace("<", "〈").replace(">", "〉").strip()


class Label(NamedTuple):
    """一个名字和它的图标（没有时为空）。"""

    name: str
    icon_url: str


@dataclass(slots=True)
class Mode:
    label: str
    total: int
    wins: int
    losses: int
    win_percent: float | None  # 官方没给全、又没有对局可加时为 None


@dataclass(slots=True)
class Strategy:
    name: str
    icon_url: str
    badge: str
    games: int
    win_percent: float | None  # 只按记录到的对局算，一局也没记录到时为 None


@dataclass(slots=True)
class Badge:
    """一个策略的标识。"""

    name: str
    icon_url: str
    kind: str  # 彩标、普通标，还没有的是空的
    left: int  # 再完成几次到下一种，已经是彩标的是 0


@dataclass(slots=True)
class Covenant:
    name: str
    icon_url: str
    layer: int  # 常用盟约里是最高的层数
    games: int = 0


@dataclass(slots=True)
class Title:
    name: str
    count: int


@dataclass(slots=True)
class Equipment:
    name: str
    icon_url: str
    description: str


@dataclass(slots=True)
class Operator:
    char_id: str
    name: str
    tier: int
    rank_label: str
    level: int
    elite_phase: int
    equipment: list[Equipment]
    abilities: list[str]


@dataclass(slots=True)
class Boss:
    name: str
    icon_url: str
    is_hidden: bool
    is_killed: bool


@dataclass(slots=True)
class Record:
    """一局。"""

    index: int  # 从 1 起，按森空岛给的顺序；全部和收藏各编各的号
    success: bool
    is_favored: bool
    mode_label: str
    difficulty_label: str
    rounds: int
    ended_at: int
    duration_label: str
    trophy_after: int
    trophy_change: int
    coin_cost: int
    kill_count: int
    strategy: Label
    operators: list[Operator]
    covenants: list[Covenant]
    bosses: list[Boss]
    events: list[str]


@dataclass(slots=True)
class View:
    """一个角色的战绩。"""

    nickname: str
    server_name: str
    level: int
    avatar_url: str
    season_name: str  # 看单局时是那一局的赛季
    trophies: int | None
    likes: int | None
    best: str
    modes: list[Mode]
    scope: str  # 下面几项按哪些对局算
    boss_kills: int | None
    hidden_kills: int | None
    play_time: str
    strategies: list[Strategy]
    badges: list[Badge]  # 当前版本的每个策略
    recorded_all: bool  # 本赛季的对局都记录到了，“再完成几次”是准的
    covenants: list[Covenant]
    titles: dict[str, list[Title]]
    ratings: dict[str, int | None]
    favored: bool
    games: list[GarrisonRecord]  # 要看的对局：全部或收藏
    favorites: set[str]
    resources: GarrisonResources

    @property
    def total(self) -> int:
        return sum(mode.total for mode in self.modes)

    @property
    def wins(self) -> int:
        return sum(mode.wins for mode in self.modes)

    def records(self, start: int, stop: int) -> list[Record]:
        """要画的几局，start、stop 和切片一样。"""
        return [
            _record(game, index, game.id in self.favorites, self.resources)
            for index, game in enumerate(self.games[start:stop], start + 1)
        ]


def build(
    data: GarrisonData, resources: GarrisonResources, kept: dict[str, list], *, uid: str, server_name: str,
    channel_master_id: str, now: float, favored: bool = False, record_index: int | None = None,
) -> View:
    """kept 是本赛季记录到的对局（season.History）。只看第 record_index 局时，没有这一局就抛 ValueError，文字给成员看。"""
    current, career, player = resources.current, data.career, data.gameUserInfo
    games = data.history.favourRecords if favored else data.history.records
    if record_index is not None and not 1 <= record_index <= len(games):
        raise ValueError(NO_SUCH_GAME.format(FAVORED_GAMES if favored else ALL_GAMES, total=len(games)))
    version = current.versionInfo if record_index is None else _version(games[record_index - 1], resources)
    later = after_official(data.history.records, career.totalTrophyCnt, current.versionInfo.activityId, now)
    season = summarize(kept, official_bands(career))
    modes, done = _modes(career, later), _completed(season, career)
    return View(
        nickname=plain(player.name) or plain(uid),
        server_name=plain(SERVERS.get(channel_master_id, server_name)),
        level=player.level,
        avatar_url=player.avatar.url if player.avatar else "",
        season_name=plain(version.seasonName) or plain(version.activityId) or NO_SEASON,
        trophies=later[-1].trophyAfter if later else career.totalTrophyCnt,
        likes=career.totalBeLikeCnt,
        best=plain(career.mode) or NO_BEST,
        modes=modes,
        scope=SCOPE.format(season.games) if season.games else NO_RECORDS,
        boss_kills=season.boss if season.games else None,
        hidden_kills=season.hidden if season.games else None,
        play_time=_play_time(season.seconds),
        strategies=_strategies(season, done, resources),
        badges=[_badge(strategy(current, band), done[band]) for band in current.bandInfo],
        recorded_all=season.games >= sum(mode.total for mode in modes),
        covenants=_covenants(season, resources),
        titles=_titles(career, current),
        ratings={label: career.titleTypeCnt.get(key) for key, label in RATINGS.items()},
        favored=favored,
        games=games,
        favorites={game.id for game in data.history.favourRecords},
        resources=resources,
    )


def _version(game: GarrisonRecord, resources: GarrisonResources) -> GarrisonVersion:
    """一局打的时候的版本；资源表里没有时只知道活动的编号。"""
    table = resources.for_version(game.versionId, game.activityId)
    return table.versionInfo if table else GarrisonVersion(activityId=game.activityId)


def listed(resources: GarrisonResources, kind: str, key: str) -> GarrisonResource:
    """写名字和图标用的资源表：当前版本的；协议更新后换下的策略、盟约当前版本里没有，用还有它的旧版本的。"""
    current = resources.current
    return next((table for table in resources.resources if key in getattr(table, kind)), current)


def strategy(table: GarrisonResource, band_id: str) -> Label:
    """策略的名字和图标；表里没有的写编号。"""
    found = table.bandInfo.get(band_id) or GarrisonBandInfo()
    return Label(plain(found.name or found.effectName or band_id) or NO_STRATEGY, found.icon)


def covenant(table: GarrisonResource, bond_id: str) -> Label:
    """盟约的名字和图标；表里没有的写编号。"""
    found = table.bondInfo.get(bond_id) or GarrisonBondInfo()
    return Label(plain(found.name or bond_id), found.icon)


def _modes(career: GarrisonCareer, later: list[GarrisonRecord]) -> list[Mode]:
    """独立、联合各打了几局：官方的数字加上官方截止之后结束的对局。"""
    modes = []
    for kind, total, wins in (
        ("SINGLE", career.totalSingleBattleCnt, career.totalSingleBattleWinCnt),
        ("MULTI", career.totalMultiBattleCnt, career.totalMultiBattleWinCnt),
    ):
        if later:
            games = [game for game in later if game.modeType == kind]
            total = (total or 0) + len(games)
            wins = (wins or 0) + sum(game.completeState == 1 for game in games)
        known = total is not None and wins is not None
        modes.append(Mode(
            label=MODES[kind], total=total or 0, wins=wins or 0, losses=total - wins if known else 0,
            win_percent=100 * wins / total if known and total else None,
        ))
    return modes


def _play_time(seconds: int | None) -> str:
    if seconds is None:
        return NO_TIME
    hours, minutes = divmod(seconds // 60, 60)
    return f"{hours}时{minutes}分" if hours else f"{minutes}分"


def _completed(season: Season, career: GarrisonCareer) -> Counter[str]:
    """每个策略至少完成过几次：记录到的，和官方给的标识说明的，取多的。官方每天刷新一次，记录里有当天刚打的。"""
    done = Counter({band: wins for band, _, _, wins in season.bands})
    for badge in career.bandBadges:
        done[badge.id] = max(done[badge.id], PLATED_AT if badge.masterVictor else PLAIN_AT)
    return done


def _badge(label: Label, done: int) -> Badge:
    kind = PLATED if done >= PLATED_AT else PLAIN if done >= PLAIN_AT else ""
    return Badge(*label, kind=kind, left=max((PLATED_AT if kind else PLAIN_AT) - done, 0))


def _strategies(season: Season, done: Counter[str], resources: GarrisonResources) -> list[Strategy]:
    return [
        Strategy(*(label := strategy(listed(resources, "bandInfo", band), band)), badge=_badge(label, done[band]).kind,
                 games=shown, win_percent=100 * wins / recorded if recorded else None)
        for band, shown, recorded, wins in season.bands[:PREFERENCES]
    ]


def _covenants(season: Season, resources: GarrisonResources) -> list[Covenant]:
    layered = [bond for bond in season.bonds if bond[3]] or season.bonds  # 从没叠过层的（如「绝技」）不列
    return [
        Covenant(*covenant(listed(resources, "bondInfo", bond), bond), layer=layer, games=games)
        for bond, games, _, layer in layered[:PREFERENCES]
    ]


def _titles(career: GarrisonCareer, table: GarrisonResource) -> dict[str, list[Title]]:
    """官方分好了普通和特殊的在前；只有次数的看资源表里的图标是哪一类，看不出的算其他。"""
    groups: dict[str, list[Title]] = {NORMAL_TITLES: [], SPECIAL_TITLES: [], OTHER_TITLES: []}
    counts = career.titleCntInfo
    seen = set()
    for group, titles in ((NORMAL_TITLES, career.normalTitles), (SPECIAL_TITLES, career.specialTitles)):
        for title in titles:
            if title.id in seen:
                continue
            seen.add(title.id)
            found = table.titleInfo.get(title.id) or GarrisonTitleInfo()
            count = counts.get(title.id) if title.count is None else title.count
            groups[group].append(Title(plain(title.name or found.name or title.id), count or 0))
    for title_id, count in counts.items():
        if title_id in seen:
            continue
        found = table.titleInfo.get(title_id) or GarrisonTitleInfo()
        picture = found.picId if _TITLE_PICTURE.fullmatch(found.picId) else ""
        special, normal = picture.endswith("_0"), picture.endswith(("_1", "_2"))
        group = SPECIAL_TITLES if special else NORMAL_TITLES if normal else OTHER_TITLES
        groups[group].append(Title(plain(found.name or title_id), count))
    return groups


def _record(game: GarrisonRecord, index: int, favored: bool, resources: GarrisonResources) -> Record:
    table = resources.for_version(game.versionId, game.activityId) or GarrisonResource()
    operators = [_operator(chess, table) for chess in game.chessSquad]
    operators.sort(key=lambda operator: (-operator.tier, -operator.elite_phase, -operator.level))
    return Record(
        index=index,
        success=game.completeState == 1,
        is_favored=favored,
        mode_label=MODES.get(game.modeType, plain(game.modeType)),
        difficulty_label=plain(game.mode or game.modeDifficulty) or NO_DIFFICULTY,
        rounds=game.passRound,
        ended_at=game.gameEndTs,
        duration_label=_duration(game.gameStartTs, game.gameEndTs),
        trophy_after=game.trophyAfter,
        trophy_change=game.trophyAfter - game.trophyBefore,
        coin_cost=game.coinCost,
        kill_count=game.killCnt,
        strategy=strategy(table, game.bandId),
        operators=operators,
        covenants=[
            Covenant(*covenant(table, bond.bondId), layer=bond.layer)
            for bond in sorted(game.bondInfo, key=lambda bond: bond.layer, reverse=True)
        ],
        bosses=[_boss(boss, table) for boss in game.acBossInfo],
        events=[plain(event) for event in game.events],
    )


def _duration(start: int, end: int) -> str:
    if not 0 < start <= end:
        return NO_DURATION
    minutes, seconds = divmod(end - start, 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}时{minutes}分{seconds}秒" if hours else f"{minutes}分{seconds}秒"


def _boss(boss: GarrisonRecordBoss, table: GarrisonResource) -> Boss:
    found = table.bossInfo.get(boss.bossId) or GarrisonBossInfo()
    enemy = plain(found.handbookEnemyId or found.enemyId)
    name = BOSS_NAMES.get(enemy, enemy or plain(boss.bossId))
    return Boss(name, BOSS_ICON.format(quote(enemy, safe="")) if enemy else "", boss.isHidden, boss.isKilled)


def _operator(chess: GarrisonChess, table: GarrisonResource) -> Operator:
    found = table.chessInfo.get(chess.chessId) or GarrisonChessInfo()
    info = chess.chessInfo or found  # 对局里带着的是打那一局时的等级
    char_id = chess.charId or info.charId or found.charId
    equipment = []
    for equip in chess.equips:
        item = table.equipInfo.get(equip.equipId) or GarrisonEquipInfo()
        equipment.append(Equipment(plain(item.name or equip.equipId), item.icon, plain(item.desc)))
    return Operator(
        char_id=plain(char_id),
        name=plain(info.charName or found.charName or char_id or chess.chessId) or NO_OPERATOR,
        tier=info.chessLevel,
        rank_label=_rank(info),
        level=info.charLevel,
        elite_phase=info.evolvePhase,
        equipment=equipment,
        abilities=[
            plain((table.garrisonInfo.get(key) or GarrisonAbilityInfo()).description) for key in info.garrisonIds
        ],
    )


def _rank(info: GarrisonChessInfo) -> str:
    if not info.id or not info.goldenChessId:
        return NO_RANK
    return ELITE if info.id == info.goldenChessId else COMMON
