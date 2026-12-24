"""Built-in lightweight zero-Docker local Web management console HTML for standalone mode."""

from __future__ import annotations

CONSOLE_HTML = """<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>AstronRPA 单机本地控制台</title>
  <style>
    body { font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; margin: 24px; color: #1f2937; }
    h1 { font-size: 20px; margin-bottom: 4px; }
    .sub { color: #6b7280; font-size: 13px; margin-bottom: 20px; }
    .card { border: 1px solid #e5e7eb; border-radius: 8px; padding: 16px; margin-bottom: 16px; }
    button { padding: 6px 12px; border-radius: 6px; border: 1px solid #d1d5db; background: #fff; cursor: pointer; }
    button.primary { background: #2563eb; color: #fff; border-color: #2563eb; }
    pre { background: #f9fafb; padding: 10px; border-radius: 6px; overflow: auto; font-size: 12px; }
  </style>
</head>
<body>
  <h1>AstronRPA 离线单机控制台</h1>
  <div class="sub">零 Docker 本地流程管理 · 标准 HTTP OpenAPI (/local-api/v1) · 本地 MCP (/mcp/)</div>
  <div class="card">
    <button class="primary" onclick="refreshAll()">刷新状态</button>
    <a href="/docs" style="margin-left:12px;">打开 Swagger OpenAPI 文档</a>
  </div>
  <div class="card">
    <strong>服务健康 &amp; 原子目录统计</strong>
    <pre id="health">loading...</pre>
  </div>
  <div class="card">
    <strong>本地流程列表</strong>
    <pre id="flows">loading...</pre>
  </div>
  <div class="card">
    <strong>运行中任务</strong>
    <pre id="running">loading...</pre>
  </div>
  <script>
    async function postJson(url, payload) {
      const res = await fetch(url, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload || {}),
      });
      return res.json();
    }
    async function refreshAll() {
      const h = await fetch('/health').then(r => r.json());
      document.getElementById('health').textContent = JSON.stringify(h, null, 2);
      const f = await postJson('/local-api/v1/flows/list', {});
      document.getElementById('flows').textContent = JSON.stringify(f, null, 2);
      const run = await postJson('/local-api/v1/executions/running', {});
      document.getElementById('running').textContent = JSON.stringify(run, null, 2);
    }
    refreshAll();
  </script>
</body>
</html>
"""
