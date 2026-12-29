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

  const brandPrimary = isLight ? '#EF4B4B' : '#F26363'
  const brandPrimaryHover = isLight ? '#F46464' : '#F77B7B'
  const brandPrimaryActive = isLight ? '#DC3A3A' : '#E04848'
  const brandPrimaryBg = isLight ? 'rgba(239, 75, 75, 0.065)' : 'rgba(242, 99, 99, 0.15)'
  const brandPrimaryBorder = isLight ? 'rgba(239, 75, 75, 0.22)' : 'rgba(242, 99, 99, 0.32)'

  return {
    token: {
      ...lowerTokens,
      colorPrimary: brandPrimary,
      colorPrimaryHover: brandPrimaryHover,
      colorPrimaryActive: brandPrimaryActive,
      colorPrimaryBg: brandPrimaryBg,
      colorPrimaryBgHover: isLight ? 'rgba(239, 75, 75, 0.1)' : 'rgba(242, 99, 99, 0.2)',
      colorPrimaryBorder: brandPrimaryBorder,
      colorPrimaryBorderHover: brandPrimary,
      colorPrimaryText: brandPrimary,
      colorPrimaryTextHover: brandPrimaryHover,
      colorPrimaryTextActive: brandPrimaryActive,
      colorLink: brandPrimary,
      colorLinkHover: brandPrimaryHover,
      colorLinkActive: brandPrimaryActive,
      colorSuccess: '#10B981',
      colorWarning: '#F59E0B',
      colorError: '#EF4B4B',
      borderRadius: 7,
      borderRadiusSM: 5,
      borderRadiusLG: 10,
      colorBgLayout: isLight ? '#F5F6F8' : '#141519',
      colorBorder: isLight ? '#EAECEF' : 'rgba(255,255,255,0.1)',
      colorBorderSecondary: isLight ? '#F1F3F6' : 'rgba(255,255,255,0.06)',
    },
    components: {
      Button: {
        borderRadius: 7,
        controlOutline: 'rgba(239, 75, 75, 0.18)',
      },
      Input: {
        colorBgContainer: isLight ? '#F7F8FA' : 'rgba(255,255,255,0.06)',
        colorText: isLight ? '#1D2129' : 'rgba(255,255,255,0.88)',
        lineWidth: 1,
        colorBorder: isLight ? '#ECEEF2' : 'rgba(255,255,255,0.1)',
        colorPrimaryHover: isLight ? '#D9DEE7' : 'rgba(255,255,255,0.22)',
        colorPrimary: brandPrimary,
        controlOutline: 'rgba(239, 75, 75, 0.12)',
      },
      InputNumber: {
        colorBgContainer: isLight ? '#F7F8FA' : 'rgba(255,255,255,0.06)',
        lineWidth: 1,
        colorBorder: isLight ? '#ECEEF2' : 'rgba(255,255,255,0.1)',
        colorPrimary: brandPrimary,
      },
      Select: {
        colorBgContainer: isLight ? '#F7F8FA' : 'rgba(255,255,255,0.06)',
        lineWidth: 1,
        colorBorder: isLight ? '#ECEEF2' : 'rgba(255,255,255,0.1)',
        colorPrimaryHover: isLight ? '#D9DEE7' : 'rgba(255,255,255,0.22)',
        colorPrimary: brandPrimary,
        controlItemBgActive: brandPrimaryBg,
      },
      DatePicker: {
        colorBgContainer: isLight ? '#F7F8FA' : 'rgba(255,255,255,0.06)',
        lineWidth: 1,
        colorBorder: isLight ? '#ECEEF2' : 'rgba(255,255,255,0.1)',
        colorLink: brandPrimary,
      },
      Tabs: {
        colorPrimary: brandPrimary,
        colorPrimaryHover: brandPrimaryHover,
        colorPrimaryActive: brandPrimaryActive,
      },
      Form: {
        colorTextHeading: isLight ? '#4E5969' : 'rgba(255,255,255,0.75)',
        fontSize: 12,
      },
      Segmented: {
        colorBgLayout: isLight ? '#F0F2F5' : 'rgba(255,255,255,0.06)',
        colorBgElevated: isLight ? '#FFFFFF' : 'rgba(255,255,255,0.14)',
        colorText: '#1D2129',
      },
    },
  }
}
