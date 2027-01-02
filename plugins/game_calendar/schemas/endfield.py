"""终末地活动日历的官方公告和本地快照。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Annotated, Literal

from pydantic import AfterValidator, AwareDatetime, BaseModel, Field, StrictInt

CN = timezone(timedelta(hours=8))


def _beijing(value: datetime) -> datetime:
    return value.astimezone(CN)


Moment = Annotated[AwareDatetime, AfterValidator(_beijing)]


class NoticeList(BaseModel):
    # 逐条校验，避免一条坏数据拖累整次刷新。
    entries: list[object] = Field(alias="list")


class Aggregate(BaseModel):
    code: StrictInt
    data: NoticeList


class NoticeBody(BaseModel):
    html: str = ""


class Notice(BaseModel):
    cid: str = Field(pattern=r"^\d+$")
    tab: str
    header: str
    startAt: int
    displayType: Literal["rich_text", "picture"]
    data: NoticeBody


class Article(BaseModel):
    cid: str = Field(pattern=r"^\d+$")
    tab: str = ""  # 这里没人读，但旧版本读存盘时每篇都必须有：少了它，回退后存着的公告就全丢了
    title: str = Field(min_length=1)
    displayTime: int
    lines: list[str] = Field(min_length=1)


class Version(BaseModel):
    title: str
    closedAt: Moment  # 本版开服前停服的时间
    startsAt: Moment
    endsAt: Moment | None = None


class Event(BaseModel):
    category: Literal["limited", "operator", "arsenal", "permanent", "update"]
    title: str = Field(min_length=1)
    start: Moment
    end: Moment | None = None
    until_maintenance: bool = False  # 结束写的是"维护前"/"版本期间"：日期是按版本结束推算的
    up: list[str] = Field(default_factory=list)
    kind: str = ""  # 标题里写着的类型：「漫野探奇」签到活动

    @property
    def pool(self) -> bool:
        return self.category in ("operator", "arsenal")


class Coming(BaseModel):
    """下个版本的一个卡池、活动或一套干员服装，照官方导览页写的。"""

    id: str
    category: Literal["limited", "operator", "arsenal", "outfit"]
    title: str = Field(min_length=1)
    kind: str = ""
    start: Moment | None = None
    at_update: bool = False  # 那一版一更新就开
    end: Moment | None = None
    through: bool = False  # 开到那一版结束，哪天还不知道；不是、又没有 end 的是常驻
    up: list[str] = Field(default_factory=list)
    art: str = ""

    @property
    def pool(self) -> bool:
        return self.category in ("operator", "arsenal")


class Guide(BaseModel):
    version: tuple[int, int]
    title: str = ""
    opens: Moment
    rows: list[Coming]


class Failure(BaseModel):
    since: Moment
    notified: bool = False


class Snapshot(BaseModel):
    notices: dict[str, Article] = Field(default_factory=dict)
    official: list[Event] = Field(default_factory=list)
    version: Version | None = None
    failure: Failure | None = None  # 从什么时候起一直没刷新成功
    release: str | None = None  # 上一次用的版本说明 cid
    release_events: int = 0  # 它解析出的条数
    checked: str | None = None  # 看过读得全不全的最后一篇版本说明 cid
    guide: Guide | None = None  # 下个版本开什么；那一版的解包到了就删
    guide_page: str = ""  # 上一次读的导览页脚本：没换就不用再下载
