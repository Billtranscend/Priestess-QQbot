"""可重复执行的本项目森空岛快捷指令，管理操作受保护。"""

from __future__ import annotations

import os
import re
import shelve
import sys
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from time import time_ns
from typing import Any

from nonebot import get_driver, logger, on_command, on_message, require
from nonebot.adapters import Bot as AnyBot
from nonebot.adapters import Event
from nonebot.adapters.onebot.v11 import Bot as OneBotV11Bot
from nonebot.exception import IgnoredException, MockApiException
from nonebot.matcher import Matcher, current_event
from nonebot.message import run_preprocessor
from nonebot.permission import SUPERUSER
from nonebot.typing import T_State
from nonebot.plugin import PluginMetadata

require("nonebot_plugin_orm")
require("nonebot_plugin_user")
require("nonebot_plugin_skland")

from nonebot_plugin_alconna import add_global_extension, command_manager
from nonebot_plugin_alconna.builtins.extensions.shortcut import (
    SuperUserShortcutExtension,
)
from nonebot_plugin_alconna.consts import ALCONNA_RESULT
from nonebot_plugin_orm import async_scoped_session, get_session
from nonebot_plugin_user import UserSession
from nonebot_plugin_skland.commands.arksign import arksign_status_handler
from nonebot_plugin_skland.commands.endfield.sign import ef_sign_status_handler
from nonebot_plugin_skland.config import CACHE_DIR
from nonebot_plugin_skland.db_handler import get_accounts, get_default_character, get_user_characters
from nonebot_plugin_skland.matcher import skland, skland_command
from nonebot_plugin_skland.services.sign import SignCacheFormatError, read_sign_cache

from plugins.shared import private_answer
from plugins.skland_roles import owner_id_of
from plugins.strict_command import MENTION_NOT_SEEN

__plugin_meta__ = PluginMetadata(
    name="Skland project shortcuts",
    description="注册并保存本项目的森空岛中文快捷指令，重复执行也不会重复注册。",
    usage="快捷指令自动注册；另有 /签到详情（两个游戏的签到状态）和超级用户的 /全体签到、/全体签到详情。",
    type="application",
)


@dataclass(frozen=True)
class ShortcutSpec:
    pattern: str
    command: str
    fuzzy: bool = False
    prefix: bool = True


ROLE = r"\s+(?:-r|--role)\s*(\d+)"


def _query(pattern: str, command: str) -> tuple[ShortcutSpec, ShortcutSpec]:
    """一条查询及其 `-r 序号` 写法（成员的另一个角色，见 /skl角色）；后面不能再跟别的。"""
    return ShortcutSpec(pattern, command), ShortcutSpec(pattern + ROLE, f"{command} -r {{1}}")


CUSTOM_SHORTCUTS = (
    ShortcutSpec(r"(森空岛|skl|skd)绑定", "skland qrcode"),
    ShortcutSpec(r"(森空岛|skl|skd)扫码", "skland qrcode"),
    ShortcutSpec(r"(森空岛|skl|skd)添加账号", "skland qrcode --add"),
    ShortcutSpec(r"(森空岛|skl|skd)解绑", "skland unbind"),
    ShortcutSpec(r"(森空岛|skl|skd)全体角色更新", "skland char update --all"),
    ShortcutSpec(r"(森空岛|skl|skd)角色更新", "skland char update"),
    ShortcutSpec(r"(森空岛|skl|skd)角色", "skland char"),
    ShortcutSpec(r"(森空岛|skl|skd)切换(终末地|zmd|ef)角色", "skland char set ef", fuzzy=True),
    ShortcutSpec(r"(森空岛|skl|skd)切换(明日方舟|方舟|mrfz)角色", "skland char set ark", fuzzy=True),
    *_query(r"(终末地|zmd|ef)签到详情", "skland efsign status"),
    ShortcutSpec(r"(终末地|zmd|ef)签到", "skland efsign sign --all"),
    *_query(r"(终末地|zmd|ef)抽卡记录更新", "skland efgacha -u"),
    *_query(r"(终末地|zmd|ef)抽卡记录", "skland efgacha"),
    # 某一类卡池（plugins.skland_ef_theme.gacha.KINDS）：抽卡记录下面的按钮发的就是这个
    ShortcutSpec(r"(终末地|zmd|ef)抽卡记录\s*(限定池|武器池|其他卡池)", "skland efgacha -k {1}"),
    ShortcutSpec(r"(终末地|zmd|ef)抽卡记录\s*(限定池|武器池|其他卡池)" + ROLE, "skland efgacha -k {1} -r {2}"),
    # 翻页只在指定的卡池类型内生效，角色序号跟在页码后面。
    ShortcutSpec(r"(终末地|zmd|ef)抽卡记录\s*(限定池|武器池|其他卡池)\s*第\s*(\d+)\s*页", "skland efgacha -k {1} -p {2}"),
    ShortcutSpec(r"(终末地|zmd|ef)抽卡记录\s*(限定池|武器池|其他卡池)\s*第\s*(\d+)\s*页" + ROLE,
                 "skland efgacha -k {1} -p {2} -r {3}"),
    *_query(r"(明日方舟|方舟|mrfz)签到详情", "skland arksign status"),
    ShortcutSpec(r"(明日方舟|方舟|mrfz)签到", "skland arksign sign --all"),
    *_query(r"(明日方舟|方舟|mrfz)抽卡记录", "skland gacha"),
    # 某一类卡池（plugins.skland_ark_gacha.page.KINDS）：抽卡记录下面的按钮发的就是这个
    ShortcutSpec(r"(明日方舟|方舟|mrfz)抽卡记录\s*(限定池|常驻池|中坚池)", "skland gacha -k {1}"),
    ShortcutSpec(r"(明日方舟|方舟|mrfz)抽卡记录\s*(限定池|常驻池|中坚池)" + ROLE, "skland gacha -k {1} -r {2}"),
    # 翻页只在指定的卡池类型内生效，角色序号跟在页码后面。
    ShortcutSpec(r"(明日方舟|方舟|mrfz)抽卡记录\s*(限定池|常驻池|中坚池)\s*第\s*(\d+)\s*页", "skland gacha -k {1} -p {2}"),
    ShortcutSpec(r"(明日方舟|方舟|mrfz)抽卡记录\s*(限定池|常驻池|中坚池)\s*第\s*(\d+)\s*页" + ROLE,
                 "skland gacha -k {1} -p {2} -r {3}"),
)

