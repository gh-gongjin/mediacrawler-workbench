import { useEffect } from 'react'
import { useTranslation } from 'react-i18next'
import { Check, ChevronsUp, Copy, Loader2, Pause, Play, RotateCcw, Square, X } from 'lucide-react'
import { toast } from 'sonner'
import { Button } from '@/components/ui/button'
import {
  useCancelDownloadJob,
  useFrontDownloadJob,
  useLinkDownloads,
  usePauseDownloadJob,
  useRequeueDownloadJob,
  useResumeDownloadJob,
  useRetryDownloadJob,
} from '@/hooks/useDownloads'
import { formatBytes, formatEta, formatSpeed } from '@/lib/format'
import { cn } from '@/lib/utils'
import type { DownloadSettings, LinkDownloadJob, LinkDownloadPhase } from '@/types/download'

const BASE_STEPS: LinkDownloadPhase[] = [
  'parsing',
  'downloading',
  'merging',
  'verifying',
  'done',
]

const ERROR_COPY: Record<string, string> = {
  login_required: 'queue.failLogin',
  geo_blocked: 'queue.failGeo',
  rate_limited: 'queue.failRate',
  forbidden: 'queue.failForbidden',
  unsupported: 'queue.failUnsupported',
  disk_full: 'queue.failDisk',
  network: 'queue.failNetwork',
}

export function errorCopyKey(job: LinkDownloadJob): string | null {
  const code = String(job.error_code || '')
  return ERROR_COPY[code] ?? null
}

function progressOf(job: LinkDownloadJob): number {
  const value =
    job.status === 'completed' ? 100 : typeof job.progress === 'number' ? job.progress : 0
  return Math.max(0, Math.min(100, Math.round(value)))
}

function commandOf(job: LinkDownloadJob): string {
  const fragments = job.fragment_concurrency ?? 4
  const target = job.media_url || job.url
  if (!target) return ''
  if (job.download_mode === 'ytdlp') {
    return `yt-dlp --no-playlist --concurrent-fragments ${fragments} -f "bv*+ba/b" "${job.url || target}"`
  }
  if (job.download_mode === 'stream') {
    return `yt-dlp --no-playlist --concurrent-fragments ${fragments} "${target}"`
  }
  if (job.download_mode === 'direct') {
    return `curl -L "${target}" -o "${job.filename || 'video.mp4'}"`
  }
  return target
}

interface JobDetailDrawerProps {
  job: LinkDownloadJob
  settings?: DownloadSettings | null
  platform?: string
  onClose: () => void
  onGoPlatformConfig?: (platform?: string) => void
}

