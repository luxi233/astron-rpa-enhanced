"""Static flow quality/security checker and Copilot workflow commands (spec/explain/appreview).

Combines static compiler-grade validation (checking atomics, kwargs, dataflow,
hardcoded credentials, and retry resilience) with structured Copilot authoring
commands so Agents and humans can design, explain, and audit RPA workflows.
"""

from __future__ import annotations

import re
from typing import Any

from astronverse.local_mcp.catalog import AtomicCatalog, AtomicSpec
from astronverse.local_mcp.dsl_engine import WorkflowDslEngine
from astronverse.local_mcp.flow_schema import (
    ErrorStrategy,
    FlowSpec,
    FlowValidationIssue,
    FlowValidator,
)
from pydantic import BaseModel, Field

_VAR_REF_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")
_SECRET_NAME_TOKENS = (
    "password",
    "passwd",
    "pwd",
    "secret",
    "token",
    "api_key",
    "apikey",
    "access_key",
    "private_key",
    "cookie",
    "auth",
    "credential",
)
_SECRET_VALUE_PREFIXES = ("sk-", "ghp_", "xoxb-", "cli_", "Bearer ", "Basic ")
_EXTERNAL_IO_GROUPS = {
    "Agent",
    "AIOps",
    "Browser",
    "BrowserElement",
    "BrowserSoftware",
    "ChatAI",
    "CloudSheet",
    "ContractAI",
    "ControlledBrowser",
    "Database",
    "DesktopIM",
    "DingTalk",
    "DingTalkStream",
    "DocumentAI",
    "EcommerceOps",
    "Email",
    "Enterprise",
    "Feishu",
    "FinanceOps",
    "FtpTransfer",
    "Http",
    "Mail",
    "MobileDevice",
    "Network",
    "OpenApi",
    "RecruitAI",
    "SapAutomation",
    "ScreenAgent",
    "SemanticAI",
    "WebScraper",
    "WeCom",
    "WPSOnline",
    "WpsOnlineSheet",
}
_KEYWORD_TO_COMPONENTS: dict[str, list[str]] = {
    "网页": ["astronverse-browser"],
    "浏览器": ["astronverse-browser"],
    "爬虫": ["astronverse-browser"],
    "browser": ["astronverse-browser"],
    "web": ["astronverse-browser"],
    "cdp": ["astronverse-browser"],
    "excel": ["astronverse-excel"],
    "表格": [
        "astronverse-excel",
        "astronverse-wpsonline",
        "astronverse-cloudsheet",
        "astronverse-feishu",
        "astronverse-dingtalk",
    ],
    "在线表格": ["astronverse-wpsonline", "astronverse-cloudsheet", "astronverse-feishu", "astronverse-dingtalk"],
    "云表格": ["astronverse-cloudsheet", "astronverse-wpsonline"],
    "多维表格": ["astronverse-cloudsheet", "astronverse-feishu", "astronverse-dingtalk"],
    "腾讯文档": ["astronverse-cloudsheet"],
    "word": ["astronverse-word"],
    "docx": ["astronverse-word"],
    "ppt": ["astronverse-ppt"],
    "演示文稿": ["astronverse-ppt"],
    "幻灯片": ["astronverse-ppt"],
    "wps": ["astronverse-wpsonline", "astronverse-word"],
    "金山文档": ["astronverse-wpsonline"],
    "飞书": ["astronverse-feishu"],
    "feishu": ["astronverse-feishu"],
    "lark": ["astronverse-feishu"],
    "多维表": ["astronverse-feishu", "astronverse-cloudsheet"],
    "钉钉": ["astronverse-dingtalk"],
    "dingtalk": ["astronverse-dingtalk"],
    "企微": ["astronverse-wecom"],
    "企业微信": ["astronverse-wecom"],
    "wecom": ["astronverse-wecom"],
    "微信": ["astronverse-im-desktop"],
    "qq": ["astronverse-im-desktop"],
    "聊天": ["astronverse-im-desktop", "astronverse-feishu", "astronverse-dingtalk", "astronverse-wecom"],
    "邮件": ["astronverse-email"],
    "email": ["astronverse-email"],
    "数据库": ["astronverse-database"],
    "sql": ["astronverse-database"],
    "达梦": ["astronverse-database"],
    "sap": ["astronverse-sap"],
    "erp": ["astronverse-sap"],
    "手机": ["astronverse-mobile"],
    "安卓": ["astronverse-mobile"],
    "android": ["astronverse-mobile"],
    "adb": ["astronverse-mobile"],
    "mobile": ["astronverse-mobile"],
    "电商": ["astronverse-ecommerce"],
    "淘宝": ["astronverse-ecommerce"],
    "千牛": ["astronverse-ecommerce"],
    "拼多多": ["astronverse-ecommerce"],
    "抖店": ["astronverse-ecommerce"],
    "订单": ["astronverse-ecommerce"],
    "财务": ["astronverse-finance"],
    "发票": ["astronverse-finance", "astronverse-openapi"],
    "税务": ["astronverse-finance"],
    "对账": ["astronverse-finance"],
    "银行": ["astronverse-finance"],
    "ocr": ["astronverse-vision", "astronverse-openapi"],
    "验证码": ["astronverse-verifycode", "astronverse-vision"],
    "打码": ["astronverse-verifycode"],
    "找色": ["astronverse-vision"],
    "找图": ["astronverse-vision"],
    "视觉": ["astronverse-vision"],
    "ps": ["astronverse-photoshop"],
    "photoshop": ["astronverse-photoshop"],
    "图层": ["astronverse-photoshop"],
    "并发": ["astronverse-control"],
    "条件": ["astronverse-control"],
    "循环": ["astronverse-control"],
    "pdf": ["astronverse-pdf"],
    "压缩": ["astronverse-archive", "astronverse-system"],
    "解压": ["astronverse-archive", "astronverse-system"],
    "zip": ["astronverse-archive"],
    "文件": ["astronverse-system"],
    "文件夹": ["astronverse-system"],
    "剪贴板": ["astronverse-system"],
    "进程": ["astronverse-system"],
    "ftp": ["astronverse-ftp", "astronverse-network"],
    "sftp": ["astronverse-ftp"],
    "http": ["astronverse-network"],
    "接口": ["astronverse-network"],
    "网络": ["astronverse-network"],
    "ai": ["astronverse-ai"],
    "大模型": ["astronverse-ai"],
    "llm": ["astronverse-ai"],
    "智能体": ["astronverse-ai"],
    "agent": ["astronverse-ai"],
    "翻译": ["astronverse-ai"],
    "数据表": ["astronverse-datatable"],
    "datatable": ["astronverse-datatable"],
    "数据处理": ["astronverse-dataprocess"],
    "正则": ["astronverse-dataprocess"],
    "json": ["astronverse-dataprocess"],
    "窗口": ["astronverse-window"],
    "window": ["astronverse-window"],
    "桌面元素": ["astronverse-winelement"],
    "控件": ["astronverse-winelement"],
    "探测": ["astronverse-desktop-probe"],
    "jab": ["astronverse-desktop-probe"],
    "qt": ["astronverse-desktop-probe"],
    "弹窗": ["astronverse-dialog"],
    "对话框": ["astronverse-dialog"],
    "鼠标": ["astronverse-input"],
    "键盘": ["astronverse-input"],
    "加密": ["astronverse-encrypt"],
    "解密": ["astronverse-encrypt"],
    "软件": ["astronverse-software"],
    "脚本": ["astronverse-script"],
    "共享文件夹": ["astronverse-enterprise"],
    "报告": ["astronverse-report"],
    "智能组件": ["astronverse-smart"],
    "cua": ["astronverse-cua"],
    "电脑操作": ["astronverse-cua"],
}


