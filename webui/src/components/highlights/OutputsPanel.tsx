import { useState } from 'react'
import { Film, FolderSearch, Play, Trash2 } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { cn } from '@/lib/utils'
import { highlightsApi } from '@/lib/api'
import type { HighlightOutput } from '@/types/highlights'
import { clock, fileSize, length } from './utils'

interface Props {
  items: HighlightOutput[]
  loading: boolean
  onDelete: (id: string) => void
  onReveal: (id: string, index: number) => void
  onGoCandidates: () => void
}

export function OutputsPanel({ items, loading, onDelete, onReveal, onGoCandidates }: Props) {
  const { t } = useTranslation('highlights')
  const [playing, setPlaying] = useState<{ id: string; index: number } | null>(null)
  const [confirmId, setConfirmId] = useState('')

  if (loading) {
    return (
      <div className="flex flex-1 items-center justify-center text-[12px] text-ink-muted">
        {t('outputs.loading')}
      </div>
    )
  }

  if (!items.length) {
    return (
      <div className="flex flex-1 flex-col items-center justify-center gap-1.5 px-6 py-8 text-center">
        <span className="mb-1 flex h-[38px] w-[38px] items-center justify-center rounded-[11px] bg-app-surface-3">
          <Film className="h-[19px] w-[19px] text-ink-faint" />
        </span>
        <b className="text-[13px] text-ink">{t('outputs.emptyTitle')}</b>
        <p className="max-w-[320px] text-[11.5px] leading-[1.6] text-ink-muted">
          {t('outputs.emptyDesc')}
        </p>
        <button
          type="button"
          onClick={onGoCandidates}
          className="mt-2 rounded-md border border-line px-2.5 py-1 text-[11.5px] text-ink-secondary hover:border-line-strong"
        >
          {t('outputs.goCandidates')}
        </button>
      </div>
    )
  }

  return (
    <div className="min-h-0 flex-1 overflow-y-auto p-2.5">
      <div className="flex flex-col gap-2">
        {items.map((item) => {
          const isPlaying = playing?.id === item.id
          const playingIndex = isPlaying ? playing.index : 0
          const current = item.files[playingIndex] ?? item.files[0]
          // 素材标题常常是整段文案，卡片上要显示真正落盘的文件名才好找文件
          const displayTitle = (current?.name || item.title).replace(/\.mp4$/i, '')
          return (
            <article
              key={item.id}
              data-output={item.id}
              className="overflow-hidden rounded-[11px] border border-line bg-app-surface"
            >
              <div className="flex gap-2.5 p-2">
                <button
                  type="button"
                  onClick={() =>
                    setPlaying(
                      isPlaying ? null : { id: item.id, index: 0 },
                    )
                  }
                  className="group relative flex h-[58px] w-[104px] flex-none items-center justify-center overflow-hidden rounded-md bg-app-surface-3"
                  aria-label={t('outputs.play')}
                >
                  {item.cover_material_id && item.cover_segment ? (
                    <img
                      src={highlightsApi.thumbUrl(item.cover_material_id, item.cover_segment)}
                      alt=""
                      className="h-full w-full object-cover"
                      loading="lazy"
                    />
                  ) : (
                    <Film className="h-5 w-5 text-ink-faint" />
                  )}
                  <span className="absolute inset-0 flex items-center justify-center bg-black/35 opacity-0 transition-opacity group-hover:opacity-100">
                    <Play className="h-4 w-4 text-white" />
                  </span>
                  <em className="absolute bottom-0.5 right-0.5 rounded-sm bg-black/65 px-1 py-px font-mono text-[9.5px] not-italic text-white">
                    {clock(item.duration)}
                  </em>
                </button>

                <div className="flex min-w-0 flex-1 flex-col gap-1">
                  <div className="flex items-center gap-1.5">
                    <span
                      className={cn(
                        'flex-none rounded-[3px] px-1 py-px text-[9.5px] font-semibold',
                        item.kind === 'comp'
                          ? 'bg-info-soft text-info'
                          : 'bg-good-soft text-good',
                      )}
                    >
                      {item.kind === 'comp' ? t('settings.comp') : t('settings.clips')}
                    </span>
                    <span className="flex-none rounded-[3px] bg-app-surface-3 px-1 py-px font-mono text-[9.5px] text-ink-muted">
                      {item.ratio === 'v' ? t('settings.vertical') : t('settings.horizontal')}
                    </span>
                    <span className="truncate font-mono text-[10px] text-ink-faint">
                      {item.resolution.replace('x', '×')}
                    </span>
                    {item.subs && (
                      <span className="flex-none rounded-[3px] bg-app-surface-3 px-1 py-px text-[9.5px] text-ink-muted">
                        {t('outputs.subsTag')}
                      </span>
                    )}
                    <span className="ml-auto flex-none font-mono text-[10px] text-ink-faint">
                      {fileSize(item.size)}
                    </span>
                  </div>

                  <div
                    className="truncate text-[12.5px] font-medium text-ink"
                    title={current?.name || item.title}
                  >
                    {displayTitle}
                  </div>

                  <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-[10.5px] text-ink-faint">
                    <span>{t('outputs.meta', { count: item.segment_count })}</span>
                    <span>·</span>
                    <span>
                      {length(item.duration)} · {item.files.length}
                      {t('outputs.fileUnit')}
                    </span>
                    <span>·</span>
                    <span>{item.created_at}</span>
                  </div>

                  {item.files.length > 1 && (
                    <div className="flex flex-wrap gap-1 pt-0.5">
                      {item.files.map((file, index) => (
                        <button
                          key={file.name}
                          type="button"
                          onClick={() => setPlaying({ id: item.id, index })}
                          className={cn(
                            'max-w-[150px] truncate rounded border px-1.5 py-px font-mono text-[10px]',
                            playingIndex === index && isPlaying
                              ? 'border-ink bg-ink text-app-surface'
                              : 'border-line text-ink-muted hover:border-line-strong',
                          )}
                          title={file.name}
                        >
                          {index + 1}. {clock(file.duration)}
                        </button>
                      ))}
                    </div>
                  )}
                </div>

                <div className="flex flex-none flex-col items-end gap-1">
                  <button
                    type="button"
                    data-play="1"
                    onClick={() => setPlaying(isPlaying ? null : { id: item.id, index: 0 })}
                    className="flex items-center gap-1 rounded-md border border-line px-1.5 py-[3px] text-[10.5px] text-ink-secondary hover:border-line-strong"
                  >
                    <Play className="h-2.5 w-2.5" />
                    {t('outputs.play')}
                  </button>
                  <button
                    type="button"
                    onClick={() => onReveal(item.id, playingIndex)}
                    className="flex items-center gap-1 rounded-md border border-line px-1.5 py-[3px] text-[10.5px] text-ink-secondary hover:border-line-strong"
                  >
                    <FolderSearch className="h-2.5 w-2.5" />
                    {t('outputs.reveal')}
                  </button>
                  {confirmId === item.id ? (
                    <span className="flex items-center gap-1">
                      <button
                        type="button"
                        onClick={() => {
                          onDelete(item.id)
                          setConfirmId('')
                          setPlaying(null)
                        }}
                        className="rounded-md bg-bad px-1.5 py-[3px] text-[10.5px] font-semibold text-white"
                      >
                        {t('outputs.confirmDelete')}
                      </button>
                      <button
                        type="button"
                        onClick={() => setConfirmId('')}
                        className="rounded-md border border-line px-1.5 py-[3px] text-[10.5px] text-ink-muted"
                      >
                        {t('outputs.cancel')}
                      </button>
                    </span>
                  ) : (
                    <button
                      type="button"
                      onClick={() => setConfirmId(item.id)}
                      className="flex items-center gap-1 rounded-md border border-line px-1.5 py-[3px] text-[10.5px] text-ink-muted hover:border-bad hover:text-bad"
                    >
                      <Trash2 className="h-2.5 w-2.5" />
                      {t('outputs.delete')}
                    </button>
                  )}
                </div>
              </div>

              {isPlaying && (
                <video
                  key={`${item.id}-${playingIndex}`}
                  src={highlightsApi.outputUrl(item.id, playingIndex)}
                  controls
                  autoPlay
                  className="max-h-[320px] w-full bg-black"
                />
              )}
            </article>
          )
        })}
      </div>
    </div>
  )
}
