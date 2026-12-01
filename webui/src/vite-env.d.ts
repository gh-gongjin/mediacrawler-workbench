/// <reference types="vite/client" />

/** 桌面壳 preload 注入的能力；浏览器里访问时这些字段不存在，前端要先做能力检测。 */
interface MediaPlayerBridge {
  open: (payload: { src: string; title?: string; poster?: string }) => Promise<{ ok: boolean; error?: string }>
  close: () => Promise<{ ok: boolean }>
}

interface Window {
  mediaPlayer?: MediaPlayerBridge
}