if any(not spec.prefix for spec in CUSTOM_SHORTCUTS):
    raise RuntimeError("All reviewed Skland shortcuts must require a command prefix")

CONFLICTING_BUILTINS = (
    "卫戍战绩",  # /卫 和 /卫戍战绩 由 plugins.arknights_garrison 回答（上游的数据，本项目的图和中文选项）
    "卫",
    "森空岛绑定",
    "森空岛解绑",
    "明日方舟签到",
    "方舟抽卡记录",
    "导入抽卡记录",  # 本项目用 /导入小黑盒，一次补两款游戏
    "终末地签到",
    "终末地签到详情",
    "终末地全体签到",
    "终末地全体签到详情",
    "终末地抽卡记录",
    r"(ef|zmd)",
    "战争回响",  # 上游把它映射到自己的战绩卡；这里 /战争回响 是 endfield_guide 的轮换页面
    "森空岛角色",
    "全体签到",  # /全体签到 和 /全体签到详情 覆盖两个游戏，见下面的 sign_all
    "全体签到详情",
    "签到详情",  # 上游只查明日方舟；/签到详情 改为两款游戏都显示，见下面的 sign_status
)

# 这些写法不做快捷指令（每组上面写了由谁处理）；快捷指令缓存里要是还留着，按名称移除。
# /zmd开盒（含 all、卡片、查询）由 plugins.endfield_roster 提供。
RETIRED_SHORTCUTS = (
    r"(终末地|zmd|ef)卡片",
    r"(终末地|zmd|ef)卡片" + ROLE,
    r"(终末地|zmd|ef)查询",
    r"(终末地|zmd|ef)查询" + ROLE,
    r"(终末地|zmd|ef)开盒 all",
    r"(终末地|zmd|ef)开盒",
    # /mrfz开盒（含卡片、查询和干员分页）由 plugins.arknights_roster 提供。
    "方舟干员",
    r"(明日方舟|方舟|mrfz)卡片",
    r"(明日方舟|方舟|mrfz)卡片" + ROLE,
    r"(明日方舟|方舟|mrfz)查询",
    r"(明日方舟|方舟|mrfz)查询" + ROLE,
    r"(明日方舟|方舟|mrfz)开盒",
    r"(明日方舟|方舟|mrfz)开盒" + ROLE,
    # 各游戏分开的全体签到指令：由一个 /全体签到（/全体签到详情）覆盖两个游戏。
    r"(终末地|zmd|ef)全体签到详情",
    r"(终末地|zmd|ef)全体签到",
    r"(明日方舟|方舟|mrfz)全体签到详情",
    r"(明日方舟|方舟|mrfz)全体签到",
    # 用凭据绑定已关闭，而且不回应（plugins.skland_bind_sign）：这个写法不做快捷指令。
    r"(森空岛|skl|skd)token绑定",
    # 明日方舟按小黑盒 ID 导入（plugins.heybox_import），不转给上游按导出链接导入。
    r"(明日方舟|方舟|mrfz)导入小黑盒",
    # 明日方舟抽卡记录按卡池类型看（plugins.skland_ark_gacha），不再按年份翻页。
    r"(明日方舟|方舟|mrfz)抽卡记录\s*第\s*(\d+)\s*页",
    r"(明日方舟|方舟|mrfz)抽卡记录\s*第\s*(\d+)\s*页" + ROLE,
)

# 上游改过写法的快捷指令：新写法沿用原来的名称，旧写法的匹配规则就没了名称，按名称删不掉，
# 却一直留在快捷指令缓存里，照样接走消息（每次启动都会从缓存回来）。先给它一个临时名称，再按这个名称删除。
STALE_UPSTREAM_RULES = (
    "签到详情",  # 旧写法只查明日方舟，抢在下面的 sign_status 前面回答
    "资源更新",  # 旧写法连图片一起更新；上游现在的 /资源更新 只更新数据
)

_SHORTCUT_EXTENSION_ID = "builtins.extensions.shortcut:SuperUserShortcutExtension"
driver = get_driver()


RESCAN = "森空岛登录已失效，请发送 /skl绑定 重新扫码"
OTHER_RESCAN = "对方的森空岛登录已失效，需要对方发送 /skl绑定 重新扫码"  # 查别人时：发指令的人扫码没有用


