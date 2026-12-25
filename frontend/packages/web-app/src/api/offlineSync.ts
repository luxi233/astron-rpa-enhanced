import axios from 'axios'

import { getBaseURL } from '@/api/http/env'
import { createProject, getDesignList } from '@/api/project'
import { addProcess, flowSave, getProcess, getProcessAndCodeList } from '@/api/resource'

export interface SyncProjectItem {
  robotId: string
  name: string
  description?: string
  updateTime?: number | string
}

export interface SyncSummary {
  succeeded: number
  failed: Array<{ name: string, reason: string }>
}

function getOfflineBase() {
  return `${getBaseURL()}/scheduler/local-api/v1/offline`
}

export async function listLocalOfflineProjects(): Promise<SyncProjectItem[]> {
  const res = await axios.post(`${getOfflineBase()}/projects/list`, {})
  const records = res.data?.data?.records || []
  return records.map((r: any) => ({
    robotId: String(r.robotId),
    name: String(r.robotName || r.name || r.robotId),
    description: String(r.description || ''),
    updateTime: r.updateTime,
  }))
}

export async function listCloudDesignProjects(): Promise<SyncProjectItem[]> {
  const res: any = await getDesignList({ pageNo: 1, pageSize: 100 })
  const records = res?.records || res?.data?.records || (Array.isArray(res) ? res : [])
  return records.map((r: any) => ({
    robotId: String(r.robotId || r.id),
    name: String(r.robotName || r.name || r.robotId),
    description: String(r.description || ''),
    updateTime: r.updateTime,
  }))
}

/**
 * Sync selected local SQLite projects into the currently logged-in cloud workspace.
 */
export async function syncLocalProjectsToCloud(projects: SyncProjectItem[]): Promise<SyncSummary> {
  const summary: SyncSummary = { succeeded: 0, failed: [] }
  const offlineBase = getOfflineBase()

  for (const proj of projects) {
    try {
      const procRes = await axios.get(`${offlineBase}/projects/${encodeURIComponent(proj.robotId)}/processes`)
      const localProcs: any[] = Array.isArray(procRes.data?.data) ? procRes.data.data : []

      const created: any = await createProject({ name: proj.name })
      const cloudRobotId = String(created?.data?.robotId || created?.robotId || '')
      if (!cloudRobotId) {
        throw new Error('云端创建应用未返回 robotId')
      }

      const cloudProcs = await getProcessAndCodeList({ robotId: cloudRobotId })
      const mainCloudProc = cloudProcs.find(p => p.isMain || p.resourceCategory === 'process') || cloudProcs[0]

      for (const lp of localProcs) {
        const nodes = Array.isArray(lp.nodes) ? lp.nodes : []
        const isMain = (lp.processId || 'main') === 'main'
        if (isMain && mainCloudProc?.resourceId) {
          await flowSave({
            robotId: cloudRobotId,
            processId: mainCloudProc.resourceId,
            processJson: JSON.stringify(nodes),
          })
        }
        else {
          const newProcId = await addProcess({
            robotId: cloudRobotId,
            processName: lp.name || '子流程',
          })
          if (newProcId) {
            await flowSave({
              robotId: cloudRobotId,
              processId: String(newProcId),
              processJson: JSON.stringify(nodes),
            })
          }
        }
      }
      summary.succeeded += 1
    }
    catch (err: any) {
      summary.failed.push({
        name: proj.name,
        reason: err?.message || err?.msg || '同步失败',
      })
    }
  }
  return summary
}

/**
 * Download selected cloud projects into local SQLite storage for offline standalone use.
 */
export async function downloadCloudProjectsToLocal(projects: SyncProjectItem[]): Promise<SyncSummary> {
  const summary: SyncSummary = { succeeded: 0, failed: [] }
  const offlineBase = getOfflineBase()

  for (const proj of projects) {
    try {
      const cloudProcs = await getProcessAndCodeList({ robotId: proj.robotId })
      const processItems = (cloudProcs || []).filter(p => p.resourceCategory === 'process')

      const created = await axios.post(`${offlineBase}/projects/create`, {
        name: proj.name,
        description: proj.description || '从云端下载',
      })
      const localRobotId = String(created.data?.data?.robotId || '')
      if (!localRobotId) {
        throw new Error('本地创建离线应用失败')
      }

      for (let i = 0; i < processItems.length; i += 1) {
        const cp = processItems[i]
        const rawRes: any = await getProcess({
          robotId: proj.robotId,
          processId: cp.resourceId,
        })
        let nodes: any[] = []
        const rawStr = rawRes?.data
        if (typeof rawStr === 'string' && rawStr.trim()) {
          try {
            nodes = JSON.parse(rawStr)
          }
          catch {
            nodes = []
          }
        }
        else if (Array.isArray(rawStr)) {
          nodes = rawStr
        }

        const isMain = Boolean(cp.isMain) || i === 0
        await axios.post(`${offlineBase}/projects/${encodeURIComponent(localRobotId)}/process/save`, {
          processId: isMain ? 'main' : cp.resourceId,
          name: cp.name || (isMain ? '主流程' : `子流程_${i}`),
          nodes,
        })
      }
      summary.succeeded += 1
    }
    catch (err: any) {
      summary.failed.push({
        name: proj.name,
        reason: err?.message || err?.msg || '下载失败',
      })
    }
  }
  return summary
}
