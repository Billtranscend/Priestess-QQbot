"""终末地战争回响和影拓丰碑：关卡机制和敌人资料、竞速榜。

/敌人 <关卡|丰碑> [难度]   关卡机制和敌人属性（/回响敌人：本期轮换，/丰碑敌人：当前丰碑）；也可查领袖敌人和头目敌人
/攻略统计 退出|加入        退出 / 重新加入数据统计（竞速榜、资料卡上的常用队友和配装）
/竞速榜                   菜单 → /回响竞速 [关卡]  /丰碑竞速 [丰碑|关卡]
/竞速更新                 立即拉取发送者自己的战争回响 / 影拓丰碑通关记录，榜单马上就能显示
                          （群友自己刷新，不必等定时采集）；
                          每位群友每 REFRESH_COOLDOWN 一次，采集进行中时不可用

关卡数据来自 endfield_wiki 的 AKEData 索引；通关记录和编队来自群友的森空岛战争回响记录
（每晚和配装一起采集一次）。
影拓丰碑在游戏里的顺序也来自森空岛（见 stages.py）。
"""

from __future__ import annotations

import asyncio
import contextlib
import difflib
import hashlib
import re
import time
from collections.abc import Awaitable, Callable, Mapping
from datetime import datetime
from html import escape
from types import MappingProxyType

from sqlalchemy import select

from plugins import ef_theme
from plugins import endfield_wiki as wiki
from plugins.endfield_wiki import data as wiki_data
from plugins.endfield_wiki.lookup import MAX_NAME, normalize, to_pinyin
from plugins.members import MemberId, members_by_openid, names_here, roster
from plugins.skland.model import Character, SkUser
from plugins.skland.nightly import sign_under_way
from plugins.skland.replies import check_user_character, gone_text
from priestess import Asked, AsyncSession, answer, bot, command, finish, logger, send_buttons
from priestess.app import in_background, on_start, scheduler
from priestess.buttons import Rows, rows_fit, rows_of
from priestess.database import get_session
from priestess.paths import data_dir
from priestess.qq.outbox import NotSent

from . import stages
from .builds import BuildStore
from .echoes import EchoStore, partners, speed_ranking

DATA_DIR = data_dir("endfield_guide")
DATA_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
echo_store = EchoStore(DATA_DIR / "member_echoes.json", DATA_DIR / "optout.json")
build_store = BuildStore(DATA_DIR / "member_builds.json")  # endfield_wiki 读取，用于其卡片上的配装统计


async def forget_members(owners: set[int]) -> int:
    """封禁清理（bans.erasing）调用，删除成员的通关记录和配装，返回删了几份。

    全员采集占着锁时不等它。采集遇到没有默认角色的人会自己删掉，已读到的下一晚删。
    """
    dropped = 0
    for lock, store in ((echo_store.lock, echo_store), (echo_store.builds_lock, build_store)):
        if lock.locked() and (store is build_store or echo_store.collecting):  # 只是有人在 /竞速更新，等几秒就好
            continue
        async with lock:
            dropped += await asyncio.to_thread(store.forget, owners)
    return dropped


CN = stages.CN
# 难度的别的说法；游戏里的难度名从资料库的关卡里来（_difficulty_words）
DIFFICULTY_ALIASES = {
    "简单": "普通", "增辉": "残酷", "镀层": "苦难", "高难": "苦难",
    # 分级的丰碑：Ⅷ、VIII、8级 都是第八级（只写数字时 /敌人 关卡名 8 也认）
    **{tier: tier for tier in wiki_data.TIERS},
    **dict(zip(("I", "II", "III", "IV", "V", "VI", "VII", "VIII", "IX", "X", "XI", "XII"), wiki_data.TIERS)),
    **{f"{n}级": tier for n, tier in enumerate(wiki_data.TIERS, 1)},
}
STAGE_NUMBER = re.compile(r"^第?(\d{1,2})关?$")  # "2" / "第2关"：按序号指定影拓丰碑中的一关
ROTATION_WORDS = ("战争回响", "回响", "本周", "本期")
MONUMENT_WORDS = ("影拓丰碑", "丰碑")
ENEMY_USAGE = (
    "/敌人 领袖或头目名　该敌人的特性和各级默认属性，例：/敌人 祀、/敌人 罗丹\n"
    "/敌人 领袖　领袖和头目敌人目录\n\n"
    "关卡机制和敌人属性\n"
    "/敌人 关卡名 [难度]　例：/敌人 暗曜白霆、/敌人 重伤之围 残酷\n"
    "/敌人 丰碑名　整个丰碑的全部关卡，例：/敌人 幽影刻形\n"
    "/敌人 丰碑名 序号　例：/敌人 幽影刻形 2\n"
    "/回响敌人　本期战争回响的全部关卡\n"
    "/丰碑敌人　当前活动中的丰碑"
)

NO_ROTATION = "当前没有开放中的战争回响轮换（数据可能尚未更新）"
NO_MONUMENTS = "影拓丰碑数据尚未同步，请稍后再试"
NO_LEADERS = "领袖敌人数据尚未同步，请稍后再试"
LEADER_NOT_DRAWN = "敌人资料图生成失败，请稍后再试"
ENEMIES_NOT_DRAWN = "敌人属性图生成失败，请稍后再试"
OPT_USAGE = ("用法：/攻略统计 退出  或  /攻略统计 加入\n"
             "（竞速榜、资料卡上的常用队友和配装会使用已绑定用户的战争回响 / 影拓丰碑最佳记录和干员装备）")