def rescan_text(e: Exception, *, own: bool = True) -> str | None:
    """森空岛说登录不能用了时该回的话（`own` 为假：过期的是被查的人的登录）；别的错误是 None。

    给自己去请求森空岛的指令用：上游指令的同类提示由 HINT_REWRITES 改写。
    """
    from nonebot_plugin_skland.exception import SklandException

    from plugins.skland_health import _says_expired  # 在本插件之后加载

    if not (isinstance(e, SklandException) and _says_expired(str(e))):
        return None
    return RESCAN if own else OTHER_RESCAN


# 上游的提示里写的是原始选项参数，用快捷指令的人从来不打这些；改成说快捷指令。
HINT_REWRITES = {
    "请执行 sk char set ark <序号>": "请发送 /skl切换方舟角色 序号",
    "请执行 sk char set ef <序号>": "请发送 /skl切换终末地角色 序号",
    "请以最新 sk char 卡片为准": "请以 /skl角色 的最新卡片为准",
    "请先执行 sk char update": "请先发送 /skl角色更新",
    "请通过 sk unbind 移除异常项": "请发送 /skl解绑 移除异常的账号",
    "请使用 sk bind -u 更新": "请发送 /skl绑定 重新扫码更新",
    # 这里每个有角色的成员都有默认角色（skland_health.ensure_defaults），所以这句的意思是“未绑定”
    "目标用户尚未设置明日方舟默认角色": "对方还没有绑定明日方舟角色",
    "目标用户尚未设置终末地默认角色": "对方还没有绑定终末地角色",
    "二维码绑定将由本次命令发起者在角色列表中确认,有效时间约两分钟": "二维码只能由发指令的本人扫码，有效时间约两分钟",
    # 成员不知道 token 是什么（官方也没有给成员获取它的地方）：提示里不提它，只说重新扫码
    "当前角色所属账号未保存 token,请使用 token 或扫码更新该账号": RESCAN,
    "cred失效且账号未保存token": RESCAN,
    # 上游给资源更新的回复加了 emoji（写成转义序列：本仓库里不放 emoji）
    "\u2705 ": "",
    "\U0001f4e6 ": "",
    "\u274c ": "",
}


# Alconna 自己的回复（参数提示和类型错误）是写给程序员看的：
# 有成员先收到 ">> index: 请输入角色卡片中的序号"，接着又收到 "参数 '算了' 不正确, 其应该符合 'int'"。
def _shown(raw: str) -> str:
    """成员输入的内容，按 Alconna 引用的样子（repr：'…' 或 "…"），截短。"""
    quoted = len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in "'\""
    if not quoted and re.fullmatch(r"[A-Z]\w*\(.*\)", raw, re.S):  # 消息元素（At(target=…)、Image(…)）：回复里不出现 id
        return "图片或@"
    text = raw[1:-1] if quoted else raw
    return text if len(text) <= 20 else text[:20] + "…"


AGAIN = "这次没有执行。请重新发送完整的指令"


def _unmatched(m: re.Match) -> str:
    """认不出的参数：打出来的 @名字 说 @ 没认出（和自己写的指令同一句），其余照引。"""
    shown = _shown(m.group(1))
    return MENTION_NOT_SEEN if shown.startswith(("@", "＠")) else f"「{shown}」无法识别，{AGAIN}"


PATTERN_REWRITES = (
    (re.compile(r"^>> [\w.-]+: (.+?)\s*$", re.S), r"\1，直接回复即可（1 分钟内有效）"),
    # 应该填数字的地方填了别的，不管用哪种引号
    (re.compile(r"参数 (.+?) 不正确, 其应该符合 '?int'?"), lambda m: f"「{_shown(m.group(1))}」不是数字，{AGAIN}，序号写数字"),
    (re.compile(r"参数 (.+?) 不正确, 其应该符合 [^\n]+"), lambda m: f"「{_shown(m.group(1))}」不符合要求，{AGAIN}"),
    (re.compile(r"参数 (.+?) 匹配失败"), _unmatched),
    (re.compile(r"参数 \S+ 丢失|你应当传入更多的参数来完成解析!|子命令 \"[^\"]*\" 缺少必要参数"), f"指令缺少内容，{AGAIN}"),
    (re.compile(r"补全会话超时, 已自动退出"), "等待超时，已取消"),
    (re.compile(r"补全会话已退出"), "已取消"),
    # 上游接口报错里的 token（“接口请求失败,刷新token失败：…”、“绑定失败,错误信息:获取token失败：…”）
    (re.compile(r"(?:刷新token|使用token获得认证代码|获取role token)失败：[^\n]*"), RESCAN),
    (re.compile(r"获取token失败：[^\n]*"), "扫码登录没有成功，请重新发送 /skl绑定"),
)


# 上游放在角色列表下面、教人输入角色序号的两行，一律去掉：有别的角色可切换时，列表后面跟着
# 切换按钮（plugins/skland_buttons），而 角色序号 的写法在帮助图片里有。
ROLE_LIST_LINES = (
    "临时选角: 查询、签到、状态及抽卡导入命令可追加 -r <序号>",
    "切换默认角色: sk char set ark <序号> / sk char set ef <序号>",
)


