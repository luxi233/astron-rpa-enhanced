"""Local MCP JSON-RPC 2.0 server (Stdio + Streamable HTTP) for AstronRPA."""

from __future__ import annotations

import json
import logging
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from astronverse.local_mcp.agent_governance import (
    compact_conversation_history,
    create_custom_python_instruction,
)
from astronverse.local_mcp.approval_policy import (
    ApprovalDecision,
    BoundedOutputCapture,
    ToolApprovalPolicy,
)
from astronverse.local_mcp.canvas_patch import CanvasPatchEngine, CanvasPatchRequest
from astronverse.local_mcp.catalog import AtomicCatalog, AtomicCatalogBuilder
from astronverse.local_mcp.dsl_engine import WorkflowDslEngine
from astronverse.local_mcp.experience import ExperienceStore
from astronverse.local_mcp.flow_checker import CopilotWorkflowAssistant, FlowStaticChecker
from astronverse.local_mcp.flow_navigator import (
    build_flow_outline,
    build_flow_structure,
    preview_and_apply_patch,
    rename_flow_variable,
    search_flow_nodes,
    slice_flow_segment,
    validate_desktop_window_selector,
)
from astronverse.local_mcp.flow_schema import FlowBuilder, FlowSpec, FlowValidator
from astronverse.local_mcp.runtime_intel import (
    annotate_screenshot_with_grid,
    build_execution_diff_view,
    coerce_tool_arguments,
    compact_tools_for_intent,
    probe_runtime_capabilities,
)
from astronverse.local_mcp.ui_designer import DialogUIDesigner, inspect_desktop_windows
from astronverse.local_mcp.wiki_store import LocalWikiStore
from fastapi import APIRouter, FastAPI, Request
from fastapi.responses import JSONResponse

logger = logging.getLogger(__name__)

PROTOCOL_VERSION = "2025-03-26"
SERVER_INFO = {"name": "astron-rpa-local-mcp", "version": "1.1.0"}


