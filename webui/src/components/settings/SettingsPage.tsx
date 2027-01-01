import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { FolderOpen, Info, Loader2, RotateCcw } from 'lucide-react'
import { toast } from 'sonner'
import { Button } from '@/components/ui/button'
import { Switch } from '@/components/ui/switch'
import {
  useDownloadSettings,
  useSaveDownloadSettings,
} from '@/hooks/useDownloads'
import { useAppVersion } from '@/hooks/useAppVersion'
import { companionApi, musicApi } from '@/lib/api'
import { isPrivateMenuVisible, setPrivateMenuVisible } from '@/lib/privatePrefs'
import { getApiErrorMessage } from '@/lib/apiError'
import { EngineConsoleSection } from './EngineConsoleSection'
import { SystemOpsSection } from './SystemOpsSection'
import { Stepper } from '@/components/ui/stepper'
import { cn } from '@/lib/utils'
import type { ModelsConfigResponse } from '@/lib/api'
import type { DownloadSettings, DownloadSettingsResponse } from '@/types/download'

const DEFAULT_SETTINGS: DownloadSettings = {
  concurrency: 3,
  queue_capacity: 20,
  same_site: 0,
  priority_manual: true,
  queue_timeout_minutes: 0,
  retry: 1,
  history_limit: 500,
  proxy: '',
  adaptive_concurrency: false,
  direct_connections: 4,
}

const SETTING_KEYS: (keyof DownloadSettings)[] = [
  'concurrency',
  'queue_capacity',
  'same_site',
  'priority_manual',
  'queue_timeout_minutes',
  'retry',
  'history_limit',
  'proxy',
  'adaptive_concurrency',
  'direct_connections',
]

function toDraft(value: DownloadSettingsResponse): DownloadSettings {
  return {
    concurrency: value.concurrency,
    queue_capacity: value.queue_capacity,
    same_site: value.same_site,
    priority_manual: value.priority_manual,
    queue_timeout_minutes: value.queue_timeout_minutes,
    retry: value.retry,
    history_limit: value.history_limit,
    proxy: value.proxy,
    adaptive_concurrency: value.adaptive_concurrency ?? false,
    direct_connections: value.direct_connections ?? 4,
  }
}

function isSameDraft(a: DownloadSettings, b: DownloadSettings): boolean {
  return SETTING_KEYS.every((key) => a[key] === b[key])
}

interface PreviewProps {
  draft: DownloadSettings
  dirty: boolean
}

function RulePreview({ draft, dirty }: PreviewProps) {
  const { t } = useTranslation('settings')
  const capacity = draft.queue_capacity
  const concurrency = draft.concurrency
  const cells = Math.min(capacity, 24)
  const firstQueued = concurrency + 1
  const firstRejected = concurrency + capacity + 1

  return (
    <div className="rounded-lg border border-line bg-app-surface-2 p-3.5">
      <div className="flex items-center justify-between gap-2 text-[11px] text-ink-muted">
        <span>{t('preview.title')}</span>
        <span className={cn('text-[10.5px]', dirty ? 'text-warn' : 'text-ink-faint')}>
          {dirty ? t('preview.current') : t('preview.effective')}
        </span>
      </div>

      <div className="mt-3 flex items-center justify-between text-[10.5px] text-ink-muted">
        <span>{t('preview.slots')}</span>
        <span className="num text-ink-faint">{t('preview.slotsCount', { count: concurrency })}</span>
      </div>
      <div className="mt-1.5 flex gap-1">
        {Array.from({ length: concurrency }).map((_, index) => (
          <div
            key={index}
            className="flex h-7 flex-1 items-center justify-center rounded border border-info/20 bg-info-soft text-[10.5px] font-medium text-info"
          >
            {index + 1}
          </div>
        ))}
      </div>

      <div className="mt-3 flex items-center justify-between text-[10.5px] text-ink-muted">
        <span>{t('preview.queue')}</span>
        <span className="num text-ink-faint">
          {capacity === 0 ? t('preview.closed') : t('preview.queueCount', { count: capacity })}
        </span>
      </div>
      {capacity === 0 ? (
        <div className="mt-1.5 flex h-6 items-center rounded border border-dashed border-line-strong px-2 text-[10.5px] text-ink-faint">
          {t('core.capacityClosed')}
        </div>
      ) : (
        <div className="mt-1.5 flex gap-0.5">
          {Array.from({ length: cells }).map((_, index) => (
            <div key={index} className="h-4 flex-1 rounded-sm border border-line bg-app-surface-3" />
          ))}
        </div>
      )}

      <p className="mt-3 text-[10.5px] leading-5 text-ink-muted">
        {capacity === 0
          ? t('preview.noteClosed', { run: concurrency })
          : t('preview.note', { run: concurrency, first: firstQueued, cap: capacity })}
      </p>
      {capacity > 0 && (
        <p className="mt-0.5 text-[10.5px] leading-5 text-ink-faint">
          {t('preview.flowRejectAt', { count: firstRejected })}
          {t('preview.flowRequeue')}
        </p>
      )}
    </div>
  )
}

