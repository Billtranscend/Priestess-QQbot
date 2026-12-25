"""森空岛的错误。没拿到回答的都从 SklandException 派生，指令和定时任务只认这一类；str(e) 就是说给成员看的原因。

改自 nonebot-plugin-skland 的 exception.py（MIT，见 THIRD_PARTY_NOTICES）。
"""

from __future__ import annotations


class SklandException(Exception):
    """森空岛没有给出想要的回答。"""


class RequestException(SklandException):
    """请求没有成功：连不上、被拒绝，或者回答读不懂。"""


class UnauthorizedException(SklandException):
    """token 过期了，续期就好。"""


class LoginException(SklandException):
    """登录过期了，要用保存的凭证重新登录，或者叫成员重新扫码。"""


class SklandUnreachable(RequestException):
    """连不上，或者服务器出错没有答复。"""


class RoleGone(RequestException):
    """鹰角的账号服务说没有这个角色：注销了游戏账号，或者换了角色。"""


class NotPlayed(RequestException):
    """这个角色还没打过卫戍协议：森空岛照常回答，只是对局历史为空（生涯里全是 0）。"""


class AccountOperationInProgress(RuntimeError):
    """这个成员的另一件账号操作（绑定、解绑、换默认角色、更新角色）还没做完。"""


class BindingStateChangedError(RuntimeError):
    """扫码期间账号的归属变了，不能照原来的判断保存。"""


class SignCacheFormatError(ValueError):
    """签到结果文件读不懂。"""


def says_expired(said: str) -> bool:
    """森空岛明确说登录不能用了（“登录已过期，请重新登录”之类）；限流、繁忙这类回答不算。"""
    return any(word in said for word in ("过期", "失效", "重新登录", "未登录", "没有保存登录凭证"))


NOT_YOURS = "当前用户未经授权"  # 签到时森空岛这样说：这个角色不在这个登录名下（注销了游戏账号，或者换了角色）


def role_refused(e: Exception) -> bool:
    """森空岛答了话、但不给这个角色的数据，也不是因为登录过期：可能是角色没了。"""
    if isinstance(e, (SklandUnreachable, NotPlayed)):
        return False
    return isinstance(e, RequestException) and not says_expired(str(e))
