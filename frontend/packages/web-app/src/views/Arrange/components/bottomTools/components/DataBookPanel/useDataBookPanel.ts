import { markRaw } from 'vue'

import type { TabConfig } from '../../types.ts'

import DataBookPanel from './DataBookPanel.vue'

export function useDataBookPanel(): TabConfig {
  return {
    text: '实时数据表',
    key: 'databookPanel',
    icon: 'sheet',
    component: markRaw(DataBookPanel),
  }
}
