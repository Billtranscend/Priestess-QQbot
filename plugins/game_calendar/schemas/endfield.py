"""终末地活动日历的公告、社区接口和本地快照。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Annotated, Literal

from pydantic import AfterValidator, AwareDatetime, BaseModel, Field, model_validator

CN = timezone(timedelta(hours=8))


def _beijing(value: datetime) -> datetime:
    return value.astimezone(CN)


Moment = Annotated[AwareDatetime, AfterValidator(_beijing)]


class Bulletin(BaseModel):
    cid: str = Field(pattern=r"^\d+$")
    tab: str
    title: str = Field(min_length=1)
    displayTime: int


class Detail(Bulletin):
    data: str = Field(min_length=1)


class Article(Bulletin):
    lines: list[str] = Field(min_length=1)
    fetched: Moment | None = None


class Version(BaseModel):
    versionKey: str
    title: str
    startsAt: Moment
    endsAt: Moment | None
    closedAt: Moment | None = None  # 官网写的本版开服前的停服时间


class Event(BaseModel):
    category: Literal["limited", "operator", "arsenal", "permanent", "update"]
    title: str = Field(min_length=1)
    start: Moment
    end: Moment | None = None
    permanent: bool = False
    until_maintenance: bool = False  # 结束写的是"维护前"/"版本期间"：日期是按版本结束推算的
    estimated_start: bool = False  # 开始写的是"版本更新后"，而开服时间不是官网写明的
    poolId: str | None = None
    poolKind: str | None = None
    up: list[str] = Field(default_factory=list)
    startUnknown: bool = False  # ef-cal 的开始时间只是占位（"待官方公布"）
    eventType: str | None = None
    versionKey: str | None = None

    @model_validator(mode="after")
    def _update(self) -> Event:
        """ef-cal 有的单次内容更新归在 permanent 里，靠 eventType 认出来。"""
        if self.eventType == "content-update":
            self.category = "update"
        return self

    @property
    def pool(self) -> bool:
        return self.category in ("operator", "arsenal")


class Community(BaseModel):
    activeVersionKey: str | None = None
    versions: list[Version]
    events: list[Event]


class Response(BaseModel):
    success: Literal[True]
    data: Community


class Failure(BaseModel):
    since: Moment
    notified: bool = False


class Snapshot(BaseModel):
    community: Community | None = None
    articles: dict[str, Article] = Field(default_factory=dict)
    official: list[Event] = Field(default_factory=list)
    version: Version | None = None
    failures: dict[str, Failure] = Field(default_factory=dict)
    reported: dict[str, Moment] = Field(default_factory=dict)  # 已私聊的差异 -> 记到哪个时间为止
    release: str | None = None  # 上一次用的版本说明 cid
    release_events: int = 0  # 它解析出的条数
