import { useState } from 'react'
import { ExternalLink, Loader2 } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Button } from '@/components/ui/button'
import { canPopoutPlayer } from '@/lib/popoutPlayer'

type PopoutPlayerButtonProps = {
  src?: string | null
  title?: string
  poster?: string
  /** 独立窗口打开成功后暂停页内那条视频，避免两个播放器同时出声 */
  onOpened?: () => void
  /** 下载库那种 28px 高的紧凑按钮排 */
  compact?: boolean
}

/**
 * 「弹出为独立窗口」入口。桌面壳里才渲染，浏览器访问时自动隐藏。
 * 打开结果落在按钮自己的状态上（打开中 / 失败可重试），不弹提示条。
 */
export function PopoutPlayerButton({
  src,
  title,
  poster,
  onOpened,
  compact = false,
}: PopoutPlayerButtonProps) {
  const { t } = useTranslation('common')
  const [state, setState] = useState<'idle' | 'busy' | 'failed'>('idle')
  const bridge = canPopoutPlayer() ? window.mediaPlayer : undefined
  if (!bridge || !src) return null

  const open = async () => {
    setState('busy')
    try {
      const result = await bridge.open({ src, title, poster })
      if (result?.ok) {
        setState('idle')
        onOpened?.()
      } else {
        setState('failed')
      }
    } catch {
      setState('failed')
    }
  }

  return (
    <Button
      type="button"
      variant="outline"
      size="sm"
      disabled={state === 'busy'}
      title={t('popout.hint')}
      className={compact ? 'h-7 gap-1 px-2 text-[11px] [&_svg]:size-3' : undefined}
      onClick={() => void open()}
    >
      {state === 'busy' ? (
        <Loader2 className="h-3.5 w-3.5 animate-spin" />
      ) : (
        <ExternalLink className="h-3.5 w-3.5" />
      )}
      {state === 'busy'
        ? t('popout.busy')
        : state === 'failed'
          ? t('popout.failed')
          : t('popout.entry')}
    </Button>
  )
}
