<script setup lang="ts">
import { NiceModal } from '@rpa/components'
import { message } from 'ant-design-vue'
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import type { LocalFlowSummary } from '@/api/localApi'
import { listLocalFlows, runLocalFlow } from '@/api/localApi'
import { SettingCenterModal } from '@/components/SettingCenterModal'
import {
  APPLICATIONMARKET,
  ARRANGE,
  EDITORPAGE,
  EXCUTELIST,
  PROJECTCREATED,
  ROBOTLIST,
  TASKLIST,
} from '@/constants/menu'

interface CommandAction {
  id: string
  group: string
  title: string
  subtitle: string
  keywords: string
  badge?: string
  run: () => void | Promise<void>
}

const route = useRoute()
const router = useRouter()

const open = ref(false)
const query = ref('')
const activeIdx = ref(0)
const inputRef = ref<HTMLInputElement | null>(null)
const localFlows = ref<LocalFlowSummary[]>([])

const isInStudio = computed(() =>
  route.matched.some(m => m.name === ARRANGE || m.name === EDITORPAGE),
)

function emitStudioAction(action: string, payload?: Record<string, any>) {
  window.dispatchEvent(new CustomEvent('astron:studio-action', { detail: { action, payload } }))
}

const allCommands = computed<CommandAction[]>(() => {
  const studioCmds: CommandAction[] = isInStudio.value
    ? [
        {
          id: 'studio-ai-canvas',
          group: '编排器快捷操作',
          title: '打开 AI 画布',
          subtitle: '自然语言对话生成或重构当前流程步骤',
          keywords: 'ai canvas huabu 画布 生成',
          badge: 'AI',
          run: () => emitStudioAction('open-ai-canvas'),
        },
        {
          id: 'studio-ai-wizard',
          group: '编排器快捷操作',
          title: '打开 AI 向导',
          subtitle: '引导式生成完整端到端 RPA 工程',
          keywords: 'ai wizard xiangdao 向导 引导',
          badge: 'AI',
          run: () => emitStudioAction('open-ai-wizard'),
        },
        {
          id: 'studio-triggers',
          group: '编排器快捷操作',
          title: '触发与调度中心',
          subtitle: '配置热键、Webhook、文件/邮件监听与画中画',
          keywords: 'trigger schedule hotkey webhook pip 触发 调度 热键',
          run: () => emitStudioAction('open-toolbox', { tab: 'trigger_pip' }),
        },
        {
          id: 'studio-ops',
          group: '编排器快捷操作',
          title: '轻应用与运维中心',
          subtitle: '运行历史、审批、队列、环境变量与依赖体检',
          keywords: 'ops history queue asset 轻应用 运维 历史',
          run: () => emitStudioAction('open-toolbox', { tab: 'ops_history' }),
        },
        {
          id: 'studio-export-exe',
          group: '编排器快捷操作',
          title: '导出独立单文件 EXE',
          subtitle: '将当前自动化流程打包为免环境单文件可执行程序',
          keywords: 'export exe package build 导出 打包',
          badge: 'EXE',
          run: () => emitStudioAction('open-export-exe'),
        },
        {
          id: 'studio-databook',
          group: '编排器底部调试',
          title: '切换至实时数据表 (DataBook)',
          subtitle: '展开底部调试栏查看/编辑多 Sheet 实时数据',
          keywords: 'databook sheet table 数据表 实时',
          run: () => emitStudioAction('switch-bottom-tab', { key: 'databookPanel' }),
        },
        {
          id: 'studio-diagnostics',
          group: '编排器底部调试',
          title: '切换至失败诊断与 AI 修复',
          subtitle: '查看脱敏异常现场、中文归因与一键闭环修复建议',
          keywords: 'diagnostics error repair 失败 诊断 报错 修复',
          run: () => emitStudioAction('switch-bottom-tab', { key: 'diagnosticsPanel' }),
        },
      ]
    : []

  const navCmds: CommandAction[] = [
    {
      id: 'nav-projects',
      group: '工作台导航',
      title: '设计器 · 我创建的工程',
      subtitle: '浏览、新建与编辑自动化流程工程',
      keywords: 'designer project studio 设计器 工程 首页',
      run: () => { router.push({ name: PROJECTCREATED }) },
    },
    {
      id: 'nav-robots',
      group: '工作台导航',
      title: '运行端 · 我的机器人应用',
      subtitle: '支持专业列表与极简 Assistant 卡片一键运行模式',
      keywords: 'robot actuator assistant 运行端 机器人 卡片 极简',
      run: () => { router.push({ name: ROBOTLIST }) },
    },
    {
      id: 'nav-tasks',
      group: '工作台导航',
      title: '计划任务管理',
      subtitle: '查看与管理定时调度任务',
      keywords: 'task cron schedule 计划任务 定时',
      run: () => { router.push({ name: TASKLIST }) },
    },
    {
      id: 'nav-records',
      group: '工作台导航',
      title: '执行记录与日志',
      subtitle: '追溯历史运行结果与耗时明细',
      keywords: 'record history log 执行记录 历史',
      run: () => { router.push({ name: EXCUTELIST }) },
    },
    {
      id: 'nav-market',
      group: '工作台导航',
      title: '应用市场',
      subtitle: '获取团队共享或官方自动化模板',
      keywords: 'market store template 市场 模板',
      run: () => { router.push({ name: APPLICATIONMARKET }) },
    },
    {
      id: 'nav-settings',
      group: '系统设置',
      title: '打开设置中心',
      subtitle: '主题外观、快捷键、代理与插件扩展配置',
      keywords: 'setting config theme dark light 设置 主题',
      run: () => { NiceModal.show(SettingCenterModal) },
    },
  ]

  const flowCmds: CommandAction[] = localFlows.value.slice(0, 12).map(fl => ({
    id: `flow-${fl.id}`,
    group: '一键启动本地流程',
    title: `运行：${fl.name || fl.id}`,
    subtitle: fl.description || `ID: ${fl.id}`,
    keywords: `run flow ${fl.name} ${fl.id} ${fl.description || ''}`,
    badge: '运行',
    run: async () => {
      try {
        await runLocalFlow({ flow_id: fl.id, wait: false })
        message.success(`已启动流程：${fl.name || fl.id}`)
      }
      catch (e: any) {
        message.error(e?.response?.data?.detail || `启动 ${fl.name || fl.id} 失败`)
      }
    },
  }))

  return [...studioCmds, ...navCmds, ...flowCmds]
})

