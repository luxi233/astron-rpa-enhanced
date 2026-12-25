import type { AxiosRequestConfig } from 'axios'
import axios, { AxiosHeaders } from 'axios'

import { getBaseURL } from './http/env'

export const OFFLINE_MODE_STORAGE_KEY = 'astron_offline_standalone_mode'

export const OFFLINE_LOCAL_USER = {
  id: 'offline-local-user',
  name: '本地单机用户',
  loginName: 'local',
  phone: '',
  email: '',
  tenantId: 'offline-local-tenant',
  tenantName: '单机离线工作空间',
  offlineMode: true,
}

const DEFAULT_OFFLINE_STANDALONE = import.meta.env.VITE_OFFLINE_STANDALONE === 'true'

export function isOfflineStandaloneMode(): boolean {
  if (typeof window === 'undefined') {
    return DEFAULT_OFFLINE_STANDALONE
  }
  if ((window as any).__ASTRON_OFFLINE_MODE__ === true) {
    return true
  }
  if ((window as any).__ASTRON_OFFLINE_MODE__ === false) {
    return false
  }
  try {
    const saved = localStorage.getItem(OFFLINE_MODE_STORAGE_KEY)
    if (saved === '1') {
      return true
    }
    if (saved === '0') {
      return false
    }
    return DEFAULT_OFFLINE_STANDALONE
  }
  catch {
    return DEFAULT_OFFLINE_STANDALONE
  }
}

export function setOfflineStandaloneMode(enabled: boolean): void {
  if (typeof window === 'undefined') {
    return
  }
  ;(window as any).__ASTRON_OFFLINE_MODE__ = enabled
  try {
    localStorage.setItem(OFFLINE_MODE_STORAGE_KEY, enabled ? '1' : '0')
  }
  catch {
    // ignore storage quota errors
  }
}

function buildJsonResponse(config: AxiosRequestConfig, data: any) {
  return {
    data,
    status: 200,
    statusText: 'OK',
    headers: new AxiosHeaders({ 'content-type': 'application/json' }),
    config: config as any,
  }
}

function parseBody(data: any): Record<string, any> {
  if (!data || data instanceof FormData) {
    return {}
  }
  if (typeof data === 'string') {
    try {
      return JSON.parse(data)
    }
    catch {
      return {}
    }
  }
  return data
}

function parseUrlQuery(url: string): Record<string, string> {
  const idx = url.indexOf('?')
  if (idx === -1) {
    return {}
  }
  const out: Record<string, string> = {}
  const sp = new URLSearchParams(url.slice(idx + 1))
  sp.forEach((v, k) => {
    out[k] = v
  })
  return out
}

/**
 * Transparently redirect cloud designer/runtime API calls to local SQLite
 * `/scheduler/local-api/v1/offline/*` when zero-Docker standalone mode is enabled.
 * Provides full functional parity with online `robot-service` + `resource-service`
 * (excluding cloud data sync, cloud scheduling, and team market).
 */
