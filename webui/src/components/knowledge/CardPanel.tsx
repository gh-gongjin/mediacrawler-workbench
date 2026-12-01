import { useEffect, useRef, useState, type PointerEvent as ReactPointerEvent, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import {
  ArrowUpRight,
  BookOpen,
  Copy,
  FileDown,
  Lightbulb,
  Loader2,
  Maximize2,
  Minus,
  Plus,
  Star,
  X,
} from 'lucide-react'
import { toast } from 'sonner'
import { Button } from '@/components/ui/button'
import { Dialog, DialogClose, DialogContent, DialogTitle } from '@/components/ui/dialog'
import { useAddPoolItem, useKnowledgeCard } from '@/hooks/useKnowledge'
import { knowledgeApi } from '@/lib/api'
import { formatCompactNumber, formatRecordDate } from '@/lib/format'
import { readLocal, removeLocal, writeLocal } from '@/lib/storage'
import type { KBCard, KBCardResponse, KBPlatform, KBWork } from '@/types/knowledge'

interface CardPanelProps {
  platform?: KBPlatform
  contentId: string | null
  creatorName?: string
  onIdea: (payload: { card: KBCard; work: KBWork }) => void
}

const SCALE_KEY = 'kb_card_scale'
const WIDTH_KEY = 'kb_card_width'
const SCALES = [0.9, 1, 1.12, 1.25, 1.4, 1.6]
const DEFAULT_SCALE_INDEX = 2
const MIN_WIDTH = 320
const MAX_WIDTH = 760

const PANEL_CLASS =
  'relative flex w-[clamp(320px,36%,460px)] max-w-[760px] flex-shrink-0 flex-col bg-app-surface'

function initialScaleIndex(): number {
  const value = Number(readLocal(SCALE_KEY))
  const index = SCALES.findIndex((item) => Math.abs(item - value) < 0.001)
  return index >= 0 ? index : DEFAULT_SCALE_INDEX
}

function initialWidth(): number | null {
  const value = Number(readLocal(WIDTH_KEY))
  if (!Number.isFinite(value) || value <= 0) return null
  return Math.round(Math.min(MAX_WIDTH, Math.max(MIN_WIDTH, value)))
}

function durationText(seconds: number): string {
  const total = Math.max(0, Math.round(seconds || 0))
  if (!total) return ''
  const minutes = Math.floor(total / 60)
  const rest = total % 60
  return minutes < 60
    ? `${minutes}:${String(rest).padStart(2, '0')}`
    : `${Math.floor(minutes / 60)}:${String(minutes % 60).padStart(2, '0')}:${String(rest).padStart(2, '0')}`
}

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="border-t border-line px-4 py-3 first:border-t-0">
      <h3 className="mb-1.5 text-[11.5px] font-semibold text-ink-secondary">{title}</h3>
      {children}
    </section>
  )
}

