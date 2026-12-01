import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Wand2 } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { fetchMediaOutputsSummary } from '@/lib/mediaOutputsSummary'
import { cn } from '@/lib/utils'
import type { AudioExtractTarget } from '@/types/audioExtract'
import { MediaOutputsDialog } from './MediaOutputsDialog'

const AUDIO_ONLY_SUFFIXES = /\.(mp3|m4a|aac|wav|flac|ogg|opus|wma)$/i

interface MediaOutputsActionProps {
  path: string
  target: AudioExtractTarget
  /** 纯音频素材：弹窗不显示「音频」卡 */
  audioOnly?: boolean
  title?: string
  /** 素材平台与原始链接：YouTube 视频在字幕页签里多一块平台原字幕 */
  platform?: string
  url?: string
  className?: string
  /** 列表行内的紧凑尺寸 */
  compact?: boolean
  disabled?: boolean
  onFinished?: () => void
}

/** 音频、文字、字幕、语音合成四件产出的唯一入口；已有任意产出时带一个绿点。 */
export function MediaOutputsAction({
  path,
  target,
  audioOnly = false,
  title,
  platform,
  url,
  className,
  compact = false,
  disabled = false,
  onFinished,
}: MediaOutputsActionProps) {
  const { t } = useTranslation('library')
  const [open, setOpen] = useState(false)
  const onlyAudio = audioOnly || AUDIO_ONLY_SUFFIXES.test(path)
  const summaryQuery = useQuery({
    queryKey: ['mediaOutputsSummary', target.source_kind, target.source_ref, path],
    queryFn: () => fetchMediaOutputsSummary({ ...target, path: path || undefined }),
    enabled: Boolean(path || target.source_ref),
    staleTime: 30_000,
    retry: false,
  })
  const summary = summaryQuery.data
  const hasOutput = Boolean(
    summary && summary.audio + summary.text + summary.subtitles + summary.tts > 0,
  )

  const handleOpenChange = (next: boolean) => {
    setOpen(next)
    if (!next) void summaryQuery.refetch()
  }

  return (
    <>
      <Button
        variant="outline"
        size="sm"
        disabled={disabled}
        onClick={() => setOpen(true)}
        className={cn(
          'relative gap-1.5',
          compact && 'h-7 gap-1 px-2 text-[11px] [&_svg]:size-3',
          className,
        )}
      >
        <Wand2 />
        {t('mediaOutputs.entry')}
        {hasOutput && (
          <span
            aria-hidden
            className="absolute -right-[3px] -top-[3px] h-[7px] w-[7px] rounded-full bg-good ring-2 ring-app-surface"
          />
        )}
      </Button>
      <MediaOutputsDialog
        open={open}
        onOpenChange={handleOpenChange}
        path={path}
        target={target}
        audioOnly={onlyAudio}
        title={title}
        platform={platform}
        url={url}
        onFinished={onFinished}
      />
    </>
  )
}
