"""smtp发送邮件"""

import ast
import copy
import mimetypes
import os
import smtplib
import time
from email.encoders import encode_base64
from email.header import Header, make_header
from email.mime.base import MIMEBase
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import formataddr, parseaddr
from typing import Union

from astronverse.baseline.logger.logger import logger
from astronverse.email.error import *


class EmailSmtpSend:
    """smtp发送邮件"""

    def __init__(self):
        self.mail_handler: smtplib.SMTP | smtplib.SMTP_SSL | None = None

    def login(self, server, port: int, user, password, use_ssl: bool = False, timeout=20):
        """登录邮箱服务器（支持 SSL 与 587/STARTTLS 自动升级，失败自动释放连接）"""
        if use_ssl:
            self.mail_handler = smtplib.SMTP_SSL(server, port, timeout=timeout)
        else:
            self.mail_handler = smtplib.SMTP(server, port, timeout=timeout)
            try:
                self.mail_handler.ehlo()
                if self.mail_handler.has_extn("starttls"):
                    self.mail_handler.starttls()
                    self.mail_handler.ehlo()
            except smtplib.SMTPException as tls_exc:
                logger.warning(f"STARTTLS 协商跳过，尝试明文认证: {tls_exc}")
        try:
            self.mail_handler.login(user, password)
        except smtplib.SMTPException as e:
            logger.error("login error: {}".format(e))
            self.close()
            return False
        return True

    def close(self):
        """安全关闭 SMTP 连接"""
        if self.mail_handler is not None:
            try:
                self.mail_handler.quit()
            except Exception:
                try:
                    self.mail_handler.close()
                except Exception:
                    pass
            self.mail_handler = None

    @staticmethod
    def __handle_email_address__(address_list):
        """
        处理收件人地址，支持多种格式输入
        """
        address_group_list = []
        if isinstance(address_list, list):
            address_group_list = [
                [addr.strip() for addr in str(email).replace("；", ";").split(";") if addr.strip()]
                for email in address_list
            ]
        elif isinstance(address_list, str):
            address_list = address_list.replace("；", ";")
            try:
                parsed = ast.literal_eval(address_list)
                if isinstance(parsed, list):
                    address_list = parsed
                    address_group_list = [
                        [addr.strip() for addr in str(email).replace("；", ";").split(";") if addr.strip()]
                        for email in address_list
                    ]
                else:
                    raise ValueError("not a list")
            except Exception:
                address_group_list = [[addr.strip() for addr in address_list.split(";") if addr.strip()]]
                address_list = [address_list]

        return address_list, address_group_list

    @staticmethod
    def __handle_attachment__(attachment_path):
        """
        添加附件. 后面需要添加多个附件，可以外部循环调用此方法.
        """
        attachment_path = str(attachment_path).strip()
        attachment_filename = os.path.basename(attachment_path)
        ctype, encoding = mimetypes.guess_type(attachment_path)
        if ctype is None or encoding is not None:
            ctype = "application/octet-stream"
        maintype, subtype = ctype.split("/", 1)
        file_msg = MIMEBase(maintype, subtype)
        with open(attachment_path, "rb") as data:
            file_msg.set_payload(data.read())
        file_msg.add_header(
            "Content-Disposition",
            "attachment",
            filename=(make_header([(attachment_filename, "UTF-8")]).encode("UTF-8")),
        )
        encode_base64(file_msg)  # 把附件编码
        return file_msg

    def send(
        self,
        user,
        user_name,
        receiver: Union[str, list] = "",
        cc: Union[str, list] = "",
        bcc: Union[str, list] = "",
        content: str = "",
        content_is_html: bool = False,
        subject: str = "",
        attachment_path: str = "",
    ):
        """发送邮件（修复密送 BCC 头部泄露、附件空格路径与空抄送越界）"""
        receiver_list, receiver_group_list = self.__handle_email_address__(receiver)
        if not receiver_list:
            return False

        cc_list, cc_group_list = self.__handle_email_address__(cc)
        if not cc_list:
            cc_list = [""] * len(receiver_list)
            cc_group_list = [[] for _ in receiver_list]
        elif len(cc_list) == 1:
            cc_list = [cc_list[0]] * len(receiver_list)
            cc_group_list = [cc_group_list[0]] * len(receiver_list)

        bcc_list, bcc_group_list = self.__handle_email_address__(bcc)
        if not bcc_list:
            bcc_list = [""] * len(receiver_list)
            bcc_group_list = [[] for _ in receiver_list]
        elif len(bcc_list) == 1:
            bcc_list = [bcc_list[0]] * len(receiver_list)
            bcc_group_list = [bcc_group_list[0]] * len(receiver_list)

        origin_content = copy.deepcopy(content)

        for i in range(len(receiver_list)):
            msg = MIMEMultipart()
            name, addr = parseaddr(f"{user_name} <{user}>")
            msg["From"] = formataddr((Header(name, "utf-8").encode(), addr))
            msg["To"] = str(Header(receiver_list[i]))
            if cc_list[i]:
                msg["Cc"] = cc_list[i]
            # 按 RFC 5322，Bcc 仅放入 SMTP 信封收件人，绝不能写入邮件头造成密送泄露
            msg["date"] = time.strftime("%a, %d %b %Y %H:%M:%S %z")
            msg["Subject"] = str(Header(subject or "来自{}的邮件".format(user), "utf-8"))
            if not content_is_html:
                msg.attach(MIMEText(origin_content, "plain", "utf-8"))
            else:
                msg.attach(MIMEText(origin_content, "html", "utf-8"))
            if attachment_path:
                for item_path in attachment_path.split(","):
                    cleaned_path = item_path.strip()
                    if cleaned_path:
                        msg.attach(self.__handle_attachment__(cleaned_path))

            try:
                self.mail_handler.sendmail(
                    user,
                    receiver_group_list[i] + cc_group_list[i] + bcc_group_list[i],
                    msg.as_string(),
                )
            except smtplib.SMTPException as e:
                raise BaseException(LOGIN_FAIL_FORMAT.format(e), "发送失败{}".format(e))
