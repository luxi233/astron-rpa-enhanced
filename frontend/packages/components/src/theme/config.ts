import * as darkTokens from '@rpa/shared/tokens/dark'
import * as lightTokens from '@rpa/shared/tokens/light'
import type { ConfigProvider } from 'ant-design-vue'
import { lowerFirst } from 'lodash-es'

import type { BasicColorMode } from './useTheme'

type ConfigProps = InstanceType<typeof ConfigProvider>['$props']

export function getAntdvTheme(theme: BasicColorMode): ConfigProps['theme'] {
  const isLight = theme === 'light'
  const tokens = (isLight ? lightTokens : darkTokens) as Record<string, unknown>

  // 用 lodash 将 tokens 所有的 key 首字母转成小写
  const lowerTokens = Object.keys(tokens).reduce((acc, key) => {
    acc[lowerFirst(key)] = tokens[key]
    return acc
  }, {} as Record<string, unknown>)

  const brandPrimary = isLight ? '#E53935' : '#F05252'
  const brandPrimaryHover = isLight ? '#EF4444' : '#F87171'
  const brandPrimaryActive = isLight ? '#C62828' : '#DC2626'
  const brandPrimaryBg = isLight ? 'rgba(229, 57, 53, 0.08)' : 'rgba(240, 82, 82, 0.16)'
  const brandPrimaryBorder = isLight ? 'rgba(229, 57, 53, 0.28)' : 'rgba(240, 82, 82, 0.36)'

  return {
    token: {
      ...lowerTokens,
      colorPrimary: brandPrimary,
      colorPrimaryHover: brandPrimaryHover,
      colorPrimaryActive: brandPrimaryActive,
      colorPrimaryBg: brandPrimaryBg,
      colorPrimaryBgHover: isLight ? 'rgba(229, 57, 53, 0.12)' : 'rgba(240, 82, 82, 0.22)',
      colorPrimaryBorder: brandPrimaryBorder,
      colorPrimaryBorderHover: brandPrimary,
      colorPrimaryText: brandPrimary,
      colorPrimaryTextHover: brandPrimaryHover,
      colorPrimaryTextActive: brandPrimaryActive,
      colorLink: brandPrimary,
      colorLinkHover: brandPrimaryHover,
      colorLinkActive: brandPrimaryActive,
      colorSuccess: '#16A34A',
      colorWarning: '#F59E0B',
      colorError: '#E53935',
      borderRadius: 6,
      borderRadiusSM: 5,
      borderRadiusLG: 10,
      colorBgLayout: isLight ? '#F4F5F7' : '#141519',
      colorBorder: isLight ? '#E5E7EB' : 'rgba(255,255,255,0.12)',
      colorBorderSecondary: isLight ? '#EEF0F4' : 'rgba(255,255,255,0.08)',
    },
    components: {
      Button: {
        borderRadius: 6,
        controlOutline: 'rgba(229, 57, 53, 0.22)',
      },
      Input: {
        colorBgContainer: isLight ? '#FFFFFF' : 'rgba(255,255,255,0.06)',
        colorText: isLight ? '#1F2329' : 'rgba(255,255,255,0.88)',
        lineWidth: 1,
        colorBorder: isLight ? '#E2E5EC' : 'rgba(255,255,255,0.12)',
        colorPrimaryHover: isLight ? '#CBD2DF' : 'rgba(255,255,255,0.24)',
        colorPrimary: brandPrimary,
        controlOutline: 'rgba(229, 57, 53, 0.14)',
      },
      InputNumber: {
        colorBgContainer: isLight ? '#FFFFFF' : 'rgba(255,255,255,0.06)',
        lineWidth: 1,
        colorBorder: isLight ? '#E2E5EC' : 'rgba(255,255,255,0.12)',
        colorPrimary: brandPrimary,
      },
      Select: {
        colorBgContainer: isLight ? '#FFFFFF' : 'rgba(255,255,255,0.06)',
        lineWidth: 1,
        colorBorder: isLight ? '#E2E5EC' : 'rgba(255,255,255,0.12)',
        colorPrimaryHover: isLight ? '#CBD2DF' : 'rgba(255,255,255,0.24)',
        colorPrimary: brandPrimary,
        controlItemBgActive: brandPrimaryBg,
      },
      DatePicker: {
        colorBgContainer: isLight ? '#FFFFFF' : 'rgba(255,255,255,0.06)',
        lineWidth: 1,
        colorBorder: isLight ? '#E2E5EC' : 'rgba(255,255,255,0.12)',
        colorLink: brandPrimary,
      },
      Tabs: {
        colorPrimary: brandPrimary,
        colorPrimaryHover: brandPrimaryHover,
        colorPrimaryActive: brandPrimaryActive,
      },
      Form: {
        colorTextHeading: isLight ? '#374151' : 'rgba(255,255,255,0.75)',
        fontSize: 12,
      },
      Segmented: {
        colorBgLayout: isLight ? '#EEF0F4' : 'rgba(255,255,255,0.06)',
        colorBgElevated: isLight ? '#FFFFFF' : 'rgba(255,255,255,0.14)',
        colorText: brandPrimary,
      },
    },
  }
}
