"""回复里叫成员接着发某条指令时（没绑定、要更新角色、要拉取抽卡记录……），同一句话下面给那条指令的按钮。

对所有插件的回复都生效：各处只管把话写清楚，按钮在发送时加（priestess/answers.py）。按钮发不出就照原样发文字。
"""

from __future__ import annotations

import re

from priestess import answers
from priestess.qq.content import Card, escaped

from .replies import LOGIN_ENDED, NOT_BOUND

BIND_BY_BUTTON = NOT_BOUND + "\n点击下面的按钮进行扫码绑定"
BIND_BY_WORDS = NOT_BOUND + "，请先发送 /skl绑定 扫码绑定"  # 按钮发不出时，得说出下一步发什么
AGAIN_BY_WORDS = LOGIN_ENDED.replace("重新扫码绑定", "发送 /skl绑定 重新扫码绑定")
BINDING = {NOT_BOUND: (BIND_BY_BUTTON, BIND_BY_WORDS), LOGIN_ENDED: (LOGIN_ENDED, AGAIN_BY_WORDS)}
COMMANDS = ("/skl绑定", "/skl添加账号", "/skl角色更新", "/zmd抽卡记录更新", "/mrfz抽卡记录更新")  # 不用再写任何内容的指令
NOT_NOW = ("不要", "别", "如果", "私聊", "对方")  # 指令前面有这些词：不是叫他现在在这里发（“收到通知前请先不要发”）

_COMMAND = re.compile("(" + "|".join(re.escape(c) for c in sorted(COMMANDS, key=len, reverse=True)) + r")(?![\w-])")
_SENTENCE = re.compile(r"[^。；;！!？?\n]+")


def next_steps(text: str) -> list[str]:
    """文字里叫成员现在发的指令，按出现的顺序，不重复：同一句里指令前面要有“发”，而且没有 NOT_NOW 里的词。"""
    found = []
    for sentence in _SENTENCE.findall(text):
        for match in _COMMAND.finditer(sentence):
            before = sentence[: match.start()]
            if "发" in before and not any(word in before for word in NOT_NOW):
                found.append(match[1])
    return list(dict.fromkeys(found))


def _with_buttons(words: str) -> tuple[Card, str] | None:
    """带按钮的一段，和按钮发不出时换用的文字；没有叫他接着发什么时是 None。"""
    if words in BINDING:
        shown, spoken = BINDING[words]
        return Card(shown, [[("/skl绑定", "/skl绑定")]]), spoken
    steps = next_steps(words)
    return (Card(escaped(words), [[(step, step) for step in steps]]), words) if steps else None


answers.next_step = _with_buttons
