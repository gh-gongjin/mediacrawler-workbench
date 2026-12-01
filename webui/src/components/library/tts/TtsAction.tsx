import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { AudioLines } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { cn } from '@/lib/utils'
import type { AudioExtractTarget } from '@/types/audioExtract'
import { TtsDialog } from './TtsDialog'

interface TtsActionProps {
  /** 素材库内的相对路径（data/…），用于「从素材填入」并把成品写在源文件旁 */
  path?: string
  target?: AudioExtractTarget
  title?: string
  className?: string
  compact?: boolean
  disabled?: boolean
  /** 从「提取内容 → 文字」跳过来时带上已提取的文字 */
  initialText?: string
  onFinished?: () => void
}

/** 语音合成入口：与「提取内容」并列，方向相反——把文字合成为音频。 */
export function TtsAction({
  path,
  target,
  title,
  className,
  compact = false,
  disabled = false,
  initialText,
  onFinished,
}: TtsActionProps) {
  const { t } = useTranslation('library')
  const [open, setOpen] = useState(false)

  return (
    <>
      <Button
        variant="outline"
        size="sm"
        disabled={disabled}
        onClick={() => setOpen(true)}
        className={cn(
          'gap-1.5',
          compact && 'h-7 gap-1 px-2 text-[11px] [&_svg]:size-3',
          className,
        )}
      >
        <AudioLines />
        {t('tts.entry')}
      </Button>
      <TtsDialog
        open={open}
        onOpenChange={setOpen}
        path={path}
        target={target}
        title={title}
        initialText={initialText}
        onFinished={onFinished}
      />
    </>
  )
}
