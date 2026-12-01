import { X } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { readPopoutPlayerParams } from '@/lib/popoutPlayer'

/**
 * 独立播放器窗口里渲染的页面：main.tsx 看到 ?popout=player 时走这里，
 * 绕开工作台外壳和登录门，只留一块视频，启动快、窗口里没有多余的东西。
 *
 * 窗口本身是 Electron 的 BrowserWindow，带 OS 标题栏 —— 跨屏移动由系统负责，
 * 这里不需要、也不该再做一套网页拖拽。
 */
export function PopoutPlayer() {
  const { t } = useTranslation('common')
  const { src, title, poster } = readPopoutPlayerParams()

  const close = () => {
    if (window.mediaPlayer?.close) void window.mediaPlayer.close()
    else window.close()
  }

  return (
    <div className="flex h-screen flex-col bg-app-bg text-ink">
      <header className="flex h-11 flex-none items-center gap-3 border-b border-line bg-app-surface px-4">
        <span className="min-w-0 truncate text-[13px] font-medium">
          {title || t('popout.title')}
        </span>
        <span className="ml-auto hidden min-w-0 truncate text-[11px] text-ink-faint lg:block">
          {t('popout.hint')}
        </span>
        <button
          type="button"
          onClick={close}
          className="ml-auto flex flex-none items-center gap-1 rounded-md border border-line px-2 py-1 text-[11px] text-ink-muted transition-colors hover:bg-app-surface-3 hover:text-ink lg:ml-0"
        >
          <X className="h-3 w-3" />
          {t('popout.close')}
        </button>
      </header>

      <main className="min-h-0 flex-1 bg-black">
        {src ? (
          <video
            className="h-full w-full bg-black object-contain"
            controls
            autoPlay
            playsInline
            preload="metadata"
            poster={poster || undefined}
            src={src}
          />
        ) : (
          <div className="flex h-full items-center justify-center px-6 text-center text-[12px] text-ink-muted">
            {t('popout.empty')}
          </div>
        )}
      </main>
    </div>
  )
}
