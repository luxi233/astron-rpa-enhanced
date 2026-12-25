import { message } from 'ant-design-vue'
import axios from 'axios'
import type { AxiosRequestConfig } from 'axios'
import i18next from 'i18next'

let BASE_URL = localStorage.getItem('authBaseUrl') || import.meta.env.VITE_API_BASE_URL || '/api'
export function setBaseUrl(url?: string) {
  BASE_URL = url || import.meta.env.VITE_API_BASE_URL || '/api'
  localStorage.setItem('authBaseUrl', BASE_URL || '')
}

const SUCCESS_CODE = '000000'
export interface ResponseData<T = any> {
  code?: string
  data: T
  message?: string
  msg?: string
}

function isOfflineStandaloneMode(): boolean {
  try {
    if ((window as any).__ASTRON_OFFLINE_MODE__ === true)
      return true
    const stored = localStorage.getItem('astron_offline_standalone_mode')
    if (stored === '1')
      return true
    if (stored === '0')
      return false
  }
  catch {
    // Ignore storage access errors in restricted contexts
  }
  return import.meta.env.VITE_OFFLINE_STANDALONE === 'true'
}

function getOfflineAuthMockResponse(url: string): ResponseData<any> | null {
  const path = url.split('?')[0]
  if (path.endsWith('/rpa-auth/login-status')) {
    return { code: SUCCESS_CODE, data: true }
  }
  if (path.endsWith('/rpa-auth/token')) {
    return { code: SUCCESS_CODE, data: 'offline-local-token' }
  }
  if (path.endsWith('/rpa-auth/user/info')) {
    return {
      code: SUCCESS_CODE,
      data: {
        id: 'local_offline_user',
        name: '本地离线用户',
        loginName: 'local_offline',
        phone: '',
        email: '',
        tenantId: 'local_offline_tenant',
        tenantName: '本地单机工作区',
        tenantType: 'personal',
      },
    }
  }
  if (path.endsWith('/rpa-auth/tenant/list')) {
    return {
      code: SUCCESS_CODE,
      data: [
        {
          id: 'local_offline_tenant',
          name: '本地单机工作区',
          tenantType: 'personal',
          isCurrent: true,
        },
      ],
    }
  }
  if (path.endsWith('/rpa-auth/logout') || path.endsWith('/rpa-auth/tenant/switch')) {
    return { code: SUCCESS_CODE, data: true }
  }
  return null
}

export async function request<T = any, P = any>(
  config: AxiosRequestConfig<P> & { url: string },
): Promise<ResponseData<T>> {
  if (isOfflineStandaloneMode()) {
    const mockRes = getOfflineAuthMockResponse(config.url || '')
    if (mockRes)
      return mockRes as ResponseData<T>
  }

  try {
    const { data: res } = await axios<ResponseData<T>>({
      baseURL: BASE_URL,
      timeout: 20000,
      withCredentials: false,
      headers: { 'Content-Type': 'application/json;charset=UTF-8' },
      ...config,
      data: config.data && JSON.parse(JSON.stringify(config.data)),
    })

    if (res.code === SUCCESS_CODE)
      return res

    if (res.code !== SUCCESS_CODE) {
      message.error(res.message || res.msg || i18next.t('components.auth.serviceError'))
    }
    return Promise.reject(res)
  }
  catch (err: any) {
    const status = err?.response?.status
    const suppressOfflineGatewayError = isOfflineStandaloneMode() && (status === 502 || status === 503 || status === 504)
    if (!suppressOfflineGatewayError) {
      const msg = err.response
        ? `${err.response.status} ${err.response.statusText}`
        : err.message || i18next.t('components.auth.serviceError')
      message.error(msg)
    }
    return Promise.reject(err)
  }
}

export const http = {
  get: <T = any>(url: string, params?: any, config?: AxiosRequestConfig) =>
    request<T>({ method: 'GET', url, params, ...config }),

  post: <T = any>(url: string, data?: any, config?: AxiosRequestConfig) =>
    request<T>({ method: 'POST', url, data, ...config }),

  postparams: <T = any>(url: string, params?: any, config?: AxiosRequestConfig) =>
    request<T>({ method: 'POST', url, params, ...config }),

  put: <T = any>(url: string, data?: any, config?: AxiosRequestConfig) =>
    request<T>({ method: 'PUT', url, data, ...config }),

  del: <T = any>(url: string, params?: any, config?: AxiosRequestConfig) =>
    request<T>({ method: 'DELETE', url, params, ...config }),
}

export default request
