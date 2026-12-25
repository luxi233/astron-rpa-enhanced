<script setup lang="ts">
import {
  ArrowDownOutlined,
  ArrowUpOutlined,
  CheckCircleOutlined,
  CloseCircleOutlined,
  DeleteOutlined,
  PlusOutlined,
  ReloadOutlined,
  ThunderboltOutlined,
} from '@ant-design/icons-vue'
import { message } from 'ant-design-vue'
import { computed, onMounted, ref } from 'vue'

import {
  fetchLlmProviderModels,
  getLlmHubConfig,
  type LlmHubConfig,
  type LlmPresetProvider,
  type LlmProtocolOption,
  type LlmProviderConfig,
  type LlmTestResult,
  saveLlmHubConfig,
  testLlmProvider,
} from '@/api/llmHub'

const loading = ref(false)
const saving = ref(false)
const testing = ref(false)
const fetchingModels = ref(false)
const activeTab = ref<'providers' | 'routing' | 'failover'>('providers')

const presets = ref<LlmPresetProvider[]>([])
const protocols = ref<LlmProtocolOption[]>([
  { value: 'openai', label: 'OpenAI 兼容协议 (/chat/completions)' },
  { value: 'anthropic', label: 'Anthropic Messages 协议 (/v1/messages)' },
  { value: 'gemini', label: 'Google Gemini 协议 (generateContent)' },
  { value: 'ollama', label: 'Ollama 本地协议 (/api/chat)' },
  { value: 'azure', label: 'Azure OpenAI 协议 (deployments)' },
])

const config = ref<LlmHubConfig>({
  enabled: true,
  providers: [],
  scene_routing: {
    default: { provider_id: '', model: '' },
    smart_component: { provider_id: '', model: '' },
    vision: { provider_id: '', model: '' },
    decision: { provider_id: '', model: '' },
  },
  failover: {
    enabled: true,
    fallback_chain: [],
    max_retries_per_model: 1,
    cooldown_seconds: 60,
    retry_on_status: [408, 429, 500, 502, 503, 504],
  },
})

const selectedProviderId = ref('')
const selectedPresetKey = ref('deepseek')
const customModelInput = ref('')
const extraHeadersText = ref('{}')
const testResult = ref<LlmTestResult | null>(null)
const newFallbackProviderId = ref('')
const newFallbackModel = ref('')

const selectedProvider = computed<LlmProviderConfig | null>(() => {
  return config.value.providers.find(p => p.id === selectedProviderId.value) || null
})

const enabledProviders = computed(() => config.value.providers.filter(p => p.enabled))

const sceneDefs = [
  {
    key: 'default' as const,
    title: '默认通用模型',
    desc: '用于 AI 文本生成、提取、翻译、润色及多轮对话组件',
  },
  {
    key: 'smart_component' as const,
    title: '智能组件 / 代码生成模型',
    desc: '用于智能组件对话生成 Python 代码与自动错误修复（推荐代码能力强的模型）',
  },
  {
    key: 'vision' as const,
    title: '视觉 / 多模态模型',
    desc: '用于屏幕理解、图文识别与视觉定位场景',
  },
  {
    key: 'decision' as const,
    title: '语义决策 / 轻量分类模型',
    desc: '用于 SemanticAI 语义路由、意图判断与低延迟分类任务',
  },
]

function syncExtraHeadersText() {
  const prov = selectedProvider.value
  extraHeadersText.value = prov ? JSON.stringify(prov.extra_headers || {}, null, 2) : '{}'
  testResult.value = null
}

function selectProvider(id: string) {
  selectedProviderId.value = id
  syncExtraHeadersText()
}

function getProviderModels(providerId: string): string[] {
  const p = config.value.providers.find(item => item.id === providerId)
  return p?.models || []
}

function getProviderName(providerId: string): string {
  const p = config.value.providers.find(item => item.id === providerId)
  return p ? p.name : providerId
}

async function loadConfig() {
  loading.value = true
  try {
    const res = await getLlmHubConfig()
    if (res?.config) {
      config.value = res.config
    }
    if (res?.presets?.length) {
      presets.value = res.presets
    }
    if (res?.protocols?.length) {
      protocols.value = res.protocols
    }
    if (config.value.providers.length > 0 && !selectedProviderId.value) {
      selectedProviderId.value = config.value.providers[0].id
      syncExtraHeadersText()
    }
  }
  catch {
    message.warning('读取本地 AI 大模型配置失败，请确认本地引擎已启动')
  }
  finally {
    loading.value = false
  }
}

