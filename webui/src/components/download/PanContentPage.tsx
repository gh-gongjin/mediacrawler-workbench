import { useEffect, useMemo, useRef, useState } from 'react'
import type { FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'
import {
  AlertCircle,
  Check,
  ChevronDown,
  ChevronRight,
  Eye,
  FileDown,
  Folder,
  FolderOpen,
  History,
  Loader2,
  Minus,
  Pause,
  Play,
  RotateCw,
  Search,
  Trash2,
  X,
} from 'lucide-react'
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
import { useCancelScanLogin, useConfirmScanLogin, usePlatformAuthList, useStartScanLogin } from '@/hooks/usePlatformAuth'
import { useLinkDownloads } from '@/hooks/useDownloads'
import { downloadApi, panApi, platformAuthApi } from '@/lib/api'
import { getApiErrorCode, getApiErrorMessage } from '@/lib/apiError'
import { formatBytes } from '@/lib/format'
import { cn } from '@/lib/utils'
import type { LinkDownloadJob } from '@/types/download'
import type { PanFileNode, PanHistoryEntry, PanProvider, PanShareResult } from '@/types/pan'
import type { ScanLoginSession } from '@/types/platformAuth'
import { formatWhen } from './format'

const FALLBACK_PROVIDERS: PanProvider[] = [
  { key: 'quark', name: '夸克网盘', platform: 'pan_quark' },
  { key: 'uc', name: 'UC 网盘', platform: 'pan_uc' },
  { key: 'pan123', name: '123 云盘', platform: 'pan_123' },
  { key: 'alipan', name: '阿里云盘', platform: 'pan_alipan' },
  { key: 'baidu', name: '百度网盘', platform: 'pan_baidu' },
]

type PanTypeFilter = 'all' | 'video' | 'audio' | 'image' | 'doc' | 'archive'
type PanSortBy = 'default' | 'name' | 'size'

const EXT_GROUPS: Record<Exclude<PanTypeFilter, 'all'>, RegExp> = {
  video: /\.(mp4|mkv|webm|mov|avi|flv|ts|m4v|wmv)$/i,
  audio: /\.(mp3|flac|m4a|wav|aac|ogg|opus|wma|ape)$/i,
  image: /\.(jpg|jpeg|png|gif|webp|bmp|svg|avif)$/i,
  doc: /\.(pdf|txt|md|epub|doc|docx|xls|xlsx|ppt|pptx|csv)$/i,
  archive: /\.(zip|7z|rar|tar|gz|bz2|xz)$/i,
}

function previewKindOf(name: string): 'video' | 'audio' | 'image' | 'pdf' | null {
  if (/\.(mp4|webm|mov|m4v)$/i.test(name)) return 'video'
  if (/\.(mp3|flac|m4a|wav|aac|ogg|opus)$/i.test(name)) return 'audio'
  if (/\.(jpg|jpeg|png|gif|webp|bmp|svg|avif)$/i.test(name)) return 'image'
  if (/\.pdf$/i.test(name)) return 'pdf'
  return null
}

function patchNodeChildren(
  nodes: PanFileNode[],
  targetFid: string,
  children: PanFileNode[],
): PanFileNode[] {
  return nodes.map((node) => {
    if (node.fid === targetFid) {
      return { ...node, children, children_loaded: true }
    }
    if (node.is_dir && node.children.length > 0) {
      return { ...node, children: patchNodeChildren(node.children, targetFid, children) }
    }
    return node
  })
}

function leafIds(node: PanFileNode): string[] {
  return node.is_dir ? node.children.flatMap(leafIds) : [node.fid]
}

function providerPlatformFor(text: string): string {
  if (/uc\.cn/i.test(text)) return 'pan_uc'
  if (/123pan\.|123684\.|123865\.|123912\./i.test(text)) return 'pan_123'
  if (/alipan\.com|aliyundrive\.com/i.test(text)) return 'pan_alipan'
  if (/pan\.baidu\.com/i.test(text)) return 'pan_baidu'
  return 'pan_quark'
}

/** 网盘内容：粘贴分享 → 勾选文件 → 入下载队列；账号走平台登录态，不转存。 */
export function PanContentPage() {
  const { t, i18n } = useTranslation('download')
  const { t: tc } = useTranslation('common')
  const queryClient = useQueryClient()
  const [url, setUrl] = useState('')
  const [code, setCode] = useState('')
  const [parsing, setParsing] = useState(false)
  const [result, setResult] = useState<PanShareResult | null>(null)
  const [parseError, setParseError] = useState<{ message: string; code: string } | null>(null)
  const [selected, setSelected] = useState<Set<string>>(new Set())
  const [expanded, setExpanded] = useState<Set<string>>(new Set())
  const [loadingDirs, setLoadingDirs] = useState<Set<string>>(new Set())
  const [treeQuery, setTreeQuery] = useState('')
  const [typeFilter, setTypeFilter] = useState<PanTypeFilter>('all')
  const [sortBy, setSortBy] = useState<PanSortBy>('default')
  const [previewTarget, setPreviewTarget] = useState<PanFileNode | null>(null)
  const [batchBusy, setBatchBusy] = useState(false)
  const [saveOpen, setSaveOpen] = useState(false)
  const [saveDirFid, setSaveDirFid] = useState('0')
  const [saveDirPath, setSaveDirPath] = useState<{ fid: string; name: string }[]>([
    { fid: '0', name: '根目录' },
  ])
  const [saveBusy, setSaveBusy] = useState(false)
  const [subBusyId, setSubBusyId] = useState<string | null>(null)
  const [adding, setAdding] = useState(false)
  const [busyId, setBusyId] = useState<string | null>(null)
  const [deleteTarget, setDeleteTarget] = useState<LinkDownloadJob | null>(null)
  const [deleteError, setDeleteError] = useState<string | null>(null)
  const [scanOpen, setScanOpen] = useState(false)
  const [scanSession, setScanSession] = useState<ScanLoginSession | null>(null)
  const codeRef = useRef<HTMLInputElement | null>(null)

  const { data: providerData } = useQuery({
    queryKey: ['pan', 'providers'],
    queryFn: async () => (await panApi.providers()).data.providers,
    staleTime: 10 * 60 * 1000,
  })
  const providers = providerData?.length ? providerData : FALLBACK_PROVIDERS

  const { data: platformAuth } = usePlatformAuthList()
  const authByPlatform = useMemo(
    () => new Map((platformAuth ?? []).map((item) => [item.platform, item])),
    [platformAuth],
  )

  const jobsQuery = useLinkDownloads('pan')
  const jobs = jobsQuery.data?.jobs ?? []

  const historyQuery = useQuery({
    queryKey: ['pan', 'history'],
    queryFn: async () => (await panApi.history()).data.items,
    staleTime: 30_000,
  })
  const historyItems: PanHistoryEntry[] = historyQuery.data ?? []

  const settingsQuery = useQuery({
    queryKey: ['pan', 'settings'],
    queryFn: async () => (await panApi.settings()).data,
    staleTime: 30_000,
  })
  const panSettings = settingsQuery.data

  const subscriptionsQuery = useQuery({
    queryKey: ['pan', 'subscriptions'],
    queryFn: async () => (await panApi.subscriptions()).data.items,
    staleTime: 30_000,
  })
  const subscriptions = subscriptionsQuery.data ?? []

  const driveFilesQuery = useQuery({
    queryKey: ['pan', 'drive', result?.provider ?? '', saveDirFid],
    queryFn: async () => (await panApi.driveFiles(result!.provider, saveDirFid)).data,
    enabled: saveOpen && Boolean(result?.provider),
    staleTime: 10_000,
  })

  const providerName = (provider: PanProvider) =>
    tc(`platform.${provider.platform}`, { defaultValue: provider.name })

  const leafMap = useMemo(() => {
    const map = new Map<string, PanFileNode>()
    const dirSize = new Map<string, number>()
    const dirLeaves = new Map<string, string[]>()
    const walk = (node: PanFileNode): { size: number; ids: string[] } => {
      if (!node.is_dir) {
        map.set(node.fid, node)
        return { size: node.size, ids: [node.fid] }
      }
      let size = 0
      const ids: string[] = []
      for (const child of node.children) {
        const inner = walk(child)
        size += inner.size
        ids.push(...inner.ids)
      }
      dirSize.set(node.fid, size)
      dirLeaves.set(node.fid, ids)
      return { size, ids }
    }
    for (const node of result?.files ?? []) walk(node)
    return { map, dirSize, dirLeaves }
  }, [result])

  const allLeaves = useMemo(
    () => (result?.files ?? []).flatMap(leafIds),
    [result],
  )

  const rows = useMemo(() => {
    const kw = treeQuery.trim().toLowerCase()
    const typeRe = typeFilter === 'all' ? null : EXT_GROUPS[typeFilter]

    const matchesNode = (node: PanFileNode): boolean => {
      if (node.is_dir) {
        if (!kw && !typeRe) return true
        if (kw && node.name.toLowerCase().includes(kw) && !typeRe) return true
        return node.children.some(matchesNode)
      }
      if (kw && !node.name.toLowerCase().includes(kw)) return false
      if (typeRe && !typeRe.test(node.name)) return false
      return true
    }

    const sortNodes = (list: PanFileNode[]): PanFileNode[] => {
      if (sortBy === 'default') return list
      return [...list].sort((a, b) => {
        if (a.is_dir !== b.is_dir) return a.is_dir ? -1 : 1
        if (sortBy === 'name') return a.name.localeCompare(b.name, 'zh-CN')
        const sa = a.is_dir ? leafMap.dirSize.get(a.fid) ?? 0 : a.size
        const sb = b.is_dir ? leafMap.dirSize.get(b.fid) ?? 0 : b.size
        return sb - sa
      })
    }

    const out: { node: PanFileNode; depth: number }[] = []
    const walk = (nodes: PanFileNode[], depth: number) => {
      for (const node of sortNodes(nodes)) {
        if (!matchesNode(node)) continue
        out.push({ node, depth })
        if (node.is_dir && (expanded.has(node.fid) || Boolean(kw) || Boolean(typeRe))) {
          walk(node.children, depth + 1)
        }
      }
    }
    walk(result?.files ?? [], 0)
    return out
  }, [result, expanded, treeQuery, typeFilter, sortBy, leafMap])

  const selectedSize = useMemo(() => {
    let total = 0
    for (const fid of selected) total += leafMap.map.get(fid)?.size ?? 0
    return total
  }, [selected, leafMap])

  const allSelected = allLeaves.length > 0 && selected.size === allLeaves.length
  const someSelected = selected.size > 0 && !allSelected

  // ---- 账号登录（浏览器登录，登录态留在本机） ----
  const startScan = useStartScanLogin()
  const confirmScan = useConfirmScanLogin()
  const cancelScan = useCancelScanLogin()
  const scanSessionRef = useRef<ScanLoginSession | null>(null)
  const notifiedRef = useRef<string | null>(null)
  const closeTimerRef = useRef<number | null>(null)
  useEffect(() => {
    scanSessionRef.current = scanSession
  }, [scanSession])
  useEffect(
    () => () => {
      if (closeTimerRef.current !== null) window.clearTimeout(closeTimerRef.current)
    },
    [],
  )

  const scanStatus = scanSession?.status
  const scanActive = scanStatus === 'starting' || scanStatus === 'waiting'

  const notifySaved = (session: ScanLoginSession) => {
    if (notifiedRef.current === session.session_id) return
    notifiedRef.current = session.session_id
    void queryClient.invalidateQueries({ queryKey: ['platformAuth'] })
    toast.success(t('pan.loginSaved', { platform: session.platform }))
  }

  useEffect(() => {
    const sessionId = scanSession?.session_id
    if (!scanOpen || !sessionId || !scanActive) return
    const timer = window.setInterval(async () => {
      try {
        const { data: next } = await platformAuthApi.scanLoginStatus(sessionId)
        setScanSession(next)
        if (next.status === 'saved') {
          notifySaved(next)
          if (closeTimerRef.current === null) {
            closeTimerRef.current = window.setTimeout(() => {
              closeTimerRef.current = null
              setScanOpen(false)
            }, 1200)
          }
        }
      } catch {
        setScanSession((prev) => (prev ? { ...prev, status: 'failed' } : prev))
      }
    }, 2000)
    return () => window.clearInterval(timer)
  }, [scanOpen, scanSession?.session_id, scanActive, queryClient, t])

  const openLogin = (platform: string) => {
    notifiedRef.current = null
    startScan.mutate(platform, {
      onSuccess: (session) => {
        setScanSession(session)
        setScanOpen(true)
      },
    })
  }

  const handleConfirmScan = () => {
    const sessionId = scanSessionRef.current?.session_id
    if (!sessionId) return
    confirmScan.mutate(sessionId, {
      onSuccess: (session) => {
        setScanSession(session)
        if (session.status === 'saved') notifySaved(session)
      },
    })
  }

  const handleCancelScan = () => {
    const sessionId = scanSessionRef.current?.session_id
    if (closeTimerRef.current !== null) {
      window.clearTimeout(closeTimerRef.current)
      closeTimerRef.current = null
    }
    setScanOpen(false)
    if (!sessionId) return
    cancelScan.mutate(sessionId)
  }

  // ---- 解析分享 ----
  const messageFor = (error: unknown, errorCode: string) => {
    if (errorCode === 'need_code') return t('pan.needCode')
    if (errorCode === 'login_required') return t('pan.loginRequired')
    if (errorCode === 'share_invalid') return t('pan.shareInvalid')
    if (errorCode === 'unsupported') return t('pan.unsupported')
    return getApiErrorMessage(error) || t('pan.parseFailed')
  }

  const runParse = async (targetUrl: string, targetCode: string) => {
    const text = targetUrl.trim()
    if (!text) {
      setParseError({ message: t('pan.emptyUrl'), code: '' })
      codeRef.current?.focus()
      return
    }
    setParsing(true)
    setResult(null)
    setSelected(new Set())
    setTreeQuery('')
    setTypeFilter('all')
    setParseError(null)
    try {
      const { data } = await panApi.parse(text, targetCode.trim(), true)
      setResult(data)
      setExpanded(
        new Set(
          data.files
            .filter((node) => node.is_dir && node.children_loaded !== false)
            .map((node) => node.fid),
        ),
      )
      void queryClient.invalidateQueries({ queryKey: ['pan', 'history'] })
    } catch (error) {
      const errorCode = getApiErrorCode(error)
      setParseError({ message: messageFor(error, errorCode), code: errorCode })
    } finally {
      setParsing(false)
    }
  }

  const handleParse = async (event?: FormEvent) => {
    event?.preventDefault()
    if (parsing) return
    await runParse(url, code)
  }

  // ---- 选择 ----
  const toggleFile = (node: PanFileNode) => {
    setSelected((prev) => {
      const next = new Set(prev)
      if (next.has(node.fid)) next.delete(node.fid)
      else next.add(node.fid)
      return next
    })
  }

  const toggleDir = (node: PanFileNode) => {
    const ids = leafMap.dirLeaves.get(node.fid) ?? []
    if (ids.length === 0 && node.children_loaded === false) {
      setSelected((prev) => {
        const next = new Set(prev)
        if (next.has(node.fid)) next.delete(node.fid)
        else next.add(node.fid)
        return next
      })
      return
    }
    setSelected((prev) => {
      const next = new Set(prev)
      const allIn = ids.length > 0 && ids.every((fid) => next.has(fid))
      for (const fid of ids) {
        if (allIn) next.delete(fid)
        else next.add(fid)
      }
      return next
    })
  }

  const toggleAll = () => {
    setSelected((prev) => (prev.size === allLeaves.length ? new Set() : new Set(allLeaves)))
  }

  const toggleExpand = async (node: PanFileNode) => {
    if (expanded.has(node.fid)) {
      setExpanded((prev) => {
        const next = new Set(prev)
        next.delete(node.fid)
        return next
      })
      return
    }
    if (node.is_dir && node.children_loaded === false && result) {
      setLoadingDirs((prev) => new Set(prev).add(node.fid))
      try {
        const { data } = await panApi.children(result.parse_id, node.fid)
        setResult((prev) =>
          prev ? { ...prev, files: patchNodeChildren(prev.files, node.fid, data.children) } : prev,
        )
        setSelected((prev) => {
          if (!prev.has(node.fid)) return prev
          const next = new Set(prev)
          next.delete(node.fid)
          for (const child of data.children) {
            next.add(child.fid)
          }
          return next
        })
      } catch (error) {
        toast.error(getApiErrorMessage(error) || t('pan.parseFailed'))
        return
      } finally {
        setLoadingDirs((prev) => {
          const next = new Set(prev)
          next.delete(node.fid)
          return next
        })
      }
    }
    setExpanded((prev) => {
      const next = new Set(prev)
      next.add(node.fid)
      return next
    })
  }

  const expandAllDirs = () => {
    const dirs: string[] = []
    const walk = (nodes: PanFileNode[]) => {
      for (const n of nodes) {
        if (n.is_dir) {
          dirs.push(n.fid)
          walk(n.children)
        }
      }
    }
    walk(result?.files ?? [])
    setExpanded(new Set(dirs))
  }

  // ---- 入队与任务操作 ----
  const handleAdd = async () => {
    if (!result || selected.size === 0 || adding) return
    setAdding(true)
    const fids = Array.from(selected)
    try {
      let totalJobs = 0
      for (let i = 0; i < fids.length; i += 500) {
        const chunk = fids.slice(i, i + 500)
        const { data } = await panApi.download(result.parse_id, chunk)
        totalJobs += data.jobs.length
      }
      toast.success(t('pan.added', { count: totalJobs }))
      await queryClient.invalidateQueries({ queryKey: ['linkDownloads'] })
      await queryClient.invalidateQueries({ queryKey: ['downloadQueue'] })
    } catch (error) {
      toast.error(
        t('pan.addFailed', { message: getApiErrorMessage(error) || t('errors.title') }),
      )
    } finally {
      setAdding(false)
    }
  }

  const runBatchAction = async (
    action: 'pause_all' | 'resume_all' | 'retry_failed' | 'clear_finished',
  ) => {
    if (batchBusy) return
    setBatchBusy(true)
    try {
      const { data } = await panApi.batchJobs(action)
      await queryClient.invalidateQueries({ queryKey: ['linkDownloads'] })
      await queryClient.invalidateQueries({ queryKey: ['downloadQueue'] })
      if (data.affected > 0) {
        toast.success(`已处理 ${data.affected} 个网盘任务`)
      }
    } catch (error) {
      toast.error(getApiErrorMessage(error) || t('errors.title'))
    } finally {
      setBatchBusy(false)
    }
  }

  const runJobAction = async (job: LinkDownloadJob, action: () => Promise<unknown>) => {
    if (busyId) return
    setBusyId(job.id)
    try {
      await action()
      await queryClient.invalidateQueries({ queryKey: ['linkDownloads'] })
      await queryClient.invalidateQueries({ queryKey: ['downloadQueue'] })
    } catch (error) {
      toast.error(
        t('pan.actionFailed', { message: getApiErrorMessage(error) || t('errors.title') }),
      )
    } finally {
      setBusyId(null)
    }
  }

  const handleOpenFolder = async () => {
    try {
      await downloadApi.reveal()
    } catch (error) {
      toast.error(
        t('recent.openFolderFailed', {
          message: getApiErrorMessage(error) || t('errors.title'),
        }),
      )
    }
  }

  const handleDelete = async () => {
    if (!deleteTarget || busyId) return
    setBusyId(deleteTarget.id)
    setDeleteError(null)
    try {
      await downloadApi.remove(deleteTarget.id, true)
      await queryClient.invalidateQueries({ queryKey: ['linkDownloads'] })
      setDeleteTarget(null)
    } catch (error) {
      setDeleteError(
        t('recent.deleteFailed', {
          message: getApiErrorMessage(error) || t('errors.title'),
        }),
      )
    } finally {
      setBusyId(null)
    }
  }

  const scanProvider = providers.find(
    (item) => item.platform === (scanSession?.platform ?? ''),
  )

  return (
    <div className="flex h-full min-h-0 flex-col">
      <header className="mb-4 flex flex-none items-center justify-between gap-3 px-5 pt-6 lg:px-7 lg:pt-7">
        <h1 className="text-[17px] font-semibold tracking-tight text-ink">
          {tc('nav.pan')}
        </h1>
      </header>

      <div className="min-h-0 flex-1 overflow-y-auto px-5 pb-6 lg:px-7 lg:pb-7">
        <div className="flex flex-col gap-3">
          <section className="panel">
            <div className="flex flex-wrap items-center justify-between gap-3 px-4 py-3">
              <div>
                <p className="text-[12.5px] font-semibold text-ink">{t('pan.accountTitle')}</p>
                <p className="mt-0.5 text-[11.5px] text-ink-muted">{t('pan.accountHint')}</p>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                {providers.map((provider) => {
                  const entry = authByPlatform.get(provider.platform)
                  const expired = entry?.state === 'expired'
                  const loggedIn = Boolean(entry?.configured) && !expired
                  const label = entry?.account || entry?.name
                  return (
                    <button
                      key={provider.platform}
                      type="button"
                      onClick={() => openLogin(provider.platform)}
                      disabled={startScan.isPending}
                      className={cn(
                        'inline-flex items-center gap-2 rounded-lg border px-2.5 py-1.5 text-left text-[12px] transition-colors',
                        loggedIn
                          ? 'border-good/30 bg-good-soft/60 text-ink'
                          : 'border-line bg-app-surface-2 text-ink-secondary hover:border-line-strong',
                      )}
                    >
                      <span
                        className={cn(
                          'h-1.5 w-1.5 flex-shrink-0 rounded-full',
                          loggedIn ? 'bg-good' : expired ? 'bg-warn' : 'bg-ink-faint',
                        )}
                      />
                      <b className="font-medium">{providerName(provider)}</b>
                      <span className="text-[11px] text-ink-muted">
                        {loggedIn
                          ? label
                            ? `${t('pan.loggedIn')} · ${label}`
                            : t('pan.loggedIn')
                          : t('pan.notLoggedIn')}
                      </span>
                      <span className="text-[11px] font-medium text-info">
                        {loggedIn ? t('pan.relogin') : t('pan.login')}
                      </span>
                    </button>
                  )
                })}
              </div>
            </div>
            <p className="border-t border-line px-4 py-2 text-[11px] text-ink-faint">
              {t('pan.cookieNote')}
            </p>
          </section>

          <section className="panel overflow-hidden">
            <form onSubmit={handleParse} className="flex flex-wrap items-center gap-2 px-4 py-3">
              <input
                value={url}
                onChange={(event) => setUrl(event.target.value)}
                placeholder={t('pan.urlPlaceholder')}
                spellCheck={false}
                className="h-9 min-w-[220px] flex-1 rounded-lg border border-line bg-app-surface px-3 text-[12.5px] text-ink outline-none transition-colors placeholder:text-ink-faint focus-visible:border-line-strong focus-visible:ring-2 focus-visible:ring-ink/10"
              />
              <label className="flex h-9 items-center gap-2 rounded-lg border border-line bg-app-surface px-2.5">
                <span className="text-[11.5px] font-medium text-ink-muted">
                  {t('pan.codeLabel')}
                </span>
                <input
                  ref={codeRef}
                  value={code}
                  onChange={(event) => setCode(event.target.value)}
                  placeholder={t('pan.codePlaceholder')}
                  maxLength={8}
                  spellCheck={false}
                  className="w-[92px] bg-transparent text-[12.5px] text-ink outline-none placeholder:text-ink-faint"
                />
              </label>
              <Button type="submit" size="sm" className="h-9 px-4" disabled={parsing}>
                {parsing && <Loader2 className="animate-spin" />}
                {parsing ? t('pan.parsing') : t('pan.parse')}
              </Button>
            </form>
            <p className="border-t border-line px-4 py-2 text-[11px] text-ink-faint">
              {t('pan.supportNote')}
            </p>
            {panSettings && (
              <div className="flex flex-wrap items-center gap-4 border-t border-line bg-app-surface-2/30 px-4 py-2 text-[11.5px] text-ink-secondary">
                <label className="flex cursor-pointer items-center gap-1.5">
                  <input
                    type="checkbox"
                    checked={panSettings.include_date_dir}
                    onChange={(e) => {
                      void panApi
                        .saveSettings({ include_date_dir: e.target.checked })
                        .then((res) => queryClient.setQueryData(['pan', 'settings'], res.data))
                    }}
                    className="accent-ink"
                  />
                  按日期建子目录
                </label>
                <label className="flex cursor-pointer items-center gap-1.5">
                  <input
                    type="checkbox"
                    checked={panSettings.auto_extract_archive}
                    onChange={(e) => {
                      void panApi
                        .saveSettings({ auto_extract_archive: e.target.checked })
                        .then((res) => queryClient.setQueryData(['pan', 'settings'], res.data))
                    }}
                    className="accent-ink"
                  />
                  压缩包下载后自动解压
                </label>
                <label className="flex items-center gap-1.5">
                  <span className="text-ink-muted">保存子目录:</span>
                  <input
                    defaultValue={panSettings.custom_dir}
                    placeholder="默认下载目录"
                    onBlur={(e) => {
                      const val = e.target.value.trim()
                      if (val !== panSettings.custom_dir) {
                        void panApi
                          .saveSettings({ custom_dir: val })
                          .then((res) => queryClient.setQueryData(['pan', 'settings'], res.data))
                      }
                    }}
                    className="h-6 w-[140px] rounded border border-line bg-app-surface px-2 text-[11px] text-ink outline-none placeholder:text-ink-faint"
                  />
                </label>
              </div>
            )}
            {historyItems.length > 0 && (
              <div className="flex flex-wrap items-center gap-1.5 border-t border-line bg-app-surface-2/50 px-4 py-2">
                <span className="flex items-center gap-1 text-[11px] text-ink-muted">
                  <History className="h-3 w-3" />
                  最近解析
                </span>
                {historyItems.slice(0, 8).map((item) => (
                  <button
                    key={item.id}
                    type="button"
                    disabled={parsing}
                    onClick={() => {
                      setUrl(item.url)
                      setCode(item.code)
                      void runParse(item.url, item.code)
                    }}
                    title={`${item.provider_name} · ${item.url}`}
                    className="inline-flex max-w-[200px] items-center gap-1 rounded-md border border-line bg-app-surface px-2 py-0.5 text-[11px] text-ink-secondary transition-colors hover:border-line-strong hover:text-ink"
                  >
                    <span className="truncate">{item.title || item.url}</span>
                  </button>
                ))}
                <button
                  type="button"
                  onClick={() => {
                    void panApi
                      .clearHistory()
                      .then(() => queryClient.invalidateQueries({ queryKey: ['pan', 'history'] }))
                  }}
                  className="ml-auto text-[10.5px] text-ink-faint hover:text-ink"
                >
                  清空记录
                </button>
              </div>
            )}
          </section>

          {parseError && (
            <div className="flex flex-wrap items-center gap-2 rounded-xl border border-bad/25 bg-bad-soft px-4 py-2.5 text-[12px] text-bad">
              <AlertCircle className="h-3.5 w-3.5 flex-shrink-0" />
              <span className="min-w-0 flex-1">{parseError.message}</span>
              {parseError.code === 'need_code' && (
                <Button
                  variant="outline"
                  size="sm"
                  className="h-7 px-2 text-[11px]"
                  onClick={() => codeRef.current?.focus()}
                >
                  {t('pan.fillCode')}
                </Button>
              )}
              {parseError.code === 'login_required' && (
                <Button
                  variant="outline"
                  size="sm"
                  className="h-7 px-2 text-[11px]"
                  onClick={() => openLogin(providerPlatformFor(url))}
                >
                  {t('pan.login')}
                </Button>
              )}
              <Button
                variant="outline"
                size="sm"
                className="h-7 gap-1 px-2 text-[11px] [&_svg]:size-3"
                onClick={() => void handleParse()}
              >
                <RotateCw />
                {t('errors.retry')}
              </Button>
            </div>
          )}

          {parsing && (
            <section className="panel flex items-center gap-2 px-4 py-6 text-[12px] text-ink-muted">
              <Loader2 className="h-4 w-4 animate-spin" />
              {t('pan.parsing')}
            </section>
          )}

          {result && !parsing && (
            <section className="panel overflow-hidden">
              <div className="flex flex-wrap items-start justify-between gap-3 border-b border-line px-4 py-3">
                <div className="min-w-0">
                  <h2 className="truncate text-[13.5px] font-semibold text-ink" title={result.title}>
                    {result.title || result.provider_name}
                  </h2>
                  <p className="mt-0.5 text-[11.5px] text-ink-muted">
                    {result.provider_name} ·{' '}
                    {t('pan.resultFiles', {
                      count: result.file_count,
                      size: formatBytes(result.total_size),
                    })}
                  </p>
                </div>
                <div className="flex flex-wrap items-center gap-2">
                  <label className="flex h-7 items-center gap-1.5 rounded-md border border-line bg-app-surface px-2">
                    <Search className="h-3 w-3 text-ink-faint" />
                    <input
                      value={treeQuery}
                      onChange={(e) => setTreeQuery(e.target.value)}
                      placeholder="筛选文件名"
                      className="w-[120px] bg-transparent text-[11.5px] text-ink outline-none placeholder:text-ink-faint"
                    />
                  </label>
                  <button
                    type="button"
                    onClick={expandAllDirs}
                    className="rounded px-1.5 py-0.5 text-[11px] text-ink-muted hover:bg-app-surface-3 hover:text-ink"
                  >
                    全展
                  </button>
                  <button
                    type="button"
                    onClick={() => setExpanded(new Set())}
                    className="rounded px-1.5 py-0.5 text-[11px] text-ink-muted hover:bg-app-surface-3 hover:text-ink"
                  >
                    全收
                  </button>
                  <label className="flex cursor-pointer items-center gap-1.5 text-[12px] text-ink-secondary">
                    <TriCheckbox
                      checked={allSelected}
                      indeterminate={someSelected}
                      onChange={toggleAll}
                      label={t('pan.selectAll')}
                    />
                    {t('pan.selectAll')}
                  </label>
                </div>
              </div>
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-line bg-app-surface-2/40 px-4 py-1.5">
                <div className="flex flex-wrap items-center gap-1">
                  {(
                    [
                      ['all', '全部'],
                      ['video', '视频'],
                      ['audio', '音频'],
                      ['image', '图片'],
                      ['doc', '文档'],
                      ['archive', '压缩包'],
                    ] as const
                  ).map(([id, label]) => (
                    <button
                      key={id}
                      type="button"
                      onClick={() => setTypeFilter(id)}
                      className={cn(
                        'rounded px-2 py-0.5 text-[11px] transition-colors',
                        typeFilter === id
                          ? 'bg-ink text-app-surface'
                          : 'text-ink-muted hover:bg-app-surface-3 hover:text-ink',
                      )}
                    >
                      {label}
                    </button>
                  ))}
                </div>
                <div className="flex items-center gap-1 text-[11px]">
                  <span className="text-ink-faint">排序:</span>
                  {(
                    [
                      ['default', '默认'],
                      ['name', '名称'],
                      ['size', '大小'],
                    ] as const
                  ).map(([id, label]) => (
                    <button
                      key={id}
                      type="button"
                      onClick={() => setSortBy(id)}
                      className={cn(
                        'rounded px-1.5 py-0.5 transition-colors',
                        sortBy === id
                          ? 'bg-app-surface-3 font-medium text-ink'
                          : 'text-ink-muted hover:text-ink',
                      )}
                    >
                      {label}
                    </button>
                  ))}
                </div>
              </div>
              {result.notice && (
                <p className="border-b border-line bg-warn-soft px-4 py-2 text-[11.5px] text-warn">
                  {result.notice}
                </p>
              )}
              {rows.length === 0 ? (
                <p className="px-4 py-6 text-center text-[12px] text-ink-muted">
                  {t('pan.folderEmpty')}
                </p>
              ) : (
                <div className="max-h-[46vh] overflow-y-auto py-1">
                  {rows.map(({ node, depth }) => {
                    const isDir = node.is_dir
                    const unloadedDir = isDir && node.children_loaded === false
                    const ids = isDir ? leafMap.dirLeaves.get(node.fid) ?? [] : [node.fid]
                    const checked = !isDir && selected.has(node.fid)
                    const dirChecked = unloadedDir
                      ? selected.has(node.fid)
                      : isDir && ids.length > 0 && ids.every((fid) => selected.has(fid))
                    const dirPartial =
                      !unloadedDir && isDir && !dirChecked && ids.some((fid) => selected.has(fid))
                    const isOpen = isDir && expanded.has(node.fid)
                    const dirLoading = loadingDirs.has(node.fid)
                    const canPreview = !isDir && previewKindOf(node.name) !== null
                    return (
                      <div
                        key={node.fid}
                        className="flex items-center gap-2 px-4 py-[5px] text-[12px] hover:bg-app-surface-2"
                        style={{ paddingLeft: 16 + depth * 18 }}
                      >
                        {isDir ? (
                          <button
                            type="button"
                            onClick={() => void toggleExpand(node)}
                            aria-label={isOpen ? t('pan.collapse') : t('pan.expand')}
                            className="flex h-4 w-4 flex-shrink-0 items-center justify-center rounded text-ink-faint hover:bg-app-surface-3 hover:text-ink"
                          >
                            {dirLoading ? (
                              <Loader2 className="h-3 w-3 animate-spin" />
                            ) : isOpen ? (
                              <ChevronDown className="h-3.5 w-3.5" />
                            ) : (
                              <ChevronRight className="h-3.5 w-3.5" />
                            )}
                          </button>
                        ) : (
                          <span className="h-4 w-4 flex-shrink-0" />
                        )}
                        <TriCheckbox
                          checked={isDir ? dirChecked : checked}
                          indeterminate={dirPartial}
                          onChange={() => (isDir ? toggleDir(node) : toggleFile(node))}
                          label={node.name}
                        />
                        {isDir ? (
                          <Folder className="h-3.5 w-3.5 flex-shrink-0 text-ink-muted" />
                        ) : (
                          <FileDown className="h-3.5 w-3.5 flex-shrink-0 text-ink-faint" />
                        )}
                        <span className="min-w-0 flex-1 truncate text-ink" title={node.name}>
                          {node.name}
                        </span>
                        {canPreview && (
                          <button
                            type="button"
                            onClick={() => setPreviewTarget(node)}
                            title="在线预览"
                            className="rounded p-0.5 text-ink-muted hover:bg-app-surface-3 hover:text-ink"
                          >
                            <Eye className="h-3.5 w-3.5" />
                          </button>
                        )}
                        {isDir && (
                          <span className="num flex-shrink-0 text-[11px] text-ink-faint">
                            {unloadedDir ? '点击展开' : t('pan.folderCount', { count: ids.length })}
                          </span>
                        )}
                        <span className="num w-[72px] flex-shrink-0 text-right text-[11px] text-ink-faint">
                          {unloadedDir
                            ? '—'
                            : formatBytes(isDir ? leafMap.dirSize.get(node.fid) ?? 0 : node.size)}
                        </span>
                      </div>
                    )
                  })}
                </div>
              )}
              <div className="flex flex-wrap items-center justify-between gap-3 border-t border-line px-4 py-2.5">
                <span className="text-[11.5px] text-ink-muted">
                  {t('pan.selected', {
                    count: selected.size,
                    size: formatBytes(selectedSize),
                  })}
                </span>
                <div className="flex flex-wrap items-center gap-2">
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    disabled={subBusyId === '__new__'}
                    onClick={async () => {
                      if (!result) return
                      setSubBusyId('__new__')
                      try {
                        await panApi.createSubscription({
                          url: url.trim() || result.title,
                          code: code.trim(),
                          title: result.title,
                        })
                        await queryClient.invalidateQueries({ queryKey: ['pan', 'subscriptions'] })
                        toast.success('已加入分享追更订阅')
                      } catch (err) {
                        toast.error(getApiErrorMessage(err) || '订阅失败')
                      } finally {
                        setSubBusyId(null)
                      }
                    }}
                  >
                    订阅追更
                  </Button>
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    disabled={selected.size === 0}
                    onClick={() => {
                      setSaveDirFid('0')
                      setSaveDirPath([{ fid: '0', name: '根目录' }])
                      setSaveOpen(true)
                    }}
                  >
                    转存到我的网盘
                  </Button>
                  <Button
                    size="sm"
                    disabled={selected.size === 0 || adding}
                    onClick={() => void handleAdd()}
                  >
                    {adding ? <Loader2 className="animate-spin" /> : <FileDown />}
                    {adding ? t('pan.adding') : t('pan.addToDownload')}
                  </Button>
                </div>
              </div>
            </section>
          )}

          {subscriptions.length > 0 && (
            <section className="panel overflow-hidden">
              <div className="flex items-center justify-between border-b border-line px-4 py-2.5">
                <h2 className="text-[13px] font-semibold text-ink">
                  分享合集追更 ({subscriptions.length})
                </h2>
              </div>
              <div className="divide-y divide-line">
                {subscriptions.map((sub) => (
                  <div
                    key={sub.id}
                    className="flex flex-wrap items-center justify-between gap-2 px-4 py-2 text-[12px]"
                  >
                    <div className="min-w-0 flex-1">
                      <p className="truncate font-medium text-ink">{sub.title}</p>
                      <p className="truncate text-[11px] text-ink-muted">
                        {sub.provider_name} · 已跟踪 {sub.known_count} 个文件
                        {sub.last_added > 0 ? ` · 上次新增 ${sub.last_added} 个` : ''}
                      </p>
                    </div>
                    <div className="flex items-center gap-1.5">
                      <Button
                        type="button"
                        variant="outline"
                        size="sm"
                        disabled={subBusyId === sub.id}
                        className="h-7 gap-1 px-2 text-[11px]"
                        onClick={async () => {
                          setSubBusyId(sub.id)
                          try {
                            const { data } = await panApi.syncSubscription(sub.id)
                            await queryClient.invalidateQueries({ queryKey: ['pan', 'subscriptions'] })
                            await queryClient.invalidateQueries({ queryKey: ['linkDownloads'] })
                            toast.success(
                              data.added > 0
                                ? `发现并入队 ${data.added} 个新文件`
                                : '暂无新增文件',
                            )
                          } catch (err) {
                            toast.error(getApiErrorMessage(err) || '同步失败')
                          } finally {
                            setSubBusyId(null)
                          }
                        }}
                      >
                        <RotateCw className={cn('h-3 w-3', subBusyId === sub.id && 'animate-spin')} />
                        同步更新
                      </Button>
                      <Button
                        type="button"
                        variant="ghost"
                        size="sm"
                        className="h-7 px-2 text-[11px] text-bad hover:bg-bad-soft"
                        onClick={async () => {
                          await panApi.deleteSubscription(sub.id)
                          await queryClient.invalidateQueries({ queryKey: ['pan', 'subscriptions'] })
                        }}
                      >
                        取消订阅
                      </Button>
                    </div>
                  </div>
                ))}
              </div>
            </section>
          )}

          <section className="panel overflow-hidden">
            <div className="flex flex-wrap items-center justify-between gap-3 border-b border-line px-4 py-3">
              <div className="flex items-baseline gap-2">
                <h2 className="text-[13px] font-semibold text-ink">{t('recent.title')}</h2>
                {jobs.length > 0 && (
                  <span className="num text-[11px] text-ink-faint">
                    {t('pan.recentCount', { count: jobs.length })}
                  </span>
                )}
              </div>
              <div className="flex flex-wrap items-center gap-1.5">
                {jobs.some((j) => j.status === 'queued' || j.status === 'downloading') && (
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    disabled={batchBusy}
                    className="h-7 gap-1 px-2 text-[11px]"
                    onClick={() => void runBatchAction('pause_all')}
                  >
                    <Pause className="h-3 w-3" />
                    全部暂停
                  </Button>
                )}
                {jobs.some((j) => j.status === 'paused') && (
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    disabled={batchBusy}
                    className="h-7 gap-1 px-2 text-[11px]"
                    onClick={() => void runBatchAction('resume_all')}
                  >
                    <Play className="h-3 w-3" />
                    全部继续
                  </Button>
                )}
                {jobs.some((j) => j.status === 'failed') && (
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    disabled={batchBusy}
                    className="h-7 gap-1 px-2 text-[11px]"
                    onClick={() => void runBatchAction('retry_failed')}
                  >
                    <RotateCw className="h-3 w-3" />
                    重试失败
                  </Button>
                )}
                {jobs.some(
                  (j) =>
                    j.status === 'completed' ||
                    j.status === 'failed' ||
                    j.status === 'canceled' ||
                    j.status === 'rejected',
                ) && (
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    disabled={batchBusy}
                    className="h-7 gap-1 px-2 text-[11px] text-ink-muted"
                    onClick={() => void runBatchAction('clear_finished')}
                  >
                    清空已完成
                  </Button>
                )}
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  className="h-7 gap-1 px-2 text-[11px] [&_svg]:size-3"
                  onClick={() => void handleOpenFolder()}
                >
                  <FolderOpen />
                  {t('pan.openFolder')}
                </Button>
              </div>
            </div>

            {jobsQuery.isLoading ? (
              <div className="flex h-[96px] items-center justify-center gap-2 text-[12px] text-ink-muted">
                <Loader2 className="h-4 w-4 animate-spin" />
                {t('recent.loading')}
              </div>
            ) : jobsQuery.isError ? (
              <div className="flex flex-col items-center justify-center px-6 py-8 text-center">
                <p className="text-[12.5px] font-medium text-ink">{t('recent.loadFailed')}</p>
                <Button
                  variant="outline"
                  size="sm"
                  className="mt-3"
                  disabled={jobsQuery.isFetching}
                  onClick={() => void jobsQuery.refetch()}
                >
                  <RotateCw className={cn(jobsQuery.isFetching && 'animate-spin')} />
                  {t('errors.retry')}
                </Button>
              </div>
            ) : jobs.length === 0 ? (
              <div className="flex flex-col items-center justify-center px-6 py-10 text-center">
                <span className="flex h-10 w-10 items-center justify-center rounded-full bg-app-surface-3 text-ink-muted">
                  <FileDown className="h-4 w-4" />
                </span>
                <p className="mt-2.5 text-[12.5px] font-medium text-ink">{t('pan.recentEmpty')}</p>
                <p className="mt-1 text-[11.5px] text-ink-muted">{t('pan.recentEmptyHint')}</p>
              </div>
            ) : (
              <div>
                {jobs.map((job) => (
                  <PanJobRow
                    key={job.id}
                    job={job}
                    locale={i18n.language}
                    busy={busyId === job.id}
                    onReveal={() =>
                      void runJobAction(job, () => downloadApi.revealJob(job.id))
                    }
                    onPause={() => void runJobAction(job, () => downloadApi.pause(job.id))}
                    onResume={() => void runJobAction(job, () => downloadApi.resume(job.id))}
                    onCancel={() => void runJobAction(job, () => downloadApi.cancel(job.id))}
                    onRetry={() => void runJobAction(job, () => downloadApi.retry(job.id))}
                    onDelete={() => {
                      setDeleteError(null)
                      setDeleteTarget(job)
                    }}
                  />
                ))}
              </div>
            )}
          </section>
        </div>
      </div>

      <ScanLoginDialog
        open={scanOpen}
        platformName={
          scanProvider ? providerName(scanProvider) : t('pan.accountTitle')
        }
        mode="browser"
        session={scanSession}
        confirming={confirmScan.isPending}
        onConfirm={handleConfirmScan}
        onCancel={handleCancelScan}
      />

      <Dialog
        open={deleteTarget !== null}
        onOpenChange={(open) => {
          if (!open && !busyId) {
            setDeleteTarget(null)
            setDeleteError(null)
          }
        }}
      >
        <DialogContent className="max-w-md">
          <DialogHeader>
            <DialogTitle>{t('pan.deleteTitle')}</DialogTitle>
            <DialogDescription>
              {t('pan.deleteDesc', { name: deleteTarget?.filename ?? '' })}
            </DialogDescription>
          </DialogHeader>
          <div className="rounded-lg border border-line bg-app-surface-2 px-3.5 py-3 text-[12px] leading-[1.6] text-ink-secondary">
            {deleteTarget?.status === 'completed' && deleteTarget.size
              ? t('pan.deleteNote', { size: formatBytes(deleteTarget.size) })
              : t('pan.deleteKeepNote')}
          </div>
          {deleteError && <p className="text-[12px] leading-[1.6] text-bad">{deleteError}</p>}
          <DialogFooter>
            <Button
              variant="outline"
              onClick={() => {
                setDeleteTarget(null)
                setDeleteError(null)
              }}
              disabled={busyId !== null}
            >
              {t('recent.cancelDelete')}
            </Button>
            <Button
              variant="destructive"
              onClick={() => void handleDelete()}
              disabled={busyId !== null}
            >
              {busyId !== null && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
              {busyId !== null ? t('recent.deleting') : t('recent.confirmDelete')}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <Dialog open={Boolean(previewTarget)} onOpenChange={(open) => !open && setPreviewTarget(null)}>
        <DialogContent className="max-w-3xl">
          <DialogHeader>
            <DialogTitle className="truncate">{previewTarget?.name}</DialogTitle>
            <DialogDescription>
              {previewTarget ? formatBytes(previewTarget.size) : ''} · 在线直链试看（不落盘）
            </DialogDescription>
          </DialogHeader>
          {previewTarget && result && (() => {
            const src = panApi.previewUrl(result.parse_id, previewTarget.fid)
            const kind = previewKindOf(previewTarget.name)
            if (kind === 'video') {
              return (
                <video
                  src={src}
                  controls
                  autoPlay
                  className="max-h-[65vh] w-full rounded-lg bg-black"
                />
              )
            }
            if (kind === 'audio') {
              return <audio src={src} controls autoPlay className="w-full" />
            }
            if (kind === 'image') {
              return (
                <img
                  src={src}
                  alt={previewTarget.name}
                  className="mx-auto max-h-[65vh] rounded-lg object-contain"
                />
              )
            }
            return (
              <iframe
                src={src}
                title={previewTarget.name}
                className="h-[65vh] w-full rounded-lg border border-line"
              />
            )
          })()}
        </DialogContent>
      </Dialog>

      <Dialog open={saveOpen} onOpenChange={setSaveOpen}>
        <DialogContent className="max-w-lg">
          <DialogHeader>
            <DialogTitle>转存到我的网盘</DialogTitle>
            <DialogDescription>
              选择目标目录后将把选中的 {selected.size} 个条目转存到个人网盘（{result?.provider_name}）
            </DialogDescription>
          </DialogHeader>
          <div className="flex flex-wrap items-center gap-1 text-[11.5px] text-ink-muted">
            {saveDirPath.map((seg, idx) => (
              <button
                key={seg.fid}
                type="button"
                onClick={() => {
                  setSaveDirFid(seg.fid)
                  setSaveDirPath((prev) => prev.slice(0, idx + 1))
                }}
                className="rounded px-1.5 py-0.5 hover:bg-app-surface-2 hover:text-ink"
              >
                {idx > 0 ? `/ ${seg.name}` : seg.name}
              </button>
            ))}
          </div>
          <div className="max-h-[260px] divide-y divide-line overflow-y-auto rounded-lg border border-line">
            {driveFilesQuery.isLoading ? (
              <div className="flex items-center justify-center gap-2 py-8 text-[12px] text-ink-muted">
                <Loader2 className="h-4 w-4 animate-spin" />
                正在读取我的网盘目录…
              </div>
            ) : driveFilesQuery.isError ? (
              <p className="px-4 py-6 text-center text-[12px] text-bad">
                {getApiErrorMessage(driveFilesQuery.error) || '读取失败，请先登录对应网盘账号'}
              </p>
            ) : (driveFilesQuery.data?.files.filter((f) => f.is_dir).length ?? 0) === 0 ? (
              <p className="px-4 py-6 text-center text-[12px] text-ink-muted">当前目录下没有子文件夹</p>
            ) : (
              driveFilesQuery.data?.files
                .filter((f) => f.is_dir)
                .map((dir) => (
                  <button
                    key={dir.fid}
                    type="button"
                    onClick={() => {
                      setSaveDirFid(dir.fid)
                      setSaveDirPath((prev) => [...prev, { fid: dir.fid, name: dir.name }])
                    }}
                    className="flex w-full items-center gap-2 px-3 py-2 text-left text-[12px] hover:bg-app-surface-2"
                  >
                    <Folder className="h-3.5 w-3.5 text-ink-muted" />
                    <span className="truncate text-ink">{dir.name}</span>
                  </button>
                ))
            )}
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setSaveOpen(false)} disabled={saveBusy}>
              取消
            </Button>
            <Button
              disabled={saveBusy || !result || selected.size === 0}
              onClick={async () => {
                if (!result) return
                setSaveBusy(true)
                try {
                  const { data } = await panApi.saveToDrive(
                    result.parse_id,
                    Array.from(selected),
                    saveDirFid,
                  )
                  toast.success(`已转存 ${data.saved} 个条目到我的网盘`)
                  setSaveOpen(false)
                } catch (err) {
                  toast.error(getApiErrorMessage(err) || '转存失败')
                } finally {
                  setSaveBusy(false)
                }
              }}
            >
              {saveBusy && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
              确认转存到此目录
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  )
}

function TriCheckbox({
  checked,
  indeterminate = false,
  onChange,
  label,
}: {
  checked: boolean
  indeterminate?: boolean
  onChange: () => void
  label: string
}) {
  return (
    <label className="relative inline-flex flex-shrink-0 cursor-pointer items-center">
      <input
        type="checkbox"
        className="peer sr-only"
        checked={checked}
        onChange={onChange}
        aria-label={label}
      />
      <span
        className={cn(
          'flex h-4 w-4 items-center justify-center rounded-[5px] border transition-colors peer-focus-visible:ring-2 peer-focus-visible:ring-ink/15',
          checked || indeterminate
            ? 'border-ink bg-ink text-app-surface'
            : 'border-line-strong bg-app-surface',
        )}
      >
        {indeterminate ? (
          <Minus className="h-3 w-3" />
        ) : checked ? (
          <Check className="h-3 w-3" />
        ) : null}
      </span>
    </label>
  )
}

const ACTIVE_STATUSES = new Set(['queued', 'downloading', 'merging'])

function PanJobRow({
  job,
  locale,
  busy,
  onReveal,
  onPause,
  onResume,
  onCancel,
  onRetry,
  onDelete,
}: {
  job: LinkDownloadJob
  locale: string
  busy: boolean
  onReveal: () => void
  onPause: () => void
  onResume: () => void
  onCancel: () => void
  onRetry: () => void
  onDelete: () => void
}) {
  const { t } = useTranslation('download')
  const active = ACTIVE_STATUSES.has(job.status)
  const paused = job.status === 'paused'
  const failed = job.status === 'failed' || job.status === 'canceled'
  const percent = job.progress !== null ? Math.min(100, Math.max(0, job.progress)) : null

  const status = (() => {
    switch (job.status) {
      case 'downloading':
        return { icon: FileDown, className: 'text-info', label: t('recent.statusDownloading') }
      case 'merging':
        return { icon: Loader2, className: 'text-info', label: t('recent.statusMerging'), spin: true }
      case 'paused':
        return { icon: Pause, className: 'text-warn', label: t('recent.statusPaused') }
      case 'completed':
        return { icon: Check, className: 'text-good', label: t('recent.statusCompleted') }
      case 'failed':
        return { icon: AlertCircle, className: 'text-bad', label: t('recent.statusFailed') }
      case 'canceled':
        return { icon: X, className: 'text-ink-muted', label: t('recent.statusCanceled') }
      default:
        return { icon: Loader2, className: 'text-ink-muted', label: t('pan.queued'), spin: true }
    }
  })()
  const StatusIcon = status.icon

  return (
    <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5 border-b border-line px-4 py-2.5 last:border-b-0">
      <span className="flex h-7 w-7 flex-shrink-0 items-center justify-center rounded-md border border-line bg-app-surface-2 text-ink-faint">
        <FileDown className="h-3.5 w-3.5" />
      </span>
      <div className="min-w-0 flex-1">
        <p className="truncate text-[12px] text-ink" title={job.filename}>
          {job.filename}
        </p>
        <p className="mt-0.5 flex min-w-0 flex-wrap items-center gap-x-1.5 text-[10.5px] text-ink-faint">
          <span className="truncate">{job.platform || job.source}</span>
          <span>· {formatWhen(job.created_at, locale, t('recent.today'), t('recent.yesterday'))}</span>
          {failed && job.error && (
            <span className="truncate text-bad" title={job.error}>
              · {job.error}
            </span>
          )}
        </p>
        {(job.status === 'downloading' || paused) && percent !== null && (
          <span className="mt-1 block h-[3px] w-full max-w-[140px] overflow-hidden rounded-full bg-app-surface-3">
            <span
              className={cn(
                'block h-full transition-[width] duration-500',
                paused ? 'bg-warn' : 'bg-info',
              )}
              style={{ width: `${percent}%` }}
            />
          </span>
        )}
      </div>
      <span className="num w-[76px] flex-shrink-0 text-right text-[11.5px] text-ink-secondary">
        {job.size
          ? formatBytes(job.size)
          : active || paused
            ? formatBytes(job.downloaded)
            : '—'}
      </span>
      <span className={cn('flex w-[88px] flex-shrink-0 items-center gap-1 text-[11.5px]', status.className)}>
        <StatusIcon className={cn('h-3 w-3 flex-shrink-0', 'spin' in status && status.spin && 'animate-spin')} />
        <span className="truncate">
          {status.label}
          {(job.status === 'downloading' || paused) && percent !== null ? ` ${percent}%` : ''}
        </span>
      </span>
      <span className="flex flex-shrink-0 items-center justify-end gap-0.5">
        {active ? (
          <>
            <RowAction label={t('recent.pause')} icon={Pause} onClick={onPause} disabled={busy} />
            <RowAction label={t('recent.cancel')} icon={X} onClick={onCancel} disabled={busy} />
          </>
        ) : paused ? (
          <>
            <RowAction label={t('recent.resume')} icon={Play} onClick={onResume} disabled={busy} />
            <RowAction label={t('recent.cancel')} icon={X} onClick={onCancel} disabled={busy} />
          </>
        ) : failed ? (
          <RowAction label={t('recent.retry')} icon={RotateCw} onClick={onRetry} disabled={busy} />
        ) : (
          <RowAction label={t('recent.reveal')} icon={FolderOpen} onClick={onReveal} />
        )}
        <RowAction
          label={active ? t('recent.removeDisabled') : t('recent.removeRecord')}
          icon={Trash2}
          onClick={onDelete}
          disabled={active}
          danger
        />
      </span>
    </div>
  )
}

function RowAction({
  label,
  onClick,
  icon: Icon,
  disabled,
  danger,
}: {
  label: string
  onClick: () => void
  icon: typeof Check
  disabled?: boolean
  danger?: boolean
}) {
  return (
    <button
      type="button"
      aria-label={label}
      title={label}
      onClick={onClick}
      disabled={disabled}
      className={cn(
        'inline-flex h-6 w-6 items-center justify-center rounded text-ink-faint transition-colors',
        disabled
          ? 'cursor-not-allowed opacity-40'
          : danger
            ? 'hover:bg-bad-soft hover:text-bad'
            : 'hover:bg-app-surface-3 hover:text-ink-secondary',
      )}
    >
      <Icon className="h-3.5 w-3.5" />
    </button>
  )
}
