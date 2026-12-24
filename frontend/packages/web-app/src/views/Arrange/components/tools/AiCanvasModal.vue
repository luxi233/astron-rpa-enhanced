<script setup lang="ts">
import { message } from 'ant-design-vue'
import { ref, watch } from 'vue'

import http from '@/api/http'
import { type AiCanvasPatchOp, useAiCanvasBridge } from '@/views/Arrange/utils/aiCanvasPatch'

const open = defineModel<boolean>('open', { default: false })
const bridge = useAiCanvasBridge()

const loading = ref(false)
const agentSessionId = ref('')
const agentPrompt = ref('')
const agentReplies = ref<{ role: string, content: string }[]>([])
const semanticsJson = ref('')
const patchJson = ref('[\n  {\n    "action": "add",\n    "atomic_id": "ColorVision.pick_pixel_color",\n    "alias": "采样指定坐标颜色"\n  }\n]')

async function refreshSemantics() {
  loading.value = true
  try {
    const res = await bridge.inspectLiveCanvas()
    semanticsJson.value = res ? JSON.stringify(res, null, 2) : '本地 MCP 画布服务未连接'
  }
  catch {
    semanticsJson.value = '提取画布语义失败，请确认本地 scheduler/mcp 服务已启动'
  }
  finally {
    loading.value = false
  }
}

async function copySemantics() {
  try {
    await navigator.clipboard.writeText(semanticsJson.value)
    message.success('已复制压缩画布语义 JSON')
  }
  catch {
    message.warning('复制失败')
  }
}

async function handleSendAgentChat() {
  const text = agentPrompt.value.trim()
  if (!text)
    return
  loading.value = true
  agentReplies.value.push({ role: 'user', content: text })
  agentPrompt.value = ''
  try {
    const res: any = await http.post('/scheduler/local-api/v1/agent/chat', {
      session_id: agentSessionId.value || undefined,
      message: text,
    })
    const payload = res?.data ?? res
    if (payload?.session_id) {
      agentSessionId.value = payload.session_id
    }
    agentReplies.value.push({ role: 'assistant', content: payload?.reply || '已完成处理' })
  }
  catch {
    agentReplies.value.push({ role: 'assistant', content: '内置 Agent 网关未就绪，请检查本地服务状态' })
  }
  finally {
    loading.value = false
  }
}

async function handleApplyPatch() {
  let ops: AiCanvasPatchOp[]
  try {
    ops = JSON.parse(patchJson.value)
    if (!Array.isArray(ops)) {
      message.warning('补丁内容必须是 JSON 数组')
      return
    }
  }
  catch {
    message.error('补丁 JSON 格式错误')
    return
  }

  loading.value = true
  try {
    const res = await bridge.patchLiveCanvas(ops)
    if (!res) {
      message.warning('应用补丁失败，请检查本地 MCP 服务或原子名称')
      return
    }
    semanticsJson.value = JSON.stringify(res.semantics, null, 2)
    message.success(`已原子应用 ${res.applied_count} 条画布补丁`)
  }
  catch {
    message.error('应用画布补丁失败')
  }
  finally {
    loading.value = false
  }
}

watch(open, (visible) => {
  if (visible) {
    refreshSemantics()
  }
})
</script>

<template>
  <a-modal
    v-model:open="open"
    title="AI 画布语义与 MCP 热补丁"
    width="720px"
    :footer="null"
  >
    <div class="flex flex-col gap-3 text-xs">
      <div class="flex items-center justify-between">
        <span class="font-medium">当前画布紧凑语义（供 AI Agent / OpenCode 消费）</span>
        <div class="flex gap-2">
          <a-button size="small" :loading="loading" @click="refreshSemantics">
            刷新语义
          </a-button>
          <a-button size="small" @click="copySemantics">
            复制语义
          </a-button>
        </div>
      </div>
      <a-textarea v-model:value="semanticsJson" :rows="7" readonly class="font-mono text-xs" />

      <div class="flex items-center justify-between mt-1">
        <span class="font-medium">AI 画布补丁操作（add / update / delete / move / toggle）</span>
        <a-button size="small" type="primary" :loading="loading" @click="handleApplyPatch">
          校验并应用到画布
        </a-button>
      </div>
      <a-textarea v-model:value="patchJson" :rows="7" class="font-mono text-xs" />

      <div class="border-t border-gray-200 dark:border-gray-700 pt-2 mt-1 flex flex-col gap-2">
        <div class="font-medium">
          内置本地 AI Agent 对话（直连 24 个 MCP 工具）
        </div>
        <div v-if="agentReplies.length > 0" class="max-h-32 overflow-auto rounded bg-gray-50 dark:bg-gray-900 p-2 flex flex-col gap-1">
          <div v-for="(m, idx) in agentReplies" :key="idx">
            <strong>{{ m.role === 'user' ? '你' : 'Agent' }}：</strong>{{ m.content }}
          </div>
        </div>
        <div class="flex gap-2">
          <a-input
            v-model:value="agentPrompt"
            size="small"
            placeholder="输入如：诊断 / 列出流程 / 搜索 飞书 / 运行 <flow_id>"
            @press-enter="handleSendAgentChat"
          />
          <a-button size="small" type="primary" :loading="loading" @click="handleSendAgentChat">
            发送
          </a-button>
        </div>
      </div>
    </div>
  </a-modal>
</template>
