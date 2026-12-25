"""体检的结果怎么说给超级用户听，哪些结果才私聊。"""

from __future__ import annotations

from . import inactive, removing


def summary(result: dict) -> str:
    removed_accounts = result.get("invalid_accounts", 0) + result.get("empty_accounts", 0) + result.get("left_accounts", 0)
    verb = "已解除" if result["apply"] else "将会解除"
    lines = [
        f"森空岛账号体检{'' if result['apply'] else '（仅检查，未改动）'}",
        f"检查 {result.get('accounts', 0)} 个账号、{result.get('roles', 0)} 个角色，用时 {result['seconds']} 秒"
        + (f"；另外 {result['signed_in']} 个昨晚都签上了，没有再查" if result.get("signed_in") else ""),
        f"{verb} {removed_accounts} 个失效账号、{result.get('invalid_roles', 0)} 个失效角色"
        + (f"，清除 {result['erased_roles']} 个森空岛标着已删除或已封禁的角色（不留备份）" if result.get("erased_roles") else "")
        + (f"，清除 {result['erased_accounts']} 个没有任何有效角色的账号（不留备份）" if result.get("erased_accounts") else ""),
    ]
    lines += [f"· {reason} ×{count}" for reason, count in sorted(result["reasons"].items(), key=lambda kv: -kv[1])]
    if result.get("own_expired"):
        lines.append(f"其中有你自己的账号（登录过期）：{removing.BACKUP_DAYS} 天内重新扫码，抽卡记录会自动补回来。")
    skipped = result.get("network_skipped", 0) + result.get("errors", 0) + result.get("unclear_accounts", 0)
    if skipped:
        lines.append(f"因网络、接口报错或异常跳过 {skipped} 个账号（未改动，下次再查）")
    if result.get("groups_unchecked"):
        lines.append("没能查清谁还在群里或是好友：本次没有按「已退群」解除任何账号")
    held = sum(result.get(f"held_{stat}", 0) for stat in removing.CAPPED)
    if held:
        lines.append(f"超过本次上限先保留 {held} 个（见上面标着「先保留」的原因）：确认是真的就发 /森空岛体检 清理 不限")
    if result.get("away_members"):
        lines.append(f"疑似已离开（不在任何群、也不是好友）{result['away_members']} 人：已停定时任务，最早 {result['away_days_left']} 天后解除，期间露面就恢复")
    found, erased = result.get("inactive_found", 0), result.get("inactive_accounts", 0)
    if erased:
        lines.append(f"清除 {erased} 个角色都超过 {inactive.DAYS} 天没登录游戏的账号（不留备份）"
                     + (f"；另有 {found - erased} 个清除前再问时登录过、问不清或正忙，这次保留" if found > erased else ""))
    elif result.get("inactive_braked_unclear"):
        lines.append(f"角色都超过 {inactive.DAYS} 天没登录游戏的账号有 {result['inactive_braked']} 个，但这次森空岛问不清的太多，一个都没清，下次轮到时再看")
    elif result.get("inactive_braked"):
        lines.append(f"角色都超过 {inactive.DAYS} 天没登录游戏的账号有 {result['inactive_braked']} 个，超过本次上限，这次一个都没清；"
                     "确认是真的就发 /森空岛体检 清理 不限")
    elif found:
        lines.append(f"角色都超过 {inactive.DAYS} 天没登录游戏的账号 {found} 个：" + (
            "清除前再问时都登录过、问不清或正忙，这次都保留" if result["apply"] else "发送 /森空岛体检 清理 解绑并清除（不留备份）"))
    if result["apply"] and result["backup"]:
        lines.append(f"删除前已备份：backups/skland-health/{result['backup']}（含 {result['removed_gacha_records']} 条抽卡记录）")
    if result.get("backup_unverified"):
        lines.append("删完后核对这个备份没有通过（有读不出的行，或行数和删掉的对不上），请检查这个文件")
    if result.get("defaults_unchecked"):
        lines.append("删完后没能给失去角色的成员补默认角色（数据库报错），下次启动时会自动补上")
    if not result["apply"] and (removed_accounts or any(result.get(key) for key in ("invalid_roles", "erased_roles", "erased_accounts"))):
        lines.append("发送 /森空岛体检 清理 执行解除")
    return "\n".join(lines)


# 有删除、有超过上限先保留的，或者体检本身出了错，才私聊（errors 也要说：备份写不成时要删的都只记在这里）。
# 角色从绑定列表里消失按规则自己处理，一时连不上的下次轮到时再查，都不私聊。
DM_KEYS = ("invalid_accounts", "empty_accounts", "left_accounts", "invalid_roles", "erased_roles", "erased_accounts",
           "inactive_accounts", "inactive_found", "inactive_braked",
           *(f"held_{stat}" for stat in removing.CAPPED),
           "errors", "groups_unchecked", "backup_unverified", "defaults_unchecked")
