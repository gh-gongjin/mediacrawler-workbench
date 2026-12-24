import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useDownloadSettings } from '@/hooks/useDownloads'
import { useLiveSettings, useSaveLiveSettings } from '@/hooks/useLive'
import { liveApi } from '@/lib/api'
import { Stepper } from '@/components/ui/stepper'
import { ObsControlPanel } from './ObsControlPanel'
import {
  isSameLiveDraft,
  toLiveDraft,
  type LiveSettings,
  type LiveSettingsDraft,
} from '@/types/live'

interface LiveSettingsPageProps {
  onGoLive?: () => void
}

const DEFAULT_DRAFT: LiveSettingsDraft = {
  max_concurrency: 4,
  auto_record: true,
  prefetch_enabled: false,
  watch_buffer_seconds: 36,
  watch_flv_direct: true,
  auto_highlights: false,
  disk_auto_prune: false,
  auto_split_minutes: 0,
  webhook_url: '',
}

function Toggle({
  checked,
  onChange,
  label,
}: {
  checked: boolean
  onChange: (value: boolean) => void
  label: string
}) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={checked}
      aria-label={label}
      onClick={() => onChange(!checked)}
      className={
        'relative h-5 w-9 shrink-0 rounded-full transition-colors ' +
        (checked ? 'bg-good' : 'bg-app-surface-3')
      }
    >
      <i
        className={
          'absolute top-0.5 h-4 w-4 rounded-full bg-white transition-all ' +
          (checked ? 'left-4' : 'left-0.5')
        }
      />
    </button>
  )
}