def _rewrite(text: str) -> str:
    for line in ROLE_LIST_LINES:
        text = text.replace("\n" + line, "").replace(line, "")
    for hint, replacement in HINT_REWRITES.items():
        text = text.replace(hint, replacement)
    for pattern, replacement in PATTERN_REWRITES:
        text = pattern.sub(replacement, text)
    return text


NOT_BOUND = ("你还没有绑定森空岛账号", "未绑定森空岛账号，请先发送 /skl绑定")  # 上游各指令和理智指令的说法
BIND_FIRST = "你还没有绑定森空岛账号，请先发送 /skl绑定 扫码绑定"  # 按钮发不出时代替上游那句：说出下一步发什么
# 回复里叫成员接着发的、不用再写任何内容的指令：消息下面给它们各一个按钮
NEXT_STEPS = ("/skl绑定", "/skl添加账号", "/skl角色更新", "/zmd抽卡记录更新", "/mrfz抽卡记录更新")
_NEXT_STEP = re.compile("(" + "|".join(re.escape(c) for c in sorted(NEXT_STEPS, key=len, reverse=True)) + r")(?![\w-])")


_SENTENCE = re.compile(r"[^。；;！!？?\n]+")
NOT_NOW = ("不要", "别", "如果", "私聊")  # 指令前面有这些词：不是叫他现在在这里发（“收到通知前请先不要发”）


def next_steps(text: str) -> list[str]:
    """文字里叫成员现在发的 NEXT_STEPS 指令，按出现的顺序，不重复：同一句里指令前面要有“发”，
    而且不能有 NOT_NOW 里的词。"""
    found = []
    for sentence in _SENTENCE.findall(text):
        for m in _NEXT_STEP.finditer(sentence):
            before = sentence[: m.start()]
            if "发" in before and not any(word in before for word in NOT_NOW):
                found.append(m.group(1))
    return list(dict.fromkeys(found))


# 上游在成员没有某个游戏的默认角色时，一律叫他切换默认角色。可大多数时候他根本没有这个游戏的角色
# （只在另一个森空岛账号上有，或者刚建还没更新），切换无从谈起：按他实际有没有角色来说。
NO_DEFAULT = re.compile(r"当前尚未设置(明日方舟|终末地)默认角色,请执行 sk char set (?:ark|ef) <序号>")


async def no_default_words(game: str, user_id: str | None) -> str:
    app_code = "arknights" if game == "明日方舟" else "endfield"
    roles = 0
    try:
        async with get_session() as session:
            owner_id = await owner_id_of(session, user_id)
            if owner_id is not None:
                roles = len(await get_user_characters(owner_id, app_code, session))
    except Exception as e:
        logger.info(f"Skland shortcuts: roles not counted for the no-default hint ({type(e).__name__})")
    if roles:
        return f"还没有设置{game}默认角色，请发送 /skl切换{'方舟' if app_code == 'arknights' else '终末地'}角色 序号"
    return (f"你绑定的森空岛账号里没有{game}角色。刚在游戏里建了角色的话，请发送 /skl角色更新；"
            f"{game}在另一个森空岛账号上的话，请发送 /skl添加账号 绑定那个账号")


@OneBotV11Bot.on_calling_api
async def _rewrite_upstream_hints(bot, api: str, data: dict[str, Any]) -> None:
    # 各钩子是同时运行的：回复发到哪里（群里的绑定二维码私聊发给本人）要在任何 await 之前定下，
    # 下面的按钮消息也就跟着发到同一个地方
    if (answer := private_answer.get()) is not None:
        answer.route(api, data)
    if api not in ("send_msg", "send_group_msg", "send_private_msg"):
        return
    message = data.get("message")
    if isinstance(message, str):
        data["message"] = BIND_FIRST if message.strip() == NOT_BOUND[0] else _rewrite(message)
        return
    segments = [message] if hasattr(message, "type") and hasattr(message, "data") else message or ()  # 单独一个 MessageSegment 不能迭代
    emptied = []
    for segment in segments:
        text = getattr(segment, "data", {}).get("text") if getattr(segment, "type", "") == "text" else None
        if text and (missing := NO_DEFAULT.search(text)):
            words = await no_default_words(missing.group(1), getattr(current_event.get(None), "user_id", None))
            text = segment.data["text"] = NO_DEFAULT.sub(lambda _: words, text)
        if text:
            segment.data["text"] = _rewrite(text)
            if text.strip() and not segment.data["text"].strip():
                emptied.append(segment)  # 除了被去掉的那几行什么都没有：图片单独发
    for segment in emptied:
        if isinstance(message, list):
            message.remove(segment)
    # 叫成员接着发某条指令的纯文字回复（没绑定、要更新角色、要拉取抽卡记录……）：同一句话下面带
    # 这些指令的按钮；按钮发不出就照原样发，只有没绑定的那句换成写出指令的 BIND_FIRST。
    words = "".join(s.data.get("text", "") for s in segments if s.type == "text")
    asker = getattr(current_event.get(None), "user_id", None)
    only_words = all(s.type == "text" or (s.type == "at" and str(s.data.get("qq")) == str(asker)) for s in segments)  # 只 @ 了提问的人
    steps = (["/skl绑定"] if words.strip() in NOT_BOUND else next_steps(words)) if only_words else []
    if steps:
        asker = asker if data.get("group_id") else None  # 群里由桥接 @ 他（真正的 @）
        text = "你还没有绑定森空岛账号\n点击下面的按钮进行扫码绑定" if words.strip() in NOT_BOUND else plain(words.strip())
        try:
            result = await bot.call_api("send_card", group_id=data.get("group_id"), user_id=data.get("user_id"), mention=asker, text=text, rows=[[[c, c] for c in steps]], keep=True)
        except Exception as e:
            logger.info(f"Skland shortcuts: next-step buttons not sent ({type(e).__name__}); the plain reply is used")
        else:
            raise MockApiException(result)
    if only_words and words.strip() == NOT_BOUND[0]:
        for segment in segments:
            if segment.type == "text" and segment.data.get("text", "").strip() == NOT_BOUND[0]:
                segment.data["text"] = segment.data["text"].replace(NOT_BOUND[0], BIND_FIRST)