class FlowCheckReport(BaseModel):
    """Comprehensive static validation, security, and reliability audit report."""

    valid: bool
    score: int = Field(ge=0, le=100)
    grade: str
    error_count: int
    warning_count: int
    info_count: int
    issues: list[FlowValidationIssue] = Field(default_factory=list)
    security_findings: list[FlowValidationIssue] = Field(default_factory=list)
    reliability_findings: list[FlowValidationIssue] = Field(default_factory=list)
    used_components: list[str] = Field(default_factory=list)
    used_atomics: list[str] = Field(default_factory=list)
    recommendations: list[str] = Field(default_factory=list)


def _looks_like_secret_field(field_name: str) -> bool:
    low = field_name.lower()
    return any(tok in low for tok in _SECRET_NAME_TOKENS)


def _looks_like_hardcoded_secret(field_name: str, value: Any) -> bool:
    if not isinstance(value, str):
        return False
    stripped = value.strip()
    if not stripped or _VAR_REF_RE.fullmatch(stripped):
        return False
    if any(stripped.startswith(prefix) for prefix in _SECRET_VALUE_PREFIXES):
        return True
    return _looks_like_secret_field(field_name) and len(stripped) >= 4


def _extract_referenced_vars(value: Any) -> set[str]:
    refs: set[str] = set()
    if isinstance(value, str):
        refs.update(_VAR_REF_RE.findall(value))
    elif isinstance(value, dict):
        for v in value.values():
            refs.update(_extract_referenced_vars(v))
    elif isinstance(value, list):
        for item in value:
            refs.update(_extract_referenced_vars(item))
    return refs