export function LiveSettingsPage({ onGoLive }: LiveSettingsPageProps) {
  const { t } = useTranslation('live')
  const settingsQuery = useLiveSettings()
  const downloadQuery = useDownloadSettings()
  const save = useSaveLiveSettings()
  const [draft, setDraft] = useState<LiveSettingsDraft>(DEFAULT_DRAFT)
  const [touched, setTouched] = useState(false)
  const [note, setNote] = useState('')
  const [noteKind, setNoteKind] = useState<'info' | 'warn'>('info')
  const [testingWebhook, setTestingWebhook] = useState(false)
  const [webdavUrl, setWebdavUrl] = useState('')
  const [webdavUser, setWebdavUser] = useState('')
  const [webdavPass, setWebdavPass] = useState('')
  const [syncing, setSyncing] = useState(false)
  const [activeTab, setActiveTab] = useState<'recording' | 'obs'>('recording')

  const settings = settingsQuery.data
  useEffect(() => {
    if (settings && !touched) setDraft(toLiveDraft(settings))
  }, [settings, touched])

  const effective = settings ? toLiveDraft(settings) : DEFAULT_DRAFT
  const dirty = !isSameLiveDraft(draft, effective)
  const limit = settings?.effective_limit ?? 4
  const running = settings?.running ?? 0

  function update<K extends keyof LiveSettingsDraft>(key: K, value: LiveSettingsDraft[K]) {
    setTouched(true)
    setDraft((current) => ({ ...current, [key]: value }))
  }

  function handleSave() {
    if (!settings || !dirty) return
    const previousLimit = settings.effective_limit
    const payload: LiveSettings = {
      max_concurrency: draft.max_concurrency,
      queue_capacity: settings.queue_capacity,
      auto_record: draft.auto_record,
      prefetch_enabled: draft.prefetch_enabled,
      prefetch_max_mb: settings.prefetch_max_mb,
      reconnect_max: settings.reconnect_max,
      record_max_gb: settings.record_max_gb,
      watch_buffer_seconds: draft.watch_buffer_seconds,
      watch_flv_direct: draft.watch_flv_direct,
      auto_highlights: draft.auto_highlights,
      disk_auto_prune: draft.disk_auto_prune,
      auto_split_minutes: draft.auto_split_minutes,
      webhook_url: draft.webhook_url.trim(),
    }
    save.mutate(payload, {
      onSuccess: (data) => {
        setTouched(false)
        setNoteKind('info')
        if (draft.max_concurrency < previousLimit) {
          setNote(t('settings.converge', { count: data.running }))
        } else if (draft.max_concurrency > previousLimit && data.queued > 0) {
          setNote(t('settings.dispatch', { count: data.queued }))
        } else {
          setNote(t('settings.saved', { count: data.effective_limit }))
        }
      },
      onError: () => {
        setNoteKind('warn')
        setNote(t('common.error'))
      },
    })
  }

  const statChips = [
    { key: t('settings.running'), value: settings?.running ?? 0 },
    { key: t('settings.queued'), value: settings?.queued ?? 0 },
    { key: t('settings.limit'), value: settings?.effective_limit ?? 4 },
    { key: t('settings.overQuota'), value: settings?.over_quota ? 1 : 0 },
  ]

  return (
    <div className="flex h-full min-h-0 flex-col overflow-y-auto bg-app-bg p-4">
      <div className="flex items-start justify-between gap-4">
        <div>
          <h1 className="text-[17px] font-semibold text-ink">{t('settings.title')}</h1>
          <p className="mt-1 max-w-[760px] text-[11.5px] leading-5 text-ink-muted">
            {t('settings.sub')}
          </p>
        </div>
        <button
          type="button"
          onClick={onGoLive}
          className="shrink-0 rounded-md border border-line bg-app-surface px-3 py-1.5 text-[11.5px] text-ink-muted hover:text-ink"
        >
          {t('settings.back')}
        </button>
      </div>

      <div className="mt-3 flex items-center gap-2 border-b border-line pb-2.5">
        <button
          type="button"
          onClick={() => setActiveTab('recording')}
          className={
            activeTab === 'recording'
              ? 'rounded-md bg-ink px-3 py-1.5 text-[12px] font-medium text-app-surface'
              : 'rounded-md border border-line bg-app-surface px-3 py-1.5 text-[12px] text-ink-muted hover:text-ink'
          }
        >
          直播录制设置
        </button>
        <button
          type="button"
          onClick={() => setActiveTab('obs')}
          className={
            activeTab === 'obs'
              ? 'rounded-md bg-ink px-3 py-1.5 text-[12px] font-medium text-app-surface'
              : 'rounded-md border border-line bg-app-surface px-3 py-1.5 text-[12px] text-ink-muted hover:text-ink'
          }
        >
          OBS Studio 联动
        </button>
      </div>

      {activeTab === 'obs' ? (
        <div className="mt-4">
          <ObsControlPanel />
        </div>
      ) : (
        <>
          {settingsQuery.isError && (
            <div className="mt-3 rounded-lg border border-bad/30 bg-bad-soft px-3 py-2 text-[11.5px] text-bad">
              {t('common.error')}
            </div>
          )}

          <div className="mt-4 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-line bg-app-surface px-4 py-2.5 text-[11.5px]">
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-[12px] font-semibold text-ink">
              {t('settings.downloadTitle')}
            </span>
            <span className="rounded bg-app-surface-2 px-1.5 py-0.5 text-[10.5px] text-ink-faint">
              {t('settings.downloadMeta')}
            </span>
            <span className="text-[11px] text-ink-muted">· {t('settings.downloadNote')}</span>
          </div>
          <div className="flex flex-wrap items-center gap-4">
            <span className="text-ink-muted">
              {t('settings.downloadConcurrency')}{' '}
              <strong className="num font-mono font-semibold text-ink">
                {downloadQuery.data?.concurrency ?? 3} {t('common.unitSlots')}
              </strong>
            </span>
            <span className="text-ink-muted">
              {t('settings.downloadCapacity')}{' '}
              <strong className="num font-mono font-semibold text-ink">
                {downloadQuery.data?.queue_capacity ?? 20}
              </strong>
            </span>
            <span className="text-ink-muted">
              {t('settings.downloadRetry')}{' '}
              <strong className="num font-mono font-semibold text-ink">
                {downloadQuery.data?.retry ?? 1} {t('common.unitTimes')}
              </strong>
            </span>
          </div>
        </div>

        <div className="rounded-xl border border-line bg-app-surface">
          <div className="flex items-center justify-between border-b border-line px-3.5 py-2.5">
            <span className="text-[12px] font-semibold text-ink">{t('settings.recordTitle')}</span>
            <span className="flex items-center gap-2">
              {dirty && (
                <span className="rounded bg-info-soft px-1.5 py-0.5 text-[10px] text-info">
                  {t('settings.dirty')}
                </span>
              )}
              <span className="font-mono text-[10px] text-ink-faint">
                {t('settings.recordMeta')}
              </span>
            </span>
          </div>
          <div className="space-y-3 p-3.5">
            <div className="flex items-center justify-between gap-3">
              <div>
                <div className="text-[11.5px] font-medium text-ink">
                  {t('settings.concurrency')}
                </div>
                <div className="mt-0.5 text-[10.5px] text-ink-faint">
                  {t('settings.concurrencyHint')}
                </div>
              </div>
              <div className="flex items-center gap-2">
                <Stepper
                  label={t('settings.concurrency')}
                  value={draft.max_concurrency}
                  min={1}
                  max={8}
                  onChange={(value) => update('max_concurrency', value)}
                />
                <span className="rounded bg-info-soft px-2 py-1 text-[10.5px] text-info">
                  {t('settings.effective', { count: limit })}
                </span>
              </div>
            </div>

            <div className="grid grid-cols-4 gap-1.5">
              {statChips.map((chip) => (
                <div key={chip.key} className="rounded-md border border-line bg-app-surface-2 px-2 py-1.5">
                  <div className="truncate font-mono text-[9.5px] text-ink-faint">{chip.key}</div>
                  <div className="num mt-0.5 font-mono text-[14px] font-semibold text-ink">
                    {chip.value}
                  </div>
                </div>
              ))}
            </div>

            <div className="rounded-lg border border-line bg-app-surface-2 p-2.5">
              <div className="mb-2 flex items-center justify-between text-[10.5px] text-ink-muted">
                <span>{t('settings.slots')}</span>
                <span>{t('settings.effective', { count: limit })}</span>
              </div>
              <div className="grid grid-cols-8 gap-1.5">
                {Array.from({ length: 8 }, (_, index) => (
                  <div
                    key={index}
                    className={
                      'rounded-md border px-1 py-2 text-center text-[10px] ' +
                      (index >= limit
                        ? 'border-line bg-app-surface text-ink-faint'
                        : index < running
                          ? 'border-good/40 bg-good-soft text-good'
                          : 'border-info/30 bg-info-soft text-info')
                    }
                  >
                    {index >= limit ? '—' : index < running ? t('workbench.slotRunning') : index + 1}
                  </div>
                ))}
              </div>
            </div>

            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={handleSave}
                disabled={!dirty || save.isPending}
                className="h-8 rounded-md bg-ink px-3 text-[11.5px] font-medium text-app-surface disabled:opacity-40"
              >
                {t('settings.save')}
              </button>
              <button
                type="button"
                onClick={() => {
                  setTouched(false)
                  if (settings) setDraft(toLiveDraft(settings))
                  setNote('')
                }}
                className="h-8 rounded-md border border-line px-3 text-[11.5px] text-ink-muted"
              >
                {t('settings.reset')}
              </button>
              <span className="text-[10.5px] text-ink-faint">
                {dirty ? t('settings.dirty') : t('settings.same')}
              </span>
            </div>

            <div
              className={
                'rounded-md px-3 py-2 text-[11px] leading-5 ' +
                (note
                  ? noteKind === 'warn'
                    ? 'bg-warn-soft text-warn'
                    : 'bg-info-soft text-info'
                  : 'bg-app-surface-2 text-ink-faint')
              }
            >
              {note || t('settings.hint')}
            </div>

            <div className="space-y-2.5 border-t border-line pt-3">
              <div className="flex items-center justify-between">
                <span className="text-[11.5px] text-ink">{t('settings.autoRecord')}</span>
                <Toggle
                  checked={draft.auto_record}
                  onChange={(value) => update('auto_record', value)}
                  label={t('settings.autoRecord')}
                />
              </div>
              <div className="text-[10px] leading-4 text-ink-faint">
                {t('settings.autoRecordHint')}
              </div>
              <div className="flex items-center justify-between">
                <span className="text-[11.5px] text-ink">纯看播 FLV 省流直推</span>
                <Toggle
                  checked={draft.watch_flv_direct}
                  onChange={(value) => update('watch_flv_direct', value)}
                  label="纯看播 FLV 省流直推"
                />
              </div>
              <div className="text-[10px] leading-4 text-ink-faint">
                开启后，纯观看 FLV 直播时不启动 ffmpeg 预写本地缓冲（节省一半带宽与磁盘写入），点「开始录制」时才按需拉起 ffmpeg
              </div>
              <div className="flex items-center justify-between">
                <span className="text-[11.5px] text-ink">{t('settings.prefetch')}</span>
                <Toggle
                  checked={draft.prefetch_enabled}
                  onChange={(value) => update('prefetch_enabled', value)}
                  label={t('settings.prefetch')}
                />
              </div>
              <div className="flex items-center justify-between gap-3 border-t border-line pt-2.5">
                <div className="min-w-0">
                  <div className="text-[11.5px] text-ink">录制完成自动送入高光燃剪</div>
                  <div className="mt-0.5 text-[10px] leading-4 text-ink-faint">
                    开启后，直播录制合并完成将自动触发高光切片分析
                  </div>
                </div>
                <Toggle
                  checked={draft.auto_highlights}
                  onChange={(value) => update('auto_highlights', value)}
                  label="录制完成自动送入高光燃剪"
                />
              </div>
              <div className="flex items-center justify-between gap-3 border-t border-line pt-2.5">
                <div className="min-w-0">
                  <div className="text-[11.5px] text-ink">超出配额自动清理最旧录播</div>
                  <div className="mt-0.5 text-[10px] leading-4 text-ink-faint">
                    开启后，磁盘接近配额上限时自动删除最旧的直播录播以腾出空间
                  </div>
                </div>
                <Toggle
                  checked={draft.disk_auto_prune}
                  onChange={(value) => update('disk_auto_prune', value)}
                  label="超出配额自动清理最旧录播"
                />
              </div>
              <div className="flex items-center justify-between gap-3 border-t border-line pt-2.5">
                <div className="min-w-0">
                  <div className="text-[11.5px] text-ink">{t('settings.watchBuffer')}</div>
                  <div className="mt-0.5 text-[10px] leading-4 text-ink-faint">
                    {t('settings.watchBufferHint')}
                  </div>
                </div>
                <div className="flex shrink-0 items-center gap-2">
                  <Stepper
                    label={t('settings.watchBuffer')}
                    value={draft.watch_buffer_seconds}
                    min={24}
                    max={240}
                    step={12}
                    onChange={(value) => update('watch_buffer_seconds', value)}
                  />
                  <span className="text-[10.5px] text-ink-faint">
                    {t('settings.secondsUnit')}
                  </span>
                </div>
              </div>
              <div className="flex items-center justify-between gap-3 border-t border-line pt-2.5">
                <div className="min-w-0">
                  <div className="text-[11.5px] text-ink">长直播自动分段定稿</div>
                  <div className="mt-0.5 text-[10px] leading-4 text-ink-faint">
                    每隔指定分钟自动合并输出一段 MP4（0 表示不分段，仅关播后合并）
                  </div>
                </div>
                <div className="flex shrink-0 items-center gap-2">
                  <Stepper
                    label="长直播自动分段定稿"
                    value={draft.auto_split_minutes}
                    min={0}
                    max={360}
                    step={15}
                    onChange={(value) => update('auto_split_minutes', value)}
                  />
                  <span className="text-[10.5px] text-ink-faint">分钟</span>
                </div>
              </div>
              <div className="space-y-1.5 border-t border-line pt-2.5">
                <div className="flex items-center justify-between gap-2">
                  <div className="text-[11.5px] text-ink">开播 / 录完通知 Webhook</div>
                  <button
                    type="button"
                    disabled={testingWebhook || !draft.webhook_url.trim()}
                    onClick={async () => {
                      setTestingWebhook(true)
                      try {
                        await liveApi.testWebhook(draft.webhook_url.trim())
                        setNoteKind('info')
                        setNote('Webhook 测试消息发送成功')
                      } catch {
                        setNoteKind('warn')
                        setNote('Webhook 测试发送失败，请检查地址与网络连通性')
                      } finally {
                        setTestingWebhook(false)
                      }
                    }}
                    className="h-6 rounded border border-line px-2 text-[10.5px] text-ink-muted hover:text-ink disabled:opacity-40"
                  >
                    {testingWebhook ? '发送中...' : '测试通知'}
                  </button>
                </div>
                <input
                  type="url"
                  value={draft.webhook_url}
                  onChange={(e) => update('webhook_url', e.target.value)}
                  placeholder="https://oapi.dingtalk.com/robot/send?... 或飞书/自定义 Webhook"
                  className="h-8 w-full rounded-md border border-line bg-app-surface px-2.5 text-[11px] text-ink outline-none focus:border-ink/40"
                />
                <div className="text-[10px] leading-4 text-ink-faint">
                  自动兼容钉钉、飞书机器人及通用 JSON POST，开播自动录与录制完成时推送
                </div>
              </div>
            </div>
          </div>

          <div className="rounded-xl border border-line bg-app-surface">
            <div className="flex items-center justify-between border-b border-line px-3.5 py-2.5">
              <span className="text-[12px] font-semibold text-ink">配置备份与 WebDAV 同步</span>
              <span className="text-[10.5px] text-ink-faint">关注房间、录制规则与设置</span>
            </div>
            <div className="space-y-3 p-3.5">
              <div className="flex flex-wrap items-center gap-2">
                <button
                  type="button"
                  onClick={async () => {
                    try {
                      const res = await liveApi.exportBackup()
                      const blob = new Blob([JSON.stringify(res.data, null, 2)], {
                        type: 'application/json',
                      })
                      const url = URL.createObjectURL(blob)
                      const a = document.createElement('a')
                      a.href = url
                      a.download = 'live-backup.json'
                      a.click()
                      URL.revokeObjectURL(url)
                      setNoteKind('info')
                      setNote('直播配置与关注列表已导出')
                    } catch {
                      setNoteKind('warn')
                      setNote('导出失败')
                    }
                  }}
                  className="rounded-md border border-line bg-app-surface-2 px-3 py-1.5 text-[11px] text-ink hover:border-line-strong"
                >
                  导出备份 JSON
                </button>
                <label className="cursor-pointer rounded-md border border-line bg-app-surface-2 px-3 py-1.5 text-[11px] text-ink hover:border-line-strong">
                  导入备份恢复
                  <input
                    type="file"
                    accept=".json,application/json"
                    className="hidden"
                    onChange={async (e) => {
                      const file = e.target.files?.[0]
                      e.target.value = ''
                      if (!file) return
                      try {
                        const parsed = JSON.parse(await file.text()) as Record<string, unknown>
                        const res = await liveApi.restoreBackup(parsed)
                        setNoteKind('info')
                        setNote(`恢复完成：导入 ${res.data.rooms_restored} 个房间`)
                      } catch {
                        setNoteKind('warn')
                        setNote('备份文件解析或恢复失败')
                      }
                    }}
                  />
                </label>
              </div>
              <div className="space-y-1.5 border-t border-line pt-2.5">
                <input
                  type="url"
                  value={webdavUrl}
                  onChange={(e) => setWebdavUrl(e.target.value)}
                  placeholder="WebDAV 目录或文件地址，如：https://dav.example.com/backup/"
                  className="h-8 w-full rounded-md border border-line bg-app-surface px-2.5 text-[11px] text-ink outline-none focus:border-ink/40"
                />
                <div className="grid grid-cols-2 gap-2">
                  <input
                    value={webdavUser}
                    onChange={(e) => setWebdavUser(e.target.value)}
                    placeholder="WebDAV 用户名（可选）"
                    className="h-8 rounded-md border border-line bg-app-surface px-2.5 text-[11px] text-ink outline-none focus:border-ink/40"
                  />
                  <input
                    type="password"
                    value={webdavPass}
                    onChange={(e) => setWebdavPass(e.target.value)}
                    placeholder="WebDAV 密码 / 应用令牌（可选）"
                    className="h-8 rounded-md border border-line bg-app-surface px-2.5 text-[11px] text-ink outline-none focus:border-ink/40"
                  />
                </div>
                <div className="flex items-center gap-2 pt-1">
                  <button
                    type="button"
                    disabled={syncing || !webdavUrl.trim()}
                    onClick={async () => {
                      setSyncing(true)
                      try {
                        await liveApi.syncWebdav({
                          action: 'push',
                          url: webdavUrl.trim(),
                          username: webdavUser.trim(),
                          password: webdavPass,
                        })
                        setNoteKind('info')
                        setNote('已推送备份到 WebDAV')
                      } catch {
                        setNoteKind('warn')
                        setNote('WebDAV 推送失败，请检查地址和凭据')
                      } finally {
                        setSyncing(false)
                      }
                    }}
                    className="rounded-md bg-ink px-3 py-1 text-[11px] text-app-surface disabled:opacity-40"
                  >
                    推送到 WebDAV
                  </button>
                  <button
                    type="button"
                    disabled={syncing || !webdavUrl.trim()}
                    onClick={async () => {
                      setSyncing(true)
                      try {
                        const res = await liveApi.syncWebdav({
                          action: 'pull',
                          url: webdavUrl.trim(),
                          username: webdavUser.trim(),
                          password: webdavPass,
                        })
                        setNoteKind('info')
                        setNote(`已从 WebDAV 拉取恢复 ${res.data.rooms_restored ?? 0} 个房间`)
                      } catch {
                        setNoteKind('warn')
                        setNote('WebDAV 拉取失败，请检查地址和凭据')
                      } finally {
                        setSyncing(false)
                      }
                    }}
                    className="rounded-md border border-line bg-app-surface-2 px-3 py-1 text-[11px] text-ink disabled:opacity-40"
                  >
                    从 WebDAV 拉取
                  </button>
                </div>
              </div>
            </div>
          </div>
        </div>
      </div>
        </>
      )}
    </div>
  )
}
