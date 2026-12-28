"""每天看一次游戏里抽卡记录那个网页，记下它的脚本里写着、而游戏的表里没有的几样：问记录时每种角色卡池的写法、
出六星时有多大可能是 UP、武器池横幅的底图，还有概率和保底的说明。

网页只有 2 KB，脚本换了文件名才下载（1.6 MB）。多了一种卡池，或者数字、说明变了，私聊超级用户一次：
哪些抽算进保底、保底带不带到下一期，抽卡统计都是照这些说明写的。
"""

from __future__ import annotations

import asyncio
import json
import re

import httpx
from loguru import logger

from plugins.shared import tell_superusers, write_json
from plugins.skland_pools import RECORD_PAGE_FILE, RecordPage, record_page

PAGE = "https://ef-webview.hypergryph.com/page/gacha_char"
SCRIPT = re.compile(r'https://[^"]+/commons\.\w+\.js')
BACKGROUND = re.compile(r'https://[^"]+/weapon-banner-background\.\w+\.png')
KIND = re.compile(r'(\w+):"(E_CharacterGachaPoolType_\w+)"')
NUMBERS = re.compile(r'\{(CHAR_UP_RATE_6:"[\d.]+%"[^}]*)\}')
NUMBER = re.compile(r'(\w+):"([^"]*)"')
TEXTS = re.compile(r"JSON\.parse\('((?:[^'\\]|\\.)*)'\)")  # 每种语言的全部文字各是一份 JSON
RULE = re.compile("保底|计入")
NO_SCRIPT = "no script"  # 网页里找不到脚本的地址时，记成看过这个
PAGE_LIMIT = 300  # 秒：httpx 的超时管不住一点一点发数据的服务器
SHOWN = 12  # 私聊里最多列几处不一样的
WHO = "Endfield record page"
UNREADABLE = "终末地官方抽卡记录页换了写法，我读不懂了：以后新出的卡池种类、UP 的概率和保底说明变了，我都看不出来，要改代码。"
CHANGED = "终末地官方抽卡记录页的规则和上次看到的不一样，抽卡记录的统计可能要跟着改：\n"


def _texts(script: str) -> dict[str, str]:
    """脚本里的简体中文文字，去掉标签。"""
    for found in TEXTS.finditer(script):
        try:
            words = json.loads(found[1].replace("\\'", "'").replace("\\\\", "\\"))
        except ValueError:
            continue
        if isinstance(words, dict) and any("寻访" in str(text) for text in words.values()):
            return {key: re.sub(r"<[^>]+>|\s", "", str(text)) for key, text in words.items()}
    return {}


def parse(address: str, page: str, script: str) -> RecordPage:
    """读出要的几样，缺一样都抛 ValueError。"""
    numbers, background = NUMBERS.search(script), BACKGROUND.search(page)
    kinds = dict(KIND.findall(script))
    rules = {key: text for key, text in _texts(script).items() if RULE.search(text)}
    if not (numbers and background and kinds and rules):
        raise ValueError("the record page is written in another way")
    return RecordPage(script=address, kinds=kinds, background=background[0], numbers=dict(NUMBER.findall(numbers[1])), rules=rules)


def news(old: RecordPage, new: RecordPage) -> list[str]:
    """和上次比多了（或改了写法）哪种卡池，哪些数字和哪几句说明不一样。第一次读到时没有可比的，只看多出来的种类。"""
    lines = [f"多了一种卡池「{kind}」，我会照着去拉它的记录" for kind, name in new.kinds.items() if old.kinds.get(kind) != name]
    if not old.rules:
        return lines
    for name in sorted(old.numbers.keys() | new.numbers.keys()):
        before, after = old.numbers.get(name, "没有"), new.numbers.get(name, "没有")
        if before != after:
            lines.append(f"{name}：{before} → {after}")
    before, after = (dict.fromkeys(line for text in page.rules.values() for line in text.split("。") if line) for page in (old, new))
    return lines + [f"去掉了：{line}" for line in before if line not in after] + [f"多了：{line}" for line in after if line not in before]


async def _get(client: httpx.AsyncClient, url: str) -> str:
    response = await client.get(url)
    response.raise_for_status()
    return response.text


async def refresh() -> None:
    """看一次网页，脚本换了就重新读。没能告诉超级用户的话留着，下一次再说。"""
    old = record_page()
    async with asyncio.timeout(PAGE_LIMIT), httpx.AsyncClient(timeout=30, follow_redirects=True) as client:
        page = await _get(client, PAGE)
        found = SCRIPT.search(page)
        address = found[0] if found else NO_SCRIPT
        script = await _get(client, address) if found and address != old.script else ""
    now = old
    if address != old.script:
        try:
            now = await asyncio.to_thread(parse, address, page, script)
            # 认识过的种类一直留着：脚本里不再写它，也不能停下不拉。脚本别处再提到同一种写法的，不是新的一种
            now.kinds = old.kinds | {kind: name for kind, name in now.kinds.items() if name not in old.kinds.values()}
            if lines := news(old, now):
                now.untold = CHANGED + "\n".join(f"· {line[:150]}" for line in lines[:SHOWN])
        except ValueError:  # 记下看过的是哪个脚本：换下一个之前不再下载，也不再说
            now = old.model_copy(update={"script": address, "untold": UNREADABLE})
    if now.untold and await tell_superusers(now.untold, WHO):
        now = now.model_copy(update={"untold": ""})
    if now != old:
        RECORD_PAGE_FILE.parent.mkdir(parents=True, exist_ok=True)
        write_json(RECORD_PAGE_FILE, now.model_dump())
        record_page.cache_clear()
        logger.info(f"Endfield record page read: {len(now.kinds)} kinds of pools, {len(now.rules)} rule texts")
