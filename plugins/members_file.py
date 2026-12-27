"""一个成员一份数据的大文件（竞速成绩、配装）：{"schema": 版本, "members": {成员编号: 他的数据}}，一行一个成员。

文件有几十 MB。整份一次编码或解析要占住解释器半秒，在别的线程里也一样，这期间机器人谁也不理；
一个成员一行，逐行处理，主循环随时插得进来。写出来的仍是普通的 JSON。
"""

from __future__ import annotations

import contextlib
import json
from collections.abc import Collection, Iterator
from pathlib import Path

from plugins.shared import prepare_text

OPENED, CLOSED = '"members": {\n', "}}"  # 成员写在最后：第一行到 "members": { 为止，最后一行只有 }}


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


def read(path: Path, seen: dict[int, dict] | None = None) -> dict:
    """读这样的文件；不是一行一个成员的（以前写的、手改过的）整份解析。读不了时抛 OSError 或 ValueError。
    seen：上次读到的每一行（只记哈希）和解析出来的那份，没变的行直接拿来用；读完换成这次的。"""
    before, lines = seen or {}, {}
    with path.open(encoding="utf-8", newline="\n") as file:
        if (first := file.readline()).endswith(OPENED):
            data = json.loads(first + CLOSED)
            with contextlib.suppress(ValueError):  # 手改过的，比如编辑器在末尾加了一个换行：下面整份解析
                for line in file:
                    if line == CLOSED:
                        if seen is not None:
                            seen.clear()
                            seen.update(lines)
                        return data
                    line = line.removesuffix("\n").removesuffix(",")
                    key = hash(line)
                    lines[key] = before.get(key) or _by_id(json.loads("{" + line + "}"))
                    data["members"].update(lines[key])
        file.seek(0)
        data = json.loads(file.read())
        return data | {"members": _by_id(data.get("members") or {})}


def put(path: Path, member: int, value: dict) -> Path:
    """只换（没有就加上）一个成员的那一行，别人的行原样抄过去；写好同目录的临时文件，由调用方替换上去。
    没有文件时抛 OSError，不是一行一个成员的抛 ValueError。"""
    begins = _begins(member)
    with path.open(encoding="utf-8", newline="\n") as file:
        if not (first := file.readline()).endswith(OPENED):
            raise ValueError("not one member a line")

        def lines() -> Iterator[str]:
            yield first
            for line in file:
                if line == CLOSED:
                    yield f"{begins}{json.dumps(value, ensure_ascii=False)}\n{CLOSED}"
                    return
                if not line.startswith(begins):
                    yield line.removesuffix("\n").removesuffix(",") + ",\n"
            raise ValueError("breaks off")

        return prepare_text(path, lines())


def head(path: Path) -> dict:
    """成员以外的部分（版本号），只读第一行。不是一行一个成员的文件、读不了时是空的。"""
    with contextlib.suppress(OSError, ValueError), path.open(encoding="utf-8", newline="\n") as file:
        if (first := file.readline()).endswith(OPENED):
            return json.loads(first + CLOSED)
    return {}


def holds(path: Path, members: Collection[int]) -> bool:
    """里面可能有这几个成员吗：只看每行的开头，不解析。不是一行一个成员的文件看不出来，当作有。"""
    begins = tuple(map(_begins, members))
    with contextlib.suppress(OSError, ValueError), path.open(encoding="utf-8", newline="\n") as file:
        return not file.readline().endswith(OPENED) or any(line.startswith(begins) for line in file)
    return False


def one(path: Path, member: int) -> dict | None:
    """只要一个成员的那份：别人的那些行不解析。没有他、读不了时是 None。"""
    begins = _begins(member)
    with contextlib.suppress(OSError, ValueError), path.open(encoding="utf-8", newline="\n") as file:
        for line in file:
            if line.startswith(begins):
                return json.loads(line[len(begins):].removesuffix("\n").removesuffix(","))
    return None


def _begins(member: int) -> str:
    """他那一行的开头。"""
    return f'"{member}": '


def _by_id(members: dict[str, dict]) -> dict[int, dict]:
    """JSON 的键只能是文字：换回成员编号。"""
    return {int(text): member for text, member in members.items()}
