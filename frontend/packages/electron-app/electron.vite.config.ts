import { resolve } from 'node:path'
import { defineConfig } from 'electron-vite'

export default defineConfig({
  main: {
    define: {
      __BUILD_MODE__: JSON.stringify(process.env.BUILD_MODE || 'dev'),
    },
  },
  preload: {
    build: {
      rollupOptions: {
        input: {
          index: resolve(__dirname, 'src/preload/index.ts'),
          appletPreload: resolve(__dirname, 'src/preload/appletPreload.ts'),
        },
        output: {
          format: 'cjs',
          entryFileNames: '[name].js',
        },
      },
    },
  },
})
