"""明日方舟账号卡、干员列表和肉鸽战绩共用的本地图片、干员格子和页脚。"""

from __future__ import annotations

import asyncio
import re
import time
from html import escape
from pathlib import Path

import httpx
from loguru import logger

from plugins import ark_images, ark_theme, ef_theme
from plugins.ark_tables import PROFESSION_NAMES, OperatorCatalogEntry, module_type
from plugins.skland.config import CACHE_DIR
from plugins.skland.schemas.ark_card import Character
from plugins.skland.schemas.rogue import Char as RogueChar

WIDTH = 860  # 手机铺满屏宽时，17px 的正文约为 8pt
LEVEL = "LV"
SKILL_LEVEL = "技能 {}"
MASTERY = "M{}"
NO_MASTERY = "-"
SOURCE = "森空岛"
FOOT = "数据来源 {}<br>生成时间 {}"
ICONS = Path(__file__).with_name("icons")
AVATAR_URL = "https://web.hycdn.cn/arknights/game/assets/char/avatar/{}.png"
AVATAR_TIMEOUT = 6  # 每个头像的秒数；仍缺的头像就不画，照常出图
PROFESSION_ICON = {name: job.lower() for job, name in PROFESSION_NAMES.items()}
ASSETS = "https://torappu.prts.wiki/assets/"

PAGE_CSS = """
body { width: %dpx; padding: 16px; }
img { display: block; object-fit: contain; }
.ph { background: var(--ak-panel-2); }
.ak-head h1 { overflow-wrap: anywhere; }
.ak-foot { font-size: 15px; }
""" % WIDTH

TILE_CSS = """.op { background: #121214; border: 1px solid var(--ak-line); position: relative; }
.op .pic { position: relative; overflow: hidden; }
.op .pic:after { content: ""; position: absolute; left: 0; right: 0; bottom: 0; height: 46px; background: linear-gradient(transparent, rgba(0,0,0,.85)); }
.op .pic > .av { width: 100%; aspect-ratio: 1; object-fit: cover; }
.op .pf { position: absolute; left: 3px; top: 3px; width: 22px; height: 22px; z-index: 2; background: rgba(0,0,0,.55); padding: 2px; }
.op .el { position: absolute; right: 3px; top: 3px; width: 24px; height: 24px; z-index: 2; }
.op .pt { position: absolute; right: 3px; bottom: 4px; width: 22px; height: 22px; z-index: 2; }
.op .lv { position: absolute; left: 5px; bottom: 2px; z-index: 2; font-family: var(--ak-num); font-weight: 700; font-size: 26px; line-height: 1; color: #fff; }
.op .lv small { font-size: 14px; color: var(--ak-sub); margin-right: 1px; letter-spacing: 1px; }
.op .bar { height: 4px; }
.op .nm { font-size: 18px; line-height: 21px; font-weight: 700; color: #fff; overflow-wrap: anywhere;
  text-wrap: balance; display: -webkit-box; -webkit-box-orient: vertical; -webkit-line-clamp: 2; overflow: hidden; }
"""


def _local(path: Path) -> str:
    return path.as_uri() if path.is_file() else ""


def _res(path: str) -> str:
    return _local(ICONS / path)


def profession_icon(job: str) -> str:
    """本地用的是终端样式的图标，新职业先用游戏的图标。"""
    if not re.fullmatch(r"[a-z0-9_]+", job):
        return ""
    name = f"icon_profession_{job}.png"
    return _res("profession/" + name) or ASSETS + "profession_icon/" + name


def rank_icon(kind: str, rank: int) -> str:
    name = f"{kind}_{rank}.png"
    return _res(f"ark_card/{kind}/{name}") or f"{ASSETS}{kind}_icon/{name}"


def _cached(folder: str, key: str) -> str:
    """缓存里的一张图。游戏资源的文件名把编号里第一个 @（没有就是第一个 #）写成下划线。"""
    name = next((key.replace(symbol, "_", 1) for symbol in ("@", "#") if symbol in key), key)
    return _local(CACHE_DIR / folder / f"{name}.png") if key else ""


def _avatar(char_id: str, skin_id: str = "") -> str:
    """皮肤的缓存头像，没有就用干员的。"""
    return _cached("avatar", skin_id) or _cached("avatar", char_id)


def skin_picture(skin_id: str) -> str:
    """一套时装的半身立绘；刚上架、还没收到这张图时是空的。"""
    return _cached("portrait", skin_id)


def _half_body(char_id: str, skin_id: str, phase: int) -> str:
    """皮肤的半身立绘；还没有这张时用精英化后的、原来的，都没有就用头像。"""
    return (
        skin_picture(skin_id) or (_cached("portrait", f"{char_id}_2") if phase == 2 else "")
        or _cached("portrait", f"{char_id}_1") or _avatar(char_id, skin_id)
    )