function handleAddProviderFromPreset() {
  const preset = presets.value.find(p => p.preset === selectedPresetKey.value) || {
    preset: 'custom',
    name: '自定义 OpenAI 兼容',
    protocol: 'openai' as const,
    base_url: '',
    models: ['gpt-4o-mini'],
  }
  const id = `prov_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 6)}`
  const next: LlmProviderConfig = {
    id,
    name: preset.name,
    preset: preset.preset,
    protocol: preset.protocol,
    base_url: preset.base_url,
    api_key: '',
    api_version: preset.api_version || '2024-10-21',
    enabled: true,
    models: [...preset.models],
    default_model: preset.models[0] || '',
    proxy_url: '',
    extra_headers: {},
    timeout_seconds: 60,
    temperature: 0.7,
    max_tokens: 0,
  }
  config.value.providers.push(next)
  selectProvider(id)
  if (!config.value.scene_routing.default.provider_id) {
    config.value.scene_routing.default = { provider_id: id, model: next.default_model }
  }
  message.success(`已添加供应商「${next.name}」，请填写 API Key 并保存`)
}

function handleDeleteProvider(id: string) {
  config.value.providers = config.value.providers.filter(p => p.id !== id)
  for (const key of ['default', 'smart_component', 'vision', 'decision'] as const) {
    if (config.value.scene_routing[key].provider_id === id) {
      config.value.scene_routing[key] = { provider_id: '', model: '' }
    }
  }
  config.value.failover.fallback_chain = config.value.failover.fallback_chain.filter(
    item => item.provider_id !== id,
  )
  if (selectedProviderId.value === id) {
    selectedProviderId.value = config.value.providers[0]?.id || ''
    syncExtraHeadersText()
  }
}

function handleAddCustomModel() {
  const prov = selectedProvider.value
  const name = customModelInput.value.trim()
  if (!prov || !name)
    return
  if (!prov.models.includes(name)) {
    prov.models.push(name)
  }
  if (!prov.default_model) {
    prov.default_model = name
  }
  customModelInput.value = ''
}

function handleRemoveModel(modelName: string) {
  const prov = selectedProvider.value
  if (!prov)
    return
  prov.models = prov.models.filter(m => m !== modelName)
  if (prov.default_model === modelName) {
    prov.default_model = prov.models[0] || ''
  }
}

function applyExtraHeadersIfValid(): boolean {
  const prov = selectedProvider.value
  if (!prov)
    return true
  const raw = extraHeadersText.value.trim()
  if (!raw) {
    prov.extra_headers = {}
    return true
  }
  try {
    const parsed = JSON.parse(raw)
    if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) {
      prov.extra_headers = parsed
      return true
    }
    message.error('自定义请求头必须是合法 JSON 对象')
    return false
  }
  catch {
    message.error('自定义请求头 JSON 格式错误')
    return false
  }
}

async function handleFetchModels() {
  const prov = selectedProvider.value
  if (!prov)
    return
  if (!applyExtraHeadersIfValid())
    return
  fetchingModels.value = true
  try {
    const remoteModels = await fetchLlmProviderModels(prov)
    if (!remoteModels.length) {
      message.warning('接口返回成功，但未获取到模型列表')
      return
    }
    const merged = Array.from(new Set([...prov.models, ...remoteModels]))
    prov.models = merged
    if (!prov.default_model && merged.length) {
      prov.default_model = merged[0]
    }
    message.success(`已拉取 ${remoteModels.length} 个模型`)
  }
  catch (err: any) {
    message.error(err?.response?.data?.detail || err?.message || '拉取模型列表失败，请检查 Base URL 与 API Key')
  }
  finally {
    fetchingModels.value = false
  }
}

