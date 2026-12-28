"""20 ready-to-use enterprise RPA business scenario templates across 6 industries."""

from __future__ import annotations

import copy
from typing import Any

SCENARIO_TEMPLATES: list[dict[str, Any]] = [
    {
        "template_id": "fin_bank_reconcile",
        "name": "银企流水与总账自动对账",
        "category": "财务税务",
        "description": "清洗工农中建招/支付宝/微信流水并与 ERP 总账自动勾稽，输出未达账项清单。",
        "required_params": ["bank_csv", "ledger_csv", "report_xlsx"],
        "tags": ["银行流水", "对账", "财务"],
        "nodes": [
            {"atomic_id": "FinanceExt.normalize_bank_statement", "params": {"rows_or_csv_path": "{{bank_csv}}", "channel_name": "bank"}, "output": "bank_rows"},
            {"atomic_id": "FinanceExt.reconcile_bank_vs_ledger", "params": {"bank_rows": "{{bank_rows}}", "ledger_rows": "{{ledger_csv}}"}, "output": "reconcile_res"},
        ],
    },
    {
        "template_id": "fin_invoice_dedup_voucher",
        "name": "数电发票批量查重与金蝶/用友凭证生成",
        "category": "财务税务",
        "description": "批量解析目录内电子发票，查重验税率后自动生成借贷平衡记账凭证 CSV。",
        "required_params": ["invoice_dir", "voucher_csv"],
        "tags": ["发票", "金蝶", "用友", "凭证"],
        "nodes": [
            {"atomic_id": "FinanceExt.batch_dedup_invoices", "params": {"invoices": "{{invoice_list}}"}, "output": "audit_res"},
            {"atomic_id": "FinanceExt.generate_erp_voucher", "params": {"voucher_date": "{{today}}", "voucher_word": "记", "entries": "{{entries}}", "output_csv_path": "{{voucher_csv}}"}, "output": "voucher"},
        ],
    },
    {
        "template_id": "fin_ar_aging_alert",
        "name": "应收账款账龄分析与超期催收邮件",
        "category": "财务税务",
        "description": "按 0-30/31-60/61-90/90+ 天统计客户账龄，对超期账款自动发送提醒邮件。",
        "required_params": ["receivables_csv", "smtp_host"],
        "tags": ["账龄", "催收", "邮件"],
        "nodes": [
            {"atomic_id": "FinanceExt.build_aging_report", "params": {"receivables": "{{receivables}}"}, "output": "aging"},
            {"atomic_id": "EmailExt.send_html_email", "params": {"smtp_host": "{{smtp_host}}", "subject": "账龄超期预警"}, "output": "mail_res"},
        ],
    },
    {
        "template_id": "fin_contract_stamp_encrypt",
        "name": "合同 PDF 批量盖章、加书签与加密归档",
        "category": "财务税务",
        "description": "自动给合同 PDF 指定页盖电子章、写入目录书签并设置打开密码归档。",
        "required_params": ["pdf_path", "seal_png", "pdf_password"],
        "tags": ["PDF", "盖章", "加密"],
        "nodes": [
            {"atomic_id": "PdfExt.add_image_stamp", "params": {"pdf_path": "{{pdf_path}}", "output_path": "stamped.pdf", "stamp_image_path": "{{seal_png}}"}, "output": "stamped"},
            {"atomic_id": "PdfExt.encrypt_pdf", "params": {"pdf_path": "{{stamped}}", "output_path": "final.pdf", "user_password": "{{pdf_password}}"}, "output": "encrypted"},
        ],
    },
    {
        "template_id": "ec_order_shipping_reconcile",
        "name": "多平台电商订单与快递发货清单自动对账",
        "category": "电商运营",
        "description": "交叉核对淘宝/抖店/拼多多订单与快递单，自动揪出未发货、少发与金额差异。",
        "required_params": ["orders_file", "shipments_file"],
        "tags": ["电商", "发货", "对账"],
        "nodes": [
            {"atomic_id": "EcommerceExt.reconcile_shipping_orders", "params": {"orders": "{{orders}}", "shipments": "{{shipments}}"}, "output": "reconcile"},
            {"atomic_id": "EcommerceExt.generate_picking_manifest", "params": {"orders": "{{orders}}", "output_csv_path": "picking.csv"}, "output": "manifest"},
        ],
    },
    {
        "template_id": "ec_multishop_fingerprint_scrape",
        "name": "跨境多店铺指纹浏览器防关联巡检",
        "category": "电商运营",
        "description": "通过比特/AdsPower 指纹浏览器接管多店铺后台，拦截 XHR 接口拉取订单与余额。",
        "required_params": ["profile_id", "api_base"],
        "tags": ["指纹浏览器", "跨境", "比特浏览器", "AdsPower"],
        "nodes": [
            {"atomic_id": "FingerprintBrowser.open_bitbrowser", "params": {"profile_id": "{{profile_id}}", "api_base": "{{api_base}}"}, "output": "sess"},
            {"atomic_id": "FingerprintBrowser.filter_network_xhr_responses", "params": {"captured_events": "{{events}}", "url_pattern": "/api/orders"}, "output": "orders"},
        ],
    },
    {
        "template_id": "ec_review_negative_alert",
        "name": "电商差评监控与企微/钉钉实时告警",
        "category": "电商运营",
        "description": "自动提取破损/物流慢/漏发等差评标签，实时推送告警卡片到运营群。",
        "required_params": ["reviews_source", "webhook_url"],
        "tags": ["差评", "告警", "企微"],
        "nodes": [
            {"atomic_id": "EcommerceExt.detect_negative_review_alerts", "params": {"reviews": "{{reviews}}"}, "output": "alerts"},
            {"atomic_id": "WeCom.send_webhook_markdown", "params": {"webhook_url": "{{webhook_url}}", "markdown_content": "{{alerts}}"}, "output": "sent"},
        ],
    },
    {
        "template_id": "ec_ps_batch_main_image",
        "name": "Photoshop 电商主图智能对象批量换图出 WebP",
        "category": "电商运营",
        "description": "批量替换 PSD 智能对象商品图、执行预设动作并导出电商 WebP 主图。",
        "required_params": ["psd_path", "sku_img", "output_dir"],
        "tags": ["Photoshop", "美工", "WebP"],
        "nodes": [
            {"atomic_id": "Photoshop.open_document", "params": {"psd_path": "{{psd_path}}"}, "output": "doc"},
            {"atomic_id": "PhotoshopExt.replace_smart_object_contents", "params": {"doc": "{{doc}}", "layer_name": "主图", "replacement_image_path": "{{sku_img}}"}, "output": "replaced"},
            {"atomic_id": "PhotoshopExt.batch_export_web_images", "params": {"doc": "{{doc}}", "output_dir": "{{output_dir}}", "image_format": "webp"}, "output": "files"},
        ],
    },
    {
        "template_id": "ec_sku_margin_settlement",
        "name": "SKU 毛利清洗预警与平台结算利润核算",
        "category": "电商运营",
        "description": "清洗 SKU 价格库存，预警低库存商品并核算扣除佣金与运费后的净结算利润。",
        "required_params": ["sku_rows", "commission_rate"],
        "tags": ["SKU", "毛利", "结算"],
        "nodes": [
            {"atomic_id": "EcommerceExt.clean_sku_catalog", "params": {"sku_rows": "{{sku_rows}}", "low_stock_threshold": 10}, "output": "sku_summary"},
            {"atomic_id": "EcommerceExt.compute_platform_settlement", "params": {"orders": "{{orders}}", "commission_rate": "{{commission_rate}}"}, "output": "settlement"},
        ],
    },
    {
        "template_id": "hr_payslip_html_mailer",
        "name": "人事工资条自动拆分并加密发送 HTML 邮件",
        "category": "人事行政",
        "description": "读取月度薪资总表，按员工逐一生成精美 HTML 工资条邮件自动群发。",
        "required_params": ["salary_xlsx", "smtp_host"],
        "tags": ["工资条", "人事", "邮件"],
        "nodes": [
            {"atomic_id": "Excel.open_excel", "params": {"file_path": "{{salary_xlsx}}"}, "output": "wb"},
            {"atomic_id": "EmailExt.send_html_email", "params": {"smtp_host": "{{smtp_host}}", "subject": "本月工资条明细"}, "output": "sent"},
        ],
    },
    {
        "template_id": "hr_resume_pdf_intake",
        "name": "招聘邮箱简历附件自动下载与 PDF 文本解析入表",
        "category": "人事行政",
        "description": "筛选 IMAP 邮箱中的应聘邮件，批量下载 PDF 简历提取正文并登记候选人台账。",
        "required_params": ["imap_host", "download_dir"],
        "tags": ["简历", "招聘", "IMAP"],
        "nodes": [
            {"atomic_id": "EmailExt.fetch_emails_filtered", "params": {"imap_host": "{{imap_host}}", "subject_contains": "应聘", "unread_only": True}, "output": "mails"},
            {"atomic_id": "EmailExt.download_attachments", "params": {"imap_host": "{{imap_host}}", "output_dir": "{{download_dir}}", "filename_pattern": "*.pdf"}, "output": "pdfs"},
        ],
    },
    {
        "template_id": "hr_meeting_audio_minutes",
        "name": "会议录音离线转文字（STT）并生成字幕与纪要",
        "category": "人事行政",
        "description": "使用离线 Whisper/FunASR 将会议音频转为带时间戳的 SRT 字幕和纯文本纪要。",
        "required_params": ["audio_path", "output_srt"],
        "tags": ["语音转文字", "会议纪要", "多模态"],
        "nodes": [
            {"atomic_id": "SpeechExt.speech_to_text_offline", "params": {"audio_path": "{{audio_path}}", "language": "zh"}, "output": "stt"},
            {"atomic_id": "SpeechExt.extract_or_generate_srt", "params": {"segments": "{{stt.segments}}", "output_srt_path": "{{output_srt}}"}, "output": "srt_path"},
        ],
    },
    {
        "template_id": "cs_wechat_qianniu_autoreply",
        "name": "微信/千牛桌面客服未读监听与规则自动回复",
        "category": "客户服务",
        "description": "监测微信/千牛桌面端未读红点，按关键词规则表自动回复物流/退换货咨询。",
        "required_params": ["app_name", "rules"],
        "tags": ["微信", "千牛", "自动回复"],
        "nodes": [
            {"atomic_id": "DesktopIMExt.detect_unread_chats", "params": {"app_name": "{{app_name}}"}, "output": "unread"},
            {"atomic_id": "DesktopIMExt.auto_reply_by_rules", "params": {"incoming_text": "{{msg}}", "rules": "{{rules}}"}, "output": "reply"},
        ],
    },
    {
        "template_id": "cs_im_bot_remote_trigger",
        "name": "企微/钉钉/飞书免公网长连接机器人指令触发",
        "category": "客户服务",
        "description": "通过免公网 IM 长连接接收团队指令，触发本机查询并流式回传 Markdown 卡片。",
        "required_params": ["event_frame"],
        "tags": ["企微", "飞书", "钉钉", "ChatOps"],
        "nodes": [
            {"atomic_id": "WeComBotStream.parse_aibot_event", "params": {"event_frame": "{{event_frame}}"}, "output": "evt"},
            {"atomic_id": "WeComBotStream.build_stream_reply", "params": {"content": "已处理请求：{{evt.text}}", "finish": True}, "output": "reply"},
        ],
    },
    {
        "template_id": "cs_ticket_nlp_routing",
        "name": "客服工单情绪识别与紧急件自动分派",
        "category": "客户服务",
        "description": "使用离线 NLP 识别工单情绪极性与金额/手机号实体，自动升级投诉工单。",
        "required_params": ["ticket_text"],
        "tags": ["NLP", "工单", "客服"],
        "nodes": [
            {"atomic_id": "OfflineNLP.analyze_sentiment", "params": {"text": "{{ticket_text}}"}, "output": "sentiment"},
            {"atomic_id": "OfflineNLP.extract_entities", "params": {"text": "{{ticket_text}}"}, "output": "entities"},
        ],
    },
    {
        "template_id": "sales_web_leads_pagination",
        "name": "内置浏览器跨页采集线索并防断点入表",
        "category": "销售营销",
        "description": "使用内置 Chromium 双轨引擎跨页抓取公开名录，配合 Checkpoint 断点续跑不丢数据。",
        "required_params": ["target_url", "output_xlsx"],
        "tags": ["采集", "线索", "内置浏览器"],
        "nodes": [
            {"atomic_id": "ReliabilityOps.checkpoint_init", "params": {"job_id": "leads_scrape", "total_items": 100}, "output": "cp"},
            {"atomic_id": "BrowserSoftware.browser_open", "params": {"url": "{{target_url}}", "browser_type": "chromium"}, "output": "browser"},
        ],
    },
    {
        "template_id": "sales_wechat_vip_broadcast",
        "name": "桌面微信 VIP 客户防风控个性化群发通知",
        "category": "销售营销",
        "description": "按客户名单渲染称呼与专属活动内容，带随机防风控延时批量发送微信通知。",
        "required_params": ["recipients", "message_template"],
        "tags": ["微信群发", "营销", "CRM"],
        "nodes": [
            {"atomic_id": "DesktopIMExt.batch_send_messages", "params": {"app_name": "wechat", "recipients": "{{recipients}}", "message_template": "{{message_template}}", "min_delay_sec": 1.2, "max_delay_sec": 3.0}, "output": "report"},
        ],
    },
    {
        "template_id": "data_million_row_sql_report",
        "name": "百万行多 CSV/Excel 大表 SQL 聚合出数",
        "category": "数据报表",
        "description": "使用流式只读转换 + DuckDB/SQLite 引擎对十万级以上报表执行跨表 JOIN/GROUP BY。",
        "required_params": ["folder_path", "sql", "output_csv"],
        "tags": ["大数据", "SQL", "DuckDB", "百万行"],
        "nodes": [
            {"atomic_id": "BigDataTable.merge_csv_folder", "params": {"folder_path": "{{folder_path}}", "output_csv": "merged.csv"}, "output": "merged"},
            {"atomic_id": "BigDataTable.sql_query_files", "params": {"sql": "{{sql}}", "tables": {"all_data": "merged.csv"}, "output_csv": "{{output_csv}}"}, "output": "query_res"},
        ],
    },
    {
        "template_id": "data_curl_sync_to_oss",
        "name": "浏览器 cURL 抓包回放 + 断点续传下载 + OSS/七牛归档",
        "category": "数据报表",
        "description": "直接回放浏览器复制的 cURL 获取导出链接，断点续传下载并归档到对象存储。",
        "required_params": ["curl_cmd", "bucket_name"],
        "tags": ["cURL", "OSS", "七牛云", "归档"],
        "nodes": [
            {"atomic_id": "CurlStorageExt.execute_curl_command", "params": {"curl_cmd": "{{curl_cmd}}"}, "output": "resp"},
            {"atomic_id": "CurlStorageExt.resumable_download", "params": {"url": "{{download_url}}", "output_path": "archive.bin"}, "output": "dl"},
        ],
    },
    {
        "template_id": "data_unattended_blackbox_print",
        "name": "无人值守报表生成 + 全局弹窗守护 + 静默自动打印",
        "category": "数据报表",
        "description": "启动后台弹窗守护防止夜间卡死，生成日报后自动静默发送到办公打印机，报错留存黑匣子快照。",
        "required_params": ["report_pdf", "printer_name"],
        "tags": ["无人值守", "静默打印", "黑匣子"],
        "nodes": [
            {"atomic_id": "ReliabilityOps.start_popup_watcher", "params": {"rules": [{"name": "关闭更新", "title_regex": "更新|广告", "action": "close"}]}, "output": "watcher"},
            {"atomic_id": "OfficeSystemExt.silent_print_file", "params": {"file_path": "{{report_pdf}}", "printer_name": "{{printer_name}}", "copies": 1}, "output": "printed"},
            {"atomic_id": "ReliabilityOps.stop_popup_watcher", "params": {"watcher_id": "{{watcher.watcher_id}}"}, "output": "stats"},
        ],
    },
]