# 不带序号的 /skl切换终末地角色 会打开 Alconna 的参数提示，然后把成员的下一条消息当成序号。
# 没有给出纯数字时，这里直接回答用法，不等待任何输入。
SWITCH = re.compile(r"^\s*/\s*(?:(?:森空岛|skl|skd)\s*)?切换\s*(终末地|zmd|ef|明日方舟|方舟|mrfz)\s*角色(.*)$", re.I | re.S)  # 不带 skl 的上游写法也算


def _switch_without_number(event: Event) -> bool:
    if event.get_type() != "message":
        return False
    match = SWITCH.match(event.get_plaintext())
    return bool(match) and not re.fullmatch(r"\s*\d+\s*", match.group(2))


switch_usage = on_message(rule=_switch_without_number, priority=0, block=True)


@switch_usage.handle()
async def _(bot: AnyBot, event: Event) -> None:
    match = SWITCH.match(event.get_plaintext())
    game = "方舟" if match and match.group(1).lower() in ("明日方舟", "方舟", "mrfz") else "终末地"
    # 成员在该游戏有别的角色可切换时，列出这些角色（按钮，按钮发不出时每个角色一行文字，
    # plugins/skland_buttons，加载了才有），而不是回答用法。
    app_code = "arknights" if game == "方舟" else "endfield"
    buttons = sys.modules.get("plugins.skland_buttons")
    if not match.group(2).strip():
        owner = await _owner_of(event.get_user_id())  # 按钮和说明都用这一次查到的成员
        if buttons is not None and await buttons.offer_roles(app_code, owner, bot, event):
            await switch_usage.finish()
        if (text := await _nothing_to_switch(owner, app_code)) is not None:
            if buttons is not None and await buttons.explain_switch(app_code, text, owner, bot, event):
                await switch_usage.finish()
            await switch_usage.finish(text, at_sender=True)
    await switch_usage.finish(
        f"请在指令后面空一格写上角色序号，例如 /skl切换{game}角色 2。序号在 /skl角色 的卡片上，每个角色前面的数字就是",
        at_sender=True,
    )


# 上游留下、本项目不用的指令：完全不回应（不回答，也不交给上游）。排在上游的 matcher（优先级 1）之前。
#  - 群友手打的 /sk、/skland 原始写法（每个功能都有中文指令；中文指令和按钮在内部展开成原始写法，不受影响）；
#  - 对谁都关掉的：不带子指令的 /sk 和 box（/mrfz开盒）、--help、garrison（/卫）、efwar（/战争回响、/回响竞速）、
#    efcard（/zmd开盒）、import（上游按导出链接导入；方舟抽卡由 /导入小黑盒 按小黑盒 ID 导入，plugins.heybox_import）；
#  - 依赖插件自带的 /user、/bind（把两个账号合并成同一个用户，会共用森空岛绑定）、/argot；
#  - 只有超级用户能用的维护指令，别人发了也不回应（上游会回一句“仅超管可用”）。
RAW_UPSTREAM = re.compile(r"^\s*/\s*(?:skland|sk)(?=\s|$)\s*(\S*)", re.I)
CLOSED_FOR_ALL = ("", "-h", "--help", "garrison", "efwar", "efcard", "box", "import")
OTHER_UPSTREAM = re.compile(r"^\s*/\s*(?:user|bind|argot)(?=\s|$)", re.I)
SUPERUSER_ONLY = re.compile(r"^\s*/\s*(?:资源更新|(?:森空岛|skl|skd)?全体角色更新)(?=\s|$)", re.I)


def closed_upstream(text: str, superuser: bool) -> bool:
    if OTHER_UPSTREAM.match(text):
        return True
    if raw := RAW_UPSTREAM.match(text):
        first = raw.group(1).lower()
        # 不带子指令的 /sk 也包括 /sk @某人、/sk -r 2、/sk 12345（都是上游的旧角色卡）
        return not superuser or first in CLOSED_FOR_ALL or first.startswith(("-r", "--role")) or first[:1].isdigit()
    return not superuser and SUPERUSER_ONLY.match(text) is not None


def _is_closed(event: Event) -> bool:
    if event.get_type() != "message":
        return False
    return closed_upstream(event.get_plaintext(), event.get_user_id() in get_driver().config.superusers)


closed = on_message(rule=_is_closed, priority=0, block=True)


@closed.handle()
async def _() -> None:
    logger.info("Skland shortcuts: an upstream command that is not offered was ignored")


# 一条指令只走一个上游子指令。/树海肉鸽 garrison 12345 这类写法，上游会把后面的子指令也执行一遍，
# 而 garrison、efcard、box 这些上游处理函数还认号码：不用 @ 就能看到别人的数据。成员编号又是连着排的。
NUMBER_ANSWERED = {"rogue"}  # 号码只剩这一个子指令会走到，它自己回一句“要 @ 才能看别人的”


