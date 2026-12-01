import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Captions } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { SubtitleDialog } from './SubtitleDialog'

interface SubtitleActionProps {
  /** 数据目录内的视频路径，字幕成品写在视频旁 */
  path: string
  title?: string
  disabled?: boolean
  className?: string
  /** 生成完成后通知宿主刷新字幕轨；不传时由弹窗自己失效查询 */
  onGenerated?: () => void
}

/** 各视频播放入口共用的「生成字幕」按钮：点开就是同一套字幕弹窗。 */
export function SubtitleAction({
  path,
  title,
  disabled,
  className,
  onGenerated,
}: SubtitleActionProps) {
  const { t } = useTranslation('library')
  const [open, setOpen] = useState(false)
  return (
    <>
      <Button
        type="button"
        size="sm"
        variant="outline"
        disabled={disabled || !path}
        title={t('subtitle.hint')}
        className={className}
        onClick={() => setOpen(true)}
      >
        <Captions className="h-3.5 w-3.5" />
        {t('detail.subtitles')}
      </Button>
      {path && (
        <SubtitleDialog
          path={path}
          title={title || t('subtitle.title')}
          open={open}
          onOpenChange={setOpen}
          onGenerated={onGenerated}
        />
      )}
    </>
  )
}
