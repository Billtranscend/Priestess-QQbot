"""自己的森空岛层：请求、登录、限速、凭证刷新，以及账号、绑定、签到和角色。接口出问题就在这里改。

    api/          发请求（SklandAPI、SklandLoginAPI），重试和限速写在每个方法上
    schemas/      接口的回答，一个接口一个文件，按类型读
    services/     凭证刷新，账号和角色的同步、绑定、签到，抽卡记录的分组和统计
    commands/     角色列表、切换默认角色、签到（绑定和解绑在 plugins/skland_bind_sign）
    model.py      数据表，db_handler.py 查它们，migrations/ 建它们
    render.py     用 templates/ 里的模板画的图
    replies.py    各指令共用的几句回答：没绑定、接口报错、选角色
    next_steps.py 回复里提到下一步指令时加按钮
    pace.py       签到和预刷新的限速，被防火墙拦住时的停顿和收手
    errors.py     请求和账号操作的各种错误
    config.py     数据和图片放在哪里
"""

from __future__ import annotations

from nonebot import require
from nonebot.plugin import PluginMetadata

for _name in ("nonebot_plugin_localstore", "nonebot_plugin_orm", "nonebot_plugin_user", "nonebot_plugin_alconna",
              "nonebot_plugin_htmlrender", "nonebot_plugin_apscheduler"):
    require(_name)

from . import commands as commands  # noqa: E402
from . import next_steps as next_steps  # noqa: E402

__plugin_meta__ = PluginMetadata(
    name="Skland",
    description="森空岛的请求、登录、账号、签到和角色。",
    usage="/skl角色、/skl角色更新、/skl切换方舟角色 序号、/skl切换终末地角色 序号；/zmd签到、/mrfz签到、/签到详情；"
          "超级用户：/全体签到、/全体签到详情、/skl全体角色更新。",
    type="application",
)