const filteredCommands = computed(() => {
  const kw = query.value.trim().toLowerCase()
  if (!kw)
    return allCommands.value
  return allCommands.value.filter(cmd =>
    cmd.title.toLowerCase().includes(kw)
    || cmd.subtitle.toLowerCase().includes(kw)
    || cmd.group.toLowerCase().includes(kw)
    || cmd.keywords.toLowerCase().includes(kw),
  )
})

const groupedCommands = computed(() => {
  const groups: Array<{ name: string, items: Array<{ cmd: CommandAction, flatIndex: number }> }> = []
  const map = new Map<string, Array<{ cmd: CommandAction, flatIndex: number }>>()
  filteredCommands.value.forEach((cmd, flatIndex) => {
    let bucket = map.get(cmd.group)
    if (!bucket) {
      bucket = []
      map.set(cmd.group, bucket)
      groups.push({ name: cmd.group, items: bucket })
    }
    bucket.push({ cmd, flatIndex })
  })
  return groups
})

watch(filteredCommands, () => {
  activeIdx.value = 0
})

async function openPalette() {
  open.value = true
  query.value = ''
  activeIdx.value = 0
  await nextTick()
  inputRef.value?.focus()
  try {
    const res: any = await listLocalFlows()
    const list = res?.data?.flows ?? res?.flows ?? []
    if (Array.isArray(list))
      localFlows.value = list
  }
  catch {}
}

function closePalette() {
  open.value = false
}

async function executeCommand(cmd?: CommandAction) {
  if (!cmd)
    return
  closePalette()
  await cmd.run()
}

function onGlobalKeydown(e: KeyboardEvent) {
  if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
    e.preventDefault()
    if (open.value)
      closePalette()
    else
      openPalette()
    return
  }
  if (!open.value)
    return
  if (e.key === 'Escape') {
    e.preventDefault()
    closePalette()
  }
  else if (e.key === 'ArrowDown') {
    e.preventDefault()
    if (filteredCommands.value.length > 0)
      activeIdx.value = (activeIdx.value + 1) % filteredCommands.value.length
  }
  else if (e.key === 'ArrowUp') {
    e.preventDefault()
    if (filteredCommands.value.length > 0)
      activeIdx.value = (activeIdx.value - 1 + filteredCommands.value.length) % filteredCommands.value.length
  }
  else if (e.key === 'Enter') {
    e.preventDefault()
    executeCommand(filteredCommands.value[activeIdx.value])
  }
}

function onCustomOpen() {
  openPalette()
}

onMounted(() => {
  window.addEventListener('keydown', onGlobalKeydown)
  window.addEventListener('astron:open-command-palette', onCustomOpen)
})

onBeforeUnmount(() => {
  window.removeEventListener('keydown', onGlobalKeydown)
  window.removeEventListener('astron:open-command-palette', onCustomOpen)
})
</script>