async def fill_avatars(char_ids: set[str], *, cached: dict[str, str] | None = None) -> int:
    """补齐默认头像并返回新增数量，指定 cached 时顺便收集可用的本地地址。"""
    folder = CACHE_DIR / "avatar"
    missing = {}
    owners: dict[Path, str] = {}
    for char_id in char_ids:
        if not char_id:
            continue
        path = folder / f"{char_id}.png"
        if not ark_images.cached(path):
            missing[path] = AVATAR_URL.format(char_id)
            owners[path] = char_id
        elif cached is not None and "@" not in char_id and "#" not in char_id:
            # 带皮肤标记的编号仍交给 _avatar 转义。
            cached[char_id] = path.as_uri()
    if not missing:
        return 0
    folder.mkdir(parents=True, exist_ok=True)
    save_error: str | None = None

    async def fetch(path: Path, url: str) -> bool:
        nonlocal save_error
        try:
            async with asyncio.timeout(AVATAR_TIMEOUT):  # httpx 的超时只管每次读，对方断断续续地发就会一直等
                saved = await ark_images.fetch_png(client, path, url)
        except OSError as e:
            save_error = type(e).__name__
            return False
        char_id = owners[path]
        if saved and cached is not None and "@" not in char_id and "#" not in char_id:
            cached[char_id] = path.as_uri()
        return saved

    async with httpx.AsyncClient(timeout=AVATAR_TIMEOUT) as client:
        added = await ark_images.run(missing.items(), fetch, min(4, len(missing)))
    if save_error is not None:
        logger.warning(f"Arknights roster avatars unavailable: {save_error}")
    logger.info(f"Arknights roster: cached {added}/{len(missing)} missing avatars")
    return added


def _skill_icon(skill_id: str, char_id: str) -> str:
    from plugins.arknights_wiki import services  # 用到时再取：不依赖插件的加载顺序

    op = (services.index() or {}).get("operators", {}).get(char_id, {})
    icon = next((s.get("icon") for s in op.get("skills", ()) if s["id"] == skill_id), None)
    return _local(CACHE_DIR / "skill" / f"skill_icon_{icon or skill_id}.png")


def _img(url: str, cls: str = "") -> str:
    fallback = ef_theme.HIDE_BROKEN if url.startswith(ASSETS) else ""
    return f'<img class="{cls}" src="{escape(url)}"{fallback}>' if url else f'<div class="{cls} ph"></div>'


def _rarity(entry: OperatorCatalogEntry | None) -> int:
    return (entry.rarity + 1) if entry else 0


def module_label(type_icon: str, level: int) -> str:
    return f"{module_type(type_icon).rsplit('-', 1)[-1]}{level}"


def skills(levels: list[int], main_level: int) -> str:
    if not any(levels):
        return f'<span class="sl">{SKILL_LEVEL.format(main_level)}</span>'
    return "".join(
        f'<span class="m{" on" if level else ""}">{MASTERY.format(level) if level else NO_MASTERY}</span>'
        for level in levels
    )


def portrait(
    char: Character | RogueChar, entry: OperatorCatalogEntry | None = None, *, compact: bool, show_level: bool = True,
) -> str:
    """肉鸽自带职业和稀有度，账号卡和干员列表从图鉴取。compact 时缺的图标不留空格子。"""
    if isinstance(char, RogueChar):
        avatar = _avatar(char.id)
        rarity = char.rarity + 1
        profession = char.profession.lower()
        potential = ""
    else:
        avatar = _avatar(char.charId, char.skinId)
        rarity = _rarity(entry)
        profession = (entry.profession_id.lower() or PROFESSION_ICON.get(entry.profession, "")) if entry else ""
        potential = rank_icon("potential", char.potentialRank)
    color = ark_theme.rarity_color(rarity) if rarity else "#777"
    prof = profession_icon(profession)
    elite = rank_icon("elite", char.evolvePhase)
    icons = "".join(
        _img(url, cls) for url, cls in ((prof, "pf"), (elite, "el"), (potential, "pt")) if url or not compact
    )
    level = f'<div class="lv"><small>{LEVEL}</small>{char.level}</div>' if show_level else ""
    return (
        f'<div class="pic">{_img(avatar, "av")}{icons}{level}</div>'
        f'<div class="bar" style="background:{color}"></div>'
    )


def foot(now: float, source: str = SOURCE) -> str:
    return ark_theme.foot(FOOT.format(source, time.strftime("%Y-%m-%d %H:%M", time.localtime(now))))