def _tool_defs() -> list[dict[str, Any]]:
    return [
        {
            "name": "astron_catalog_list",
            "description": "List AstronRPA component packages or search atomic operations by keyword/component.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "default": ""},
                    "component": {"type": "string"},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 200, "default": 30},
                    "offset": {"type": "integer", "minimum": 0, "default": 0},
                    "components_only": {"type": "boolean", "default": False},
                },
            },
        },
        {
            "name": "astron_catalog_get",
            "description": "Get complete signature, inputs, outputs, and docstring for one atomic_id.",
            "inputSchema": {
                "type": "object",
                "properties": {"atomic_id": {"type": "string"}},
                "required": ["atomic_id"],
            },
        },
        {
            "name": "astron_catalog_compact",
            "description": "Return a token-compacted Markdown cheat sheet of AstronRPA atomics for LLM prompts.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "components": {"type": "array", "items": {"type": "string"}},
                    "query": {"type": "string", "default": ""},
                    "max_chars": {"type": "integer", "minimum": 500, "maximum": 60000, "default": 12000},
                },
            },
        },
        {
            "name": "astron_flow_validate",
            "description": "Validate a declarative FlowSpec against the live AstronRPA atomic catalog.",
            "inputSchema": {
                "type": "object",
                "properties": {"flow": {"type": "object"}},
                "required": ["flow"],
            },
        },
        {
            "name": "astron_flow_build",
            "description": "Validate and compile a declarative FlowSpec into standalone Python source code.",
            "inputSchema": {
                "type": "object",
                "properties": {"flow": {"type": "object"}},
                "required": ["flow"],
            },
        },
        {
            "name": "astron_deps_scan",
            "description": "AST-scan Python source code or a directory to identify missing third-party packages.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "source_code": {"type": "string"},
                    "target_path": {"type": "string"},
                },
            },
        },
        {
            "name": "astron_experience_record",
            "description": "Persist a verified troubleshooting remedy for an RPA component/atomic failure.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "component": {"type": "string"},
                    "atomic_id": {"type": "string"},
                    "symptom": {"type": "string"},
                    "remedy": {"type": "string"},
                    "tags": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["component", "atomic_id", "symptom", "remedy"],
            },
        },
        {
            "name": "astron_experience_query",
            "description": "Search recorded RPA troubleshooting experiences by keyword, component, or atomic_id.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "keyword": {"type": "string", "default": ""},
                    "component": {"type": "string"},
                    "atomic_id": {"type": "string"},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 10},
                },
            },
        },
        {
            "name": "astron_canvas_semantics",
            "description": "Compress designer flow canvas nodes into a compact LLM-friendly semantic outline.",
            "inputSchema": {
                "type": "object",
                "properties": {"nodes": {"type": "array", "items": {"type": "object"}}},
                "required": ["nodes"],
            },
        },
        {
            "name": "astron_canvas_patch",
            "description": (
                "Validate and atomically apply add/update/delete/move/toggle patches to designer canvas nodes."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "nodes": {"type": "array", "items": {"type": "object"}},
                    "ops": {"type": "array", "items": {"type": "object"}},
                },
                "required": ["nodes", "ops"],
            },
        },
        {
            "name": "astron_local_run",
            "description": "Run a stored local flow (or inline FlowSpec) synchronously or asynchronously.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "flow_id": {"type": "string"},
                    "flow": {"type": "object"},
                    "init_params": {"type": "object"},
                    "wait": {"type": "boolean", "default": True},
                    "timeout_seconds": {"type": "number", "default": 60},
                },
            },
        },
        {
            "name": "astron_local_status",
            "description": "Get status of one local execution or list currently running local executions.",
            "inputSchema": {
                "type": "object",
                "properties": {"execution_id": {"type": "string"}},
            },
        },
        {
            "name": "astron_local_control",
            "description": "Pause, resume, or stop a running local execution.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "execution_id": {"type": "string"},
                    "action": {"type": "string", "enum": ["pause", "resume", "stop"]},
                },
                "required": ["execution_id", "action"],
            },
        },
        {
            "name": "astron_browser_inspect",
            "description": (
                "Inspect controlled CDP browser sessions: list sessions, validate selector, count iframes, or eval JS."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["list", "validate_locator", "count_iframes", "eval_js"],
                        "default": "list",
                    },
                    "session_id": {"type": "string"},
                    "selector": {"type": "string"},
                    "script": {"type": "string"},
                },
            },
        },
        {
            "name": "astron_diagnose_chain",
            "description": "Diagnose the complete local MCP -> runner -> catalog -> browser -> experience chain.",
            "inputSchema": {"type": "object", "properties": {}},
        },
        {
            "name": "astron_execution_latest_failure",
            "description": "Return the most recent failed local execution along with suggested remedies.",
            "inputSchema": {"type": "object", "properties": {"limit": {"type": "integer", "default": 5}}},
        },
        {
            "name": "astron_canvas_repair_step",
            "description": "Atomically repair a failed canvas step and optionally persist the remedy.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "nodes": {"type": "array", "items": {"type": "object"}},
                    "failed_node_id": {"type": "string"},
                    "replacement_args": {"type": "object"},
                    "replacement_atomic_id": {"type": "string"},
                    "alias": {"type": "string"},
                    "disable_on_fallback": {"type": "boolean", "default": False},
                    "record_symptom": {"type": "string"},
                    "record_remedy": {"type": "string"},
                },
                "required": ["nodes", "failed_node_id"],
            },
        },
        {
            "name": "astron_flow_variables",
            "description": "List, search, get, set, ensure, rename, or delete flow variables.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "variables": {"type": "array", "items": {"type": "object"}},
                    "action": {
                        "type": "string",
                        "enum": ["list", "search", "get", "set", "ensure", "rename", "delete"],
                    },
                    "name": {"type": "string"},
                    "value": {},
                    "new_name": {"type": "string"},
                    "var_type": {"type": "string", "default": "Str"},
                    "query": {"type": "string"},
                },
                "required": ["variables", "action"],
            },
        },
        {
            "name": "astron_visual_validate",
            "description": "Validate a hex color or target text against a local screenshot image.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "image_path": {"type": "string"},
                    "target_hex": {"type": "string"},
                    "tolerance": {"type": "integer", "default": 10},
                },
                "required": ["image_path"],
            },
        },
        {
            "name": "astron_ui_catalog",
            "description": "List available custom dialog form controls and properties for AI UI authoring.",
            "inputSchema": {"type": "object", "properties": {}},
        },
        {
            "name": "astron_ui_snapshot",
            "description": "Inspect or search components inside a custom RPA dialog UI spec.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "spec": {"type": "object"},
                    "query": {"type": "string", "default": ""},
                    "control_type": {"type": "string", "default": ""},
                },
            },
        },
        {
            "name": "astron_ui_patch",
            "description": "Create, update, delete, align components or configure window geometry in a dialog spec.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "spec": {"type": "object"},
                    "ops": {"type": "array", "items": {"type": "object"}},
                },
                "required": ["ops"],
            },
        },
        {
            "name": "astron_desktop_inspect",
            "description": "Enumerate and validate live desktop windows matching title/class filters.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "title_contains": {"type": "string", "default": ""},
                    "class_name": {"type": "string", "default": ""},
                },
            },
        },
        {
            "name": "astron_packager_preflight",
            "description": "Pre-check missing dependencies, conflicts, and browser usage before EXE packaging.",
            "inputSchema": {
                "type": "object",
                "properties": {"flow_id": {"type": "string"}, "flow_dir": {"type": "string"}},
            },
        },
        {
            "name": "astron_dsl_guide",
            "description": (
                "Return a compact AstronRPA Workflow DSL v1.0 syntax guide plus matching atomic signatures."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "components": {"type": "array", "items": {"type": "string"}},
                    "query": {"type": "string", "default": ""},
                    "max_chars": {"type": "integer", "minimum": 1000, "maximum": 40000, "default": 8000},
                },
            },
        },
        {
            "name": "astron_dsl_compile",
            "description": "Parse, validate, and compile YAML Workflow DSL into FlowSpec, canvas nodes, and Python.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "dsl_text": {"type": "string"},
                    "emit_python": {"type": "boolean", "default": True},
                },
                "required": ["dsl_text"],
            },
        },
        {
            "name": "astron_dsl_decompile",
            "description": "Convert a FlowSpec or designer canvas nodes into clean YAML Workflow DSL.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "flow": {"type": "object"},
                    "nodes": {"type": "array", "items": {"type": "object"}},
                    "flow_id": {"type": "string", "default": "canvas_flow"},
                    "name": {"type": "string", "default": "Canvas Flow"},
                    "variables": {"type": "array", "items": {"type": "object"}},
                },
            },
        },
        {
            "name": "astron_flow_check",
            "description": (
                "Run deep static schema, security (hardcoded secrets), and reliability checks on a workflow."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "flow": {"type": "object"},
                    "dsl_text": {"type": "string"},
                    "nodes": {"type": "array", "items": {"type": "object"}},
                },
            },
        },
        {
            "name": "astron_copilot_spec",
            "description": "Turn a natural-language automation requirement into a structured spec and DSL skeleton.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "requirement": {"type": "string"},
                    "components_hint": {"type": "array", "items": {"type": "string"}},
                    "flow_id": {"type": "string", "default": "draft_flow"},
                },
                "required": ["requirement"],
            },
        },
        {
            "name": "astron_copilot_explain",
            "description": "Explain a FlowSpec, YAML DSL, or canvas nodes with dataflow and side-effect summary.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "flow": {"type": "object"},
                    "dsl_text": {"type": "string"},
                    "nodes": {"type": "array", "items": {"type": "object"}},
                },
            },
        },
        {
            "name": "astron_copilot_appreview",
            "description": "Produce an engineering review report (grade, score, security & retry audit) for a flow.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "flow": {"type": "object"},
                    "dsl_text": {"type": "string"},
                    "nodes": {"type": "array", "items": {"type": "object"}},
                },
            },
        },
        {
            "name": "astron_wiki_search",
            "description": "Full-text search the offline AstronRPA wiki.db (atomics + engineering guides).",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "default": ""},
                    "category": {"type": "string"},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 50, "default": 8},
                },
            },
        },
        {
            "name": "astron_policy_evaluate",
            "description": "Dry-run the tiered ToolApprovalPolicy for a target tool call and arguments.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "tool_name": {"type": "string"},
                    "arguments": {"type": "object"},
                    "approved": {"type": "boolean", "default": False},
                },
                "required": ["tool_name"],
            },
        },
        {
            "name": "astron_local_form_submit",
            "description": "Submit validated JSON fields to resume a local execution suspended in pending_form.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "execution_id": {"type": "string"},
                    "input_json": {"type": "object"},
                },
                "required": ["execution_id", "input_json"],
            },
        },
        {
            "name": "astron_skills_list",
            "description": "List valid SKILL.md agent skill packages installed in the local workspace.",
            "inputSchema": {
                "type": "object",
                "properties": {"skills_dir": {"type": "string"}},
            },
        },
        {
            "name": "astron_skills_validate",
            "description": "Validate a directory as a compliant Agent SKILL.md package.",
            "inputSchema": {
                "type": "object",
                "properties": {"skill_dir": {"type": "string"}},
                "required": ["skill_dir"],
            },
        },
        {
            "name": "astron_flow_patterns",
            "description": "Search curated end-to-end RPA flow example patterns (browser, Excel, PDF, IM bots, OCR, Photoshop, database) for AI few-shot grounding.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                    "category": {"type": "string"},
                    "limit": {"type": "integer", "default": 5},
                },
            },
        },
        {
            "name": "astron_excel_inspect",
            "description": "Inspect a local Excel (.xlsx/.xlsm) or CSV file live to discover sheet names, headers, inferred column types, and sample rows before authoring a flow.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "file_path": {"type": "string"},
                    "sheet_name": {"type": "string"},
                    "max_rows": {"type": "integer", "default": 5},
                    "max_cols": {"type": "integer", "default": 30},
                },
                "required": ["file_path"],
            },
        },
        {
            "name": "astron_datatable_inspect",
            "description": "Inspect a local JSON or CSV DataTable file to inspect column schema, row count, and sample rows.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "file_path": {"type": "string"},
                    "max_rows": {"type": "integer", "default": 5},
                },
                "required": ["file_path"],
            },
        },
        {
            "name": "astron_flow_outline",
            "description": "Extract a low-token step outline or control-flow structure skeleton (loops/branches/try) of a large flow.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "nodes": {"type": "array", "items": {"type": "object"}},
                    "mode": {"type": "string", "enum": ["outline", "structure"], "default": "outline"},
                },
                "required": ["nodes"],
            },
        },
        {
            "name": "astron_flow_segment",
            "description": "Read a paginated slice (start_index, count) of a large flow without overflowing LLM context windows.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "nodes": {"type": "array", "items": {"type": "object"}},
                    "start_index": {"type": "integer", "default": 0},
                    "count": {"type": "integer", "default": 20},
                },
                "required": ["nodes"],
            },
        },
        {
            "name": "astron_flow_search",
            "description": "Search across atomic_id, title, params, and output bindings inside a flow.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "nodes": {"type": "array", "items": {"type": "object"}},
                    "query": {"type": "string"},
                },
                "required": ["nodes", "query"],
            },
        },
        {
            "name": "astron_patch_preview",
            "description": "Preview (dry-run diff) or atomically apply insert/replace/delete/update_params patches to flow nodes.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "nodes": {"type": "array", "items": {"type": "object"}},
                    "patch_ops": {"type": "array", "items": {"type": "object"}},
                    "apply": {"type": "boolean", "default": False},
                },
                "required": ["nodes", "patch_ops"],
            },
        },
        {
            "name": "astron_variable_rename",
            "description": "Safely rename a variable across output bindings, {{var}} references, and variable declarations.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "nodes": {"type": "array", "items": {"type": "object"}},
                    "old_name": {"type": "string"},
                    "new_name": {"type": "string"},
                    "variables": {"type": "object"},
                },
                "required": ["nodes", "old_name", "new_name"],
            },
        },
        {
            "name": "astron_windows_validate",
            "description": "Analyze desktop windows and validate whether a title/class/process selector matches uniquely.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "windows": {"type": "array", "items": {"type": "object"}},
                    "title_regex": {"type": "string", "default": ""},
                    "class_regex": {"type": "string", "default": ""},
                    "process_name": {"type": "string", "default": ""},
                },
            },
        },
        {
            "name": "astron_browser_visual_resolve",
            "description": "Resolve visual viewport coordinates (x, y) into real CSS/XPath DOM selectors, piercing nested iframes.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "x": {"type": "number"},
                    "y": {"type": "number"},
                    "session_id": {"type": "string", "default": ""},
                },
                "required": ["x", "y"],
            },
        },
        {
            "name": "astron_runtime_capabilities",
            "description": "Probe local machine runtime capabilities (OS, Office/WPS, browsers, Python RPA libraries, disk/CPU) before authoring flows.",
            "inputSchema": {"type": "object", "properties": {}},
        },
        {
            "name": "astron_tools_compact",
            "description": "Dynamically filter and compact MCP tool definitions by user intent to save 60%+ prompt tokens.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "intent": {"type": "string", "default": ""},
                    "max_tools": {"type": "integer", "default": 12},
                    "max_desc_chars": {"type": "integer", "default": 90},
                },
            },
        },
        {
            "name": "astron_args_coerce",
            "description": "Normalize common LLM argument mistakes (stringified bool/int/JSON arrays) against a target MCP tool schema.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "tool_name": {"type": "string"},
                    "arguments": {"type": "object"},
                },
                "required": ["tool_name", "arguments"],
            },
        },
        {
            "name": "astron_image_annotate_grid",
            "description": "Overlay a labeled coordinate grid and optional Set-of-Marks boxes onto a screenshot for vision-LLM targeting.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "image_path": {"type": "string"},
                    "output_path": {"type": "string", "default": ""},
                    "grid_step": {"type": "integer", "default": 100},
                    "markers": {"type": "array", "items": {"type": "object"}},
                    "max_width": {"type": "integer", "default": 1280},
                },
                "required": ["image_path"],
            },
        },
        {
            "name": "astron_execution_diff",
            "description": "Compare two execution records to summarize status transitions, duration delta, error diff, and changed outputs.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "prev_run": {"type": "object"},
                    "curr_run": {"type": "object"},
                },
                "required": ["prev_run", "curr_run"],
            },
        },
        {
            "name": "astron_element_heal",
            "description": "Compute a multi-attribute UI element fingerprint or self-heal a broken selector by scoring candidate DOM/desktop nodes.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "element_info": {"type": "object"},
                    "fingerprint": {"type": "object"},
                    "candidates": {"type": "array", "items": {"type": "object"}},
                    "min_score": {"type": "number", "default": 0.55},
                },
            },
        },
        {
            "name": "astron_custom_instruction_create",
            "description": "AST-audit, scaffold, and hot-register a custom Python @atomicMg.atomic instruction in the local workspace.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "title": {"type": "string"},
                    "description": {"type": "string"},
                    "params": {"type": "array", "items": {"type": "object"}},
                    "body_code": {"type": "string"},
                    "output_name": {"type": "string", "default": "result"},
                    "workspace_dir": {"type": "string"},
                },
                "required": ["name", "title", "description", "body_code"],
            },
        },
        {
            "name": "astron_history_compact",
            "description": "Compact long AI conversation history into a fact-preserving summary (flow IDs, variables, errors) while keeping recent turns.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "messages": {"type": "array", "items": {"type": "object"}},
                    "keep_recent": {"type": "integer", "default": 6},
                    "max_summary_chars": {"type": "integer", "default": 2000},
                },
                "required": ["messages"],
            },
        },
        {
            "name": "astron_resource_lock",
            "description": "Acquire, release, or list SQLite-backed named resource mutex locks to prevent concurrent RPA collisions.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["acquire", "unlock", "list"], "default": "list"},
                    "resource_key": {"type": "string"},
                    "owner_id": {"type": "string"},
                    "ttl_seconds": {"type": "number", "default": 60.0},
                },
            },
        },
        {
            "name": "astron_text_token_count",
            "description": "Estimate CJK + Latin + code token count offline before sending prompts or flow dumps to an LLM.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "text": {"type": "string"},
                    "model": {"type": "string", "default": "gpt-4o"},
                },
                "required": ["text"],
            },
        },
        {
            "name": "astron_resource_tx",
            "description": "Run transactional resource writes (begin/stage_write/commit/rollback) with automatic backup snapshots.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["begin", "stage_write", "commit", "rollback"]},
                    "transaction_id": {"type": "string"},
                    "relative_path": {"type": "string"},
                    "content": {"type": "string"},
                    "label": {"type": "string"},
                },
                "required": ["action"],
            },
        },
        {
            "name": "astron_browser_use_snapshot",
            "description": "Capture a compact numbered Browser-Use accessibility tree ([e1], [e2]...) from a live CDP browser page to save 90%+ tokens vs raw HTML.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "session_id": {"type": "string", "default": ""},
                    "max_elements": {"type": "integer", "default": 150},
                },
            },
        },
        {
            "name": "astron_browser_use_act",
            "description": "Perform click/fill/select/hover/get_text on a numbered Browser-Use snapshot ref (e.g. e12).",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "ref_id": {"type": "string"},
                    "action": {"type": "string", "enum": ["click", "fill", "select", "hover", "get_text"], "default": "click"},
                    "value": {"type": "string", "default": ""},
                    "session_id": {"type": "string", "default": ""},
                },
                "required": ["ref_id"],
            },
        },
        {
            "name": "astron_robot_health",
            "description": "Inspect 7x24 robot host telemetry (CPU, process RSS MB, RAM/swap %, threads, open files, disk free GB) for leak monitoring.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "warn_mem_mb": {"type": "number", "default": 1500.0},
                },
            },
        },
        {
            "name": "astron_asset_manage",
            "description": "Manage enterprise multi-environment typed Global Assets (get/set/list/delete; supports str/int/float/bool/json/secret with AES-256-GCM encryption).",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["get", "set", "list", "delete"], "default": "list"},
                    "name": {"type": "string", "default": ""},
                    "value": {},
                    "value_type": {"type": "string", "enum": ["str", "int", "float", "bool", "json", "secret"], "default": "str"},
                    "env": {"type": "string", "default": "prod"},
                    "description": {"type": "string", "default": ""},
                    "db_path": {"type": "string", "default": ""},
                },
                "required": ["action"],
            },
        },
        {
            "name": "astron_url_link_sign",
            "description": "Generate or verify HMAC-SHA256 signed astronrpa:// custom URL scheme deep links and optional Windows .reg protocol scripts.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["sign", "verify", "reg_script"], "default": "sign"},
                    "flow_id": {"type": "string", "default": ""},
                    "params": {"type": "object", "default": {}},
                    "url": {"type": "string", "default": ""},
                    "secret_key": {"type": "string", "default": ""},
                    "executable_path": {"type": "string", "default": ""},
                },
                "required": ["action"],
            },
        },
        {
            "name": "astron_databook_manage",
            "description": "Operate the built-in multi-sheet SQLite DataBook (create/list/append/read/export) without Office/WPS.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["create", "list", "append", "read", "export"], "default": "list"},
                    "sheet_name": {"type": "string", "default": "Sheet1"},
                    "headers": {"type": "array", "items": {"type": "string"}},
                    "values": {},
                    "output_path": {"type": "string", "default": ""},
                    "db_path": {"type": "string", "default": ""},
                },
                "required": ["action"],
            },
        },
        {
            "name": "astron_watchdog_stack_dump",
            "description": "Capture a live all-thread Python call-stack snapshot to diagnose hung/stuck RPA executions.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "max_frames": {"type": "integer", "default": 40},
                },
            },
        },
        {
            "name": "astron_error_diagnose",
            "description": "Capture an error-time redacted variable snapshot, classify root cause, and generate structured fix suggestions/diff.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["capture", "list", "resolve"], "default": "capture"},
                    "execution_id": {"type": "string", "default": ""},
                    "flow_id": {"type": "string", "default": ""},
                    "step_id": {"type": "string", "default": ""},
                    "error_message": {"type": "string", "default": ""},
                    "variables": {"type": "object", "default": {}},
                    "record_id": {"type": "string", "default": ""},
                    "resolution_note": {"type": "string", "default": ""},
                    "db_path": {"type": "string", "default": ""},
                },
                "required": ["action"],
            },
        },
        {
            "name": "astron_flow_search_refs",
            "description": "Search blocks/variables across flows, trace all symbol references, or detect and clean orphan variables/selectors.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["search", "references", "orphans"], "default": "search"},
                    "query": {"type": "string", "default": ""},
                    "scope": {"type": "string", "default": "all"},
                    "symbol_name": {"type": "string", "default": ""},
                    "flow_spec": {"type": "object", "default": {}},
                    "flows": {"type": "object", "default": {}},
                    "clean": {"type": "boolean", "default": False},
                },
                "required": ["action"],
            },
        },
        {
            "name": "astron_flow_version_diff",
            "description": "Publish semantic local flow snapshots, list version history, compute node-level structural diff, or roll back to a version.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["publish", "list", "diff", "rollback"], "default": "list"},
                    "flow_id": {"type": "string", "default": ""},
                    "flow_spec": {"type": "object", "default": {}},
                    "version": {"type": "string", "default": ""},
                    "from_version": {"type": "string", "default": ""},
                    "to_version": {"type": "string", "default": ""},
                    "changelog": {"type": "string", "default": ""},
                    "db_path": {"type": "string", "default": ""},
                },
                "required": ["action"],
            },
        },
        {
            "name": "astron_cache_clean",
            "description": "Audit and safely reclaim disk space from aged execution logs, GIF replays, stuck dumps, crash bundles, and uploads.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "workspace_root": {"type": "string"},
                    "keep_days": {"type": "number", "default": 7.0},
                    "dry_run": {"type": "boolean", "default": True},
                    "categories": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["workspace_root"],
            },
        },
        {
            "name": "astron_kb_rag",
            "description": "Index documents or run offline BM25 RAG retrieval with citations in the local SQLite knowledge base.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["ingest", "search"], "default": "search"},
                    "kb_name": {"type": "string", "default": "default"},
                    "doc_id": {"type": "string", "default": ""},
                    "content": {"type": "string", "default": ""},
                    "query": {"type": "string", "default": ""},
                    "top_k": {"type": "integer", "default": 5},
                    "db_path": {"type": "string", "default": ""},
                },
                "required": ["action"],
            },
        },
        {
            "name": "astron_agent_brain",
            "description": "Run Agent-Brain workflow operators: intent classification, schema parameter extraction, or multi-branch variable aggregation.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["classify", "extract", "aggregate"]},
                    "text": {"type": "string", "default": ""},
                    "categories": {"type": "object", "default": {}},
                    "schema": {"type": "array", "items": {"type": "object"}, "default": []},
                    "candidates": {"type": "array", "default": []},
                    "strategy": {"type": "string", "default": "first_non_empty"},
                },
                "required": ["action"],
            },
        },
        {
            "name": "astron_roi_metrics",
            "description": "Record processed business orders or retrieve RPA ROI summary (orders, saved hours/person-days, CNY savings).",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["record", "summary"], "default": "summary"},
                    "flow_id": {"type": "string", "default": ""},
                    "order_count": {"type": "integer", "default": 1},
                    "manual_minutes_per_order": {"type": "number", "default": 5.0},
                    "hourly_wage_cny": {"type": "number", "default": 60.0},
                    "db_path": {"type": "string", "default": ""},
                },
                "required": ["action"],
            },
        },
        {
            "name": "astron_cron_preview",
            "description": "Validate a 5-field Cron expression and preview its next N scheduled execution timestamps.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "cron_expr": {"type": "string"},
                    "count": {"type": "integer", "default": 5},
                    "start_iso": {"type": "string", "default": ""},
                },
                "required": ["cron_expr"],
            },
        },
        {
            "name": "astron_alarm_manage",
            "description": "Manage multi-channel ops alarm rules (threshold, cooldown, Feishu/DingTalk/WeCom/Webhook routing) and evaluate runtime alarm events.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["upsert_rule", "list_rules", "delete_rule", "evaluate_event", "history"],
                    },
                    "store_path": {"type": "string", "default": ""},
                    "rule_id": {"type": "string", "default": ""},
                    "name": {"type": "string", "default": ""},
                    "event_types": {"type": "array", "items": {"type": "string"}},
                    "channels": {"type": "array", "items": {"type": "object"}},
                    "threshold": {"type": "integer", "default": 1},
                    "cooldown_seconds": {"type": "integer", "default": 300},
                    "flow_id": {"type": "string", "default": ""},
                    "event_type": {"type": "string", "default": "flow_failed"},
                    "message": {"type": "string", "default": ""},
                    "template": {"type": "string", "default": ""},
                    "dispatch": {"type": "boolean", "default": False},
                    "limit": {"type": "integer", "default": 50},
                },
                "required": ["action"],
            },
        },
        {
            "name": "astron_proxy_policy",
            "description": "Evaluate NO_PROXY/CIDR bypass rules, export Chromium/env/HTTP proxy adapters, or manage a health-aware proxy pool.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["bypass_match", "export_adapters", "pool_manage"]},
                    "target_url": {"type": "string", "default": ""},
                    "proxy_url": {"type": "string", "default": ""},
                    "bypass_rules": {"type": "string", "default": "localhost,127.0.0.1,::1,10.0.0.0/8,*.local"},
                    "pool_config_path": {"type": "string", "default": ""},
                    "pool_action": {"type": "string", "default": "next"},
                    "proxy_entries": {"type": "array", "items": {"type": "string"}},
                    "strategy": {"type": "string", "default": "round_robin"},
                    "mark_failed": {"type": "boolean", "default": False},
                },
                "required": ["action"],
            },
        },
        {
            "name": "astron_flow_migrate",
            "description": "Analyze, migrate, or rollback legacy AstronRPA flow.json schemas to the latest canonical schema version.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["analyze", "migrate", "rollback"]},
                    "flow_payload": {"type": "object"},
                    "custom_mappings": {"type": "object"},
                    "flow_id": {"type": "string", "default": ""},
                    "backup_dir": {"type": "string", "default": ""},
                    "backup_path": {"type": "string", "default": ""},
                },
                "required": ["action"],
            },
        },
        {
            "name": "astron_bloom_dedup",
            "description": "High-throughput O(1) low-memory persistent BloomFilter for massive-scale URL/order/row deduplication.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "store_path": {"type": "string"},
                    "action": {
                        "type": "string",
                        "enum": ["init", "add", "check", "add_and_check", "stats", "clear"],
                        "default": "add_and_check",
                    },
                    "items": {"type": "array", "items": {"type": "string"}},
                    "capacity": {"type": "integer", "default": 100000},
                    "error_rate": {"type": "number", "default": 0.001},
                },
                "required": ["store_path"],
            },
        },
        {
            "name": "astron_agent_guard",
            "description": "Evaluate Shell/File hard-deny safety guardrails (allow/ask/hard_deny) and manage crash-resilient event-sourced agent session journals.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["evaluate_command", "evaluate_file", "journal_append", "journal_project", "journal_repair"],
                    },
                    "command": {"type": "string", "default": ""},
                    "policy_mode": {"type": "string", "default": "balanced"},
                    "target_path": {"type": "string", "default": ""},
                    "operation": {"type": "string", "default": "write"},
                    "workspace_root": {"type": "string", "default": ""},
                    "journal_dir": {"type": "string", "default": ""},
                    "session_id": {"type": "string", "default": "default"},
                    "event_type": {"type": "string", "default": "message_appended"},
                    "payload": {"type": "object"},
                },
                "required": ["action"],
            },
        },
        {
            "name": "astron_integration_hub",
            "description": "Issue/verify/revoke local API keys (with cURL/Python/JS examples) and dynamically register local RPA flows as callable MCP tools.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": [
                            "create_api_key",
                            "list_api_keys",
                            "revoke_api_key",
                            "verify_api_key",
                            "call_examples",
                            "register_flow_tool",
                            "list_flow_tools",
                            "unregister_flow_tool",
                        ],
                    },
                    "store_dir": {"type": "string", "default": ""},
                    "name": {"type": "string", "default": ""},
                    "scopes": {"type": "array", "items": {"type": "string"}},
                    "expires_in_days": {"type": "integer", "default": 90},
                    "key_id": {"type": "string", "default": ""},
                    "raw_token": {"type": "string", "default": ""},
                    "required_scope": {"type": "string", "default": ""},
                    "endpoint": {"type": "string", "default": "/local-api/v1/flows/run"},
                    "method": {"type": "string", "default": "POST"},
                    "flow_id": {"type": "string", "default": ""},
                    "tool_name": {"type": "string", "default": ""},
                    "description": {"type": "string", "default": ""},
                    "input_params": {"type": "array", "items": {"type": "object"}},
                },
                "required": ["action"],
            },
        },
        {
            "name": "astron_devkit_tools",
            "description": "Studio developer utilities: interactive Regex tester/replacer, multi-format Cookie converter/redactor, Markdown converter, smart entity extractor, and field cleaning pipeline.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["test_regex", "convert_cookies", "markdown_convert", "extract_entities", "field_pipeline"],
                    },
                    "pattern": {"type": "string", "default": ""},
                    "text": {"type": "string", "default": ""},
                    "flags": {"type": "string", "default": ""},
                    "replacement": {"type": "string"},
                    "raw_cookies": {"type": "string", "default": ""},
                    "input_format": {"type": "string", "default": "auto"},
                    "output_format": {"type": "string", "default": "json"},
                    "redact_values": {"type": "boolean", "default": False},
                    "content": {"type": "string", "default": ""},
                    "mode": {"type": "string", "default": "to_html"},
                    "entity_types": {"type": "string", "default": "phone,email,url,amount,id_card"},
                    "values": {"type": "array", "items": {"type": "string"}},
                    "rules": {"type": "array", "items": {"type": "object"}},
                },
                "required": ["action"],
            },
        },
        {
            "name": "astron_authoring_session",
            "description": "Optimistic-concurrency transactional flow authoring session with base_version locking, Undo/Redo, AI Change Review, and Subflow extraction.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["open", "get", "commit_batch", "review_change", "undo", "redo", "extract_subflow"],
                    },
                    "store_path": {"type": "string", "default": ""},
                    "flow_id": {"type": "string", "default": "demo_flow"},
                    "flow_payload": {"type": "object"},
                    "base_version": {"type": "integer", "default": 1},
                    "edits": {"type": "array", "items": {"type": "object"}},
                    "origin": {"type": "string", "default": "agent"},
                    "summary": {"type": "string", "default": ""},
                    "require_review": {"type": "boolean", "default": False},
                    "review_id": {"type": "string", "default": ""},
                    "decision": {"type": "string", "default": "accept"},
                    "start_index": {"type": "integer", "default": 0},
                    "end_index": {"type": "integer", "default": 0},
                    "subflow_name": {"type": "string", "default": "extracted_subflow"},
                },
                "required": ["action"],
            },
        },
        {
            "name": "astron_package_resolve",
            "description": "Resolve RPA package dependency graphs with SemVer ranges, cycle detection, conflict diagnosis, client compatibility check, and topological install ordering.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "root_dependencies": {"type": "object"},
                    "registry_packages": {"type": "array", "items": {"type": "object"}},
                    "client_version": {"type": "string", "default": "1.1.8"},
                },
                "required": ["root_dependencies", "registry_packages"],
            },
        },
        {
            "name": "astron_param_presets",
            "description": "Manage flow runtime parameter cache/presets, personal favorite atomics, and reusable Copilot Prompt presets.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": [
                            "save_last",
                            "get_last",
                            "save_preset",
                            "list_presets",
                            "delete_preset",
                            "toggle_favorite",
                            "list_favorites",
                            "upsert_prompt",
                            "list_prompts",
                            "render_prompt",
                        ],
                    },
                    "store_dir": {"type": "string", "default": ""},
                    "flow_id": {"type": "string", "default": "demo_flow"},
                    "params": {"type": "object"},
                    "remember": {"type": "boolean", "default": True},
                    "preset_name": {"type": "string", "default": ""},
                    "atomic_key": {"type": "string", "default": ""},
                    "label": {"type": "string", "default": ""},
                    "group": {"type": "string", "default": "常用"},
                    "title": {"type": "string", "default": ""},
                    "prompt_template": {"type": "string", "default": ""},
                    "category": {"type": "string", "default": "general"},
                    "tags": {"type": "array", "items": {"type": "string"}},
                    "preset_id": {"type": "string", "default": ""},
                    "keyword": {"type": "string", "default": ""},
                    "variables": {"type": "object"},
                },
                "required": ["action"],
            },
        },
        {
            "name": "astron_sql_html_tools",
            "description": "Injection-safe parameterized SQL builder (SELECT & batch INSERT/UPSERT) and zero-dependency HTML sanitizer/table extractor.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["build_select", "build_batch_insert", "clean_html", "extract_html_tables"],
                    },
                    "table_name": {"type": "string", "default": ""},
                    "columns": {"type": "array", "items": {"type": "string"}},
                    "conditions": {"type": "array", "items": {"type": "object"}},
                    "order_by": {"type": "array", "items": {"type": "object"}},
                    "limit": {"type": "integer", "default": 0},
                    "offset": {"type": "integer", "default": 0},
                    "rows": {"type": "array", "items": {"type": "object"}},
                    "conflict_columns": {"type": "array", "items": {"type": "string"}},
                    "mode": {"type": "string", "default": "insert"},
                    "dialect": {"type": "string", "default": "mysql"},
                    "html_content": {"type": "string", "default": ""},
                    "allowed_tags": {"type": "string", "default": ""},
                },
                "required": ["action"],
            },
        },
        {
            "name": "astron_apa_inspect_har",
            "description": "Inspect a HAR 1.2 HTTP traffic capture to discover API endpoints, auth schemes, and field provenance for zero-UI APA automation.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "har": {"type": "object"},
                    "har_path": {"type": "string"},
                },
            },
        },
        {
            "name": "astron_apa_scaffold_flow",
            "description": "Scaffold a runnable zero-UI Python APA workflow and contract manifest from an inspected HAR payload.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "inspection": {"type": "object"},
                    "har": {"type": "object"},
                    "flow_name": {"type": "string", "default": "apa_generated_flow"},
                    "selected_endpoint_ids": {"type": "array", "items": {"type": "string"}},
                },
            },
        },
        {
            "name": "astron_doctor_diagnose",
            "description": "Run read-only AstronDoctor runtime diagnostics (environment, packages, resources, recent failures) with automatic credential/PII redaction.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "scenario": {
                        "type": "string",
                        "enum": ["current", "recent", "startup", "workflow", "agent"],
                        "default": "current",
                    },
                    "since_minutes": {"type": "integer", "default": 30},
                },
            },
        },
        {
            "name": "astron_ooxml_validate",
            "description": "Validate or repair Office Open XML (.docx/.xlsx/.pptx) archives for ZIP integrity, XML well-formedness, and dangling relationships.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "file_path": {"type": "string"},
                    "repair": {"type": "boolean", "default": False},
                    "output_path": {"type": "string", "default": ""},
                },
                "required": ["file_path"],
            },
        },
        {
            "name": "astron_virtual_desktop_strategy",
            "description": "Detect OS edition and select the optimal desktop isolation mode (Child Session vs Offscreen Desktop vs Isolated Browser).",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "prefer_mode": {"type": "string", "default": "auto"},
                },
            },
        },
        {
            "name": "astron_plugin_digest_verify",
            "description": "Verify SHA-256 contentDigest integrity of all installed transactional plugins in the workspace registry.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "registry_dir": {"type": "string", "default": ""},
                },
            },
        },
        {
            "name": "astron_excel_audit_formulas",
            "description": "Audit Excel workbooks for formula errors (#REF!, #DIV/0!, #VALUE!, #N/A, #NAME?), external links, profile structure, or diff two workbooks cell-by-cell.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["audit", "diff", "profile"], "default": "audit"},
                    "file_path": {"type": "string", "default": ""},
                    "before_path": {"type": "string", "default": ""},
                    "after_path": {"type": "string", "default": ""},
                },
            },
        },
        {
            "name": "astron_email_safe_draft",
            "description": "Pre-flight scan an email draft for external domains, leaked secrets, and forgotten attachments; issue/verify one-time HITL confirmation tokens or search local .eml archives.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["prepare", "verify", "search_eml"], "default": "prepare"},
                    "to_list": {"type": "array", "items": {"type": "string"}},
                    "subject": {"type": "string", "default": ""},
                    "body": {"type": "string", "default": ""},
                    "internal_domains": {"type": "string", "default": ""},
                    "draft_core": {"type": "object"},
                    "confirm_token": {"type": "string", "default": ""},
                    "folder_path": {"type": "string", "default": ""},
                    "query": {"type": "string", "default": ""},
                },
            },
        },
        {
            "name": "astron_humanize_zh",
            "description": "Score Chinese text on a 0-100 AI-style cliché index or rewrite AI-heavy prose into natural human Chinese.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "mode": {"type": "string", "enum": ["score", "humanize"], "default": "humanize"},
                    "text": {"type": "string"},
                },
                "required": ["text"],
            },
        },
        {
            "name": "astron_data_analytics",
            "description": "Run zero-dependency business data analytics: dataset profiling & IQR outliers, conversion funnels, cohort retention matrices, or dimension contribution attribution.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "kind": {"type": "string", "enum": ["profile", "funnel", "cohort", "attribution"], "default": "profile"},
                    "rows": {"type": "array", "items": {"type": "object"}},
                    "events": {"type": "array", "items": {"type": "object"}},
                    "steps": {"type": "array", "items": {"type": "string"}},
                    "before_rows": {"type": "array", "items": {"type": "object"}},
                    "after_rows": {"type": "array", "items": {"type": "object"}},
                    "dimension_key": {"type": "string", "default": ""},
                    "metric_key": {"type": "string", "default": ""},
                },
            },
        },
        {
            "name": "astron_applet_manage",
            "description": "Manage lightweight RPA Applets and their declared persistent KV/DB storage bindings.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["list", "register", "kv_set", "kv_get", "db_insert", "db_query", "delete"], "default": "list"},
                    "manifest": {"type": "object"},
                    "applet_id": {"type": "string", "default": ""},
                    "binding": {"type": "string", "default": "items"},
                    "key": {"type": "string", "default": ""},
                    "value": {},
                    "doc": {"type": "object"},
                },
            },
        },
        {
            "name": "astron_browser_takeover",
            "description": "Manage Human-in-the-Loop browser control handoff (request takeover, resume agent control, list active handoffs) or wait for a browser download to finish.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["request", "resume", "list", "wait_download"], "default": "list"},
                    "session_id": {"type": "string", "default": ""},
                    "reason": {"type": "string", "default": ""},
                    "note": {"type": "string", "default": ""},
                    "download_dir": {"type": "string", "default": ""},
                    "filename_pattern": {"type": "string", "default": "*"},
                    "timeout_seconds": {"type": "number", "default": 15.0},
                },
            },
        },
        {
            "name": "astron_ppt_template",
            "description": "Render native master-preserving PPTX {{var}} templates, read/write slide speaker notes, or extract structured slide JSON.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["render", "get_notes", "set_notes", "extract"], "default": "extract"},
                    "template_path": {"type": "string", "default": ""},
                    "file_path": {"type": "string", "default": ""},
                    "output_path": {"type": "string", "default": ""},
                    "variables": {"type": "object"},
                    "slide_index": {"type": "integer", "default": 1},
                    "notes_text": {"type": "string", "default": ""},
                },
            },
        },
        {
            "name": "astron_report_export",
            "description": "Export structured KPI cards, prose sections, and tables into a self-contained HTML or formal DOCX deliverable report.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "format": {"type": "string", "enum": ["html", "docx"], "default": "html"},
                    "title": {"type": "string"},
                    "output_path": {"type": "string"},
                    "subtitle": {"type": "string", "default": ""},
                    "kpis": {"type": "array", "items": {"type": "object"}},
                    "sections": {"type": "array", "items": {"type": "object"}},
                    "tables": {"type": "array", "items": {"type": "object"}},
                },
                "required": ["title", "output_path"],
            },
        },
        {
            "name": "astron_keyring_diagnose",
            "description": "Diagnose OS Keyring availability (Windows Credential Manager / macOS Keychain / Linux SecretService), headless session detection, and fallback backend health.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "store_dir": {"type": "string", "default": ""},
                },
            },
        },
        {
            "name": "astron_desktop_readiness",
            "description": "Probe virtual desktop / Child Session readiness (desktop handle, Explorer shell, DWM composition, non-black screen ratio, PowerShell availability).",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "image_base64": {"type": "string", "default": ""},
                    "min_non_black_pct": {"type": "number", "default": 1.5},
                },
            },
        },
        {
            "name": "astron_native_ocr",
            "description": "Run zero-dependency OS-native OCR (Windows WinRT OcrEngine / macOS Vision) returning text and line/word bounding boxes, or list installed OS OCR languages.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["recognize", "languages"], "default": "recognize"},
                    "image_path": {"type": "string", "default": ""},
                    "language": {"type": "string", "default": "zh-Hans"},
                    "max_dimension": {"type": "integer", "default": 2560},
                },
            },
        },
        {
            "name": "astron_excel_session",
            "description": "Streaming large-workbook session operations: open, read_range, formulas, outline, search, media, cancel, list, close.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["open", "read_range", "formulas", "outline", "search", "media", "cancel", "list", "close"], "default": "list"},
                    "session_id": {"type": "string", "default": ""},
                    "file_path": {"type": "string", "default": ""},
                    "sheet_name": {"type": "string", "default": ""},
                    "start_row": {"type": "integer", "default": 1},
                    "end_row": {"type": "integer", "default": 100},
                    "query": {"type": "string", "default": ""},
                    "output_dir": {"type": "string", "default": ""},
                    "request_id": {"type": "string", "default": ""},
                },
            },
        },
        {
            "name": "astron_agent_memory_review",
            "description": "Manage Agent long-term memory (remember/recall/extract/profile), run automatic delivery quality review (review), or record/summarize structured work records.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["remember", "recall", "extract", "profile", "review", "work_record", "work_summary"], "default": "profile"},
                    "key": {"type": "string", "default": ""},
                    "value": {"type": "string", "default": ""},
                    "query": {"type": "string", "default": ""},
                    "text": {"type": "string", "default": ""},
                    "task_goal": {"type": "string", "default": ""},
                    "expected_artifacts": {"type": "array", "items": {"type": "string"}},
                    "actual_artifacts": {"type": "array", "items": {"type": "string"}},
                    "execution_log": {"type": "string", "default": ""},
                    "task_name": {"type": "string", "default": ""},
                    "days": {"type": "integer", "default": 7},
                },
            },
        },
        {
            "name": "astron_work_scope_check",
            "description": "Validate filesystem paths against WorkScope roots or URLs against HttpScope domain allowlists & SSRF private-IP blocks.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "kind": {"type": "string", "enum": ["path", "http"], "default": "path"},
                    "target_path": {"type": "string", "default": ""},
                    "allowed_roots": {"type": "array", "items": {"type": "string"}},
                    "url": {"type": "string", "default": ""},
                    "allowed_domains": {"type": "array", "items": {"type": "string"}},
                    "allow_private_ips": {"type": "boolean", "default": False},
                },
            },
        },
        {
            "name": "astron_knowledge_search",
            "description": "Index local documents/text into the offline SQLite FTS5 knowledge base and search with structured source citations.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["index_file", "index_text", "search", "list", "delete"], "default": "search"},
                    "file_path": {"type": "string", "default": ""},
                    "title": {"type": "string", "default": ""},
                    "text": {"type": "string", "default": ""},
                    "query": {"type": "string", "default": ""},
                    "top_k": {"type": "integer", "default": 5},
                    "tag": {"type": "string", "default": ""},
                    "tags": {"type": "array", "items": {"type": "string"}},
                    "doc_id": {"type": "string", "default": ""},
                },
            },
        },
        {
            "name": "astron_turn_ledger",
            "description": "Record and query immutable Agent/Flow Canonical Turns, reasoning timelines, explicit turn cancellations, and ErrorEnvelopes.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["start", "event", "cancel", "finish", "get", "list"], "default": "list"},
                    "session_id": {"type": "string", "default": "default"},
                    "turn_id": {"type": "string", "default": ""},
                    "prompt": {"type": "string", "default": ""},
                    "event_type": {"type": "string", "default": "reasoning"},
                    "title": {"type": "string", "default": ""},
                    "reason": {"type": "string", "default": "user_cancelled"},
                    "status": {"type": "string", "default": "completed"},
                },
            },
        },
        {
            "name": "astron_screen_condition",
            "description": "Evaluate visual IF screen conditions (non_black / brightness_above / contains_text / template_present) or assert average RGB color on a region.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["check", "color"], "default": "check"},
                    "image_path": {"type": "string"},
                    "condition_type": {"type": "string", "default": "non_black"},
                    "expected_text": {"type": "string", "default": ""},
                    "template_path": {"type": "string", "default": ""},
                    "threshold": {"type": "number", "default": 0.85},
                    "target_rgb": {"type": "array", "items": {"type": "integer"}},
                    "tolerance": {"type": "integer", "default": 20},
                },
                "required": ["image_path"],
            },
        },
        {
            "name": "astron_screen_keepalive",
            "description": "Enable/disable compliant runtime OS screen keep-alive (prevent sleep/display-off during RPA) or detect desktop lock state.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["enable", "disable", "lock_state"], "default": "lock_state"},
                    "keep_display": {"type": "boolean", "default": True},
                },
            },
        },
        {
            "name": "astron_pdf_redact",
            "description": "Pre-flight audit sensitive PII in a PDF or permanently scrub matched strings/regexes from the PDF content stream using PyMuPDF physical redaction.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["audit", "redact"], "default": "audit"},
                    "pdf_path": {"type": "string"},
                    "output_path": {"type": "string", "default": ""},
                    "keywords": {"type": "string", "default": ""},
                    "preset_rules": {"type": "string", "default": "cn_id,cn_phone,email,bank_card"},
                    "fill_color": {"type": "string", "default": "black"},
                },
                "required": ["pdf_path"],
            },
        },
        {
            "name": "astron_trading_calendar",
            "description": "Chinese financial/securities trading calendar (A-share market vs bank workday): check trading day, compute T+N/T-N offset, count range, or locate custom special days.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["is_trading_day", "offset", "count", "special"], "default": "is_trading_day"},
                    "date_value": {"type": "string", "default": ""},
                    "offset_days": {"type": "integer", "default": 1},
                    "start_date": {"type": "string", "default": ""},
                    "end_date": {"type": "string", "default": ""},
                    "market": {"type": "string", "enum": ["CN_A", "CN_BANK"], "default": "CN_A"},
                    "special_days": {"type": "array", "items": {"type": "string"}},
                    "n": {"type": "integer", "default": 1},
                },
            },
        },
        {
            "name": "astron_sm2_crypto",
            "description": "GB/T 32918 Chinese national cryptography SM2 operations: generate keypair, sign UTF-8 message with SM3 ZA preprocessing, or verify SM2 signature.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["keygen", "sign", "verify"], "default": "keygen"},
                    "message": {"type": "string", "default": ""},
                    "private_key_hex": {"type": "string", "default": ""},
                    "public_key_hex": {"type": "string", "default": ""},
                    "signature_hex": {"type": "string", "default": ""},
                },
            },
        },
        {
            "name": "astron_input_method",
            "description": "Inspect active OS keyboard layout / input method, list installed layouts, or force English keyboard layout to avoid IME hotkey/password issues.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["current", "list", "switch_english"], "default": "current"},
                    "layout_id": {"type": "string", "default": "00000409"},
                },
            },
        },
        {
            "name": "astron_translate_error",
            "description": "Translate raw Python/Playwright/Office COM/HTTP runtime errors into plain-language Chinese & English diagnoses with actionable remediation steps.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "error_text": {"type": "string"},
                    "lang": {"type": "string", "default": "zh_CN"},
                },
                "required": ["error_text"],
            },
        },
        {
            "name": "astron_enterprise_web",
            "description": "Enterprise Web automation utilities: semantic HTML table cell lookup by row/col name, Shadow DOM piercing JS generator, SAP Fiori / Salesforce LWC dynamic-ID-resilient selector builder, and tab entrancy mutex.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["semantic_table", "shadow_js", "enterprise_selector", "tab_lock"], "default": "tab_lock"},
                    "html": {"type": "string", "default": ""},
                    "row_name": {"type": "string", "default": ""},
                    "col_name": {"type": "string", "default": ""},
                    "selector_chain": {"type": "string", "default": ""},
                    "framework": {"type": "string", "default": "sap_fiori"},
                    "element_attrs": {"type": "object"},
                    "tab_id": {"type": "string", "default": ""},
                    "lock_action": {"type": "string", "default": "status"},
                },
            },
        },
    ]


