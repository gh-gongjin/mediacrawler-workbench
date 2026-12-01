import { useEffect, useMemo, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { ScanLoginDialog } from '@/components/platform/ScanLoginDialog'
import { PlatformRunOptions } from '@/components/platform/PlatformRunOptions'
import {
  useCancelScanLogin,
  useCheckAllPlatformAuth,
  useCheckPlatformAccount,
  useCheckPlatformAuth,
  useConfirmScanLogin,
  useCreatePlatformAccount,
  useDeletePlatformAccount,
  useDeletePlatformAuth,
  usePlatformAuthList,
  useSavePlatformCookie,
  useSetDefaultPlatformAccount,
  useStartScanLogin,
  useUpdatePlatformAccount,
} from '@/hooks/usePlatformAuth'
import { platformAuthApi, downloadApi } from '@/lib/api'
import { formatRecordDate } from '@/lib/format'
import { textareaClass } from '@/lib/styles'
import { cn } from '@/lib/utils'
import { usePlatformConfigStore } from '@/store/platformConfigStore'
import { useCrawlerStore } from '@/store/crawlerStore'
import type { PlatformAuthEntry, PlatformAuthGroup, ScanLoginSession } from '@/types/platformAuth'

const GROUP_ORDER: PlatformAuthGroup[] = ['domestic', 'foreign', 'video_site']

export function PlatformConfigPage() {
  const { t, i18n } = useTranslation('platformConfig')
  const { t: tc } = useTranslation('common')
  const { t: tv } = useTranslation('videoSite')
  const { data, isLoading } = usePlatformAuthList()
  const platform = usePlatformConfigStore((state) => state.platform)
  const setPlatform = usePlatformConfigStore((state) => state.setPlatform)

  const save = useSavePlatformCookie()
  const remove = useDeletePlatformAuth()
  const check = useCheckPlatformAuth()
  const checkAll = useCheckAllPlatformAuth()
  const startScan = useStartScanLogin()
  const confirmScan = useConfirmScanLogin()
  const cancelScan = useCancelScanLogin()
  const createAccount = useCreatePlatformAccount()
  const deleteAccount = useDeletePlatformAccount()
  const setDefaultAccount = useSetDefaultPlatformAccount()
  const checkAccount = useCheckPlatformAccount()
  const updateAccount = useUpdatePlatformAccount()
  const queryClient = useQueryClient()

  const [cookieText, setCookieText] = useState('')
  const [account, setAccount] = useState('')
  const [deleteOpen, setDeleteOpen] = useState(false)
  const [scanOpen, setScanOpen] = useState(false)
  const [scanSession, setScanSession] = useState<ScanLoginSession | null>(null)
  const [activeAccountId, setActiveAccountId] = useState('')
  const [accountOpen, setAccountOpen] = useState(false)
  const [newName, setNewName] = useState('')
  const [newAccount, setNewAccount] = useState('')
  const [newCookie, setNewCookie] = useState('')
  const [accountToDelete, setAccountToDelete] = useState<PlatformAuthEntry | null>(null)
  const [renameTarget, setRenameTarget] = useState<PlatformAuthEntry | null>(null)
  const [renameName, setRenameName] = useState('')
  const [openingVideoLogin, setOpeningVideoLogin] = useState(false)
  const videoLoginOpenedRef = useRef(false)

  const entries = data ?? []
  const entry = useMemo(
    () => entries.find((item) => item.platform === platform) ?? entries[0],
    [entries, platform],
  )
  // 视频站不按账号存凭据，登录态直接读本机浏览器会话
  const isVideoSite = entry?.group === 'video_site'
  // 旧版后端的接口响应里没有 accounts 字段（平台级凭据直接在 entry 上）。
  // 这时用 entry 本身合成一个账号槽，避免「已登录」和「账号(0)/还没有账号」
  // 同屏自相矛盾；新版后端且平台确实没有账号时才显示空态。
  const accounts = useMemo(() => {
    if (!entry || entry.group === 'video_site') return []
    const listed = entry.accounts ?? []
    if (listed.length > 0) return listed
    if (entry.account_id || entry.configured) return [{ ...entry, is_default: true }]
    return []
  }, [entry])
  // 选中账号：选中的被删/切平台后回落到默认账号
  const activeAccount = useMemo(() => {
    if (!entry) return undefined
    if (accounts.length === 0) return entry
    return (
      accounts.find((item) => item.account_id === activeAccountId) ??
      accounts.find((item) => item.account_id === entry.default_account_id) ??
      accounts[0]
    )
  }, [entry, accounts, activeAccountId])
  const activeAccountKey = activeAccount?.account_id ?? ''

  useEffect(() => {
    setActiveAccountId(activeAccountKey)
  }, [entry?.platform, activeAccountKey])
  // 该平台采集进行中时锁住「运行选项」，避免与运行中的配置脱节
  const platformRunStatus = useCrawlerStore(
    (state) => (entry?.platform ? state.runs[entry.platform]?.status : undefined),
  )

  const scanStatus = scanSession?.status
  const scanActive = scanStatus === 'starting' || scanStatus === 'waiting'
  const scanForEntry = scanActive && scanSession?.platform === entry?.platform

  // 切平台 / 切账号时把编辑框还原成该账号已保存的掩码预览
  useEffect(() => {
    setCookieText(activeAccount?.cookie_preview ?? '')
    setAccount(activeAccount?.account ?? '')
  }, [entry?.platform, activeAccount?.account_id, activeAccount?.cookie_preview, activeAccount?.account])

  const scanSessionRef = useRef<ScanLoginSession | null>(null)
  const notifiedRef = useRef<string | null>(null)
  const closeTimerRef = useRef<number | null>(null)
  useEffect(() => {
    scanSessionRef.current = scanSession
  }, [scanSession])

  // 登录态存好后让「已保存登录态」停留一小会儿再收掉弹窗
  const closeAfterSaved = () => {
    if (closeTimerRef.current !== null) return
    closeTimerRef.current = window.setTimeout(() => {
      closeTimerRef.current = null
      setScanOpen(false)
    }, 1200)
  }
  const clearCloseTimer = () => {
    if (closeTimerRef.current === null) return
    window.clearTimeout(closeTimerRef.current)
    closeTimerRef.current = null
  }
  useEffect(
    () => () => {
      if (closeTimerRef.current !== null) window.clearTimeout(closeTimerRef.current)
    },
    [],
  )

  // 登录窗口切回本页时自动校验一次，省得用户再点按钮
  useEffect(() => {
    const target = entry?.platform
    const onFocus = () => {
      if (!videoLoginOpenedRef.current || !target || !isVideoSite) return
      videoLoginOpenedRef.current = false
      check.mutate(target)
    }
    window.addEventListener('focus', onFocus)
    return () => window.removeEventListener('focus', onFocus)
  }, [entry?.platform, isVideoSite, check])

  const notifySaved = (session: ScanLoginSession) => {
    if (notifiedRef.current === session.session_id) return
    notifiedRef.current = session.session_id
    queryClient.invalidateQueries({ queryKey: ['platformAuth'] })
    toast.success(t('toast.scanSaved', { platform: session.platform }))
  }

  // 扫码登录期间轮询会话状态：二维码与登录结果都靠它回显
  useEffect(() => {
    const sessionId = scanSession?.session_id
    if (!scanOpen || !sessionId || !scanActive) return
    const timer = window.setInterval(async () => {
      try {
        const { data: next } = await platformAuthApi.scanLoginStatus(sessionId)
        setScanSession(next)
        if (next.status === 'saved') {
          notifySaved(next)
          closeAfterSaved()
        }
      } catch {
        setScanSession((prev) =>
          prev ? { ...prev, status: 'failed', message: t('scan.expired') } : prev,
        )
      }
    }, 2000)
    return () => window.clearInterval(timer)
  }, [scanOpen, scanSession?.session_id, scanActive, queryClient, t])

  const handleStartScan = () => {
    if (!entry?.supports_scan) return
    notifiedRef.current = null
    clearCloseTimer()
    startScan.mutate(
      { platform: entry.platform, accountId: activeAccount?.account_id ?? '' },
      {
        onSuccess: (session) => {
          setScanSession(session)
          setScanOpen(true)
        },
      },
    )
  }

  const handleConfirmScan = () => {
    const sessionId = scanSessionRef.current?.session_id
    if (!sessionId) return
    confirmScan.mutate(sessionId, {
      onSuccess: (session) => {
        setScanSession(session)
        if (session.status === 'saved') {
          notifySaved(session)
          closeAfterSaved()
        } else if (session.status !== 'failed' && session.status !== 'cancelled') {
          toast.info(session.message || t('scan.notReady'))
        }
      },
    })
  }

  const handleCancelScan = () => {
    const sessionId = scanSessionRef.current?.session_id
    clearCloseTimer()
    setScanOpen(false)
    if (!sessionId) return
    cancelScan.mutate(sessionId, {
      onSuccess: (session) => setScanSession(session),
    })
  }

  const nameOf = (item: PlatformAuthEntry) =>
    item.group === 'video_site'
      ? tv(`platform.${item.platform}`, { defaultValue: item.platform })
      : tc(`platform.${item.platform}`, { defaultValue: item.platform })

  const configuredEntries = useMemo(
    () => entries.filter((item) => item.configured && item.state === 'saved'),
    [entries],
  )
  const configuredCount = configuredEntries.length
  const incompleteCount = entries.filter(
    (item) => item.state === 'incomplete' || item.state === 'expired',
  ).length

  if (!entry) {
    return (
      <div className="h-full overflow-y-auto">
        <div className="w-full px-5 py-5 lg:px-7 lg:py-6">
          <header className="mb-4">
            <h1 className="text-[17px] font-semibold tracking-tight text-ink">
              {t('page.title')}
            </h1>
          </header>
          <div className="panel p-4 text-[12.5px] text-ink-muted">
            {isLoading ? t('page.loading') : t('page.empty')}
          </div>
        </div>
      </div>
    )
  }

  const masked = cookieText.includes('***') || cookieText.includes('自动保存')
  const canSave = cookieText.trim().length > 0 && !masked && !save.isPending
  // 平台卡片里凡是「某个登录态」的字段都以当前选中账号为准
  const current = activeAccount ?? entry

  const handleSave = () => {
    if (!canSave) return
    save.mutate(
      {
        platform: entry.platform,
        cookies: cookieText.trim(),
        account: account.trim(),
        accountId: activeAccount?.account_id ?? '',
      },
      {
        onSuccess: () => {
          setCookieText('')
          setAccount('')
        },
      },
    )
  }

  const handleCreateAccount = () => {
    if (!newName.trim() && !newCookie.trim()) return
    createAccount.mutate(
      {
        platform: entry.platform,
        name: newName.trim(),
        account: newAccount.trim(),
        cookies: newCookie.trim(),
      },
      {
        onSuccess: (created) => {
          setAccountOpen(false)
          setNewName('')
          setNewAccount('')
          setNewCookie('')
          if (created?.data?.account_id) setActiveAccountId(created.data.account_id)
        },
      },
    )
  }

  const handleCheckActive = () => {
    if (!entry) return
    if (activeAccount?.account_id) {
      checkAccount.mutate({ platform: entry.platform, accountId: activeAccount.account_id })
    } else {
      check.mutate(entry.platform)
    }
  }

  const handleOpenVideoLogin = async () => {
    if (!entry || !entry.supports_browser_login || openingVideoLogin) return
    setOpeningVideoLogin(true)
    try {
      await downloadApi.openBrowser(entry.login_url ?? '')
      videoLoginOpenedRef.current = true
      toast.success(t('card.browserOpened'))
    } catch (error) {
      const detail = (error as { response?: { data?: { detail?: unknown } } }).response?.data?.detail
      const message =
        typeof detail === 'string' && detail.trim()
          ? detail
          : (error as Error)?.message || t('card.browserOpened')
      toast.error(t('card.browserOpenFailed', { message }))
    } finally {
      setOpeningVideoLogin(false)
    }
  }

  const handleDeleteAccount = () => {
    if (!entry || !accountToDelete?.account_id) return
    deleteAccount.mutate(
      { platform: entry.platform, accountId: accountToDelete.account_id },
      {
        onSuccess: () => {
          setAccountToDelete(null)
          setActiveAccountId('')
        },
      },
    )
  }

  const handleRenameAccount = () => {
    if (!entry || !renameTarget?.account_id) return
    const clean = renameName.trim()
    if (!clean) return
    updateAccount.mutate(
      { platform: entry.platform, accountId: renameTarget.account_id, name: clean },
      { onSuccess: () => setRenameTarget(null) },
    )
  }

  // cookie 有效但读接口被拒（抖音 200 + 空 body）：不能再显示成一切正常
  const apiBlocked = (item: PlatformAuthEntry) =>
    item.state === 'saved' && item.api_check === 'blocked'

  const statusPill = (item: PlatformAuthEntry) => {
    if (item.state === 'saved') {
      return apiBlocked(item)
        ? 'border-warn/25 bg-warn-soft text-warn'
        : 'border-good/25 bg-good-soft text-good'
    }
    if (item.state === 'expired') {
      return 'border-bad/25 bg-bad-soft text-bad'
    }
    if (item.state === 'incomplete') {
      return 'border-warn/25 bg-warn-soft text-warn'
    }
    return 'border-line bg-app-surface-2 text-ink-muted'
  }

  const isEn = i18n.language.startsWith('en')
  const isKo = i18n.language.startsWith('ko')
  const trText = (zh: string, en: string, ko: string) => (isEn ? en : isKo ? ko : zh)

  const statusText = (item: PlatformAuthEntry) => {
    if (item.state === 'not_required') return t('state.notRequired')
    if (item.state === 'saved') {
      if (apiBlocked(item)) return t('state.savedApiBlocked')
      if (item.group === 'video_site') return t('state.savedBrowser')
      return item.source === 'scan'
        ? trText('已登录 (扫码)', 'Logged in (QR)', '로그인됨 (QR)')
        : t('state.saved')
    }
    if (item.state === 'expired') return t('state.expired', { defaultValue: '已失效' })
    if (item.state === 'incomplete') return t('state.incomplete')
    return t('state.missing')
  }

  const dotClass = (item: PlatformAuthEntry) => {
    if (item.state === 'saved') return apiBlocked(item) ? 'bg-warn' : 'bg-good'
    if (item.state === 'expired') return 'bg-bad'
    if (item.state === 'incomplete') return 'bg-warn'
    return 'bg-line-strong'
  }

  const profileText = (item: PlatformAuthEntry) => {
    if (item.group === 'video_site') {
      if (item.state === 'not_required') return t('profile.notApplicable')
      if (item.state === 'saved') return t('profile.valid')
      if (item.state === 'expired') return t('profile.missing')
      return t('profile.unknown')
    }
    if (!item.supports_scan && item.group !== 'domestic') return t('profile.notApplicable')
    if (item.profile_logged_in === null) return t('profile.unknown')
    return item.profile_logged_in ? t('profile.valid') : t('profile.missing')
  }

  // 有的平台窗口里没有二维码，要用户自己输账号：文案与二维码框都得换掉
  const scanIsBrowserLogin = entry?.scan_mode === 'browser'

  const scanReason = () => {
    if (entry.supports_scan) {
      return scanIsBrowserLogin ? t('card.scanBrowserHint') : t('card.scanPlanned')
    }
    if (entry.supports_cookie) return t('card.scanCookieOnly')
    return t('card.scanNoBrowser')
  }

  // 读接口的真实可用性，附在「检测结果」行末尾；没有探测结果时不显示
  const apiSuffix = () => {
    if (activeAccount?.api_check === 'ok') return t('check.apiOk')
    if (activeAccount?.api_check === 'blocked') {
      return activeAccount.api_reason
        ? `${t('check.apiBlocked')}：${activeAccount.api_reason}`
        : t('check.apiBlocked')
    }
    if (activeAccount?.api_check === 'unknown') return t('check.apiUnknown')
    return ''
  }

  const checkResult = () => {
    if (!activeAccount?.checked_at) return t('card.neverChecked')
    const stamp = formatRecordDate(activeAccount.checked_at, i18n.language)
    let base = stamp
    if (activeAccount.cookie_check === 'ok') base = `${stamp} · ${t('check.cookieOk')}`
    else if (activeAccount.cookie_check === 'expired') {
      base = `${stamp} · ${activeAccount.expired_reason || t('check.cookieExpired', { defaultValue: '登录态已失效，请重新登录' })}`
    } else if (activeAccount.cookie_check === 'incomplete') base = `${stamp} · ${t('check.cookieIncomplete')}`
    else if (activeAccount.cookie_check === 'unknown') base = `${stamp} · ${t('check.cookieUnknown')}`
    const api = apiSuffix()
    return api ? `${base} · ${api}` : base
  }

  return (
    <div className="h-full overflow-y-auto">
      <div className="w-full px-5 py-5 lg:px-7 lg:py-6">
        <header className="mb-3 flex items-start justify-between gap-4">
          <div className="min-w-0">
            <h1 className="text-[17px] font-semibold tracking-tight text-ink">
              {t('page.title')}
            </h1>
          </div>
          <div className="flex flex-shrink-0 items-center gap-2.5 pt-0.5">
            <span className="text-[11.5px] font-medium text-ink">
              {t('summary.configured', { count: configuredCount })}
            </span>
            {incompleteCount > 0 && (
              <span className="rounded-full border border-warn/25 bg-warn-soft px-2 py-[2px] text-[11px] text-warn">
                {t('summary.incomplete', { count: incompleteCount })}
              </span>
            )}
            <Button
              variant="outline"
              size="sm"
              disabled={checkAll.isPending}
              onClick={() => checkAll.mutate()}
            >
              {checkAll.isPending ? t('action.checking') : t('action.checkAll')}
            </Button>
          </div>
        </header>

        {/* 直观展示具体哪些平台已配置凭证，点击可直接切换 */}
        <div className="mb-4 flex flex-wrap items-center gap-2 rounded-lg border border-line bg-app-surface px-3.5 py-2.5 text-[12px]">
          <span className="font-medium text-ink-secondary">
            {trText('已保存凭证的平台：', 'Configured Platforms:', '자격 증명이 저장된 플랫폼:')}
          </span>
          {configuredEntries.length > 0 ? (
            configuredEntries.map((item) => (
              <button
                key={item.platform}
                type="button"
                onClick={() => setPlatform(item.platform)}
                className={cn(
                  'inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-[11.5px] font-medium transition-colors',
                  item.state === 'saved'
                    ? 'border-good/30 bg-good-soft text-good hover:bg-good/15'
                    : 'border-warn/30 bg-warn-soft text-warn hover:bg-warn/15',
                  item.platform === entry.platform && 'ring-2 ring-good/30',
                )}
              >
                <span
                  className={cn(
                    'h-1.5 w-1.5 rounded-full',
                    item.state === 'saved' ? 'bg-good' : 'bg-warn',
                  )}
                />
                <span>{nameOf(item)}</span>
                <span className="opacity-80">
                  ·{' '}
                  {item.group === 'video_site'
                    ? trText('浏览器登录', 'Browser Login', '브라우저 로그인')
                    : item.source === 'scan'
                      ? trText('扫码自动保存', 'QR Scan Saved', 'QR 스캔 저장됨')
                      : trText('已配 Cookie', 'Cookie Saved', '쿠키 저장됨')}
                </span>
              </button>
            ))
          ) : (
            <span className="text-ink-muted">
              {trText(
                '暂无已保存凭证的平台（在下方点击「扫码登录」完成一次扫码，系统会自动把全部凭证保存在此并长期复用）',
                'No platform credentials saved yet (scan QR code below once and all credentials will be saved automatically).',
                '저장된 플랫폼 자격 증명이 없습니다 (아래에서 QR 코드로 한 번 로그인하면 자격 증명이 자동으로 저장됩니다).',
              )}
            </span>
          )}
        </div>

        <div className="grid items-start gap-4 lg:grid-cols-[248px_minmax(0,1fr)]">
          <aside className="panel overflow-hidden">
            <div className="border-b border-line px-3.5 py-2.5 text-[11.5px] text-ink-muted">
              {t('rail.total', { count: entries.length })}
            </div>
            <div className="max-h-[calc(100vh-240px)] overflow-y-auto py-1">
              {GROUP_ORDER.map((group) => {
                const items = entries.filter((item) => item.group === group)
                if (items.length === 0) return null
                return (
                  <div key={group}>
                    <div className="px-3.5 pb-1 pt-2.5 text-[10.5px] uppercase tracking-[0.06em] text-ink-faint">
                      {t(`group.${group}`)}
                    </div>
                    {items.map((item) => {
                      const active = item.platform === entry.platform
                      const scanning =
                        scanActive && scanSession?.platform === item.platform
                      return (
                        <button
                          key={item.platform}
                          type="button"
                          aria-current={active ? 'true' : undefined}
                          onClick={() => setPlatform(item.platform)}
                          className={cn(
                            'flex w-full items-center gap-2 px-3.5 py-[7px] text-left text-[12.5px] transition-colors',
                            active
                              ? 'bg-app-surface-3 font-medium text-ink'
                              : 'text-ink-secondary hover:bg-app-surface-2',
                          )}
                        >
                          <span
                            className={cn(
                              'h-1.5 w-1.5 flex-shrink-0 rounded-full',
                              scanning ? 'animate-pulse-soft bg-info' : dotClass(item),
                            )}
                          />
                          <span className="truncate">{nameOf(item)}</span>
                          <span
                            className={cn(
                              'ml-auto flex-shrink-0 text-[11px]',
                              scanning
                                ? 'text-info'
                                : item.state === 'expired'
                                  ? 'font-medium text-bad'
                                  : item.state === 'incomplete'
                                    ? 'text-warn'
                                    : item.state === 'saved'
                                      ? 'font-medium text-good'
                                      : 'text-ink-faint',
                            )}
                          >
                            {scanning ? t('state.scanning') : statusText(item)}
                          </span>
                        </button>
                      )
                    })}
                  </div>
                )
              })}
            </div>
          </aside>

          <div className="min-w-0 space-y-4">
            <section className="panel p-4">
              <div className="flex flex-wrap items-center gap-2.5">
                <h2 className="text-[14px] font-semibold text-ink">{nameOf(entry)}</h2>
                <span
                  className={cn(
                    'rounded-full border px-2 py-[2px] text-[11px]',
                    statusPill(current),
                  )}
                >
                  {statusText(current)}
                </span>
                {scanForEntry && (
                  <span className="rounded-full border border-info/25 bg-info-soft px-2 py-[2px] text-[11px] text-info">
                    {t('state.scanning')}
                  </span>
                )}
                <span className="ml-auto font-mono text-[11.5px] text-ink-faint">
                  {entry.domain}
                </span>
              </div>

              {current.configured && current.state === 'saved' && (
                <div className="mt-3 rounded-lg border border-good/25 bg-good-soft px-3 py-2 text-[12px] text-good">
                  {isVideoSite
                    ? trText(
                        '✓ 该视频站已登录，登录态保存在本机浏览器配置里，下载会员内容时自动复用。',
                        '✓ Signed in to this video site; the session lives in the local browser profile and is reused for member-only downloads.',
                        '✓ 이 비디오 사이트에 로그인되어 있습니다. 로그인 상태는 로컬 브라우저 프로필에 저장되어 유료 콘텐츠 다운로드 시 재사용됩니다.',
                      )
                    : trText(
                        `✓ 该平台登录凭证已就绪（来源：${current.source === 'scan' ? '扫码登录自动保存' : '手动配置 Cookie'}），采集时将自动复用此凭证，无需重复扫码或再次维护。`,
                        `✓ Platform credentials ready (Source: ${current.source === 'scan' ? 'QR Scan Auto-Saved' : 'Manual Cookie'}). Crawling will automatically reuse this session.`,
                        `✓ 이 플랫폼의 로그인 자격 증명이 준비되었습니다 (출처: ${current.source === 'scan' ? 'QR 스캔 자동 저장' : '수동 쿠키 설정'}). 수집 시 자동으로 재사용됩니다.`,
                      )}
                </div>
              )}

              {(current.state === 'expired' || current.state === 'incomplete') && (
                <div className="mt-3 flex flex-wrap items-center justify-between gap-2 rounded-lg border border-warn/30 bg-warn-soft px-3 py-2 text-[12px] text-warn">
                  <span className="min-w-0 flex-1 font-medium">
                    {current.expired_reason ||
                      (isVideoSite
                        ? trText(
                            '⚠️ 该视频站的浏览器登录已失效，点上方的「打开浏览器登录」重新登录后会自动恢复。',
                            '⚠️ The browser login for this video site has expired. Use Open browser login above to sign in again.',
                            '⚠️ 이 비디오 사이트의 브라우저 로그인이 만료되었습니다. 위의 「브라우저 로그인 열기」로 다시 로그인해 주세요.',
                          )
                        : trText(
                            '⚠️ 该平台登录凭证已失效或缺少关键字段，请点击下方「扫码登录」或粘贴最新 Cookie 更新凭证。',
                            '⚠️ Platform login credentials have expired or are incomplete. Please scan QR code or paste new cookies below.',
                            '⚠️ 플랫폼 로그인 자격 증명이 만료되었거나 불완전합니다. 아래에서 QR 스캔 또는 새 쿠키로 업데이트해 주세요.',
                          ))}
                  </span>
                  {entry.supports_scan && (
                    <Button
                      size="sm"
                      disabled={startScan.isPending}
                      onClick={handleStartScan}
                    >
                      {startScan.isPending ? t('card.scanWorking') : t('card.scanOpen')}
                    </Button>
                  )}
                </div>
              )}

              <div className="mt-3.5 grid gap-x-5 gap-y-3 sm:grid-cols-2 xl:grid-cols-4">
                <div>
                  <div className="text-[11px] uppercase tracking-[0.05em] text-ink-faint">
                    {t('card.loginMethod')}
                  </div>
                  <div className="mt-1 text-[12.5px] text-ink">
                    {current.source === 'scan'
                      ? trText('扫码登录 (已自动保存)', 'QR Scan (Auto-Saved)', 'QR 스캔 로그인 (자동 저장됨)')
                      : entry.supports_cookie
                        ? t('card.methodCookie')
                        : t('card.methodBrowser')}
                  </div>
                </div>
                <div>
                  <div className="text-[11px] uppercase tracking-[0.05em] text-ink-faint">
                    {t('card.account')}
                  </div>
                  <div className="mt-1 truncate text-[12.5px] text-ink">
                    {current.account || '—'}
                  </div>
                </div>
                <div>
                  <div className="text-[11px] uppercase tracking-[0.05em] text-ink-faint">
                    {t('card.savedAt')}
                  </div>
                  <div className="num mt-1 text-[12.5px] text-ink">
                    {current.updated_at ? formatRecordDate(current.updated_at, i18n.language) : '—'}
                  </div>
                </div>
                <div>
                  <div className="text-[11px] uppercase tracking-[0.05em] text-ink-faint">
                    {t('card.lastChecked')}
                  </div>
                  <div className="num mt-1 text-[12.5px] text-ink">{checkResult()}</div>
                </div>
              </div>

              <dl className="mt-3.5 border-t border-line pt-3 text-[12px]">
                <div className="flex items-baseline gap-3 py-1">
                  <dt className="text-ink-muted">{t('card.profileState')}</dt>
                  <dd className="ml-auto text-ink">{profileText(current)}</dd>
                </div>
                <div className="flex items-baseline gap-3 py-1">
                  <dt className="text-ink-muted">{t('card.storage')}</dt>
                  <dd className="ml-auto max-w-[70%] text-right text-ink-secondary">
                    {entry.supports_scan || isVideoSite
                      ? t('card.storageBrowser')
                      : t('card.storageLocal')}
                  </dd>
                </div>
              </dl>

              <div className="mt-3.5 flex flex-wrap gap-2">
                <Button
                  variant="outline"
                  size="sm"
                  disabled={check.isPending || checkAccount.isPending}
                  onClick={handleCheckActive}
                >
                  {check.isPending || checkAccount.isPending
                    ? t('action.checking')
                    : t('action.check')}
                </Button>
                {!isVideoSite && accounts.length === 0 && entry.configured && (
                  <Button variant="destructive" size="sm" onClick={() => setDeleteOpen(true)}>
                    {t('action.delete')}
                  </Button>
                )}
              </div>
            </section>

            {!isVideoSite && (
              <section className="panel p-4">
                <div className="flex flex-wrap items-center gap-2">
                  <h2 className="text-[13.5px] font-semibold text-ink">
                    {t('accounts.title', { count: accounts.length })}
                  </h2>
                  <Button
                    variant="outline"
                    size="sm"
                    className="ml-auto"
                    disabled={createAccount.isPending}
                    onClick={() => setAccountOpen(true)}
                  >
                    {t('accounts.add')}
                  </Button>
                </div>
                <p className="mt-1 text-[11.5px] leading-[1.65] text-ink-muted">
                  {t('accounts.hint')}
                </p>
                {accounts.length > 0 ? (
                <div className="mt-2 divide-y divide-line">
                  {accounts.map((item) => (
                    <div
                      key={item.account_id}
                      className={cn(
                        'flex flex-wrap items-center gap-2 px-1 py-2.5',
                        item.account_id === current.account_id && 'bg-app-surface-2',
                      )}
                    >
                      <button
                        type="button"
                        onClick={() => setActiveAccountId(item.account_id)}
                        className="min-w-0 flex-1 text-left"
                      >
                        <span className="flex flex-wrap items-center gap-2">
                          <span className="truncate text-[12.5px] font-medium text-ink">
                            {item.name || item.account_id}
                          </span>
                          {item.is_default && (
                            <span className="rounded-full border border-good/25 bg-good-soft px-2 py-[1px] text-[10.5px] text-good">
                              {t('accounts.defaultTag')}
                            </span>
                          )}
                          <span
                            className={cn(
                              'rounded-full border px-2 py-[1px] text-[10.5px]',
                              statusPill(item),
                            )}
                          >
                            {statusText(item)}
                          </span>
                        </span>
                        <span className="mt-1 block truncate text-[11px] text-ink-faint">
                          {item.account || item.account_id}
                          {item.updated_at
                            ? ` · ${formatRecordDate(item.updated_at, i18n.language)}`
                            : ''}
                        </span>
                      </button>
                      <div className="flex flex-shrink-0 items-center gap-1">
                        <Button
                          variant="ghost"
                          size="sm"
                          onClick={() => {
                            setRenameName(item.name || '')
                            setRenameTarget(item)
                          }}
                        >
                          {t('accounts.rename')}
                        </Button>
                        {!item.is_default && (
                          <Button
                            variant="ghost"
                            size="sm"
                            disabled={setDefaultAccount.isPending}
                            onClick={() =>
                              setDefaultAccount.mutate({
                                platform: entry.platform,
                                accountId: item.account_id,
                              })
                            }
                          >
                            {t('accounts.setDefault')}
                          </Button>
                        )}
                        <Button
                          variant="ghost"
                          size="sm"
                          disabled={checkAccount.isPending}
                          onClick={() =>
                            checkAccount.mutate({
                              platform: entry.platform,
                              accountId: item.account_id,
                            })
                          }
                        >
                          {t('accounts.check')}
                        </Button>
                        <Button
                          variant="ghost"
                          size="sm"
                          className="text-bad hover:text-bad"
                          onClick={() => setAccountToDelete(item)}
                        >
                          {t('accounts.delete')}
                        </Button>
                      </div>
                    </div>
                  ))}
                </div>
              ) : (
                <p className="mt-2 text-[12px] text-ink-muted">{t('accounts.empty')}</p>
              )}
              </section>
            )}

            <section className="panel p-4">
              <div className="mt-3 grid gap-3 lg:grid-cols-2">
                {isVideoSite ? (
                  <>
                    <div className="rounded-lg border border-line p-3">
                      <span className="text-[13px] font-medium text-ink">
                        {t('card.browserTitle')}
                      </span>
                      <p className="mt-1.5 text-[11.5px] leading-[1.65] text-ink-muted">
                        {entry.supports_browser_login
                          ? t('card.browserHint')
                          : t('card.browserNotRequired')}
                      </p>
                      <Button
                        size="sm"
                        className="mt-2.5"
                        disabled={!entry.supports_browser_login || openingVideoLogin}
                        onClick={handleOpenVideoLogin}
                      >
                        {openingVideoLogin ? t('card.browserOpening') : t('card.browserOpen')}
                      </Button>
                    </div>

                    <div className="rounded-lg border border-line p-3">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="text-[13px] font-medium text-ink">
                          {t('card.browserStatusTitle')}
                        </span>
                        <span
                          className={cn(
                            'rounded-full border px-2 py-[1px] text-[10.5px]',
                            statusPill(entry),
                          )}
                        >
                          {statusText(entry)}
                        </span>
                      </div>
                      <p className="mt-1.5 text-[11.5px] leading-[1.65] text-ink-muted">
                        {entry.state === 'not_required'
                          ? t('card.browserNotRequired')
                          : t('card.browserStatusHint')}
                      </p>
                      {entry.supports_browser_login && (
                        <Button
                          size="sm"
                          variant="outline"
                          className="mt-2.5"
                          disabled={check.isPending}
                          onClick={() => check.mutate(entry.platform)}
                        >
                          {check.isPending ? t('action.checking') : t('action.check')}
                        </Button>
                      )}
                    </div>
                  </>
                ) : (
                  <>
                    <div className="rounded-lg border border-line p-3">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="text-[13px] font-medium text-ink">
                          {scanIsBrowserLogin ? t('card.scanBrowserTitle') : t('card.scanTitle')}
                        </span>
                    {entry.supports_scan && (
                      <span className="rounded-full border border-line px-2 py-[1px] text-[10.5px] text-ink-faint">
                        {t('card.scanBadge')}
                      </span>
                    )}
                  </div>
                  <p className="mt-1.5 text-[11.5px] leading-[1.65] text-ink-muted">
                    {scanReason()}
                  </p>
                  {entry.supports_scan ? (
                    <Button
                      size="sm"
                      className="mt-2.5"
                      disabled={startScan.isPending}
                      onClick={handleStartScan}
                    >
                      {startScan.isPending
                        ? t('card.scanWorking')
                        : scanIsBrowserLogin
                          ? t('card.scanBrowserOpen')
                          : t('card.scanOpen')}
                    </Button>
                  ) : (
                    <Button size="sm" className="mt-2.5" disabled>
                      {t('card.scanOpen')}
                    </Button>
                  )}
                </div>

                <div className="rounded-lg border border-line p-3">
                  <span className="text-[13px] font-medium text-ink">{t('card.cookieTitle')}</span>
                  {entry.supports_cookie ? (
                    <>
                      <p className="mt-1.5 text-[11.5px] leading-[1.65] text-ink-muted">
                        {t('card.cookieHint')}
                      </p>
                      <textarea
                        value={cookieText}
                        onChange={(event) => setCookieText(event.target.value)}
                        placeholder={t('card.cookiePlaceholder')}
                        className={`${textareaClass} mt-2 min-h-[84px] font-mono text-[11.5px]`}
                      />
                      <input
                        value={account}
                        onChange={(event) => setAccount(event.target.value)}
                        placeholder={t('card.accountPlaceholder')}
                        className="mt-2 h-9 w-full rounded-lg border border-line bg-app-surface px-3 text-[12.5px] text-ink transition-colors placeholder:text-ink-faint focus-visible:border-line-strong focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink/10"
                      />
                      <div className="mt-2 flex flex-wrap items-center gap-2">
                        <Button size="sm" disabled={!canSave} onClick={handleSave}>
                          {t('action.saveCookie')}
                        </Button>
                        <Button
                          size="sm"
                          variant="ghost"
                          onClick={() => {
                            setCookieText('')
                            setAccount('')
                          }}
                        >
                          {t('action.clear')}
                        </Button>
                        <span className="num ml-auto text-[11px] text-ink-faint">
                          {current.cookie_length > 0
                            ? t('card.cookieMeta', {
                                length: current.cookie_length,
                                time: formatRecordDate(current.updated_at, i18n.language),
                              })
                            : current.configured && current.source === 'scan'
                              ? '已保存浏览器扫码会话'
                              : t('card.cookieEmpty')}
                        </span>
                      </div>
                      {masked && (
                        <p className="mt-1.5 text-[11px] leading-[1.6] text-warn">
                          {t('card.maskedHint')}
                        </p>
                      )}
                    </>
                  ) : (
                    <p className="mt-1.5 text-[11.5px] leading-[1.65] text-ink-muted">
                      {t('card.cookieUnsupported')}
                    </p>
                  )}
                </div>
                  </>
                )}
              </div>
            </section>

            <section className="panel overflow-hidden">
              <PlatformRunOptions
                platform={entry.platform}
                disabled={platformRunStatus === 'running' || platformRunStatus === 'stopping'}
              />
            </section>

            <section className="panel p-4">
              <h2 className="text-[13.5px] font-semibold text-ink">{t('card.usageTitle')}</h2>
              <dl className="mt-2 text-[12.5px]">
                <div className="flex items-baseline gap-3 border-b border-line py-2">
                  <dt className="text-ink-muted">{t('usage.source')}</dt>
                  <dd className="ml-auto text-right text-ink">{t('usage.sourceValue')}</dd>
                </div>
                <div className="flex items-baseline gap-3 border-b border-line py-2">
                  <dt className="text-ink-muted">{t('usage.manual')}</dt>
                  <dd className="ml-auto text-right text-ink">{t('usage.manualValue')}</dd>
                </div>
                <div className="flex items-baseline gap-3 border-b border-line py-2">
                  <dt className="text-ink-muted">{t('usage.expired')}</dt>
                  <dd className="ml-auto text-right text-ink">{t('usage.expiredValue')}</dd>
                </div>
                <div className="flex items-baseline gap-3 py-2">
                  <dt className="text-ink-muted">{t('usage.auto')}</dt>
                  <dd className="ml-auto text-right text-ink">{t('usage.autoValue')}</dd>
                </div>
              </dl>
            </section>

            <p className="text-[11.5px] text-ink-faint">{t('page.localOnly')}</p>
          </div>
        </div>
      </div>

      <ScanLoginDialog
        open={scanOpen}
        platformName={entry ? nameOf(entry) : ''}
        mode={scanIsBrowserLogin ? 'browser' : 'qrcode'}
        session={scanSession}
        confirming={confirmScan.isPending}
        onConfirm={handleConfirmScan}
        onCancel={handleCancelScan}
      />

      <Dialog open={deleteOpen} onOpenChange={setDeleteOpen}>
        <DialogContent className="w-[420px] max-w-[calc(100vw-32px)]">
          <DialogHeader>
            <DialogTitle className="text-[15px]">{t('delete.title')}</DialogTitle>
            <DialogDescription className="text-[12px] leading-[1.7] text-ink-muted">
              {t('delete.description', { platform: nameOf(entry) })}
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button variant="outline" size="sm" onClick={() => setDeleteOpen(false)}>
              {t('action.cancel')}
            </Button>
            <Button
              variant="destructive"
              size="sm"
              disabled={remove.isPending}
              onClick={() =>
                remove.mutate(entry.platform, { onSuccess: () => setDeleteOpen(false) })
              }
            >
              {t('action.delete')}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <Dialog open={accountOpen} onOpenChange={setAccountOpen}>
        <DialogContent className="w-[460px] max-w-[calc(100vw-32px)]">
          <DialogHeader>
            <DialogTitle className="text-[15px]">{t('accounts.addTitle')}</DialogTitle>
            <DialogDescription className="text-[12px] leading-[1.7] text-ink-muted">
              {t('accounts.addDescription', { platform: nameOf(entry) })}
            </DialogDescription>
          </DialogHeader>
          <div className="space-y-2">
            <input
              value={newName}
              onChange={(event) => setNewName(event.target.value)}
              placeholder={t('accounts.namePlaceholder')}
              className="h-9 w-full rounded-lg border border-line bg-app-surface px-3 text-[12.5px] text-ink transition-colors placeholder:text-ink-faint focus-visible:border-line-strong focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink/10"
            />
            <input
              value={newAccount}
              onChange={(event) => setNewAccount(event.target.value)}
              placeholder={t('card.accountPlaceholder')}
              className="h-9 w-full rounded-lg border border-line bg-app-surface px-3 text-[12.5px] text-ink transition-colors placeholder:text-ink-faint focus-visible:border-line-strong focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink/10"
            />
            {entry.supports_cookie && (
              <textarea
                value={newCookie}
                onChange={(event) => setNewCookie(event.target.value)}
                placeholder={t('accounts.cookiePlaceholder')}
                className={`${textareaClass} min-h-[96px] font-mono text-[11.5px]`}
              />
            )}
            <p className="text-[11px] leading-[1.6] text-ink-faint">{t('accounts.addHint')}</p>
          </div>
          <DialogFooter>
            <Button variant="outline" size="sm" onClick={() => setAccountOpen(false)}>
              {t('action.cancel')}
            </Button>
            <Button
              size="sm"
              disabled={
                createAccount.isPending ||
                (!newName.trim() && !newCookie.trim())
              }
              onClick={handleCreateAccount}
            >
              {createAccount.isPending ? t('action.checking') : t('accounts.create')}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <Dialog
        open={Boolean(accountToDelete)}
        onOpenChange={(open) => {
          if (!open) setAccountToDelete(null)
        }}
      >
        <DialogContent className="w-[420px] max-w-[calc(100vw-32px)]">
          <DialogHeader>
            <DialogTitle className="text-[15px]">{t('accounts.deleteTitle')}</DialogTitle>
            <DialogDescription className="text-[12px] leading-[1.7] text-ink-muted">
              {t('accounts.deleteDescription', {
                platform: nameOf(entry),
                account: accountToDelete?.name || accountToDelete?.account_id || '',
              })}
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button variant="outline" size="sm" onClick={() => setAccountToDelete(null)}>
              {t('action.cancel')}
            </Button>
            <Button
              variant="destructive"
              size="sm"
              disabled={deleteAccount.isPending}
              onClick={handleDeleteAccount}
            >
              {t('action.delete')}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <Dialog
        open={Boolean(renameTarget)}
        onOpenChange={(open) => {
          if (!open) setRenameTarget(null)
        }}
      >
        <DialogContent className="w-[420px] max-w-[calc(100vw-32px)]">
          <DialogHeader>
            <DialogTitle className="text-[15px]">{t('accounts.renameTitle')}</DialogTitle>
            <DialogDescription className="text-[12px] leading-[1.7] text-ink-muted">
              {t('accounts.renameDescription', {
                platform: nameOf(entry),
                account: renameTarget?.name || renameTarget?.account_id || '',
              })}
            </DialogDescription>
          </DialogHeader>
          <input
            value={renameName}
            onChange={(event) => setRenameName(event.target.value)}
            placeholder={t('accounts.namePlaceholder')}
            maxLength={60}
            className="h-9 w-full rounded-lg border border-line bg-app-surface px-3 text-[12.5px] text-ink transition-colors placeholder:text-ink-faint focus-visible:border-line-strong focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink/10"
          />
          <DialogFooter>
            <Button variant="outline" size="sm" onClick={() => setRenameTarget(null)}>
              {t('action.cancel')}
            </Button>
            <Button
              size="sm"
              disabled={updateAccount.isPending || !renameName.trim()}
              onClick={handleRenameAccount}
            >
              {updateAccount.isPending ? t('action.checking') : t('action.save')}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  )
}