export function JobDetailDrawer({
  job,
  settings,
  platform,
  onClose,
  onGoPlatformConfig,
}: JobDetailDrawerProps) {
  const { t } = useTranslation('tasks')
  const { data } = useLinkDownloads(job.entry)
  const { mutate: pauseJob, isPending: pausing } = usePauseDownloadJob()
  const { mutate: resumeJob, isPending: resuming } = useResumeDownloadJob()
  const { mutate: cancelJob, isPending: canceling } = useCancelDownloadJob()
  const { mutate: retryJob, isPending: retrying } = useRetryDownloadJob()
  const { mutate: requeueJob, isPending: requeueing } = useRequeueDownloadJob()
  const { mutate: frontJob, isPending: fronting } = useFrontDownloadJob()

  const live = data?.jobs.find((item) => item.id === job.id) ?? job
  const percent = progressOf(live)
  const active = live.status === 'downloading' || live.status === 'merging'
  const failed = live.status === 'failed' || live.status === 'rejected'
  const errorKey = errorCopyKey(live)
  const command = commandOf(live)

  const phaseIndex = active || live.status === 'completed'
    ? BASE_STEPS.indexOf((live.phase || 'downloading') as LinkDownloadPhase)
    : live.status === 'queued'
      ? -1
      : -2

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') onClose()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onClose])

  const copy = async () => {
    if (!command) return
    try {
      await navigator.clipboard.writeText(command)
      toast.success(t('queue.detailCopied'))
    } catch {
      toast.error(t('queue.detailCopyFailed'))
    }
  }

  return (
    <aside
      aria-label={t('queue.detailTitle')}
      className="fixed bottom-0 right-0 top-[58px] z-50 flex w-[400px] max-w-full flex-col border-l border-line bg-app-surface shadow-[-16px_0_40px_-20px_rgb(0_0_0/0.5)]"
    >
      <header className="flex flex-none items-start gap-2 border-b border-line px-4 py-3">
        <div className="min-w-0 flex-1">
          <h2 className="truncate text-[13px] font-semibold text-ink" title={live.title}>
            {live.title}
          </h2>
          <div className="mt-0.5 truncate text-[11px] text-ink-faint">
            {[live.source, live.quality, live.size ? formatBytes(live.size) : '']
              .filter(Boolean)
              .join(' · ')}
          </div>
        </div>
        <button
          type="button"
          onClick={onClose}
          aria-label={t('queue.detailClose')}
          className="grid h-7 w-7 flex-none place-items-center rounded-md text-ink-muted transition-colors hover:bg-app-surface-3 hover:text-ink"
        >
          <X className="h-3.5 w-3.5" />
        </button>
      </header>

      <div className="flex-1 overflow-y-auto px-4 py-3.5">
        <section>
          <h3 className="text-[11.5px] font-semibold text-ink">{t('queue.detailProgress')}</h3>
          <div className="mt-2">
            <div className="h-1 overflow-hidden rounded-full bg-app-surface-3">
              <div
                className={cn(
                  'h-full rounded-full transition-[width] duration-500',
                  failed ? 'bg-bad' : live.phase === 'merging' ? 'bg-info' : 'bg-good',
                )}
                style={{ width: `${percent}%` }}
              />
            </div>
            <div className="num mt-1.5 flex justify-between gap-2 font-mono text-[10px] text-ink-faint">
              <span>{percent}%</span>
              <span>
                {live.size
                  ? `${formatBytes((live.size * percent) / 100)} / ${formatBytes(live.size)}`
                  : '—'}
              </span>
            </div>
            <div className="mt-1 flex flex-wrap items-center gap-1.5">
              <span className="rounded border border-line bg-app-surface-2 px-1.5 py-px text-[10px] text-ink-secondary">
                {t('queue.detailSpeed', { speed: formatSpeed(live.speed_bps) })}
              </span>
              <span className="rounded border border-line bg-app-surface-2 px-1.5 py-px text-[10px] text-ink-secondary">
                {t('queue.detailEta', { eta: formatEta(live.eta_seconds) })}
              </span>
            </div>
          </div>
        </section>

        <section className="mt-4 border-t border-line pt-3">
          <h3 className="text-[11.5px] font-semibold text-ink">{t('queue.detailPhase')}</h3>
          {live.status === 'failed' ? (
            <p className="mt-2 text-[11px] text-bad">
              {errorKey ? t(errorKey) : live.error || t('state.failed')}
            </p>
          ) : (
            <ol className="mt-1.5">
              {BASE_STEPS.map((step, index) => {
                const done = phaseIndex > index
                const current = phaseIndex === index || (live.status === 'completed' && index === BASE_STEPS.length - 1)
                return (
                  <li key={step} className="flex items-center gap-2 py-[3px] text-[11.5px]">
                    <span
                      className={cn(
                        'h-1.5 w-1.5 flex-none rounded-full',
                        done
                          ? 'bg-good'
                          : current
                            ? 'bg-info animate-pulse-soft'
                            : 'bg-line-strong',
                      )}
                    />
                    <span className={current ? 'text-ink' : 'text-ink-muted'}>
                      {t(`queue.phase.${step === 'done' ? 'done' : step}`)}
                    </span>
                    {done && <Check className="h-3 w-3 text-good" strokeWidth={2.5} />}
                    {current && live.status === 'completed' && (
                      <Check className="h-3 w-3 text-good" strokeWidth={2.5} />
                    )}
                  </li>
                )
              })}
            </ol>
          )}
        </section>

        <section className="mt-4 border-t border-line pt-3">
          <h3 className="text-[11.5px] font-semibold text-ink">{t('queue.detailTracks')}</h3>
          <div className="mt-2 flex items-center justify-between gap-2 text-[11.5px]">
            <span className="text-ink-muted">
              {live.track_total && live.track_total > 1
                ? t('queue.detailTrackCurrent', {
                    label: live.track_label || t('queue.detailTrackDefault'),
                    index: live.track_index ?? 1,
                    total: live.track_total,
                  })
                : live.track_label || t('queue.detailTrackDefault')}
            </span>
            <span className="num font-mono text-[10.5px] text-ink-faint">{percent}%</span>
          </div>
        </section>

        <section className="mt-4 border-t border-line pt-3">
          <h3 className="text-[11.5px] font-semibold text-ink">{t('queue.detailLimits')}</h3>
          <dl className="mt-2 grid grid-cols-[96px_minmax(0,1fr)] gap-y-1.5 text-[11.5px]">
            <dt className="text-ink-muted">{t('queue.detailConcurrency')}</dt>
            <dd className="text-ink">{settings ? settings.concurrency : '—'}</dd>
            <dt className="text-ink-muted">{t('queue.detailSameSite')}</dt>
            <dd className="text-ink">
              {settings && settings.same_site > 0
                ? settings.same_site
                : t('queue.detailUnlimited')}
            </dd>
            <dt className="text-ink-muted">{t('queue.detailFragment')}</dt>
            <dd className="text-ink">{live.fragment_concurrency ?? '—'}</dd>
            <dt className="text-ink-muted">{t('queue.detailAdaptive')}</dt>
            <dd className={settings?.adaptive_concurrency ? 'text-good' : 'text-ink'}>
              {settings?.adaptive_concurrency ? t('queue.detailOn') : t('queue.detailOff')}
            </dd>
            <dt className="text-ink-muted">{t('queue.detailRetry')}</dt>
            <dd className="text-ink">
              {settings ? t('queue.detailRetryValue', { count: settings.retry }) : '—'}
            </dd>
          </dl>
        </section>

        {command && (
          <section className="mt-4 border-t border-line pt-3">
            <h3 className="text-[11.5px] font-semibold text-ink">{t('queue.detailCommand')}</h3>
            <div className="mt-2 flex items-start gap-2 rounded-md border border-line bg-app-surface-2 px-2.5 py-2">
              <code className="min-w-0 flex-1 break-all font-mono text-[10.5px] leading-4 text-ink-secondary">
                {command}
              </code>
              <button
                type="button"
                onClick={() => void copy()}
                aria-label={t('queue.detailCopy')}
                className="grid h-6 w-6 flex-none place-items-center rounded text-ink-muted transition-colors hover:bg-app-surface-3 hover:text-ink"
              >
                <Copy className="h-3 w-3" />
              </button>
            </div>
          </section>
        )}

        {errorKey && (
          <div className="mt-3 flex items-start gap-2 rounded-md border border-bad/25 bg-bad-soft px-2.5 py-2 text-[11px] leading-5 text-bad">
            <span className="flex-1">{t(`${errorKey}Hint`)}</span>
            {live.error_code === 'login_required' && onGoPlatformConfig && (
              <button
                type="button"
                onClick={() => onGoPlatformConfig(platform)}
                className="flex-none rounded border border-bad/30 px-1.5 py-0.5 text-[10.5px] text-bad transition-colors hover:bg-bad/10"
              >
                {t('queue.actionLogin')}
              </button>
            )}
          </div>
        )}
      </div>

      <footer className="flex flex-none items-center gap-2 border-t border-line px-4 py-3">
        {active && (
          <>
            <Button
              variant="outline"
              size="sm"
              disabled={pausing}
              onClick={() => pauseJob(live.id)}
            >
              {pausing ? <Loader2 className="animate-spin" /> : <Pause />}
              {t('queue.pauseJob')}
            </Button>
            <Button
              variant="destructive"
              size="sm"
              disabled={canceling}
              onClick={() => cancelJob(live.id)}
            >
              {canceling ? <Loader2 className="animate-spin" /> : <Square />}
              {t('queue.cancel')}
            </Button>
          </>
        )}
        {live.status === 'paused' && (
          <>
            <Button
              variant="outline"
              size="sm"
              disabled={resuming}
              onClick={() => resumeJob(live.id)}
            >
              {resuming ? <Loader2 className="animate-spin" /> : <Play />}
              {t('queue.resumeJob')}
            </Button>
            <Button
              variant="destructive"
              size="sm"
              disabled={canceling}
              onClick={() => cancelJob(live.id)}
            >
              {canceling ? <Loader2 className="animate-spin" /> : <Square />}
              {t('queue.cancel')}
            </Button>
          </>
        )}
        {live.status === 'queued' && (
          <>
            <Button
              variant="outline"
              size="sm"
              disabled={fronting}
              onClick={() => frontJob(live.id)}
            >
              <ChevronsUp className="h-3.5 w-3.5" />
              {t('queue.top')}
            </Button>
            <Button
              variant="destructive"
              size="sm"
              disabled={canceling}
              onClick={() => cancelJob(live.id)}
            >
              {canceling ? <Loader2 className="animate-spin" /> : <Square />}
              {t('queue.cancel')}
            </Button>
          </>
        )}
        {live.status === 'rejected' && (
          <Button
            variant="outline"
            size="sm"
            disabled={requeueing}
            onClick={() => requeueJob(live.id)}
          >
            {requeueing ? <Loader2 className="animate-spin" /> : <RotateCcw />}
            {t('queue.requeue')}
          </Button>
        )}
        {live.status === 'failed' && (
          <Button
            variant="outline"
            size="sm"
            disabled={retrying}
            onClick={() => retryJob(live.id)}
          >
            {retrying ? <Loader2 className="animate-spin" /> : <RotateCcw />}
            {t('queue.retry')}
          </Button>
        )}
      </footer>
    </aside>
  )
}
