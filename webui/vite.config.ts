import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import path from 'path'

const localeChunks: Record<string, string> = {
  'locale-zh': '/src/i18n/locales/zh-CN/',
  'locale-zh-tw': '/src/i18n/locales/zh-TW/',
  'locale-en': '/src/i18n/locales/en-US/',
  'locale-ja': '/src/i18n/locales/ja-JP/',
  'locale-ko': '/src/i18n/locales/ko-KR/',
}

const vendorChunks: Record<string, string[]> = {
  'vendor-react': [
    '/node_modules/react/',
    '/node_modules/react-dom/',
    '/node_modules/scheduler/',
    '/node_modules/use-sync-external-store/',
  ],
  'vendor-ui': [
    '/node_modules/@radix-ui/',
    '/node_modules/lucide-react/',
    '/node_modules/sonner/',
    '/node_modules/class-variance-authority/',
    '/node_modules/clsx/',
    '/node_modules/tailwind-merge/',
  ],
  'vendor-data': [
    '/node_modules/@tanstack/',
    '/node_modules/axios/',
    '/node_modules/zustand/',
  ],
  'vendor-i18n': [
    '/node_modules/i18next/',
    '/node_modules/i18next-browser-languagedetector/',
    '/node_modules/react-i18next/',
  ],
  'vendor-markdown': [
    '/node_modules/react-markdown/',
    '/node_modules/remark-gfm/',
    '/node_modules/micromark',
    '/node_modules/mdast-',
    '/node_modules/hast-',
    '/node_modules/unified/',
    '/node_modules/unist-',
    '/node_modules/remark-',
    '/node_modules/rehype-',
    '/node_modules/vfile',
  ],
  'vendor-opencc': ['/node_modules/opencc-js/'],
  'vendor-qrcode': ['/node_modules/qrcode/'],
  // epubjs 连同它自己的解析依赖单独成包，只在打开电子书阅读器时加载
  'vendor-ebook': [
    '/node_modules/epubjs/',
    '/node_modules/jszip/',
    '/node_modules/localforage/',
    '/node_modules/@xmldom/',
    '/node_modules/lie/',
    '/node_modules/immediate/',
    '/node_modules/path-webpack/',
  ],
  'vendor-pdf': ['/node_modules/pdfjs-dist/'],
  // 播放器内核：hls.js（m3u8）与 mpegts.js（HTTP-FLV）体积大且仅直播/播放页用
  'vendor-media': ['/node_modules/hls.js/', '/node_modules/mpegts.js/'],
}

function manualChunks(id: string) {
  const modulePath = id.replace(/\\/g, '/')
  for (const [chunk, prefix] of Object.entries(localeChunks)) {
    if (modulePath.includes(prefix)) return chunk
  }
  if (modulePath.includes('commonjsHelpers')) return 'vendor-react'
  if (!modulePath.includes('/node_modules/')) return
  for (const [chunk, prefixes] of Object.entries(vendorChunks)) {
    if (prefixes.some((prefix) => modulePath.includes(prefix))) return chunk
  }
  return 'vendor-misc'
}

export default defineConfig({
  plugins: [react()],
  resolve: {
    alias: {
      '@': path.resolve(__dirname, './src'),
    },
  },
  build: {
    outDir: '../server/api/webui',
    emptyOutDir: true,
    rollupOptions: {
      output: {
        manualChunks,
      },
    },
  },
  server: {
    port: Number(process.env.WEBUI_PORT) || 5173,
    proxy: {
      '/api': {
        target: process.env.API_PROXY_TARGET || 'http://localhost:8080',
        changeOrigin: true,
        ws: true,  // 启用 WebSocket 代理
      },
    },
  },
})
