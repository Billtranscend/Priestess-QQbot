"""不重启机器人，立即为本部署渲染 /skl帮助 图片。

只要 plugins/skl_help/help.html 或影响它的设置（.env 里的 HELP_BOT_NAME）有变化，
机器人启动时会自己重新渲染，/skl帮助 每次请求时读取这张图；这个脚本用来立刻看到 help.html 的改动效果。

    .venv/bin/python deploy/render_skl_help.py            # 机器人发送的那张图
    .venv/bin/python deploy/render_skl_help.py out.webp   # 另存一份，不动机器人的图

浏览器和机器人用的是同一个：设了 PLAYWRIGHT_BROWSERS_PATH 就用它，否则用装在 data/browsers 里的，
那里没有就用 Playwright 默认位置的 Chromium。
"""

import importlib.util
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
output = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else None
os.chdir(ROOT)  # .env 从工作目录读
sys.path.insert(0, str(ROOT))

# 按路径加载：导入插件包会把整个机器人的指令都登记一遍
spec = importlib.util.spec_from_file_location("skl_help_render", ROOT / "plugins" / "skl_help" / "render.py")
render = importlib.util.module_from_spec(spec)
spec.loader.exec_module(render)

options = render.settings()
target = render.render(render.page(**options), output)
print(f"{target} {target.stat().st_size // 1024} KB (name {options['name']})")