LEFT = "已退出统计，你的记录不会再被收集，也不会出现在竞速榜上"
BACK = "已重新加入通关阵容统计，下次更新后生效"
UPDATING = "正在更新你的记录，请稍等"
NOT_UPDATED = {
    "busy": "全员战绩正在更新中，结束后榜单就会包含你的最新记录，不用再发",
    "optout": "你已退出攻略统计，记录不会被收集。发 /攻略统计 加入 重新加入后再更新",
    "unbound": "还没有绑定森空岛的终末地角色，绑定后才能更新竞速记录",
    "failed": "森空岛暂时没有返回你的战绩，请稍后再试",
}
COLLECTING = "开始收集战争回响通关记录和干员配装，约需半小时（期间榜单会陆续更新）…"
BOARD_NOT_DRAWN = "竞速榜生成失败，请稍后再试"
WHICH_ECHO_BOARD = "请发 /回响竞速（本周全部关卡）或 /回响竞速 关卡名"
NO_ECHO_BOARD = "当前没有开放中的战争回响轮换，请发 /回响竞速 关卡名"
NEXT_ECHO = "下期 {:%m/%d %H:%M} 开放：{}"

REFRESH_COOLDOWN = 300  # 同一群友两次 /竞速更新 之间的秒数
RETRY_AFTER_FAILURE = 60  # /竞速更新 失败后多少秒可以再试
_retry_at: dict[int, float] = {}  # 成员 -> 上次失败后，monotonic 到这个时间才可以再试
REFRESH_LISTED = 8  # 回复里最多列出几关变快的成绩
_refreshed: dict[int, float] = {}  # 成员 -> 上次成功（或仍在进行）的 /竞速更新 的 monotonic 时间
_refreshing: set[int] = set()  # /竞速更新 正在进行中的群友


def _endgame() -> dict:
    """关卡索引，影拓丰碑按游戏内顺序排列，关卡带上序号。"""
    loaded = wiki._resolver()
    return stages.ordered(loaded[0].get("endgame", {}) if loaded else {}, echo_store.layout())


def _leaders() -> list[dict]:
    loaded = wiki._resolver()
    return loaded[0].get("leaders", []) if loaded else []


LEADER_LIST_WORDS = {"领袖", "领袖敌人", "头目", "头目敌人", "目录", "列表"}


def _leader(query: str) -> tuple[str, object] | None:
    """('leader', 条目) | ('candidates', [名字]) | None。先找完全同名，再找包含查询词的名字。"""
    leaders, q = _leaders(), normalize(query)
    if not q:
        return None
    named = [(normalize(l["name"]), l) for l in leaders]
    found = [l for n, l in named if n == q] or ([l for n, l in named if q in n] if len(q) >= 2 else [])
    names = list(dict.fromkeys(l["name"] for l in found))
    if len(names) > 1:
        return "candidates", names
    if found:  # 只有一个名字但有两个条目（白垩界卫）-> 取有专属挑战的那个
        return "leader", max(found, key=lambda l: l["challenge"])
    return None


def _means_stage(leader: tuple[str, object], query: str, endgame: dict) -> bool:
    """只写了头目敌人名字里的几个字、又有这样的关卡时，问的是关卡：/敌人 蚀影 是「蚀影记录：雷声」。"""
    found, entry = leader
    partly = found == "leader" and entry.get("kind", wiki_data.LEADER) != wiki_data.LEADER and normalize(entry["name"]) != normalize(query)
    return partly and _resolve(endgame, query) is not None


def _leader_list() -> str:
    lines, with_challenge = [], {l["name"] for l in _leaders() if l["challenge"]}
    for l in sorted(_leaders(), key=lambda l: (l.get("kind", wiki_data.LEADER) != wiki_data.LEADER, not l["challenge"], l["name"])):
        if not l["challenge"] and l["name"] in with_challenge:
            continue  # 白垩界卫 还有一个没有专属挑战的形态；/敌人 显示有挑战的那个
        lvs = l["levels"]
        span = f"{lvs[0]['tier']}～{lvs[-1]['tier']}　Lv{lvs[0]['level']}～{lvs[-1]['level']}" if l["challenge"] else "无专属挑战"
        lines.append(f"· {l['name']}　{span}")
    return "领袖和头目敌人目录（发 /敌人 名字 查看特性和各级属性）\n" + "\n".join(lines)


def _version() -> str:
    loaded = wiki._resolver()
    return loaded[0].get("version", "") if loaded else ""


def _parse_time(value: str) -> datetime | None:
    try:
        return datetime.strptime(value, "%Y/%m/%d %H:%M:%S").replace(tzinfo=CN)
    except ValueError:
        return None


def _current_week(endgame: dict) -> tuple[dict, dict] | None:
    now = datetime.now(CN)
    for season in endgame.get("tower_seasons", []):
        for week in season["weeks"]:
            start, end = _parse_time(week["open"]), _parse_time(week["close"])
            if start and end and start <= now < end:
                return season, week
    return None


def _coming(endgame: dict) -> tuple[datetime, list[str]] | None:
    """下期战争回响：什么时候开放，是哪几关；游戏数据里还没有时是 None。"""
    now = datetime.now(CN)
    weeks = [(start, week["groups"]) for season in endgame.get("tower_seasons", []) for week in season["weeks"]
             if (start := _parse_time(week["open"])) and start > now]
    start, groups = min(weeks, default=(now, []))
    names = [endgame["tower"][g]["name"] for g in groups if g in endgame["tower"]]
    return (start, names) if names else None


def _week_groups(endgame: dict) -> list[dict]:
    """本期战争回响的各关；没有开放中的轮换时是空的。"""
    current = _current_week(endgame)
    return [endgame["tower"][g] for g in current[1]["groups"] if g in endgame["tower"]] if current else []


def _stage_groups(endgame: dict) -> list[dict]:
    groups = list(endgame.get("tower", {}).values())
    for series in endgame.get("monument", []):
        groups.extend(series["groups"])
    return groups


