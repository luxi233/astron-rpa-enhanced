"""
基于 IMAP4 协议的邮件接收与解析工具类。
"""

import base64
import email
import email.header
import email.utils
import imaplib
import re
from datetime import datetime
from imaplib import IMAP4_SSL

from astronverse.baseline.logger.logger import logger


def encode_imap_utf7(folder_name: str) -> bytes:
    """
    将邮箱文件夹名编码为 IMAP 修改版 UTF-7 格式（RFC 3501）。
    - 普通可打印 ASCII（除 & 外）原样保留
    - & 编码为 &-
    - 非 ASCII 字符（如中文）编码为 &<base64(UTF-16BE)>-，其中 base64 中的 / 替换为 ,
    """
    res = bytearray()
    buf = []

    def flush_buf():
        if buf:
            encoded = base64.b64encode("".join(buf).encode("utf-16-be")).decode("ascii")
            encoded = encoded.rstrip("=").replace("/", ",")
            res.extend(("&" + encoded + "-").encode("ascii"))
            buf.clear()

    for char in folder_name:
        if char == "&":
            flush_buf()
            res.extend(b"&-")
        elif 0x20 <= ord(char) <= 0x7E:
            flush_buf()
            res.append(ord(char))
        else:
            buf.append(char)

    flush_buf()
    return bytes(res)


def decode_imap_utf7(encoded: str) -> str:
    """将 IMAP 修改版 UTF-7 字符串解码为 Unicode（RFC 3501），方便日志可读。"""
    result = []
    for part in re.split(r"(&[^-]*-)", encoded):
        if part.startswith("&") and part.endswith("-"):
            inner = part[1:-1]
            if inner == "":
                result.append("&")
            else:
                b64 = inner.replace(",", "/")
                b64 += "=" * (-len(b64) % 4)
                try:
                    result.append(base64.b64decode(b64).decode("utf-16-be"))
                except Exception:
                    result.append(part)
        else:
            result.append(part)
    return "".join(result)


def decode_folder_list(raw_list) -> list:
    """将 showFolders 返回的原始字节列表解码为可读字符串列表"""
    folders = []
    for item in raw_list or []:
        try:
            text = item.decode("ascii") if isinstance(item, bytes) else str(item)
            match = re.search(r'"([^"]*)"\s*$', text) or re.search(r'"([^"]+)"[^"]*$', text)
            if match:
                raw_name = match.group(1)
                decoded = decode_imap_utf7(raw_name)
                folders.append(f"{decoded!r}  (raw: {raw_name})")
            else:
                folders.append(text)
        except Exception:
            folders.append(repr(item))
    return folders


def decode_data(b, added_encode=None):
    """安全字节解码（支持 None 保护与多编码回退）"""
    if b is None:
        return None
    if isinstance(b, str):
        return b

    def _decode(bs, encoding):
        try:
            return str(bs, encoding=encoding)
        except Exception:
            return None

    encodes = ["UTF-8", "GB18030", "GBK", "GB2312"]
    if added_encode:
        encodes = [added_encode] + encodes
    for encoding in encodes:
        str_data = _decode(b, encoding)
        if str_data is not None:
            return str_data
    return b.decode("utf-8", errors="replace")


def _decode_mime_header(raw_header) -> str:
    """完整解码可能包含多段 RFC 2047 编码的邮件头（主题、姓名、附件名）"""
    if not raw_header:
        return ""
    try:
        chunks = email.header.decode_header(str(raw_header))
    except Exception:
        return str(raw_header)
    parts: list[str] = []
    for content, charset in chunks:
        if isinstance(content, bytes):
            parts.append(decode_data(content, charset) or "")
        else:
            parts.append(str(content))
    return "".join(parts)


