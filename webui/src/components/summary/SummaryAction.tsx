import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Sparkles } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { cn } from '@/lib/utils'
import type { SummaryLookupItem } from '@/types/summary'
import { SummaryDialog } from './SummaryDialog'

interface SummaryActionProps {
  /** 数据目录内的视频路径，摘要结果写在视频旁 */
  path: string
  title?: string
  disabled?: boolean
  className?: string
  poster?: string
  /** 生成完成后通知宿主刷新列表里的摘要状态 */
  onGenerated?: () => void
}

/** 各视频播放入口共用的「AI 总结」按钮：点开就是同一套总结弹窗。 */
export function SummaryAction({
  path,
  title,
  disabled,
  className,
  poster,
  onGenerated,
}: SummaryActionProps) {
  const { t } = useTranslation('ai')
  const [open, setOpen] = useState(false)
  return (
    <>
      <Button
        type="button"
        size="sm"
        variant="outline"
        disabled={disabled || !path}
        title={t('summary.hint')}
        className={className}
        onClick={() => setOpen(true)}
      >
        <Sparkles className="h-3.5 w-3.5" />
        {t('summary.entry')}
      </Button>
      {path && (
        <SummaryDialog
          path={path}
          title={title || t('summary.title')}
          open={open}
          onOpenChange={setOpen}
          poster={poster}
          onGenerated={onGenerated}
        />
      )}
    </>
  )
}

interface SummaryEntryProps {
  path: string
  title?: string
  /** 列表页批量查询到的状态；未查询到时按未生成处理 */
  item?: SummaryLookupItem
  poster?: string
  variant?: 'overlay' | 'inline'
  className?: string
  onGenerated?: () => void
}

function entryLabel(
  t: (key: string, options?: Record<string, unknown>) => string,
  item: SummaryLookupItem | undefined,
): string {
  if (!item || item.state === 'none') return t('summary.entry')
  if (item.state === 'done') return t('summary.entryDone')
  if (item.state === 'running') {
    const progress = Math.max(0, Math.min(100, Math.round(item.progress || 0)))
    return t('summary.entryRunning', { progress })
  }
  return t('summary.entryFailed')
}

/** 卡片封面角标 / 列表行内联的摘要入口，标签跟随生成状态变化。 */
export function SummaryEntry({
  path,
  title,
  item,
  poster,
  variant = 'inline',
  className,
  onGenerated,
}: SummaryEntryProps) {
  const { t } = useTranslation('ai')
  const [open, setOpen] = useState(false)
  const state = item?.state ?? 'none'
  const label = entryLabel(t, item)

  return (
    <>
      <button
        type="button"
        onClick={(event) => {
          event.stopPropagation()
          event.preventDefault()
          setOpen(true)
        }}
        title={t('summary.hint')}
        className={cn(
          'inline-flex items-center gap-1 rounded-full border text-[11px] font-medium transition-colors',
          variant === 'overlay'
            ? 'h-6 bg-black/55 px-2 text-white/90 backdrop-blur hover:bg-black/70'
            : 'h-6 px-2',
          variant === 'inline' &&
            (state === 'done'
              ? 'border-good/40 bg-good-soft text-good hover:bg-good/20'
              : state === 'running'
                ? 'border-info/40 bg-info-soft text-info hover:bg-info/20'
                : state === 'failed'
                  ? 'border-bad/40 bg-bad-soft text-bad hover:bg-bad/20'
                  : 'border-line bg-app-surface text-ink-secondary hover:border-line-strong hover:text-ink'),
          variant === 'overlay' &&
            state === 'done' &&
            'border-white/20 text-white',
          className,
        )}
      >
        <Sparkles className={cn('h-3 w-3', state === 'running' && 'animate-pulse')} />
        {label}
      </button>
      {path && (
        <SummaryDialog
          path={path}
          title={title || t('summary.title')}
          open={open}
          onOpenChange={setOpen}
          poster={poster}
          onGenerated={onGenerated}
        />
      )}
    </>
  )
}