def _resolve(endgame: dict, query: str) -> tuple[str, object] | None:
    """按查询词找关卡组或丰碑：('group', 关卡组) | ('series', 丰碑) | ('candidates', [候选名字]) | None。"""
    q = normalize(query)
    if not q or len(q) > MAX_NAME:  # 几千字的一段话要算好几秒的拼音，这期间机器人什么也做不了
        return None
    entries = [(normalize(g["name"]), "group", g) for g in _stage_groups(endgame)]
    entries += [(normalize(s["name"]), "series", s) for s in endgame.get("monument", [])]
    exact = [e for e in entries if e[0] == q]
    if exact:
        return exact[0][1], exact[0][2]
    readings = to_pinyin(q)
    by_sound = [e for e in entries if readings & to_pinyin(e[0])]
    if len(by_sound) == 1:
        return by_sound[0][1], by_sound[0][2]
    prefix = [e for e in entries if e[0].startswith(q) or (len(q) >= 2 and q in e[0])]
    if len(prefix) == 1:
        return prefix[0][1], prefix[0][2]
    if 1 < len(prefix) <= 8:
        return "candidates", [e[2]["name"] for e in prefix]
    close = difflib.get_close_matches(q, [e[0] for e in entries], n=2, cutoff=0.6)
    if len(close) == 1:
        match = next(e for e in entries if e[0] == close[0])
        return match[1], match[2]
    return None


def _difficulty_words(endgame: dict) -> dict[str, str]:
    """成员能打的难度：各关现在有的，和它们别的说法。"""
    return DIFFICULTY_ALIASES | {stage["difficulty"]: stage["difficulty"] for group in _stage_groups(endgame) for stage in group["stages"]}


def _without_difficulty(text: str, endgame: dict) -> tuple[list[str], str | None]:
    """指令后面的文字拆成（别的词，难度）。"""
    words, known = text.split(), _difficulty_words(endgame)
    return [w for w in words if w not in known], next((known[w] for w in words if w in known), None)


def _words(text: str, endgame: dict) -> tuple[str, str | None, list[tuple[int, bool]]]:
    """从指令后面的文字里取出（名字，难度，序号）。序号按出现顺序，各带上是不是只写了数字（"2"，不是 "第2关"）。"""
    words, difficulty = _without_difficulty(text, endgame)
    numbers = [(int(m.group(1)), w.isdigit()) for w in words if (m := STAGE_NUMBER.match(w))]
    return "".join(w for w in words if not STAGE_NUMBER.match(w)), difficulty, numbers


def _numbered(series: dict) -> str:
    return "、".join(f"{g['no']}.{g['name']}" for g in series["groups"])


async def _foe_icons(groups: list[dict]) -> dict[str, str]:
    ids = sorted({foe["icon"] for g in groups for s in g["stages"] for foe in s["enemies"] if foe.get("icon")})
    uris = await asyncio.gather(*(wiki._cached_image(wiki_data.enemy_icon_url(i), f"{i}.png") for i in ids))
    return dict(zip(ids, uris))


def _terms() -> dict[str, str]:
    """战争回响里几样东西游戏现在的叫法。"""
    return wiki_data.TERMS | _endgame().get("terms", {})


async def _rich_css() -> None:
    """为接下来生成的页面准备游戏的叫法、文字颜色和术语图标（与图鉴卡片相同）。"""
    with contextlib.suppress(Exception):
        loaded = wiki._resolver()
        if loaded:
            stages.GAME_TERMS = _terms()
            stages.RICH_CSS = await wiki.rich_css(loaded[0])


async def _send_page(build: Callable[[], Awaitable[str]], fallback: str) -> None:
    """渲染并发送关卡页；`build` 返回其 HTML。画不出来、图没交上去时改发纯文本，指令到此为止。"""
    try:
        await _rich_css()
        image = await ef_theme.render_page(
            await build(), stages.WIDTH, height=300, template_path=wiki.DATA_DIR.as_uri(), cache=True,
        )
    except Exception as e:
        logger.warning(f"Stage page failed: {type(e).__name__}: {e}")
        await finish(fallback)
    try:
        await answer(image)
    except NotSent as e:
        if not e.picture:
            raise
        await finish(fallback)


_partners_cache: dict = {"key": None, "value": {}}
_echoes_cache: dict = {"key": None, "value": None}
_echo_lines: dict[int, dict] = {}  # 通关记录文件的每一行解析出来的样子：只有几个人更新时，别人的不用再解析
_reading, _counting = asyncio.Lock(), asyncio.Lock()  # 几个人同时要时，只读一遍、只算一遍


async def team_partners() -> dict[str, dict]:
    """群友已存通关记录中每个干员的队友（endfield_wiki 用于其卡片）。

    每晚采集完（配装只有采集时才写）、有人退出统计、图鉴认识了新干员时才重新算：卡片上写的是每天更新，
    有人发 /竞速更新 不用全部重来。
    """
    async with _counting:
        same = _one_person(wiki._resolver()[0]["operators"])
        written = (file.stat().st_mtime if file.exists() else 0 for file in (build_store.data_file, echo_store.optout_file))
        key = (frozenset(same.items()), *written)
        if _partners_cache["key"] != key:
            data, out = await _load_echoes(), echo_store.optout()
            # 退出统计的人不算进资料卡；共用的数据不能改，另建一份
            members = {owner: member for owner, member in data["members"].items() if owner not in out}
            _partners_cache.update(key=key, value=await asyncio.to_thread(partners, {"members": members}, same))
        return _partners_cache["value"]


def _one_person(operators: dict) -> dict[str, str]:
    """干员的编号 -> 算作哪个编号：同名的几个是同一位（管理员的男、女和公用条目），都算第一个。"""
    first: dict[str, str] = {}
    return {cid: first.setdefault(one["name"], cid) for cid, one in operators.items()}