class LocalMCPServer:
    """Stateless JSON-RPC 2.0 MCP server for local AstronRPA authoring and control."""

    def __init__(
        self,
        catalog: AtomicCatalog | None = None,
        components_dir: Path | str | None = None,
        experience_db: Path | str | None = None,
        wiki_db: Path | str | None = None,
        approval_policy: ToolApprovalPolicy | None = None,
        deps_scanner: Callable[..., dict[str, Any]] | None = None,
        execution_manager: Any = None,
        flow_repo: Any = None,
        browser_manager: Any = None,
        desktop_provider: Callable[[], list[dict[str, Any]]] | None = None,
        max_response_bytes: int = 256_000,
        slow_request_ms: float = 2000.0,
        dynamic_flow_registry_path: Path | str | None = None,
        work_scope: Any = None,
        http_scope: Any = None,
        hard_deny_guard: Any = None,
    ):
        self.catalog = catalog if catalog is not None else AtomicCatalogBuilder(components_dir).build()
        self.validator = FlowValidator(self.catalog)
        self.builder = FlowBuilder(self.catalog)
        self.canvas = CanvasPatchEngine(self.catalog)
        self.dsl = WorkflowDslEngine(self.catalog)
        self.checker = FlowStaticChecker(self.catalog)
        self.copilot = CopilotWorkflowAssistant(self.catalog, dsl_engine=self.dsl, checker=self.checker)
        self.experience = ExperienceStore(experience_db)
        resolved_wiki = wiki_db
        if resolved_wiki is None and experience_db is not None:
            resolved_wiki = Path(experience_db).parent / "wiki.db"
        self.wiki = LocalWikiStore(resolved_wiki)
        self._wiki_synced = False
        self.approval_policy = approval_policy if approval_policy is not None else ToolApprovalPolicy()
        self._deps_scanner = deps_scanner
        self._execution_manager = execution_manager
        self._flow_repo = flow_repo
        self._browser_manager = browser_manager
        self._desktop_provider = desktop_provider
        self.max_response_bytes = max(1024, int(max_response_bytes))
        self.output_capture = BoundedOutputCapture(max_bytes=self.max_response_bytes, max_lines=4000)
        self.slow_request_ms = float(slow_request_ms)
        if dynamic_flow_registry_path is not None:
            self._dynamic_flow_registry_path = Path(dynamic_flow_registry_path)
        elif experience_db is not None:
            self._dynamic_flow_registry_path = Path(experience_db).parent / "mcp_flow_tools.json"
        else:
            self._dynamic_flow_registry_path = None
        self.work_scope = work_scope
        self.http_scope = http_scope
        self.hard_deny_guard = hard_deny_guard

    def _ensure_wiki_synced(self) -> None:
        if not self._wiki_synced:
            self.wiki.sync_from_catalog(self.catalog)
            self._wiki_synced = True

    def _diagnose_chain(self) -> dict[str, Any]:
        browser_count = 0
        try:
            mgr = self._browser_manager
            if mgr is None:
                from astronverse.browser.core.cdp_backend import _DEFAULT_MANAGER

                mgr = _DEFAULT_MANAGER
            browser_count = len(mgr.list_sessions())
        except Exception:
            browser_count = -1
        return {
            "status": "ok",
            "server": SERVER_INFO,
            "catalog_ready": self.catalog.total_count > 0,
            "atomic_count": self.catalog.total_count,
            "execution_manager_attached": self._execution_manager is not None,
            "flow_repo_attached": self._flow_repo is not None,
            "stored_flows": len(self._flow_repo.list_flows()) if self._flow_repo is not None else 0,
            "browser_sessions": browser_count,
            "max_response_bytes": self.max_response_bytes,
        }

    def _latest_failure(self, limit: int = 5) -> dict[str, Any]:
        if self._execution_manager is None:
            return {"found": False, "failure": None, "remedies": []}
        records = list(getattr(self._execution_manager, "_records", {}).values())
        failed = [r.to_dict() for r in records if getattr(r.state, "value", str(r.state)) == "failed"]
        if not failed:
            return {"found": False, "failure": None, "remedies": []}
        failed.sort(key=lambda item: float(item.get("finished_at") or item.get("started_at") or 0.0), reverse=True)
        latest = failed[0]
        remedies = [
            e.to_dict()
            for e in self.experience.query(
                keyword=str(latest.get("error") or ""),
                atomic_id=str(latest.get("current_atomic") or "") or None,
                limit=max(1, min(limit, 20)),
            )
        ]
        return {"found": True, "failure": latest, "remedies": remedies}

    def _inspect_browser(self, args: dict[str, Any]) -> dict[str, Any]:
        mgr = self._browser_manager
        if mgr is None:
            from astronverse.browser.core.cdp_backend import _DEFAULT_MANAGER

            mgr = _DEFAULT_MANAGER
        action = str(args.get("action") or "list")
        if action == "list":
            sessions = mgr.list_sessions()
            return {"count": len(sessions), "sessions": sessions}
        session_id = str(args.get("session_id") or "")
        if not session_id:
            raise ValueError("session_id is required for browser inspection actions.")
        sess = mgr.get(session_id)
        if action == "validate_locator":
            selector = str(args.get("selector") or "")
            if not selector:
                raise ValueError("selector is required for validate_locator.")
            count = sess.page.locator(selector).count()
            return {"session_id": session_id, "selector": selector, "count": count, "valid": count > 0}
        if action == "count_iframes":
            frames = list(getattr(sess.page, "frames", []))
            return {
                "session_id": session_id,
                "total_frames": len(frames),
                "iframe_count": max(0, len(frames) - 1),
            }
        if action == "eval_js":
            script = str(args.get("script") or "")
            return {"session_id": session_id, "result": sess.page.evaluate(script)}
        raise ValueError(f"Unsupported browser inspect action: {action}")

    def _scan_dependencies(self, arguments: dict[str, Any]) -> dict[str, Any]:
        if self._deps_scanner is not None:
            return self._deps_scanner(**arguments)
        try:
            from astronverse.scheduler.utils.dependency_scanner import scan_dependencies

            return scan_dependencies(
                source_code=arguments.get("source_code"),
                target_path=arguments.get("target_path"),
            )
        except Exception as exc:
            return {"error": f"Dependency scanner unavailable: {exc}"}

    def list_resources(self) -> list[dict[str, Any]]:
        return [
            {
                "uri": "astron://catalog/index",
                "name": "AstronRPA Component Index",
                "mimeType": "application/json",
            },
            {
                "uri": "astron://catalog/compact",
                "name": "AstronRPA Compact Atomic Reference",
                "mimeType": "text/markdown",
            },
            {
                "uri": "astron://schema/flow-v1",
                "name": "AstronRPA Declarative FlowSpec JSON Schema",
                "mimeType": "application/json",
            },
            {
                "uri": "astron://dsl/guide",
                "name": "AstronRPA Workflow DSL v1.0 Guide",
                "mimeType": "text/markdown",
            },
        ]

    def read_resource(self, uri: str) -> dict[str, Any]:
        if uri == "astron://catalog/index":
            text = json.dumps(self.catalog.list_components(), ensure_ascii=False, indent=2)
            return {"contents": [{"uri": uri, "mimeType": "application/json", "text": text}]}
        if uri == "astron://catalog/compact":
            return {"contents": [{"uri": uri, "mimeType": "text/markdown", "text": self.catalog.compact_prompt()}]}
        if uri == "astron://schema/flow-v1":
            schema = FlowSpec.model_json_schema()
            text = json.dumps(schema, ensure_ascii=False, indent=2)
            return {"contents": [{"uri": uri, "mimeType": "application/json", "text": text}]}
        if uri == "astron://dsl/guide":
            return {"contents": [{"uri": uri, "mimeType": "text/markdown", "text": self.dsl.guide()}]}
        raise KeyError(f"Unknown resource URI: {uri}")

    def _list_dynamic_flow_tools(self) -> list[dict[str, Any]]:
        if self._dynamic_flow_registry_path is None or not self._dynamic_flow_registry_path.is_file():
            return []
        try:
            from astronverse.runner.integration_hub import DynamicMcpFlowRegistry

            reg = DynamicMcpFlowRegistry(self._dynamic_flow_registry_path)
            return reg.list_tools()
        except Exception:
            logger.debug("Failed to read dynamic MCP flow registry", exc_info=True)
            return []

    def list_tools(self) -> list[dict[str, Any]]:
        """Return built-in MCP tools merged with dynamically registered local RPA flow tools."""
        tools = list(_tool_defs())
        seen = {t["name"] for t in tools}
        for item in self._list_dynamic_flow_tools():
            tname = str(item.get("tool_name") or "").strip()
            if not tname or tname in seen:
                continue
            seen.add(tname)
            tools.append(
                {
                    "name": tname,
                    "description": str(item.get("description") or f"Execute RPA flow '{item.get('flow_id')}'"),
                    "inputSchema": item.get("inputSchema")
                    or {"type": "object", "properties": {}, "additionalProperties": True},
                }
            )
        return tools

    def _enforce_runtime_guardrails(self, name: str, args: dict[str, Any]) -> dict[str, Any] | None:
        """Enforce AgentHardDenyGuard, WorkScope, and HttpScope before executing any MCP tool."""
        if name not in {"astron_agent_guard", "astron_work_scope_check"}:
            cmd_val = args.get("command") or args.get("shell_command") or args.get("cmd")
            if isinstance(cmd_val, str) and cmd_val.strip():
                guard = self.hard_deny_guard
                if guard is None:
                    try:
                        from astronverse.runner.agent_guard_journal import AgentHardDenyGuard

                        guard = AgentHardDenyGuard()
                    except Exception:
                        guard = None
                if guard is not None:
                    res = guard.evaluate_command(cmd_val)
                    if res.get("decision") in {"deny", "hard_deny"}:
                        return {"error": f"Blocked by AgentHardDenyGuard: {res.get('reason')}", "guard": res}

            if self.work_scope is not None:
                for pkey in (
                    "path",
                    "file_path",
                    "target_path",
                    "output_path",
                    "pdf_path",
                    "workbook_path",
                    "pptx_path",
                    "image_path",
                ):
                    pval = args.get(pkey)
                    if isinstance(pval, str) and pval.strip():
                        chk = self.work_scope.check_path(pval, mode="write" if "output" in pkey else "read")
                        if not chk.get("allowed", False):
                            return {"error": f"Blocked by WorkScope ({pkey}): {chk.get('reason')}", "scope": chk}

            if self.http_scope is not None:
                for ukey in ("url", "target_url", "endpoint", "manifest_url", "callback_url"):
                    uval = args.get(ukey)
                    if isinstance(uval, str) and uval.strip():
                        chk = self.http_scope.check_url(uval)
                        if not chk.get("allowed", False):
                            return {"error": f"Blocked by HttpScope ({ukey}): {chk.get('reason')}", "scope": chk}
        return None

    def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        args = dict(arguments or {})
        approved = bool(args.pop("_approved", False))
        t0 = time.perf_counter()
        try:
            guard_block = self._enforce_runtime_guardrails(name, args)
            if guard_block is not None:
                return {
                    "isError": True,
                    "content": [{"type": "text", "text": json.dumps(guard_block, ensure_ascii=False)}],
                    "structuredContent": guard_block,
                }
            policy_eval = self.approval_policy.evaluate(name, args, approved=approved)
            if policy_eval.decision != ApprovalDecision.ALLOW:
                blocked = {
                    "error": policy_eval.reason,
                    "approval": policy_eval.to_dict(),
                }
                return {
                    "isError": True,
                    "content": [{"type": "text", "text": json.dumps(blocked, ensure_ascii=False)}],
                    "structuredContent": blocked,
                }
            payload = self._dispatch_tool(name, args)
            text = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False, indent=2)
            captured = self.output_capture.capture(text)
            text = captured.text
            truncated = captured.truncated
            elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)
            if elapsed_ms > self.slow_request_ms:
                logger.warning("Slow MCP tool '%s' took %.2f ms", name, elapsed_ms)
            result: dict[str, Any] = {
                "isError": False,
                "content": [{"type": "text", "text": text}],
                "meta": {
                    "duration_ms": elapsed_ms,
                    "truncated": truncated,
                    "original_bytes": captured.original_bytes,
                    "risk_tier": policy_eval.risk_tier.value,
                },
            }
            if isinstance(payload, dict) and not truncated:
                result["structuredContent"] = payload
            return result
        except Exception as exc:
            err_payload = {"error": str(exc)}
            return {
                "isError": True,
                "content": [{"type": "text", "text": json.dumps(err_payload, ensure_ascii=False)}],
                "structuredContent": err_payload,
            }

    def _dispatch_tool(self, name: str, args: dict[str, Any]) -> Any:
        if name == "astron_catalog_list":
            if args.get("components_only"):
                return {"components": self.catalog.list_components(), "total_atomics": self.catalog.total_count}
            return self.catalog.search(
                query=str(args.get("query", "")),
                component=args.get("component"),
                limit=int(args.get("limit", 30)),
                offset=int(args.get("offset", 0)),
            )
        if name == "astron_catalog_get":
            atomic_id = str(args.get("atomic_id", ""))
            spec = self.catalog.get(atomic_id)
            if spec is None:
                raise ValueError(f"Atomic operation not found: {atomic_id}")
            return spec.to_dict()
        if name == "astron_catalog_compact":
            return self.catalog.compact_prompt(
                components=args.get("components"),
                query=str(args.get("query", "")),
                max_chars=int(args.get("max_chars", 12000)),
            )
        if name == "astron_flow_validate":
            flow = FlowSpec.model_validate(args["flow"])
            return self.validator.validate(flow).model_dump()
        if name == "astron_flow_build":
            flow = FlowSpec.model_validate(args["flow"])
            code = self.builder.build_python(flow)
            validation = self.validator.validate(flow).model_dump()
            return {"code": code, "validation": validation}
        if name == "astron_deps_scan":
            return self._scan_dependencies(args)
        if name == "astron_experience_record":
            entry = self.experience.record(
                component=str(args["component"]),
                atomic_id=str(args["atomic_id"]),
                symptom=str(args["symptom"]),
                remedy=str(args["remedy"]),
                tags=args.get("tags"),
            )
            return entry.to_dict()
        if name == "astron_experience_query":
            entries = self.experience.query(
                keyword=str(args.get("keyword", "")),
                component=args.get("component"),
                atomic_id=args.get("atomic_id"),
                limit=int(args.get("limit", 10)),
            )
            return {"count": len(entries), "items": [e.to_dict() for e in entries]}
        if name == "astron_canvas_semantics":
            return self.canvas.extract_semantics(list(args.get("nodes") or []))
        if name == "astron_canvas_patch":
            req = CanvasPatchRequest.model_validate({"ops": args.get("ops") or []})
            return self.canvas.apply_patch(list(args.get("nodes") or []), req)
        if name == "astron_local_run":
            if self._execution_manager is None:
                raise RuntimeError("Local execution manager is not attached to this MCP server.")
            flow_id = str(args.get("flow_id") or "")
            if args.get("flow") is not None:
                if self._flow_repo is None:
                    raise RuntimeError("Local flow repository is not attached to this MCP server.")
                spec = FlowSpec.model_validate(args["flow"])
                meta = self._flow_repo.import_flow_spec(spec, overwrite=True)
                flow_id = str(meta["id"])
            if not flow_id:
                raise ValueError("Provide either 'flow_id' or inline 'flow'.")
            rec = self._execution_manager.start(
                flow_id=flow_id,
                init_params=dict(args.get("init_params") or {}),
                wait=bool(args.get("wait", True)),
                timeout_seconds=float(args.get("timeout_seconds", 60.0)),
            )
            return rec.to_dict()
        if name == "astron_local_status":
            if self._execution_manager is None:
                raise RuntimeError("Local execution manager is not attached to this MCP server.")
            exec_id = args.get("execution_id")
            if exec_id:
                return self._execution_manager.get_status(str(exec_id)).to_dict()
            items = self._execution_manager.list_running()
            return {"count": len(items), "executions": items}
        if name == "astron_local_control":
            if self._execution_manager is None:
                raise RuntimeError("Local execution manager is not attached to this MCP server.")
            rec = self._execution_manager.control(str(args["execution_id"]), str(args["action"]))
            return rec.to_dict()
        if name == "astron_browser_inspect":
            return self._inspect_browser(args)
        if name == "astron_diagnose_chain":
            return self._diagnose_chain()
        if name == "astron_execution_latest_failure":
            return self._latest_failure(limit=int(args.get("limit", 5)))
        if name == "astron_canvas_repair_step":
            repaired = self.canvas.repair_failed_step(
                nodes=list(args.get("nodes") or []),
                failed_node_id=str(args["failed_node_id"]),
                replacement_args=args.get("replacement_args"),
                replacement_atomic_id=args.get("replacement_atomic_id"),
                alias=args.get("alias"),
                disable_on_fallback=bool(args.get("disable_on_fallback", False)),
            )
            symptom = str(args.get("record_symptom") or "").strip()
            remedy = str(args.get("record_remedy") or "").strip()
            if symptom and remedy:
                atomic_id = str(repaired["after"].get("atomic_id") or "")
                comp = atomic_id.split(".")[0] if "." in atomic_id else "canvas"
                self.experience.record(component=comp, atomic_id=atomic_id, symptom=symptom, remedy=remedy)
            return repaired
        if name == "astron_flow_variables":
            return self.canvas.manage_variables(
                variables=list(args.get("variables") or []),
                action=str(args["action"]),
                name=str(args.get("name") or ""),
                value=args.get("value"),
                new_name=str(args.get("new_name") or ""),
                var_type=str(args.get("var_type") or "Str"),
                query=str(args.get("query") or ""),
            )
        if name == "astron_visual_validate":
            from astronverse.vision.color import ColorVision

            image_path = str(args["image_path"])
            target_hex = str(args.get("target_hex") or "")
            if not target_hex:
                raise ValueError("astron_visual_validate requires 'target_hex'.")
            match = ColorVision.find_color(
                image_path=image_path,
                target_hex=target_hex,
                tolerance=int(args.get("tolerance", 10)),
            )
            return {"matched": match is not None, "target_hex": target_hex, "location": match}
        if name == "astron_ui_catalog":
            return DialogUIDesigner.catalog()
        if name == "astron_ui_snapshot":
            return DialogUIDesigner.snapshot(
                spec=args.get("spec"),
                query=str(args.get("query") or ""),
                control_type=str(args.get("control_type") or ""),
            )
        if name == "astron_ui_patch":
            return DialogUIDesigner.apply_patch(spec=args.get("spec"), ops=list(args.get("ops") or []))
        if name == "astron_desktop_inspect":
            return inspect_desktop_windows(
                title_contains=str(args.get("title_contains") or ""),
                class_name=str(args.get("class_name") or ""),
                backend_provider=self._desktop_provider,
            )
        if name == "astron_packager_preflight":
            from astronverse.runner.packager import preflight_package_check

            target_dir = args.get("flow_dir")
            if not target_dir and args.get("flow_id"):
                if self._flow_repo is None:
                    raise RuntimeError("Local flow repository is not attached.")
                target_dir = str(self._flow_repo.get_flow_dir(str(args["flow_id"])))
            if not target_dir:
                raise ValueError("Provide either 'flow_id' or 'flow_dir'.")
            return preflight_package_check(target_dir)
        if name == "astron_dsl_guide":
            return self.dsl.guide(
                components=args.get("components"),
                query=str(args.get("query", "")),
                max_chars=int(args.get("max_chars", 8000)),
            )
        if name == "astron_dsl_compile":
            return self.dsl.compile(
                dsl_text=str(args["dsl_text"]),
                emit_python=bool(args.get("emit_python", True)),
            )
        if name == "astron_dsl_decompile":
            return {
                "dsl": self.dsl.decompile(
                    flow=args.get("flow"),
                    nodes=args.get("nodes"),
                    flow_id=str(args.get("flow_id") or "canvas_flow"),
                    name=str(args.get("name") or "Canvas Flow"),
                    variables=args.get("variables"),
                )
            }
        if name == "astron_flow_check":
            spec = self.copilot._resolve_flow(
                flow=args.get("flow"),
                dsl_text=args.get("dsl_text"),
                nodes=args.get("nodes"),
            )
            return self.checker.check(spec).model_dump()
        if name == "astron_copilot_spec":
            return self.copilot.spec(
                requirement=str(args["requirement"]),
                components_hint=args.get("components_hint"),
                flow_id=str(args.get("flow_id") or "draft_flow"),
            )
        if name == "astron_copilot_explain":
            return self.copilot.explain(
                flow=args.get("flow"),
                dsl_text=args.get("dsl_text"),
                nodes=args.get("nodes"),
            )
        if name == "astron_copilot_appreview":
            return self.copilot.appreview(
                flow=args.get("flow"),
                dsl_text=args.get("dsl_text"),
                nodes=args.get("nodes"),
            )
        if name == "astron_wiki_search":
            self._ensure_wiki_synced()
            hits = self.wiki.search(
                query=str(args.get("query", "")),
                category=args.get("category"),
                limit=int(args.get("limit", 8)),
            )
            return {
                "count": len(hits),
                "items": [h.to_dict() for h in hits],
                "stats": self.wiki.stats(),
            }
        if name == "astron_policy_evaluate":
            evaluation = self.approval_policy.evaluate(
                tool_name=str(args["tool_name"]),
                args=args.get("arguments"),
                approved=bool(args.get("approved", False)),
            )
            return evaluation.to_dict()
        if name == "astron_local_form_submit":
            if self._execution_manager is None:
                raise RuntimeError("Local execution manager is not attached to this MCP server.")
            return self._execution_manager.submit_form(
                str(args["execution_id"]),
                dict(args.get("input_json") or {}),
            )
        if name == "astron_skills_list":
            from astronverse.runner.skills_manager import SkillsManager

            default_dir = (
                (self._flow_repo.root_dir.parent / "skills")
                if self._flow_repo is not None
                else (Path.home() / ".astron-rpa" / "skills")
            )
            mgr = SkillsManager(args.get("skills_dir") or default_dir)
            items = mgr.list_skills()
            return {"count": len(items), "skills": items}
        if name == "astron_skills_validate":
            from astronverse.runner.skills_manager import validate_skill_dir

            return validate_skill_dir(str(args["skill_dir"]))
        if name == "astron_flow_patterns":
            from astronverse.local_mcp.flow_patterns import search_flow_patterns

            return search_flow_patterns(
                query=str(args.get("query", "")),
                category=str(args.get("category", "")),
                limit=int(args.get("limit", 5)),
            )
        if name == "astron_excel_inspect":
            from astronverse.local_mcp.flow_patterns import inspect_excel_workbook

            return inspect_excel_workbook(
                file_path=str(args["file_path"]),
                sheet_name=str(args.get("sheet_name", "")),
                max_rows=int(args.get("max_rows", 5)),
                max_cols=int(args.get("max_cols", 30)),
            )
        if name == "astron_datatable_inspect":
            from astronverse.local_mcp.flow_patterns import inspect_datatable_file

            return inspect_datatable_file(
                file_path=str(args["file_path"]),
                max_rows=int(args.get("max_rows", 5)),
            )
        if name == "astron_flow_outline":
            nodes = list(args.get("nodes") or [])
            mode = str(args.get("mode") or "outline").strip().lower()
            return build_flow_structure(nodes) if mode == "structure" else build_flow_outline(nodes)
        if name == "astron_flow_segment":
            return slice_flow_segment(
                nodes=list(args.get("nodes") or []),
                start_index=int(args.get("start_index", 0)),
                count=int(args.get("count", 20)),
            )
        if name == "astron_flow_search":
            return search_flow_nodes(
                nodes=list(args.get("nodes") or []),
                query=str(args.get("query") or ""),
            )
        if name == "astron_patch_preview":
            return preview_and_apply_patch(
                nodes=list(args.get("nodes") or []),
                patch_ops=list(args.get("patch_ops") or []),
                apply=bool(args.get("apply", False)),
            )
        if name == "astron_variable_rename":
            return rename_flow_variable(
                nodes=list(args.get("nodes") or []),
                old_name=str(args["old_name"]),
                new_name=str(args["new_name"]),
                variables=args.get("variables"),
            )
        if name == "astron_windows_validate":
            windows = args.get("windows")
            if windows is None:
                inspected = inspect_desktop_windows(backend_provider=self._desktop_provider)
                windows = list(inspected.get("windows") or [])
            return validate_desktop_window_selector(
                windows=list(windows),
                title_regex=str(args.get("title_regex") or ""),
                class_regex=str(args.get("class_regex") or ""),
                process_name=str(args.get("process_name") or ""),
            )
        if name == "astron_browser_visual_resolve":
            from astronverse.browser.fingerprint_browser import FingerprintBrowser

            sid = str(args.get("session_id") or "")
            page_eval = None
            if sid and self._browser_manager is not None:
                sess = self._browser_manager.get(sid)
                page_eval = sess.page
            return FingerprintBrowser.resolve_visual_point_to_dom(
                x=float(args["x"]),
                y=float(args["y"]),
                session_id="" if page_eval is not None else sid,
                page_or_evaluator=page_eval,
            )
        if name == "astron_runtime_capabilities":
            return probe_runtime_capabilities()
        if name == "astron_tools_compact":
            return compact_tools_for_intent(
                tools=_tool_defs(),
                intent=str(args.get("intent") or ""),
                max_tools=int(args.get("max_tools", 12)),
                max_desc_chars=int(args.get("max_desc_chars", 90)),
            )
        if name == "astron_args_coerce":
            target_name = str(args["tool_name"])
            target_def = next((t for t in _tool_defs() if t.get("name") == target_name), None)
            if target_def is None:
                raise ValueError(f"Unknown target tool: {target_name}")
            return coerce_tool_arguments(
                schema=target_def.get("inputSchema") or {},
                raw_args=dict(args.get("arguments") or {}),
            )
        if name == "astron_image_annotate_grid":
            return annotate_screenshot_with_grid(
                image_path=str(args["image_path"]),
                output_path=str(args.get("output_path") or ""),
                grid_step=int(args.get("grid_step", 100)),
                markers=args.get("markers"),
                max_width=int(args.get("max_width", 1280)),
            )
        if name == "astron_execution_diff":
            return build_execution_diff_view(
                prev_run=dict(args.get("prev_run") or {}),
                curr_run=dict(args.get("curr_run") or {}),
            )
        if name == "astron_element_heal":
            from astronverse.browser.element_healer import ElementHealer

            if args.get("candidates") is not None:
                fp = args.get("fingerprint") or ElementHealer.make_element_fingerprint(
                    element_info=dict(args.get("element_info") or {})
                )
                return ElementHealer.heal_element_selector(
                    fingerprint=dict(fp),
                    candidates=list(args.get("candidates") or []),
                    min_score=float(args.get("min_score", 0.55)),
                )
            return ElementHealer.make_element_fingerprint(element_info=dict(args.get("element_info") or {}))
        if name == "astron_custom_instruction_create":
            ws = args.get("workspace_dir") or (
                str(self._flow_repo.root_dir.parent) if self._flow_repo is not None else str(Path.home() / ".astron-rpa")
            )
            return create_custom_python_instruction(
                workspace_dir=ws,
                name=str(args["name"]),
                title=str(args["title"]),
                description=str(args["description"]),
                params=list(args.get("params") or []),
                body_code=str(args["body_code"]),
                output_name=str(args.get("output_name") or "result"),
            )
        if name == "astron_history_compact":
            return compact_conversation_history(
                messages=list(args.get("messages") or []),
                keep_recent=int(args.get("keep_recent", 6)),
                max_summary_chars=int(args.get("max_summary_chars", 2000)),
            )
        if name == "astron_resource_lock":
            from astronverse.runner.orchestration_ops import ResourceMutexManager

            ws_root = (
                self._flow_repo.root_dir.parent
                if self._flow_repo is not None
                else (Path.home() / ".astron-rpa")
            )
            mgr = ResourceMutexManager(ws_root / "resource_locks.sqlite3")
            act = str(args.get("action") or "list").strip().lower()
            if act == "acquire":
                return mgr.acquire(
                    resource_key=str(args.get("resource_key") or ""),
                    owner_id=str(args.get("owner_id") or "mcp_agent"),
                    ttl_seconds=float(args.get("ttl_seconds", 60.0)),
                )
            if act == "unlock":
                return mgr.unlock(
                    resource_key=str(args.get("resource_key") or ""),
                    owner_id=str(args.get("owner_id") or ""),
                )
            locks = mgr.list_locks()
            return {"count": len(locks), "locks": locks}
        if name == "astron_text_token_count":
            from astronverse.runner.polish_ops import estimate_text_tokens

            return estimate_text_tokens(
                text=str(args.get("text") or ""),
                model=str(args.get("model") or "gpt-4o"),
            )
        if name == "astron_resource_tx":
            from astronverse.runner.polish_ops import ResourceTransactionManager

            if not hasattr(self, "_resource_tx_mgr"):
                ws_root = (
                    self._flow_repo.root_dir.parent
                    if self._flow_repo is not None
                    else (Path.home() / ".astron-rpa")
                )
                self._resource_tx_mgr = ResourceTransactionManager(ws_root / "tx_resources")
            txm = self._resource_tx_mgr
            act = str(args["action"]).strip().lower()
            if act == "begin":
                return txm.begin(label=str(args.get("label") or ""))
            if act == "stage_write":
                return txm.stage_write(
                    transaction_id=str(args["transaction_id"]),
                    relative_path=str(args["relative_path"]),
                    content=str(args.get("content") or ""),
                )
            if act == "commit":
                return txm.commit(transaction_id=str(args["transaction_id"]))
            if act == "rollback":
                return txm.rollback(transaction_id=str(args["transaction_id"]))
            raise ValueError(f"Unsupported resource tx action: {act}")
        if name == "astron_browser_use_snapshot":
            from astronverse.browser.browser_use_snapshot import BrowserUseBridge

            sid = str(args.get("session_id") or "")
            page_eval = self._browser_manager.get(sid).page if (sid and self._browser_manager is not None) else None
            return BrowserUseBridge.capture_accessibility_snapshot(
                session_id="" if page_eval is not None else sid,
                max_elements=int(args.get("max_elements", 150)),
                page_or_evaluator=page_eval,
            )
        if name == "astron_browser_use_act":
            from astronverse.browser.browser_use_snapshot import BrowserUseBridge

            sid = str(args.get("session_id") or "")
            page_eval = self._browser_manager.get(sid).page if (sid and self._browser_manager is not None) else None
            return BrowserUseBridge.act_on_element_ref(
                ref_id=str(args["ref_id"]),
                action=str(args.get("action") or "click"),
                value=str(args.get("value") or ""),
                session_id="" if page_eval is not None else sid,
                page_or_evaluator=page_eval,
            )
        if name == "astron_robot_health":
            from astronverse.runner.enterprise_ops import collect_robot_health_telemetry

            return collect_robot_health_telemetry(warn_mem_mb=float(args.get("warn_mem_mb", 1500.0)))
        if name == "astron_asset_manage":
            from astronverse.system.asset_store import EnterpriseAssetStore

            store = EnterpriseAssetStore(db_path=str(args.get("db_path") or "") or None)
            act = str(args.get("action") or "list").strip().lower()
            env = str(args.get("env") or "prod").strip().lower()
            if act == "list":
                items = store.list_assets(env=str(args.get("env") or ""), mask_secrets=True)
                return {"ok": True, "count": len(items), "assets": items}
            if act == "set":
                rec = store.set_asset(
                    name=str(args.get("name") or ""),
                    value=args.get("value"),
                    value_type=str(args.get("value_type") or "str"),
                    env=env,
                    description=str(args.get("description") or ""),
                )
                return {"ok": True, "asset": rec}
            if act == "get":
                return {
                    "ok": True,
                    "asset": store.get_asset(name=str(args.get("name") or ""), env=env, mask_secret=True),
                }
            if act == "delete":
                return {"ok": True, "deleted": store.delete_asset(name=str(args.get("name") or ""), env=env)}
            raise ValueError(f"Unsupported asset action: {act}")
        if name == "astron_url_link_sign":
            from astronverse.runner.shadow_finale_ops import UrlProtocolSecurityGate

            gate = UrlProtocolSecurityGate(secret_key=str(args.get("secret_key") or "astron-local-url-gate"))
            act = str(args.get("action") or "sign").strip().lower()
            if act == "sign":
                link = gate.build_signed_link(
                    flow_id=str(args.get("flow_id") or ""),
                    params=dict(args.get("params") or {}),
                )
                return {"ok": True, "url": link}
            if act == "verify":
                return gate.verify_and_parse(url=str(args.get("url") or ""))
            if act == "reg_script":
                exe = str(args.get("executable_path") or r"C:\Program Files\AstronRPA\AstronRPA.exe")
                return {"ok": True, "reg_script": gate.render_windows_reg_script(exe)}
            raise ValueError(f"Unsupported url link action: {act}")
        if name == "astron_databook_manage":
            from astronverse.datatable.databook_ext import DataBookStore

            store = DataBookStore(db_path=str(args.get("db_path") or "") or None)
            act = str(args.get("action") or "list").strip().lower()
            sname = str(args.get("sheet_name") or "Sheet1")
            if act == "list":
                sheets = store.list_sheets()
                return {"ok": True, "count": len(sheets), "sheets": sheets}
            if act == "create":
                return store.create_sheet(sheet_name=sname, headers=args.get("headers"))
            if act == "append":
                return store.append_row(sheet_name=sname, values=args.get("values") or [])
            if act == "read":
                return store.read_sheet(sheet_name=sname)
            if act == "export":
                return store.export_sheet(sheet_name=sname, output_path=str(args.get("output_path") or ""))
            raise ValueError(f"Unsupported databook action: {act}")
        if name == "astron_watchdog_stack_dump":
            from astronverse.runner.stuck_watchdog import capture_all_thread_stacks

            stacks = capture_all_thread_stacks(max_frames=int(args.get("max_frames", 40)))
            return {"ok": True, "thread_count": len(stacks), "threads": stacks}
        if name == "astron_error_diagnose":
            from astronverse.runner.studio_governance import RuntimeDiagnosticsEngine

            db = Path(str(args.get("db_path") or (Path.home() / ".astron-rpa" / "diagnostics.sqlite3")))
            eng = RuntimeDiagnosticsEngine(db)
            act = str(args.get("action") or "capture").strip().lower()
            if act == "capture":
                return eng.capture_error_snapshot(
                    execution_id=str(args.get("execution_id") or ""),
                    flow_id=str(args.get("flow_id") or ""),
                    step_id=str(args.get("step_id") or ""),
                    error_message=str(args.get("error_message") or ""),
                    variables=dict(args.get("variables") or {}),
                )
            if act == "list":
                recs = eng.list_records(limit=30)
                return {"ok": True, "count": len(recs), "records": recs}
            if act == "resolve":
                return eng.mark_resolved(str(args.get("record_id") or ""), str(args.get("resolution_note") or ""))
            raise ValueError(f"Unsupported diagnose action: {act}")
        if name == "astron_flow_search_refs":
            from astronverse.local_mcp.flow_inspector import (
                find_orphan_resources,
                find_references,
                search_flow_blocks,
            )

            act = str(args.get("action") or "search").strip().lower()
            if act == "search":
                flows = dict(args.get("flows") or {})
                if not flows and args.get("flow_spec"):
                    flows = {"flow": dict(args["flow_spec"])}
                return search_flow_blocks(flows, str(args.get("query") or ""), scope=str(args.get("scope") or "all"))
            if act == "references":
                return find_references(dict(args.get("flow_spec") or {}), str(args.get("symbol_name") or ""))
            if act == "orphans":
                return find_orphan_resources(dict(args.get("flow_spec") or {}), clean=bool(args.get("clean", False)))
            raise ValueError(f"Unsupported flow_search_refs action: {act}")
        if name == "astron_flow_version_diff":
            from astronverse.runner.studio_governance import FlowVersionStore

            db = Path(str(args.get("db_path") or (Path.home() / ".astron-rpa" / "flow_versions.sqlite3")))
            vs = FlowVersionStore(db)
            act = str(args.get("action") or "list").strip().lower()
            fid = str(args.get("flow_id") or "")
            if act == "publish":
                return vs.publish_snapshot(
                    flow_id=fid,
                    flow_spec=dict(args.get("flow_spec") or {}),
                    version=str(args.get("version") or ""),
                    changelog=str(args.get("changelog") or ""),
                )
            if act == "list":
                items = vs.list_versions(flow_id=fid)
                return {"ok": True, "count": len(items), "versions": items}
            if act == "diff":
                return vs.diff_versions(fid, str(args.get("from_version") or ""), str(args.get("to_version") or ""))
            if act == "rollback":
                return vs.rollback_version(fid, str(args.get("version") or ""))
            raise ValueError(f"Unsupported version action: {act}")
        if name == "astron_cache_clean":
            from astronverse.runner.studio_governance import DiskCacheGovernance

            return DiskCacheGovernance.scan_and_clean(
                workspace_root=str(args["workspace_root"]),
                categories=args.get("categories"),
                keep_days=float(args.get("keep_days", 7.0)),
                dry_run=bool(args.get("dry_run", True)),
            )
        if name == "astron_kb_rag":
            from astronverse.ai.agent_brain_ext import LocalKnowledgeBase

            db = Path(str(args.get("db_path") or (Path.home() / ".astron-rpa" / "local_kb.sqlite3")))
            kb = LocalKnowledgeBase(db)
            act = str(args.get("action") or "search").strip().lower()
            if act == "ingest":
                return kb.ingest_document(
                    kb_name=str(args.get("kb_name") or "default"),
                    doc_id=str(args.get("doc_id") or "doc"),
                    content=str(args.get("content") or ""),
                )
            if act == "search":
                return kb.search(
                    kb_name=str(args.get("kb_name") or "default"),
                    query=str(args.get("query") or ""),
                    top_k=int(args.get("top_k", 5)),
                )
            raise ValueError(f"Unsupported kb action: {act}")
        if name == "astron_agent_brain":
            from astronverse.ai.agent_brain_ext import AgentBrainExt

            act = str(args.get("action") or "").strip().lower()
            if act == "classify":
                return AgentBrainExt.classify_intent(
                    text=str(args.get("text") or ""),
                    categories=dict(args.get("categories") or {}),
                )
            if act == "extract":
                return AgentBrainExt.extract_parameters(
                    text=str(args.get("text") or ""),
                    schema=list(args.get("schema") or []),
                )
            if act == "aggregate":
                return {
                    "ok": True,
                    "value": AgentBrainExt.aggregate_variables(
                        candidates=list(args.get("candidates") or []),
                        strategy=str(args.get("strategy") or "first_non_empty"),
                    ),
                }
            raise ValueError(f"Unsupported agent_brain action: {act}")
        if name == "astron_roi_metrics":
            from astronverse.system.usbhub_roi_ext import BusinessRoiStore

            store = BusinessRoiStore(db_path=str(args.get("db_path") or "") or None)
            act = str(args.get("action") or "summary").strip().lower()
            if act == "record":
                return store.record(
                    flow_id=str(args.get("flow_id") or "default_flow"),
                    order_count=int(args.get("order_count", 1)),
                    manual_minutes_per_order=float(args.get("manual_minutes_per_order", 5.0)),
                )
            if act == "summary":
                return store.summary(
                    flow_id=str(args.get("flow_id") or ""),
                    hourly_wage_cny=float(args.get("hourly_wage_cny", 60.0)),
                )
            raise ValueError(f"Unsupported roi action: {act}")
        if name == "astron_cron_preview":
            from astronverse.dataprocess.query_ini_cron_ext import DataToolsExt

            return DataToolsExt.cron_next_runs(
                cron_expr=str(args["cron_expr"]),
                count=int(args.get("count", 5)),
                start_iso=str(args.get("start_iso") or ""),
            )
        if name == "astron_alarm_manage":
            from astronverse.runner.alarm_engine import OpsAlarmEngine

            sp = str(args.get("store_path") or (Path.home() / ".astronverse" / "ops_alarms.json"))
            eng = OpsAlarmEngine(sp)
            act = str(args.get("action") or "").strip().lower()
            if act == "upsert_rule":
                return eng.upsert_rule(
                    name=str(args.get("name") or "default_alarm"),
                    event_types=args.get("event_types") or ["flow_failed"],
                    channels=args.get("channels"),
                    threshold=int(args.get("threshold", 1)),
                    cooldown_seconds=int(args.get("cooldown_seconds", 300)),
                    flow_id=str(args.get("flow_id") or ""),
                    template=str(args.get("template") or ""),
                    rule_id=str(args.get("rule_id") or ""),
                )
            if act == "list_rules":
                rules = eng.list_rules()
                return {"ok": True, "count": len(rules), "rules": rules}
            if act == "delete_rule":
                return eng.delete_rule(str(args.get("rule_id") or ""))
            if act == "evaluate_event":
                return eng.evaluate_event(
                    event_type=str(args.get("event_type") or "flow_failed"),
                    flow_id=str(args.get("flow_id") or "default_flow"),
                    message=str(args.get("message") or ""),
                    dispatch=bool(args.get("dispatch", False)),
                )
            if act == "history":
                hist = eng.list_history(limit=int(args.get("limit", 50)))
                return {"ok": True, "count": len(hist), "history": hist}
            raise ValueError(f"Unsupported alarm action: {act}")
        if name == "astron_proxy_policy":
            from astronverse.network.proxy_policy_ext import ProxyPolicyExt

            act = str(args.get("action") or "").strip().lower()
            if act == "bypass_match":
                return ProxyPolicyExt.proxy_bypass_match(
                    target_url=str(args.get("target_url") or ""),
                    bypass_rules=str(args.get("bypass_rules") or ""),
                )
            if act == "export_adapters":
                return ProxyPolicyExt.proxy_export_adapters(
                    proxy_url=str(args.get("proxy_url") or ""),
                    bypass_rules=str(args.get("bypass_rules") or ""),
                    target_url=str(args.get("target_url") or ""),
                )
            if act == "pool_manage":
                pp = str(args.get("pool_config_path") or (Path.home() / ".astronverse" / "proxy_pool.json"))
                return ProxyPolicyExt.proxy_pool_select(
                    pool_config_path=pp,
                    action=str(args.get("pool_action") or "next"),
                    proxy_entries=args.get("proxy_entries") or "",
                    strategy=str(args.get("strategy") or "round_robin"),
                    proxy_url=str(args.get("proxy_url") or ""),
                    mark_failed=bool(args.get("mark_failed", False)),
                )
            raise ValueError(f"Unsupported proxy policy action: {act}")
        if name == "astron_flow_migrate":
            from astronverse.runner.flow_migrator import FlowSchemaMigrator

            bdir = str(args.get("backup_dir") or (Path.home() / ".astronverse" / "migration_backups"))
            migrator = FlowSchemaMigrator(backup_dir=bdir)
            act = str(args.get("action") or "").strip().lower()
            if act == "analyze":
                return migrator.analyze_flow(
                    flow_payload=args.get("flow_payload") or {},
                    custom_mappings=args.get("custom_mappings"),
                )
            if act == "migrate":
                return migrator.migrate_flow(
                    flow_payload=args.get("flow_payload") or {},
                    custom_mappings=args.get("custom_mappings"),
                    flow_id=str(args.get("flow_id") or ""),
                )
            if act == "rollback":
                return migrator.rollback_migration(str(args.get("backup_path") or ""))
            raise ValueError(f"Unsupported migrate action: {act}")
        if name == "astron_bloom_dedup":
            from astronverse.dataprocess.bloom_extract_ext import BloomExtractExt

            return BloomExtractExt.bloom_filter_manage(
                store_path=str(args["store_path"]),
                action=str(args.get("action") or "add_and_check"),
                items=args.get("items") or [],
                capacity=int(args.get("capacity", 100000)),
                error_rate=float(args.get("error_rate", 0.001)),
            )
        if name == "astron_agent_guard":
            from astronverse.runner.agent_guard_journal import AgentHardDenyGuard, AgentSessionJournal

            act = str(args.get("action") or "").strip().lower()
            guard = AgentHardDenyGuard()
            if act == "evaluate_command":
                return guard.evaluate_command(
                    command=str(args.get("command") or ""),
                    policy_mode=str(args.get("policy_mode") or "balanced"),
                )
            if act == "evaluate_file":
                return guard.evaluate_file_mutation(
                    target_path=str(args.get("target_path") or ""),
                    operation=str(args.get("operation") or "write"),
                    workspace_root=str(args.get("workspace_root") or ""),
                )
            jdir = str(args.get("journal_dir") or (Path.home() / ".astronverse" / "agent_journals"))
            journal = AgentSessionJournal(jdir)
            sid = str(args.get("session_id") or "default")
            if act == "journal_append":
                return journal.append_event(sid, str(args.get("event_type") or "message_appended"), args.get("payload"))
            if act == "journal_project":
                return journal.project_state(sid)
            if act == "journal_repair":
                return journal.repair_journal(sid)
            raise ValueError(f"Unsupported agent guard action: {act}")
        if name == "astron_integration_hub":
            from astronverse.runner.integration_hub import DynamicMcpFlowRegistry, LocalApiKeyManager

            sdir = Path(str(args.get("store_dir") or (Path.home() / ".astronverse" / "integrations")))
            km = LocalApiKeyManager(sdir / "api_keys.json")
            reg = DynamicMcpFlowRegistry(sdir / "mcp_flows.json")
            act = str(args.get("action") or "").strip().lower()
            if act == "create_api_key":
                return km.create_key(
                    name=str(args.get("name") or "default_key"),
                    scopes=args.get("scopes"),
                    expires_in_days=int(args.get("expires_in_days", 90)),
                )
            if act == "list_api_keys":
                items = km.list_keys()
                return {"ok": True, "count": len(items), "keys": items}
            if act == "revoke_api_key":
                return km.revoke_key(str(args.get("key_id") or ""))
            if act == "verify_api_key":
                return km.verify_key(str(args.get("raw_token") or ""), str(args.get("required_scope") or ""))
            if act == "call_examples":
                return km.generate_call_examples(
                    endpoint=str(args.get("endpoint") or "/local-api/v1/flows/run"),
                    method=str(args.get("method") or "POST"),
                )
            if act == "register_flow_tool":
                return reg.register_flow_tool(
                    flow_id=str(args.get("flow_id") or ""),
                    tool_name=str(args.get("tool_name") or ""),
                    description=str(args.get("description") or ""),
                    input_params=args.get("input_params"),
                )
            if act == "list_flow_tools":
                items = reg.list_tools()
                return {"ok": True, "count": len(items), "tools": items}
            if act == "unregister_flow_tool":
                return reg.unregister_tool(str(args.get("tool_name") or ""))
            raise ValueError(f"Unsupported integration hub action: {act}")
        if name == "astron_devkit_tools":
            from astronverse.dataprocess.bloom_extract_ext import BloomExtractExt
            from astronverse.runner.integration_hub import StudioDevKit

            act = str(args.get("action") or "").strip().lower()
            if act == "test_regex":
                return StudioDevKit.test_regex(
                    pattern=str(args.get("pattern") or ""),
                    text=str(args.get("text") or ""),
                    flags=str(args.get("flags") or ""),
                    replacement=args.get("replacement"),
                )
            if act == "convert_cookies":
                return StudioDevKit.convert_cookies(
                    raw_cookies=args.get("raw_cookies") or "",
                    input_format=str(args.get("input_format") or "auto"),
                    output_format=str(args.get("output_format") or "json"),
                    redact_values=bool(args.get("redact_values", False)),
                )
            if act == "markdown_convert":
                return BloomExtractExt.markdown_convert(
                    content=str(args.get("content") or ""),
                    mode=str(args.get("mode") or "to_html"),
                )
            if act == "extract_entities":
                return BloomExtractExt.extract_smart_entities(
                    text=str(args.get("text") or ""),
                    entity_types=str(args.get("entity_types") or "phone,email,url,amount,id_card"),
                )
            if act == "field_pipeline":
                return BloomExtractExt.field_clean_pipeline(
                    values=args.get("values") or [],
                    rules=args.get("rules") or [],
                )
            raise ValueError(f"Unsupported devkit action: {act}")
        if name == "astron_authoring_session":
            from astronverse.runner.authoring_session import FlowAuthoringSessionManager

            sp = str(args.get("store_path") or (Path.home() / ".astronverse" / "authoring_sessions.json"))
            mgr = FlowAuthoringSessionManager(sp)
            act = str(args.get("action") or "").strip().lower()
            fid = str(args.get("flow_id") or "demo_flow")
            if act == "open":
                return mgr.open_session(fid, args.get("flow_payload"))
            if act == "get":
                return mgr.get_session(fid)
            if act == "commit_batch":
                return mgr.commit_batch(
                    flow_id=fid,
                    base_version=int(args.get("base_version", 1)),
                    edits=args.get("edits") or [],
                    origin=str(args.get("origin") or "agent"),
                    summary=str(args.get("summary") or ""),
                    require_review=bool(args.get("require_review", False)),
                )
            if act == "review_change":
                return mgr.review_change(fid, str(args.get("review_id") or ""), str(args.get("decision") or "accept"))
            if act == "undo":
                return mgr.undo(fid)
            if act == "redo":
                return mgr.redo(fid)
            if act == "extract_subflow":
                return mgr.extract_subflow(
                    flow_payload=args.get("flow_payload") or {},
                    start_index=int(args.get("start_index", 0)),
                    end_index=int(args.get("end_index", 0)),
                    subflow_name=str(args.get("subflow_name") or "extracted_subflow"),
                )
            raise ValueError(f"Unsupported authoring session action: {act}")
        if name == "astron_package_resolve":
            from astronverse.runner.package_resolver import RpaPackageDependencyResolver

            return RpaPackageDependencyResolver.resolve(
                root_dependencies=args.get("root_dependencies") or {},
                registry_packages=args.get("registry_packages") or [],
                client_version=str(args.get("client_version") or "1.1.8"),
            )
        if name == "astron_param_presets":
            from astronverse.runner.studio_productivity import FlowParameterCacheStore, StudioFavoritesPresetsStore

            sdir = Path(str(args.get("store_dir") or (Path.home() / ".astronverse" / "productivity")))
            pcache = FlowParameterCacheStore(sdir / "param_cache.json")
            favs = StudioFavoritesPresetsStore(sdir / "studio_favorites_prompts.json")
            act = str(args.get("action") or "").strip().lower()
            fid = str(args.get("flow_id") or "demo_flow")
            if act == "save_last":
                return pcache.save_last_params(fid, args.get("params") or {}, remember=bool(args.get("remember", True)))
            if act == "get_last":
                return pcache.get_last_params(fid)
            if act == "save_preset":
                return pcache.save_preset(fid, str(args.get("preset_name") or "default"), args.get("params") or {})
            if act == "list_presets":
                items = pcache.list_presets(fid)
                return {"ok": True, "count": len(items), "presets": items}
            if act == "delete_preset":
                return pcache.delete_preset(fid, str(args.get("preset_name") or ""))
            if act == "toggle_favorite":
                return favs.toggle_favorite(
                    atomic_key=str(args.get("atomic_key") or ""),
                    label=str(args.get("label") or ""),
                    group=str(args.get("group") or "常用"),
                )
            if act == "list_favorites":
                items = favs.list_favorites(str(args.get("group") or ""))
                return {"ok": True, "count": len(items), "favorites": items}
            if act == "upsert_prompt":
                return favs.upsert_prompt_preset(
                    title=str(args.get("title") or ""),
                    prompt_template=str(args.get("prompt_template") or ""),
                    category=str(args.get("category") or "general"),
                    tags=args.get("tags"),
                    preset_id=str(args.get("preset_id") or ""),
                )
            if act == "list_prompts":
                items = favs.list_prompt_presets(str(args.get("category") or ""), str(args.get("keyword") or ""))
                return {"ok": True, "count": len(items), "presets": items}
            if act == "render_prompt":
                return favs.render_prompt_preset(str(args.get("preset_id") or ""), args.get("variables"))
            raise ValueError(f"Unsupported param/presets action: {act}")
        if name == "astron_sql_html_tools":
            from astronverse.database.sql_builder_ext import SqlBuilderExt
            from astronverse.dataprocess.html_clean_ext import HtmlCleanExt

            act = str(args.get("action") or "").strip().lower()
            if act == "build_select":
                return SqlBuilderExt.build_select_sql(
                    table_name=str(args.get("table_name") or ""),
                    columns=args.get("columns") or "*",
                    conditions=args.get("conditions") or "",
                    order_by=args.get("order_by") or "",
                    limit=int(args.get("limit", 0)),
                    offset=int(args.get("offset", 0)),
                    dialect=str(args.get("dialect") or "mysql"),
                )
            if act == "build_batch_insert":
                return SqlBuilderExt.build_batch_insert_sql(
                    table_name=str(args.get("table_name") or ""),
                    rows=args.get("rows") or [],
                    conflict_columns=args.get("conflict_columns") or "",
                    mode=str(args.get("mode") or "insert"),
                    dialect=str(args.get("dialect") or "mysql"),
                )
            if act == "clean_html":
                kw = {"html_content": str(args.get("html_content") or ""), "mode": str(args.get("mode") or "sanitize")}
                if args.get("allowed_tags"):
                    kw["allowed_tags"] = str(args["allowed_tags"])
                return HtmlCleanExt.clean_html(**kw)
            if act == "extract_html_tables":
                return HtmlCleanExt.extract_html_tables(html_content=str(args.get("html_content") or ""))
            raise ValueError(f"Unsupported sql/html action: {act}")
        if name == "astron_apa_inspect_har":
            from astronverse.runner.apa_synthesis import ApaSynthesisEngine

            har_input = args.get("har") if "har" in args else args.get("har_path")
            if har_input is None:
                raise ValueError("har or har_path is required")
            return ApaSynthesisEngine().inspect_har(har_input)
        if name == "astron_apa_scaffold_flow":
            from astronverse.runner.apa_synthesis import ApaSynthesisEngine

            eng = ApaSynthesisEngine()
            inspection = args.get("inspection")
            if not isinstance(inspection, dict):
                if "har" not in args:
                    raise ValueError("inspection or har is required")
                inspection = eng.inspect_har(args["har"])
            return eng.scaffold_apa_flow(
                inspection,
                flow_name=str(args.get("flow_name") or "apa_generated_flow"),
                selected_endpoint_ids=args.get("selected_endpoint_ids"),
            )
        if name == "astron_doctor_diagnose":
            from astronverse.runner.doctor_service import AstronDoctorService

            ws_root = getattr(self, "_workspace_root", None) or getattr(self, "workspace_dir", None)
            doc = AstronDoctorService(workspace_dir=ws_root)
            return doc.run_diagnosis(
                scenario=str(args.get("scenario") or "current"),
                since_minutes=int(args.get("since_minutes", 30) or 30),
            )
        if name == "astron_ooxml_validate":
            from astronverse.dataprocess.ooxml_validator_ext import OoxmlValidatorExt

            fp = str(args.get("file_path") or "")
            if args.get("repair") and args.get("output_path"):
                return OoxmlValidatorExt.repair_ooxml_archive(input_path=fp, output_path=str(args["output_path"]))
            return OoxmlValidatorExt.validate_ooxml_file(file_path=fp)
        if name == "astron_virtual_desktop_strategy":
            from astronverse.runner.cowork_runtime import VirtualDesktopStrategySelector

            return VirtualDesktopStrategySelector.detect_strategy(
                prefer_mode=str(args.get("prefer_mode") or "auto")
            )
        if name == "astron_plugin_digest_verify":
            from astronverse.runner.cowork_runtime import DigestPluginRegistry

            ws_root = getattr(self, "_workspace_root", None) or getattr(self, "workspace_dir", None) or (Path.home() / ".astron-rpa")
            reg_dir = Path(args["registry_dir"]) if args.get("registry_dir") else (Path(ws_root) / "digest_plugins")
            return DigestPluginRegistry(reg_dir).verify_all_installed()
        if name == "astron_excel_audit_formulas":
            from astronverse.excel.excel_audit_ext import ExcelAuditExt

            act = str(args.get("action") or "audit").lower()
            if act == "diff":
                return ExcelAuditExt.diff_workbooks(
                    before_path=str(args.get("before_path") or ""),
                    after_path=str(args.get("after_path") or ""),
                )
            if act == "profile":
                return ExcelAuditExt.workbook_profile(file_path=str(args.get("file_path") or ""))
            return ExcelAuditExt.audit_workbook_formulas(file_path=str(args.get("file_path") or ""))
        if name == "astron_email_safe_draft":
            from astronverse.email.email_safety_ext import EmailSafetyExt

            act = str(args.get("action") or "prepare").lower()
            if act == "verify":
                return {
                    "verified": EmailSafetyExt.verify_email_send_token(
                        draft_core=args.get("draft_core") or {},
                        confirm_token=str(args.get("confirm_token") or ""),
                    )
                }
            if act == "search_eml":
                return EmailSafetyExt.search_local_eml_archive(
                    folder_path=str(args.get("folder_path") or ""),
                    query=str(args.get("query") or ""),
                )
            return EmailSafetyExt.prepare_safe_email_draft(
                to_list=args.get("to_list") or [],
                subject=str(args.get("subject") or ""),
                body=str(args.get("body") or ""),
                internal_domains=str(args.get("internal_domains") or ""),
            )
        if name == "astron_humanize_zh":
            from astronverse.ai.humanizer_zh_ext import HumanizerZhExt

            if str(args.get("mode") or "humanize").lower() == "score":
                return HumanizerZhExt.score_ai_style_zh(text=str(args.get("text") or ""))
            return HumanizerZhExt.humanize_text_zh(text=str(args.get("text") or ""))
        if name == "astron_data_analytics":
            from astronverse.datatable.data_analysis_ext import DataAnalysisExt

            kind = str(args.get("kind") or "profile").lower()
            if kind == "funnel":
                return DataAnalysisExt.analyze_funnel(events=args.get("events") or [], steps=args.get("steps") or [])
            if kind == "cohort":
                return DataAnalysisExt.analyze_cohort_retention(events=args.get("events") or [])
            if kind == "attribution":
                return DataAnalysisExt.analyze_dimension_attribution(
                    before_rows=args.get("before_rows") or [],
                    after_rows=args.get("after_rows") or [],
                    dimension_key=str(args.get("dimension_key") or ""),
                    metric_key=str(args.get("metric_key") or ""),
                )
            return DataAnalysisExt.profile_dataset(rows=args.get("rows") or [])
        if name == "astron_applet_manage":
            from astronverse.runner.applet_runtime import AppletRuntimeService

            ws_root = getattr(self, "_workspace_root", None) or getattr(self, "workspace_dir", None) or (Path.home() / ".astron-rpa")
            svc = AppletRuntimeService(Path(ws_root) / "applets")
            act = str(args.get("action") or "list").lower()
            if act == "register":
                return svc.register_applet(args.get("manifest") or {})
            if act == "kv_set":
                return svc.kv_set(str(args.get("applet_id") or ""), str(args.get("binding") or "items"), str(args.get("key") or ""), args.get("value"))
            if act == "kv_get":
                return svc.kv_get(str(args.get("applet_id") or ""), str(args.get("binding") or "items"), str(args.get("key") or ""))
            if act == "db_insert":
                return svc.db_insert(str(args.get("applet_id") or ""), str(args.get("binding") or "records"), args.get("doc") or {})
            if act == "db_query":
                return svc.db_query(str(args.get("applet_id") or ""), str(args.get("binding") or "records"))
            if act == "delete":
                return svc.delete_applet(str(args.get("applet_id") or ""))
            items = svc.list_applets()
            return {"count": len(items), "applets": items}
        if name == "astron_browser_takeover":
            from astronverse.browser.browser_takeover_ext import BrowserTakeoverExt, list_takeover_sessions

            act = str(args.get("action") or "list").lower()
            if act == "request":
                return BrowserTakeoverExt.request_human_takeover(
                    session_id=str(args.get("session_id") or ""),
                    reason=str(args.get("reason") or "等待人工操作"),
                    wait_for_resume=False,
                )
            if act == "resume":
                return BrowserTakeoverExt.resume_agent_control(
                    session_id=str(args.get("session_id") or ""),
                    note=str(args.get("note") or ""),
                )
            if act == "wait_download":
                return BrowserTakeoverExt.wait_for_download_complete(
                    download_dir=str(args.get("download_dir") or ""),
                    filename_pattern=str(args.get("filename_pattern") or "*"),
                    timeout_seconds=float(args.get("timeout_seconds", 15.0) or 15.0),
                )
            sessions = list_takeover_sessions()
            return {"count": len(sessions), "sessions": sessions}
        if name == "astron_ppt_template":
            from astronverse.ppt.ppt_template_ext import PptTemplateExt

            act = str(args.get("action") or "extract").lower()
            if act == "render":
                return PptTemplateExt.render_pptx_template(
                    template_path=str(args.get("template_path") or ""),
                    output_path=str(args.get("output_path") or ""),
                    variables=args.get("variables") or {},
                )
            if act == "get_notes":
                notes = PptTemplateExt.get_slide_notes(file_path=str(args.get("file_path") or ""))
                return {"count": len(notes), "notes": notes}
            if act == "set_notes":
                return PptTemplateExt.set_slide_notes(
                    file_path=str(args.get("file_path") or ""),
                    slide_index=int(args.get("slide_index", 1) or 1),
                    notes_text=str(args.get("notes_text") or ""),
                    output_path=str(args.get("output_path") or ""),
                )
            return PptTemplateExt.extract_pptx_structure(file_path=str(args.get("file_path") or ""))
        if name == "astron_report_export":
            from astronverse.report.report_export_ext import ReportExportExt

            fmt = str(args.get("format") or "html").lower()
            if fmt == "docx":
                return ReportExportExt.export_docx_report(
                    title=str(args.get("title") or ""),
                    output_path=str(args.get("output_path") or ""),
                    subtitle=str(args.get("subtitle") or ""),
                    kpis=args.get("kpis"),
                    sections=args.get("sections"),
                    tables=args.get("tables"),
                )
            return ReportExportExt.export_html_report(
                title=str(args.get("title") or ""),
                output_path=str(args.get("output_path") or ""),
                subtitle=str(args.get("subtitle") or ""),
                kpis=args.get("kpis"),
                sections=args.get("sections"),
                tables=args.get("tables"),
            )
        if name == "astron_keyring_diagnose":
            from astronverse.actionlib.credential_store import diagnose_keyring

            sd = str(args.get("store_dir") or "").strip()
            return diagnose_keyring(store_dir=sd or None)
        if name == "astron_desktop_readiness":
            import base64

            from astronverse.runner.cowork_runtime import DesktopReadinessProbe

            img_b64 = str(args.get("image_base64") or "").strip()
            return DesktopReadinessProbe.probe_once(
                image_bytes=base64.b64decode(img_b64) if img_b64 else None,
                min_non_black_pct=float(args.get("min_non_black_pct", 1.5) or 1.5),
            )
        if name == "astron_native_ocr":
            from astronverse.vision.native_ocr_ext import NativeSystemOcrExt

            if str(args.get("action") or "recognize").lower() == "languages":
                return NativeSystemOcrExt.list_native_ocr_languages()
            return NativeSystemOcrExt.recognize_image_native(
                image_path=str(args.get("image_path") or ""),
                language=str(args.get("language") or "zh-Hans"),
                max_dimension=int(args.get("max_dimension", 2560) or 2560),
            )
        if name == "astron_excel_session":
            from astronverse.excel.excel_session_ext import (
                ExcelSessionExt,
                cancel_workbook_request,
                list_workbook_sessions,
            )

            act = str(args.get("action") or "list").lower()
            if act == "open":
                return ExcelSessionExt.open_workbook_session(file_path=str(args.get("file_path") or ""))
            if act == "read_range":
                return ExcelSessionExt.read_range_window(
                    session_id=str(args.get("session_id") or ""),
                    sheet_name=str(args.get("sheet_name") or ""),
                    start_row=int(args.get("start_row", 1) or 1),
                    end_row=int(args.get("end_row", 100) or 100),
                )
            if act == "formulas":
                return ExcelSessionExt.read_formula_cells(
                    session_id=str(args.get("session_id") or ""),
                    sheet_name=str(args.get("sheet_name") or ""),
                )
            if act == "outline":
                return ExcelSessionExt.read_row_outline(
                    file_path=str(args.get("file_path") or ""),
                    sheet_name=str(args.get("sheet_name") or ""),
                )
            if act == "search":
                return ExcelSessionExt.search_workbook_cells(
                    session_id=str(args.get("session_id") or ""),
                    query=str(args.get("query") or ""),
                    sheet_name=str(args.get("sheet_name") or ""),
                    request_id=str(args.get("request_id") or ""),
                )
            if act == "media":
                return ExcelSessionExt.extract_workbook_media(
                    file_path=str(args.get("file_path") or ""),
                    output_dir=str(args.get("output_dir") or ""),
                )
            if act == "cancel":
                return cancel_workbook_request(str(args.get("request_id") or ""))
            if act == "close":
                return ExcelSessionExt.close_workbook_session(session_id=str(args.get("session_id") or ""))
            items = list_workbook_sessions()
            return {"count": len(items), "sessions": items}
        if name == "astron_agent_memory_review":
            from astronverse.runner.agent_intelligence import AgentMemoryStore, AutoReviewEngine, WorkRecordReporter

            act = str(args.get("action") or "profile").lower()
            base_dir = Path(self.experience_db).parent if getattr(self, "experience_db", None) else (Path.home() / ".astron-rpa")
            if act == "review":
                return AutoReviewEngine.review_delivery(
                    task_goal=str(args.get("task_goal") or "自动化任务交付"),
                    expected_artifacts=args.get("expected_artifacts"),
                    actual_artifacts=args.get("actual_artifacts"),
                    execution_log=str(args.get("execution_log") or ""),
                )
            if act == "work_record":
                return WorkRecordReporter(base_dir / "work_records.sqlite3").record_task(
                    task_name=str(args.get("task_name") or "mcp_task"),
                    artifacts=args.get("actual_artifacts"),
                )
            if act == "work_summary":
                return WorkRecordReporter(base_dir / "work_records.sqlite3").generate_summary(days=int(args.get("days", 7) or 7))
            mem = AgentMemoryStore(base_dir / "agent_memory.sqlite3")
            if act == "remember":
                return mem.remember(key=str(args.get("key") or ""), value=str(args.get("value") or ""))
            if act == "extract":
                return mem.extract_from_transcript(str(args.get("text") or ""))
            if act == "recall":
                return mem.recall(query=str(args.get("query") or ""))
            return mem.profile_summary()
        if name == "astron_work_scope_check":
            from astronverse.runner.work_scope import HttpScope, WorkScope

            if str(args.get("kind") or "path").lower() == "http":
                hs = HttpScope(
                    allowed_domains=args.get("allowed_domains"),
                    allow_private_ips=bool(args.get("allow_private_ips", False)),
                )
                return hs.check_url(str(args.get("url") or ""))
            ws = WorkScope(args.get("allowed_roots") or [str(Path.home())])
            return ws.check_path(str(args.get("target_path") or ""))
        if name == "astron_knowledge_search":
            from astronverse.runner.knowledge_base import LocalKnowledgeBase

            base_dir = Path(self.experience_db).parent if getattr(self, "experience_db", None) else (Path.home() / ".astron-rpa")
            kb = LocalKnowledgeBase(base_dir / "knowledge_base.sqlite3")
            act = str(args.get("action") or "search").lower()
            if act == "index_file":
                return kb.index_file(str(args.get("file_path") or ""), tags=args.get("tags"))
            if act == "index_text":
                return kb.index_text(title=str(args.get("title") or "Untitled"), text=str(args.get("text") or ""), tags=args.get("tags"))
            if act == "delete":
                return kb.delete_document(str(args.get("doc_id") or ""))
            if act == "list":
                return kb.list_documents()
            return kb.search(str(args.get("query") or ""), top_k=int(args.get("top_k", 5) or 5), tag=str(args.get("tag") or ""))
        if name == "astron_turn_ledger":
            from astronverse.runner.turn_ledger import CanonicalTurnLedger

            base_dir = Path(self.experience_db).parent if getattr(self, "experience_db", None) else (Path.home() / ".astron-rpa")
            ledger = CanonicalTurnLedger(base_dir / "turn_ledger.sqlite3")
            act = str(args.get("action") or "list").lower()
            if act == "start":
                return ledger.start_turn(session_id=str(args.get("session_id") or "default"), prompt=str(args.get("prompt") or ""))
            if act == "event":
                return ledger.append_event(
                    str(args.get("turn_id") or ""),
                    event_type=str(args.get("event_type") or "reasoning"),
                    title=str(args.get("title") or ""),
                )
            if act == "cancel":
                return ledger.cancel_turn(str(args.get("turn_id") or ""), reason=str(args.get("reason") or "user_cancelled"))
            if act == "finish":
                return ledger.finish_turn(str(args.get("turn_id") or ""), status=str(args.get("status") or "completed"))
            if act == "get":
                return ledger.get_turn(str(args.get("turn_id") or ""))
            return ledger.list_turns(session_id=str(args.get("session_id") or ""))
        if name == "astron_screen_condition":
            from astronverse.vision.screen_condition_ext import ScreenConditionExt

            if str(args.get("action") or "check").lower() == "color":
                return ScreenConditionExt.assert_region_color(
                    image_path=str(args.get("image_path") or ""),
                    target_rgb=args.get("target_rgb") or [255, 255, 255],
                    tolerance=int(args.get("tolerance", 20) or 20),
                )
            return ScreenConditionExt.check_screen_condition(
                image_path=str(args.get("image_path") or ""),
                condition_type=str(args.get("condition_type") or "non_black"),
                expected_text=str(args.get("expected_text") or ""),
                template_path=str(args.get("template_path") or ""),
                threshold=float(args.get("threshold", 0.85) or 0.85),
            )
        if name == "astron_screen_keepalive":
            from astronverse.system.screen_keepalive_ext import ScreenKeepAliveExt

            act = str(args.get("action") or "lock_state").lower()
            if act == "enable":
                return ScreenKeepAliveExt.enable_screen_keep_alive(keep_display=bool(args.get("keep_display", True)))
            if act == "disable":
                return ScreenKeepAliveExt.disable_screen_keep_alive()
            return ScreenKeepAliveExt.detect_screen_lock_state()
        if name == "astron_pdf_redact":
            from astronverse.pdf.pdf_redaction_ext import PdfRedactionExt

            if str(args.get("action") or "audit").lower() == "redact":
                return PdfRedactionExt.redact_pdf_patterns(
                    pdf_path=str(args.get("pdf_path") or ""),
                    output_path=str(args.get("output_path") or ""),
                    keywords=args.get("keywords") or "",
                    preset_rules=args.get("preset_rules") or "cn_id,cn_phone,email,bank_card",
                    fill_color=str(args.get("fill_color") or "black"),
                )
            return PdfRedactionExt.audit_pdf_sensitive_text(
                pdf_path=str(args.get("pdf_path") or ""),
                preset_rules=args.get("preset_rules") or "cn_id,cn_phone,email,bank_card",
                keywords=args.get("keywords") or "",
            )
        if name == "astron_trading_calendar":
            from astronverse.dataprocess.trading_calendar_ext import TradingCalendarExt

            act = str(args.get("action") or "is_trading_day").lower()
            if act == "offset":
                return TradingCalendarExt.get_offset_trading_day(
                    date_value=str(args.get("date_value") or ""),
                    offset_days=int(args.get("offset_days", 1)),
                    market=str(args.get("market") or "CN_A"),
                )
            if act == "count":
                return TradingCalendarExt.count_trading_days(
                    start_date=str(args.get("start_date") or ""),
                    end_date=str(args.get("end_date") or ""),
                    market=str(args.get("market") or "CN_A"),
                )
            if act == "special":
                return TradingCalendarExt.get_n_special_days_later(
                    date_value=str(args.get("date_value") or ""),
                    special_days=args.get("special_days") or [],
                    n=int(args.get("n", 1)),
                )
            return TradingCalendarExt.is_trading_day(
                date_value=str(args.get("date_value") or ""),
                market=str(args.get("market") or "CN_A"),
            )
        if name == "astron_sm2_crypto":
            from astronverse.encrypt.gm_crypto_ext import GmCryptoExt

            act = str(args.get("action") or "keygen").lower()
            if act == "sign":
                return GmCryptoExt.sm2_sign(
                    message=str(args.get("message") or ""),
                    private_key_hex=str(args.get("private_key_hex") or ""),
                )
            if act == "verify":
                return GmCryptoExt.sm2_verify(
                    message=str(args.get("message") or ""),
                    signature_hex=str(args.get("signature_hex") or ""),
                    public_key_hex=str(args.get("public_key_hex") or ""),
                )
            return GmCryptoExt.sm2_generate_keypair()
        if name == "astron_input_method":
            from astronverse.input.input_method_ext import InputMethodExt

            act = str(args.get("action") or "current").lower()
            if act == "list":
                return InputMethodExt.list_input_methods()
            if act == "switch_english":
                return InputMethodExt.switch_to_english_ime(layout_id=str(args.get("layout_id") or "00000409"))
            return InputMethodExt.get_current_input_method()
        if name == "astron_translate_error":
            from astronverse.runner.error_translator import ErrorTranslator

            return ErrorTranslator.translate(
                str(args.get("error_text") or ""),
                lang=str(args.get("lang") or "zh_CN"),
            )
        if name == "astron_enterprise_web":
            from astronverse.browser.enterprise_web_ext import EnterpriseWebExt

            act = str(args.get("action") or "tab_lock").lower()
            if act == "semantic_table":
                return EnterpriseWebExt.locate_semantic_table_cell(
                    html=str(args.get("html") or ""),
                    row_name=str(args.get("row_name") or ""),
                    col_name=str(args.get("col_name") or ""),
                )
            if act == "shadow_js":
                return EnterpriseWebExt.build_shadow_piercing_js(selector_chain=str(args.get("selector_chain") or ""))
            if act == "enterprise_selector":
                return EnterpriseWebExt.build_enterprise_selector(
                    framework=str(args.get("framework") or "sap_fiori"),
                    element_attrs=args.get("element_attrs") or {},
                )
            return EnterpriseWebExt.manage_tab_entrancy_lock(
                tab_id=str(args.get("tab_id") or ""),
                action=str(args.get("lock_action") or "status"),
            )
        for item in self._list_dynamic_flow_tools():
            if str(item.get("tool_name") or "") == name:
                if self._execution_manager is None:
                    raise RuntimeError(f"Dynamic flow tool '{name}' requires an attached LocalExecutionManager.")
                rec = self._execution_manager.start(
                    flow_id=str(item["flow_id"]),
                    init_params=args,
                    wait=True,
                    trigger_type="mcp",
                    trigger_name=name,
                )
                return {"ok": rec.state.value == "succeeded", "tool_name": name, "execution": rec.to_dict()}
        raise ValueError(f"Unknown tool: {name}")

    def handle_jsonrpc(self, message: dict[str, Any]) -> dict[str, Any] | None:
        req_id = message.get("id")
        method = message.get("method", "")
        params = message.get("params") or {}

        # Notifications have no id and require no reply
        if method.startswith("notifications/"):
            return None

        try:
            if method == "initialize":
                result: Any = {
                    "protocolVersion": PROTOCOL_VERSION,
                    "capabilities": {"tools": {}, "resources": {}},
                    "serverInfo": SERVER_INFO,
                }
            elif method == "ping":
                result = {}
            elif method == "tools/list":
                result = {"tools": self.list_tools()}
            elif method == "tools/call":
                result = self.call_tool(str(params.get("name", "")), params.get("arguments"))
            elif method == "resources/list":
                result = {"resources": self.list_resources()}
            elif method == "resources/read":
                result = self.read_resource(str(params.get("uri", "")))
            else:
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32601, "message": f"Method not found: {method}"},
                }
            return {"jsonrpc": "2.0", "id": req_id, "result": result}
        except KeyError as exc:
            return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32602, "message": str(exc)}}
        except Exception as exc:
            logger.exception("Local MCP RPC error for method %s", method)
            return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32603, "message": str(exc)}}

    def run_stdio(self) -> None:
        """Serve MCP JSON-RPC messages over newline-delimited stdin/stdout."""
        for raw_line in sys.stdin:
            line = raw_line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except json.JSONDecodeError as exc:
                resp = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": str(exc)}}
                sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
                sys.stdout.flush()
                continue
            reply = self.handle_jsonrpc(msg)
            if reply is not None:
                sys.stdout.write(json.dumps(reply, ensure_ascii=False) + "\n")
                sys.stdout.flush()


def create_mcp_router(server: LocalMCPServer | None = None) -> APIRouter:
    """Create a FastAPI APIRouter exposing Streamable HTTP MCP at ``POST /``."""
    mcp_server = server if server is not None else LocalMCPServer()
    router = APIRouter()

    @router.post("")
    @router.post("/")
    async def mcp_http_endpoint(request: Request) -> JSONResponse:
        body = await request.json()
        if isinstance(body, list):
            replies = [r for r in (mcp_server.handle_jsonrpc(item) for item in body) if r is not None]
            return JSONResponse(content=replies)
        reply = mcp_server.handle_jsonrpc(body)
        if reply is None:
            return JSONResponse(status_code=202, content={"accepted": True})
        return JSONResponse(content=reply)

    @router.get("/health")
    async def mcp_health() -> dict[str, Any]:
        return {
            "status": "ok",
            "server": SERVER_INFO,
            "atomic_count": mcp_server.catalog.total_count,
        }

    return router


def create_mcp_app(server: LocalMCPServer | None = None) -> FastAPI:
    app = FastAPI(title="AstronRPA Local MCP Server", version=SERVER_INFO["version"])
    app.include_router(create_mcp_router(server), prefix="/mcp", tags=["local-mcp"])
    return app
