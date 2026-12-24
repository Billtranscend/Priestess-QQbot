"""绑定之后排的抽卡同步：记下在哪里绑定的，两款游戏都有了结果时，在那里用一条消息告诉成员。

结果出来之前，这两款游戏的抽卡记录指令回答“请稍等”（still_syncing）。
"""

from __future__ import annotations

import json
import sqlite3
import time

import nonebot_plugin_localstore as store
from nonebot import logger
from nonebot.adapters.onebot.v11 import Bot, GroupMessageEvent, MessageEvent, MessageSegment
from nonebot.matcher import current_event

from plugins import shared
from plugins import skland_ark_gacha as ark_gacha
from plugins import skland_auto_gacha as auto_gacha
from plugins.shared import first_bot, write_json

SYNC_BUSY = "正在自动拉取你的抽卡记录，完成后我会{where}通知你，请收到通知后再查看"
HEYBOX_HINT = "\n" + shared.HEYBOX_HINT
GAMES = {"ef": ("终末地", "/zmd抽卡记录"), "ark": ("明日方舟", "/mrfz抽卡记录")}  # 绑定后排队同步的游戏：名称、查看记录的指令
QUEUES = {"ef": auto_gacha, "ark": ark_gacha}
SYNCED = {"first": "抽卡记录拉取完成：", "add": "新账号的抽卡记录已同步：", "renew": "抽卡记录已重新同步："}
PENDING_FILE = store.get_plugin_data_file("pending.json")
PENDING_TTL = 3 * 3600  # 队列重试约 35 分钟后放弃；比这更旧的都已失效

# 成员绑定时发的那条消息（只在内存里，重启后就没了）。同步结果在后台报告，这时没有“正在回答谁”：
# 官方机器人在不允许主动发言的群里只能发回复，而回复要挂在被回答成员自己近几分钟的消息上。
# 报告时把这条消息设为当前事件，桥接就会把通知作为对它的回复发出。
_asked: dict[int, tuple[object, float]] = {}


def _load_pending() -> dict[str, dict]:
    try:
        data = json.loads(PENDING_FILE.read_text("utf-8"))
        return {uid: entry for uid, entry in data.items() if time.time() - entry.get("ts", 0) < PENDING_TTL}
    except (OSError, ValueError, AttributeError, TypeError):  # 内容不是预期的样子也当没有
        return {}


def _save_pending(pending: dict[str, dict]) -> None:
    PENDING_FILE.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    write_json(PENDING_FILE, pending)


def remember_chat(owner_id: int, event: MessageEvent, *, private: bool, kind: str) -> None:
    """记下绑定是在哪里进行的，好在那里报告同步结果。private：群里的指令私聊回答的，先私聊报告，发不出去再回到群里。"""
    now = time.time()
    for owner, (_, at) in list(_asked.items()):
        if now - at > PENDING_TTL:
            del _asked[owner]
    _asked[owner_id] = (event, now)
    pending = _load_pending()
    pending[str(owner_id)] = {
        "qq": event.get_user_id(),
        "group_id": event.group_id if isinstance(event, GroupMessageEvent) else None,
        "private": private,
        "ts": now,
        "kind": kind,
    }
    _save_pending(pending)


def report_in_group(owner_id: int) -> None:
    """本该私聊的回复退回了群里：同步结果也在群里报告，和回复里说的“在这里”一致。"""
    pending = _load_pending()
    if (entry := pending.get(str(owner_id))) is not None and entry.get("private"):
        entry["private"] = False
        _save_pending(pending)


def forget_chat(owner_id: int) -> None:
    _asked.pop(owner_id, None)
    pending = _load_pending()
    if pending.pop(str(owner_id), None) is not None:
        _save_pending(pending)


def expect(owner_id: int, games: list[str]) -> None:
    """记下要等哪几个游戏的同步结果（GAMES 的键）；一个也没排上，就不会有报告。"""
    pending = _load_pending()
    if str(owner_id) not in pending:
        return
    if games:
        pending[str(owner_id)]["results"] = dict.fromkeys(games)
    else:
        pending.pop(str(owner_id))
    _save_pending(pending)


def still_syncing(owner_id: int, game: str) -> str:
    """绑定后的同步还没有结果时，抽卡记录指令该回的话；可以看了时是空串。只管已经告诉成员要等的同步。"""
    entry = _load_pending().get(str(owner_id))
    if entry is None or not _queued(game, owner_id):
        return ""
    privately = entry.get("private") or not entry.get("group_id")  # 和报告的地方一致
    return SYNC_BUSY.format(where="私聊" if privately else "在这里")


def _queued(game: str, owner_id: int, *, retries: bool = False) -> bool:
    """绑定时排的同步还没结束（见 bind_sync_pending）。队列读不了时当作结束了：让他看，也照常报告。"""
    try:
        return QUEUES[game].bind_sync_pending(owner_id, retries=retries)
    except (sqlite3.Error, OSError) as e:
        logger.warning(f"Skland binding: gacha queue not read ({type(e).__name__})")
        return False