export function CardPanel({ platform, contentId, creatorName, onIdea }: CardPanelProps) {
  const { t, i18n } = useTranslation('knowledge')
  const { t: tc } = useTranslation()
  const { data, isPending, isError, error } = useKnowledgeCard(platform, contentId ?? undefined)
  const addPool = useAddPoolItem()

  const [scaleIndex, setScaleIndex] = useState(initialScaleIndex)
  const [width, setWidth] = useState<number | null>(initialWidth)
  const [expanded, setExpanded] = useState(false)
  const asideRef = useRef<HTMLElement | null>(null)

  const scale = SCALES[scaleIndex]
  const panelStyle = width ? { width } : undefined

  useEffect(() => {
    if (!expanded) return
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setExpanded(false)
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [expanded])

  const applyScale = (next: number) => {
    const index = Math.min(SCALES.length - 1, Math.max(0, next))
    setScaleIndex(index)
    writeLocal(SCALE_KEY, String(SCALES[index]))
  }

  const resetWidth = () => {
    setWidth(null)
    removeLocal(WIDTH_KEY)
  }

  const nudgeWidth = (delta: number) => {
    const current =
      width ?? Math.round(asideRef.current?.getBoundingClientRect().width ?? 392)
    const next = Math.round(Math.min(MAX_WIDTH, Math.max(MIN_WIDTH, current + delta)))
    setWidth(next)
    writeLocal(WIDTH_KEY, String(next))
  }

  const startResize = (event: ReactPointerEvent<HTMLDivElement>) => {
    if (event.button !== 0) return
    const aside = asideRef.current
    if (!aside) return
    event.preventDefault()
    const right = aside.getBoundingClientRect().right
    const onMove = (moveEvent: PointerEvent) => {
      const next = Math.round(
        Math.min(MAX_WIDTH, Math.max(MIN_WIDTH, right - moveEvent.clientX)),
      )
      setWidth(next)
    }
    const onUp = () => {
      window.removeEventListener('pointermove', onMove)
      window.removeEventListener('pointerup', onUp)
      document.body.style.removeProperty('cursor')
      document.body.style.removeProperty('user-select')
      const element = asideRef.current
      if (element) {
        writeLocal(WIDTH_KEY, String(Math.round(element.getBoundingClientRect().width)))
      }
    }
    document.body.style.setProperty('cursor', 'col-resize')
    document.body.style.setProperty('user-select', 'none')
    window.addEventListener('pointermove', onMove)
    window.addEventListener('pointerup', onUp)
  }

  const handleAddPool = async () => {
    if (!data) return
    const { card, work } = data
    try {
      await addPool.mutateAsync({
        title: card.hook || work.title || String(work.content_id),
        creator: creatorName || '',
        platform: work.platform || platform || '',
        hook: card.hook || '',
        score: Math.min(99, Math.round(50 + Number(card.compare?.multiple || 0) * 12)),
        refs: [
          {
            content_id: String(work.content_id),
            title: work.title || '',
            vs: Number((work as { vs?: number }).vs || 0),
            rate: Number(card.compare?.current || 0),
          },
        ],
      })
      toast.success(t('card.poolAdded'))
    } catch {
      toast.error(t('card.poolAddFailed'))
    }
  }

  const handleCopy = async (text: string, okKey: string) => {
    try {
      await navigator.clipboard.writeText(text)
      toast.success(t(okKey))
    } catch {
      toast.error(t('card.copyFailed'))
    }
  }

  if (!contentId) {
    return (
      <aside style={panelStyle} className={PANEL_CLASS + ' items-center justify-center gap-2 px-6 text-center text-[12px] text-ink-faint'}>
        <span className="text-[13px] text-ink-secondary">{t('card.emptyTitle')}</span>
        <span>{t('card.emptyHint')}</span>
      </aside>
    )
  }

  if (isPending) {
    return (
      <aside style={panelStyle} className={PANEL_CLASS + ' items-center justify-center'}>
        <Loader2 className="h-4 w-4 animate-spin text-ink-faint" />
      </aside>
    )
  }

  if (isError || !data) {
    return (
      <aside style={panelStyle} className={PANEL_CLASS + ' items-center justify-center gap-2 px-6 text-center text-[12px] text-ink-faint'}>
        <span>{t('card.loadFailed')}</span>
        <span className="text-[11px]">
          {(error as Error | null)?.message || t('card.tryLater')}
        </span>
      </aside>
    )
  }

  const { card, work } = data as KBCardResponse
  const text = card.text || {}
  const compare = card.compare || { median: 0, current: 0, multiple: 0 }
  const kindLabel = tc(`platform.${work.platform || platform}`, {
    defaultValue: work.platform || platform,
  })
  const segments = text.segments ?? []

  const toolbar = (mode: 'panel' | 'reader') => (
    <div className="flex h-9 flex-none items-center gap-1 border-b border-line bg-app-surface px-2.5">
      <span className="inline-flex items-center gap-1 text-[10.5px] text-ink-faint">
        <BookOpen className="h-3 w-3" />
        {t('card.readerTitle')}
      </span>
      <div className="ml-auto inline-flex items-center rounded-md border border-line bg-app-surface-2 p-0.5">
        <button
          type="button"
          title={t('card.zoomOut')}
          aria-label={t('card.zoomOut')}
          disabled={scaleIndex === 0}
          onClick={() => applyScale(scaleIndex - 1)}
          className="flex h-6 w-6 items-center justify-center rounded text-ink-muted transition-colors hover:text-ink disabled:cursor-not-allowed disabled:opacity-35"
        >
          <Minus className="h-3 w-3" />
        </button>
        <button
          type="button"
          title={t('card.zoomReset')}
          aria-label={t('card.zoomReset')}
          onClick={() => applyScale(DEFAULT_SCALE_INDEX)}
          className="h-6 min-w-[40px] rounded px-1 font-mono text-[10.5px] text-ink-secondary transition-colors hover:text-ink"
        >
          {Math.round(scale * 100)}%
        </button>
        <button
          type="button"
          title={t('card.zoomIn')}
          aria-label={t('card.zoomIn')}
          disabled={scaleIndex === SCALES.length - 1}
          onClick={() => applyScale(scaleIndex + 1)}
          className="flex h-6 w-6 items-center justify-center rounded text-ink-muted transition-colors hover:text-ink disabled:cursor-not-allowed disabled:opacity-35"
        >
          <Plus className="h-3 w-3" />
        </button>
      </div>
      {mode === 'panel' ? (
        <button
          type="button"
          title={t('card.expand')}
          aria-label={t('card.expand')}
          onClick={() => setExpanded(true)}
          className="ml-1 flex h-6 w-6 items-center justify-center rounded-md text-ink-muted transition-colors hover:bg-app-surface-3 hover:text-ink"
        >
          <Maximize2 className="h-3.5 w-3.5" />
        </button>
      ) : (
        <DialogClose asChild>
          <button
            type="button"
            title={t('card.collapse')}
            aria-label={t('card.collapse')}
            className="ml-1 flex h-6 w-6 items-center justify-center rounded-md text-ink-muted transition-colors hover:bg-app-surface-3 hover:text-ink"
          >
            <X className="h-4 w-4" />
          </button>
        </DialogClose>
      )}
    </div>
  )

  const detail = (
    <>
      <div className="min-h-0 flex-1 overflow-y-auto">
        <div style={{ zoom: scale }}>
          <div className="px-4 pb-3 pt-3.5">
            <div className="flex items-start gap-2">
              <h2 className="min-w-0 flex-1 text-[14px] font-semibold leading-5 text-ink">
                {work.title || card.hook || work.content_id}
              </h2>
              <span className="mt-0.5 flex-shrink-0 rounded border border-line px-1 py-px text-[9.5px] text-ink-muted">
                {kindLabel}
              </span>
            </div>
            <div className="mt-1.5 flex flex-wrap items-center gap-2 text-[10.5px] text-ink-faint">
              {work.duration > 0 && <span>{durationText(work.duration)}</span>}
              {work.published_at > 0 && (
                <span>{formatRecordDate(work.published_at, i18n.language)}</span>
              )}
              {work.url && (
                <a
                  href={work.url}
                  target="_blank"
                  rel="noreferrer"
                  className="inline-flex items-center gap-0.5 text-ink-muted hover:text-ink"
                >
                  {t('card.origin')}
                  <ArrowUpRight className="h-3 w-3" />
                </a>
              )}
              <em className="ml-auto rounded border border-line px-1 not-italic text-ink-muted">
                {card.origin === 'llm' ? t('card.originLlm') : t('card.originRule')}
              </em>
            </div>
          </div>

          <Section title={t('card.hook')}>
            <div className="rounded-md border-l-2 border-info bg-info/5 px-2.5 py-2 text-[12.5px] leading-5 text-ink">
              {card.hook || '—'}
            </div>
          </Section>

          {card.tags.length > 0 && (
            <Section title={t('card.tags')}>
              <div className="flex flex-wrap gap-1">
                {card.tags.map((tag) => (
                  <span
                    key={tag}
                    className="rounded-full border border-line bg-app-surface-2 px-2 py-0.5 text-[10.5px] text-ink-secondary"
                  >
                    #{tag}
                  </span>
                ))}
              </div>
            </Section>
          )}

          <Section title={t('card.metrics')}>
            <div className="grid grid-cols-3 gap-1.5">
              <div className="rounded-md border border-line bg-app-surface-2 px-2 py-1.5">
                <div className="text-[9.5px] text-ink-faint">{t('card.rate')}</div>
                <div className="text-[13px] font-semibold text-ink">
                  {Number(compare.current || 0).toFixed(1)}
                  <em className="ml-0.5 text-[9.5px] font-normal not-italic text-ink-muted">%</em>
                </div>
              </div>
              <div className="rounded-md border border-line bg-app-surface-2 px-2 py-1.5">
                <div className="text-[9.5px] text-ink-faint">{t('card.median')}</div>
                <div className="text-[13px] font-semibold text-ink">
                  {Number(compare.median || 0).toFixed(1)}
                  <em className="ml-0.5 text-[9.5px] font-normal not-italic text-ink-muted">%</em>
                </div>
              </div>
              <div className="rounded-md border border-line bg-app-surface-2 px-2 py-1.5">
                <div className="text-[9.5px] text-ink-faint">{t('card.multiple')}</div>
                <div className="text-[13px] font-semibold text-ink">
                  ×{Number(compare.multiple || 0).toFixed(2)}
                </div>
              </div>
            </div>
            <p className="mt-1.5 text-[10.5px] leading-4 text-ink-faint">
              {t('card.metricsNote')}
            </p>
            <div className="mt-1.5 flex items-center gap-3 text-[10.5px] text-ink-muted">
              <span>♥ {formatCompactNumber(work.likes, i18n.language)}</span>
              <span>★ {formatCompactNumber(work.collects, i18n.language)}</span>
              <span>💬 {formatCompactNumber(work.comments, i18n.language)}</span>
              <span>↗ {formatCompactNumber(work.shares, i18n.language)}</span>
            </div>
          </Section>

          {card.points.length > 0 && (
            <Section title={t('card.points')}>
              <ul className="space-y-1 text-[12px] leading-5 text-ink-secondary">
                {card.points.map((point, index) => (
                  <li key={`${index}-${point.slice(0, 12)}`} className="flex gap-1.5">
                    <span className="flex-shrink-0 text-ink-faint">{index + 1}.</span>
                    <span>{point}</span>
                  </li>
                ))}
              </ul>
            </Section>
          )}

          {card.quotes.length > 0 && (
            <Section title={t('card.quotes')}>
              <div className="space-y-1.5">
                {card.quotes.map((quote, index) => (
                  <div
                    key={`${index}-${quote.slice(0, 12)}`}
                    className="group flex items-start gap-1.5 rounded-md bg-app-surface-2 px-2 py-1.5"
                  >
                    <p className="min-w-0 flex-1 text-[12px] leading-5 text-ink">“{quote}”</p>
                    <button
                      type="button"
                      title={t('card.copyQuote')}
                      aria-label={t('card.copyQuote')}
                      onClick={() => void handleCopy(quote, 'card.quoteCopied')}
                      className="flex-shrink-0 rounded p-0.5 text-ink-faint opacity-0 transition-opacity hover:text-ink group-hover:opacity-100 focus:opacity-100"
                    >
                      <Copy className="h-3 w-3" />
                    </button>
                  </div>
                ))}
              </div>
            </Section>
          )}

          <Section title={t('card.text')}>
            <div className="space-y-2">
              <div>
                <div className="mb-1 flex items-center justify-between text-[10px] text-ink-faint">
                  <span>{t('card.platformText')}</span>
                  {text.platform && (
                    <button
                      type="button"
                      onClick={() => void handleCopy(text.platform ?? '', 'card.textCopied')}
                      className="inline-flex items-center gap-0.5 hover:text-ink"
                    >
                      <Copy className="h-3 w-3" />
                      {t('card.copy')}
                    </button>
                  )}
                </div>
                <p className="whitespace-pre-wrap break-words text-[12px] leading-5 text-ink-secondary">
                  {text.platform || t('card.noPlatformText')}
                </p>
              </div>
              {segments.length > 0 && (
                <div>
                  <div className="mb-1 flex items-center justify-between text-[10px] text-ink-faint">
                    <span>{t('card.transcript', { count: segments.length })}</span>
                    {text.transcript && (
                      <button
                        type="button"
                        onClick={() =>
                          void handleCopy(text.transcript ?? '', 'card.textCopied')
                        }
                        className="inline-flex items-center gap-0.5 hover:text-ink"
                      >
                        <Copy className="h-3 w-3" />
                        {t('card.copy')}
                      </button>
                    )}
                  </div>
                  <div className="max-h-64 space-y-1 overflow-y-auto rounded-md border border-line bg-app-surface-2 px-2 py-1.5">
                    {segments.map((segment, index) => (
                      <p
                        key={`${index}-${segment.start}`}
                        className="flex gap-1.5 text-[11.5px] leading-4"
                      >
                        <span className="flex-shrink-0 font-mono text-[10px] text-ink-faint">
                          {durationText(segment.start)}
                        </span>
                        <span className="text-ink-secondary">{segment.text}</span>
                      </p>
                    ))}
                  </div>
                </div>
              )}
              {segments.length === 0 && text.status === 'failed' && (
                <p className="rounded-md border border-bad/25 bg-bad-soft px-2 py-1.5 text-[11px] leading-4 text-bad">
                  {t('card.transcriptFailed')}
                </p>
              )}
              {segments.length === 0 && text.status !== 'failed' && work.kind === 'video' && (
                <p className="rounded-md border border-line bg-app-surface-2 px-2 py-1.5 text-[11px] leading-4 text-ink-muted">
                  {t('card.transcriptMissing')}
                </p>
              )}
            </div>
          </Section>

          {card.struct.length > 0 && (
            <Section title={t('card.structure')}>
              <ol className="space-y-1">
                {card.struct.map((step) => (
                  <li key={`${step.step}-${step.text.slice(0, 12)}`} className="flex gap-2">
                    <span className="mt-0.5 flex h-4 w-4 flex-shrink-0 items-center justify-center rounded border border-line text-[9.5px] text-ink-muted">
                      {step.step}
                    </span>
                    <span className="text-[12px] leading-5 text-ink-secondary">{step.text}</span>
                  </li>
                ))}
              </ol>
            </Section>
          )}

          {card.audience && (
            <Section title={t('card.audience')}>
              <p className="text-[12px] leading-5 text-ink-secondary">{card.audience}</p>
            </Section>
          )}
        </div>
      </div>

      <div className="flex flex-none items-center gap-1.5 border-t border-line px-3 py-2">
        <a
          href={knowledgeApi.cardMarkdownUrl(platform ?? 'dy', String(work.content_id))}
          className="inline-flex items-center gap-1 rounded-md border border-line px-2 py-1.5 text-[11.5px] text-ink-secondary transition-colors hover:bg-ink/[0.05] hover:text-ink"
        >
          <FileDown className="h-3.5 w-3.5" />
          {t('card.export')}
        </a>
        <Button
          type="button"
          variant="outline"
          size="sm"
          disabled={addPool.isPending}
          onClick={() => void handleAddPool()}
          className="h-[30px] gap-1 px-2 text-[11.5px]"
        >
          <Star className="h-3.5 w-3.5" />
          {t('card.toPool')}
        </Button>
        <Button
          type="button"
          size="sm"
          onClick={() => onIdea({ card, work })}
          className="ml-auto h-[30px] gap-1 px-2 text-[11.5px]"
        >
          <Lightbulb className="h-3.5 w-3.5" />
          {t('card.idea')}
        </Button>
      </div>
    </>
  )

  const title = work.title || card.hook || String(work.content_id)

  return (
    <>
      <aside ref={asideRef} style={panelStyle} className={PANEL_CLASS}>
        <div
          role="separator"
          aria-orientation="vertical"
          aria-label={t('card.resize')}
          title={t('card.resizeHint')}
          tabIndex={0}
          onPointerDown={startResize}
          onDoubleClick={resetWidth}
          onKeyDown={(event) => {
            if (event.key === 'ArrowLeft') {
              event.preventDefault()
              nudgeWidth(24)
            } else if (event.key === 'ArrowRight') {
              event.preventDefault()
              nudgeWidth(-24)
            }
          }}
          className="absolute inset-y-0 left-0 z-10 w-1.5 cursor-col-resize touch-none bg-transparent transition-colors hover:bg-info/40 focus-visible:bg-info/40 focus-visible:outline-none"
        />
        {toolbar('panel')}
        {detail}
      </aside>

      <Dialog open={expanded} onOpenChange={setExpanded}>
        <DialogContent
          hideCloseButton
          className="flex h-[88vh] max-h-[920px] w-[calc(100vw-32px)] max-w-[900px] flex-col gap-0 overflow-hidden rounded-xl border border-line bg-app-surface p-0"
        >
          <DialogTitle className="sr-only">{title}</DialogTitle>
          {toolbar('reader')}
          {detail}
        </DialogContent>
      </Dialog>
    </>
  )
}
