"""Copilot structured workflows: /spec (RPA requirement breakdown) and /explain (flow documentation generator)."""

from __future__ import annotations

import re
from typing import Any

from astronverse.local_mcp.catalog import AtomicCatalog

_DOMAIN_HINTS: list[tuple[str, list[str], str]] = [
    ("excel_databook", ["excel", "表格", "xlsx", "csv", "databook", "报表", "对账"], "DataBookExt / Excel"),
    ("web_browser", ["网页", "浏览器", "网站", "抓取", "登录", "后台", "订单", "chrome", "cef", "千牛"], "ControlledBrowser / WebScraper / CefBridgeExt"),
    ("email_ews", ["邮件", "邮箱", "imap", "smtp", "exchange", "ews", "附件", "发信"], "EmailEnterpriseExt / EmailExt"),
    ("enterprise_im", ["钉钉", "飞书", "企微", "企业微信", "微信", "群通知"], "DingTalk / Feishu / WeCom"),
    ("finance_erp", ["发票", "税务", "sap", "金蝶", "用友", "soap", "wsdl", "财务", "银行"], "Finance / SoapWebServiceExt / SapAutomation"),
    ("pdf_ocr", ["pdf", "ocr", "识别", "合同", "扫描件", "验证码"], "PdfExt / Vision / CaptchaExt"),
    ("database", ["mysql", "postgres", "oracle", "sql", "数据库", "redis"], "Database"),
]


def generate_rpa_spec(requirement_text: str, catalog: AtomicCatalog | None = None) -> dict[str, Any]:
    """Compile a natural-language business requirement into a structured RPA engineering spec (/spec)."""
    req = str(requirement_text or "").strip()
    if not req:
        raise ValueError("requirement_text is required")
    low = req.lower()

    detected_domains: list[dict[str, str]] = []
    search_terms: list[str] = []
    for dom_id, keywords, component_hint in _DOMAIN_HINTS:
        hits = [kw for kw in keywords if kw in low]
        if hits:
            detected_domains.append({"domain": dom_id, "matched_keywords": ", ".join(hits), "recommended_stack": component_hint})
            search_terms.extend(hits[:2])

    recommended_atomics: list[dict[str, str]] = []
    if catalog is not None:
        seen: set[str] = set()
        for term in (search_terms or [req[:12]])[:6]:
            raw_res = catalog.search(term, limit=4)
            items = raw_res.get("items", raw_res.get("results", [])) if isinstance(raw_res, dict) else list(raw_res)
            for item in items:
                if isinstance(item, dict):
                    aid = str(item.get("key") or item.get("atomic_id") or "")
                    title = str(item.get("title") or aid)
                    comp = str(item.get("component") or "")
                else:
                    aid = str(getattr(item, "key", "") or getattr(item, "atomic_id", ""))
                    title = str(getattr(item, "title", "") or aid)
                    comp = str(getattr(item, "component", "") or "")
                if aid and aid not in seen:
                    seen.add(aid)
                    recommended_atomics.append({
                        "atomic_id": aid,
                        "title": title,
                        "component": comp,
                    })

    # Split requirement sentences into numbered draft stages
    raw_clauses = [c.strip() for c in re.split(r"[，,。.;；\n然后接着再并]+", req) if len(c.strip()) >= 3]
    stages = [{"stage": idx + 1, "objective": clause, "retry_policy": "exponential_backoff(3)"} for idx, clause in enumerate(raw_clauses[:10])]

    risks = [
        {"risk": "目标系统页面改版或元素失效", "mitigation": "启用 SmartLocator / ElementHealer 双保险自愈与失败 GIF 录像回放"},
        {"risk": "长任务网络/UI 死锁卡死", "mitigation": "挂载 ExecutionStuckWatchdog 心跳监控与超时调用栈抓取"},
        {"risk": "账号密钥硬编码泄露", "mitigation": "统一迁入 EnterpriseAssetStore 全局密文资产（AES-256-GCM）"},
    ]

    md_lines = [
        "# RPA 自动化需求规格书（/spec）",
        "",
        f"## 1. 业务目标\n{req}",
        "",
        "## 2. 涉及系统与推荐组件",
        *[f"- **{d['domain']}**（命中：{d['matched_keywords']}）→ `{d['recommended_stack']}`" for d in detected_domains],
        "",
        "## 3. 阶段拆解",
        *[f"{s['stage']}. {s['objective']}（容错：`{s['retry_policy']}`）" for s in stages],
        "",
        "## 4. 风险与防护清单",
        *[f"- {r['risk']}：{r['mitigation']}" for r in risks],
    ]

    return {
        "ok": True,
        "goal": req,
        "domains": detected_domains,
        "stages": stages,
        "recommended_atomics": recommended_atomics[:16],
        "risks": risks,
        "acceptance_criteria": [
            "端到端离线干跑通过静态校验且 0 未绑定变量",
            "全部密钥均托管于全局资产或加密凭据库",
            "关键节点产出可审计日志与结果断言",
        ],
        "markdown": "\n".join(md_lines),
    }


def explain_flow_spec(flow_spec: dict[str, Any], catalog: AtomicCatalog | None = None) -> dict[str, Any]:
    """Generate a human-readable walkthrough, variable map, and dependency graph for a flow (/explain)."""
    spec = dict(flow_spec or {})
    name = str(spec.get("name") or spec.get("flow_id") or "Untitled Flow")
    steps = list(spec.get("steps") or spec.get("nodes") or [])
    variables = dict(spec.get("variables") or {})

    components_used: set[str] = set()
    walkthrough: list[dict[str, Any]] = []
    external_signals: list[str] = []

    for idx, st in enumerate(steps, 1):
        if not isinstance(st, dict):
            continue
        aid = str(st.get("atomic") or st.get("atomic_id") or st.get("key") or "unknown")
        comp = aid.split(".", 1)[0] if "." in aid else aid
        components_used.add(comp)
        meta = catalog.get(aid) if catalog is not None else None
        title = str(st.get("title") or (getattr(meta, "title", "") if meta else "") or aid)
        inputs = dict(st.get("inputs") or st.get("params") or {})
        outputs = st.get("outputs") or st.get("output") or []
        if any(k in aid.lower() for k in ("http", "soap", "email", "ews", "browser", "cef", "feishu", "dingtalk")):
            external_signals.append(f"Step {idx}: {aid}")
        walkthrough.append({
            "step": idx,
            "atomic_id": aid,
            "title": title,
            "input_keys": sorted(inputs.keys()),
            "outputs": outputs if isinstance(outputs, list) else [str(outputs)],
        })

    md_lines = [
        f"# 流程业务说明书（/explain）：{name}",
        "",
        f"- **总步骤数**：{len(walkthrough)}",
        f"- **依赖组件**：{', '.join(sorted(components_used)) or '无'}",
        f"- **声明变量**：{', '.join(sorted(variables.keys())) or '无'}",
        "",
        "## 执行步骤说明",
        *[
            f"{w['step']}. **{w['title']}** (`{w['atomic_id']}`) — 输入: `{', '.join(w['input_keys']) or '-'}`"
            for w in walkthrough
        ],
    ]

    return {
        "ok": True,
        "flow_name": name,
        "step_count": len(walkthrough),
        "components": sorted(components_used),
        "variables": sorted(variables.keys()),
        "external_interactions": external_signals,
        "walkthrough": walkthrough,
        "markdown": "\n".join(md_lines),
    }
