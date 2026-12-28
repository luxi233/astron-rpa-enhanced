import { contextBridge, ipcRenderer } from 'electron'

function invokeSdk(resource: 'kv' | 'db' | 'bucket', action: string, payload: Record<string, unknown>) {
  return ipcRenderer.invoke('applet-sdk-call', { resource, action, payload })
}

contextBridge.exposeInMainWorld('applet', {
  kv: {
    get: (binding: string, key: string) => invokeSdk('kv', 'get', { binding, key }),
    set: (binding: string, key: string, value: unknown) => invokeSdk('kv', 'set', { binding, key, value }),
    list: (binding: string, prefix = '') => invokeSdk('kv', 'list', { binding, prefix }),
    delete: (binding: string, key: string) => invokeSdk('kv', 'delete', { binding, key }),
  },
  db: {
    insert: (binding: string, doc: Record<string, unknown>) => invokeSdk('db', 'insert', { binding, doc }),
    query: (binding: string, equals_filter?: Record<string, unknown>, limit = 100) =>
      invokeSdk('db', 'query', { binding, equals_filter: equals_filter || {}, limit }),
    delete: (binding: string, doc_id: string) => invokeSdk('db', 'delete', { binding, doc_id }),
  },
  bucket: {
    get: (binding: string, key: string) => invokeSdk('bucket', 'get', { binding, key }),
    put: (binding: string, key: string, content_b64: string) =>
      invokeSdk('bucket', 'put', { binding, key, content_b64 }),
  },
})
