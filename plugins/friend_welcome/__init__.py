"""有人刚加机器人好友时的欢迎语、机器人被加进群时说的话，以及欢迎语里推荐的抽卡记录指令。

加好友的人会收到一条消息（别的插件请他来加好友的除外，见 sent_here）：一行欢迎语，下面是 SUGGESTED 里可点击的推荐指令
（见 priestess/buttons.py 的 send_hints）。推荐指令点下去发送的就是显示的文字，而抽卡记录分成两个指令，
每款游戏一个；所以这里单独给它一个指令 /抽卡记录，由它询问要看哪款游戏。

机器人被加进群时，会说一次自己能做什么，以及群主可以打开哪两项设置让功能完整
（GROUP_WELCOME）：大多数群主根本不知道有这两项设置，不打开的话机器人收不到消息 @ 了谁，
也发不了提醒。这段话作为对“被加进群”事件的回复发出——群里允许这样回复，即使还没允许机器人
主动发言；之后不再重复，也不会发到机器人已经在的群。

/抽卡记录 按钮发不出时用文字列出两个指令。@ 了群友的，告诉他用哪一款游戏的指令：按钮里放不了 @，点了看到的是自己的。
"""

from __future__ import annotations

from collections.abc import Callable

from plugins.command_words import glues, typed_mention
from priestess import Asked, answer, command, finish, logger, on_event, send_buttons
from priestess.buttons import send_hints
from priestess.qq.events import Befriended, Invited
from priestess.qq.outbox import NotSent

GACHA_COMMAND = "抽卡记录"
SUGGESTED = ["/skl绑定", f"/{GACHA_COMMAND}", "/帮助"]
WELCOME = "欢迎使用！先发送 /skl绑定 扫码绑定森空岛账号，之后就能查抽卡记录、看角色卡、每晚自动签到。下面三个指令可以直接点，在输入框输入 / 能看到更多。"
GACHA_GAMES = [("明日方舟：终末地", "/zmd抽卡记录"), ("明日方舟", "/mrfz抽卡记录")]
OF_OTHERS = "看群友的，发 /zmd抽卡记录 或者 /mrfz抽卡记录 再 @ 他"
PUSHES = ["活动通知", "资料库更新通知"]  # 要群主打开主动发言才发得出来的
sent_here: list[Callable[[Befriended], bool]] = []  # 别的插件请他来加好友的：由它接着说，返回 True，就不用欢迎语了
own_pushes: list[str] = []  # 本机的插件可以换掉它：它还有哪些这样的推送
# 两项设置用的是 QQ 显示给群主的名称。
GROUP_WELCOME = (
    "我可以查抽卡记录、看角色卡、每晚自动签到森空岛、看活动日历。@我 再发指令就能用，下面两个按钮可以直接点。",
    "",
    "群主可以在群成员列表里点开我，进入「设置」打开两项，功能才完整：",
    "1. 「机器人可获取的群聊消息范围」选「获取群内全部消息」：不用 @ 我也能发指令，指令里还能 @ 别人，比如 /zmd开盒 @某人",
    "2. 打开「机器人主动在群聊内发言」：{pushes}这类推送才发得出来",
    "",  # 空行：没有它，最后一行会被显示成第 2 项的一部分（在真实群里看到的）
    "不开也可以用，只是少了上面这些。",
)
GROUP_SUGGESTED = [("查看帮助", "/帮助"), ("绑定账号", "/skl绑定")]


@on_event(Befriended)
async def greet_newcomer(befriended: Befriended) -> None:
    if not any(goes_on(befriended) for goes_on in sent_here):
        await send_hints(WELCOME, SUGGESTED)


@on_event(Invited)
async def greet_group(_: Invited) -> None:
    said = "\n".join(GROUP_WELCOME).format(pushes="、".join([*PUSHES, *own_pushes]))
    # 无文字兜底：按钮被拒时下面自己发同样的文字，而且发不出就算了（进群时说的话不是回答指令）
    if await send_buttons(said, [GROUP_SUGGESTED]):
        return
    try:
        await answer(said)
    except NotSent as e:  # 群里不允许机器人发言，事件也没法回复：什么都不说
        logger.info(f"Group welcome not sent ({e})")


def games_in_words() -> str:
    return "看哪一款的抽卡记录？\n" + "\n".join(f"{game}：{command}" for game, command in GACHA_GAMES)


@command(GACHA_COMMAND, rule=glues(mention=True))
async def offer_games(asked: Asked) -> None:
    if asked.mentions or typed_mention(asked):
        await finish(OF_OTHERS, at_sender=True)
    await send_buttons("**抽卡记录** 看哪一款？", [GACHA_GAMES], fallback=games_in_words())
