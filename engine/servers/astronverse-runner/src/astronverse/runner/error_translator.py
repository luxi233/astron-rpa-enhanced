"""Plain-language bilingual runtime exception translator and live execution status OSD banner state."""

from __future__ import annotations

import re
import threading
import time
from typing import Any

# 28 curated regex rules mapping cryptic runtime errors to plain Chinese & English diagnosis + remediation
_ERROR_RULES: list[tuple[str, re.Pattern[str], str, str, str, bool]] = [
    (
        "E_FILE_NOT_FOUND",
        re.compile(r"(?:FileNotFoundError|No such file or directory|cannot find the file|系统找不到指定的文件)[:\s]*(.*)", re.I),
        "找不到指定文件：$1",
        "File not found: $1",
        "请确认文件路径拼写正确、文件已生成且未被其他程序移动或删除。",
        False,
    ),
    (
        "E_PERMISSION_DENIED",
        re.compile(r"(?:PermissionError|Permission denied|Access is denied|拒绝访问|WinError 5)[:\s]*(.*)", re.I),
        "文件或资源访问被拒绝（可能正被 Excel/WPS 占用或缺少管理员权限）：$1",
        "Permission denied (file may be locked by Excel/WPS or requires elevated privileges): $1",
        "请先关闭占用该文件的 Office 窗口，或确认当前运行账号具备目标路径的读写权限。",
        False,
    ),
    (
        "E_TIMEOUT",
        re.compile(r"(?:TimeoutError|timed out|Timeout \d+ms exceeded|等待.*超时)[:\s]*(.*)", re.I),
        "操作等待超时：$1",
        "Operation timed out: $1",
        "目标网页或桌面窗口响应较慢，建议适当增大超时时间或检查前置步骤是否成功打开目标页面。",
        True,
    ),
    (
        "E_ELEMENT_NOT_FOUND",
        re.compile(r"(?:ElementNotFound|strict mode violation|waiting for selector|未找到.*元素|LookupError)[:\s]*(.*)", re.I),
        "未在当前界面找到目标元素（或匹配到多个元素）：$1",
        "Target UI/Web element not found (or ambiguous selector): $1",
        "请确认页面已完成加载、未发生改版或弹窗遮挡，必要时重新拾取元素或启用锚点定位。",
        True,
    ),
    (
        "E_SSL_CERT",
        re.compile(r"(?:CERTIFICATE_VERIFY_FAILED|SSLError|SSL: WRONG_VERSION_NUMBER)[:\s]*(.*)", re.I),
        "HTTPS 证书校验失败：$1",
        "SSL/TLS certificate verification failed: $1",
        "如访问企业内网自签名站点，请配置受信任根证书或检查系统代理与系统时间是否正确。",
        False,
    ),
    (
        "E_CONNECTION_REFUSED",
        re.compile(r"(?:ConnectionRefusedError|WinError 10061|ECONNREFUSED|Failed to establish a new connection)[:\s]*(.*)", re.I),
        "无法连接到目标服务端口（服务未启动或被防火墙拦截）：$1",
        "Connection refused by target service: $1",
        "请检查目标服务/数据库/本地浏览器调试端口是否已启动并监听正确地址。",
        True,
    ),
    (
        "E_DNS_FAILED",
        re.compile(r"(?:gaierror|NameResolutionError|getaddrinfo failed|Name or service not known)[:\s]*(.*)", re.I),
        "域名解析失败（网络断开或内网 DNS 不可达）：$1",
        "DNS resolution failed: $1",
        "请检查本机网络连接、VPN 状态或 hosts/DNS 配置后重试。",
        True,
    ),
    (
        "E_JSON_DECODE",
        re.compile(r"(?:JSONDecodeError|Expecting value|Invalid JSON)[:\s]*(.*)", re.I),
        "JSON 格式解析失败（接口返回内容非合法 JSON，可能是 HTML 登录页或空响应）：$1",
        "Invalid JSON response: $1",
        "请打印接口原始响应体与 HTTP 状态码，确认登录态未过期且未返回报错页面。",
        False,
    ),
    (
        "E_EXCEL_CORRUPT",
        re.compile(r"(?:BadZipFile|File is not a zip file|InvalidFileException|Workbook is encrypted)[:\s]*(.*)", re.I),
        "Excel 文件格式不兼容、已加密或并非标准 .xlsx（可能是伪装成 .xlsx 的 .xls/CSV/HTML）：$1",
        "Invalid or encrypted Excel archive: $1",
        "请用 Excel/WPS 重新另存为标准 .xlsx 格式，或先用 OOXML 校验/修复原子检查文件。",
        False,
    ),
    (
        "E_KEY_NOT_FOUND",
        re.compile(r"(?:KeyError|Worksheet .* does not exist)[:\s]*(.*)", re.I),
        "缺少预期的字段键名或工作表名称：$1",
        "Missing expected key or worksheet name: $1",
        "请核对字典字段名、JSON 路径或 Excel Sheet 页名称（注意大小写与首尾空格）。",
        False,
    ),
    (
        "E_TYPE_CONVERT",
        re.compile(r"(?:ValueError: invalid literal|could not convert string to float|TypeError: unsupported operand)[:\s]*(.*)", re.I),
        "数据类型转换或运算不匹配（例如空字符串或带千分位逗号的金额直接参与数值运算）：$1",
        "Data type conversion or operand mismatch: $1",
        "请在运算前先清洗空白/货币符号/千分位逗号，并对空值设置默认值。",
        False,
    ),
    (
        "E_ZERO_DIV",
        re.compile(r"(?:ZeroDivisionError|division by zero)", re.I),
        "发生除数为零的计算错误",
        "Division by zero error",
        "请在除法运算前增加分母非零判断（IF 分母 != 0）。",
        False,
    ),
    (
        "E_SMTP_AUTH",
        re.compile(r"(?:SMTPAuthenticationError|535|Authentication failed|Invalid login)[:\s]*(.*)", re.I),
        "邮箱 SMTP/IMAP 认证失败（QQ/163/企业邮箱需使用授权码而非登录密码）：$1",
        "Email authentication failed: $1",
        "请检查邮箱账号、第三方客户端授权码以及 SSL/TLS 端口（465/993）设置。",
        False,
    ),
    (
        "E_COM_RPC",
        re.compile(r"(?:pywintypes\.com_error|RPC_E_CALL_REJECTED|被呼叫方拒绝接收呼叫|0x80010001)[:\s]*(.*)", re.I),
        "Windows Office COM 调用被拒绝（Office 正处于编辑单元格或弹窗状态）：$1",
        "Windows Office COM call rejected (Office busy or modal dialog open): $1",
        "请确保 Excel/Word 未弹出模态提示框且未停留在单元格输入光标中，建议开启短重试。",
        True,
    ),
    (
        "E_SQLITE_LOCKED",
        re.compile(r"(?:OperationalError: database is locked|database table is locked)", re.I),
        "本地 SQLite 数据库正被并发写入锁定",
        "SQLite database is temporarily locked",
        "请减少高并发同时写入，或稍候重试（已建议开启 WAL 模式）。",
        True,
    ),
    (
        "E_ENCODING",
        re.compile(r"(?:UnicodeDecodeError|UnicodeEncodeError|codec can't decode)[:\s]*(.*)", re.I),
        "文本字符编码不匹配（常见于 GBK/GB18030 文件按 UTF-8 读取）：$1",
        "Text encoding mismatch: $1",
        "请切换文件编码为 utf-8-sig 或 gb18030 后重新读取。",
        False,
    ),
    (
        "E_MEMORY",
        re.compile(r"(?:MemoryError|out of memory|Allocation failed)", re.I),
        "运行内存不足（可能一次性加载了超大表格或大文件）",
        "Out of memory while processing large data",
        "建议改用大表格流式会话（ExcelSessionExt）或 BigDataTable 分块处理。",
        False,
    ),
    (
        "E_MODULE_MISSING",
        re.compile(r"(?:ModuleNotFoundError|No module named)\s*['\"]?([A-Za-z0-9_.\-]+)['\"]?", re.I),
        "缺少 Python 依赖库：$1",
        "Missing Python dependency module: $1",
        "请在 Python 包管理中安装缺失依赖，或运行 `astron-cli doctor` 检查运行环境。",
        False,
    ),
    (
        "E_BROWSER_CLOSED",
        re.compile(r"(?:TargetClosedError|Target page, context or browser has been closed|browser has disconnected)", re.I),
        "目标浏览器窗口或标签页已被关闭或意外断开连接",
        "Target browser page or session was closed",
        "请确认流程未提前关闭浏览器，或在异常捕获后重新附着/打开浏览器会话。",
        True,
    ),
    (
        "E_INDEX_OOB",
        re.compile(r"(?:IndexError: list index out of range|out of range)", re.I),
        "列表或表格下标越界（结果行数少于预期）",
        "Index out of range (fewer items/rows than expected)",
        "请在按下标取值前先校验列表长度或数据表总行数是否大于目标索引。",
        False,
    ),
]


