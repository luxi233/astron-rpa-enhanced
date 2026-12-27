"""链接编码和解码指令集（2 条指令）.

Clean-room implementation in astronverse-encrypt:
1. UrlCodecExt.url_encode — URL 编码
2. UrlCodecExt.url_decode — URL 解码
"""

from __future__ import annotations

import urllib.parse
from typing import Optional

from astronverse.actionlib.atomic import atomicMg


class UrlCodecExt:
    """链接编码和解码指令集（2 条）."""

    # 1. URL 编码
    @staticmethod
    @atomicMg.atomic("UrlCodecExt", inputList=[], outputList=[atomicMg.param("encoded_text", types="Str")])
    def url_encode(
        text: str,
        encoding: str = "utf-8",
        plus_for_space: bool = False,
        safe: str = "",
        preserve_url_structure: bool = False,
    ) -> str:
        s = str(text or "")
        safe_chars = ":/?#[]@!$&'()*+,;=" if preserve_url_structure else str(safe or "")
        if plus_for_space:
            return urllib.parse.quote_plus(s, safe=safe_chars, encoding=encoding or "utf-8")
        return urllib.parse.quote(s, safe=safe_chars, encoding=encoding or "utf-8")

    # 2. URL 解码
    @staticmethod
    @atomicMg.atomic("UrlCodecExt", inputList=[], outputList=[atomicMg.param("decoded_text", types="Str")])
    def url_decode(
        text: str,
        encoding: str = "utf-8",
        plus_as_space: bool = False,
        recursive: bool = False,
        max_rounds: int = 5,
    ) -> str:
        s = str(text or "")
        fn = urllib.parse.unquote_plus if plus_as_space else urllib.parse.unquote
        enc = encoding or "utf-8"
        if not recursive:
            return fn(s, encoding=enc)
        cur = s
        for _ in range(max(1, int(max_rounds))):
            nxt = fn(cur, encoding=enc)
            if nxt == cur:
                break
            cur = nxt
        return cur
