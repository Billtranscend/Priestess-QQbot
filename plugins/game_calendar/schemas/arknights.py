"""明日方舟游戏内公告的接口回答，和从公告里读出来的日程。"""

from __future__ import annotations

from datetime import date

from pydantic import BaseModel, Field, StrictInt

from .endfield import Failure, Moment


class NoticeList(BaseModel):
    # 逐条校验，避免一条坏数据拖累整次刷新
    entries: list[object] = Field(alias="list")


class Listing(BaseModel):
    code: StrictInt
    data: NoticeList


class Listed(BaseModel):
    """列表里的一条，没有正文。"""

    cid: str = Field(pattern=r"^\d+$")
    updatedAt: int


class Bulletin(Listed):
    title: str
    displayTime: date
    header: str = ""
    content: str = ""
    jumpLink: str = ""
    bannerImageUrl: str = ""


class Opened(BaseModel):
    code: StrictInt
    data: Bulletin


class Notice(BaseModel):
    """存在本地的一篇。lines 空的是只有一张图的公告。"""

    cid: str
    updated: int
    day: date  # 在列表里从哪天起显示
    title: str = Field(min_length=1)
    lines: list[str] = Field(default_factory=list)
    banner: str = ""
    pool: str = ""  # 图公告点开去的那个卡池的 id


class Event(BaseModel):
    name: str = Field(min_length=1)
    kind: str = ""
    pool: bool = False
    start: Moment
    end: Moment | None = None
    shop_end: Moment | None = None  # 关卡关了以后商店还能兑换到什么时候
    up: list[str] = Field(default_factory=list)
    note: str = ""  # 没有固定 UP 的卡池：里面有什么
    banner: str = ""
    instant: bool = False  # 只是一个时刻：后半段的关卡开放
    web: bool = False  # 网页、森空岛上的活动：时间只写在图里


class Ahead(BaseModel):
    """制作组通讯里写着、还没有日子的一个活动。"""

    letter: int  # 第几期
    since: date  # 那一期哪天发的
    name: str = Field(min_length=1)
    kind: str = ""
    when: str  # 1 月上旬
    until: date  # 这一旬的最后一天
    banner: str = ""
    note: str = ""


class Snapshot(BaseModel):
    notices: dict[str, Notice] = Field(default_factory=dict)
    events: list[Event] = Field(default_factory=list)
    banners: dict[str, str] = Field(default_factory=dict)  # 卡池 id -> 官方横幅
    reported: set[str] = Field(default_factory=set)  # 已经私聊过的缺漏，沿用公告的存盘和重试
    failure: Failure | None = None  # 从什么时候起一直没刷新成功
    ahead: list[Ahead] = Field(default_factory=list)  # 制作组通讯写着接下来开的