class ErrorTranslator:
    """Translate raw runtime tracebacks/messages into plain-language Chinese & English diagnostics."""

    @classmethod
    def translate(cls, error_text: str, *, lang: str = "zh_CN") -> dict[str, Any]:
        raw = str(error_text or "").strip()
        for code, pattern, tpl_zh, tpl_en, remediation, retryable in _ERROR_RULES:
            m = pattern.search(raw)
            if m:
                g1 = (m.group(1).strip()[:180] if m.lastindex and m.group(1) else "")
                zh = tpl_zh.replace("$1", g1).rstrip("：: ")
                en = tpl_en.replace("$1", g1).rstrip(": ")
                return {
                    "matched": True,
                    "error_code": code,
                    "retryable": retryable,
                    "message_zh": zh,
                    "message_en": en,
                    "friendly_message": en if str(lang).lower().startswith("en") else zh,
                    "remediation": remediation,
                    "raw_excerpt": raw[:300],
                }
        return {
            "matched": False,
            "error_code": "E_UNKNOWN",
            "retryable": False,
            "message_zh": f"流程执行出现未归类异常：{raw[:180]}" if raw else "未知执行异常",
            "message_en": f"Unhandled runtime error: {raw[:180]}" if raw else "Unknown runtime error",
            "friendly_message": raw[:180] or "未知执行异常",
            "remediation": "请结合执行时间线与上下文变量排查，或运行 AstronDoctor 收集脱敏诊断包。",
            "raw_excerpt": raw[:300],
        }


