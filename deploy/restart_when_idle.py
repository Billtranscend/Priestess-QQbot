"""只在没有指令正在处理时重启 nonebot.service。

    .venv/bin/python deploy/restart_when_idle.py [max_wait_seconds]

读取服务本次启动以来的日志，把每条 "Event will be handled by Matcher(...)" 和该 matcher 的
"running complete" / "failed" 行配对。只比较总数不够：无关的多余 "complete" 行可能掩盖一个
仍在运行的处理器，这时重启会截断它的回复。终局通关数据和配装采集（每晚 01:00，以及启动后的补采集）、卫戍榜统计（每天 10:30 约 7 分钟，
以及启动后的补统计）、森空岛体检（每周一 04:00，以及 /森空岛体检）和发到各群的通知开始了还没结束时也会等待；
夜间森空岛签到（北京时间 00:05 一轮签完两款游戏）从 00:00 到 00:50 同样等待，除非当晚两份签到结果都已在 00:05 之后写入：定时任务不留
matcher 日志，只看 matcher 日志会在签到中途重启；00:05 之前那几分钟也等，因为跨过 00:05 才起来的话，当晚的签到任务就错过了。
零点前的 token 预刷新（最早 23:30，按账号数晚一些开始）也不留日志，中途重启当晚就不再预刷新：23:29:30 到零点一律等待。
其他定时任务（抽卡同步、战争回响、练度汇总、备份、图片补缺、小黑盒续登录、早上的活动通知、资源更新、卫戍榜统计、周一体检）
各有一段保护时段（JOB_WINDOWS），这段时间里同样等待。
连续两次检查空闲后重启，否则超时放弃。
"""

from __future__ import annotations

import re
import subprocess
import sys
import time
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

SERVICE = "nonebot.service"
BEIJING = timezone(timedelta(hours=8))
SIGN_WINDOW = ((0, 0), (0, 50))  # 北京时间：这段时间里签到没完成就不重启
WARM_FROM = (23, 29, 30)  # 重启需要约 20 秒，给 23:30 的预刷新留出半分钟
SIGN_AT = (0, 5)  # 00:05 开始一轮签两款游戏（plugins/skland_health 的 run_daily_sign）：这之后写入的结果才算当晚的
# 签到结果的文件夹和文件名在 plugins/skland 的 config.py、services/sign.py
SIGN_RESULTS = [Path(__file__).resolve().parents[1] / "cache" / "nonebot_plugin_skland" / name
                for name in ("sign_result.json", "endfield_sign_result.json")]
# 北京时间 [起, 止)，按实测起止加余量；起点比任务早一分钟，因为重启要约 20 秒。第三项是星期（0 为周一），None 为每天。
JOB_WINDOWS = (
    ((0, 29), (0, 50), None, "nightly gacha sync (00:30)"),
    ((1, 7), (1, 20), None, "War Echoes collection and board recount (01:08, 01:15)"),
    ((2, 9), (2, 15), None, "Arknights operator stats (02:10)"),
    ((3, 49), (3, 55), None, "daily backup (03:50)"),
    ((3, 59), (4, 20), 0, "weekly Skland health check (Mon 04:00)"),
    ((4, 39), (4, 47), None, "image refill and Heybox clean-up (04:40, 04:45)"),
    ((6, 9), (6, 12), None, "Heybox login renewal (06:10)"),
    ((7, 59), (8, 5), None, "calendar notices held over the night (08:00)"),
    ((8, 59), (9, 2), None, "game data update (09:00)"),
    ((10, 29), (10, 40), None, "stronghold board count (10:30)"),
    ((18, 9), (18, 12), None, "Heybox login renewal (18:10)"),
)
STARTED = re.compile(r"Event will be handled by (Matcher\(.*?\))\s*$")
# "running is cancelled"：运行预处理器拒绝了这条指令（例如绑定检查）。
# 通关数据和配装采集（plugins/endfield_guide/echoes.py 的 collect）：开始记 started，之后有进度行，结束记 collected 或 failed。
COLLECTION_STARTS = ("War Echoes collection started", "War Echoes collection progress")
COLLECTION_ENDS = ("War Echoes clears collected", "War Echoes collection failed")
FINISHED = re.compile(r"(?:Running )?(Matcher\(.*?\)) (?:running complete|running is cancelled|failed\.?)\s*$")
# 卫戍榜统计：排定（启动后先等一分钟）或开始时记一行，结束时记上榜人数或失败（plugins/arknights_garrison 的 collect）。
BOARD_COUNT_STARTS = re.compile(r"Arknights stronghold board: count (?:scheduled|started)")
BOARD_COUNT_ENDS = re.compile(r"Arknights stronghold board: (?:\d+ on the board of \d+ members|count failed)")
# 森空岛体检（plugins/skland_health 的 run）：开始记 started，结束记结果（"{'apply': …"）或 failed。
HEALTH_STARTS = re.compile(r"Skland health check: started")
HEALTH_ENDS = re.compile(r"Skland health check: (?:\{'apply'|failed)")
# 活动开启、资料库更新的通知（plugins/group_notice.py）：发之前就记成发过了，这时停掉，还没收到的群就收不到了。
NOTICE_STARTS, NOTICE_ENDS = "Group notice: sending", "Group notice: finished"


