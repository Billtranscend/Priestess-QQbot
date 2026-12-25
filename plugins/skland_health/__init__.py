"""每天的森空岛绑定体检（04:00，Asia/Shanghai）。

每晚的签到已经把每个账号过了一遍：角色都签上了的，登录和角色就都是好的，被拒的从头算。所以每天只细查没签上的，
再加七分之一的人（每人一周一次，更新角色、看 14 天规则），见 all_accounts.py 的 _due_today。细查一个账号
（一个成员可以有多个）：
  1. 验证登录（请求绑定列表；过期时刷新 cred_token / 重新授权 cred）。森空岛明确说登录不能用了
     （绑定列表说 cred 失效、或续期本身也被拒得明白，授权又说登录已过期）-> 解绑该账号；续期只回了
     说不清的错误、授权说已过期 -> 满 strikes.DAYS 天都这样才解绑，中间登录正常一次就从头算；换 cred 那一步
     的报错永远不算过期。成员还绑着别的账号时，过期的这个也先留满 strikes.DAYS 天：这几天签到、更新角色
     和用到这个账号的指令会叫他重新扫码，一解绑就只会改用别的账号了。其他任何回答（API 繁忙时的错误码）都不算定论：这个账号先不动，等下一次运行；
  2. 按这次读到的绑定列表更新角色：加新角色、改昵称和等级。森空岛在列表里标着已删除或已封禁的角色，
     连同抽卡记录直接清除，不写备份；列表里根本没有了的已存角色照样保留，只在报告里列出（森空岛有时
     返回的列表不完整）；读不懂列表时这个账号这次不同步；
  3. 每个明日方舟 / 终末地角色是不是还能用：刚过去的那轮签到签上了的一定能用，别的用只读的签到状态查询探测。
     删一个角色要两个信号：它已不在这次的绑定列表里，而且探测被拒（隔 RECHECK_GAP 秒问两次；讲 token、登录、
     签名时间的错误码、没有错误码的回答都不算）。满 strikes.DAYS 天都这样才删；中间哪次只有一个信号或探测正常，
     就从头算。终末地绑定下的空记录（没有角色）不算角色，照旧当场移除；
  4. 只要还有任何一个角色能用或还留着，账号本身就保留：只有登录失效，或者它所有真实角色都到了该删的时候，
     才连同角色一起解绑。每种原因一次最多删 max(CAP_MIN, CAP_SHARE)，超过的这次保留、被拒的记录照样连续，
     下次或 /森空岛体检 清理 不限 时再删；
  0. 疑似已离开的成员（不在机器人任何一个群里，也不是机器人好友，见 plugins/skland_away.py）先停掉为他们
     跑的定时任务；满 AWAY_DAYS 天还是这样，在为他发出任何森空岛请求之前连同所有账号一起解绑，删之前再查一次。
     还没满的只查登录（过期的照样解绑），不同步、不探测角色。查不清谁离开时，这次谁都不按离开解绑；超级用户保留；
  4b. 14 天规则（inactive.py）：账号下每个明日方舟、终末地角色都超过 14 天没登录游戏（最近 14 天有官方抽卡的
     不用问），连同角色和全部抽卡记录清除，不写备份。所有账号查完再一起处理：清之前在账号锁里重新问一遍；
     多得不正常（超过本次上限，或问不清的太多）就这次一个都不清。超级用户名下的不算；
  5. 每次清理之后，某个游戏里仍有角色、却没有默认角色的成员，重新给他一个默认角色（森空岛自己有默认角色
     就用它，否则用最早的角色）。启动时也会做同样的修复。默认角色被拒了、还没满天数的，同一个登录下
     又有那款游戏的好角色时，也先换成好的：不然这几天里他的指令都查不成；
网络失败从不被当作失效：试 3 次后，这次运行就跳过该账号。
每删一个账号或角色，提交之前先把删掉的行追加进这次运行的 backups/skland-health/<UTC 时间>.jsonl（一行一次删除，
带上这次删除的原因和登录时森空岛每一步的回答，权限 0600，见 backup.py），保留 BACKUP_DAYS 天。这期间角色又绑回来，
它的抽卡记录自动补回去（returning.py）；整行写回数据库用 deploy/restore_health_backup.py。
森空岛标着删除或封禁的角色、14 天规则清掉的账号直接清除，不写备份。
解绑整个账号时拿着账号锁、先重读一次凭证：成员正在绑定，或检查期间重新扫码换了登录，这次不删。

/森空岛体检             （超级用户）试运行，把全部账号查一遍，报告会移除什么
/森空岛体检 清理        （超级用户）运行并移除
/森空岛体检 清理 不限   （超级用户）同上，不设每种原因的上限

每天的结果写进日志，出了问题才私聊超级用户（report.py 的 DM_KEYS）；解绑了他自己登录过期的账号也算，报告里单独说一句。
每晚的签到在 plugins/skland/nightly/。

    all_accounts.py  一次体检：挑出要查的账号，检查一遍，最后收尾
    one_account.py   检查一个账号，按规则删或留
    probing.py       森空岛的列表里还有没有这个角色，探测通不通；按列表同步
    strikes.py       被拒的记录，满几天才算数
    inactive.py      14 天规则
    removing.py      删之前先备份，每种原因最多删几个
    returning.py     清掉的角色又绑回来，补回它的抽卡记录
    backup.py        备份文件本身（只用标准库，恢复脚本按路径加载它）
    report.py        结果怎么说
"""

from __future__ import annotations

from plugins import skland_auto_gacha as auto_gacha
from plugins import skland_roles
from plugins.shared import tell_superusers
from priestess import Asked, answer, command, finish, logger
from priestess.app import on_start, scheduler
from priestess.database import get_session

from .all_accounts import lock, run
from .report import DM_KEYS, summary
from .returning import give_back

USAGE = "用法：/森空岛体检（只检查）、/森空岛体检 清理、/森空岛体检 清理 不限（不设上限）"
RUNNING = "体检正在进行中，请稍后再试"
BEGINS = "开始检查全部森空岛账号，约需几分钟…"


auto_gacha.fillers.append(give_back)


@scheduler.scheduled_job("cron", hour=4, minute=0, timezone="Asia/Shanghai", id="skland_health", misfire_grace_time=3600)
async def _daily() -> None:
    try:
        result = await run(apply=True, everyone=False)
    except Exception as e:  # run 已经记了日志；不发异常文字（数据库报错会带上参数）
        await tell_superusers(f"森空岛体检这次没有跑完（{type(e).__name__}），详情看日志", "Skland health check")
        return
    if not any(result.get(key) for key in DM_KEYS):
        return
    await tell_superusers(summary(result), "Skland health check")


@on_start
async def _repair_defaults() -> None:
    try:
        async with get_session() as session:
            fixed = await skland_roles.ensure_defaults(session)
            await session.commit()
        if fixed:
            logger.info(f"Skland health check: default role set for {fixed} member/game pairs that had none")
    except Exception as e:
        logger.warning(f"Skland health check: default roles not verified ({type(e).__name__})")


def _mode(text: str) -> tuple[bool, bool] | None:
    """指令后面的文字 -> （清理，不设上限）；别的写法为 None。"""
    return {(): (False, False), ("清理",): (True, False), ("清理", "不限"): (True, True)}.get(tuple(text.split()))


@command("森空岛体检", owners_only=True)
async def checkup(asked: Asked) -> None:
    if (mode := _mode(asked.text)) is None:
        await finish(USAGE)
    apply, unlimited = mode
    if lock.locked():
        await finish(RUNNING)
    await answer(BEGINS)
    await finish(summary(await run(apply, unlimited)))
