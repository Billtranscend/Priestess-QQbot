"""另存 /skl帮助 预览图，方便看排版、试 Chromium。预览不含本机插件添加的指令。

    .venv/bin/python deploy/render_skl_help.py out.webp

正式图由机器人在启动和取图时按需重画。浏览器的查找位置和正式出图相同。
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="预览图的保存路径")
    output = parser.parse_args().output.resolve()
    os.chdir(ROOT)  # 输出路径相对调用目录，设置和浏览器缓存相对项目根目录
    sys.path.insert(0, str(ROOT))

    from plugins import browser
    from plugins.skl_help import render

    if output in (render.IMAGE.resolve(), render.STAMP.resolve()):
        parser.error("预览不能覆盖正式帮助图或指纹")
    try:
        page = render.page(name=render.settings()["name"])
        await render.render(page, output)
    finally:
        await browser._close()  # 独立脚本不会执行机器人的停机钩子
    print(f"{output} {output.stat().st_size // 1024} KB")


if __name__ == "__main__":
    asyncio.run(main())