async def _load_echoes() -> Mapping:
    """已存的通关记录，森空岛的 md5(charId) 已还原成游戏里的干员 id。

    竞速榜和队友搭配共用一份，文件或干员名单变了才重新读，只解析变了的行：整份几十 MB，全部解析在别的线程里要一秒左右。
    所以调用方绝不能改它：最外两层是只读的，更深的也不许改，要改先拷贝。
    采集要写文件，用 echo_store.load() 读新的。
    """
    operators = wiki._resolver()[0]["operators"]
    async with _reading:
        try:
            stat = echo_store.data_file.stat()
        except OSError:
            return _read_only({"members": {}})
        key = (stat.st_mtime_ns, stat.st_size, frozenset(operators))
        if _echoes_cache["key"] != key:
            data = await asyncio.to_thread(lambda: _with_game_ids(echo_store.load(_echo_lines), operators))
            _echoes_cache.update(key=key, value=_read_only(data))
        return _echoes_cache["value"]


def _with_game_ids(data: dict, operators: dict) -> dict:
    """把 data 里森空岛的 md5(charId) 原地换成游戏里的干员 id。"""
    by_hash = {hashlib.md5(cid.encode()).hexdigest(): cid for cid in operators}
    for member in data.get("members", {}).values():
        for record in member.get("records", {}).values():
            for char in record["team"]:
                char["id"] = by_hash.get(char["id"], char["id"])
    return data


def _read_only(data: dict) -> Mapping:
    """外层和成员表只读：换掉、删掉成员这类最容易犯的错直接报错。"""
    return MappingProxyType({**data, "members": MappingProxyType(data.get("members", {}))})


# ── 指令 ───────────────────────────────────────────────────────────────


def _rotation(endgame: dict) -> tuple[dict, dict, list[dict]] | None:
    """当前开放的轮换：（赛季，周，按游戏内顺序编号的关卡）。"""
    current = _current_week(endgame)
    if not current:
        return None
    season, week = current
    # 赛季时间可能先于关卡表发布，敌人页至少需要一关。
    known = (endgame["tower"][g] for g in week["groups"] if g in endgame["tower"])
    groups = [{**group, "no": n} for n, group in enumerate(known, 1)]
    return (season, week, groups) if groups else None


@command("敌人", "敌人属性", "敌人数值", "回响敌人", "丰碑敌人")
async def show_enemies(asked: Asked) -> None:
    endgame = _endgame()
    query, difficulty, numbers = _words(asked.text, endgame)
    monument = endgame.get("monument", [])
    query = query or {"回响敌人": "战争回响", "丰碑敌人": "影拓丰碑"}.get(asked.typed, "")
    if not query:
        await finish(ENEMY_USAGE)
    if query in LEADER_LIST_WORDS:
        await finish(_leader_list() if _leaders() else NO_LEADERS)
    if asked.typed == "敌人" and (leader := _leader(query)) and not _means_stage(leader, query, endgame):
        if leader[0] == "candidates":
            await finish(f"找到多个敌人：{'、'.join(leader[1])}\n请输入更完整的名字")
        entry = leader[1]

        async def build_leader() -> str:
            icon = await wiki._cached_image(wiki_data.enemy_icon_url(entry["id"]), f"{entry['id']}.png")
            return stages.leader_html(ef_theme, entry, icon, _version())

        await _send_page(build_leader, LEADER_NOT_DRAWN)
        return
    series, rest = None, numbers  # rest：选完关卡后剩下的序号，分级的关卡用来选级别
    if query in ROTATION_WORDS:
        current = _rotation(endgame)
        if not current:
            await finish(NO_ROTATION)
        season, week, groups = current
        title, scope = "机制与敌人 · <em>本期战争回响</em>", f"{season['name']} · {week['name'] or '轮换' + str(week['week'])}"
    elif query in MONUMENT_WORDS:
        series = next((s for s in monument if stages.live(s, time.time())), monument[0] if monument else None)
        if series is None:
            await finish(NO_MONUMENTS)
    else:
        found = _resolve(endgame, query.removesuffix("丰碑") or query)
        if not found:
            await finish(f"没有找到「{query}」\n\n{ENEMY_USAGE}")
        if found[0] == "candidates":
            await finish(f"找到多个关卡：{'、'.join(found[1])}\n请输入更完整的名字")
        if found[0] == "series":
            series = found[1]
        else:
            groups = [found[1]]
            title, scope = f"机制与敌人 · <em>{escape(found[1]['name'])}</em>", found[1].get("series") or "战争回响"
    if series is not None:
        number = numbers[0][0] if numbers else None
        if number and 1 <= number <= len(series["groups"]):
            groups, rest = [series["groups"][number - 1]], numbers[1:]
            title, scope = f"机制与敌人 · <em>{escape(groups[0]['name'])}</em>", series["name"]
        else:
            groups, rest = series["groups"], []
            title, scope = f"机制与敌人 · <em>{escape(series['name'])}</em>", f"影拓丰碑 · 共 {len(groups)} 关"
    if len(groups) == 1 and groups[0].get("tiered") and not difficulty and rest and rest[0][1] and 1 <= rest[0][0] <= len(groups[0]["stages"]):
        difficulty = groups[0]["stages"][rest[0][0] - 1]["difficulty"]  # 分级的关卡：后面的数字是第几级
    if difficulty and not any(s["difficulty"] == difficulty for g in groups for s in g["stages"]):
        difficulty = None
    chips = f"<span>{escape(scope)}</span><span>{escape(difficulty) if difficulty else '全部难度'}</span>"
    kicker = f"Arknights: Endfield · {groups[0]['mode']}"

    async def build() -> str:
        return stages.enemies_html(ef_theme, kicker, title, chips, groups, difficulty, await _foe_icons(groups), _version())

    await _send_page(build, ENEMIES_NOT_DRAWN)