def _rank_opted_out(qq: str, owner_id: int) -> set[str]:
    """退出了欧非榜的游戏（GAMES 的键），按号码或按人（o<成员 id>）退出的都算；名单读不了时当作都退出了（不说加入）。"""
    try:
        from plugins import skland_gacha_rank as rank

        marks = {qq, f"o{owner_id}"}
        boards = {"ef": rank.ENDFIELD, "ark": rank.ARKNIGHTS}
        return {game for game, board in boards.items() if marks & rank._load_optout(board)}
    except Exception:
        return set(GAMES)


def _sync_report(kind: str, results: dict[str, list], opted_out: set[str] = frozenset()) -> str | None:
    """绑定后排的抽卡同步都结束了，在成员绑定的地方说的话；None：没什么值得说的。

    results：游戏 -> [状态, 新增条数]；opted_out：成员退出了欧非榜的游戏，不说加入了统计名单。
    """
    shown, parts, failed = [], [], []
    for game, (status, records) in results.items():
        name, command = GAMES[game]
        if status == "failed":
            failed.append(f"{command}更新")
            parts.append(f"{name}拉取失败（可稍后发送 {command}更新 重试）")
        elif status in ("success", "partial"):  # 其他状态：没有这个游戏的角色、没有 token、期间已解绑或重新绑定
            shown.append(command)
            if not records:
                part = f"{name}暂时没有查到记录" if kind == "first" else f"{name}没有新增记录"
            else:
                part = f"{name} {records} 条" if kind == "first" else f"{name}新增 {records} 条"
            notes = [f"有角色拉取失败，可稍后发送 {command}更新 重试"] if status == "partial" else []
            if kind == "first" and records and game not in opted_out:
                notes.append("现已加入欧非榜统计名单")
            parts.append(part + (f"（{'；'.join(notes)}）" if notes else ""))
    if not shown:
        return f"抽卡记录拉取失败，可稍后发送 {' 或 '.join(failed)} 重试" if failed else None
    text = SYNCED[kind] + "；".join(parts)
    if kind == "add":
        text += f"。{' 和 '.join(shown)} 看的是默认角色，看其他角色请加 角色序号，如 {shown[0]} 角色2（序号见 /skl角色）"
    elif kind == "renew":
        text += f"，现在可以发 {' 或 '.join(shown)} 查看"
    else:  # 首次绑定：告诉成员更早的记录怎么补
        text += HEYBOX_HINT
    return text


async def _on_synced(game: str, owner_id: int, status: str, records: int, final: bool) -> None:
    if not final:  # 失败但还会重试：继续等
        return
    pending = _load_pending()
    entry = pending.get(str(owner_id))
    if entry is None:
        return
    results = entry.get("results") or {}
    if game not in results or results[game] is not None:  # 绑定时没有为这个游戏排同步，或者已经有了结果
        return
    pulled = entry.setdefault("pulled", {})
    if _queued(game, owner_id, retries=True):  # 手动更新只拉了一个角色：条数先记着，等排队的那次拉完全部角色再报告
        pulled[game] = pulled.get(game, 0) + records
        _save_pending(pending)
        return
    results[game] = [status, records + pulled.get(game, 0)]
    if None in results.values():  # 另一个游戏还没结束
        _save_pending(pending)
        return
    pending.pop(str(owner_id))
    _save_pending(pending)
    text = _sync_report(entry.get("kind") or "first", results, _rank_opted_out(entry["qq"], owner_id))
    asked = _asked.pop(owner_id, (None, 0.0))[0]
    bot = first_bot()
    if text is None or bot is None:
        return
    token = current_event.set(asked) if asked is not None else None  # 作为对绑定那条消息的回复发出（见 _asked）
    try:
        await _deliver(bot, entry, text)
    finally:
        if token is not None:
            current_event.reset(token)


async def _deliver(bot: Bot, entry: dict, text: str) -> None:
    group_id = entry.get("group_id")
    if not group_id or entry.get("private"):
        try:
            await bot.send_private_msg(user_id=int(entry["qq"]), message=text)
            return
        except Exception as e:
            if not group_id:
                raise
            logger.info(f"Skland binding: pull report not delivered privately ({type(e).__name__}), sent to the group")
    await bot.send_group_msg(group_id=int(group_id), message=MessageSegment.at(entry["qq"]) + " " + text)


async def _on_ef_synced(owner_id: int, status: str, records: int, final: bool) -> None:
    await _on_synced("ef", owner_id, status, records, final)


async def _on_ark_synced(owner_id: int, status: str, records: int, final: bool) -> None:
    await _on_synced("ark", owner_id, status, records, final)


auto_gacha.sync_listeners.append(_on_ef_synced)
ark_gacha.sync_listeners.append(_on_ark_synced)
