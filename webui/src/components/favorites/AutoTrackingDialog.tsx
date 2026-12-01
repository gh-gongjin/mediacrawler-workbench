import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { AlertTriangle, Check, Clock, Info, Loader2 } from 'lucide-react'
import { toast } from 'sonner'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Switch } from '@/components/ui/switch'
import { formatRecordDate } from '@/lib/format'
import {
  TRACKING_PLATFORM_CODES,
  supportsTrackingResume,
} from '@/lib/platforms'
import { cn } from '@/lib/utils'
import {
  platformTrackingSettings,
  trackingKey,
  useUpdateAutoTracking,
} from '@/hooks/useTracking'
import { getApiErrorMessage } from '@/lib/apiError'
import type {
  AutoTrackingState,
  CreatorFavorite,
  PlatformTrackingSettings,
  TrackingInterval,
} from '@/types/crawler'

const INTERVALS: TrackingInterval[] = [3, 6, 12, 24]
const ALL_SCOPE = 'all'

interface ShardDraft {
  interval: TrackingInterval
  perCreator: string
  commentsEnabled: boolean
  commentsCount: string
  mediaEnabled: boolean
}

interface Draft {
  enabled: boolean
  active: string
  shards: Record<string, ShardDraft>
  selected: Set<string>
}

function shardFrom(settings: PlatformTrackingSettings): ShardDraft {
  return {
    interval: settings.interval_hours,
    perCreator: String(settings.per_creator),
    commentsEnabled: settings.comments_enabled,
    commentsCount: String(settings.comments_count),
    mediaEnabled: settings.media_enabled,
  }
}

function draftFrom(state: AutoTrackingState | undefined, creators: CreatorFavorite[]): Draft {
  const valid = new Set(creators.map(trackingKey))
  return {
    enabled: state?.settings.enabled ?? false,
    active: ALL_SCOPE,
    shards: Object.fromEntries(
      TRACKING_PLATFORM_CODES.map((platform) => [
        platform,
        shardFrom(platformTrackingSettings(state, platform)),
      ]),
    ),
    selected: new Set(
      (state?.creators ?? [])
        .map((item) => trackingKey(item))
        .filter((key) => valid.has(key)),
    ),
  }
}

function digitsOnly(value: string): string {
  return value.replace(/\D/g, '').slice(0, 4)
}

function parseCount(value: string): number | null {
  const text = value.trim()
  if (!/^\d+$/.test(text)) return null
  return Number(text)
}

function shardValid(shard: ShardDraft): boolean {
  const per = parseCount(shard.perCreator)
  if (per === null || per < 1 || per > 200) return false
  if (!shard.commentsEnabled) return true
  const comments = parseCount(shard.commentsCount)
  return comments !== null && comments >= 1 && comments <= 1000
}

function shardToSettings(shard: ShardDraft): PlatformTrackingSettings {
  return {
    interval_hours: shard.interval,
    per_creator: parseCount(shard.perCreator) ?? 15,
    comments_enabled: shard.commentsEnabled,
    comments_count: parseCount(shard.commentsCount) ?? 10,
    media_enabled: shard.mediaEnabled,
  }
}

function timeText(timestamp: number, language: string): string {
  if (!timestamp) return ''
  const locale = language.startsWith('zh') ? 'zh-CN' : 'en-US'
  const date = new Date(timestamp > 1_000_000_000_000 ? timestamp : timestamp * 1000)
  if (date.toDateString() === new Date().toDateString()) {
    return date.toLocaleTimeString(locale, { hour: '2-digit', minute: '2-digit' })
  }
  return formatRecordDate(timestamp, locale)
}

interface AutoTrackingDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  creators: CreatorFavorite[]
  state: AutoTrackingState | undefined
  onGoToCrawl: () => void
  onGoPlatformConfig?: (platform?: string) => void
}

