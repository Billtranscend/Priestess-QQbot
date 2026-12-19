"""公开招募指令。"""

from __future__ import annotations

from nonebot import logger, on_command
from nonebot.adapters import Message
from nonebot.exception import MatcherException
from nonebot.params import CommandArg
from nonebot_plugin_alconna import UniMessage

from plugins import ef_theme
from plugins.strict_command import strict

from .data import load_data
from .render import RECRUIT_ROBOT, WIDTH, render
from .services import ROBOT, calculate, parse_tags

RECRUIT_USAGE = "发 /公招 加上游戏里刷出的标签，我算哪些组合能保底高星，比如 /公招 重装 防护 生存 近战位 输出"
RECRUIT_UNKNOWN = "没认出「{words}」。标签照游戏里的写，用空格隔开，比如 /公招 重装 防护 生存 近战位 输出"
RECRUIT_TOO_MANY = "公招一次只有 5 个标签"
RECRUIT_NOTHING = "这几个标签凑不出保底 4 星以上的组合，随便选或者刷新标签吧。"
RECRUIT_NO_DATA = "公招数据还没准备好，请稍后再试"
RECRUIT_FAILED = "公招结果图生成失败，请稍后再试"

recruit = on_command(
    "公招",
    aliases={"公开招募", "公招计算", "方舟公招", "mrfz公招", "明日方舟公招"},
    rule=strict,
    priority=5,
    block=True,
)


@recruit.handle()
async def handle_recruit(arg: Message = CommandArg()) -> None:
    text = arg.extract_plain_text().strip()
    if not text:
        await recruit.finish(RECRUIT_USAGE)
    data = load_data()
    if data is None:
        await recruit.finish(RECRUIT_NO_DATA)
    tags, unknown = parse_tags(text, data.tags)
    if unknown:
        await recruit.finish(RECRUIT_UNKNOWN.format(words=unknown[:20]))
    if not tags:
        await recruit.finish(RECRUIT_USAGE)
    if len(tags) > 5:
        await recruit.finish(RECRUIT_TOO_MANY)
    rows = calculate(tags, data.pool)
    if not rows:
        await recruit.finish(RECRUIT_NOTHING + ("\n" + RECRUIT_ROBOT if ROBOT in tags else ""))
    try:
        image = await ef_theme.render_page(render(tags, rows), WIDTH, height=1)
        await UniMessage.image(raw=image).send(at_sender=True)
    except MatcherException:
        raise
    except Exception as e:
        logger.warning(f"Arknights recruit image failed: {type(e).__name__}")
        await recruit.finish(RECRUIT_FAILED)