def upstream_misuse(arp: Any, superuser: bool) -> str:
    """这条上游指令要不要整条丢掉：返回原因，放行时为空串。"""
    asked = set(arp.subcommands)
    if len(asked) > 1:
        return "several subcommands"
    if not superuser and isinstance(arp.query("target"), int) and asked != NUMBER_ANSWERED:
        return "a typed number as the target"
    return ""


@run_preprocessor
async def _one_subcommand(matcher: Matcher, event: Event, state: T_State) -> None:
    arp = getattr(state.get(ALCONNA_RESULT), "result", None)
    if matcher.plugin_name != "nonebot_plugin_skland" or arp is None:
        return
    if reason := upstream_misuse(arp, event.get_user_id() in get_driver().config.superusers):
        logger.info(f"Skland shortcuts: upstream command dropped ({reason})")
        raise IgnoredException(reason)


def _shortcut_admin_is_protected() -> bool:
    return any(extension.id == _SHORTCUT_EXTENSION_ID for extension in skland.executor.extensions)


if not _shortcut_admin_is_protected():
    add_global_extension(SuperUserShortcutExtension)
if not _shortcut_admin_is_protected():
    raise RuntimeError("Skland shortcut administration protection could not be attached")


def _delete_if_present(key: str) -> None:
    if key in command_manager.get_shortcut(skland_command):
        skland_command.shortcut(key, delete=True)


def _drop_stale_rule(key: str) -> None:
    holder = f"旧规则 {key}"
    skland.shortcut(key, command="skland", prefix=True, humanized=holder)
    skland_command.shortcut(holder, delete=True)


def _secure_shortcut_cache() -> None:
    CACHE_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(CACHE_DIR, 0o700)
    for path in CACHE_DIR.glob("shortcut.db*"):
        if path.is_file():
            os.chmod(path, 0o600)


def _all_serialized_shortcuts_require_prefix(value: Any) -> bool:
    if isinstance(value, dict):
        if value.get("prefix") is False:
            return False
        return all(_all_serialized_shortcuts_require_prefix(item) for item in value.values())
    if isinstance(value, (list, tuple)):
        return all(_all_serialized_shortcuts_require_prefix(item) for item in value)
    return True


def _ownerless_rules(payload: dict) -> list[str]:
    """没有名称的匹配规则，见 STALE_UPSTREAM_RULES；启动时还有就记一条警告。"""
    found = []
    for names, rules in payload.values():
        owned = set(names)
        for args in names.values():
            if isinstance(args, dict) and "origin_key" in args:
                owned.update(re.escape(prefix) + args["origin_key"] for prefix in args.get("prefixes") or [""])
        found += [key for key in rules if key not in owned]
    return found


def _persist_shortcut_cache() -> None:
    _secure_shortcut_cache()
    cache_base = CACHE_DIR / "shortcut.db"
    temporary_base = CACHE_DIR / f".shortcut.db.{os.getpid()}.{time_ns()}"
    try:
        command_manager.dump_cache(temporary_base, command=skland_command)
        with shelve.open(temporary_base.as_posix(), flag="r") as database:
            payload = database.get("shortcuts")
            if payload is None or not _all_serialized_shortcuts_require_prefix(payload):
                raise RuntimeError("Shortcut cache contains a command without the required prefix")
            if stale := _ownerless_rules(payload):
                logger.warning(f"Skland shortcut cache keeps {len(stale)} rules without a name: {stale}")

        temporary_files = sorted(CACHE_DIR.glob(f"{temporary_base.name}*"))
        if len(temporary_files) != 1:
            raise RuntimeError("Shortcut cache backend is not safely replaceable as one file")

        temporary_file = temporary_files[0]
        suffix = temporary_file.name.removeprefix(temporary_base.name)
        target_file = CACHE_DIR / f"{cache_base.name}{suffix}"
        os.chmod(temporary_file, 0o600)
        os.replace(temporary_file, target_file)
        for stale_file in CACHE_DIR.glob(f"{cache_base.name}*"):
            if stale_file.is_file() and stale_file != target_file:
                stale_file.unlink()
    finally:
        for temporary_file in CACHE_DIR.glob(f"{temporary_base.name}*"):
            if temporary_file.is_file():
                temporary_file.unlink()
    _secure_shortcut_cache()


@driver.on_startup
async def _configure_shortcuts() -> None:
    if not _shortcut_admin_is_protected():
        raise RuntimeError("Skland shortcut administration protection is not active")

    for spec in CUSTOM_SHORTCUTS:
        _delete_if_present(spec.pattern)
    for key in (*CONFLICTING_BUILTINS, *RETIRED_SHORTCUTS):
        _delete_if_present(key)
    for key in STALE_UPSTREAM_RULES:
        _drop_stale_rule(key)

    for spec in CUSTOM_SHORTCUTS:
        skland.shortcut(
            re.compile(spec.pattern),
            command=spec.command,
            fuzzy=spec.fuzzy,
            prefix=spec.prefix,
            humanized=spec.pattern,
        )

    current = command_manager.get_shortcut(skland_command)
    missing = [spec.pattern for spec in CUSTOM_SHORTCUTS if spec.pattern not in current]
    if missing:
        raise RuntimeError(f"Skland shortcut registration incomplete: {len(missing)} missing")

    _persist_shortcut_cache()
    logger.info(f"Configured {len(CUSTOM_SHORTCUTS)} reviewed Skland shortcuts")


