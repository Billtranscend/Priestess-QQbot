"""公开招募指令。"""

from __future__ import annotations

from plugins import ef_theme
from priestess import Asked, command, finish, logger

from .data import load_data
from .render import WIDTH, render, robot_note
from .services import calculate, parse_tags

RECRUIT_USAGE = "发 /公招 加上游戏里刷出的标签，我算哪些组合能保底高星，比如 /公招 重装 防护 生存 近战位 输出"
RECRUIT_UNKNOWN = "没认出「{words}」。标签照游戏里的写，用空格隔开，比如 /公招 重装 防护 生存 近战位 输出"
RECRUIT_TOO_MANY = "公招一次只有 5 个标签"
RECRUIT_NOTHING = "这几个标签凑不出保底 4 星以上的组合，随便选或者刷新标签吧。"
RECRUIT_NO_DATA = "公招数据还没准备好，请稍后再试"
RECRUIT_FAILED = "公招结果图生成失败，请稍后再试"


@command("公招", "公开招募", "公招计算", "方舟公招", "mrfz公招", "明日方舟公招")
async def recruit(asked: Asked) -> None:
    if not asked.text:
        await finish(RECRUIT_USAGE)
    data = load_data()
    if data is None:
        await finish(RECRUIT_NO_DATA)
    tags, unknown = parse_tags(asked.text, data.table)
    if unknown:
        await finish(RECRUIT_UNKNOWN.format(words=unknown[:20]))
    if not tags:
        await finish(RECRUIT_USAGE)
    if len(tags) > 5:
        await finish(RECRUIT_TOO_MANY)
    rows = calculate(tags, data.pool, data.table)
    if not rows:
        await finish(RECRUIT_NOTHING + ("\n" + note if (note := robot_note(tags, data.table)) else ""))
    try:
        image = await ef_theme.render_page(render(tags, rows, data.table), WIDTH, height=1)
    except Exception as e:
        logger.warning(f"Arknights recruit image failed: {type(e).__name__}")
        await finish(RECRUIT_FAILED)
    await finish(image, at_sender=True)
