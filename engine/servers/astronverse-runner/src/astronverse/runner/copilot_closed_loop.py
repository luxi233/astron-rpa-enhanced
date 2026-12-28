"""Closed-loop AI Copilot orchestrator: Plan -> Probe -> Generate -> Validate -> Diagnose -> Auto-Patch."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from astronverse.local_mcp.flow_patterns import inspect_excel_workbook, search_flow_patterns
from astronverse.local_mcp.server import LocalMCPServer


class ClosedLoopCopilot:
    """Orchestrates end-to-end natural-language flow generation, validation, and failure self-repair."""

    def __init__(self, mcp_server: LocalMCPServer) -> None:
        self.mcp = mcp_server

    def chat_plan_and_generate(
        self,
        prompt: str,
        project_id: str = "",
        probe_excel_path: str = "",
        current_nodes: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Plan and synthesize validated flow nodes using pattern retrieval, live file probing, and static check."""
        text = str(prompt or "").strip()
        if not text:
            raise ValueError("prompt must not be empty")

        pattern_res = search_flow_patterns(query=text, limit=3)
        matched_patterns = pattern_res.get("patterns") or []

        excel_probe: dict[str, Any] | None = None
        if probe_excel_path.strip() and Path(probe_excel_path.strip()).expanduser().is_file():
            try:
                excel_probe = inspect_excel_workbook(probe_excel_path.strip(), max_rows=3)
            except Exception as exc:
                excel_probe = {"error": str(exc)}

        # Build candidate nodes from best-matching curated pattern or copilot spec
        generated_nodes: list[dict[str, Any]] = []
        source_mode = "pattern"
        if matched_patterns:
            top = matched_patterns[0]
            for idx, st in enumerate(top.get("steps") or [], start=1):
                params = dict(st.get("params") or {})
                if excel_probe and "file_path" in params and not excel_probe.get("error"):
                    params["file_path"] = excel_probe["file"]
                generated_nodes.append(
                    {
                        "id": f"step_{idx}",
                        "atomic_id": st["atomic_id"],
                        "params": params,
                        "output": st.get("output", ""),
                    }
                )
        else:
            source_mode = "copilot_spec"
            spec_resp = self.mcp.call_tool("astron_copilot_spec", {"requirement": text, "flow_id": project_id or "draft_flow"})
            spec_data = spec_resp.get("structuredContent") or {}
            for idx, st in enumerate(spec_data.get("steps") or [], start=1):
                if isinstance(st, dict):
                    generated_nodes.append(
                        {
                            "id": f"step_{idx}",
                            "atomic_id": str(st.get("atomic_id") or st.get("key") or "Code.comment"),
                            "params": dict(st.get("params") or {}),
                            "output": str(st.get("output") or ""),
                        }
                    )

        # Validate generated nodes against catalog
        issues: list[dict[str, Any]] = []
        valid_count = 0
        for idx, node in enumerate(generated_nodes, start=1):
            aid = str(node.get("atomic_id") or "")
            if aid and "." in aid and not aid.startswith("Code."):
                if self.mcp.catalog.get(aid) is None:
                    issues.append({"step": idx, "severity": "warning", "msg": f"指令 `{aid}` 未在当前目录注册"})
                else:
                    valid_count += 1

        reply_lines = [
            f"已根据需求「{text}」生成 {len(generated_nodes)} 步可执行流程（来源：{source_mode}，目录命中 {valid_count}/{len(generated_nodes)}）。"
        ]
        if matched_patterns:
            reply_lines.append(f"参考范例：{matched_patterns[0]['title']}（{matched_patterns[0]['id']}）")
        if excel_probe and not excel_probe.get("error"):
            reply_lines.append(
                f"已实时探测表格 `{Path(excel_probe['file']).name}`：工作表 `{excel_probe.get('active_sheet')}`，表头 {excel_probe.get('headers')}"
            )
        if issues:
            reply_lines.append(f"静态校验提示 {len(issues)} 项，请确认参数后一键应用到画布。")
        else:
            reply_lines.append("静态校验全部通过，可直接一键写入画布试跑。")

        return {
            "ok": True,
            "project_id": project_id,
            "source_mode": source_mode,
            "reply": "\n".join(reply_lines),
            "matched_patterns": [{"id": p["id"], "title": p["title"]} for p in matched_patterns],
            "excel_probe": excel_probe,
            "existing_node_count": len(current_nodes or []),
            "generated_nodes": generated_nodes,
            "validation": {"passed": len(issues) == 0, "issues": issues},
        }

    def diagnose_and_repair(
        self,
        error_message: str,
        failed_step_index: int,
        nodes: list[dict[str, Any]],
        flow_id: str = "",
        record_experience: bool = True,
    ) -> dict[str, Any]:
        """Diagnose a failed step, consult ExperienceStore, and synthesize an automatic repair patch."""
        err = str(error_message or "").strip()
        repaired_nodes = [dict(n) for n in (nodes or [])]
        idx = max(0, min(int(failed_step_index), max(0, len(repaired_nodes) - 1)))
        failed_node = repaired_nodes[idx] if repaired_nodes else {}
        failed_atomic = str(failed_node.get("atomic_id") or failed_node.get("key") or "")

        # Query ExperienceStore for prior fixes
        exp_hits = [
            e.to_dict()
            for e in self.mcp.experience.query(keyword=err[:80], atomic_id=failed_atomic or None, limit=3)
        ]

        patch_actions: list[dict[str, Any]] = []
        diagnosis = "未匹配到特定错误模式，建议检查入参并增加异常重试。"
        lower = err.lower()

        if any(k in lower for k in ("element not found", "no such element", "selector", "未找到元素", "xpath")):
            diagnosis = "页面或窗口元素定位失效，建议开启 SmartLocator 静默自愈并在操作前增加等待。"
            wait_node = {
                "id": f"repair_wait_{idx}",
                "atomic_id": "BrowserElement.wait_element",
                "params": {"timeout": 15, "auto_heal": True},
                "note": "AI 自动修复：操作前等待元素就绪",
            }
            repaired_nodes.insert(idx, wait_node)
            patch_actions.append({"op": "insert_before", "index": idx, "node": wait_node})
        elif any(k in lower for k in ("timeout", "timed out", "超时")):
            diagnosis = "步骤执行超时，已自动提升超时时间并附加重试标记。"
            if repaired_nodes:
                params = dict(repaired_nodes[idx].get("params") or {})
                params["timeout"] = max(30, int(params.get("timeout", 15)) * 2)
                repaired_nodes[idx]["params"] = params
                repaired_nodes[idx]["retry_count"] = max(2, int(repaired_nodes[idx].get("retry_count", 0)))
                patch_actions.append({"op": "update_params", "index": idx, "params": params, "retry_count": repaired_nodes[idx]["retry_count"]})
        elif any(k in lower for k in ("modulenotfounderror", "no module named", "未安装")):
            m = re.search(r"No module named ['\"]([^'\"]+)['\"]", err)
            missing_mod = m.group(1) if m else "unknown"
            diagnosis = f"缺少 Python 依赖模块 `{missing_mod}`，建议执行依赖安装后再重跑。"
            patch_actions.append({"op": "install_dependency", "module": missing_mod})
        elif any(k in lower for k in ("permissionerror", "being used by another process", "占用")):
            diagnosis = "目标文件被占用或无写权限，建议切换输出文件名或先关闭占用进程。"
            patch_actions.append({"op": "advise_close_lock", "index": idx})

        if record_experience and err:
            try:
                self.mcp.experience.record(
                    error_signature=err[:160],
                    resolution=diagnosis,
                    atomic_id=failed_atomic or "general",
                    tags=["auto_repair", flow_id] if flow_id else ["auto_repair"],
                )
            except Exception:
                pass

        return {
            "ok": True,
            "flow_id": flow_id,
            "failed_step_index": failed_step_index,
            "failed_atomic": failed_atomic,
            "diagnosis": diagnosis,
            "historical_remedies": exp_hits,
            "patch_actions": patch_actions,
            "repaired_nodes": repaired_nodes,
        }