@command("攻略统计", "战绩统计")
async def opt_out(asked: Asked, asker: MemberId) -> None:
    if asked.text not in ("退出", "加入"):
        await finish(OPT_USAGE)
    leaving = asked.text == "退出"
    await asyncio.to_thread(echo_store.set_optout, asker, leaving)
    await finish(LEFT if leaving else BACK, at_sender=True)


def _too_soon(asker: int) -> str:
    """刚更新过、刚失败过时该回的话；现在可以更新时是空的。"""
    wait = _retry_at.get(asker, 0) - time.monotonic()
    if wait > 0:
        return f"上次没有拉到你的战绩，请 {int(wait) + 1} 秒后再试"
    since = time.monotonic() - _refreshed.get(asker, -REFRESH_COOLDOWN)
    if since >= REFRESH_COOLDOWN:
        return ""
    if asker in _refreshing:
        return UPDATING
    ago = "刚刚" if since < 10 else f"{int(since)} 秒前" if since < 60 else f"{int(since // 60)} 分钟前"
    return f"你 {ago}已更新成功，成绩已在榜上；{int(REFRESH_COOLDOWN // 60)} 分钟内不用重复更新"


@command("竞速更新", "更新竞速")
async def refresh_mine(asker: MemberId, session: AsyncSession) -> None:
    if refusal := _too_soon(asker):
        await finish(refusal, at_sender=True)
    selected = await check_user_character(asker, asker, session, app_code="endfield")
    if selected is None:  # 原因已经发出
        return
    await session.close()  # 问森空岛的时候不占着数据库连接；两个对象已经读出来的照样能用
    _refreshing.add(asker)
    _refreshed[asker] = time.monotonic()
    try:
        outcome, before, after = await echo_store.refresh(asker)
    except Exception as e:
        logger.warning(f"Speed refresh failed: {type(e).__name__}")
        outcome, before, after = "failed", {}, {}
    finally:
        _refreshing.discard(asker)
    if outcome == "ok":
        _refreshed[asker] = time.monotonic()  # 冷却从更新完成时算起
        await finish(_what_changed(before, after), at_sender=True)
    _refreshed.pop(asker, None)  # 什么也没读：可以马上重试
    if outcome == "failed":  # 森空岛没回答：一分钟后可以再试（不是马上，免得一直失败的人不停地请求）
        _retry_at[asker] = time.monotonic() + RETRY_AFTER_FAILURE
    why = await gone_text(*selected) if outcome == "failed" else None
    await finish(why or NOT_UPDATED[outcome], at_sender=True)


def _what_changed(before: dict[str, dict], after: dict[str, dict]) -> str:
    """更新以后告诉他：几条记录、哪几关变快、新增几关。"""
    times = {key: (before[key].get("time"), record.get("time")) for key, record in after.items() if key in before}
    faster = [(key, old, new) for key, (old, new) in times.items() if None not in (old, new) and new < old]
    fresh = [key for key in after if key not in before]
    lines = [f"竞速记录已更新，共 {len(after)} 条通关记录，榜单已同步"]
    if faster:
        lines.append(f"{len(faster)} 关成绩变快：")
        lines += [f"{key.replace('|', ' ')}  {_fmt_time(old)} → {_fmt_time(new)}" for key, old, new in faster[:REFRESH_LISTED]]
        if len(faster) > REFRESH_LISTED:
            lines.append(f"……另有 {len(faster) - REFRESH_LISTED} 关")
    if fresh:
        lines.append(f"新增 {len(fresh)} 关通关记录")
    if not faster and not fresh:
        lines.append("没有比上次更快的成绩")
    return "\n".join(lines)


@command("攻略数据更新", owners_only=True)
async def collect_now() -> None:
    await answer(COLLECTING)
    stats = await echo_store.collect(build_store)
    await finish(f"收集完成：{stats}")


# ── 竞速榜 ─────────────────────────────────────────────────────────────


NAMELESS = "群友"  # 不知道名字的成员：绝不拿他的 openid 当名字显示


async def _member_pool(asked: Asked) -> tuple[set[int], dict[int, str], int | None]:
    """榜上可以有谁（在本群、现在绑着终末地角色、没有退出；私聊时只有发送者），他们显示的名字，和发送者是哪个成员。"""
    people = roster(asked)
    async with get_session() as session:
        members = await members_by_openid(session, {asked.sender.id, *(one.id for one in people)})
        if not members:
            return set(), {}, None
        query = (select(SkUser.owner_id).join(Character, Character.account_id == SkUser.id)
                 .where(Character.app_code == "endfield", SkUser.owner_id.in_(set(members.values()))))
        bound = set(await session.scalars(query))
    asker = members.get(asked.sender.id)
    names = names_here(people, members) if asked.in_group else {
        asker: asked.sender.name or bot.people.name_of(asked.sender.id)}
    names = {owner: name or NAMELESS for owner, name in names.items() if owner in bound}
    return names.keys() - echo_store.optout(), names, asker


def _fmt_time(seconds: int) -> str:
    return f"{seconds // 60}分{seconds % 60:02d}秒" if seconds >= 60 else f"{seconds}秒"


def _top_difficulty(group: dict) -> str:
    return group["stages"][-1]["difficulty"]


async def _icon(char_id: str) -> str:
    return await wiki._cached_image(wiki_data.char_icon_url(char_id), f"chr_{char_id}.png")


async def _team_icons(team: list[dict], operators: dict) -> str:
    cells = []
    for c in team:
        src = await _icon(c["id"]) if c["id"] in operators else ""
        img = f'<img src="{escape(src)}">' if src else '<i class="ph"></i>'
        cells.append(f'<span class="mini" title="{escape(operators.get(c["id"], {}).get("name", ""))}">{img}<em>{c["lv"]}·{c["pot"]}</em></span>')
    return "".join(cells)


