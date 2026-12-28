"""Curated end-to-end RPA flow example patterns and live Excel/DataTable probes for Local MCP."""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

FLOW_EXAMPLE_PATTERNS: list[dict[str, Any]] = [
    {
        "id": "web_scrape_to_excel",
        "title": "内置浏览器网页数据抓取并写入 Excel",
        "category": "browser",
        "tags": ["browser", "chromium", "scrape", "excel", "表格"],
        "summary": "打开内置浏览器访问目标网址，抓取列表数据并批量写入本地 Excel 工作簿。",
        "steps": [
            {"atomic_id": "BrowserSoftware.browser_open", "params": {"url": "{{target_url}}", "browser_type": "chromium"}, "output": "browser"},
            {"atomic_id": "BrowserElement.data_batch", "params": {"browser_obj": "{{browser}}", "element_data": "{{table_locator}}"}, "output": "rows"},
            {"atomic_id": "Excel.create_excel", "params": {"file_path": "{{output_xlsx}}"}, "output": "wb"},
            {"atomic_id": "Excel.write_excel", "params": {"excel": "{{wb}}", "data": "{{rows}}", "start_cell": "A1"}},
            {"atomic_id": "Excel.save_excel", "params": {"excel": "{{wb}}"}},
        ],
    },
    {
        "id": "web_login_captcha_download",
        "title": "网页自动登录 + 本地离线验证码识别 + 下载报表",
        "category": "browser",
        "tags": ["login", "captcha", "ddddocr", "download", "验证码"],
        "summary": "使用内置浏览器打开登录页，本地 ddddocr 离线识别图文验证码并登录下载文件。",
        "steps": [
            {"atomic_id": "BrowserSoftware.browser_open", "params": {"url": "{{login_url}}", "browser_type": "chromium"}, "output": "browser"},
            {"atomic_id": "CaptchaExt.recognize_offline_ddddocr", "params": {"image_source": "{{captcha_img}}"}, "output": "captcha_res"},
            {"atomic_id": "BrowserElement.input", "params": {"browser_obj": "{{browser}}", "element_data": "{{code_input}}", "fill_input": "{{captcha_res.code}}"}},
            {"atomic_id": "BrowserElement.click", "params": {"browser_obj": "{{browser}}", "element_data": "{{submit_btn}}"}},
        ],
    },
    {
        "id": "pdf_invoice_to_excel",
        "title": "批量 PDF 发票解析与 Excel 对账汇总",
        "category": "document",
        "tags": ["pdf", "invoice", "excel", "财务", "发票"],
        "summary": "遍历目录内 PDF 发票，提取表格与关键金额字段后写入汇总 Excel。",
        "steps": [
            {"atomic_id": "PdfExt.get_pdf_tables", "params": {"pdf_path": "{{pdf_file}}", "page_numbers": "all"}, "output": "tables"},
            {"atomic_id": "Excel.open_excel", "params": {"file_path": "{{report_xlsx}}"}, "output": "wb"},
            {"atomic_id": "Excel.write_excel", "params": {"excel": "{{wb}}", "data": "{{tables}}", "start_cell": "A2"}},
        ],
    },
    {
        "id": "im_bot_trigger_flow",
        "title": "企微/钉钉/飞书长连接机器人触发并流式回传进度",
        "category": "im",
        "tags": ["wecom", "dingtalk", "feishu", "bot", "websocket", "企微", "钉钉", "飞书"],
        "summary": "解析 IM 长连接消息参数，执行查询任务并构造流式 Markdown/卡片回复。",
        "steps": [
            {"atomic_id": "WeComBotStream.parse_aibot_event", "params": {"event_frame": "{{raw_event}}"}, "output": "evt"},
            {"atomic_id": "WeComBotStream.build_stream_reply", "params": {"content": "任务完成：{{evt.text}}", "finish": True}, "output": "reply"},
        ],
    },
    {
        "id": "excel_merge_summary",
        "title": "多工作簿 Excel 合并去重与公式转值",
        "category": "excel",
        "tags": ["excel", "merge", "dedup", "formula", "汇总"],
        "summary": "读取多份 Excel 报表合并为总表，执行公式转静态值并保存。",
        "steps": [
            {"atomic_id": "ExcelExt.formulas_to_values", "params": {"file_path": "{{src_xlsx}}", "output_path": "{{dst_xlsx}}"}, "output": "res"},
        ],
    },
    {
        "id": "cloud_sheet_sync",
        "title": "WPS 在线表格 / 飞书多维表格同步本地数据",
        "category": "cloudsheet",
        "tags": ["wps", "feishu", "bitable", "dingtalk", "在线表格"],
        "summary": "读取在线表格记录并与本地 Excel/数据库双向同步。",
        "steps": [
            {"atomic_id": "Feishu.get_tenant_access_token", "params": {"app_id": "{{app_id}}", "app_secret": "{{app_secret}}"}, "output": "token"},
            {"atomic_id": "Feishu.bitable_list_records", "params": {"tenant_access_token": "{{token}}", "app_token": "{{app_token}}", "table_id": "{{table_id}}"}, "output": "records"},
        ],
    },
    {
        "id": "desktop_form_autofill",
        "title": "Windows 桌面客户端表单批量自动录入",
        "category": "desktop",
        "tags": ["win32", "uia", "window", "桌面", "表单"],
        "summary": "激活目标桌面软件窗口，按行遍历 Excel 并通过 WinEle 控件录入提交。",
        "steps": [
            {"atomic_id": "Window.top", "params": {"pick": "{{app_window}}"}},
            {"atomic_id": "WinEle.input_text_ele", "params": {"pick": "{{input_ctrl}}", "text": "{{row_value}}"}},
            {"atomic_id": "WinEle.click_element", "params": {"pick": "{{save_btn}}"}},
        ],
    },
    {
        "id": "ocr_screen_automation",
        "title": "多引擎离线 OCR 识别屏幕文本并点击",
        "category": "vision",
        "tags": ["ocr", "rapidocr", "wechat_ocr", "click", "视觉"],
        "summary": "无 DOM/UIA 场景下使用多引擎离线 OCR 自动降级识别屏幕文字并精准点击。",
        "steps": [
            {"atomic_id": "OfflineOCR.recognize_image_multi_engine", "params": {"image_path": "{{shot_path}}", "engine": "auto"}, "output": "ocr_res"},
            {"atomic_id": "OfflineOCR.click_text_ocr", "params": {"target_text": "确认提交"}},
        ],
    },
    {
        "id": "db_report_email",
        "title": "数据库（MySQL/PostgreSQL/达梦）定时出数并邮件发送",
        "category": "database",
        "tags": ["database", "sql", "dmPython", "mysql", "email", "达梦"],
        "summary": "连接关系型数据库执行 SQL 查询，将结果导出为报表并通过邮件发送。",
        "steps": [
            {"atomic_id": "Database.connect_database", "params": {"database_type": "dm", "host": "{{db_host}}", "port": 5236, "user": "{{db_user}}", "password": "{{db_pass}}"}, "output": "conn"},
            {"atomic_id": "Database.exec_query", "params": {"database_obj": "{{conn}}", "sql": "{{query_sql}}"}, "output": "rows"},
        ],
    },
    {
        "id": "photoshop_batch_ecommerce",
        "title": "Photoshop 智能对象批量换图 + 执行动作 + WebP 导出",
        "category": "photoshop",
        "tags": ["photoshop", "ecommerce", "smart_object", "webp", "电商", "美工"],
        "summary": "打开 PSD 模板，替换智能对象与文案图层，播放动作并批量导出电商 WebP 主图。",
        "steps": [
            {"atomic_id": "Photoshop.open_document", "params": {"psd_path": "{{tpl_psd}}"}, "output": "doc"},
            {"atomic_id": "PhotoshopExt.replace_smart_object_contents", "params": {"doc": "{{doc}}", "layer_name": "主图智能对象", "replacement_image_path": "{{sku_img}}"}},
            {"atomic_id": "PhotoshopExt.play_action", "params": {"doc_or_app": "{{doc}}", "action_name": "电商锐化", "action_set": "默认动作"}},
            {"atomic_id": "PhotoshopExt.batch_export_web_images", "params": {"doc": "{{doc}}", "output_dir": "{{out_dir}}", "image_format": "webp", "quality": 85}},
        ],
    },
    {
        "id": "curl_api_to_storage",
        "title": "浏览器 cURL 抓包回放并上传至对象存储（S3/OSS/七牛云）",
        "category": "network",
        "tags": ["curl", "http", "s3", "oss", "qiniu", "接口", "对象存储"],
        "summary": "直接粘贴浏览器复制的 cURL 执行接口拉取文件，断点续传下载并上传对象存储。",
        "steps": [
            {"atomic_id": "CurlStorageExt.execute_curl_command", "params": {"curl_cmd": "{{raw_curl}}"}, "output": "api_resp"},
            {"atomic_id": "CurlStorageExt.resumable_download", "params": {"url": "{{download_url}}", "output_path": "{{local_file}}"}, "output": "dl"},
            {"atomic_id": "CurlStorageExt.s3_compatible_upload", "params": {"endpoint_url": "{{oss_endpoint}}", "access_key": "{{ak}}", "secret_key": "{{sk}}", "bucket_name": "{{bucket}}", "local_path": "{{dl.path}}"}},
        ],
    },
    {
        "id": "mobile_adb_automation",
        "title": "Android 手机 ADB 控件拾取与自动化操作",
        "category": "mobile",
        "tags": ["android", "adb", "mobile", "手机"],
        "summary": "枚举已连接 Android 设备，按 XPath 点击控件并截屏存档。",
        "steps": [
            {"atomic_id": "MobileDevice.list_devices", "params": {}, "output": "devices"},
            {"atomic_id": "MobileDevice.click_element", "params": {"serial": "{{serial}}", "xpath": "//*[@text='确定']"}},
        ],
    },
    {
        "id": "pdf_stamp_encrypt_toc",
        "title": "合同 PDF 批量盖章 + 写书签目录 + 加密归档",
        "category": "document",
        "tags": ["pdf", "stamp", "encrypt", "bookmark", "合同", "盖章"],
        "summary": "对合同 PDF 自动盖章、写入章节书签目录并设置访问密码加密输出。",
        "steps": [
            {"atomic_id": "PdfExt.add_image_stamp", "params": {"pdf_path": "{{src_pdf}}", "output_path": "{{stamped_pdf}}", "stamp_image_path": "{{seal_png}}", "page_numbers": "1"}},
            {"atomic_id": "PdfExt.set_bookmarks", "params": {"pdf_path": "{{stamped_pdf}}", "output_path": "{{toc_pdf}}", "bookmarks": [{"level": 1, "title": "合同正文", "page": 1}]}},
            {"atomic_id": "PdfExt.encrypt_pdf", "params": {"pdf_path": "{{toc_pdf}}", "output_path": "{{final_pdf}}", "user_password": "{{pdf_pwd}}"}},
        ],
    },
    {
        "id": "ai_nlp_classify_extract",
        "title": "离线 NLP / 大模型文本实体抽取与工单自动分派",
        "category": "ai",
        "tags": ["ai", "nlp", "llm", "extract", "sentiment", "工单"],
        "summary": "使用离线 NLP 提取金额/手机号/情绪极性，或调用 LLM 抽取结构化 JSON 写入系统。",
        "steps": [
            {"atomic_id": "OfflineNLP.extract_entities", "params": {"text": "{{ticket_body}}"}, "output": "entities"},
            {"atomic_id": "OfflineNLP.analyze_sentiment", "params": {"text": "{{ticket_body}}"}, "output": "sentiment"},
        ],
    },
    {
        "id": "sap_gui_batch_posting",
        "title": "SAP GUI 凭证批量录入与状态回写",
        "category": "enterprise",
        "tags": ["sap", "erp", "finance", "凭证"],
        "summary": "连接本机 SAP GUI 会话，进入事务码并批量填写行项目。",
        "steps": [
            {"atomic_id": "SapAutomation.start_transaction", "params": {"tcode": "FB50"}},
            {"atomic_id": "SapAutomation.set_text", "params": {"element_id": "{{field_id}}", "text": "{{amount}}"}},
        ],
    },
    {
        "id": "folder_watch_unzip_ingest",
        "title": "目录文件监听 + 自动解压 RAR/ZIP + 数据入库",
        "category": "system",
        "tags": ["file", "watch", "zip", "rar", "archive", "触发器"],
        "summary": "监听目录新到压缩包，自动解压并批量读取内部数据文件。",
        "steps": [
            {"atomic_id": "Archive.extract_archive", "params": {"archive_path": "{{incoming_file}}", "output_dir": "{{extract_dir}}"}, "output": "extracted"},
        ],
    },
]


