import http from './http'

export interface LocalFlowSummary {
  id: string
  name: string
  description?: string
  kind: string
  step_count?: number
  updated_at?: number
}

export interface LocalExecutionSnapshot {
  execution_id: string
  flow_id: string
  state: 'pending' | 'running' | 'paused' | 'succeeded' | 'failed' | 'stopped'
  terminal: boolean
  current_step?: string
  current_atomic?: string
  steps_completed?: number
  result?: Record<string, any> | null
  error?: string | null
}

export interface DepsScanReport {
  scanned_files: number
  third_party_packages: string[]
  installed_modules: string[]
  missing_modules: string[]
  missing_packages: string[]
  parse_errors: string[]
}

export async function getLocalMcpHealth() {
  return http.get<{ status: string, atomic_count: number, server: { name: string, version: string } }>(
    '/scheduler/mcp/health',
  )
}

export async function listLocalFlows() {
  return http.post<{ ok: boolean, count: number, flows: LocalFlowSummary[] }>('/scheduler/local-api/v1/flows/list', {})
}

export async function runLocalFlow(params: {
  flow_id: string
  init_params?: Record<string, any>
  wait?: boolean
  timeout_seconds?: number
}) {
  return http.post<{ ok: boolean, execution: LocalExecutionSnapshot }>('/scheduler/local-api/v1/flows/run', params)
}

export async function controlLocalExecution(execution_id: string, action: 'pause' | 'resume' | 'stop') {
  return http.post<{ ok: boolean, execution: LocalExecutionSnapshot }>('/scheduler/local-api/v1/executions/control', {
    execution_id,
    action,
  })
}

export async function listRunningLocalExecutions() {
  return http.post<{ ok: boolean, count: number, executions: LocalExecutionSnapshot[] }>(
    '/scheduler/local-api/v1/executions/running',
    {},
  )
}

export async function scanDependenciesViaMcp(params: { source_code?: string, target_path?: string }) {
  const res = await http.post<any>('/scheduler/mcp/', {
    jsonrpc: '2.0',
    id: Date.now(),
    method: 'tools/call',
    params: {
      name: 'astron_deps_scan',
      arguments: params,
    },
  })
  return (res?.data?.result?.structuredContent ?? (res as any)?.result?.structuredContent ?? null) as DepsScanReport | null
}

export interface LocalScheduleItem {
  schedule_id: string
  flow_id: string
  name: string
  interval_seconds: number
  init_params: Record<string, any>
  enabled: boolean
  last_run_at?: number | null
  next_run_at: number
}

export async function listLocalSchedules() {
  return http.post<{ ok: boolean, count: number, schedules: LocalScheduleItem[] }>(
    '/scheduler/local-api/v1/schedules/list',
    {},
  )
}

export async function createLocalSchedule(params: {
  flow_id: string
  name: string
  interval_seconds: number
  init_params?: Record<string, any>
  enabled?: boolean
}) {
  return http.post<{ ok: boolean, schedule: LocalScheduleItem }>(
    '/scheduler/local-api/v1/schedules/create',
    params,
  )
}

export async function deleteLocalSchedule(schedule_id: string) {
  return http.post<{ ok: boolean, schedule_id: string }>(
    '/scheduler/local-api/v1/schedules/delete',
    { schedule_id },
  )
}

export async function packageLocalFlowExe(params: {
  flow_id: string
  app_name?: string
  port?: number
  compile_exe?: boolean
  run_as_admin?: boolean
  auto_run?: boolean
  delay_seconds?: number
  finish_exit?: boolean
  update_url?: string
  include_browser?: boolean | null
}) {
  return http.post<{ ok: boolean, package: Record<string, any> }>(
    '/scheduler/local-api/v1/flows/package',
    params,
  )
}

export async function preflightLocalFlowPackage(flow_id: string) {
  return http.post<{ ok: boolean, preflight: Record<string, any> }>(
    '/scheduler/local-api/v1/flows/package/preflight',
    { flow_id },
  )
}

export interface LocalHotkeyItem {
  hotkey: string
  flow_id: string
  description: string
  enabled: boolean
}

export async function listLocalHotkeys() {
  return http.post<{ ok: boolean, count: number, hotkeys: LocalHotkeyItem[] }>(
    '/scheduler/local-api/v1/hotkeys/list',
    {},
  )
}

export async function bindLocalHotkey(params: { hotkey: string, flow_id: string, description?: string }) {
  return http.post<{ ok: boolean, hotkey: LocalHotkeyItem }>(
    '/scheduler/local-api/v1/hotkeys/bind',
    params,
  )
}

export async function deleteLocalHotkey(hotkey: string) {
  return http.post<{ ok: boolean, hotkey: string }>(
    '/scheduler/local-api/v1/hotkeys/delete',
    { hotkey },
  )
}

export async function getLocalAutostart() {
  return http.get<{ ok: boolean, autostart: { enabled: boolean, delay_seconds: number } }>(
    '/scheduler/local-api/v1/settings/autostart',
  )
}

export async function setLocalAutostart(enabled: boolean, delay_seconds = 0) {
  return http.post<{ ok: boolean, autostart: { enabled: boolean, delay_seconds: number } }>(
    '/scheduler/local-api/v1/settings/autostart',
    { enabled, delay_seconds },
  )
}

export async function queryCompactCatalogViaMcp(query = '', max_chars = 8000) {
  const res = await http.post<any>('/scheduler/mcp/', {
    jsonrpc: '2.0',
    id: Date.now(),
    method: 'tools/call',
    params: {
      name: 'astron_catalog_compact',
      arguments: { query, max_chars },
    },
  })
  const content = res?.data?.result?.content ?? (res as any)?.result?.content ?? []
  return content[0]?.text ?? ''
}
