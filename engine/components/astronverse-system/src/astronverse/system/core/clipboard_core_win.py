import base64
import os
import re
import subprocess
import time

import pyperclip
from astronverse.baseline.logger.logger import logger
from astronverse.system.core.clipboard_core import IClipBoardCore
from astronverse.system.error import *


def _retry_clip(fn, *args, retries: int = 5, delay: float = 0.05):
    last_exc = None
    for attempt in range(retries):
        try:
            return fn(*args)
        except Exception as exc:
            last_exc = exc
            if attempt < retries - 1:
                time.sleep(delay * (attempt + 1))
    raise last_exc


class ClipBoardCore(IClipBoardCore):
    @staticmethod
    def copy_str_clip(data: str = ""):
        return _retry_clip(pyperclip.copy, "" if data is None else str(data))

    @staticmethod
    def paste_str_clip() -> str:
        return _retry_clip(pyperclip.paste)

    @staticmethod
    def clear_clip():
        return _retry_clip(pyperclip.copy, "")

    @staticmethod
    def copy_file_clip(file_path: str = ""):
        _retry_clip(pyperclip.copy, file_path)
        # 使用单引号转义避免 PowerShell 对 $ / " 等特殊字符误解析
        ps_literal = str(file_path).replace("'", "''")
        subprocess.run(
            ["powershell", "-NoProfile", "-Command", f"Set-Clipboard -LiteralPath '{ps_literal}'"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=10,
        )

    @staticmethod
    def paste_file_clip() -> str:
        import win32clipboard as cp

        _retry_clip(cp.OpenClipboard)
        try:
            try:
                file_list = cp.GetClipboardData(cp.CF_HDROP)
            except TypeError:
                raise BaseException(
                    CONTENT_TYPE_ERROR_FORMAT,
                    "剪切板中内容为文本内容，请检查剪切板内容及获取类型设置是否正确",
                )
            if not file_list:
                raise BaseException(
                    CONTENT_TYPE_ERROR_FORMAT,
                    "剪切板中未包含有效文件路径",
                )
            return file_list[0]
        finally:
            try:
                cp.CloseClipboard()
            except Exception:
                pass

    @staticmethod
    def __extract_html_fragment__(html_clipboard_data):
        html_clipboard_str = (
            html_clipboard_data.decode("utf-8", errors="ignore")
            if isinstance(html_clipboard_data, (bytes, bytearray))
            else str(html_clipboard_data)
        )

        start_marker = "<!--StartFragment-->"
        end_marker = "<!--EndFragment-->"

        start_index = html_clipboard_str.find(start_marker)
        end_index = html_clipboard_str.find(end_marker)

        if start_index == -1 or end_index == -1:
            m_start = re.search(r"StartHTML:(\d+)", html_clipboard_str)
            m_end = re.search(r"EndHTML:(\d+)", html_clipboard_str)
            if m_start and m_end:
                return html_clipboard_str[int(m_start.group(1)) : int(m_end.group(1))]
            return html_clipboard_str

        start_offset = start_index + len(start_marker)
        end_offset = end_index
        return html_clipboard_str[start_offset:end_offset]

    @staticmethod
    def paste_html_clip() -> str:
        import win32clipboard as cp

        html_data = ""
        _retry_clip(cp.OpenClipboard)
        try:
            html = cp.RegisterClipboardFormat("HTML Format")
            if cp.IsClipboardFormatAvailable(html):
                html_data = cp.GetClipboardData(html)
        except Exception:
            logger.debug("No HTML content found in clipboard.")
        finally:
            try:
                cp.CloseClipboard()
            except Exception:
                pass

        if html_data:
            html_fragment = ClipBoardCore.__extract_html_fragment__(html_data)
            if html_fragment:
                pattern = r'src="file:///(.*?\.(?:jpg|jpeg|png|gif|webp))"'
                matches = re.findall(pattern, html_fragment, flags=re.IGNORECASE)
                for match in matches:
                    if not os.path.isfile(match):
                        continue
                    with open(match, "rb") as file:
                        input_content = file.read()
                    ext = os.path.splitext(match)[1].lstrip(".").lower() or "png"
                    mime = "jpeg" if ext == "jpg" else ext
                    base64_encode_result = f"data:image/{mime};base64," + base64.b64encode(input_content).decode("utf-8")
                    html_fragment = html_fragment.replace("file:///" + match, base64_encode_result)
                return html_fragment
            logger.debug("Failed to extract HTML fragment.")
            return html_data
        return ClipBoardCore.paste_str_clip()
