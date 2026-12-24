"""一个成员一份数据的大文件（竞速成绩、配装）：{"schema": 版本, "members": {成员编号: 他的数据}}，一行一个成员。

文件有几十 MB。整份一次编码或解析要占住解释器半秒，在别的线程里也一样，这期间机器人谁也不理；
一个成员一行，逐行处理，主循环随时插得进来。写出来的仍是普通的 JSON。
"""

from __future__ import annotations

import contextlib
import json
from collections.abc import Callable, Iterator
from pathlib import Path

from plugins.shared import prepare_text

CLOSED = "}}"  # 成员写在最后：第一行到 "members": { 为止，最后一行只有这个


def prepare(path: Path, data: dict) -> Path:
    """写好同目录的临时文件，由调用方替换上去。"""
    encode = json.JSONEncoder(ensure_ascii=False).encode
    head = encode({key: value for key, value in data.items() if key != "members"} | {"members": {}})

    def lines() -> Iterator[str]:
        yield head.removesuffix(CLOSED)
        for number, (key, member) in enumerate(data["members"].items()):
            yield f"{',' if number else ''}\n{encode(str(key))}: {encode(member)}"
        yield f"\n{CLOSED}"

    return prepare_text(path, lines())


def read(path: Path, key: Callable[[str], int | str] = int) -> dict:
    """读这样的文件；不是一行一个成员的（以前写的、手改过的）整份解析。读不了时抛 OSError 或 ValueError。

    JSON 的键只能是文字，key 把它换回来：成员编号是整数，旧文件里的号码照样是文字（str）。"""
    with path.open(encoding="utf-8", newline="\n") as file:
        if (head := file.readline().removesuffix("\n")).endswith('"members": {'):
            data = json.loads(head + CLOSED)
            with contextlib.suppress(ValueError):  # 手改过的，比如编辑器在末尾加了一个换行：下面整份解析
                for line in file:
                    if line == CLOSED:
                        return data
                    member = json.loads("{" + line.removesuffix("\n").removesuffix(",") + "}")
                    data["members"].update(_keyed(member, key))
        file.seek(0)
        data = json.loads(file.read())
        return data | {"members": _keyed(data.get("members") or {}, key)}


def _keyed(members: dict[str, dict], key: Callable[[str], int | str]) -> dict[int | str, dict]:
    return {key(text): member for text, member in members.items()}