class EmailImap4Receive:
    """
    基于 IMAP4 协议的邮件接收与解析工具类。
    提供登录、邮件检索、解析、标记已读等功能。
    """

    def __init__(self):
        self.mail_handler: IMAP4_SSL | None = None

    def login(self, server, port: int, user, password, timeout: int = 30):
        """登录邮箱服务器（带超时保护，ID 扩展失败不阻断登录）"""
        self.mail_handler = imaplib.IMAP4_SSL(server, port, timeout=timeout)
        self.mail_handler.login(user, password)
        try:
            self.__build_header__(user)
        except Exception as exc:
            logger.debug(f"IMAP ID extension skipped: {exc}")

    def __build_header__(self, user):
        """构建网易等邮箱要求的客户端 ID"""
        imaplib.Commands["ID"] = ("AUTH",)
        args = (
            "name",
            str(user).split("@")[0],
            "contact",
            str(user),
            "version",
            "1.0.0",
            "vendor",
            "myclient",
        )
        self.mail_handler._simple_command("ID", '("' + '" "'.join(args) + '")')

    def showFolders(self):
        """返回所有文件夹"""
        return self.mail_handler.list()

    def logout(self):
        """Release the session without CLOSE, which may expunge deleted mail."""
        if self.mail_handler is not None:
            try:
                self.mail_handler.logout()
            finally:
                self.mail_handler = None

    def select(self, selector, readonly=False):
        """选择邮箱文件夹，中文名称自动编码为 IMAP 修改版 UTF-7。"""
        status, folder_data = self.showFolders()
        logger.info("available folders:\n" + "\n".join(decode_folder_list(folder_data)))
        if isinstance(selector, str):
            encoded_selector = encode_imap_utf7(selector)
            logger.info(f"selecting folder: {selector!r} -> encoded: {encoded_selector}")
        else:
            encoded_selector = selector
        result = self.mail_handler.select(encoded_selector, readonly=readonly)
        logger.info(f"select result: {result}")
        return result

    def search(self, charset="utf-8", *criteria):
        """查找邮件"""
        try:
            return self.mail_handler.search(charset, *criteria)
        except Exception:
            self.select("INBOX")
            return self.mail_handler.search(charset, *criteria)

    def __get_email_format__(self, num):
        """以 RFC822 二进制安全方式解析邮件对象（避免多编码/二进制附件被破坏）"""
        data = self.mail_handler.fetch(num, "(BODY.PEEK[])")
        if data[0] == "OK" and data[1] and data[1][0] and len(data[1][0]) > 1:
            raw_payload = data[1][0][1]
            if isinstance(raw_payload, bytes):
                return email.message_from_bytes(raw_payload)
            if isinstance(raw_payload, str):
                return email.message_from_string(raw_payload)
            return "decode error"
        return "fetch error"

    @staticmethod
    def __parse_attachment__(message_part):
        content_disposition = message_part.get("Content-Disposition", None)
        if not content_disposition:
            return None

        dispositions = content_disposition.strip().split(";")
        if dispositions[0].strip().lower() != "attachment":
            return None

        raw_filename = message_part.get_filename()
        file_data = message_part.get_payload(decode=True)
        return {
            "content_type": message_part.get_content_type(),
            "size": len(file_data) if file_data else 0,
            "name": _decode_mime_header(raw_filename) if raw_filename else "unnamed_attachment",
            "data": file_data,
        }

    @staticmethod
    def __get_sender_info__(msg):
        """返回发送者的信息——元组（邮件称呼，邮件地址）"""
        raw_from = msg.get("from") or ""
        raw_name, address = email.utils.parseaddr(raw_from)
        return _decode_mime_header(raw_name), address

    @staticmethod
    def __get_receiver_info__(msg):
        """返回接收者的信息——元组（邮件称呼，邮件地址）"""
        raw_to = msg.get("to") or ""
        raw_name, address = email.utils.parseaddr(raw_to)
        return _decode_mime_header(raw_name), address

    @staticmethod
    def __get_subject_content__(msg):
        """返回完整解码后的邮件主题"""
        return _decode_mime_header(msg.get("subject") or "")

    @staticmethod
    def __get_email_time__(msg):
        raw_date = msg.get("Date")
        if not raw_date:
            return None
        date_tuple = email.utils.parsedate_tz(raw_date)
        if date_tuple:
            local_date = datetime.fromtimestamp(email.utils.mktime_tz(date_tuple))
            return local_date.strftime("%Y-%m-%d %H:%M:%S")
        return None

    def get_entire_mail_info(self, num):
        """返回邮件解析后的完整信息（过滤 None 附件并支持按分片字符集解码正文）"""
        msg = self.__get_email_format__(num)
        if not isinstance(msg, email.message.Message):
            raise ValueError(f"获取或解析邮件失败: {msg}")

        attachments = []
        body_parts: list[str] = []
        html_parts: list[str] = []

        for part in msg.walk():
            if part.is_multipart():
                continue
            attachment = self.__parse_attachment__(part)
            if attachment is not None:
                attachments.append(attachment)
                continue

            ctype = part.get_content_type()
            charset = part.get_content_charset()
            payload = part.get_payload(decode=True)
            if not isinstance(payload, bytes):
                continue
            decoded_text = decode_data(payload, charset) or ""
            if ctype == "text/plain":
                body_parts.append(decoded_text)
            elif ctype == "text/html":
                html_parts.append(decoded_text)

        return {
            "from": self.__get_sender_info__(msg),
            "to": self.__get_receiver_info__(msg),
            "subject": self.__get_subject_content__(msg),
            "body": "\n".join(body_parts) if body_parts else None,
            "html": "\n".join(html_parts) if html_parts else None,
            "time": self.__get_email_time__(msg),
            "attachments": attachments,
        }

    def mask_as_read(self, num):
        """标记邮件为已读"""
        self.mail_handler.store(num, "+FLAGS", "\\Seen")