# ── /全体签到、/全体签到详情：一条指令签到或查看两个游戏所有已绑定的角色 ──

from plugins.quick_buttons import plain  # noqa: E402
from plugins.strict_command import strict  # noqa: E402

sign_all = on_command("全体签到", rule=strict, permission=SUPERUSER, priority=5, block=True)
sign_all_status = on_command("全体签到详情", rule=strict, permission=SUPERUSER, priority=5, block=True)
sign_status = on_command("签到详情", rule=strict, priority=5, block=True)


CN = timezone(timedelta(hours=8))  # 北京时间
SIGN_GAMES = {"arknights": "明日方舟", "endfield": "终末地"}
NAMES_SHOWN = 10  # 详情里每种失败原因最多列几个角色
REASONS_SHOWN = 5  # 每款游戏最多列几种原因，其余合成一行：森空岛出故障时几百个角色一起失败，也只是一条不长的消息
SIGN_FAILED = re.compile(r"^接口请求失败,\s*(?:角色 \S+ (?:终末地)?签到失败[：:]\s*)?")  # 上游加在原因前面的话，带着角色 ID


def sign_failed(entry: dict) -> bool:
    """签到条目没签上（“请勿重复签到”是今天已经签过，算签上）。"""
    result = entry.get("result")
    return isinstance(result, str) and "请勿重复签到" not in result


def _game_count(game: str, entries: list) -> str:
    failed = sum(map(sign_failed, entries))
    if not entries:
        return f"{SIGN_GAMES[game]}没有要签的角色"
    if not failed:
        return f"{SIGN_GAMES[game]} {len(entries)} 个角色都签上了"
    return f"{SIGN_GAMES[game]} {len(entries)} 个角色，签上 {len(entries) - failed} 个，失败 {failed} 个"


def round_text(report, at: datetime) -> str:
    """/全体签到 签完回的那一条：每款游戏签上、失败多少，哪些账号按规则没签。"""
    parts = [f"全体签到完成（{at:%H:%M}）：" + "；".join(_game_count(game, report.entries.get(game, [])) for game in SIGN_GAMES) + "。"]
    if report.paused:
        parts.append(f"疑似已离开的 {report.paused} 个账号没签。")
    if report.broken:
        parts.append(f"另有 {report.broken} 处出错没签成，下一次自动签到会再签。")
    if any(sign_failed(entry) for entries in report.entries.values() for entry in entries):
        parts.append("要看失败的是哪几个，发 /全体签到详情。")
    return "".join(parts)


def _reason(result) -> str:
    """失败原因去掉上游加的前缀（里面有角色 ID），剩下的长数字也不显示；登录过期的各种说法合成一种。"""
    from plugins.skland_health import _says_expired  # 在本插件之后加载

    said = SIGN_FAILED.sub("", " ".join(str(result).split()))
    if _says_expired(said):
        return "登录已过期"
    return re.sub(r"\d{5,}", "…", said)[:40] or "没有说原因"


def _failures(entries: list) -> list[str]:
    """失败的角色按原因归在一起，每种原因一行，人多的在前。"""
    by_reason: dict[str, list[str]] = {}
    for entry in filter(sign_failed, entries):
        by_reason.setdefault(_reason(entry["result"]), []).append(f"{entry.get('nickname', '?')}（{entry.get('server_name', '?')}）")
    ranked = sorted(by_reason.items(), key=lambda item: -len(item[1]))
    lines = []
    for reason, names in ranked[:REASONS_SHOWN]:
        more = f" 等 {len(names)} 个" if len(names) > NAMES_SHOWN else ""
        lines.append(f"{reason}（{len(names)}）：{'、'.join(names[:NAMES_SHOWN])}{more}")
    if rest := ranked[REASONS_SHOWN:]:
        lines.append(f"其他 {len(rest)} 种原因（{sum(len(names) for _, names in rest)}）")
    return lines


def failures_text() -> str:
    """/全体签到详情：上一轮（每晚的或 /全体签到 的）每款游戏的数目和失败的角色，一条消息。"""
    lines = []
    for game, name in SIGN_GAMES.items():
        try:
            cache = read_sign_cache(game)
        except SignCacheFormatError:
            lines.append(f"{name}的签到结果文件读不了，等下一轮签到")
            continue
        if cache is None:
            lines.append(f"{name}还没有签到结果")
            continue
        lines.append(f"{_game_count(game, cache['data'])}（{cache['timestamp']}）")
        lines += _failures(cache["data"])
    return "\n".join(lines)


@sign_all.handle()
async def _() -> None:
    """两个游戏一轮签完，就是每晚签到那一套（plugins/skland_health：几个账号并行、每个账号先方舟后终末地、
    签完一个保存一个、等重新绑定和疑似已离开的成员不签），签完只回一条：每个角色的结果在 /全体签到详情。"""
    from plugins import skland_health  # 在本插件之后加载

    report = await skland_health.run_daily_sign()
    await sign_all.finish(round_text(report, datetime.now(CN)))


@sign_all_status.handle()
async def _() -> None:
    await sign_all_status.finish(failures_text())


