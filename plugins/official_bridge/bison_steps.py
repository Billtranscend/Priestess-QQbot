"""识别 Bison 的纯文字订阅对话，给出提示和按钮。"""

from __future__ import annotations

import re
from dataclasses import dataclass

PLATFORM = "**添加订阅**（1/4）要订阅哪个平台？点下面的按钮选。"
MORE_PLATFORMS = "其余平台请 @我 发送它的名称。"
UID = (
    "**添加订阅**（2/4）订阅哪个 UP 主？点「填写 UID」，在输入框里接着输入 UID 再发送；"
    "也可以 @我 发主页链接。UID 是 UP 主主页地址 space.bilibili.com/ 后面的那串数字。"
)
ACCOUNT = "**添加订阅**（2/4）请 @我 发送要订阅的账号 id 或主页链接。"
CATEGORIES = "**添加订阅**（3/4）要推送哪些内容？点一个按钮；想要其中几种，就 @我 发这几个名字，空格隔开。"
TAGS = (
    "**添加订阅**（4/4）要不要按话题筛选？一般点「全部都推」。"
    "这里填的是动态里 #话题# 的名字，不是上一步的类别；不确定就回复：全部标签"
)
EMPTY = "本群还没有订阅。"
DELETE = "点要删除的那一条的序号。"
DELETE_BY_HAND = "请 @我 发送要删除的那一条的序号。"
SWITCH_OFF = (
    "本群还没打开「机器人主动在群聊内发言」，订阅了也收不到推送，所以我先不添加。"
    "请群主在群成员列表里点开我，进入「设置」打开它，"
)
SWITCH_OFF_CARD = SWITCH_OFF + "然后点下面的按钮继续。"
SWITCH_OFF_TEXT = SWITCH_OFF + "然后再发 /添加订阅。"
SWITCHED_ON = ("已经打开了，继续添加", "/添加订阅")
WARNING = (
    "注意：本群还没打开「机器人主动在群聊内发言」，订阅的推送发不出来。"
    "请群主在群成员列表里点开我，进入「设置」打开它。"
)

PLATFORM_LABELS = {"bilibili": "B站动态", "bilibili-live": "B站直播", "bilibili-bangumi": "B站番剧"}
UID_PLATFORMS = ("bilibili", "bilibili-live")
ALL_PLATFORMS = ("全部平台", "全部")
FILL_UID = ("填写 UID", "UID:", False)
WRITTEN_UID = re.compile(r"(?:UID[:：]\s*|(?:https?://)?space\.bilibili\.com/)(\d+)(?:[/?]\S*)?\s*$", re.IGNORECASE)
ALL_CATEGORIES = "全部"
ALL_TAGS = ("全部都推", "全部标签")
CANCEL = ("取消", "取消")
AFTER_ADD = (("查看本群订阅", "/查询订阅"), ("再加一个", "/添加订阅"))
AFTER_QUERY = (("添加订阅", "/添加订阅"), ("删除订阅", "/删除订阅"))

LIST_HEADER = "订阅的帐号为："
PLATFORM_PROMPT = "请输入想要订阅的平台"
DIRECTORY_HEADER = "全部平台"
ACCOUNT_PROMPT = "请输入订阅用户的id"
CATEGORY_PROMPT = "请输入要订阅的类别"
TAG_PROMPT = "请输入要订阅/屏蔽的标签"
STEP_PREFIXES = (PLATFORM_PROMPT, DIRECTORY_HEADER, LIST_HEADER, "添加 ", CATEGORY_PROMPT, TAG_PROMPT)
DELETE_PROMPT = "请输入要删除的订阅的序号"
# quick_buttons 导入时会注册 NoneBot 钩子，桥接也会单独加载。预留最后一排给取消。
PER_ROW = 3
MAX_CHOICES = (5 - 1) * PER_ROW
Button = tuple[str, str] | tuple[str, str, bool]