def search_flow_patterns(
    query: str = "",
    category: str = "",
    limit: int = 5,
) -> dict[str, Any]:
    """Search curated end-to-end RPA flow example patterns for AI few-shot grounding."""
    q = str(query or "").strip().lower()
    cat = str(category or "").strip().lower()

    scored: list[tuple[int, dict[str, Any]]] = []
    for pat in FLOW_EXAMPLE_PATTERNS:
        if cat and pat["category"].lower() != cat:
            continue
        if not q:
            scored.append((1, pat))
            continue
        score = 0
        if q in pat["id"].lower() or q in pat["title"].lower():
            score += 5
        if q in pat["summary"].lower():
            score += 3
        for tag in pat["tags"]:
            if q in tag.lower() or tag.lower() in q:
                score += 4
        for token in q.split():
            if len(token) >= 2 and (
                token in pat["title"].lower()
                or token in pat["summary"].lower()
                or any(token in t.lower() for t in pat["tags"])
            ):
                score += 2
        if score > 0:
            scored.append((score, pat))

    scored.sort(key=lambda item: (-item[0], item[1]["id"]))
    items = [p for _, p in scored[: max(1, min(int(limit), len(FLOW_EXAMPLE_PATTERNS)))]]
    return {
        "total_available": len(FLOW_EXAMPLE_PATTERNS),
        "count": len(items),
        "categories": sorted({p["category"] for p in FLOW_EXAMPLE_PATTERNS}),
        "patterns": items,
    }


