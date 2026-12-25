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
  if (!data) {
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

/**
 * Transparently redirect cloud designer/auth API calls to local SQLite
 * `/scheduler/local-api/v1/offline/*` when zero-Docker standalone mode is enabled.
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
  const params = { ...(config.params || {}), ...body }

  // 1. Auth, Entitlement & Tenant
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

  // 2. Projects CRUD (backed by local SQLite OfflineDesignerStore)
  if (url.includes('/robot-design/design-list') || url.includes('/robot-execute/execute-list')) {
    return async () => {
      const res = await axios.post(`${base}/projects/list`, body)
      return buildJsonResponse(config, res.data)
    }
  }
  if (url.includes('/robot-design/create-name')) {
    return async () => buildJsonResponse(config, { code: '0000', data: `离线应用_${Date.now().toString().slice(-4)}` })
  }
  if (url.includes('/robot-design/create')) {
    return async () => {
      const res = await axios.post(`${base}/projects/create`, body)
      return buildJsonResponse(config, res.data)
    }
  }
  if (url.includes('/robot-design/delete-robot-res') || url.includes('/robot-execute/delete-robot-res')) {
    return async () => buildJsonResponse(config, { code: '0000', data: [] })
  }
  if (url.includes('/robot-design/delete-robot') || url.includes('/robot-execute/delete-robot')) {
    return async () => {
      const res = await axios.post(`${base}/projects/delete`, body)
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
  if (url.includes('/robot-design/design-name-dup')) {
    return async () => buildJsonResponse(config, { code: '0000', data: false })
  }
  if (url.includes('/quota/check-designer')) {
    return async () => buildJsonResponse(config, { code: '0000', data: true })
  }

  // 3. Process / Canvas Save & Load (backed by local SQLite OfflineDesignerStore)
  if (url.includes('/robot/module/processModuleList')) {
    return async () => {
      const robotId = params.robotId
      if (!robotId) {
        return buildJsonResponse(config, { code: '0000', data: [] })
      }
      const res = await axios.get(`${base}/projects/${encodeURIComponent(robotId)}/processes`)
      const list = Array.isArray(res.data?.data) ? res.data.data : []
      const mapped = list.map((p: any) => ({
        resourceCategory: 'process',
        name: p.name || '主流程',
        resourceId: p.processId || 'main',
        isMain: (p.processId || 'main') === 'main',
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

  // 4. Components, Variables, Params, Elements, Favorites, Shared Resources
  if (url.includes('/component/page-list') || url.includes('/robot-shared-file/page')) {
    return async () => buildJsonResponse(config, { code: '0000', data: { records: [], total: 0 } })
  }
  if (
    url.includes('/component/editing/list')
    || url.includes('/robot/global/all')
    || url.includes('/robot/global/name-list')
    || url.includes('/robot/param/all')
    || url.includes('/robot/element/all')
    || url.includes('/robot/require/list')
    || url.includes('/robot/atomLike/list')
    || url.includes('/robot/robot-shared-var/get-shared-var')
    || url.includes('/robot/robot-version/list4Design')
    || url.includes('/robot/module/moduleList')
  ) {
    return async () => buildJsonResponse(config, { code: '0000', data: [] })
  }

  // 5. Legacy /right/*, /uac/*, /trigger/* and any other non-local cloud calls in standalone mode
  if (url.includes('/right/tenant/') || url.includes('/uac/')) {
    return async () => buildJsonResponse(config, { code: '0000', data: { ...OFFLINE_LOCAL_USER } })
  }
  if (url.includes('/trigger/task/future')) {
    return async () => buildJsonResponse(config, { code: '0000', data: [] })
  }
  if (url.includes('/trigger/')) {
    return async () => buildJsonResponse(config, { code: '0000', data: true })
  }
  return async () => buildJsonResponse(config, { code: '0000', data: null })
}