export function buildOfflineAxiosAdapter(config: AxiosRequestConfig) {
  if (!isOfflineStandaloneMode()) {
    return null
  }
  const url = String(config.url || '')
  if (!url || url.startsWith('/scheduler/') || url.startsWith('/core/')) {
    return null
  }

  const base = `${getBaseURL()}/scheduler/local-api/v1/offline`
  const body = parseBody(config.data)
  const queryParams = parseUrlQuery(url)
  const params: Record<string, any> = { ...queryParams, ...(config.params || {}), ...body }

  // ------------------------------------------------------------------
  // 1. Auth, Entitlement & Tenant
  // ------------------------------------------------------------------
  if (url.includes('/rpa-auth/user/entitlement')) {
    return async () => buildJsonResponse(config, {
      code: '0000',
      data: {
        moduleDesigner: true,
        moduleExecutor: true,
        moduleConsole: false,
        moduleMarket: false,
      },
    })
  }
  if (url.includes('/rpa-auth/tenant')) {
    return async () => buildJsonResponse(config, {
      code: '0000',
      data: [{
        id: OFFLINE_LOCAL_USER.tenantId,
        name: OFFLINE_LOCAL_USER.tenantName,
        tenantType: 'personal',
      }],
    })
  }
  if (url.includes('/rpa-auth/')) {
    return async () => buildJsonResponse(config, { code: '0000', data: { ...OFFLINE_LOCAL_USER } })
  }

  // ------------------------------------------------------------------
  // 2. Local File / Image / Video Upload (replaces resource-service)
  // ------------------------------------------------------------------
  if (url.includes('/resource/file/upload')) {
    return async () => {
      const formData = config.data instanceof FormData ? config.data : new FormData()
      const res = await axios.post(`${base}/files/upload`, formData, {
        headers: { 'Content-Type': 'multipart/form-data' },
      })
      return buildJsonResponse(config, res.data)
    }
  }

  // ------------------------------------------------------------------
  // 3. Projects CRUD (design-list, execute-list, detail, copy, rename, delete)
  // ------------------------------------------------------------------
  if (url.includes('/robot-design/design-list') || url.includes('/robot-execute/execute-list')) {
    return async () => {
      const res = await axios.post(`${base}/projects/list`, params)
      return buildJsonResponse(config, res.data)
    }
  }
  if (url.includes('/robot-design/my-robot-detail') || url.includes('/robot-execute/robot-detail')) {
    return async () => {
      const res = await axios.get(`${base}/projects/${encodeURIComponent(params.robotId || '')}/detail`)
      return buildJsonResponse(config, res.data)
    }
  }
  if (url.includes('/robot-design/create-name')) {
    return async () => buildJsonResponse(config, { code: '0000', data: `离线应用_${Date.now().toString().slice(-4)}` })
  }
  if (url.includes('/robot-design/create')) {
    return async () => {
      const res = await axios.post(`${base}/projects/create`, params)
      return buildJsonResponse(config, res.data)
    }
  }
  if (url.includes('/robot-design/copy-design-robot')) {
    return async () => {
      const res = await axios.post(`${base}/projects/copy`, {
        robotId: params.robotId,
        name: params.name || params.newName,
      })
      return buildJsonResponse(config, res.data)
    }
  }
  if (url.includes('/robot-design/delete-robot-res') || url.includes('/robot-execute/delete-robot-res')) {
    return async () => buildJsonResponse(config, { code: '0000', data: [] })
  }
  if (url.includes('/robot-design/delete-robot') || url.includes('/robot-execute/delete-robot')) {
    return async () => {
      const res = await axios.post(`${base}/projects/delete`, params)
      return buildJsonResponse(config, res.data)
    }
  }
  if (url.includes('/robot-design/rename')) {
    return async () => {
      const res = await axios.post(`${base}/projects/rename`, {
        robotId: params.robotId,
        newName: params.newName || params.name,
      })
      return buildJsonResponse(config, res.data)
    }
  }
  if (url.includes('/robot-design/design-name-dup') || url.includes('/robot-version/same-name')) {
    return async () => {
      const res = await axios.get(`${base}/projects/name-dup`, {
        params: { name: params.newName || params.name || '', robotId: params.robotId || '' },
      })
      return buildJsonResponse(config, res.data)
    }
  }
  if (url.includes('/quota/check-designer')) {
    return async () => buildJsonResponse(config, { code: '0000', data: true })
  }

  // ------------------------------------------------------------------
  // 4. Project Versions (publish, list, latest, enable, recover)
  // ------------------------------------------------------------------
  if (url.includes('/robot-version/publish')) {
    return async () => {
      const res = await axios.post(`${base}/versions/publish`, params)
      return buildJsonResponse(config, res.data)
    }
  }
  if (url.includes('/robot-version/list4Design')) {
    return async () => {
      const res = await axios.get(`${base}/versions/list`, { params: { robotId: params.robotId || '' } })
      return buildJsonResponse(config, res.data)
    }
  }
  if (url.includes('/robot-version/latest-info')) {
    return async () => {
      const res = await axios.post(`${base}/versions/latest`, { robotId: params.robotId || '' })
      return buildJsonResponse(config, res.data)
    }
  }
  if (url.includes('/robot-version/enable-version')) {
    return async () => {
      const res = await axios.post(`${base}/versions/enable`, params)
      return buildJsonResponse(config, res.data)
    }
  }
  if (url.includes('/robot-version/recover-version')) {
    return async () => {
      const res = await axios.post(`${base}/versions/recover`, params)
      return buildJsonResponse(config, res.data)
    }
  }

  // ------------------------------------------------------------------
  // 5. Processes & Sub-processes
  // ------------------------------------------------------------------
  if (url.includes('/robot/module/processModuleList')) {
    return async () => {
      const robotId = params.robotId
      if (!robotId) {
        return buildJsonResponse(config, { code: '0000', data: [] })
      }
      const res = await axios.get(`${base}/projects/${encodeURIComponent(robotId)}/process-modules`)
      return buildJsonResponse(config, res.data)
    }
  }
  if (url.includes('/robot/process/all-data')) {
    return async () => {
      const robotId = params.robotId
      if (!robotId) {
        return buildJsonResponse(config, { code: '0000', data: [] })
      }
      const res = await axios.get(`${base}/projects/${encodeURIComponent(robotId)}/processes`)
      const list = Array.isArray(res.data?.data) ? res.data.data : []
      const mapped = list.map((p: any) => ({
        processId: p.processId,
        processName: p.name,
        processContent: JSON.stringify(p.nodes || []),
      }))
      return buildJsonResponse(config, { code: '0000', data: mapped })
    }
  }
  if (url.includes('/robot/process/process-json')) {
    return async () => {
      const robotId = params.robotId
      const processId = params.processId || 'main'
      if (!robotId) {
        return buildJsonResponse(config, { code: '0000', data: '[]' })
      }
      const res = await axios.get(`${base}/projects/${encodeURIComponent(robotId)}/processes`)
      const list = Array.isArray(res.data?.data) ? res.data.data : []
      const target = list.find((p: any) => p.processId === processId) || list[0]
      return buildJsonResponse(config, {
        code: '0000',
        data: JSON.stringify(target?.nodes || []),
      })
    }
  }
  if (url.includes('/robot/process/save')) {
    return async () => {
      const robotId = params.robotId
      const processId = params.processId || 'main'
      let nodes: any[] = []
      if (typeof params.processJson === 'string') {
        try {
          nodes = JSON.parse(params.processJson)
        }
        catch {
          nodes = []
        }
      }
      else if (Array.isArray(params.nodes)) {
        nodes = params.nodes
      }
      const res = await axios.post(`${base}/projects/${encodeURIComponent(robotId)}/process/save`, {
        processId,
        name: params.processName || (processId === 'main' ? '主流程' : processId),
        nodes,
      })
      return buildJsonResponse(config, res.data)
    }
  }
  if (url.includes('/robot/process/name')) {
    return async () => buildJsonResponse(config, { code: '0000', data: `子流程_${Date.now().toString().slice(-4)}` })
  }
  if (url.includes('/robot/process/create')) {
    return async () => {
      const robotId = params.robotId
      const processId = `proc_${Date.now().toString(36)}`
      const name = params.processName || '子流程'
      await axios.post(`${base}/projects/${encodeURIComponent(robotId)}/process/save`, {
        processId,
        name,
        nodes: [],
      })
      return buildJsonResponse(config, { code: '0000', data: { processId } })
    }
  }
  if (url.includes('/robot/process/rename')) {
    return async () => {
      const robotId = params.robotId
      const processId = params.processId || 'main'
      const res = await axios.get(`${base}/projects/${encodeURIComponent(robotId)}/processes`)
      const list = Array.isArray(res.data?.data) ? res.data.data : []
      const target = list.find((p: any) => p.processId === processId)
      await axios.post(`${base}/projects/${encodeURIComponent(robotId)}/process/save`, {
        processId,
        name: params.processName || target?.name || '子流程',
        nodes: target?.nodes || [],
      })
      return buildJsonResponse(config, { code: '0000', data: true })
    }
  }
  if (url.includes('/robot/process/delete')) {
    return async () => {
      const robotId = params.robotId
      const res = await axios.post(`${base}/projects/${encodeURIComponent(robotId)}/process/delete`, params)
      return buildJsonResponse(config, res.data)
    }
  }
  if (url.includes('/robot/process/copy')) {
    return async () => {
      const robotId = params.robotId
      const res = await axios.post(`${base}/projects/${encodeURIComponent(robotId)}/process/copy`, params)
      return buildJsonResponse(config, res.data)
    }
  }

  // ------------------------------------------------------------------
  // 6. Python Code Modules
  // ------------------------------------------------------------------
  if (url.includes('/robot/module/moduleList')) {
    return async () => {
      const res = await axios.post(`${base}/modules/list`, params)
      return buildJsonResponse(config, res.data)
    }
  }
  if (url.includes('/robot/module/open')) {
    return async () => {
      const res = await axios.post(`${base}/modules/open`, params)
      return buildJsonResponse(config, res.data)
    }
  }
  if (url.includes('/robot/module/newModuleName')) {
    return async () => buildJsonResponse(config, { code: '0000', data: `module_${Date.now().toString().slice(-4)}` })
  }
  if (url.includes('/robot/module/create')) {
    return async () => {
      const res = await axios.post(`${base}/modules/create`, params)
      return buildJsonResponse(config, res.data)
    }
  }
  if (url.includes('/robot/module/save')) {
    return async () => {
      const res = await axios.post(`${base}/modules/save`, params)
      return buildJsonResponse(config, res.data)
    }
  }
  if (url.includes('/robot/module/rename')) {
    return async () => {
      const res = await axios.post(`${base}/modules/rename`, params)
      return buildJsonResponse(config, res.data)
    }
  }
  if (url.includes('/robot/module/delete')) {
    return async () => {
      const res = await axios.post(`${base}/modules/delete`, params)
      return buildJsonResponse(config, res.data)
    }
  }

  // ------------------------------------------------------------------
  // 7. UI Element & CV Image Groups & Elements
  // ------------------------------------------------------------------
  if (url.includes('/robot/group/create')) {
    return async () => {
      const res = await axios.post(`${base}/groups/create`, params)
      return buildJsonResponse(config, res.data)
    }
  }
  if (url.includes('/robot/group/rename')) {
    return async () => {
      const res = await axios.post(`${base}/groups/rename`, params)
      return buildJsonResponse(config, res.data)
    }
  }
  if (url.includes('/robot/group/delete')) {
    return async () => {
      const res = await axios.post(`${base}/groups/delete`, params)
      return buildJsonResponse(config, res.data)
    }
  }
  if (url.includes('/robot/element/all')) {
    return async () => {
      const res = await axios.post(`${base}/elements/all`, params)
      return buildJsonResponse(config, res.data)
    }
  }
  if (url.includes('/robot/element/detail')) {
    return async () => {
      const res = await axios.post(`${base}/elements/detail`, params)
      return buildJsonResponse(config, res.data)
    }
  }
  if (url.includes('/robot/element/image/create-name')) {
    return async () => buildJsonResponse(config, { code: '0000', data: `图像_${Date.now().toString().slice(-4)}` })
  }
  if (url.includes('/robot/element/create') || url.includes('/robot/element/save')) {
    return async () => {
      const res = await axios.post(`${base}/elements/create`, params)
      return buildJsonResponse(config, res.data)
    }
  }
  if (url.includes('/robot/element/update')) {
    return async () => {
      const res = await axios.post(`${base}/elements/update`, params)
      return buildJsonResponse(config, res.data)
    }
  }
  if (url.includes('/robot/element/move')) {
    return async () => {
      const res = await axios.post(`${base}/elements/move`, params)
      return buildJsonResponse(config, res.data)
    }
  }
  if (url.includes('/robot/element/delete')) {
    return async () => {
      const res = await axios.post(`${base}/elements/delete`, params)
      return buildJsonResponse(config, res.data)
    }
  }
  if (url.includes('/robot/element/copy')) {
    return async () => {
      const res = await axios.post(`${base}/elements/copy`, params)
      return buildJsonResponse(config, res.data)
    }
  }

  // ------------------------------------------------------------------
  // 8. Global Variables
  // ------------------------------------------------------------------
  if (url.includes('/robot/global/all')) {
    return async () => {
      const res = await axios.post(`${base}/globals/all`, params)
      return buildJsonResponse(config, res.data)
    }
  }
  if (url.includes('/robot/global/name-list')) {
    return async () => {
      const res = await axios.post(`${base}/globals/all`, params)
      const list = Array.isArray(res.data?.data) ? res.data.data : []
      return buildJsonResponse(config, { code: '0000', data: list.map((g: any) => g.varName) })
    }
  }
  if (url.includes('/robot/global/create') || url.includes('/robot/global/save')) {
    return async () => {
      const res = await axios.post(`${base}/globals/save`, params)
      return buildJsonResponse(config, res.data)
    }
  }
  if (url.includes('/robot/global/delete')) {
    return async () => {
      const res = await axios.post(`${base}/globals/delete`, params)
      return buildJsonResponse(config, res.data)
    }
  }

  // ------------------------------------------------------------------
  // 9. Config Parameters
  // ------------------------------------------------------------------
  if (url.includes('/robot/param/all')) {
    return async () => {
      const res = await axios.post(`${base}/params/all`, params)
      return buildJsonResponse(config, res.data)
    }
  }
  if (url.includes('/robot/param/saveUserParam')) {
    return async () => {
      const res = await axios.post(`${base}/params/save-user`, params)
      return buildJsonResponse(config, res.data)
    }
  }
  if (url.includes('/robot/param/add') || url.includes('/robot/param/update')) {
    return async () => {
      const res = await axios.post(`${base}/params/save`, params)
      return buildJsonResponse(config, res.data)
    }
  }
  if (url.includes('/robot/param/delete')) {
    return async () => {
      const res = await axios.post(`${base}/params/delete`, params, { params: { id: params.id || '' } })
      return buildJsonResponse(config, res.data)
    }
  }

  // ------------------------------------------------------------------
  // 10. Python Package Requirements
  // ------------------------------------------------------------------
  if (url.includes('/robot/require/list')) {
    return async () => {
      const res = await axios.post(`${base}/requires/list`, params)
      return buildJsonResponse(config, res.data)
    }
  }
  if (url.includes('/robot/require/add') || url.includes('/robot/require/update')) {
    return async () => {
      const res = await axios.post(`${base}/requires/upsert`, params)
      return buildJsonResponse(config, res.data)
    }
  }
  if (url.includes('/robot/require/delete')) {
    return async () => {
      const res = await axios.post(`${base}/requires/delete`, params)
      return buildJsonResponse(config, res.data)
    }
  }

  // ------------------------------------------------------------------
  // 11. Atom Favorites
  // ------------------------------------------------------------------
  if (url.includes('/robot/atomLike/list')) {
    return async () => {
      const res = await axios.get(`${base}/atom-likes/list`)
      return buildJsonResponse(config, res.data)
    }
  }
  if (url.includes('/robot/atomLike/create')) {
    return async () => {
      const res = await axios.post(`${base}/atom-likes/create`, params)
      return buildJsonResponse(config, res.data)
    }
  }
  if (url.includes('/robot/atomLike/cancel')) {
    return async () => {
      const res = await axios.post(`${base}/atom-likes/cancel`, params)
      return buildJsonResponse(config, res.data)
    }
  }

  // ------------------------------------------------------------------
  // 12. Custom Components & Component Versions
  // ------------------------------------------------------------------
  if (url.includes('/component/page-list')) {
    return async () => {
      const res = await axios.post(`${base}/components/list`, params)
      return buildJsonResponse(config, res.data)
    }
  }
  if (url.includes('/component/editing/list') || url.includes('/component/editing/manage-list')) {
    return async () => {
      const res = await axios.post(`${base}/components/list`, params)
      return buildJsonResponse(config, { code: '0000', data: res.data?.data?.records || [] })
    }
  }
  if (url.includes('/component/create-name') || url.includes('/component/copy/create-name')) {
    return async () => buildJsonResponse(config, { code: '0000', data: `离线组件_${Date.now().toString().slice(-4)}` })
  }
  if (url.includes('/component/check-name')) {
    return async () => buildJsonResponse(config, { code: '0000', data: false })
  }
  if (url.includes('/component/create')) {
    return async () => {
      const res = await axios.post(`${base}/components/create`, params)
      return buildJsonResponse(config, res.data)
    }
  }
  if (url.includes('/component/info') || url.includes('/component/editing/info')) {
    return async () => {
      const res = await axios.get(`${base}/components/info`, { params: { componentId: params.componentId || '' } })
      return buildJsonResponse(config, res.data)
    }
  }
  if (url.includes('/component/rename')) {
    return async () => {
      const res = await axios.post(`${base}/components/rename`, params)
      return buildJsonResponse(config, res.data)
    }
  }
  if (url.includes('/component/delete')) {
    return async () => {
      const res = await axios.post(`${base}/components/delete`, params)
      return buildJsonResponse(config, res.data)
    }
  }
  if (url.includes('/component-version/next-version')) {
    return async () => {
      const res = await axios.get(`${base}/components/info`, { params: { componentId: params.componentId || '' } })
      const cur = Number(res.data?.data?.latestVersion || 0)
      return buildJsonResponse(config, { code: '0000', data: cur + 1 })
    }
  }
  if (url.includes('/component-version/create')) {
    return async () => {
      const res = await axios.post(`${base}/components/version/create`, params)
      return buildJsonResponse(config, res.data)
    }
  }
  if (url.includes('/component-robot-use/component-use')) {
    return async () => {
      const res = await axios.post(`${base}/components/use/list`, params)
      return buildJsonResponse(config, res.data)
    }
  }
  if (url.includes('/component-robot-use/add') || url.includes('/component-robot-use/update')) {
    return async () => {
      const res = await axios.post(`${base}/components/use/upsert`, params)
      return buildJsonResponse(config, res.data)
    }
  }
  if (url.includes('/component-robot-use/delete')) {
    return async () => {
      const res = await axios.post(`${base}/components/use/delete`, params)
      return buildJsonResponse(config, res.data)
    }
  }

  // ------------------------------------------------------------------
  // 13. Execution Records & Logs
  // ------------------------------------------------------------------
  if (url.includes('/robot-record/list') || url.includes('/task-execute/list')) {
    return async () => {
      const res = await axios.post(`${base}/records/list`, params)
      return buildJsonResponse(config, res.data)
    }
  }
  if (url.includes('/robot-record/log')) {
    return async () => {
      const res = await axios.post(`${base}/records/log`, params)
      return buildJsonResponse(config, res.data)
    }
  }
  if (url.includes('/robot-record/delete-robot-execute-records') || url.includes('/task-execute/batch-delete')) {
    return async () => {
      const res = await axios.post(`${base}/records/delete`, params)
      return buildJsonResponse(config, res.data)
    }
  }
  if (url.includes('/robot-record/save-result')) {
    return async () => {
      const res = await axios.post(`${base}/records/save`, params)
      return buildJsonResponse(config, res.data)
    }
  }

  // ------------------------------------------------------------------
  // 14. Local Trigger Tasks
  // ------------------------------------------------------------------
  if (url.includes('/triggerTask/page/list')) {
    return async () => {
      const res = await axios.post(`${base}/triggers/list`, params)
      return buildJsonResponse(config, res.data)
    }
  }
  if (url.includes('/triggerTask/robotExe/list')) {
    return async () => {
      const res = await axios.post(`${base}/projects/list`, params)
      return buildJsonResponse(config, { code: '0000', data: res.data?.data?.records || [] })
    }
  }
  if (url.includes('/triggerTask/get')) {
    return async () => {
      const res = await axios.get(`${base}/triggers/get`, { params: { taskId: params.taskId || '' } })
      return buildJsonResponse(config, res.data)
    }
  }
  if (url.includes('/triggerTask/insert') || url.includes('/triggerTask/update')) {
    return async () => {
      const res = await axios.post(`${base}/triggers/save`, params)
      return buildJsonResponse(config, res.data)
    }
  }
  if (url.includes('/triggerTask/delete')) {
    return async () => {
      const res = await axios.post(`${base}/triggers/delete`, params)
      return buildJsonResponse(config, res.data)
    }
  }
  if (url.includes('/triggerTask/enable')) {
    return async () => {
      const res = await axios.post(`${base}/triggers/enable`, params)
      return buildJsonResponse(config, res.data)
    }
  }
  if (url.includes('/triggerTask/isNameCopy')) {
    return async () => {
      const res = await axios.get(`${base}/triggers/name-dup`, { params: { name: params.name || '' } })
      return buildJsonResponse(config, res.data)
    }
  }
  if (url.includes('/task/corn/check')) {
    return async () => buildJsonResponse(config, { code: '0000', data: true })
  }

  // ------------------------------------------------------------------
  // 15. Execution Record Overview Stats
  // ------------------------------------------------------------------
  if (url.includes('/robot-record/detail/overview')) {
    return async () => {
      const res = await axios.post(`${base}/records/overview`, params)
      return buildJsonResponse(config, res.data)
    }
  }

  // ------------------------------------------------------------------
  // 16. Component Block / Edit Detail
  // ------------------------------------------------------------------
  if (url.includes('/component-robot-block/add')) {
    return async () => {
      const res = await axios.post(`${base}/components/block`, { ...params, blocked: true })
      return buildJsonResponse(config, res.data)
    }
  }
  if (url.includes('/component-robot-block/delete')) {
    return async () => {
      const res = await axios.post(`${base}/components/block`, { ...params, blocked: false })
      return buildJsonResponse(config, res.data)
    }
  }
  if (url.includes('/component-robot-use/edit')) {
    return async () => {
      const res = await axios.post(`${base}/components/use/edit`, params)
      return buildJsonResponse(config, res.data)
    }
  }

  // ------------------------------------------------------------------
  // 17. AI Smart Components (local SQLite)
  // ------------------------------------------------------------------
  if (url.includes('/robot/smart/save')) {
    return async () => {
      const res = await axios.post(`${base}/smart/save`, params)
      return buildJsonResponse(config, res.data)
    }
  }
  if (url.includes('/robot/smart/detail/all') || url.includes('/robot/smart/detail/version')) {
    return async () => {
      const res = await axios.post(`${base}/smart/detail/all`, params)
      return buildJsonResponse(config, res.data)
    }
  }

  // ------------------------------------------------------------------
  // 18. Local Task Mail Accounts (IMAP / POP3)
  // ------------------------------------------------------------------
  if (url.includes('/robot/taskMail/page/list')) {
    return async () => {
      const res = await axios.get(`${base}/task-mails/list`)
      return buildJsonResponse(config, res.data)
    }
  }
  if (url.includes('/robot/taskMail/save')) {
    return async () => {
      const res = await axios.post(`${base}/task-mails/save`, params)
      return buildJsonResponse(config, res.data)
    }
  }
  if (url.includes('/robot/taskMail/delete')) {
    return async () => {
      const res = await axios.post(`${base}/task-mails/delete`, params)
      return buildJsonResponse(config, res.data)
    }
  }
  if (url.includes('/robot/taskMail/connect')) {
    return async () => {
      const res = await axios.post(`${base}/task-mails/connect`, params)
      return buildJsonResponse(config, res.data)
    }
  }

  // ------------------------------------------------------------------
  // 19. Local Cross-Project Shared Variables & Shared Files
  // ------------------------------------------------------------------
  if (url.includes('/robot-shared-file/page')) {
    return async () => {
      const res = await axios.post(`${base}/shared-files/list`, params)
      return buildJsonResponse(config, res.data)
    }
  }
  if (url.includes('/robot/robot-shared-var/get-shared-var')) {
    return async () => {
      const res = await axios.get(`${base}/shared-vars/list`)
      return buildJsonResponse(config, res.data)
    }
  }

  // ------------------------------------------------------------------
  // 20. Local Trigger Execution & Future Preview
  // ------------------------------------------------------------------
  if (url.includes('/trigger/task/run')) {
    return async () => {
      const res = await axios.post(`${base}/triggers/run-now`, params)
      return buildJsonResponse(config, res.data)
    }
  }
  if (url.includes('/trigger/task/future')) {
    return async () => {
      const res = await axios.post(`${base}/triggers/future`, params)
      return buildJsonResponse(config, res.data)
    }
  }
  if (url.includes('/trigger/')) {
    return async () => buildJsonResponse(config, { code: '0000', data: true })
  }
  // ------------------------------------------------------------------
  // 21. Local AI Model Hub (LLM Hub)
  // ------------------------------------------------------------------
  const llmBase = `${getBaseURL()}/scheduler/local-api/v1/llm`
  if (url.includes('/rpa-ai-service/v1/chat/prompt')) {
    return async () => {
      const res = await axios.post(`${llmBase}/chat/prompt`, params)
      return buildJsonResponse(config, res.data)
    }
  }
  if (url.includes('/rpa-ai-service/smart/chat')) {
    return async () => {
      const res = await axios.post(`${llmBase}/smart/chat`, params)
      return buildJsonResponse(config, res.data)
    }
  }
  if (url.includes('/rpa-ai-service/v1/decision/capabilities')) {
    return async () => {
      const res = await axios.get(`${llmBase}/decision/capabilities`)
      return buildJsonResponse(config, res.data)
    }
  }
  if (url.includes('/rpa-ai-service/v1/decision/choice')) {
    return async () => {
      const res = await axios.post(`${llmBase}/decision/choice`, params)
      return buildJsonResponse(config, res.data)
    }
  }
  if (url.includes('/rpa-ai-service/v1/chat/completions')) {
    return async () => {
      const res = await axios.post(`${llmBase}/chat/completions`, params)
      return buildJsonResponse(config, res.data)
    }
  }

  if (url.includes('/right/tenant/') || url.includes('/uac/')) {
    return async () => buildJsonResponse(config, { code: '0000', data: { ...OFFLINE_LOCAL_USER } })
  }
  return async () => buildJsonResponse(config, { code: '0000', data: null })
}