_BANNER_LOCK = threading.Lock()
_BANNER_STATE: dict[str, Any] = {
    "visible": False,
    "title": "",
    "subtitle": "",
    "level": "info",
    "progress_pct": 0,
    "updated_at": 0,
}


class StatusBannerState:
    """In-memory live execution OSD status ticker state for desktop floating subtitle overlay."""

    @staticmethod
    def update(
        *,
        title: str,
        subtitle: str = "",
        level: str = "info",
        progress_pct: int | None = None,
        visible: bool = True,
    ) -> dict[str, Any]:
        with _BANNER_LOCK:
            _BANNER_STATE["visible"] = bool(visible)
            _BANNER_STATE["title"] = str(title or "")
            _BANNER_STATE["subtitle"] = str(subtitle or "")
            _BANNER_STATE["level"] = str(level or "info")
            if progress_pct is not None:
                _BANNER_STATE["progress_pct"] = max(0, min(100, int(progress_pct)))
            _BANNER_STATE["updated_at"] = int(time.time())
            return dict(_BANNER_STATE)

    @staticmethod
    def clear() -> dict[str, Any]:
        with _BANNER_LOCK:
            _BANNER_STATE.update({"visible": False, "title": "", "subtitle": "", "level": "info", "progress_pct": 0, "updated_at": int(time.time())})
            return dict(_BANNER_STATE)

    @staticmethod
    def get() -> dict[str, Any]:
        with _BANNER_LOCK:
            return dict(_BANNER_STATE)