interface FlowCardProps {
  tone: 'start' | 'good' | 'mid' | 'bad'
  eyebrow?: string
  title: string
  detail: string
}

const FLOW_TONES = {
  start: 'border-line bg-app-surface-2 text-ink-secondary',
  good: 'border-good/25 bg-good-soft text-good',
  mid: 'border-warn/25 bg-warn-soft text-warn',
  bad: 'border-bad/25 bg-bad-soft text-bad',
} as const

function FlowCard({ tone, eyebrow, title, detail }: FlowCardProps) {
  return (
    <div className={cn('min-w-[132px] flex-1 rounded-lg border px-3 py-2', FLOW_TONES[tone])}>
      {eyebrow && (
        <div className="flex items-center gap-1 text-[10px] opacity-80">
          <span className="h-1 w-1 rounded-full bg-current" />
          {eyebrow}
        </div>
      )}
      <div className="mt-0.5 text-[12px] font-medium text-ink">{title}</div>
      <div className="text-[10.5px] leading-4 opacity-80">{detail}</div>
    </div>
  )
}

interface SettingsPageProps {
  onGoQueue: () => void
}

export function SettingsPage({ onGoQueue }: SettingsPageProps) {
  const { t } = useTranslation('settings')
  const [privateMenuVisible, setPrivateMenuVisibleState] = useState<boolean>(() =>
    isPrivateMenuVisible(),
  )
  const { t: tc } = useTranslation()
  const { data, isLoading, isError, refetch } = useDownloadSettings()
  const { mutate: saveSettings, isPending: saving } = useSaveDownloadSettings()
  const { data: appVersion } = useAppVersion()
  const [draft, setDraft] = useState<DownloadSettings>(DEFAULT_SETTINGS)
  const queryClient = useQueryClient()

  const modelsQuery = useQuery({
    queryKey: ['modelsConfig'],
    queryFn: async () => (await companionApi.getModelsConfig()).data,
    staleTime: 15000,
    refetchOnWindowFocus: false,
  })
  const models = modelsQuery.data

  const applyModelsConfig = (config: ModelsConfigResponse) => {
    queryClient.setQueryData(['modelsConfig'], config)
    toast.success(t('models.saved', { path: config.models_dir }))
  }
  const updateModels = useMutation({
    mutationFn: (modelsDir: string) =>
      companionApi.updateModelsDir(modelsDir).then((res) => res.data),
    onSuccess: applyModelsConfig,
    onError: (error: unknown) => toast.error(getApiErrorMessage(error)),
  })
  const pickModels = useMutation({
    mutationFn: () => companionApi.pickModelsDir().then((res) => res.data),
    onSuccess: (config) => {
      if (!config.picked) {
        if (config.error) toast.error(config.error)
        return
      }
      applyModelsConfig(config)
    },
    onError: (error: unknown) => toast.error(getApiErrorMessage(error)),
  })
  const revealModels = useMutation({
    mutationFn: () => companionApi.revealModelsDir(),
    onError: (error: unknown) => toast.error(getApiErrorMessage(error)),
  })

  // 音乐成品设置：开关点一下立刻写盘、立刻生效，不跟着上面那套「保存」按钮走
  const musicSettingsQuery = useQuery({
    queryKey: ['musicSettings'],
    queryFn: async () => (await musicApi.settings()).data,
    staleTime: 15000,
    refetchOnWindowFocus: false,
  })
  const savedEmbed = musicSettingsQuery.data?.embed_metadata ?? false
  // 后端还没重启时这个接口不存在：别假装「已关闭」，如实说明并禁用开关
  const embedUnavailable = musicSettingsQuery.isError
  const [embedOn, setEmbedOn] = useState(false)
  const [embedError, setEmbedError] = useState('')
  const saveEmbed = useMutation({
    mutationFn: (next: boolean) =>
      musicApi.saveSettings({ embed_metadata: next }).then((res) => res.data),
    onSuccess: (data) => {
      queryClient.setQueryData(['musicSettings'], data)
      setEmbedOn(data.embed_metadata)
      setEmbedError('')
    },
    onError: (error: unknown) => {
      // 写盘失败就把开关弹回真实状态，错误写在行内，不弹浮层
      setEmbedOn(savedEmbed)
      setEmbedError(getApiErrorMessage(error))
    },
  })
  useEffect(() => {
    setEmbedOn(savedEmbed)
  }, [savedEmbed])

  useEffect(() => {
    if (data) setDraft(toDraft(data))
  }, [data])

  const dirty = data ? !isSameDraft(draft, data) : false
  const capacity = draft.queue_capacity

  const update = <K extends keyof DownloadSettings>(key: K, value: DownloadSettings[K]) => {
    setDraft((current) => ({ ...current, [key]: value }))
  }

  return (
    <div className="h-full overflow-y-auto">
      <div className="w-full px-5 py-5 lg:px-7 lg:py-6">
        <header className="flex flex-wrap items-start justify-between gap-3">
          <div className="min-w-0">
            <h1 className="text-[17px] font-semibold tracking-tight text-ink">{t('page.title')}</h1>
            <p className="mt-1 max-w-2xl text-[12px] leading-5 text-ink-muted">
              {t('page.description')}
            </p>
          </div>
          <div className="flex items-center gap-2">
            {dirty && (
              <span className="inline-flex items-center gap-1.5 text-[11px] text-warn">
                <span className="h-1.5 w-1.5 rounded-full bg-warn" />
                {t('page.dirty')}
              </span>
            )}
            <Button
              variant="outline"
              size="sm"
              onClick={() => setDraft(DEFAULT_SETTINGS)}
              disabled={saving}
            >
              {t('page.reset')}
            </Button>
            <Button
              size="sm"
              onClick={() => saveSettings(draft)}
              disabled={!dirty || saving || isLoading}
            >
              {saving && <Loader2 className="animate-spin" />}
              {t('page.save')}
            </Button>
          </div>
        </header>

        <div className="mt-3 flex flex-wrap items-center gap-1.5">
          <span className="inline-flex h-6 items-center rounded-full border border-transparent bg-app-surface-3 px-2.5 text-[11px] text-ink-secondary">
            {t('chips.active')}
          </span>
          {data && (
            <>
              <span className="inline-flex h-6 items-center gap-1.5 rounded-full border border-line bg-app-surface px-2.5 text-[11px]">
                <span className="text-ink-faint">{t('chips.concurrency')}</span>
                <span className="num font-mono tabular-nums text-ink">{data.concurrency}</span>
              </span>
              <span className="inline-flex h-6 items-center gap-1.5 rounded-full border border-line bg-app-surface px-2.5 text-[11px]">
                <span className="text-ink-faint">{t('chips.capacity')}</span>
                <span className="num font-mono tabular-nums text-ink">{data.queue_capacity}</span>
              </span>
              <span className="inline-flex h-6 items-center gap-1.5 rounded-full border border-line bg-app-surface px-2.5 text-[11px]">
                <span className="text-ink-faint">{t('chips.retention')}</span>
                <span className="num font-mono tabular-nums text-ink">
                  {t('chips.retentionValue', { count: data.history_limit })}
                </span>
              </span>
            </>
          )}
          <button
            type="button"
            onClick={onGoQueue}
            className="inline-flex h-6 items-center rounded-full border border-line bg-app-surface px-2.5 text-[11px] text-info transition-colors hover:bg-info-soft"
          >
            {t('chips.queueLink')}
          </button>
        </div>

        {isLoading ? (
          <div className="flex items-center justify-center gap-2 py-16 text-[12px] text-ink-muted">
            <Loader2 className="h-4 w-4 animate-spin" />
            {tc('action.loading')}
          </div>
        ) : isError ? (
          <div className="panel mt-4 flex flex-col items-center px-5 py-12 text-center">
            <p className="text-[12.5px] text-ink-secondary">{tc('api.disconnected')}</p>
            <Button variant="outline" size="sm" className="mt-3" onClick={() => void refetch()}>
              {tc('action.retry')}
            </Button>
          </div>
        ) : (
          <>
            <section className="panel mt-4 p-4">
              <div className="flex flex-wrap items-center gap-2 border-b border-line pb-3">
                <h2 className="text-[13.5px] font-semibold text-ink">{t('core.title')}</h2>
                <span className="rounded border border-line bg-app-surface-3 px-1.5 py-px text-[10px] text-ink-muted">
                  {t('core.tag')}
                </span>
                <span className="ml-auto text-[11px] text-ink-faint">{t('core.note')}</span>
              </div>

              <div className="mt-3 grid gap-5 lg:grid-cols-[minmax(0,1fr)_300px]">
                <div className="divide-y divide-line">
                  <div className="py-3 first:pt-0">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex items-center gap-1.5 text-[12.5px] font-medium text-ink">
                        {t('core.concurrency')}
                        <span className="rounded border border-line bg-app-surface-2 px-1.5 py-px text-[10px] font-normal text-ink-muted">
                          {t('core.concurrencyTag')}
                        </span>
                      </div>
                      <div className="flex items-center gap-2">
                        <Stepper
                          label={t('core.concurrency')}
                          value={draft.concurrency}
                          min={1}
                          max={8}
                          onChange={(value) => update('concurrency', value)}
                        />
                        <span className="text-[10.5px] text-ink-faint">
                          {t('core.rangeConcurrency')}
                        </span>
                      </div>
                    </div>
                    <p className="mt-1.5 text-[11px] leading-5 text-ink-muted">
                      {t('core.concurrencyHint', { count: draft.concurrency })}
                    </p>
                  </div>

                  <div className="py-3">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex items-center gap-1.5 text-[12.5px] font-medium text-ink">
                        {t('core.adaptive')}
                        <span className="rounded border border-line bg-app-surface-2 px-1.5 py-px text-[10px] font-normal text-ink-muted">
                          {t('core.adaptiveTag')}
                        </span>
                      </div>
                      <Switch
                        id="adaptive-concurrency-switch"
                        checked={Boolean(draft.adaptive_concurrency)}
                        aria-label={t('core.adaptive')}
                        onCheckedChange={(next) => update('adaptive_concurrency', next)}
                      />
                    </div>
                    <p className="mt-1.5 text-[11px] leading-5 text-ink-muted">
                      {t('core.adaptiveHint')}
                    </p>
                    <p className="mt-0.5 text-[11px] leading-5 text-ink-faint">
                      {t('core.adaptiveScope', { count: draft.concurrency })}
                    </p>
                  </div>

                  <div className="py-3">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex items-center gap-1.5 text-[12.5px] font-medium text-ink">
                        {t('core.directConnections')}
                        <span className="rounded border border-line bg-app-surface-2 px-1.5 py-px text-[10px] font-normal text-ink-muted">
                          {t('core.directConnectionsTag')}
                        </span>
                      </div>
                      <div className="flex items-center gap-2">
                        <Stepper
                          label={t('core.directConnections')}
                          value={draft.direct_connections ?? 4}
                          min={1}
                          max={8}
                          onChange={(value) => update('direct_connections', value)}
                        />
                        <span className="text-[10.5px] text-ink-faint">
                          {t('core.rangeDirectConnections')}
                        </span>
                      </div>
                    </div>
                    <p className="mt-1.5 text-[11px] leading-5 text-ink-muted">
                      {t('core.directConnectionsHint', {
                        count: draft.direct_connections ?? 4,
                      })}
                    </p>
                    <p className="mt-0.5 text-[11px] leading-5 text-ink-faint">
                      {t('core.directConnectionsScope')}
                    </p>
                  </div>

                  <div className="py-3">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex items-center gap-1.5 text-[12.5px] font-medium text-ink">
                        {t('core.capacity')}
                        <span className="rounded border border-line bg-app-surface-2 px-1.5 py-px text-[10px] font-normal text-ink-muted">
                          {t('core.capacityTag')}
                        </span>
                      </div>
                      <div className="flex items-center gap-2">
                        <Stepper
                          label={t('core.capacity')}
                          value={draft.queue_capacity}
                          min={0}
                          max={100}
                          onChange={(value) => update('queue_capacity', value)}
                        />
                        <span className="text-[10.5px] text-ink-faint">{t('core.rangeCapacity')}</span>
                      </div>
                    </div>
                    <p className="mt-1.5 text-[11px] leading-5 text-ink-muted">
                      {capacity === 0
                        ? t('core.capacityClosed')
                        : t('core.capacityHint', { count: capacity })}
                    </p>
                  </div>

                  <div className="py-3 last:pb-0">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="text-[12.5px] font-medium text-ink">{t('core.strategy')}</span>
                      {capacity === 0 ? (
                        <span className="rounded-full border border-bad/25 bg-bad-soft px-2.5 py-0.5 text-[11px] text-bad">
                          {t('core.strategyNone')}
                        </span>
                      ) : (
                        <>
                          <span className="rounded-full border border-info/25 bg-info-soft px-2.5 py-0.5 text-[11px] text-info">
                            {t('core.strategyQueue')}
                          </span>
                          <span className="text-[11px] text-ink-faint">→</span>
                          <span className="rounded-full border border-bad/25 bg-bad-soft px-2.5 py-0.5 text-[11px] text-bad">
                            {t('core.strategyReject')}
                          </span>
                        </>
                      )}
                    </div>
                    <p className="mt-1.5 text-[11px] leading-5 text-ink-muted">
                      {t('core.strategyHint')}
                    </p>
                  </div>
                </div>

                <RulePreview draft={draft} dirty={dirty} />
              </div>

              <div className="mt-4 flex flex-wrap items-center gap-2 border-t border-line pt-3">
                <FlowCard tone="start" title={t('preview.flowStart')} detail={t('preview.flowRun', { count: draft.concurrency })} />
                <span className="text-[11px] text-ink-faint">→</span>
                <FlowCard
                  tone="good"
                  eyebrow={t('preview.flowFree')}
                  title={t('preview.flowRunNow')}
                  detail={t('preview.flowRun', { count: draft.concurrency })}
                />
                <span className="text-[11px] text-ink-faint">→</span>
                <FlowCard
                  tone="mid"
                  eyebrow={t('preview.flowFull')}
                  title={capacity === 0 ? t('preview.flowNoQueue') : t('preview.flowQueue')}
                  detail={
                    capacity === 0
                      ? `${t('preview.flowQueueNone')}${t('preview.flowQueueReject')}`
                      : `${t('preview.flowQueuePrefix')}${t('preview.flowQueueCap', { count: capacity })}`
                  }
                />
                <span className="text-[11px] text-ink-faint">→</span>
                <FlowCard
                  tone="bad"
                  eyebrow={t('preview.flowReject')}
                  title={t('preview.flowRejectAction')}
                  detail={`${t('preview.flowRejectAt', {
                    count: capacity === 0 ? draft.concurrency + 1 : draft.concurrency + capacity + 1,
                  })}${t('preview.flowRequeue')}`}
                />
              </div>
            </section>

            <section className="panel mt-3 p-4">
              <div className="flex flex-wrap items-center gap-2 border-b border-line pb-3">
                <h2 className="text-[13.5px] font-semibold text-ink">{t('retention.title')}</h2>
                <span className="rounded border border-line bg-app-surface-3 px-1.5 py-px text-[10px] text-ink-muted">
                  {t('retention.tag')}
                </span>
                <span className="ml-auto text-[11px] text-ink-faint">{t('retention.note')}</span>
              </div>

              <div className="pt-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-1.5 text-[12.5px] font-medium text-ink">
                    {t('retention.limit')}
                    <span className="rounded border border-line bg-app-surface-2 px-1.5 py-px text-[10px] font-normal text-ink-muted">
                      {t('retention.limitTag')}
                    </span>
                  </div>
                  <div className="flex items-center gap-2">
                    <Stepper
                      label={t('retention.limit')}
                      value={draft.history_limit}
                      min={100}
                      max={5000}
                      step={100}
                      onChange={(value) => update('history_limit', value)}
                    />
                    <span className="num text-[10.5px] text-ink-faint">{t('retention.range')}</span>
                  </div>
                </div>
                <p className="mt-1.5 text-[11px] leading-5 text-ink-muted">
                  {t('retention.hint', { count: draft.history_limit })}
                </p>
                <p className="mt-0.5 text-[11px] leading-5 text-ink-faint">{t('retention.trimHint')}</p>
              </div>
            </section>

            <section className="panel mt-3 p-4">
              <div className="flex flex-wrap items-center gap-2 border-b border-line pb-3">
                <h2 className="text-[13.5px] font-semibold text-ink">{t('musicEmbed.title')}</h2>
                <span className="rounded border border-line bg-app-surface-3 px-1.5 py-px text-[10px] text-ink-muted">
                  {t('musicEmbed.tag')}
                </span>
                <span
                  data-music-embed-state={
                    embedUnavailable
                      ? 'unavailable'
                      : saveEmbed.isPending
                        ? 'saving'
                        : embedError
                          ? 'error'
                          : embedOn
                            ? 'on'
                            : 'off'
                  }
                  className={cn(
                    'ml-auto text-[11px]',
                    embedError || embedUnavailable ? 'text-bad' : 'text-ink-faint',
                  )}
                >
                  {embedUnavailable
                    ? t('musicEmbed.unavailable')
                    : saveEmbed.isPending
                      ? t('musicEmbed.saving')
                      : embedError
                        ? t('musicEmbed.saveFailed')
                        : embedOn
                          ? t('musicEmbed.stateOn')
                          : t('musicEmbed.stateOff')}
                </span>
              </div>

              <div className="pt-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-1.5 text-[12.5px] font-medium text-ink">
                    {t('musicEmbed.label')}
                    {/* 窄面板里这枚标签是多余的，收掉免得和开关抢同一行 */}
                    <span className="hidden whitespace-nowrap rounded border border-line bg-app-surface-2 px-1.5 py-px text-[10px] font-normal text-ink-muted sm:inline-block">
                      {t('musicEmbed.labelTag')}
                    </span>
                  </div>
                  <Switch
                    id="music-embed-switch"
                    checked={embedOn}
                    disabled={
                      embedUnavailable || musicSettingsQuery.isLoading || saveEmbed.isPending
                    }
                    aria-label={t('musicEmbed.label')}
                    onCheckedChange={(next) => {
                      // 立刻改本地状态再写盘：开关自己就是反馈落点，不弹提示条
                      setEmbedOn(next)
                      setEmbedError('')
                      saveEmbed.mutate(next)
                    }}
                  />
                </div>
                <p className="mt-1.5 text-[11px] leading-5 text-ink-muted">
                  {t('musicEmbed.hint')}
                </p>
                <p className="mt-0.5 text-[11px] leading-5 text-ink-faint">
                  {t('musicEmbed.scope')}
                </p>
                {embedError && (
                  <p className="mt-1 text-[11px] leading-5 text-bad">
                    {t('musicEmbed.saveError', { message: embedError })}
                  </p>
                )}
                {!embedUnavailable && musicSettingsQuery.data && (
                  <div className="mt-4 grid grid-cols-1 gap-3 border-t border-line pt-3 sm:grid-cols-3">
                    <div className="flex flex-col gap-1">
                      <span className="text-[11.5px] font-medium text-ink">并发下载数</span>
                      <div className="flex items-center gap-1">
                        {[1, 2, 3, 4].map((n) => (
                          <button
                            key={n}
                            type="button"
                            onClick={() => {
                              void musicApi
                                .saveSettings({ max_concurrency: n })
                                .then((res) => queryClient.setQueryData(['musicSettings'], res.data))
                            }}
                            className={
                              (musicSettingsQuery.data?.max_concurrency ?? 3) === n
                                ? 'rounded border border-ink bg-ink px-2 py-0.5 text-[11px] text-app-surface'
                                : 'rounded border border-line bg-app-surface-2 px-2 py-0.5 text-[11px] text-ink-muted hover:text-ink'
                            }
                          >
                            {n} 路
                          </button>
                        ))}
                      </div>
                    </div>
                    <div className="flex flex-col gap-1">
                      <span className="text-[11.5px] font-medium text-ink">高音质失败自动降级</span>
                      <Switch
                        checked={musicSettingsQuery.data?.auto_fallback_quality ?? true}
                        onCheckedChange={(next) => {
                          void musicApi
                            .saveSettings({ auto_fallback_quality: next })
                            .then((res) => queryClient.setQueryData(['musicSettings'], res.data))
                        }}
                      />
                    </div>
                    <div className="flex flex-col gap-1">
                      <span className="text-[11.5px] font-medium text-ink">目录命名模板</span>
                      <div className="flex items-center gap-1">
                        {[
                          { id: 'artist_dir', label: '歌手/歌名' },
                          { id: 'flat_dash', label: '歌手 - 歌名' },
                        ].map((opt) => (
                          <button
                            key={opt.id}
                            type="button"
                            onClick={() => {
                              void musicApi
                                .saveSettings({ filename_template: opt.id })
                                .then((res) => queryClient.setQueryData(['musicSettings'], res.data))
                            }}
                            className={
                              (musicSettingsQuery.data?.filename_template ?? 'artist_dir') === opt.id
                                ? 'rounded border border-ink bg-ink px-2 py-0.5 text-[11px] text-app-surface'
                                : 'rounded border border-line bg-app-surface-2 px-2 py-0.5 text-[11px] text-ink-muted hover:text-ink'
                            }
                          >
                            {opt.label}
                          </button>
                        ))}
                      </div>
                    </div>
                  </div>
                )}
              </div>
            </section>

            <section className="panel mt-3 p-4">
              <div className="flex flex-wrap items-center gap-2 border-b border-line pb-3">
                <h2 className="text-[13.5px] font-semibold text-ink">{t('models.title')}</h2>
                <span className="rounded border border-line bg-app-surface-3 px-1.5 py-px text-[10px] text-ink-muted">
                  {t('models.tag')}
                </span>
                <span className="ml-auto text-[11px] text-ink-faint">{t('models.note')}</span>
              </div>

              <div className="pt-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-1.5 text-[12.5px] font-medium text-ink">
                    {t('models.dir')}
                    <span className="rounded border border-line bg-app-surface-2 px-1.5 py-px text-[10px] font-normal text-ink-muted">
                      {t('models.dirTag')}
                    </span>
                  </div>
                  <span className="text-[10.5px] text-ink-faint">
                    {models?.is_models_custom ? t('models.custom') : t('models.followDefault')}
                  </span>
                </div>

                <div className="mt-2 flex flex-wrap items-center gap-2">
                  <div className="flex min-w-0 flex-1 items-center rounded-md border border-line bg-app-surface-2 px-2.5 py-2">
                    <span
                      className="truncate font-mono text-[11.5px] text-ink-secondary"
                      title={models?.models_dir}
                    >
                      {models?.models_dir || tc('action.loading')}
                    </span>
                  </div>
                  <Button
                    size="sm"
                    variant="outline"
                    disabled={pickModels.isPending || updateModels.isPending || modelsQuery.isLoading}
                    onClick={() => pickModels.mutate()}
                  >
                    {pickModels.isPending ? (
                      <Loader2 className="animate-spin" />
                    ) : (
                      <FolderOpen />
                    )}
                    {t('models.choose')}
                  </Button>
                  <Button
                    size="sm"
                    variant="outline"
                    disabled={revealModels.isPending || !models?.models_dir}
                    onClick={() => revealModels.mutate()}
                  >
                    {t('models.reveal')}
                  </Button>
                  {models?.is_models_custom && (
                    <Button
                      size="sm"
                      variant="ghost"
                      disabled={updateModels.isPending}
                      onClick={() => updateModels.mutate('')}
                    >
                      {updateModels.isPending ? (
                        <Loader2 className="animate-spin" />
                      ) : (
                        <RotateCcw />
                      )}
                      {t('models.reset')}
                    </Button>
                  )}
                </div>

                <p className="mt-1.5 text-[11px] leading-5 text-ink-muted">{t('models.hint')}</p>
                {models?.default_models_dir && (
                  <p className="mt-0.5 text-[10.5px] leading-5 text-ink-faint">
                    {t('models.defaultHint', { path: models.default_models_dir })}
                  </p>
                )}
              </div>
            </section>

            <section className="mt-3 rounded-lg border border-line bg-app-surface px-4 py-3.5">
              <div className="flex items-center justify-between gap-3">
                <div>
                  <div className="text-[12.5px] font-medium text-ink">
                    显示「私密内容」导航菜单
                  </div>
                  <p className="mt-0.5 text-[11px] text-ink-muted">
                    关闭后将在左侧导航栏隐藏「私密内容」入口，适合公共场合或截图演示时使用。
                  </p>
                </div>
                <Switch
                  checked={privateMenuVisible}
                  onCheckedChange={(next) => {
                    setPrivateMenuVisibleState(next)
                    setPrivateMenuVisible(next)
                    toast.success(next ? '已显示「私密内容」菜单' : '已隐藏「私密内容」菜单')
                  }}
                />
              </div>
            </section>

            <div className="mt-3 flex gap-2.5 rounded-lg border border-line bg-app-surface-2 px-3.5 py-3 text-[11.5px] leading-5 text-ink-muted">
              <Info className="mt-0.5 h-3.5 w-3.5 flex-shrink-0 text-ink-faint" />
              <div>
                <p>
                  <span className="font-medium text-ink-secondary">{t('foot.title')}</span>：
                  {t('foot.body')}
                </p>
                <p className="mt-1">{t('foot.crawl')}</p>
                <p>{t('foot.queue')}</p>
                <p>{t('foot.parse')}</p>
                {appVersion ? <p>{t('foot.version', { version: 'v' + appVersion })}</p> : null}
              </div>
            </div>
            <EngineConsoleSection />
            <SystemOpsSection />
          </>
        )}
      </div>
    </div>
  )
}