export function AutoTrackingDialog({
  open,
  onOpenChange,
  creators,
  state,
  onGoToCrawl,
  onGoPlatformConfig,
}: AutoTrackingDialogProps) {
  const { t, i18n } = useTranslation('favorites')
  const { t: tc } = useTranslation()
  const update = useUpdateAutoTracking()
  const [draft, setDraft] = useState<Draft>(() => draftFrom(undefined, []))
  const initialized = useRef(false)

  useEffect(() => {
    if (!open) {
      initialized.current = false
      return
    }
    if (initialized.current || !state) return
    setDraft(draftFrom(state, creators))
    initialized.current = true
  }, [open, state, creators])

  const platformLabel = (platform: string) => tc(`platform.${platform}`)
  const platformCreators = (platform: string) =>
    creators.filter((creator) => creator.platform === platform)
  const selectedCount = (platform?: string) =>
    draft.selected.size === 0
      ? 0
      : creators.filter(
          (creator) =>
            draft.selected.has(trackingKey(creator)) &&
            (!platform || creator.platform === platform),
        ).length

  const activeShard = draft.active === ALL_SCOPE ? null : draft.shards[draft.active]
  const allValid = TRACKING_PLATFORM_CODES.every((platform) =>
    shardValid(draft.shards[platform]),
  )
  const selectionEmpty = draft.selected.size === 0
  const selectionInvalid = draft.enabled && selectionEmpty
  const canSave = allValid && !selectionInvalid && !update.isPending

  const runtime = state?.runtime
  const failures = runtime?.failures ?? {}
  const pausedEntries = TRACKING_PLATFORM_CODES.map((platform) => ({
    platform,
    pause: runtime?.platform_paused?.[platform],
  })).filter((entry) => Boolean(entry.pause))

  const loginPausedPlatforms = pausedEntries
    .filter((entry) => entry.pause?.reason === 'login_required')
    .map((entry) => entry.platform)
  const loginNamesFor = (platform: string) =>
    creators
      .filter(
        (creator) =>
          creator.platform === platform &&
          draft.selected.has(trackingKey(creator)) &&
          failures[trackingKey(creator)]?.reason === 'login_required',
      )
      .map((creator) => creator.nickname || creator.creator_id)

  const usedPlatforms = TRACKING_PLATFORM_CODES.filter(
    (platform) => selectedCount(platform) > 0,
  )

  const nextRunFor = (platform: string) =>
    runtime?.next_run_at_by_platform?.[platform] ??
    (platform === 'dy' ? runtime?.next_run_at ?? 0 : 0)

  const toggleCreator = (key: string) => {
    setDraft((current) => {
      const selected = new Set(current.selected)
      if (selected.has(key)) selected.delete(key)
      else selected.add(key)
      return { ...current, selected }
    })
  }

  const selectAll = () => {
    const scope = draft.active
    setDraft((current) => {
      const selected = new Set(current.selected)
      creators
        .filter((creator) => scope === ALL_SCOPE || creator.platform === scope)
        .forEach((creator) => selected.add(trackingKey(creator)))
      return { ...current, selected }
    })
  }

  const clearAll = () => {
    const scope = draft.active
    setDraft((current) => {
      const selected = new Set(current.selected)
      creators
        .filter((creator) => scope === ALL_SCOPE || creator.platform === scope)
        .forEach((creator) => selected.delete(trackingKey(creator)))
      return { ...current, selected }
    })
  }

  const setShard = (platform: string, patch: Partial<ShardDraft>) => {
    setDraft((current) => ({
      ...current,
      shards: {
        ...current.shards,
        [platform]: { ...current.shards[platform], ...patch },
      },
    }))
  }

  const goLogin = (platform: string) => {
    onOpenChange(false)
    if (onGoPlatformConfig) onGoPlatformConfig(platform)
    else onGoToCrawl()
  }

  const handleSave = () => {
    if (!canSave) return
    const perPlatform: Record<string, PlatformTrackingSettings> = Object.fromEntries(
      TRACKING_PLATFORM_CODES.map((platform) => [
        platform,
        shardToSettings(draft.shards[platform]),
      ]),
    )
    update.mutate(
      {
        settings: {
          enabled: draft.enabled,
          ...perPlatform.dy,
          per_platform: perPlatform,
        },
        creators: creators
          .filter((creator) => draft.selected.has(trackingKey(creator)))
          .map((creator) => ({
            platform: creator.platform,
            creator_id: creator.creator_id,
          })),
        platform_scope: ALL_SCOPE,
      },
      {
        onSuccess: () => {
          toast.success(t('tracking.toast.saved'))
          onOpenChange(false)
        },
        onError: (error) => {
          toast.error(
            t('tracking.toast.saveFailed', { message: getApiErrorMessage(error) }),
          )
        },
      },
    )
  }

  let summary = t('tracking.dialog.summaryOff')
  if (draft.enabled) {
    if (selectionEmpty) {
      summary = t('tracking.dialog.summaryEmpty')
    } else if (activeShard && draft.active !== ALL_SCOPE) {
      const per = parseCount(activeShard.perCreator)
      summary = t('tracking.dialog.summary', {
        interval: activeShard.interval,
        selected: selectedCount(draft.active),
        perCreator: per && per > 0 ? per : 0,
        mode: activeShard.commentsEnabled
          ? t('tracking.dialog.summaryComments')
          : t('tracking.dialog.summaryWorks'),
      })
    } else {
      summary = t('tracking.dialog.summaryAll', {
        selected: draft.selected.size,
        platforms: usedPlatforms.length,
        detail: usedPlatforms
          .map((platform) =>
            t('tracking.dialog.summaryPlatformPart', {
              platform: platformLabel(platform),
              interval: draft.shards[platform].interval,
            }),
          )
          .join(' / '),
      })
    }
  }

  const scopeOptions = [ALL_SCOPE, ...TRACKING_PLATFORM_CODES]
  const pickerList =
    draft.active === ALL_SCOPE
      ? creators
      : creators.filter((creator) => creator.platform === draft.active)
  const pickerSelected = pickerList.filter((creator) =>
    draft.selected.has(trackingKey(creator)),
  ).length
  const runtimePausedLabels = pausedEntries
    .map((entry) => platformLabel(entry.platform))
    .join(i18n.language.startsWith('zh') ? '、' : ', ')

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="flex max-h-[calc(100vh-48px)] w-[580px] max-w-[calc(100vw-32px)] flex-col gap-0 overflow-hidden p-0">
        <DialogHeader className="border-b border-line pb-3 pl-5 pr-12 pt-4">
          <DialogTitle className="text-[15px]">{t('tracking.dialog.title')}</DialogTitle>
          <DialogDescription className="max-w-[460px] text-[11.5px] leading-[1.65]">
            {t('tracking.dialog.description')}
          </DialogDescription>
        </DialogHeader>

        <div className="min-h-0 flex-1 space-y-4 overflow-y-auto px-5 py-4">
          <div className="flex items-start justify-between gap-4">
            <div className="min-w-0">
              <div className="text-[12.5px] font-medium text-ink">
                {t('tracking.dialog.master')}
              </div>
              <p className="mt-0.5 text-[11.5px] leading-5 text-ink-muted">
                {t('tracking.dialog.masterHint')}
              </p>
            </div>
            <Switch
              checked={draft.enabled}
              onCheckedChange={(enabled) =>
                setDraft((current) => ({ ...current, enabled }))
              }
              aria-label={t('tracking.dialog.master')}
            />
          </div>

          {pausedEntries.map(({ platform, pause }) => {
            if (!pause) return null
            const names = loginNamesFor(platform)
            const isLogin = pause.reason === 'login_required'
            return (
              <div
                key={platform}
                className="flex items-start gap-2 rounded-md border border-warn/25 bg-warn-soft px-2.5 py-2 text-[11.5px] leading-5 text-warn"
              >
                <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                <span className="min-w-0 flex-1">
                  {isLogin
                    ? names.length > 0
                      ? t('tracking.dialog.alertPlatform', {
                          platform: platformLabel(platform),
                          names: names.join(
                            i18n.language.startsWith('zh') ? '、' : ', ',
                          ),
                        })
                      : t('tracking.dialog.alertPlatformNoNames', {
                          platform: platformLabel(platform),
                        })
                    : t('tracking.dialog.alertRisk', {
                        platform: platformLabel(platform),
                        time: timeText(pause.until, i18n.language),
                      })}
                </span>
                {isLogin && (
                  <button
                    type="button"
                    className="shrink-0 underline-offset-2 hover:underline"
                    onClick={() => goLogin(platform)}
                  >
                    {t('tracking.dialog.alertAction')}
                  </button>
                )}
              </div>
            )
          })}

          <div>
            <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1">
              <span className="text-[11.5px] font-medium text-ink-secondary">
                {t('tracking.dialog.platformScope')}
              </span>
              <span className="text-[10.5px] text-ink-faint">
                {t('tracking.dialog.shardHint')}
              </span>
            </div>
            <div
              role="tablist"
              aria-label={t('tracking.dialog.platformScope')}
              className="mt-1.5 flex items-center gap-0.5 overflow-x-auto rounded-lg bg-app-surface-3 p-0.5"
            >
              {scopeOptions.map((platform) => {
                const active = draft.active === platform
                const count =
                  platform === ALL_SCOPE ? draft.selected.size : selectedCount(platform)
                return (
                  <button
                    key={platform}
                    type="button"
                    role="tab"
                    aria-selected={active}
                    onClick={() =>
                      setDraft((current) => ({ ...current, active: platform }))
                    }
                    className={cn(
                      'inline-flex h-7 shrink-0 items-center gap-1 rounded-md px-2.5 text-[11px] transition-colors',
                      active
                        ? 'bg-app-surface font-medium text-ink shadow-card'
                        : 'text-ink-muted hover:text-ink',
                    )}
                  >
                    {platform === ALL_SCOPE
                      ? t('tracking.dialog.scopeAll')
                      : platformLabel(platform)}
                    <span className="num text-[9.5px] text-ink-faint">{count}</span>
                  </button>
                )
              })}
            </div>
          </div>

          {draft.active === ALL_SCOPE && (
            <>
              <div className="overflow-hidden rounded-lg border border-line">
                <table className="w-full border-collapse text-[11px]">
                  <thead>
                    <tr className="bg-app-surface-2 text-[10.5px] text-ink-muted">
                      <th className="border-b border-line px-2.5 py-1.5 text-left font-medium">
                        {t('tracking.dialog.shardPlat')}
                      </th>
                      <th className="border-b border-line px-2.5 py-1.5 text-right font-medium">
                        {t('tracking.dialog.shardSelected')}
                      </th>
                      <th className="border-b border-line px-2.5 py-1.5 text-right font-medium">
                        {t('tracking.dialog.shardInterval')}
                      </th>
                      <th className="border-b border-line px-2.5 py-1.5 text-right font-medium">
                        {t('tracking.dialog.shardPer')}
                      </th>
                      <th className="border-b border-line px-2.5 py-1.5 text-left font-medium">
                        {t('tracking.dialog.shardCap')}
                      </th>
                    </tr>
                  </thead>
                  <tbody>
                    {TRACKING_PLATFORM_CODES.map((platform) => {
                      const shard = draft.shards[platform]
                      const total = platformCreators(platform).length
                      const resume = supportsTrackingResume(platform)
                      return (
                        <tr key={platform} className="border-b border-line last:border-b-0">
                          <td className="px-2.5 py-1.5 text-ink-secondary">
                            {platformLabel(platform)}
                          </td>
                          <td className="num px-2.5 py-1.5 text-right text-ink-muted">
                            {selectedCount(platform)} / {total}
                          </td>
                          <td className="num px-2.5 py-1.5 text-right text-ink-muted">
                            {t('tracking.dialog.intervalUnit', {
                              hours: shard.interval,
                            })}
                          </td>
                          <td className="num px-2.5 py-1.5 text-right text-ink-muted">
                            {parseCount(shard.perCreator) ?? 0}
                          </td>
                          <td className="px-2.5 py-1.5">
                            <span
                              className={cn(
                                'inline-flex rounded border px-1 text-[9.5px]',
                                resume
                                  ? 'border-good/25 bg-good-soft text-good'
                                  : 'border-line text-ink-faint',
                              )}
                            >
                              {resume
                                ? t('tracking.dialog.capIncremental')
                                : t('tracking.dialog.capDedupe')}
                            </span>
                          </td>
                        </tr>
                      )
                    })}
                  </tbody>
                </table>
              </div>
              <div className="flex items-start gap-2 rounded-md bg-app-surface-2 px-2.5 py-2 text-[10.5px] leading-5 text-ink-muted">
                <Info className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                <span>{t('tracking.dialog.scopeNote')}</span>
              </div>
              {!allValid && (
                <div
                  role="alert"
                  className="rounded-md border border-bad/25 bg-bad-soft px-2.5 py-2 text-[10.5px] leading-5 text-bad"
                >
                  {t('tracking.dialog.invalidShards')}
                </div>
              )}
            </>
          )}

          <div className="rounded-lg border border-line">
            <div className="flex items-center gap-2 border-b border-line px-2.5 py-2">
              <span className="text-[11.5px] font-medium text-ink-secondary">
                {t('tracking.dialog.pickerTitle')}
              </span>
              <span className="num text-[10.5px] text-ink-faint">
                {t('tracking.dialog.pickerCount', {
                  selected: pickerSelected,
                  total: pickerList.length,
                })}
              </span>
              <div className="ml-auto flex items-center gap-2.5 text-[10.5px]">
                <button
                  type="button"
                  className="text-ink-muted transition-colors hover:text-ink disabled:opacity-40"
                  onClick={selectAll}
                  disabled={pickerSelected === pickerList.length}
                >
                  {t('tracking.dialog.pickAll')}
                </button>
                <button
                  type="button"
                  className="text-ink-muted transition-colors hover:text-ink disabled:opacity-40"
                  onClick={clearAll}
                  disabled={pickerSelected === 0}
                >
                  {t('tracking.dialog.pickNone')}
                </button>
              </div>
            </div>
            <div
              role="group"
              aria-label={t('tracking.dialog.pickerLabel')}
              className="max-h-[196px] overflow-y-auto py-1"
            >
              {pickerList.length === 0 ? (
                <p className="px-2.5 py-4 text-center text-[11.5px] text-ink-muted">
                  {draft.active === ALL_SCOPE
                    ? t('tracking.dialog.pickerEmpty')
                    : t('tracking.dialog.pickerEmptyPlatform', {
                        platform: platformLabel(draft.active),
                      })}
                </p>
              ) : (
                pickerList.map((creator) => {
                  const key = trackingKey(creator)
                  const checked = draft.selected.has(key)
                  const needsLogin = failures[key]?.reason === 'login_required'
                  return (
                    <button
                      key={key}
                      type="button"
                      role="checkbox"
                      aria-checked={checked}
                      onClick={() => toggleCreator(key)}
                      className="flex w-full items-center gap-2 px-2.5 py-1.5 text-left transition-colors hover:bg-app-surface-2"
                    >
                      <span
                        className={cn(
                          'flex h-3.5 w-3.5 shrink-0 items-center justify-center rounded border',
                          checked
                            ? 'border-ink bg-ink text-app-surface'
                            : 'border-line-strong bg-app-surface',
                        )}
                      >
                        {checked && <Check className="h-2.5 w-2.5" strokeWidth={3} />}
                      </span>
                      {creator.avatar ? (
                        <img
                          src={creator.avatar}
                          alt=""
                          referrerPolicy="no-referrer"
                          className="h-[22px] w-[22px] flex-shrink-0 rounded-full border border-line object-cover"
                        />
                      ) : (
                        <span className="flex h-[22px] w-[22px] flex-shrink-0 items-center justify-center rounded-full border border-line bg-app-surface-3 text-[10px] text-ink-muted">
                          {(creator.nickname || creator.creator_id || '?').slice(0, 1)}
                        </span>
                      )}
                      <span className="min-w-0 flex-1 truncate text-[12px] text-ink-secondary">
                        {creator.nickname || creator.creator_id}
                        {draft.active === ALL_SCOPE && (
                          <span className="ml-1.5 text-[10px] text-ink-faint">
                            {platformLabel(creator.platform)}
                          </span>
                        )}
                      </span>
                      {draft.active === ALL_SCOPE && (
                        <span className="shrink-0 rounded border border-line px-1 text-[9.5px] text-ink-faint">
                          {supportsTrackingResume(creator.platform)
                            ? t('tracking.dialog.capIncremental')
                            : t('tracking.dialog.capDedupe')}
                        </span>
                      )}
                      {needsLogin && (
                        <span className="shrink-0 text-[10px] text-bad">
                          {t('tracking.dialog.loginState')}
                        </span>
                      )}
                    </button>
                  )
                })
              )}
            </div>
            <p className="border-t border-line px-2.5 py-1.5 text-[10.5px] leading-4 text-ink-faint">
              {t('tracking.dialog.pickerHint')}
            </p>
            {selectionInvalid && (
              <p className="px-2.5 pb-1.5 text-[10.5px] text-bad">
                {t('tracking.dialog.pickerError')}
              </p>
            )}
          </div>

          {draft.active !== ALL_SCOPE && activeShard && (
            <>
                <div>
                  <span className="text-[11.5px] font-medium text-ink-secondary">
                    {t('tracking.dialog.interval')}
                  </span>
                  <div className="mt-1.5 flex items-baseline justify-between gap-3">
                    <div
                      role="group"
                      aria-label={t('tracking.dialog.interval')}
                      className="inline-flex items-center gap-0.5 rounded-lg bg-app-surface-3 p-0.5"
                    >
                      {INTERVALS.map((hours) => {
                        const active = activeShard.interval === hours
                        return (
                          <button
                            key={hours}
                            type="button"
                            aria-pressed={active}
                            onClick={() =>
                              setShard(draft.active, { interval: hours })
                            }
                            className={cn(
                              'h-7 rounded-md px-3 text-[11.5px] transition-colors',
                              active
                                ? 'bg-app-surface font-medium text-ink shadow-card'
                                : 'text-ink-muted hover:text-ink',
                            )}
                          >
                            {t('tracking.dialog.intervalUnit', { hours })}
                          </button>
                        )
                      })}
                    </div>
                    <span className="text-[10.5px] text-ink-faint">
                      {t('tracking.dialog.intervalHint', {
                        selected: selectedCount(draft.active),
                      })}
                    </span>
                  </div>
                </div>

                <div>
                  <span className="text-[11.5px] font-medium text-ink-secondary">
                    {t('tracking.dialog.perCreator')}
                  </span>
                  <div className="mt-1.5 flex items-center gap-2">
                    <Input
                      type="text"
                      inputMode="numeric"
                      value={activeShard.perCreator}
                      aria-invalid={
                        parseCount(activeShard.perCreator) === null ||
                        (parseCount(activeShard.perCreator) ?? 0) < 1 ||
                        (parseCount(activeShard.perCreator) ?? 0) > 200
                      }
                      onChange={(event) =>
                        setShard(draft.active, {
                          perCreator: digitsOnly(event.target.value),
                        })
                      }
                      className="num h-8 w-[80px] text-[12px]"
                    />
                    <span className="text-[11.5px] text-ink-muted">
                      {t('tracking.dialog.perCreatorUnit')}
                    </span>
                  </div>
                  {(() => {
                    const per = parseCount(activeShard.perCreator)
                    return per === null || per < 1 || per > 200 ? (
                      <p className="mt-1 text-[10.5px] text-bad">
                        {t('tracking.dialog.perCreatorInvalid')}
                      </p>
                    ) : (
                      <p className="mt-1 text-[10.5px] leading-4 text-ink-faint">
                        {t('tracking.dialog.perCreatorHint', { limit: per })}
                      </p>
                    )
                  })()}
                </div>

                <div>
                  <div className="flex items-start justify-between gap-4">
                    <div className="min-w-0">
                      <div className="text-[11.5px] font-medium text-ink-secondary">
                        {t('tracking.dialog.comments')}
                      </div>
                      <p className="mt-0.5 text-[10.5px] leading-4 text-ink-faint">
                        {t('tracking.dialog.commentsHint')}
                      </p>
                    </div>
                    <Switch
                      checked={activeShard.commentsEnabled}
                      onCheckedChange={(commentsEnabled) =>
                        setShard(draft.active, { commentsEnabled })
                      }
                      aria-label={t('tracking.dialog.comments')}
                    />
                  </div>
                  {activeShard.commentsEnabled && (
                    <div className="mt-2">
                      <div className="flex items-center gap-2">
                        <Input
                          type="text"
                          inputMode="numeric"
                          value={activeShard.commentsCount}
                          aria-invalid={
                            parseCount(activeShard.commentsCount) === null ||
                            (parseCount(activeShard.commentsCount) ?? 0) < 1 ||
                            (parseCount(activeShard.commentsCount) ?? 0) > 1000
                          }
                          onChange={(event) =>
                            setShard(draft.active, {
                              commentsCount: digitsOnly(event.target.value),
                            })
                          }
                          className="num h-8 w-[80px] text-[12px]"
                        />
                        <span className="text-[11.5px] text-ink-muted">
                          {t('tracking.dialog.commentsUnit')}
                        </span>
                      </div>
                      {(() => {
                        const comments = parseCount(activeShard.commentsCount)
                        return comments === null || comments < 1 || comments > 1000 ? (
                          <p className="mt-1 text-[10.5px] text-bad">
                            {t('tracking.dialog.commentsInvalid')}
                          </p>
                        ) : null
                      })()}
                    </div>
                  )}
                </div>

                <div className="flex items-start justify-between gap-4">
                  <div className="min-w-0">
                    <div className="text-[11.5px] font-medium text-ink-secondary">
                      {t('tracking.dialog.media')}
                    </div>
                    <p className="mt-0.5 text-[10.5px] leading-4 text-ink-faint">
                      {t('tracking.dialog.mediaHint')}
                    </p>
                  </div>
                  <Switch
                    checked={activeShard.mediaEnabled}
                    onCheckedChange={(mediaEnabled) =>
                      setShard(draft.active, { mediaEnabled })
                    }
                    aria-label={t('tracking.dialog.media')}
                  />
                </div>

                {!supportsTrackingResume(draft.active) && (
                  <div className="flex items-start gap-2 rounded-md bg-app-surface-2 px-2.5 py-2 text-[10.5px] leading-5 text-ink-muted">
                    <Info className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                    <span>
                      {t('tracking.dialog.capDedupeHint', {
                        platform: platformLabel(draft.active),
                        limit: parseCount(activeShard.perCreator) ?? 0,
                      })}
                    </span>
                  </div>
                )}
            </>
          )}

          <div>
            <div className="text-[11.5px] font-medium text-ink-secondary">
              {t('tracking.dialog.runtimeTitle')}
            </div>
            <dl className="mt-1.5 grid grid-cols-[76px_minmax(0,1fr)] gap-x-2 gap-y-1 rounded-lg bg-app-surface-2 px-2.5 py-2 text-[10.5px] leading-5">
              <dt className="text-ink-faint">{t('tracking.dialog.nextRun')}</dt>
              <dd className="min-w-0 text-ink-secondary">
                {draft.active === ALL_SCOPE
                  ? usedPlatforms
                      .map((platform) => ({
                        platform,
                        time: nextRunFor(platform),
                      }))
                      .filter((item) => item.time > 0)
                      .map(
                        (item) =>
                          `${platformLabel(item.platform)} ${timeText(item.time, i18n.language)}`,
                      )
                      .join(' / ') || '—'
                  : nextRunFor(draft.active) > 0
                    ? timeText(nextRunFor(draft.active), i18n.language)
                    : '—'}
              </dd>
              <dt className="text-ink-faint">{t('tracking.dialog.lastRun')}</dt>
              <dd className="text-ink-secondary">
                {runtime?.last_run_at
                  ? timeText(runtime.last_run_at, i18n.language)
                  : t('tracking.dialog.runtimeNotYet')}
              </dd>
              <dt className="text-ink-faint">{t('tracking.dialog.runtimePaused')}</dt>
              <dd className={cn(pausedEntries.length > 0 ? 'text-warn' : 'text-ink-secondary')}>
                {runtimePausedLabels || t('tracking.dialog.runtimeNone')}
              </dd>
            </dl>
            {loginPausedPlatforms.length > 0 && (
              <p className="mt-1 text-[10.5px] leading-4 text-ink-faint">
                {t('tracking.dialog.loginPausedHint')}
              </p>
            )}
          </div>

          <div className="flex items-start gap-2 rounded-md bg-app-surface-2 px-2.5 py-2 text-[10.5px] leading-5 text-ink-muted">
            <Clock className="mt-0.5 h-3.5 w-3.5 shrink-0" />
            <span>{t('tracking.dialog.note')}</span>
          </div>
        </div>

        <div className="flex flex-wrap items-center justify-between gap-3 border-t border-line px-5 py-3">
          <span className="num min-w-0 flex-1 truncate text-[10.5px] text-ink-faint">
            {summary}
          </span>
          <div className="flex items-center gap-2">
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={() => onOpenChange(false)}
              disabled={update.isPending}
            >
              {t('tracking.dialog.cancel')}
            </Button>
            <Button type="button" size="sm" onClick={handleSave} disabled={!canSave}>
              {update.isPending && <Loader2 className="animate-spin" />}
              {update.isPending ? t('tracking.dialog.saving') : t('tracking.dialog.save')}
            </Button>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  )
}