class FlowStaticChecker:
    """Performs schema, dataflow, security, and reliability checks on a ``FlowSpec``."""

    def __init__(self, catalog: AtomicCatalog):
        self.catalog = catalog
        self.validator = FlowValidator(catalog)

    def check(self, flow: FlowSpec) -> FlowCheckReport:
        base = self.validator.validate(flow)
        issues: list[FlowValidationIssue] = list(base.issues)
        security_findings: list[FlowValidationIssue] = []
        reliability_findings: list[FlowValidationIssue] = []
        recommendations: list[str] = []

        if not flow.steps:
            issue = FlowValidationIssue(
                severity="warning",
                code="EMPTY_FLOW",
                message="Workflow contains zero steps.",
            )
            issues.append(issue)
            reliability_findings.append(issue)
        elif not any(step.enabled for step in flow.steps):
            issue = FlowValidationIssue(
                severity="warning",
                code="ALL_STEPS_DISABLED",
                message="All workflow steps are currently disabled.",
            )
            issues.append(issue)
            reliability_findings.append(issue)

        # Check secret variable defaults
        for var in flow.variables:
            if _looks_like_hardcoded_secret(var.name, var.default):
                finding = FlowValidationIssue(
                    severity="error",
                    code="HARDCODED_SECRET_DEFAULT",
                    field=var.name,
                    message=(
                        f"Variable '{var.name}' appears to hold a hardcoded credential default. "
                        "Mark `secret: true` and pass it at runtime via init_params or keyring."
                    ),
                )
                issues.append(finding)
                security_findings.append(finding)
            elif _looks_like_secret_field(var.name) and not var.secret:
                finding = FlowValidationIssue(
                    severity="warning",
                    code="SECRET_VAR_NOT_MARKED",
                    field=var.name,
                    message=f"Variable '{var.name}' looks sensitive; set `secret: true` so logs mask its value.",
                )
                issues.append(finding)
                security_findings.append(finding)

        # Collect variable reads & per-step checks
        referenced_vars: set[str] = set(flow.return_vars)
        produced_vars: set[str] = {v.name for v in flow.variables}
        external_without_retry = 0

        for step in flow.steps:
            if not step.enabled:
                continue
            for arg_name, arg_val in step.args.items():
                referenced_vars.update(_extract_referenced_vars(arg_val))
                if _looks_like_hardcoded_secret(arg_name, arg_val):
                    finding = FlowValidationIssue(
                        severity="error",
                        code="HARDCODED_SECRET_ARG",
                        step_id=step.id,
                        field=arg_name,
                        message=(
                            f"Step '{step.id}' ({step.atomic_id}) passes a hardcoded secret in '{arg_name}'. "
                            "Replace it with a `${...}` reference to a `secret: true` variable."
                        ),
                    )
                    issues.append(finding)
                    security_findings.append(finding)

            if step.output_var:
                produced_vars.add(step.output_var)

            group = step.atomic_id.split(".", 1)[0] if "." in step.atomic_id else ""
            if group in _EXTERNAL_IO_GROUPS and step.on_error == ErrorStrategy.STOP and step.retries == 0:
                external_without_retry += 1
                finding = FlowValidationIssue(
                    severity="warning",
                    code="MISSING_ERROR_RECOVERY",
                    step_id=step.id,
                    field="on_error",
                    message=(
                        f"External I/O step '{step.id}' ({step.atomic_id}) has no retry/fallback strategy. "
                        "Consider `on_error: retry` with `retries: 2`."
                    ),
                )
                issues.append(finding)
                reliability_findings.append(finding)

        unused_vars = sorted(produced_vars - referenced_vars)
        for uvar in unused_vars:
            issues.append(
                FlowValidationIssue(
                    severity="info",
                    code="UNUSED_VARIABLE",
                    field=uvar,
                    message=f"Variable '{uvar}' is declared or produced but never consumed or returned.",
                )
            )

        if len(flow.steps) > 25:
            issues.append(
                FlowValidationIssue(
                    severity="info",
                    code="LARGE_FLOW_UNMODULAR",
                    message=f"Workflow has {len(flow.steps)} steps; consider splitting into reusable subflows.",
                )
            )

        error_count = sum(1 for item in issues if item.severity == "error")
        warning_count = sum(1 for item in issues if item.severity == "warning")
        info_count = sum(1 for item in issues if item.severity == "info")

        score = max(0, 100 - error_count * 25 - warning_count * 8 - info_count * 2)
        if score >= 90 and error_count == 0:
            grade = "A"
        elif score >= 75 and error_count == 0:
            grade = "B"
        elif score >= 55:
            grade = "C"
        else:
            grade = "D"

        if security_findings:
            recommendations.append("Move all hardcoded tokens/passwords into `secret: true` runtime variables.")
        if external_without_retry > 0:
            recommendations.append(
                f"Add `on_error: retry` (retries=2) to {external_without_retry} network/browser/API step(s)."
            )
        if unused_vars:
            recommendations.append(f"Clean up or return unused variable(s): {', '.join(unused_vars[:5])}.")
        if not recommendations:
            recommendations.append("Workflow passed all static schema, security, and reliability checks.")

        return FlowCheckReport(
            valid=(error_count == 0),
            score=score,
            grade=grade,
            error_count=error_count,
            warning_count=warning_count,
            info_count=info_count,
            issues=issues,
            security_findings=security_findings,
            reliability_findings=reliability_findings,
            used_components=base.used_components,
            used_atomics=base.used_atomics,
            recommendations=recommendations,
        )