def list_scenario_templates(category: str = "", query: str = "") -> dict[str, Any]:
    cat = str(category or "").strip()
    q = str(query or "").strip().lower()
    matched: list[dict[str, Any]] = []
    for tpl in SCENARIO_TEMPLATES:
        if cat and tpl["category"] != cat:
            continue
        if q:
            hay = " ".join([tpl["template_id"], tpl["name"], tpl["category"], tpl["description"], " ".join(tpl["tags"])]).lower()
            if q not in hay:
                continue
        matched.append(
            {
                "template_id": tpl["template_id"],
                "name": tpl["name"],
                "category": tpl["category"],
                "description": tpl["description"],
                "required_params": list(tpl["required_params"]),
                "tags": list(tpl["tags"]),
                "step_count": len(tpl["nodes"]),
            }
        )
    return {
        "total": len(SCENARIO_TEMPLATES),
        "count": len(matched),
        "categories": sorted({t["category"] for t in SCENARIO_TEMPLATES}),
        "templates": matched,
    }


def instantiate_scenario_template(template_id: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
    tpl = next((t for t in SCENARIO_TEMPLATES if t["template_id"] == template_id), None)
    if tpl is None:
        raise KeyError(f"Scenario template '{template_id}' not found")
    vals = {str(k): v for k, v in (params or {}).items()}

    def _subst(obj: Any) -> Any:
        if isinstance(obj, str):
            out = obj
            for k, v in vals.items():
                if out == f"{{{{{k}}}}}":
                    return v
                out = out.replace(f"{{{{{k}}}}}", str(v))
            return out
        if isinstance(obj, list):
            return [_subst(x) for x in obj]
        if isinstance(obj, dict):
            return {k: _subst(v) for k, v in obj.items()}
        return obj

    nodes = _subst(copy.deepcopy(tpl["nodes"]))
    return {
        "template_id": tpl["template_id"],
        "name": tpl["name"],
        "category": tpl["category"],
        "nodes": nodes,
        "node_count": len(nodes),
    }
