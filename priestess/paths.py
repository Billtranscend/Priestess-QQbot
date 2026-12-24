"""数据和缓存放在哪里：工作目录下的 data/<名字>、cache/<名字>。

跟着工作目录走，不跟着代码走：测试各在自己的临时目录里跑，绝不会写进线上的数据。
"""

from __future__ import annotations

from pathlib import Path


def data_dir(name: str = "") -> Path:
    """丢了找不回来的东西放这里；没有就建好。不写名字就是装着它们的那个文件夹。"""
    return _made(Path.cwd() / "data" / name)


def cache_dir(name: str) -> Path:
    """丢了能重新下载、重新算的东西放这里；没有就建好。"""
    return _made(Path.cwd() / "cache" / name)


def _made(folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    return folder
