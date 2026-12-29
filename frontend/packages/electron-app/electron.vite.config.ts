import { resolve } from 'node:path'
import { defineConfig } from 'electron-vite'
import { build as esbuild } from 'esbuild'

export default defineConfig({
  main: {
    define: {
      __BUILD_MODE__: JSON.stringify(process.env.BUILD_MODE || 'dev'),
    },
  },
  preload: {
    plugins: [
      {
        name: 'build-applet-preload-standalone',
        async closeBundle() {
          // Build appletPreload.ts as an independent single-file CJS bundle so Electron's
          // sandboxed preload loader never encounters shared ./chunks/*.js requires.
          await esbuild({
            entryPoints: [resolve(__dirname, 'src/preload/appletPreload.ts')],
            outfile: resolve(__dirname, 'out/preload/appletPreload.js'),
            bundle: true,
            platform: 'node',
            format: 'cjs',
            external: ['electron'],
          })
        },
      },
    ],
    build: {
      rollupOptions: {
        external: ['electron'],
        input: {
          index: resolve(__dirname, 'src/preload/index.ts'),
        },
        output: {
          format: 'cjs',
          entryFileNames: '[name].js',
        },
      },
    },
  },
})