async function handleTestProvider() {
  const prov = selectedProvider.value
  if (!prov)
    return
  if (!applyExtraHeadersIfValid())
    return
  testing.value = true
  testResult.value = null
  try {
    const res = await testLlmProvider(prov, prov.default_model)
    testResult.value = res
    if (res.ok) {
      message.success(`连通性测试通过（${res.latency_ms} ms）`)
    }
    else {
      message.error(`测试失败：${res.error || '未知错误'}`)
    }
  }
  catch (err: any) {
    testResult.value = { ok: false, error: err?.message || '请求异常' }
    message.error('连通性测试请求失败')
  }
  finally {
    testing.value = false
  }
}

function handleSceneProviderChange(sceneKey: 'default' | 'smart_component' | 'vision' | 'decision', providerId: string) {
  const prov = config.value.providers.find(p => p.id === providerId)
  config.value.scene_routing[sceneKey] = {
    provider_id: providerId || '',
    model: prov?.default_model || prov?.models?.[0] || '',
  }
}

function handleAddFallbackItem() {
  if (!newFallbackProviderId.value || !newFallbackModel.value) {
    message.warning('请先选择备用供应商和具体模型')
    return
  }
  const exists = config.value.failover.fallback_chain.some(
    item => item.provider_id === newFallbackProviderId.value && item.model === newFallbackModel.value,
  )
  if (exists) {
    message.info('该备用模型已在切换链中')
    return
  }
  config.value.failover.fallback_chain.push({
    provider_id: newFallbackProviderId.value,
    model: newFallbackModel.value,
  })
}

function moveFallbackItem(index: number, delta: number) {
  const arr = config.value.failover.fallback_chain
  const target = index + delta
  if (target < 0 || target >= arr.length)
    return
  const [item] = arr.splice(index, 1)
  arr.splice(target, 0, item)
}

function removeFallbackItem(index: number) {
  config.value.failover.fallback_chain.splice(index, 1)
}

async function handleSaveAll() {
  if (!applyExtraHeadersIfValid())
    return
  saving.value = true
  try {
    await saveLlmHubConfig(config.value)
    message.success('AI 大模型配置已保存，AI 组件与智能组件将立即生效')
  }
  catch {
    message.error('保存 AI 大模型配置失败')
  }
  finally {
    saving.value = false
  }
}

onMounted(() => {
  loadConfig()
})
</script>