BOARD_CSS = """
body { width: %dpx; padding: 20px; }
.ef-sec > h3 small { font-size: 16px; white-space: nowrap; }
.ef-tail .ln { font-size: 17px; }
.ef-foot { display: flow-root; font-size: 15px; }
.ef-foot .mark { float: right; }
td.rk .ef-rank { width: auto; min-width: 30px; padding: 0 4px; height: 30px; line-height: 28px; }
table { width: 100%%; table-layout: fixed; border-collapse: collapse; }
td { padding: 6px 10px; border-top: 1px solid var(--ef-line-2); font-size: 19px; vertical-align: middle; }
tr:first-child td { border-top: 0; }
tr.me td { background: rgba(255,225,0,.13); }
tr.me td:first-child { box-shadow: inset 5px 0 0 var(--ef-yellow); }
td.rk { width: 64px; text-align: center; }
td.nm { overflow: hidden; white-space: nowrap; text-overflow: ellipsis; }
td.tm { width: 166px; font: 700 24px/1.2 var(--ef-num); letter-spacing: .3px; white-space: nowrap; }
td.tm small { display: block; font-size: 16px; color: var(--ef-sub); font-weight: 500; letter-spacing: .5px; }
td:last-child { width: 316px; white-space: nowrap; text-align: center; }
.turn { display: flex; margin-top: 14px; border: 1px solid var(--ef-edge); background: var(--ef-panel); }
.turn div { display: grid; align-content: center; gap: 4px; padding: 10px 16px; border-left: 1px solid var(--ef-line); }
.turn div:first-child { border-left: 0; background: var(--ef-lit); color: var(--ef-yellow); }
.turn div:last-child { flex: 1; }
.turn small { font-size: 17px; font-weight: 700; color: var(--ef-sub); }
.turn p { display: flex; align-items: center; min-height: 42px; font-size: 22px; font-weight: 900; white-space: nowrap; }
.turn b { font: 700 36px/42px var(--ef-num); margin-right: 5px; }
.turn b ~ b { margin-left: 8px; }
.turn em { font-style: normal; font-size: 21px; line-height: 1.35; white-space: normal; }
.mini { display: inline-block; vertical-align: top; }
.mini + .mini { margin-left: 18px; }
.mini img, .mini .ph { display: block; width: 58px; height: 58px; object-fit: contain; background: var(--ef-well);
  border: 1px solid var(--ef-line); border-bottom: 2px solid var(--ef-edge); }
.mini em { display: block; font: 500 17px/22px var(--ef-num); color: var(--ef-sub); }
"""

BOARD_WIDTH = 860
BOARD_FOOT = "用时与阵容来自森空岛最佳记录，精确到秒；阵容数字为 等级·潜能。数据 00:05–00:40 更新，不常玩的人隔几天<br>不想上榜可发 /攻略统计 退出"


def _rank(n: int) -> str:
    return f'<span class="ef-rank{f" r{n}" if n <= 3 else ""}">{n}</span>'


async def _board_page(title: str, subtitle: str, body: str) -> bytes:
    html = (
        f'<!doctype html><html><head><meta charset="utf-8"><style>{ef_theme.css()}{BOARD_CSS % BOARD_WIDTH}</style></head><body class="ef">'
        + ef_theme.head("Endfield · Speed Ranking", title, subtitle)
        + body
        + ef_theme.foot(BOARD_FOOT)
        + "</body></html>"
    )
    return await ef_theme.render_page(html, BOARD_WIDTH, height=600, template_path=wiki.DATA_DIR.as_uri())


async def _speed_card(data, pool, names, group, difficulty, requester, limit) -> str:
    operators = wiki._resolver()[0]["operators"]
    ranking = speed_ranking(data, pool, f"{group['name']}|{difficulty}")
    number = f"第{group['no']}关 · " if group.get("no") else ""
    header = f'<h3>{number}{escape(group["name"])} · {difficulty}<small class="cjk">{len(ranking)} 人有用时记录</small></h3>'
    if not ranking:
        level = f" {difficulty} 难度" if difficulty in set(wiki_data.TIERS) else difficulty
        return f'<div class="ef-sec">{header}<div class="ef-empty">本群还没有这关{level}的用时记录</div></div>'
    shown = ranking[:limit]
    me = next((i for i, (owner, _) in enumerate(ranking, 1) if owner == requester), None)
    if me and me > limit:
        shown = shown + [ranking[me - 1]]
    rows, goal = [], _terms()["goal"]
    for owner, rec in shown:
        rank = next(i for i, (one, _) in enumerate(ranking, 1) if one == owner)
        when = datetime.fromtimestamp(rec["at"], CN).strftime("%m/%d") if rec["at"] else ""
        rows.append(
            f'<tr class="{"me" if owner == requester else ""}"><td class="rk">{_rank(rank)}</td><td class="nm">{escape(names.get(owner) or NAMELESS)}</td>'
            f'<td class="tm">{_fmt_time(rec["time"])}<small>{when}{f" · {escape(goal)}" if rec.get("plus") else ""}</small></td>'
            f"<td>{await _team_icons(rec['team'], operators)}</td></tr>"
        )
    return f'<div class="ef-sec">{header}<table>{"".join(rows)}</table></div>'


SPEED_TITLE = "**竞速榜**"
SPEED_STAGES = "**竞速榜** 点关卡名看它的完整排名"
SPEED_MENU = (
    "竞速榜 · 请选择要查询的榜单\n"
    "\n① 回响竞速（战争回响 · 最高难度）\n"
    "　/回响竞速 → 本周全部关卡\n"
    "　/回响竞速 关卡名 → 单关完整榜\n"
    "\n② 丰碑竞速（影拓丰碑 · 最高难度）\n"
    "　/丰碑竞速 → 选择要查的丰碑"
)