@dataclass
class Step:
    """选项按原文顺序排列，取消单独占一排。"""

    text: str
    choices: list[Button]
    cancel: bool = True
    check_delivery: bool = False
    plain: bool = False  # 上游原文里的账号名和标签不能当成 Markdown

    def text_for(self, allowed: bool | None) -> str:
        """只有确认收不到主动推送时才提醒。"""
        if self.check_delivery and allowed is False:
            return f"{self.text.rstrip()}\n\n{WARNING}"
        return self.text


def _platforms(text: str, common: bool) -> Step | None:
    limit = MAX_CHOICES - int(common)
    choices: list[Button] = []
    extra: list[str] = []
    for line in text.splitlines()[1:]:
        match = re.fullmatch(r"(\S+):\s+(.+)", line)
        if match:
            if len(choices) >= limit:
                extra.append(line)
                continue
            name, description = match.groups()
            choices.append((PLATFORM_LABELS.get(name, description), name))
    if not choices and not common:
        return None
    title = PLATFORM
    if extra:
        title += MORE_PLATFORMS + "\n" + "\n".join(extra)
    return Step(title, choices + ([ALL_PLATFORMS] if common else []))


def _subscriptions(text: str) -> Step | None:
    listing, prompt, _ = text.rpartition(DELETE_PROMPT)
    if not prompt:
        title = text if text[len(LIST_HEADER):].strip() else EMPTY
        return Step(title, list(AFTER_QUERY), cancel=False, check_delivery=True, plain=True)
    # 类别、标签和失效提示也各占一行，只有订阅首行从第一列的序号开始。
    numbers = re.findall(r"^(\d+) ", listing, re.MULTILINE)
    if not numbers:
        return None
    if len(numbers) > MAX_CHOICES:
        return Step(listing + DELETE_BY_HAND, [], plain=True)
    return Step(listing + DELETE, [(n, n) for n in numbers], plain=True)


def bare_uid(payload: dict) -> dict:
    """成员发来的「UID: 123」和主页链接只留数字再转发：Bison 的 B 站动态几种写法都认，但 UID: 后面不能有空格（平台把按钮的字填进
    输入框时会补一个）；B 站直播只认数字，别的写法连一句回答都没有。"""
    segments = payload.get("message")
    texts = [seg for seg in segments if seg.get("type") == "text"] if isinstance(segments, list) else []
    if len(texts) != 1 or not WRITTEN_UID.fullmatch(str(texts[0]["data"].get("text", "")).strip()):
        return payload
    number = {**texts[0], "data": {**texts[0]["data"], "text": WRITTEN_UID.sub(r"\1", texts[0]["data"]["text"])}}
    return {**payload, "message": [number if seg is texts[0] else seg for seg in segments],
            "raw_message": WRITTEN_UID.sub(r"\1", str(payload.get("raw_message", "")))}


def step_for(text: str, previous: str = "") -> Step | None:
    """根据 Bison 回复和同一会话最近的选择识别步骤，无法识别时保留原消息。"""
    if text.startswith(PLATFORM_PROMPT):
        return _platforms(text, common=True)
    if text.startswith(DIRECTORY_HEADER):
        return _platforms(text, common=False)
    if text.startswith(LIST_HEADER):
        return _subscriptions(text)
    if re.fullmatch(r"添加 .+ 成功", text):
        return Step(text, list(AFTER_ADD), cancel=False, check_delivery=True, plain=True)
    if ACCOUNT_PROMPT in text:
        return Step(UID, [FILL_UID]) if previous.strip() in UID_PLATFORMS else Step(ACCOUNT, [])
    if text.startswith(CATEGORY_PROMPT):
        names = text.partition("支持的类别有：")[2].split()
        if not names or len(names) + 1 > MAX_CHOICES:
            return None
        return Step(CATEGORIES, [(ALL_CATEGORIES, " ".join(names)), *((name, name) for name in names)])
    if text.startswith(TAG_PROMPT):
        return Step(TAGS, [ALL_TAGS])
    return None
