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

export function isOfflineStandaloneMode(): boolean {
  if (typeof window === 'undefined') {
    return false
  }
  if ((window as any).__ASTRON_OFFLINE_MODE__ === true) {
    return true
  }
  try {
    return localStorage.getItem(OFFLINE_MODE_STORAGE_KEY) === '1'
  }
  catch {
    return false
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

/**
 * Transparently redirect core cloud designer/auth API calls to local SQLite
 * `/scheduler/local-api/v1/offline/*` when zero-Docker offline mode is enabled.
 */
export function buildOfflineAxiosAdapter(config: AxiosRequestConfig) {
  if (!isOfflineStandaloneMode()) {
    return null
  }
  const url = String(config.url || '')
  if (!url || url.startsWith('/scheduler/')) {
    return null
  }

  const base = `${getBaseURL()}/scheduler/local-api/v1/offline`

  if (url.includes('/robot-design/design-list') || url.includes('/robot-execute/execute-list')) {
    return async () => {
      const res = await axios.post(`${base}/projects/list`, config.data || {})
      return buildJsonResponse(config, res.data)
    }
  }
  if (url.includes('/robot-design/create-name')) {
    return async () => buildJsonResponse(config, { code: '0000', data: `离线应用_${Date.now().toString().slice(-4)}` })
  }
  if (url.includes('/robot-design/create')) {
    return async () => {
      const res = await axios.post(`${base}/projects/create`, config.data || {})
      return buildJsonResponse(config, res.data)
    }
  }
  if (url.includes('/robot-design/delete-robot-res') || url.includes('/robot-execute/delete-robot-res')) {
    return async () => buildJsonResponse(config, { code: '0000', data: [] })
  }
  if (url.includes('/robot-design/delete-robot') || url.includes('/robot-execute/delete-robot')) {
    return async () => {
      const res = await axios.post(`${base}/projects/delete`, config.data || {})
      return buildJsonResponse(config, res.data)
    }
  }
  if (url.includes('/robot-design/rename')) {
    return async () => {
      const params = config.params || config.data || {}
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
  if (url.includes('/component/page-list')) {
    return async () => buildJsonResponse(config, { code: '0000', data: { records: [], total: 0 } })
  }

  return null
}