def _parse_board_args(text: str, endgame: dict) -> tuple[str, str | None]:
    words, difficulty = _without_difficulty(text, endgame)
    return "".join(words), difficulty


def _monument_buttons(endgame: dict) -> Rows:
    """每个丰碑一个按钮，按游戏内顺序：点一下看它的榜。

    不管游戏以后有多少丰碑都能放下：一条消息放不下的行接到下一条，
    超过三条消息就改用文字菜单（priestess/buttons.py）。
    """
    return rows_of([(series["name"], f"/丰碑竞速 {series['name']}") for series in endgame.get("monument", [])])


def _speed_buttons(endgame: dict) -> Rows:
    """/竞速榜 能去的榜单：本周战争回响榜，以及每个丰碑的榜。"""
    return [[("回响竞速 · 本周全部关卡", "/回响竞速")], *_monument_buttons(endgame)]


def _monument_menu(endgame: dict) -> str:
    lines = ["丰碑竞速 · 请选择要查的丰碑", ""]
    for series in endgame.get("monument", []):
        lines.append(f"【{series['name']}】{_numbered(series)}")
        lines.append(f"　→ /丰碑竞速 {series['name']}")
    lines += ["", "只看单关完整榜：/丰碑竞速 关卡名"]
    return "\n".join(lines)


def _same_board(endgame: dict, group: dict) -> list[dict]:
    """和这一关同在一张榜上的各关：整个丰碑，或本期的战争回响（以往的轮换没有榜，只有它自己）。"""
    boards = [_week_groups(endgame), *(series["groups"] for series in endgame.get("monument", []))]
    return next((board for board in boards if group in board), [group])


def _stage_buttons(board: list[dict], difficulty: str | None) -> Rows:
    """每关一个按钮，点了看它的完整排名。"""
    return rows_fit([
        (group["name"], " ".join(filter(None, (f"/{_speed_kind(group)}", group["name"], difficulty)))) for group in board
    ])


def _foes_button(groups: list[dict], difficulty: str | None) -> tuple[str, str]:
    """榜上这几关的机制和敌人。不用 /敌人：和领袖敌人同名的关卡，它会打开领袖的资料。"""
    first, kind = groups[0], "回响敌人" if groups[0]["mode"] == "战争回响" else "丰碑敌人"
    name = first["name"] if len(groups) == 1 else first.get("series")  # 本期战争回响是几关一起，后面不用写名字
    return "机制和敌人", " ".join(filter(None, (f"/{kind}", name, difficulty)))


