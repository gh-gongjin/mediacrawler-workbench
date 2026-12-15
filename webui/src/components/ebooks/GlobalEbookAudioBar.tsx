import { Headphones, Pause, Play, SkipBack, SkipForward, X } from 'lucide-react'
import { useEbookAudioStore } from '@/store/ebookAudioStore'

function formatTime(sec: number): string {
  if (!Number.isFinite(sec) || sec <= 0) return '00:00'
  const m = Math.floor(sec / 60)
  const s = Math.floor(sec % 60)
  return `${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`
}

export function GlobalEbookAudioBar() {
  const {
    visible,
    title,
    mode,
    paragraphs,
    paragraphIndex,
    status,
    rate,
    ttsTime,
    ttsDuration,
    togglePlayPause,
    prevParagraph,
    nextParagraph,
    seekTts,
    stopAndClose,
  } = useEbookAudioStore()

  if (!visible) return null

  const currentSnippet = paragraphs[paragraphIndex] || ''

  return (
    <div className="fixed bottom-4 right-4 z-[60] w-[320px] rounded-xl border border-line bg-app-surface p-3 text-ink shadow-2xl">
      <div className="flex items-center justify-between gap-2">
        <div className="flex min-w-0 items-center gap-1.5">
          <Headphones className="h-3.5 w-3.5 shrink-0 text-ink" />
          <span className="truncate text-[12.5px] font-semibold" title={title}>
            {title || '正在听书'}
          </span>
          <span className="shrink-0 rounded border border-line bg-app-surface-2 px-1 py-0.2 text-[10px] text-ink-muted">
            {rate.toFixed(1)}x
          </span>
        </div>
        <button
          type="button"
          onClick={stopAndClose}
          title="停止并关闭后台听书"
          className="rounded p-1 text-ink-muted hover:bg-app-surface-2 hover:text-ink"
        >
          <X className="h-3.5 w-3.5" />
        </button>
      </div>

      {mode === 'speech' ? (
        <div className="mt-1.5">
          <div className="flex items-center justify-between text-[11px] text-ink-muted">
            <span>
              第 {Math.min(paragraphIndex + 1, Math.max(1, paragraphs.length))}/{paragraphs.length || 1} 段
            </span>
            <span>{status === 'playing' ? '朗读中' : status === 'paused' ? '已暂停' : '已结束'}</span>
          </div>
          {currentSnippet && (
            <div className="mt-1 line-clamp-1 text-[11.5px] text-ink-secondary">{currentSnippet}</div>
          )}
        </div>
      ) : (
        <div className="mt-1.5 space-y-1">
          <input
            type="range"
            min={0}
            max={Math.max(1, ttsDuration)}
            value={Math.min(ttsTime, Math.max(1, ttsDuration))}
            onChange={(e) => seekTts(Number(e.target.value))}
            className="h-1.5 w-full cursor-pointer accent-current"
          />
          <div className="flex items-center justify-between text-[10.5px] text-ink-muted">
            <span>{formatTime(ttsTime)}</span>
            <span>{formatTime(ttsDuration)}</span>
          </div>
        </div>
      )}

      <div className="mt-2 flex items-center justify-center gap-2">
        {mode === 'speech' && (
          <button
            type="button"
            onClick={prevParagraph}
            disabled={paragraphIndex <= 0}
            title="上一段"
            className="rounded-lg border border-line bg-app-surface-2 p-1.5 text-ink hover:bg-app-surface-3 disabled:opacity-40"
          >
            <SkipBack className="h-3.5 w-3.5" />
          </button>
        )}
        <button
          type="button"
          onClick={togglePlayPause}
          className="inline-flex flex-1 items-center justify-center gap-1.5 rounded-lg bg-ink py-1.5 text-[12px] font-medium text-app-surface hover:opacity-90"
        >
          {status === 'playing' ? (
            <>
              <Pause className="h-3.5 w-3.5" />
              暂停
            </>
          ) : (
            <>
              <Play className="h-3.5 w-3.5" />
              继续听书
            </>
          )}
        </button>
        {mode === 'speech' && (
          <button
            type="button"
            onClick={nextParagraph}
            disabled={paragraphIndex + 1 >= paragraphs.length}
            title="下一段"
            className="rounded-lg border border-line bg-app-surface-2 p-1.5 text-ink hover:bg-app-surface-3 disabled:opacity-40"
          >
            <SkipForward className="h-3.5 w-3.5" />
          </button>
        )}
      </div>
    </div>
  )
}