def _infer_col_type(values: list[Any]) -> str:
    non_empty = [v for v in values if v is not None and str(v).strip() != ""]
    if not non_empty:
        return "empty"
    if all(isinstance(v, bool) for v in non_empty):
        return "bool"
    if all(isinstance(v, int) and not isinstance(v, bool) for v in non_empty):
        return "int"
    if all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in non_empty):
        return "float"
    return "str"


def inspect_excel_workbook(
    file_path: str,
    sheet_name: str = "",
    max_rows: int = 5,
    max_cols: int = 30,
) -> dict[str, Any]:
    """Inspect a local Excel (``.xlsx``/``.xlsm``) or CSV workbook's sheets, headers, and sample rows."""
    path = Path(file_path).expanduser().resolve()
    if not path.is_file():
        raise FileNotFoundError(f"Workbook not found: {path}")

    row_limit = max(1, min(int(max_rows), 50))
    col_limit = max(1, min(int(max_cols), 100))

    if path.suffix.lower() == ".csv":
        with open(path, encoding="utf-8-sig", newline="") as fh:
            reader = list(csv.reader(fh))
        headers = [str(c) for c in (reader[0][:col_limit] if reader else [])]
        data_rows = [r[:col_limit] for r in reader[1:]]
        sample = data_rows[:row_limit]
        col_types = {
            (headers[i] if i < len(headers) else f"col_{i + 1}"): _infer_col_type(
                [r[i] for r in sample if i < len(r)]
            )
            for i in range(len(headers))
        }
        return {
            "file": str(path),
            "format": "csv",
            "sheet_names": [path.stem],
            "active_sheet": path.stem,
            "row_count": len(reader),
            "col_count": len(headers),
            "headers": headers,
            "column_types": col_types,
            "sample_rows": sample,
        }

    try:
        import openpyxl
    except ImportError as exc:
        raise RuntimeError("openpyxl 未安装，无法探测 Excel 工作簿。") from exc

    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        sheet_names = list(wb.sheetnames)
        if not sheet_names:
            return {"file": str(path), "format": "xlsx", "sheet_names": [], "row_count": 0, "headers": [], "sample_rows": []}
        target = sheet_name.strip() if sheet_name.strip() in sheet_names else sheet_names[0]
        ws = wb[target]
        all_preview: list[list[Any]] = []
        total_rows = 0
        for row in ws.iter_rows(values_only=True):
            total_rows += 1
            if len(all_preview) < row_limit + 1:
                all_preview.append([cell for cell in list(row)[:col_limit]])
        headers = [str(c) if c is not None else f"col_{i + 1}" for i, c in enumerate(all_preview[0])] if all_preview else []
        sample = [[(str(v) if not isinstance(v, (type(None), bool, int, float, str)) else v) for v in r] for r in all_preview[1:]]
        col_types = {
            headers[i]: _infer_col_type([r[i] for r in sample if i < len(r)])
            for i in range(len(headers))
        }
        return {
            "file": str(path),
            "format": path.suffix.lstrip(".").lower(),
            "sheet_names": sheet_names,
            "active_sheet": target,
            "row_count": total_rows,
            "col_count": len(headers),
            "headers": headers,
            "column_types": col_types,
            "sample_rows": sample,
        }
    finally:
        wb.close()


def inspect_datatable_file(
    file_path: str,
    max_rows: int = 5,
) -> dict[str, Any]:
    """Inspect a local JSON/CSV DataTable file and return schema, row count, and sample rows."""
    path = Path(file_path).expanduser().resolve()
    if not path.is_file():
        raise FileNotFoundError(f"DataTable file not found: {path}")
    row_limit = max(1, min(int(max_rows), 50))
    if path.suffix.lower() == ".csv":
        return inspect_excel_workbook(str(path), max_rows=row_limit)

    raw = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(raw, dict) and "columns" in raw and "rows" in raw:
        cols = [str(c) for c in raw["columns"]]
        rows = list(raw["rows"])
    elif isinstance(raw, list) and raw and isinstance(raw[0], dict):
        cols = list(raw[0].keys())
        rows = raw
    elif isinstance(raw, list):
        cols = [f"col_{i + 1}" for i in range(len(raw[0]))] if raw and isinstance(raw[0], list) else []
        rows = raw
    else:
        cols = list(raw.keys()) if isinstance(raw, dict) else []
        rows = [raw]

    sample = rows[:row_limit]
    return {
        "file": str(path),
        "format": "json",
        "columns": cols,
        "row_count": len(rows),
        "sample_rows": sample,
    }
