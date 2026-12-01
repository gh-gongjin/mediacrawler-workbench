import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useQueryClient } from '@tanstack/react-query'
import {
  AlertCircle,
  Check,
  ExternalLink,
  Eye,
  EyeOff,
  Info,
  KeyRound,
  Loader2,
  QrCode,
  RefreshCw,
  Settings2,
  Trash2,
} from 'lucide-react'
import { Button } from '@/components/ui/button'
import { platformAuthApi, publishApi } from '@/lib/api'
import { usePublishAuthStatus, usePublishPlatforms } from '@/hooks/usePublish'
import { cn } from '@/lib/utils'
import type { PublishAuthorization } from '@/types/publish'

interface PublishSettingsPageProps {
  onGoPlatformConfig: (platform?: string) => void
  /** 发布页跳过来时带的平台码，进页面直接选中对应通道 */
  focusPlatform?: string
}

/** 发布平台码 → 本页左侧的通道 key */
const FOCUS_CHANNEL: Record<string, string> = {
  bilibili: 'bili',
  youtube: 'yt_api',
  douyin: 'douyin',
  xiaohongshu: 'xhs',
}

function errorText(error: unknown): string {
  const detail = (error as { response?: { data?: { detail?: unknown } } })?.response?.data
    ?.detail
  if (typeof detail === 'string') return detail
  if (detail && typeof detail === 'object') {
    const item = detail as { message?: string; detail?: string }
    return [item.message, item.detail].filter(Boolean).join('：')
  }
  return error instanceof Error ? error.message : String(error)
}

type Tone = 'good' | 'warn' | 'idle'

function toneOf(auth?: PublishAuthorization): Tone {
  if (!auth) return 'idle'
  if (auth.authorized) return 'good'
  return auth.state === 'missing' ? 'idle' : 'warn'
}

function StatePill({ tone, label }: { tone: Tone; label: string }) {
  return (
    <span
      className={cn(
        'flex-none rounded-full border px-2 py-[1px] text-[10.5px]',
        tone === 'good'
          ? 'border-good/25 bg-good-soft text-good'
          : tone === 'warn'
            ? 'border-warn/25 bg-warn-soft text-warn'
            : 'border-line bg-app-surface-2 text-ink-muted',
      )}
    >
      {label}
    </span>
  )
}

function InfoCell({ label, value, mono }: { label: string; value: string; mono?: boolean }) {
  return (
    <div className="min-w-0">
      <div className="text-[10.5px] uppercase tracking-[0.05em] text-ink-faint">{label}</div>
      <div className={cn('mt-0.5 truncate text-[12.5px] text-ink', mono && 'font-mono text-[11.5px]')}>
        {value || '—'}
      </div>
    </div>
  )
}

function fmtTime(value?: string) {
  if (!value) return ''
  const m = value.match(/^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})/)
  return m ? `${m[1]}/${m[2]}/${m[3]} ${m[4]}:${m[5]}` : value
}

function DetailRow({ label, value, mono }: { label: string; value: string; mono?: boolean }) {
  return (
    <div className="flex items-baseline gap-3 py-1 text-[12px]">
      <dt className="flex-none text-ink-muted">{label}</dt>
      <dd className={cn('ml-auto max-w-[72%] text-right text-ink-secondary', mono && 'font-mono text-[11px]')}>
        {value}
      </dd>
    </div>
  )
}