def _turn(end: datetime, coming: tuple[datetime, list[str]] | None) -> str:
    """标题下面的一条：本期还剩多久，什么时候轮换，下期是哪几关（不是接着就开放的，写上日期）。"""
    left = end - datetime.now(CN)
    days, hours, minutes = (left.days, "天"), (left.seconds // 3600, "小时"), (left.seconds % 3600 // 60, "分")
    rest = (days, hours) if left.days else (hours, minutes) if hours[0] else (minutes,)
    cells = [("本期还剩", "".join(f"<b>{number}</b>{unit}" for number, unit in rest)), ("轮换时间", f"<b>{end:%m/%d %H:%M}</b>")]
    if coming:
        start, names = coming
        cells.append(("下期" if start == end else f"下期 {start:%m/%d %H:%M} 开放", f"<em>{escape('、'.join(names))}</em>"))
    return f'<div class="turn">{"".join(f"<div><small>{label}</small><p>{text}</p></div>" for label, text in cells)}</div>'


async def _send_speed(
    asked: Asked, groups: list[dict], difficulty: str | None, title: str, subtitle: str, above: str = "",
) -> None:
    try:
        pool, names, requester = await _member_pool(asked)
        data = await _load_echoes()
        limit = 20 if len(groups) == 1 else 5
        cards = []
        for g in groups:
            diff = difficulty if difficulty and any(s["difficulty"] == difficulty for s in g["stages"]) else _top_difficulty(g)
            cards.append(await _speed_card(data, pool, names, g, diff, requester, limit))
        image = await _board_page(title, subtitle, above + "".join(cards))
    except Exception as e:
        logger.warning(f"Speed board failed: {type(e).__name__}: {e}")
        await finish(BOARD_NOT_DRAWN)
    await answer(image)
    # 正在看单关时列同一张榜上的其他关：点过的菜单会撤回，不列的话想看下一关得重新发指令
    board = groups if len(groups) > 1 else [g for g in _same_board(_endgame(), groups[0]) if g != groups[0]]
    # 无文字兜底：结果页后面不另发消息，按钮发不出就算了
    await send_buttons(
        SPEED_STAGES if board else SPEED_TITLE,
        [*_stage_buttons(board, difficulty), [_foes_button(groups, difficulty)], [("更新我的记录", "/竞速更新"), ("其他榜单", "/竞速榜")]],
    )


def _speed_kind(group: dict) -> str:
    return "回响竞速" if group["mode"] == "战争回响" else "丰碑竞速"


def _single_title(group: dict) -> tuple[str, str]:
    series = f"【{escape(group['series'])}】" if group.get("series") else ""
    return f"{_speed_kind(group)} · <em>{escape(group['name'])}</em>", f"{series}本群群友最快通关用时排名"


@command("竞速榜")
async def speed_board(asked: Asked) -> None:
    endgame = _endgame()
    query, difficulty = _parse_board_args(asked.text, endgame)
    if not query:
        await send_buttons("**竞速榜** 请选择要查询的榜单", _speed_buttons(endgame), fallback=SPEED_MENU)
        return
    if query in ("回响", "战争回响", "回响竞速"):
        await finish(WHICH_ECHO_BOARD)
    if query in ("丰碑", "影拓丰碑", "丰碑竞速"):
        await _offer_monuments(endgame)
        return
    query = query.removesuffix("丰碑") or query
    found = _resolve(endgame, query)
    if found and found[0] == "group":
        await _send_speed(asked, [found[1]], difficulty, *_single_title(found[1]))
    elif found and found[0] == "series":
        await _send_monument_series(asked, found[1], difficulty)
    else:
        hint = f"找到多个关卡：{'、'.join(found[1])}" if found else f"没有找到「{query}」"
        await finish(hint + "\n\n" + SPEED_MENU)


@command("回响竞速", "战争回响竞速", "战争回响")
async def echo_speed(asked: Asked) -> None:
    endgame = _endgame()
    query, difficulty = _parse_board_args(asked.text, endgame)
    if not query:
        groups, coming = _week_groups(endgame), _coming(endgame)
        if not groups:
            later = "\n" + NEXT_ECHO.format(coming[0], "、".join(coming[1])) if coming else ""
            await finish(NO_ECHO_BOARD + later)
        await _send_speed(
            asked, groups, difficulty,
            "回响竞速 · <em>本周战争回响</em>", "本群群友最快通关用时（每关前 5 名，单关完整榜发 /回响竞速 关卡名）",
            _turn(_parse_time(_current_week(endgame)[1]["close"]), coming),
        )
        return
    found = _resolve(endgame, query)
    if found and found[0] == "group" and found[1]["mode"] == "战争回响":
        await _send_speed(asked, [found[1]], difficulty, *_single_title(found[1]))
    elif found and found[0] in ("group", "series"):
        await finish(f"「{found[1]['name']}」是影拓丰碑，请发 /丰碑竞速 {found[1]['name']}")
    else:
        hint = f"找到多个关卡：{'、'.join(found[1])}" if found else f"没有找到战争回响关卡「{query}」"
        await finish(hint + "\n用法：/回响竞速 关卡名；只发 /回响竞速 看本周的全部关卡")


async def _offer_monuments(endgame: dict) -> None:
    buttons = _monument_buttons(endgame)
    await send_buttons("**丰碑竞速** 请选择要查的丰碑", buttons, fallback=_monument_menu(endgame))


async def _send_monument_series(asked: Asked, series: dict, difficulty: str | None) -> None:
    await _send_speed(
        asked, series["groups"], difficulty,
        f"丰碑竞速 · <em>{escape(series['name'])}</em>", "本群群友最快通关用时（每关前 5 名，单关完整榜发 /丰碑竞速 关卡名）",
    )


@command("丰碑竞速", "影拓丰碑竞速", "影拓丰碑")
async def monument_speed(asked: Asked) -> None:
    endgame = _endgame()
    query, difficulty = _parse_board_args(asked.text, endgame)
    query = query.removesuffix("丰碑")
    if not query:
        await _offer_monuments(endgame)
        return
    found = _resolve(endgame, query)
    if found and found[0] == "series":
        await _send_monument_series(asked, found[1], difficulty)
    elif found and found[0] == "group" and found[1]["mode"] != "战争回响":
        await _send_speed(asked, [found[1]], difficulty, *_single_title(found[1]))
    elif found and found[0] == "group":
        await finish(f"「{found[1]['name']}」是战争回响关卡，请发 /回响竞速 {found[1]['name']}")
    else:
        hint = f"找到多个：{'、'.join(found[1])}" if found else f"没有找到丰碑「{query}」"
        await finish(hint + "\n\n" + _monument_menu(endgame))


# ── 定时采集 ───────────────────────────────────────────────────────────


BEHIND_THE_SYNC = 300  # 秒：采集在抽卡同步后面这么久，要用它刚读到的状态定谁不用读


@scheduler.scheduled_job("cron", hour=0, minute=5, timezone="Asia/Shanghai", id="endfield_guide_collect", misfire_grace_time=3600)
async def _collect_tonight() -> None:
    """每晚一趟，跟在抽卡同步后面：同步 00:05 开始，签到没完就等它完，这里也一样；两边按同样的顺序读人。
    森空岛的 token 在 00:20 一起失效，在那之前读完的不用再续；一点刚过的那几分钟，森空岛名片接口常超时（504）。"""
    while sign_under_way():
        await asyncio.sleep(10)
    await asyncio.sleep(BEHIND_THE_SYNC)
    await _collect()


async def _collect() -> None:
    """通关记录和干员配装一起采集，每人只刷新一次令牌。"""
    with contextlib.suppress(Exception):  # 开始、结束和失败的日志由 collect 自己记
        await echo_store.collect(build_store, gated=True)
    await _count_ahead()


async def _count_ahead() -> None:
    """先算好干员资料卡上的队友和配装统计：要三秒，不让重启后、采集后第一个看卡片的人等。"""
    try:
        await team_partners()
        await asyncio.to_thread(build_store.stats, echo_store.optout())
    except Exception as e:  # 看卡片时会再算一次
        logger.warning(f"Endfield stage guide: nothing counted ahead ({type(e).__name__})")


COUNT_DELAY = 15  # 启动后多少秒先算统计
FIRST_RUN_DELAY = 120  # 再过多少秒看要不要采集


@on_start
async def _first_collect() -> None:
    """启动后不久：先算好统计；还没有数据或数据按旧规则提取时采集一次。

    要不要采集到那时才看：以前格式的数据文件得整个解析，不该拖慢启动。
    新的采集完成前，现有（旧）数据继续给榜单使用。
    """

    async def run() -> None:
        await asyncio.sleep(COUNT_DELAY)
        await _count_ahead()
        await asyncio.sleep(FIRST_RUN_DELAY)
        if not (await asyncio.to_thread(echo_store.current) and await asyncio.to_thread(build_store.current)):
            await _collect()

    in_background(run(), "Endfield stage guide: the first look after the start")