class CopilotWorkflowAssistant:
    """Implements structured Copilot workflow commands: ``spec``, ``explain``, ``appreview``."""

    def __init__(
        self,
        catalog: AtomicCatalog,
        dsl_engine: WorkflowDslEngine | None = None,
        checker: FlowStaticChecker | None = None,
    ):
        self.catalog = catalog
        self.dsl = dsl_engine if dsl_engine is not None else WorkflowDslEngine(catalog)
        self.checker = checker if checker is not None else FlowStaticChecker(catalog)

    def _resolve_flow(
        self,
        flow: FlowSpec | dict[str, Any] | None = None,
        dsl_text: str | None = None,
        nodes: list[dict[str, Any]] | None = None,
        flow_id: str = "canvas_flow",
        name: str = "Canvas Flow",
    ) -> FlowSpec:
        if flow is not None:
            return flow if isinstance(flow, FlowSpec) else FlowSpec.model_validate(flow)
        if dsl_text is not None:
            return self.dsl.parse(dsl_text)
        if nodes is not None:
            return self.dsl.from_canvas_nodes(nodes=nodes, flow_id=flow_id, name=name)
        raise ValueError("Provide one of 'flow', 'dsl_text', or 'nodes'.")

    def spec(
        self,
        requirement: str,
        components_hint: list[str] | None = None,
        flow_id: str = "draft_flow",
    ) -> dict[str, Any]:
        """Turn a natural-language task requirement into a structured RPA spec + DSL skeleton."""
        req = requirement.strip()
        if not req:
            raise ValueError("Requirement text cannot be empty.")

        low = req.lower()
        inferred_comps: list[str] = list(components_hint or [])
        for kw, comps in _KEYWORD_TO_COMPONENTS.items():
            if kw in low:
                for comp in comps:
                    if comp not in inferred_comps:
                        inferred_comps.append(comp)

        candidate_specs: list[AtomicSpec] = []
        seen_ids: set[str] = set()
        for comp in inferred_comps:
            res = self.catalog.search(component=comp, limit=6)
            for item in res["items"]:
                spec_obj = self.catalog.get(item["atomic_id"])
                if spec_obj is not None and spec_obj.atomic_id not in seen_ids:
                    candidate_specs.append(spec_obj)
                    seen_ids.add(spec_obj.atomic_id)

        # Keyword search fallback across entire catalog
        for token in re.findall(r"[A-Za-z0-9_]{3,}|[\u4e00-\u9fff]{2,}", req)[:8]:
            res = self.catalog.search(query=token, limit=4)
            for item in res["items"]:
                spec_obj = self.catalog.get(item["atomic_id"])
                if spec_obj is not None and spec_obj.atomic_id not in seen_ids:
                    candidate_specs.append(spec_obj)
                    seen_ids.add(spec_obj.atomic_id)

        selected = candidate_specs[:12]
        suggested_vars: list[dict[str, Any]] = []
        if any(c in inferred_comps for c in ("astronverse-feishu", "astronverse-dingtalk", "astronverse-wecom")):
            suggested_vars.append(
                {
                    "name": "access_token",
                    "type": "Str",
                    "secret": True,
                    "description": "平台访问令牌（运行时注入，禁止硬编码）",
                }
            )
        if "astronverse-browser" in inferred_comps:
            suggested_vars.append({"name": "target_url", "type": "Str", "default": "https://example.com"})

        skeleton_steps: list[dict[str, Any]] = []
        for idx, atom in enumerate(selected[:4], start=1):
            req_args = {p.name: f"${{{p.name}}}" for p in atom.inputs if p.required}
            step_item: dict[str, Any] = {
                "id": f"step_{idx}",
                "use": atom.atomic_id,
                "name": atom.title or atom.method,
                "with": req_args,
                "on_error": "retry",
                "retries": 2,
            }
            if atom.outputs:
                step_item["out"] = atom.outputs[0].name
            skeleton_steps.append(step_item)

        dsl_lines = [
            'version: "1.0"',
            f"id: {flow_id}",
            f"name: {req[:36]}",
            f"description: {req}",
        ]
        if suggested_vars:
            dsl_lines.append("vars:")
            for v in suggested_vars:
                dsl_lines.append(f"  {v['name']}:")
                dsl_lines.append(f"    type: {v['type']}")
                if v.get("secret"):
                    dsl_lines.append("    secret: true")
                if "default" in v:
                    dsl_lines.append(f"    default: {v['default']!r}")
        dsl_lines.append("steps:")
        for st in skeleton_steps:
            dsl_lines.append(f"  - id: {st['id']}")
            dsl_lines.append(f"    name: {st['name']}")
            dsl_lines.append(f"    use: {st['use']}")
            if st["with"]:
                dsl_lines.append("    with:")
                for k, v in st["with"].items():
                    dsl_lines.append(f"      {k}: {v!r}")
            if "out" in st:
                dsl_lines.append(f"    out: {st['out']}")
            dsl_lines.append("    on_error: retry")
            dsl_lines.append("    retries: 2")

        return {
            "requirement": req,
            "recommended_components": inferred_comps,
            "candidate_atomics": [
                {
                    "atomic_id": a.atomic_id,
                    "component": a.component,
                    "title": a.title,
                    "required_inputs": [p.name for p in a.inputs if p.required],
                    "outputs": [o.name for o in a.outputs],
                }
                for a in selected
            ],
            "suggested_variables": suggested_vars,
            "dsl_skeleton": "\n".join(dsl_lines) + "\n",
            "next_steps": [
                "Use `astron_dsl_guide` for exact signatures of the chosen components.",
                "Refine `dsl_skeleton` and compile via `astron_dsl_compile`.",
                "Run `astron_copilot_appreview` before publishing or packaging.",
            ],
        }

    def explain(
        self,
        flow: FlowSpec | dict[str, Any] | None = None,
        dsl_text: str | None = None,
        nodes: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Explain a workflow's steps, dataflow, components, and external side effects."""
        spec = self._resolve_flow(flow=flow, dsl_text=dsl_text, nodes=nodes)
        step_summaries: list[dict[str, Any]] = []
        used_components: set[str] = set()
        external_effects: list[str] = []

        ret_display = spec.return_vars or ["(全部上下文)"]
        md_lines = [
            f"# 流程解读：{spec.name} (`{spec.id}`)",
            "",
            f"- **变量数**：{len(spec.variables)}，**步骤数**：{len(spec.steps)}，**返回变量**：{ret_display}",
            "",
            "## 执行步骤",
        ]

        for idx, step in enumerate(spec.steps, start=1):
            atom = self.catalog.get(step.atomic_id)
            title = (atom.title if atom and atom.title else step.name) or step.atomic_id
            comp = atom.component if atom else "unknown"
            used_components.add(comp)
            group = step.atomic_id.split(".", 1)[0] if "." in step.atomic_id else ""
            if group in _EXTERNAL_IO_GROUPS:
                external_effects.append(f"{step.id}:{step.atomic_id}")

            reads = sorted(_extract_referenced_vars(step.args))
            status_tag = "" if step.enabled else " [已禁用]"
            err_tag = (
                f"（失败重试 {step.retries} 次）"
                if step.on_error == ErrorStrategy.RETRY
                else ("（失败跳过）" if step.on_error == ErrorStrategy.CONTINUE else "")
            )
            out_tag = f" → 输出 `${{{step.output_var}}}`" if step.output_var else ""
            md_lines.append(f"{idx}. **{step.id}** (`{step.atomic_id}`): {title}{out_tag}{err_tag}{status_tag}")

            step_summaries.append(
                {
                    "index": idx,
                    "id": step.id,
                    "atomic_id": step.atomic_id,
                    "component": comp,
                    "title": title,
                    "enabled": step.enabled,
                    "reads": reads,
                    "writes": step.output_var,
                    "on_error": step.on_error.value,
                    "retries": step.retries,
                }
            )

        return {
            "flow_id": spec.id,
            "name": spec.name,
            "step_count": len(spec.steps),
            "used_components": sorted(used_components),
            "external_effects": external_effects,
            "inputs": [v.model_dump() for v in spec.variables],
            "returns": list(spec.return_vars),
            "steps": step_summaries,
            "dsl": self.dsl.decompile(spec),
            "markdown": "\n".join(md_lines),
        }

    def appreview(
        self,
        flow: FlowSpec | dict[str, Any] | None = None,
        dsl_text: str | None = None,
        nodes: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Run a full engineering audit (schema + security + reliability) on a workflow."""
        spec = self._resolve_flow(flow=flow, dsl_text=dsl_text, nodes=nodes)
        report = self.checker.check(spec)
        return {
            "flow_id": spec.id,
            "name": spec.name,
            "approved_for_release": report.valid and report.grade in {"A", "B"},
            "report": report.model_dump(),
        }