@sign_status.handle()
async def _(bot: OneBotV11Bot, user_session: UserSession, session: async_scoped_session) -> None:
    """自己的签到情况，两款游戏都显示（和 /全体签到 一样合在一起）。没绑定时只说一次。"""
    if not await get_accounts(user_session.user_id, session):
        await session.rollback()
        await sign_status.finish(NOT_BOUND[0], at_sender=True)
    await arksign_status_handler(user_session, session, bot, False, is_superuser=False)
    await session.refresh(user_session.user)  # 上游没查到结果时会回滚，成员对象随之过期：重新读一次，终末地那半才不会 MissingGreenlet
    await ef_sign_status_handler(user_session, session, bot, False, is_superuser=False)


# 有两个森空岛账号、但只有一个账号有该游戏的成员：该游戏的序号只在那个账号的角色里排，
# 所以“/skl切换终末地角色 2”（本意是“第二个账号”）会失败，而“1”就是正在用的角色。
# 这时说明原因。其他情况都交给上游。
GAMES = {"endfield": ("终末地", "明日方舟", "方舟"), "arknights": ("明日方舟", "终末地", "终末地")}


async def _switch_cannot_help(event: Event, state: T_State) -> bool:
    if event.get_type() != "message":
        return False
    match = SWITCH.match(event.get_plaintext())
    if not match or not re.fullmatch(r"\s*\d+\s*", match.group(2)):
        return False
    app_code = "arknights" if match.group(1).lower() in ("明日方舟", "方舟", "mrfz") else "endfield"
    index = int(match.group(2))
    async with get_session() as session:
        owner_id = await owner_id_of(session, event.get_user_id())
        if owner_id is None:
            return False
        accounts = await get_accounts(owner_id, session)
        roles = await get_user_characters(owner_id, app_code, session)
        with_game = {role.account_id for role in roles}
        if len(accounts) < 2 or len(with_game) >= len(accounts):
            return False
        target = roles[index - 1] if 1 <= index <= len(roles) else None
        current = await get_default_character(owner_id, app_code, session)
        if target is not None and (current is None or current.id != target.id):
            return False  # 真正要切换：交给上游去做
        state["switch_note"] = {
            "owner": owner_id, "app_code": app_code, "index": index, "accounts": len(accounts), "with_game": len(with_game),
            "roles": len(roles), "current": target.nickname if target is not None else "",
        }
    return True


switch_note = on_message(rule=_switch_cannot_help, priority=0, block=True)


def switch_note_text(note: dict) -> str:
    game, other, other_short = GAMES[note["app_code"]]
    lines = [f"你绑定了 {note['accounts']} 个森空岛账号，但只有 {note['with_game']} 个账号有{game}角色，所以{game}角色一共只有 {note['roles']} 个，序号是在这些角色里排的，不是账号的顺序。"]
    if note["roles"] == 0:
        lines = [f"你绑定的 {note['accounts']} 个森空岛账号里都没有{game}角色，没有可以切换的。如果刚创建了角色，请先发送 /skl角色更新"]
    elif note["current"]:
        lines.append(f"序号 {note['index']} 就是你现在在用的{game}角色（{note['current']}），不用切换。")
    else:
        lines.append("序号只能填 1" + (f" 到 {note['roles']}" if note["roles"] > 1 else "") + "。")
    if note["roles"]:
        lines.append(f"如果想换的是{other}角色，请发送 /skl切换{other_short}角色 序号；刚在另一个账号建了{game}角色的话，先发送 /skl角色更新")
    return "\n".join(lines)


async def _owner_of(user_id: str) -> int | None:
    """切换流程开头查一次成员 id；查不了就当没绑定：回答写序号的用法，总比不回答好。"""
    try:
        async with get_session() as session:
            return await owner_id_of(session, user_id)
    except Exception as e:
        logger.info(f"Skland shortcuts: member not looked up for the switch hint ({type(e).__name__})")
        return None


async def _nothing_to_switch(owner_id: int | None, app_code: str) -> str | None:
    """成员在这个游戏只有一个角色（或没有）时，说明不用切换；有可以切换的角色、或没绑定（None）时为 None。"""
    if owner_id is None:
        return None
    try:
        async with get_session() as session:
            roles = await get_user_characters(owner_id, app_code, session)
    except Exception as e:  # 查不了就当不知道：回答写序号的用法，总比不回答好
        logger.info(f"Skland shortcuts: roles not counted for the switch hint ({type(e).__name__})")
        return None
    if len(roles) > 1:
        return None
    game, other, other_short = GAMES[app_code]
    if not roles:
        return f"你绑定的森空岛账号里没有{game}角色，没有可以切换的。如果刚创建了角色，请先发送 /skl角色更新"
    return (f"你只有 1 个{game}角色（{roles[0].nickname}），就是你现在在用的，不用切换。\n"
            f"如果想换的是{other}角色，请发送 /skl切换{other_short}角色 序号；刚在另一个账号建了{game}角色的话，先发送 /skl角色更新")


@switch_note.handle()
async def _(bot: AnyBot, event: Event, state: T_State) -> None:
    note = state["switch_note"]
    text = switch_note_text(note)
    buttons = sys.modules.get("plugins.skland_buttons")
    if buttons is not None and await buttons.explain_switch(note["app_code"], text, note["owner"], bot, event):
        await switch_note.finish()
    await switch_note.finish(text, at_sender=True)