def journal() -> list[str]:
    """现在这个进程自己的日志。启动时间只精确到秒：上一个进程在重启那一秒里开始的指令不会再有结束行，
    算进来就会一直显示“忙”，所以只取现在的主进程写的行。"""
    shown = subprocess.run(
        ["systemctl", "show", SERVICE, "-p", "ActiveEnterTimestamp", "-p", "MainPID"], capture_output=True, text=True, check=True
    ).stdout
    unit = dict(row.split("=", 1) for row in shown.splitlines() if "=" in row)
    out = subprocess.run(
        ["sudo", "-n", "journalctl", "-u", SERVICE, f"_PID={unit['MainPID']}", "--since", unit["ActiveEnterTimestamp"],
         "--no-pager", "-o", "cat"], capture_output=True, text=True, check=True
    ).stdout
    return out.splitlines()


def busy(lines: list[str]) -> list[str]:
    running: Counter[str] = Counter()
    collecting = counting = checking = False
    notices = 0
    for line in lines:
        if match := STARTED.search(line):
            running[match.group(1)] += 1
        elif match := FINISHED.search(line):
            if running[match.group(1)] > 0:
                running[match.group(1)] -= 1
        elif any(start in line for start in COLLECTION_STARTS):
            collecting = True
        elif any(end in line for end in COLLECTION_ENDS):
            collecting = False
        elif BOARD_COUNT_STARTS.search(line):
            counting = True
        elif BOARD_COUNT_ENDS.search(line):
            counting = False
        elif HEALTH_STARTS.search(line):
            checking = True
        elif HEALTH_ENDS.search(line):
            checking = False
        elif NOTICE_STARTS in line:
            notices += 1
        elif NOTICE_ENDS in line:
            notices -= 1
    reasons = [f"{name} x{count}" for name, count in running.items() if count > 0]
    if collecting:
        reasons.append("endgame clear collection in progress")
    if counting:
        reasons.append("Arknights stronghold board count in progress")
    if checking:
        reasons.append("Skland health check in progress")
    if notices > 0:
        reasons.append("notice on its way to the groups")
    return reasons


def in_sign_window(now: datetime | None = None) -> bool:
    """处于夜间签到时段内，且签到尚未完成（两份结果文件都在 SIGN_AT 之后写入才算完成）。"""
    now = (now or datetime.now(BEIJING)).astimezone(BEIJING)
    (h0, m0), (h1, m1) = SIGN_WINDOW
    if not (now.replace(hour=h0, minute=m0, second=0, microsecond=0) <= now < now.replace(hour=h1, minute=m1, second=0, microsecond=0)):
        return False
    started = now.replace(hour=SIGN_AT[0], minute=SIGN_AT[1], second=0, microsecond=0).timestamp()
    return not all(p.exists() and p.stat().st_mtime >= started for p in SIGN_RESULTS)


def in_warm_window(now: datetime | None = None) -> bool:
    """处于零点前的 token 预刷新时段（零点之后归 in_sign_window 管）。"""
    now = (now or datetime.now(BEIJING)).astimezone(BEIJING)
    return (now.hour, now.minute, now.second) >= WARM_FROM


def job_window(now: datetime | None = None) -> str | None:
    """现在处于哪个定时任务的保护时段；都不在时为 None。"""
    now = (now or datetime.now(BEIJING)).astimezone(BEIJING)
    for (h0, m0), (h1, m1), weekday, job in JOB_WINDOWS:
        if (weekday is None or now.weekday() == weekday) and (h0, m0) <= (now.hour, now.minute) < (h1, m1):
            return f"{job}, {h0:02d}:{m0:02d}-{h1:02d}:{m1:02d} Beijing"
    return None


def window_reasons() -> list[str]:
    """各段保护时段共用同一个时间，避免几次判断恰好跨过零点。"""
    now = datetime.now(BEIJING)
    if in_warm_window(now):
        return ["token warm-up before the nightly sign (23:30-00:00 Beijing)"]
    if in_sign_window(now):
        return ["nightly Skland sign (00:00-00:50 Beijing) not finished"]
    if job := job_window(now):
        return [job]
    return []


def main() -> int:
    deadline = time.time() + (float(sys.argv[1]) if len(sys.argv) > 1 else 180)
    idle_checks = 0
    while time.time() < deadline:
        reasons = window_reasons() or busy(journal())
        if not reasons and idle_checks:
            reasons = window_reasons()  # 读完整份日志时也可能跨进保护时段
        if reasons:
            idle_checks = 0
            print("busy:", "; ".join(r[-70:] for r in reasons), flush=True)
            time.sleep(3)
            continue
        idle_checks += 1
        if idle_checks >= 2:
            subprocess.run(["sudo", "-n", "systemctl", "restart", SERVICE], check=True)
            print("restarted at", time.strftime("%H:%M:%S", time.gmtime()), "UTC", flush=True)
            return 0
        time.sleep(1.5)
    print("gave up: still busy", flush=True)
    return 1


if __name__ == "__main__":
    sys.exit(main())
