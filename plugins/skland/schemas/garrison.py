"""卫戍协议：森空岛的战绩和资源表。只写图上和榜上用得到的字段，别的字段变了或没了都不影响。

改自 nonebot-plugin-skland 的 schemas/arknights/garrison.py（MIT，见 THIRD_PARTY_NOTICES）。
"""

from __future__ import annotations

from pydantic import BaseModel, Field, OnErrorOmit

NO_ACTIVITY = "卫戍协议资源未提供有效的当前活动"
NO_VERSION = "卫戍协议资源未提供有效的当前版本"


class GarrisonVersion(BaseModel):
    versionId: str = ""
    activityId: str = ""
    seasonName: str = ""


class GarrisonBandInfo(BaseModel):
    name: str = ""
    effectName: str = ""
    icon: str = ""


class GarrisonBondInfo(BaseModel):
    name: str = ""
    icon: str = ""


class GarrisonEquipInfo(BaseModel):
    name: str = ""
    desc: str = ""
    icon: str = ""


class GarrisonChessInfo(BaseModel):
    id: str = ""
    goldenChessId: str = ""
    chessLevel: int = 0
    charId: str = ""
    charName: str = ""
    charLevel: int = 0
    evolvePhase: int = 0
    garrisonIds: list[str] = Field(default_factory=list)


class GarrisonAbilityInfo(BaseModel):
    description: str = ""


class GarrisonTitleInfo(BaseModel):
    name: str = ""
    picId: str = ""


class GarrisonBossInfo(BaseModel):
    enemyId: str = ""
    handbookEnemyId: str = ""


class GarrisonResource(BaseModel):
    """一个版本的资源表。"""

    versionInfo: GarrisonVersion = Field(default_factory=GarrisonVersion)
    bandInfo: dict[str, GarrisonBandInfo] = Field(default_factory=dict)
    bondInfo: dict[str, GarrisonBondInfo] = Field(default_factory=dict)
    equipInfo: dict[str, GarrisonEquipInfo] = Field(default_factory=dict)
    chessInfo: dict[str, GarrisonChessInfo] = Field(default_factory=dict)
    garrisonInfo: dict[str, GarrisonAbilityInfo] = Field(default_factory=dict)
    titleInfo: dict[str, GarrisonTitleInfo] = Field(default_factory=dict)
    bossInfo: dict[str, GarrisonBossInfo] = Field(default_factory=dict)


class GarrisonResources(BaseModel):
    """各版本的资源表，第一张是当前版本的。"""

    resources: list[GarrisonResource]

    @property
    def current_activity_id(self) -> str:
        if not self.resources or not self.resources[0].versionInfo.activityId.strip():
            raise ValueError(NO_ACTIVITY)
        return self.resources[0].versionInfo.activityId

    @property
    def current(self) -> GarrisonResource:
        if not self.resources or not self.resources[0].versionInfo.versionId.strip():
            raise ValueError(NO_VERSION)
        return self.resources[0]

    def for_version(self, version_id: str, activity_id: str) -> GarrisonResource | None:
        """一局打的时候用的资源表。不同活动的版本号可能相同，对局写了活动就两样都要对上。"""
        if not version_id:
            return None
        return next((
            resource for resource in self.resources
            if resource.versionInfo.versionId == version_id and activity_id in ("", resource.versionInfo.activityId)
        ), None)


class GarrisonEquipment(BaseModel):
    equipId: str = ""


class GarrisonChess(BaseModel):
    chessId: str = ""
    charId: str = ""
    chessInfo: GarrisonChessInfo | None = None
    equips: list[GarrisonEquipment] = Field(default_factory=list)


class GarrisonRecordBond(BaseModel):
    bondId: str = ""
    layer: int = 0
    activate: int = 0


class GarrisonRecordBoss(BaseModel):
    bossId: str = ""
    isHidden: bool = False
    isKilled: bool = False


class GarrisonRecord(BaseModel):
    """一局。"""

    id: str
    completeState: int = 0  # 只有 1 是完成，独立和联合都一样
    trophyBefore: int = 0
    trophyAfter: int = 0
    coinCost: int = 0
    killCnt: int = 0
    bandId: str = ""
    bondInfo: list[GarrisonRecordBond] = Field(default_factory=list)
    chessSquad: list[GarrisonChess] = Field(default_factory=list)
    passRound: int = 0
    acBossInfo: list[GarrisonRecordBoss] = Field(default_factory=list)
    gameStartTs: int = 0
    gameEndTs: int = 0
    modeType: str = ""
    modeDifficulty: str = ""
    mode: str = ""
    events: list[str] = Field(default_factory=list)
    versionId: str = ""
    activityId: str = ""


class GarrisonHistory(BaseModel):
    records: list[GarrisonRecord] = Field(default_factory=list)
    favourRecords: list[GarrisonRecord] = Field(default_factory=list)


class GarrisonCareerTitle(BaseModel):
    id: str = ""
    name: str = ""
    count: int | None = None


class GarrisonBandBadge(BaseModel):
    id: str = ""
    masterVictor: bool = False


class GarrisonCareer(BaseModel):
    """官方的生涯数字，每天刷新一次。"""

    mode: str = ""
    totalMultiBattleCnt: int | None = None
    totalMultiBattleWinCnt: int | None = None
    totalSingleBattleCnt: int | None = None
    totalSingleBattleWinCnt: int | None = None
    totalTrophyCnt: int | None = None
    totalBeLikeCnt: int | None = None
    top1BandUseId: str = ""
    top1BandUseCnt: int | None = None
    top2BandUseId: str = ""
    top2BandUseCnt: int | None = None
    top3BandUseId: str = ""
    top3BandUseCnt: int | None = None
    titleCntInfo: dict[str, int] = Field(default_factory=dict)
    titleTypeCnt: dict[str, int] = Field(default_factory=dict)
    bandBadges: list[GarrisonBandBadge] = Field(default_factory=list)
    normalTitles: list[GarrisonCareerTitle] = Field(default_factory=list)
    specialTitles: list[GarrisonCareerTitle] = Field(default_factory=list)


class GarrisonAvatar(BaseModel):
    url: str = ""


class GarrisonPlayer(BaseModel):
    name: str = ""
    level: int = 0
    avatar: GarrisonAvatar | None = None


class GarrisonData(BaseModel):
    history: GarrisonHistory
    career: GarrisonCareer = Field(default_factory=GarrisonCareer)
    gameUserInfo: GarrisonPlayer = Field(default_factory=GarrisonPlayer)


class BadgeThreshold(BaseModel, frozen=True):
    victorCount: int = Field(gt=0)
    masterVictorCount: int = Field(gt=0)


class GameTitle(BaseModel):
    rank: int
    txt: str = ""
    type: str = ""


class GameVersion(BaseModel):
    # 单个策略没有标识、单个称号没有等级时，仍可使用同版本的其他条目。
    bandDataListDict: dict[str, OnErrorOmit[BadgeThreshold]] = {}
    playerTitleDataDict: dict[str, OnErrorOmit[GameTitle]] = {}
    shopLevelDisplayDataDict: dict[int, object] = Field(default_factory=dict, exclude=True)
    max_level: int = 0


class GarrisonIndex(BaseModel):
    """日历更新活动表时留下的小索引，版本号在不同活动间可能重复。"""

    enemies: dict[str, str] = {}
    names: dict[str, str] = {}
    activities: dict[str, dict[str, GameVersion]] = {}

    def rules(self, version: GarrisonVersion) -> GameVersion:
        return self.activities.get(version.activityId, {}).get(version.versionId) or GameVersion()