<template>
  <Teleport to="body">
    <Transition name="cmd-fade">
      <div
        v-if="open"
        class="cmd-overlay fixed inset-0 z-[9999] flex items-start justify-center pt-[12vh] px-4"
        @click.self="closePalette"
      >
        <div class="cmd-dialog w-full max-w-[580px] rounded-2xl overflow-hidden flex flex-col">
          <div class="cmd-header flex items-center gap-2.5 px-4 py-3 border-b border-slate-200/80 dark:border-white/10">
            <span class="text-indigo-500 text-base select-none">⌘</span>
            <input
              ref="inputRef"
              v-model="query"
              type="text"
              class="flex-1 bg-transparent border-0 outline-none text-sm text-slate-900 dark:text-slate-100 placeholder:text-slate-400"
              placeholder="输入指令、页面名或流程名称，例如：数据表 / 诊断 / 导出 EXE..."
            >
            <kbd class="cmd-kbd">ESC</kbd>
          </div>

          <div class="cmd-list max-h-[54vh] overflow-y-auto py-2 px-2">
            <div v-if="groupedCommands.length === 0" class="py-10 text-center text-xs text-slate-400">
              未找到匹配的快捷指令
            </div>
            <template v-for="group in groupedCommands" :key="group.name">
              <div class="px-2.5 pt-2 pb-1 text-[11px] font-semibold tracking-wide text-slate-400 dark:text-slate-500">
                {{ group.name }}
              </div>
              <div
                v-for="entry in group.items"
                :key="entry.cmd.id"
                class="cmd-item flex items-center justify-between gap-3 px-3 py-2 rounded-xl cursor-pointer transition-colors"
                :class="activeIdx === entry.flatIndex ? 'cmd-item-active' : ''"
                @mouseenter="activeIdx = entry.flatIndex"
                @click="executeCommand(entry.cmd)"
              >
                <div class="min-w-0 flex-1">
                  <div class="text-[13px] font-medium text-slate-800 dark:text-slate-100 truncate">
                    {{ entry.cmd.title }}
                  </div>
                  <div class="text-[11px] text-slate-500 dark:text-slate-400 truncate mt-0.5">
                    {{ entry.cmd.subtitle }}
                  </div>
                </div>
                <span
                  v-if="entry.cmd.badge"
                  class="shrink-0 px-2 py-0.5 rounded-md text-[10px] font-semibold bg-indigo-500/12 text-indigo-600 dark:text-indigo-300"
                >
                  {{ entry.cmd.badge }}
                </span>
              </div>
            </template>
          </div>

          <div class="cmd-footer flex items-center justify-between px-4 py-2 text-[11px] text-slate-400 border-t border-slate-200/70 dark:border-white/10">
            <div class="flex items-center gap-3">
              <span><kbd class="cmd-kbd">↑↓</kbd> 选择</span>
              <span><kbd class="cmd-kbd">↵</kbd> 执行</span>
            </div>
            <span>星辰 RPA 快捷命令面板</span>
          </div>
        </div>
      </div>
    </Transition>
  </Teleport>
</template>

<style lang="scss" scoped>
.cmd-overlay {
  background: rgba(15, 23, 42, 0.36);
  backdrop-filter: blur(6px);
  -webkit-app-region: no-drag;
}

.cmd-dialog {
  background: rgba(255, 255, 255, 0.96);
  border: 1px solid rgba(15, 23, 42, 0.1);
  box-shadow: 0 24px 64px -16px rgba(15, 23, 42, 0.34), 0 0 0 1px rgba(255, 255, 255, 0.6) inset;
}

:global(.dark) .cmd-dialog {
  background: rgba(24, 26, 34, 0.96);
  border-color: rgba(255, 255, 255, 0.12);
  box-shadow: 0 28px 70px -16px rgba(0, 0, 0, 0.72), 0 1px 0 rgba(255, 255, 255, 0.08) inset;
}

.cmd-item-active {
  background: rgba(79, 75, 255, 0.1);
}

:global(.dark) .cmd-item-active {
  background: rgba(99, 102, 241, 0.2);
}

.cmd-kbd {
  display: inline-flex;
  align-items: center;
  padding: 1px 5px;
  border-radius: 5px;
  font-size: 10px;
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  background: rgba(15, 23, 42, 0.06);
  border: 1px solid rgba(15, 23, 42, 0.12);
  color: #64748b;
}

:global(.dark) .cmd-kbd {
  background: rgba(255, 255, 255, 0.08);
  border-color: rgba(255, 255, 255, 0.14);
  color: #94a3b8;
}

.cmd-fade-enter-active,
.cmd-fade-leave-active {
  transition: opacity 0.16s ease;
  .cmd-dialog {
    transition: transform 0.18s cubic-bezier(0.22, 1, 0.36, 1), opacity 0.16s ease;
  }
}
.cmd-fade-enter-from,
.cmd-fade-leave-to {
  opacity: 0;
  .cmd-dialog {
    transform: translateY(-8px) scale(0.98);
    opacity: 0;
  }
}
</style>
