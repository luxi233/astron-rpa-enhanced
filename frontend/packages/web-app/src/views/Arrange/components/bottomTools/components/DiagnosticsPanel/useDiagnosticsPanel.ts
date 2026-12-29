import { markRaw } from 'vue'

import type { TabConfig } from '../../types.ts'

import DiagnosticsPanel from './DiagnosticsPanel.vue'

export function useDiagnosticsPanel(): TabConfig {
  return {
    text: '失败诊断',
    key: 'diagnosticsPanel',
    icon: 'bottom-menu-log-manage',
    component: markRaw(DiagnosticsPanel),
  }
}
