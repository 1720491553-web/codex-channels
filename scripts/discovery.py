"""HTTPS address validation for configured providers."""
import re
from urllib.parse import urlsplit
from policy import Invalid, check

MAX_BYTES = 4 * 1024 * 1024


class Failed(Exception):
    pass


def endpoint(url):
    check(isinstance(url, str) and url.isascii() and
          not re.search(r"[\s\\?#@\x00-\x1f\x7f]", url), "Base URL 包含不允许的字符")
    try:
        u = urlsplit(url)
        check(u.scheme == "https" and u.hostname and u.port != 0 and
              re.fullmatch(r"[A-Za-z0-9.-]+", u.hostname) and
              re.fullmatch(r"[/a-zA-Z0-9._~-]*", u.path) and ".." not in u.path,
              "请使用受信任的 HTTPS API 根地址，例如 https://api.example.com/v1")
        return u
    except ValueError:
        raise Invalid("Base URL 无效") from None
