import time
import pyperclip


def _with_clipboard_retry(fn, *args, retries: int = 5, delay: float = 0.05):
    """Windows 剪贴板常被其他进程短暂占用，自动重试避免随机 OpenClipboard 失败"""
    last_exc = None
    for attempt in range(retries):
        try:
            return fn(*args)
        except Exception as exc:
            last_exc = exc
            if attempt < retries - 1:
                time.sleep(delay * (attempt + 1))
    raise last_exc


class Clipboard:
    """目前只对字符串有效"""

    @staticmethod
    def copy(data: str = ""):
        """
        设置剪切板
        :param data:
        :return:
        """
        return _with_clipboard_retry(pyperclip.copy, "" if data is None else str(data))

    @staticmethod
    def paste() -> str:
        """
        获取剪切板
        :return:
        """
        return _with_clipboard_retry(pyperclip.paste)

    @staticmethod
    def clear():
        """
        清空剪切板
        :return:
        """
        return _with_clipboard_retry(pyperclip.copy, "")
