"""登录二维码的图：二维码在白底上，背景是虚化的成员头像，头像本身在上方；取不到头像时是深色底。

改自 nonebot-plugin-skland 的 utils/qrcode.py（MIT，见 THIRD_PARTY_NOTICES）。
"""

from __future__ import annotations

import asyncio
import contextlib
import ipaddress
import socket
from io import BytesIO
from urllib.parse import urlsplit

import httpx
import qrcode
from nonebot import logger
from PIL import Image, ImageDraw, ImageFilter, ImageOps
from qrcode.constants import ERROR_CORRECT_M
from qrcode.image.pil import PilImage

AVATAR_BYTES, AVATAR_PIXELS = 2 * 1024 * 1024, 4_000_000  # 头像的上限，超过就不用
STEP_SECONDS, AVATAR_SECONDS = 5, 10  # 连接、每次读最多等多久，整张头像最多等多久：成员在等二维码
WHITE = (255, 255, 255, 255)
PADDING, MARGIN = 24, 32  # 二维码到白底边缘，白底到图片边缘
BADGE, BADGE_TOP = 88, 24  # 圆形头像的直径和位置


# ── 头像 ───────────────────────────────────────────────────────

def _address(host: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    """主机名写的就是地址时是那个地址，是域名时为 None。"""
    for read in (socket.inet_aton, str):  # 前一个认 IPv4 的各种写法，127.1、2130706433 系统也都连得上；后一个认 IPv6
        with contextlib.suppress(OSError, ValueError):
            return ipaddress.ip_address(read(host))
    return None


def _is_public(url: str) -> bool:
    """头像地址由平台给：只去公网上取，不碰本机和内网。"""
    parts = urlsplit(url)
    host = (parts.hostname or "").lower().rstrip(".")
    if parts.scheme.lower() not in ("http", "https") or not host or parts.username or parts.password:
        return False
    if host == "localhost" or host.endswith(".localhost"):
        return False
    address = _address(host)
    return address is None or address.is_global


async def _download(url: str) -> bytes | None:
    """不跟随跳转：跳到哪里就管不住了。"""
    async with (
        asyncio.timeout(AVATAR_SECONDS), httpx.AsyncClient(timeout=STEP_SECONDS, follow_redirects=False) as client,
        client.stream("GET", url) as response,
    ):
        if not response.is_success or not response.headers.get("content-type", "").strip().lower().startswith("image/"):
            return None
        if int(response.headers.get("content-length") or 0) > AVATAR_BYTES:
            return None
        body = bytearray()
        async for chunk in response.aiter_bytes():
            body += chunk
            if len(body) > AVATAR_BYTES:
                return None
    return bytes(body)


async def fetch_user_avatar(url: str | None) -> Image.Image | None:
    """成员的头像。它只是装饰：没有、不合要求、取不到都是 None，二维码照发。"""
    try:
        body = await _download(url) if url and _is_public(url) else None
        if body is None:
            return None
        with Image.open(BytesIO(body)) as image:
            if image.width * image.height > AVATAR_PIXELS:
                return None
            return ImageOps.exif_transpose(image).convert("RGB")
    except Exception as e:
        logger.info(f"Skland binding: avatar not used ({type(e).__name__})")
        return None


# ── 图片 ───────────────────────────────────────────────────────

def _qr_code(text: str) -> Image.Image:
    code = qrcode.QRCode(error_correction=ERROR_CORRECT_M, box_size=10, border=4, image_factory=PilImage)
    code.add_data(text)
    return code.make_image(fill_color="black", back_color="white").get_image().convert("RGB")


def _background(size: tuple[int, int], avatar: Image.Image | None) -> Image.Image:
    if avatar is None:
        card = Image.new("RGBA", size, (31, 38, 51, 255))
    else:
        card = ImageOps.fit(avatar, size, Image.Resampling.LANCZOS).filter(ImageFilter.GaussianBlur(24)).convert("RGBA")
    card.alpha_composite(Image.new("RGBA", size, (5, 10, 18, 118)))
    return card


def _draw_panel(card: Image.Image, left: int, top: int, size: int) -> None:
    """二维码下面的白底和它的影子。"""
    shadow = Image.new("RGBA", card.size, (0, 0, 0, 0))
    shadow_box = (left + 6, top + 10, left + size + 6, top + size + 10)
    ImageDraw.Draw(shadow).rounded_rectangle(shadow_box, radius=28, fill=(0, 0, 0, 90))
    card.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(12)))
    ImageDraw.Draw(card).rounded_rectangle((left, top, left + size, top + size), radius=28, fill=WHITE)


def _draw_badge(card: Image.Image, avatar: Image.Image) -> None:
    left = (card.width - BADGE) // 2
    ring = (left - 5, BADGE_TOP - 5, left + BADGE + 5, BADGE_TOP + BADGE + 5)
    ImageDraw.Draw(card).ellipse(ring, fill=WHITE)
    circle = Image.new("L", (BADGE, BADGE), 0)
    ImageDraw.Draw(circle).ellipse((0, 0, BADGE - 1, BADGE - 1), fill=255)
    card.paste(ImageOps.fit(avatar, circle.size, Image.Resampling.LANCZOS), (left, BADGE_TOP), circle)


def render_qrcode_card(scan_url: str, avatar: Image.Image | None) -> bytes:
    code = _qr_code(scan_url)
    panel = code.width + PADDING * 2
    width, top = max(640, panel + MARGIN * 2), MARGIN if avatar is None else BADGE_TOP + BADGE + 24
    card = _background((width, top + panel + MARGIN), avatar)
    left = (width - panel) // 2
    _draw_panel(card, left, top, panel)
    card.paste(code, (left + PADDING, top + PADDING))
    if avatar is not None:
        _draw_badge(card, avatar)
    out = BytesIO()
    card.convert("RGB").save(out, "PNG", optimize=True)
    return out.getvalue()
