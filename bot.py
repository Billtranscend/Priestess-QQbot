"""机器人从这里启动：.venv/bin/python bot.py"""

from pathlib import Path

from plugins.shared import share_default_ssl
from priestess import app

# 按这个次序加载，启动时的准备也按这个次序做
PLUGINS = [
    "plugins.members",  # 最先：换上新版本后第一次启动，它把旧文件收拾好，别的才能开始读
    "plugins.group_check",
    "plugins.browser",
    "plugins.skland",
    "plugins.endfield_wiki",
    "plugins.arknights_wiki",
    "plugins.skland_ef_pools",
    "plugins.skland_resource_resilience",
    "plugins.skland_ark_assets",
    "plugins.skland_ef_theme",
    "plugins.skland_auto_gacha",
    "plugins.skland_ark_gacha",
    "plugins.skland_bind_sign",
    "plugins.skl_help",
    "plugins.friend_welcome",
    "plugins.skland_gacha_rank",
    "plugins.endfield_roster",
    "plugins.arknights_roster",
    "plugins.arknights_recruit",
    "plugins.arknights_garrison",
    "plugins.skland_sanity",
    "plugins.endfield_guide",
    "plugins.weekly_report",
    "plugins.my_year",
    "plugins.game_calendar",
    "plugins.bans",
    "plugins.skland_health",
    "plugins.heybox_import",
]
# 只保存在本机的插件：local_plugins/ 下的每个包（这个文件夹不在仓库里）
PLUGINS += [f"local_plugins.{file.parent.name}" for file in sorted(Path(__file__).with_name("local_plugins").glob("*/__init__.py"))]

if __name__ == "__main__":
    share_default_ssl()
    app.run(PLUGINS)
