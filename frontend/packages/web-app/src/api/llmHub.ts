import http from './http'

export type LlmProtocol = 'openai' | 'anthropic' | 'gemini' | 'ollama' | 'azure'

export interface LlmProviderConfig {
  id: string
  name: string
  preset: string
  protocol: LlmProtocol
  base_url: string
  api_key: string
  api_version?: string
  enabled: boolean
  models: string[]
  default_model: string
  proxy_url?: string
  extra_headers?: Record<string, string>
  timeout_seconds: number
  temperature: number
  max_tokens: number
}

export interface LlmSceneTarget {
  provider_id: string
  model: string
}

export interface LlmSceneRouting {
  default: LlmSceneTarget
  smart_component: LlmSceneTarget
  vision: LlmSceneTarget
  decision: LlmSceneTarget
}

export interface LlmFailoverConfig {
  enabled: boolean
  fallback_chain: LlmSceneTarget[]
  max_retries_per_model: number
  cooldown_seconds: number
  retry_on_status: number[]
}

export interface LlmHubConfig {
  enabled: boolean
  providers: LlmProviderConfig[]
  scene_routing: LlmSceneRouting
  failover: LlmFailoverConfig
}

export interface LlmPresetProvider {
  preset: string
  name: string
  protocol: LlmProtocol
  base_url: string
  api_version?: string
  models: string[]
}

export interface LlmProtocolOption {
  value: LlmProtocol
  label: string
}

export interface LlmHubConfigResponse {
  config: LlmHubConfig
  presets: LlmPresetProvider[]
  protocols: LlmProtocolOption[]
  has_active_provider: boolean
}

export interface LlmTestResult {
  ok: boolean
  latency_ms?: number
  model?: string
  protocol?: string
  reply_preview?: string
  error?: string
}

export async function getLlmHubConfig(): Promise<LlmHubConfigResponse> {
  const res: any = await http.get('/scheduler/local-api/v1/llm/config', undefined, { toast: false })
  return res?.data ?? res
}

export async function saveLlmHubConfig(config: LlmHubConfig): Promise<{ config: LlmHubConfig, has_active_provider: boolean }> {
  const res: any = await http.post('/scheduler/local-api/v1/llm/config', config)
  return res?.data ?? res
}

export async function testLlmProvider(provider: LlmProviderConfig, model?: string): Promise<LlmTestResult> {
  const res: any = await http.post('/scheduler/local-api/v1/llm/test', {
    provider,
    model: model || provider.default_model,
  }, { toast: false })
  return res?.data ?? res
}

export async function fetchLlmProviderModels(provider: LlmProviderConfig): Promise<string[]> {
  const res: any = await http.post('/scheduler/local-api/v1/llm/models', { provider }, { toast: false })
  return res?.data?.models ?? res?.models ?? []
}