<template>
  <div class="ai-model-config flex flex-col gap-3 p-2">
    <div class="flex items-center justify-between">
      <div>
        <div class="text-base font-semibold">
          AI 大模型配置中心
        </div>
        <div class="text-xs text-gray-500">
          统一管理多供应商、多协议、场景路由与故障自动切换，供智能组件与所有 AI 组件共用
        </div>
      </div>
      <div class="flex items-center gap-3">
        <div class="flex items-center gap-1.5 text-xs">
          <span>启用自定义模型</span>
          <a-switch v-model:checked="config.enabled" size="small" />
        </div>
        <a-button type="primary" size="small" :loading="saving" @click="handleSaveAll">
          保存配置
        </a-button>
      </div>
    </div>

    <a-tabs v-model:activeKey="activeTab" size="small">
      <!-- Tab 1: 供应商与模型 -->
      <a-tab-pane key="providers" tab="供应商与模型">
        <div class="flex gap-3 min-h-[340px]">
          <!-- 左侧供应商列表 -->
          <div class="w-[210px] shrink-0 flex flex-col gap-2 border-r border-gray-200 dark:border-gray-700 pr-3">
            <div class="flex gap-1">
              <a-select
                v-model:value="selectedPresetKey"
                size="small"
                class="flex-1"
                placeholder="选择预设"
              >
                <a-select-option v-for="p in presets" :key="p.preset" :value="p.preset">
                  {{ p.name }}
                </a-select-option>
              </a-select>
              <a-button size="small" type="primary" @click="handleAddProviderFromPreset">
                <PlusOutlined />
              </a-button>
            </div>

            <div v-if="config.providers.length === 0" class="text-xs text-gray-400 py-6 text-center">
              暂无供应商，请在上方选择预设并点击 + 添加
            </div>

            <div class="flex flex-col gap-1.5 overflow-y-auto max-h-[295px]">
              <div
                v-for="item in config.providers"
                :key="item.id"
                class="flex items-center justify-between px-2 py-1.5 rounded cursor-pointer border text-xs transition-colors"
                :class="selectedProviderId === item.id
                  ? 'border-blue-500 bg-blue-50/70 dark:bg-blue-950/40'
                  : 'border-gray-200 dark:border-gray-700 hover:border-blue-300'"
                @click="selectProvider(item.id)"
              >
                <div class="flex flex-col min-w-0 flex-1 pr-1">
                  <span class="font-medium truncate">{{ item.name }}</span>
                  <span class="text-[11px] text-gray-400 truncate">{{ item.protocol }} · {{ item.default_model || '未选模型' }}</span>
                </div>
                <div class="flex items-center gap-1" @click.stop>
                  <a-switch v-model:checked="item.enabled" size="small" />
                  <a-popconfirm title="确定删除该供应商？" @confirm="handleDeleteProvider(item.id)">
                    <a-button size="small" type="text" danger class="!px-1">
                      <DeleteOutlined />
                    </a-button>
                  </a-popconfirm>
                </div>
              </div>
            </div>
          </div>

          <!-- 右侧供应商详情 -->
          <div class="flex-1 min-w-0">
            <div v-if="!selectedProvider" class="text-xs text-gray-400 py-12 text-center">
              请在左侧选择或添加一个 AI 模型供应商
            </div>

            <div v-else class="flex flex-col gap-2.5 text-xs">
              <div class="grid grid-cols-2 gap-2">
                <div>
                  <div class="mb-1 text-gray-500">
                    供应商名称
                  </div>
                  <a-input v-model:value="selectedProvider.name" size="small" placeholder="例如 DeepSeek / 公司内网网关" />
                </div>
                <div>
                  <div class="mb-1 text-gray-500">
                    接口协议
                  </div>
                  <a-select v-model:value="selectedProvider.protocol" size="small" class="w-full">
                    <a-select-option v-for="proto in protocols" :key="proto.value" :value="proto.value">
                      {{ proto.label }}
                    </a-select-option>
                  </a-select>
                </div>
              </div>

              <div>
                <div class="mb-1 text-gray-500">
                  API Base URL
                </div>
                <a-input v-model:value="selectedProvider.base_url" size="small" placeholder="填写模型服务接口 Base URL" />
              </div>

              <div class="grid grid-cols-2 gap-2">
                <div>
                  <div class="mb-1 text-gray-500">
                    API Key {{ selectedProvider.protocol === 'ollama' ? '（Ollama 本地可留空）' : '' }}
                  </div>
                  <a-input-password v-model:value="selectedProvider.api_key" size="small" placeholder="sk-..." />
                </div>
                <div v-if="selectedProvider.protocol === 'azure'">
                  <div class="mb-1 text-gray-500">
                    Azure API Version
                  </div>
                  <a-input v-model:value="selectedProvider.api_version" size="small" placeholder="2024-10-21" />
                </div>
                <div v-else>
                  <div class="mb-1 text-gray-500">
                    默认模型
                  </div>
                  <a-select
                    v-model:value="selectedProvider.default_model"
                    size="small"
                    class="w-full"
                    show-search
                    placeholder="选择默认模型"
                  >
                    <a-select-option v-for="m in selectedProvider.models" :key="m" :value="m">
                      {{ m }}
                    </a-select-option>
                  </a-select>
                </div>
              </div>

              <div>
                <div class="flex items-center justify-between mb-1">
                  <span class="text-gray-500">模型列表（{{ selectedProvider.models.length }}）</span>
                  <div class="flex gap-1.5">
                    <a-button size="small" :loading="fetchingModels" @click="handleFetchModels">
                      <ReloadOutlined /> 拉取模型
                    </a-button>
                    <a-button size="small" type="primary" ghost :loading="testing" @click="handleTestProvider">
                      <ThunderboltOutlined /> 测试连通性
                    </a-button>
                  </div>
                </div>
                <div class="flex gap-1.5 mb-1.5">
                  <a-input
                    v-model:value="customModelInput"
                    size="small"
                    placeholder="手动输入模型 ID（回车或点击添加）"
                    @press-enter="handleAddCustomModel"
                  />
                  <a-button size="small" @click="handleAddCustomModel">
                    添加
                  </a-button>
                </div>
                <div class="flex flex-wrap gap-1 max-h-[68px] overflow-y-auto p-1.5 rounded bg-gray-50 dark:bg-gray-900 border border-gray-200 dark:border-gray-700">
                  <a-tag
                    v-for="m in selectedProvider.models"
                    :key="m"
                    closable
                    :color="selectedProvider.default_model === m ? 'blue' : 'default'"
                    class="cursor-pointer !mr-0"
                    @click="selectedProvider.default_model = m"
                    @close="handleRemoveModel(m)"
                  >
                    {{ m }}
                  </a-tag>
                </div>
              </div>

              <div v-if="testResult" class="rounded px-2.5 py-1.5 text-xs flex items-center gap-2" :class="testResult.ok ? 'bg-green-50 text-green-700 dark:bg-green-950/40 dark:text-green-300' : 'bg-red-50 text-red-700 dark:bg-red-950/40 dark:text-red-300'">
                <CheckCircleOutlined v-if="testResult.ok" />
                <CloseCircleOutlined v-else />
                <span v-if="testResult.ok">
                  连接成功 · {{ testResult.model }} · {{ testResult.latency_ms }} ms · 回复：{{ testResult.reply_preview }}
                </span>
                <span v-else class="break-all">
                  连接失败（{{ testResult.latency_ms ?? 0 }} ms）：{{ testResult.error }}
                </span>
              </div>

              <a-collapse ghost size="small">
                <a-collapse-panel key="adv" header="高级参数（超时、Temperature、Max Tokens、代理、自定义请求头）">
                  <div class="grid grid-cols-3 gap-2 mb-2">
                    <div>
                      <div class="mb-1 text-gray-500">
                        超时时间（秒）
                      </div>
                      <a-input-number v-model:value="selectedProvider.timeout_seconds" size="small" :min="5" :max="300" class="w-full" />
                    </div>
                    <div>
                      <div class="mb-1 text-gray-500">
                        Temperature
                      </div>
                      <a-input-number v-model:value="selectedProvider.temperature" size="small" :min="0" :max="2" :step="0.1" class="w-full" />
                    </div>
                    <div>
                      <div class="mb-1 text-gray-500">
                        Max Tokens（0=默认）
                      </div>
                      <a-input-number v-model:value="selectedProvider.max_tokens" size="small" :min="0" :max="128000" :step="256" class="w-full" />
                    </div>
                  </div>
                  <div class="mb-2">
                    <div class="mb-1 text-gray-500">
                      HTTP/HTTPS 代理（可选）
                    </div>
                    <a-input v-model:value="selectedProvider.proxy_url" size="small" placeholder="留空则直连，支持本地代理端口" />
                  </div>
                  <div>
                    <div class="mb-1 text-gray-500">
                      自定义请求头（JSON 对象）
                    </div>
                    <a-textarea v-model:value="extraHeadersText" :rows="2" size="small" placeholder="{&quot;X-Custom-Header&quot;: &quot;value&quot;}" />
                  </div>
                </a-collapse-panel>
              </a-collapse>
            </div>
          </div>
        </div>
      </a-tab-pane>

      <!-- Tab 2: 场景路由 -->
      <a-tab-pane key="routing" tab="场景路由">
        <div class="flex flex-col gap-3 text-xs">
          <div class="text-gray-500">
            为不同 RPA 能力指定最合适的模型；未单独配置的场景会自动回退到「默认通用模型」。
          </div>
          <div
            v-for="scene in sceneDefs"
            :key="scene.key"
            class="rounded border border-gray-200 dark:border-gray-700 p-3 flex items-center justify-between gap-3"
          >
            <div class="min-w-0 flex-1">
              <div class="font-medium text-sm">
                {{ scene.title }}
              </div>
              <div class="text-gray-400">
                {{ scene.desc }}
              </div>
            </div>
            <div class="flex items-center gap-2 shrink-0">
              <a-select
                :value="config.scene_routing[scene.key].provider_id || undefined"
                size="small"
                class="w-[155px]"
                allow-clear
                placeholder="跟随默认"
                @change="(val: string) => handleSceneProviderChange(scene.key, val)"
              >
                <a-select-option v-for="p in enabledProviders" :key="p.id" :value="p.id">
                  {{ p.name }}
                </a-select-option>
              </a-select>
              <a-select
                v-model:value="config.scene_routing[scene.key].model"
                size="small"
                class="w-[180px]"
                allow-clear
                show-search
                placeholder="选择模型"
                :disabled="!config.scene_routing[scene.key].provider_id"
              >
                <a-select-option
                  v-for="m in getProviderModels(config.scene_routing[scene.key].provider_id)"
                  :key="m"
                  :value="m"
                >
                  {{ m }}
                </a-select-option>
              </a-select>
            </div>
          </div>
        </div>
      </a-tab-pane>

      <!-- Tab 3: 故障自动切换 -->
      <a-tab-pane key="failover" tab="故障自动切换">
        <div class="flex flex-col gap-3 text-xs">
          <div class="rounded border border-gray-200 dark:border-gray-700 p-3 flex flex-col gap-2.5">
            <div class="flex items-center justify-between">
              <div>
                <div class="font-medium text-sm">
                  模型不可用时自动切换（Failover）
                </div>
                <div class="text-gray-400">
                  当主模型出现超时、429 限流、5xx 服务端异常或网络断开时，自动按顺序切换至下方备用模型
                </div>
              </div>
              <a-switch v-model:checked="config.failover.enabled" size="small" />
            </div>

            <div class="grid grid-cols-2 gap-3 pt-1">
              <div>
                <div class="mb-1 text-gray-500">
                  单模型失败重试次数
                </div>
                <a-input-number v-model:value="config.failover.max_retries_per_model" size="small" :min="0" :max="5" class="w-full" />
              </div>
              <div>
                <div class="mb-1 text-gray-500">
                  故障熔断冷却时间（秒，冷却期内自动跳过）
                </div>
                <a-input-number v-model:value="config.failover.cooldown_seconds" size="small" :min="0" :max="3600" class="w-full" />
              </div>
            </div>
          </div>

          <div class="rounded border border-gray-200 dark:border-gray-700 p-3 flex flex-col gap-2">
            <div class="font-medium">
              备用模型优先级链（按从上到下顺序依次切换）
            </div>
            <div class="flex gap-2">
              <a-select
                v-model:value="newFallbackProviderId"
                size="small"
                class="w-[180px]"
                placeholder="选择备用供应商"
                @change="() => { newFallbackModel = getProviderModels(newFallbackProviderId)[0] || '' }"
              >
                <a-select-option v-for="p in enabledProviders" :key="p.id" :value="p.id">
                  {{ p.name }}
                </a-select-option>
              </a-select>
              <a-select
                v-model:value="newFallbackModel"
                size="small"
                class="flex-1"
                show-search
                placeholder="选择备用模型"
                :disabled="!newFallbackProviderId"
              >
                <a-select-option v-for="m in getProviderModels(newFallbackProviderId)" :key="m" :value="m">
                  {{ m }}
                </a-select-option>
              </a-select>
              <a-button size="small" type="primary" @click="handleAddFallbackItem">
                <PlusOutlined /> 加入切换链
              </a-button>
            </div>

            <div v-if="config.failover.fallback_chain.length === 0" class="text-gray-400 py-4 text-center">
              暂无备用模型；添加后主模型故障时将自动无缝切换
            </div>

            <div class="flex flex-col gap-1.5">
              <div
                v-for="(item, idx) in config.failover.fallback_chain"
                :key="`${item.provider_id}-${item.model}`"
                class="flex items-center justify-between px-2.5 py-1.5 rounded bg-gray-50 dark:bg-gray-900 border border-gray-200 dark:border-gray-700"
              >
                <div class="flex items-center gap-2">
                  <a-tag color="blue" class="!mr-0">
                    备用 #{{ idx + 1 }}
                  </a-tag>
                  <span class="font-medium">{{ getProviderName(item.provider_id) }}</span>
                  <span class="text-gray-400">/</span>
                  <code>{{ item.model }}</code>
                </div>
                <div class="flex items-center gap-1">
                  <a-button size="small" type="text" :disabled="idx === 0" @click="moveFallbackItem(idx, -1)">
                    <ArrowUpOutlined />
                  </a-button>
                  <a-button size="small" type="text" :disabled="idx === config.failover.fallback_chain.length - 1" @click="moveFallbackItem(idx, 1)">
                    <ArrowDownOutlined />
                  </a-button>
                  <a-button size="small" type="text" danger @click="removeFallbackItem(idx)">
                    <DeleteOutlined />
                  </a-button>
                </div>
              </div>
            </div>
          </div>
        </div>
      </a-tab-pane>
    </a-tabs>
  </div>
</template>