export function PublishSettingsPage({
  onGoPlatformConfig,
  focusPlatform = '',
}: PublishSettingsPageProps) {
  const { t } = useTranslation('publish')
  const queryClient = useQueryClient()
  const platformsQuery = usePublishPlatforms()
  const authQuery = usePublishAuthStatus()

  const [clientId, setClientId] = useState('')
  const [clientSecret, setClientSecret] = useState('')
  // 只有用户真的敲过 secret 才提交；否则一律传空让后端沿用已存值。
  // 浏览器密码管理器会把已存密码回显成圆点，直接提交会覆盖真密钥。
  const [secretEdited, setSecretEdited] = useState(false)
  const [showSecret, setShowSecret] = useState(false)
  const [biliCookies, setBiliCookies] = useState('')
  const [biliScanId, setBiliScanId] = useState('')
  const [selected, setSelected] = useState('yt_api')
  const [busy, setBusy] = useState('')
  const [message, setMessage] = useState('')
  const [isError, setIsError] = useState(false)

  // 从发布页点未登录平台跳进来：直接选中该通道，并把左侧行滚进视野
  useEffect(() => {
    const key = FOCUS_CHANNEL[focusPlatform]
    if (!key) return
    setSelected(key)
    requestAnimationFrame(() => {
      document
        .querySelector(`[data-settings-key="${key}"]`)
        ?.scrollIntoView({ block: 'nearest' })
    })
  }, [focusPlatform])

  const platforms = platformsQuery.data?.platforms ?? []
  const notes = platformsQuery.data?.notes ?? []
  const planned = platforms.filter((platform) => platform.planned)
  const auth = authQuery.data

  // 通道就绪/默认以 /platforms 为准（auth 快照只讲凭据，不讲「默认走哪个」）
  const ytChannels = platforms.find((platform) => platform.code === 'youtube')?.channels ?? []
  const ytDefault = ytChannels.find((item) => item.default)

  const savedClientId = auth?.youtube.api_v3.client_id || ''
  const savedMaskedId = auth?.youtube.api_v3.masked_client_id || ''
  useEffect(() => {
    // Client ID 不是秘密：回填已保存的值，避免空框让人以为凭据丢了
    if (savedClientId) setClientId((current) => current || savedClientId)
  }, [savedClientId])

  useEffect(() => {
    // 刷新页面后 secret 框不能变空：回填本机已存值（密码态显示为圆点）。
    // 标记保持「未编辑」，点保存时仍传空让后端沿用，不会重复提交。
    if (!savedMaskedId || clientSecret || secretEdited) return
    let cancelled = false
    void publishApi
      .youtubeSecret()
      .then(({ data }) => {
        if (cancelled) return
        setClientSecret(data.client_secret || '')
        setSecretEdited(false)
      })
      .catch(() => undefined)
    return () => {
      cancelled = true
    }
  }, [savedMaskedId, clientSecret, secretEdited])

  const refresh = () => {
    void queryClient.invalidateQueries({ queryKey: ['publish', 'platforms'] })
    void queryClient.invalidateQueries({ queryKey: ['publish', 'auth'] })
  }

  const run = async (name: string, action: () => Promise<void>, success: string) => {
    setBusy(name)
    setIsError(false)
    setMessage('')
    try {
      await action()
      setMessage(success)
      refresh()
    } catch (error) {
      setIsError(true)
      setMessage(errorText(error))
    } finally {
      setBusy('')
    }
  }

  const toggleSecret = async () => {
    if (showSecret) {
      setShowSecret(false)
      return
    }
    if (!clientSecret) {
      try {
        const { data } = await publishApi.youtubeSecret()
        setClientSecret(data.client_secret || '')
        // 取回的是已存值，不是用户输入，别让它被当成新 secret 提交
        setSecretEdited(false)
      } catch (error) {
        setIsError(true)
        setMessage(errorText(error))
        return
      }
    }
    setShowSecret(true)
  }

  const startAuth = () =>
    void run(
      'auth',
      async () => {
        const savedId = auth?.youtube.api_v3.masked_client_id
        // 已保存过就允许留空：后端保留原值，不会覆盖也不会清掉已有授权
        if (!savedId && (!clientId.trim() || !clientSecret.trim())) {
          throw new Error(t('settings.needClient'))
        }
        await publishApi.saveYoutubeClient(clientId.trim(), secretEdited ? clientSecret.trim() : '')
        // 保存后保留输入框内容，只把「已编辑」标记复位，避免下次误提交
        setSecretEdited(false)
        const response = await publishApi.startYoutubeAuth()
        window.open(response.data.auth_url, '_blank', 'noopener,noreferrer')
      },
      t('settings.authStarted'),
    )

  const revoke = () =>
    void run(
      'revoke',
      async () => {
        await publishApi.revokeYoutube()
      },
      t('settings.revoked'),
    )

  const saveBili = () =>
    void run(
      'bili',
      async () => {
        if (!biliCookies.trim()) throw new Error(t('settings.needCookies'))
        await publishApi.saveBilibiliCookies(biliCookies.trim())
        setBiliCookies('')
      },
      t('settings.saved'),
    )

  // 扫码登录：直接复用平台配置的 B站 登录窗口，拿到 cookie 后发布凭据自动就绪
  const startBiliScan = () =>
    void run(
      'biliScan',
      async () => {
        const { data } = await platformAuthApi.startScanLogin('bili')
        setBiliScanId(data.session_id)
      },
      t('settings.biliScanOpened'),
    )

  useEffect(() => {
    if (!biliScanId) return
    const timer = window.setInterval(async () => {
      try {
        const { data } = await platformAuthApi.scanLoginStatus(biliScanId)
        if (data.status === 'saved') {
          setBiliScanId('')
          setMessage(t('settings.biliScanDone'))
          setIsError(false)
          refresh()
        } else if (data.status === 'failed' || data.status === 'cancelled') {
          setBiliScanId('')
          setIsError(true)
          setMessage(data.message || t('settings.biliScanFailed'))
        }
      } catch {
        setBiliScanId('')
        setIsError(true)
        setMessage(t('settings.biliScanFailed'))
      }
    }, 2000)
    return () => window.clearInterval(timer)
  }, [biliScanId])

  const inputClass =
    'h-8 w-full rounded-lg border border-line bg-app-surface-2 px-2.5 text-[11.5px] text-ink placeholder:text-ink-faint focus:border-line-strong focus:outline-none focus:ring-2 focus:ring-ink/10'

  const ytReady = Boolean(auth?.youtube.api_v3.authorized)
  const studioReady = Boolean(auth?.youtube.studio.authorized)
  const biliReady = Boolean(auth?.bilibili.authorized)
  const dyReady = Boolean(auth?.douyin?.authorized)

  const readyCount = [ytReady, studioReady, biliReady, dyReady].filter(Boolean).length
  const pendingCount = 4 - readyCount

  const savedChips = [
    { key: 'yt_api', label: 'YouTube · Data API v3', tone: toneOf(auth?.youtube.api_v3) },
    { key: 'yt_studio', label: 'YouTube · Studio', tone: toneOf(auth?.youtube.studio) },
    { key: 'bili', label: '哔哩哔哩', tone: toneOf(auth?.bilibili) },
    { key: 'douyin', label: '抖音', tone: toneOf(auth?.douyin) },
  ]

  const rowClass = (key: string) =>
    cn(
      'relative flex w-full items-center gap-2 border-0 bg-transparent px-3.5 py-[7px] text-left text-[12.5px] text-ink transition-colors hover:bg-app-surface-2',
      selected === key && 'bg-app-surface-2',
    )

  const dotClass = (tone: Tone) =>
    cn(
      'h-1.5 w-1.5 flex-none rounded-full',
      tone === 'good' ? 'bg-good' : tone === 'warn' ? 'bg-warn' : 'bg-ink-faint/50',
    )

  const ListRow = ({
    id,
    name,
    hint,
    tone,
    state,
  }: {
    id: string
    name: string
    hint: string
    tone: Tone
    state: string
  }) => (
    <button
      type="button"
      data-settings-key={id}
      className={rowClass(id)}
      aria-selected={selected === id}
      onClick={() => setSelected(id)}
    >
      {selected === id && <span className="absolute left-0 h-6 w-0.5 rounded-r bg-ink" />}
      <span className={dotClass(tone)} />
      <span className="min-w-0 flex-1">
        <span className="flex items-center gap-1.5">
          <span className="truncate">{name}</span>
          {id === 'yt_api' && ytDefault && (
            <span className="flex-none rounded border border-info/30 bg-info-soft px-1 py-[0.5px] text-[9.5px] text-info">
              {t('settings.defaultTag')}
            </span>
          )}
        </span>
        <span className="mt-0.5 block truncate text-[10.5px] text-ink-faint">{hint}</span>
      </span>
      <span
        className={cn(
          'flex-none text-[11px]',
          tone === 'good' ? 'font-medium text-good' : tone === 'warn' ? 'text-warn' : 'text-ink-faint',
        )}
      >
        {state}
      </span>
    </button>
  )

  const plannedRows = planned.map((platform) => platform)

  return (
    <div className="flex h-full min-h-0 flex-col px-5 py-5 lg:px-7 lg:py-6">
      <header className="flex flex-none flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <h1 className="text-[17px] font-semibold tracking-tight text-ink">{t('settings.title')}</h1>
          <p className="mt-1 text-[12px] text-ink-muted">{t('settings.subtitle')}</p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <span className="flex items-center gap-2 rounded-full border border-line bg-app-surface px-2.5 py-1 text-[11px] text-ink-secondary">
            <span className="h-1.5 w-1.5 rounded-full bg-good" />
            <b className="font-medium text-ink">{readyCount}</b>
            {t('settings.readyCount')}
            {pendingCount > 0 && (
              <>
                <span className="text-ink-faint">·</span>
                <b className="font-medium text-warn">{pendingCount}</b>
                {t('settings.pendingCount')}
              </>
            )}
          </span>
          <button
            type="button"
            onClick={refresh}
            className="flex items-center gap-1 rounded-full border border-line bg-app-surface px-2.5 py-1 text-[11px] text-ink-secondary hover:text-ink"
          >
            <RefreshCw className="h-3 w-3" />
            {t('settings.refresh')}
          </button>
        </div>
      </header>

      <div className="mt-3 min-h-0 flex-1 overflow-y-auto pb-2">
        {message && (
          <div
            className={cn(
              'mb-2.5 flex items-start gap-2 rounded-lg border px-3 py-2 text-[11px] leading-4',
              isError
                ? 'border-bad/20 bg-bad-soft text-bad'
                : 'border-good/25 bg-good-soft text-good',
            )}
          >
            {isError ? (
              <AlertCircle className="mt-px h-3.5 w-3.5 flex-none" />
            ) : (
              <Check className="mt-px h-3.5 w-3.5 flex-none" />
            )}
            <span className="flex-1">{message}</span>
          </div>
        )}

        <div className="flex flex-wrap items-center gap-1.5 rounded-lg border border-line bg-app-surface px-3 py-2 text-[11.5px]">
          <span className="text-ink-muted">{t('settings.savedChannels')}</span>
          {savedChips.map((chip) => (
            <button
              key={chip.key}
              type="button"
              onClick={() => setSelected(chip.key)}
              className="flex items-center gap-1.5 rounded-full border border-line bg-app-surface-2 px-2.5 py-[2px] text-[11.5px] text-ink-secondary transition-colors hover:border-line-strong hover:text-ink"
            >
              <span className={dotClass(chip.tone)} />
              {chip.label}
            </button>
          ))}
        </div>

        <div className="mt-4 grid grid-cols-1 gap-4 lg:grid-cols-[268px_minmax(0,1fr)]">
          <aside className="panel self-start overflow-hidden">
            <div className="border-b border-line px-3.5 py-2 text-[11.5px] text-ink-muted">
              {t('settings.channelCount', {
                count: 4 + plannedRows.length,
                implemented: platformsQuery.data?.implemented_channels ?? 0,
              })}
            </div>

            <div className="px-3.5 pb-1 pt-2 text-[10.5px] uppercase tracking-[0.06em] text-ink-faint">
              {t('settings.groupDomestic')}
            </div>
            <ListRow
              id="bili"
              name="哔哩哔哩"
              hint={t('settings.biliChannel')}
              tone={toneOf(auth?.bilibili)}
              state={auth?.bilibili.label || t('settings.stateMissing')}
            />
            <ListRow
              id="douyin"
              name="抖音"
              hint={t('settings.douyinChannel')}
              tone={toneOf(auth?.douyin)}
              state={auth?.douyin?.label || t('settings.stateMissing')}
            />
            {plannedRows
              .filter((platform) => ['xhs', 'xiaohongshu'].includes(platform.code))
              .map((platform) => (
                <ListRow
                  key={platform.code}
                  id={platform.code}
                  name={platform.name}
                  hint={platform.unavailable_reason || t('settings.plannedHint')}
                  tone="idle"
                  state={t('settings.planned')}
                />
              ))}

            <div className="px-3.5 pb-1 pt-2 text-[10.5px] uppercase tracking-[0.06em] text-ink-faint">
              {t('settings.groupOverseas')}
            </div>
            <ListRow
              id="yt_api"
              name="YouTube · Data API v3"
              hint={t('settings.apiChannel')}
              tone={toneOf(auth?.youtube.api_v3)}
              state={auth?.youtube.api_v3.label || t('settings.stateMissing')}
            />
            <ListRow
              id="yt_studio"
              name="YouTube · Studio"
              hint={t('settings.studioChannel')}
              tone={toneOf(auth?.youtube.studio)}
              state={auth?.youtube.studio.label || t('settings.stateMissing')}
            />
            <div className="h-1" />
          </aside>

          <div className="min-w-0 space-y-3.5">
            {selected === 'yt_api' && (
              <>
                <section className="panel p-0">
                  <div className="flex flex-wrap items-center gap-2 px-4 pt-3.5">
                    <h2 className="text-[14px] font-semibold text-ink">YouTube · Data API v3</h2>
                    <StatePill
                      tone={toneOf(auth?.youtube.api_v3)}
                      label={auth?.youtube.api_v3.label || t('settings.stateMissing')}
                    />
                    {ytDefault && (
                      <span className="rounded-full border border-info/25 bg-info-soft px-2 py-[1px] text-[10.5px] text-info">
                        {t('settings.defaultTag')}
                      </span>
                    )}
                    <span className="ml-auto font-mono text-[11.5px] text-ink-faint">googleapis.com</span>
                    <div className="w-full text-[11px] leading-4 text-ink-muted">{t('settings.apiHint')}</div>
                  </div>

                  <div
                    className={cn(
                      'mx-4 mt-3 rounded-lg border px-3 py-2 text-[11.5px] leading-5',
                      ytReady
                        ? 'border-good/25 bg-good-soft text-good'
                        : 'border-warn/30 bg-warn-soft text-warn',
                    )}
                  >
                    {ytReady
                      ? t('settings.ytReadyBanner', { account: auth?.youtube.api_v3.account_name || '—' })
                      : t('settings.ytWarnBanner')}
                  </div>

                  <div className="mt-3.5 grid grid-cols-2 gap-x-5 gap-y-3 px-4 xl:grid-cols-4">
                    <InfoCell label={t('settings.loginMethod')} value={t('settings.oauthMethod')} />
                    <InfoCell label={t('settings.account')} value={auth?.youtube.api_v3.account_name || ''} />
                    <InfoCell label={t('settings.checkedAt')} value={fmtTime(auth?.youtube.api_v3.checked_at)} mono />
                    <InfoCell label={t('settings.lastChecked')} value={auth?.youtube.api_v3.label || ''} />
                  </div>

                  <dl className="mx-4 mt-3.5 border-t border-line pt-2.5">
                    <DetailRow label={t('settings.storeLocation')} value={t('settings.storeLocal')} />
                    <DetailRow
                      label="Client ID"
                      value={auth?.youtube.api_v3.client_id || auth?.youtube.api_v3.masked_client_id || ''}
                      mono
                    />
                  </dl>

                  {(auth?.youtube.api_v3.quota?.limit ?? 0) > 0 && (
                    <div className="mx-4 mt-3">
                      <div className="flex justify-between text-[11px] text-ink-muted">
                        <span>{t('settings.quota')}</span>
                        <span className="font-mono">
                          {auth?.youtube.api_v3.quota?.used ?? 0} / {auth?.youtube.api_v3.quota?.limit ?? 0}
                        </span>
                      </div>
                      <div className="mt-1.5 h-1 overflow-hidden rounded-full bg-app-surface-2">
                        <div
                          className="h-full rounded-full bg-ink"
                          style={{
                            width: `${Math.min(
                              100,
                              ((auth?.youtube.api_v3.quota?.used ?? 0) /
                                (auth?.youtube.api_v3.quota?.limit ?? 1)) *
                                100,
                            )}%`,
                          }}
                        />
                      </div>
                    </div>
                  )}

                  <div className="mt-3.5 flex flex-wrap items-center gap-2 border-t border-line px-4 py-2.5">
                    <Button
                      size="sm"
                      className="gap-1.5"
                      disabled={Boolean(busy)}
                      onClick={startAuth}
                    >
                      {busy === 'auth' ? (
                        <Loader2 className="h-3.5 w-3.5 animate-spin" />
                      ) : (
                        <ExternalLink className="h-3.5 w-3.5" />
                      )}
                      {auth?.youtube.api_v3.authorized
                        ? t('settings.reauthorize')
                        : t('settings.authorize')}
                    </Button>
                    <Button variant="outline" size="sm" className="gap-1.5" onClick={() => onGoPlatformConfig('yt')}>
                      <Settings2 className="h-3.5 w-3.5" />
                      {t('settings.goPlatformConfig')}
                    </Button>
                    <Button variant="outline" size="sm" className="gap-1.5" disabled={Boolean(busy)} onClick={revoke}>
                      <Trash2 className="h-3.5 w-3.5" />
                      {t('settings.revoke')}
                    </Button>
                  </div>
                </section>

                <section className="panel overflow-hidden">
                  <div className="grid grid-cols-1 divide-y divide-line md:grid-cols-2 md:divide-x md:divide-y-0">
                    <div className="p-3.5">
                      <div className="flex items-center gap-1.5">
                        <span className="text-[13px] font-medium text-ink">{t('settings.oauthCard')}</span>
                        <span className="rounded border border-line px-1.5 py-[1px] text-[10px] text-ink-faint">
                          {t('settings.defaultTag')}
                        </span>
                      </div>
                      <p className="mt-1.5 text-[11px] leading-[1.65] text-ink-muted">
                        {t('settings.oauthCardHint')}
                      </p>
                      <div className="mt-2.5 flex flex-wrap items-center gap-2">
                        <Button size="sm" disabled={Boolean(busy)} onClick={startAuth}>
                          {busy === 'auth' ? (
                            <Loader2 className="h-3.5 w-3.5 animate-spin" />
                          ) : (
                            <ExternalLink className="h-3.5 w-3.5" />
                          )}
                          {t('settings.reauthorize')}
                        </Button>
                        <span className="ml-auto text-[10.5px] text-ink-faint">{t('settings.oauthFootnote')}</span>
                      </div>
                    </div>

                    <div className="p-3.5">
                      <div className="text-[13px] font-medium text-ink">{t('settings.manualCard')}</div>
                      <p className="mt-1.5 text-[11px] leading-[1.65] text-ink-muted">
                        {t('settings.manualCardHint')}
                      </p>
                      <div className="mt-2 flex flex-col gap-1.5">
                        <input
                          className={inputClass}
                          value={clientId}
                          onChange={(event) => setClientId(event.target.value)}
                          placeholder={t('settings.clientId')}
                          aria-label={t('settings.clientId')}
                        />
                        <div className="relative">
                          <input
                            className={cn(inputClass, 'pr-9')}
                            type={showSecret ? 'text' : 'password'}
                            name="yt-client-secret"
                            autoComplete="new-password"
                            value={clientSecret}
                            onChange={(event) => {
                              setClientSecret(event.target.value)
                              setSecretEdited(true)
                            }}
                            placeholder={t('settings.clientSecret')}
                            aria-label={t('settings.clientSecret')}
                          />
                          <button
                            type="button"
                            onClick={() => void toggleSecret()}
                            aria-label={
                              showSecret ? t('settings.hideSecret') : t('settings.showSecret')
                            }
                            title={showSecret ? t('settings.hideSecret') : t('settings.showSecret')}
                            className="absolute inset-y-0 right-1.5 flex w-7 items-center justify-center rounded text-ink-faint transition-colors hover:text-ink-secondary"
                          >
                            {showSecret ? (
                              <EyeOff className="h-3.5 w-3.5" />
                            ) : (
                              <Eye className="h-3.5 w-3.5" />
                            )}
                          </button>
                        </div>
                      </div>
                      {clientId.trim() &&
                        !clientId.trim().toLowerCase().endsWith('.apps.googleusercontent.com') && (
                          <div className="mt-1 text-[10.5px] leading-4 text-warn">
                            {t('settings.clientIdFormat')}
                          </div>
                        )}
                      <div className="mt-2 flex flex-wrap items-center gap-2">
                        <Button size="sm" variant="outline" disabled={Boolean(busy)} onClick={startAuth}>
                          {busy === 'auth' ? (
                            <Loader2 className="h-3.5 w-3.5 animate-spin" />
                          ) : (
                            <KeyRound className="h-3.5 w-3.5" />
                          )}
                          {t('settings.save')}
                        </Button>
                        {auth?.youtube.api_v3.masked_client_id && (
                          <span className="ml-auto text-[10.5px] text-ink-faint">
                            {t('settings.clientSavedShort', { id: auth.youtube.api_v3.masked_client_id })}
                          </span>
                        )}
                      </div>
                    </div>
                  </div>
                </section>
              </>
            )}

            {selected === 'yt_studio' && (
              <section className="panel p-0">
                <div className="flex flex-wrap items-center gap-2 px-4 pt-3.5">
                  <h2 className="text-[14px] font-semibold text-ink">YouTube · Studio</h2>
                  <StatePill
                    tone={toneOf(auth?.youtube.studio)}
                    label={auth?.youtube.studio.label || t('settings.stateMissing')}
                  />
                  <span className="ml-auto font-mono text-[11.5px] text-ink-faint">studio.youtube.com</span>
                  <div className="w-full text-[11px] leading-4 text-ink-muted">{t('settings.studioHint')}</div>
                </div>

                <div
                  className={cn(
                    'mx-4 mt-3 rounded-lg border px-3 py-2 text-[11.5px] leading-5',
                    studioReady
                      ? 'border-good/25 bg-good-soft text-good'
                      : 'border-warn/30 bg-warn-soft text-warn',
                  )}
                >
                  {studioReady ? t('settings.studioReadyBanner') : t('settings.studioWarnBanner')}
                </div>

                <div className="mt-3.5 grid grid-cols-2 gap-x-5 gap-y-3 px-4 xl:grid-cols-4">
                  <InfoCell label={t('settings.loginMethod')} value={t('settings.studioMethod')} />
                  <InfoCell label={t('settings.account')} value={auth?.youtube.studio.account_name || ''} />
                  <InfoCell label={t('settings.checkedAt')} value={fmtTime(auth?.youtube.studio.checked_at)} mono />
                  <InfoCell label={t('settings.lastChecked')} value={auth?.youtube.studio.label || ''} />
                </div>

                <dl className="mx-4 mt-3.5 border-t border-line pt-2.5">
                  <DetailRow label={t('settings.capabilityDiff')} value={t('settings.studioDiffValue')} />
                </dl>

                <div className="mt-3.5 flex flex-wrap items-center gap-2 border-t border-line px-4 py-2.5">
                  <Button size="sm" className="gap-1.5" onClick={() => onGoPlatformConfig('yt')}>
                    <Settings2 className="h-3.5 w-3.5" />
                    {t('settings.goPlatformConfig')}
                  </Button>
                  <Button size="sm" variant="outline" className="gap-1.5" onClick={refresh}>
                    <RefreshCw className="h-3.5 w-3.5" />
                    {t('settings.refresh')}
                  </Button>
                </div>
              </section>
            )}

            {selected === 'bili' && (
              <>
                <section className="panel p-0">
                  <div className="flex flex-wrap items-center gap-2 px-4 pt-3.5">
                    <h2 className="text-[14px] font-semibold text-ink">哔哩哔哩</h2>
                    <StatePill
                      tone={toneOf(auth?.bilibili)}
                      label={auth?.bilibili.label || t('settings.stateMissing')}
                    />
                    <span className="ml-auto font-mono text-[11.5px] text-ink-faint">bilibili.com</span>
                    <div className="w-full text-[11px] leading-4 text-ink-muted">{t('settings.biliChannel')}</div>
                  </div>

                  <div
                    className={cn(
                      'mx-4 mt-3 flex flex-wrap items-center gap-2 rounded-lg border px-3 py-2 text-[11.5px] leading-5',
                      biliReady
                        ? 'border-good/25 bg-good-soft text-good'
                        : 'border-warn/30 bg-warn-soft text-warn',
                    )}
                  >
                    <span className="min-w-0 flex-1">
                      {biliReady
                        ? t('settings.biliReadyBanner', { account: auth?.bilibili.account_name || '—' })
                        : t('settings.biliWarnBanner')}
                    </span>
                    {!biliReady && (
                      <Button
                        size="sm"
                        disabled={busy === 'biliScan' || Boolean(biliScanId)}
                        onClick={startBiliScan}
                      >
                        {biliScanId ? t('settings.biliScanWaiting') : t('settings.biliScanLogin')}
                      </Button>
                    )}
                  </div>

                  <div className="mt-3.5 grid grid-cols-2 gap-x-5 gap-y-3 px-4 xl:grid-cols-4">
                    <InfoCell label={t('settings.loginMethod')} value={t('settings.scanMethod')} />
                    <InfoCell label={t('settings.account')} value={auth?.bilibili.account_name || ''} mono />
                    <InfoCell label={t('settings.checkedAt')} value={fmtTime(auth?.bilibili.checked_at)} mono />
                    <InfoCell label={t('settings.lastChecked')} value={auth?.bilibili.label || ''} />
                  </div>

                  <dl className="mx-4 mt-3.5 border-t border-line pt-2.5">
                    <DetailRow label={t('settings.storeLocation')} value={t('settings.storeBili')} />
                    <DetailRow label={t('settings.requiredFields')} value={t('settings.biliFieldsValue')} />
                  </dl>

                  <div className="mt-3.5 flex flex-wrap items-center gap-2 border-t border-line px-4 py-2.5">
                    <Button
                      size="sm"
                      className="gap-1.5"
                      disabled={busy === 'biliScan' || Boolean(biliScanId)}
                      onClick={startBiliScan}
                    >
                      {busy === 'biliScan' || biliScanId ? (
                        <Loader2 className="h-3.5 w-3.5 animate-spin" />
                      ) : (
                        <QrCode className="h-3.5 w-3.5" />
                      )}
                      {biliScanId ? t('settings.biliScanWaiting') : t('settings.biliScanLogin')}
                    </Button>
                    <Button size="sm" variant="outline" className="gap-1.5" onClick={refresh}>
                      <RefreshCw className="h-3.5 w-3.5" />
                      {t('settings.refresh')}
                    </Button>
                  </div>
                </section>

                <section className="panel overflow-hidden">
                  <div className="grid grid-cols-1 divide-y divide-line md:grid-cols-2 md:divide-x md:divide-y-0">
                    <div className="p-3.5">
                      <div className="flex items-center gap-1.5">
                        <span className="text-[13px] font-medium text-ink">{t('settings.scanCard')}</span>
                        <span className="rounded border border-line px-1.5 py-[1px] text-[10px] text-ink-faint">
                          {t('settings.defaultTag')}
                        </span>
                      </div>
                      <p className="mt-1.5 text-[11px] leading-[1.65] text-ink-muted">
                        {t('settings.scanCardHint')}
                      </p>
                      <div className="mt-2.5 flex flex-wrap items-center gap-2">
                        <Button
                          size="sm"
                          disabled={busy === 'biliScan' || Boolean(biliScanId)}
                          onClick={startBiliScan}
                        >
                          {busy === 'biliScan' || biliScanId ? (
                            <Loader2 className="h-3.5 w-3.5 animate-spin" />
                          ) : (
                            <QrCode className="h-3.5 w-3.5" />
                          )}
                          {biliScanId ? t('settings.biliScanWaiting') : t('settings.biliScanLogin')}
                        </Button>
                      </div>
                    </div>

                    <div className="p-3.5">
                      <div className="text-[13px] font-medium text-ink">{t('settings.cookieCard')}</div>
                      <p className="mt-1.5 text-[11px] leading-[1.65] text-ink-muted">
                        {t('settings.cookieCardHint')}
                      </p>
                      <textarea
                        className={cn(inputClass, 'mt-2 h-20 resize-y py-2 font-mono text-[10.5px]')}
                        value={biliCookies}
                        onChange={(event) => setBiliCookies(event.target.value)}
                        placeholder="SESSDATA=...; bili_jct=...; DedeUserID=..."
                        aria-label={t('settings.biliCookies')}
                      />
                      <div className="mt-2 flex flex-wrap items-center gap-2">
                        <Button size="sm" variant="outline" className="gap-1.5" disabled={Boolean(busy)} onClick={saveBili}>
                          {busy === 'bili' ? (
                            <Loader2 className="h-3.5 w-3.5 animate-spin" />
                          ) : (
                            <KeyRound className="h-3.5 w-3.5" />
                          )}
                          {t('settings.save')}
                        </Button>
                      </div>
                    </div>
                  </div>
                </section>
              </>
            )}

            {selected === 'douyin' && (
              <section className="panel p-0">
                <div className="flex flex-wrap items-center gap-2 px-4 pt-3.5">
                  <h2 className="text-[14px] font-semibold text-ink">抖音</h2>
                  <StatePill
                    tone={toneOf(auth?.douyin)}
                    label={auth?.douyin?.label || t('settings.stateMissing')}
                  />
                  <span className="ml-auto font-mono text-[11.5px] text-ink-faint">
                    creator.douyin.com
                  </span>
                  <div className="w-full text-[11px] leading-4 text-ink-muted">{t('settings.douyinHint')}</div>
                </div>

                <div
                  className={cn(
                    'mx-4 mt-3 rounded-lg border px-3 py-2 text-[11.5px] leading-5',
                    dyReady
                      ? 'border-good/25 bg-good-soft text-good'
                      : 'border-warn/30 bg-warn-soft text-warn',
                  )}
                >
                  {dyReady ? t('settings.douyinReadyBanner') : t('settings.douyinWarnBanner')}
                </div>

                <div className="mt-3.5 grid grid-cols-2 gap-x-5 gap-y-3 px-4 xl:grid-cols-4">
                  <InfoCell label={t('settings.loginMethod')} value={t('settings.douyinMethod')} />
                  <InfoCell label={t('settings.account')} value={auth?.douyin?.account_name || ''} />
                  <InfoCell label={t('settings.checkedAt')} value={fmtTime(auth?.douyin?.checked_at)} mono />
                  <InfoCell label={t('settings.lastChecked')} value={auth?.douyin?.label || ''} />
                </div>

                <dl className="mx-4 mt-3.5 border-t border-line pt-2.5">
                  <DetailRow label={t('settings.capabilityDiff')} value={t('settings.douyinDiffValue')} />
                </dl>

                <div className="mt-3.5 flex flex-wrap items-center gap-2 border-t border-line px-4 py-2.5">
                  <Button size="sm" className="gap-1.5" onClick={() => onGoPlatformConfig('dy')}>
                    <Settings2 className="h-3.5 w-3.5" />
                    {t('settings.goPlatformConfig')}
                  </Button>
                  <Button size="sm" variant="outline" className="gap-1.5" onClick={refresh}>
                    <RefreshCw className="h-3.5 w-3.5" />
                    {t('settings.refresh')}
                  </Button>
                </div>
              </section>
            )}

            {['xhs', 'xiaohongshu'].includes(selected) && (
              <section className="panel p-4">
                <div className="flex flex-wrap items-center gap-2">
                  <h2 className="text-[14px] font-semibold text-ink">
                    {planned.find((platform) => platform.code === selected)?.name || selected}
                  </h2>
                  <StatePill tone="idle" label={t('settings.planned')} />
                </div>
                <p className="mt-2 text-[11.5px] leading-[1.7] text-ink-muted">{t('settings.plannedCard')}</p>
              </section>
            )}
          </div>
        </div>

        <section className="mt-4 rounded-xl border border-line bg-app-surface px-4 py-3">
          <h2 className="text-[13px] font-semibold text-ink">{t('settings.notes')}</h2>
          <ul className="mt-1.5 flex flex-col gap-1.5">
            {[t('settings.ytOauth'), t('settings.biliJct'), ...notes].map((note) => (
              <li key={note} className="flex items-start gap-1.5 text-[11px] leading-5 text-ink-secondary">
                <Info className="mt-1 h-3 w-3 flex-none text-ink-faint" />
                <span>{note}</span>
              </li>
            ))}
          </ul>
        </section>
      </div>
    </div>
  )
}
