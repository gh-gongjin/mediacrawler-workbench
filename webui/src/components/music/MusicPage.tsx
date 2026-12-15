import { useCallback, useEffect, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { toast } from 'sonner'
import {
  AudioLines,
  Check,
  CheckCircle2,
  Download,
  FolderOpen,
  Info,
  Link2,
  ListMusic,
  Loader2,
  LogIn,
  Music2,
  Pause,
  Play,
  QrCode,
  RefreshCw,
  Search,
  SearchX,
  Sparkles,
  X,
} from 'lucide-react'
import { Button } from '@/components/ui/button'
import { Checkbox } from '@/components/ui/checkbox'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { musicApi } from '@/lib/api'
import { getApiErrorMessage } from '@/lib/apiError'
import { cn } from '@/lib/utils'
import { useMusicStore } from '@/store/musicStore'
import { useMusicPlayerStore } from '@/store/musicPlayerStore'
import type {
  MusicJob,
  MusicLoginState,
  MusicPlatformId,
  MusicQualityOption,
  MusicTrack,
  MusicViewId,
} from '@/types/music'
import { MUSIC_PLATFORM_IDS, MUSIC_VIEW_IDS } from '@/types/music'
import {
  COVER_GRADIENTS,
  QUALITY_SHORT,
  effectiveQuality,
  formatDuration,
  formatSize,
  minutesSince,
  qualityLabel,
  trackSizeMb,
} from './musicUtils'
import { MusicBrowse } from './MusicBrowse'

const PLATFORMS = MUSIC_VIEW_IDS

const PLATFORM_DOT: Record<MusicViewId, string> = {
  all: 'bg-ink',
  qq: 'bg-[#31c27c]',
  soda: 'bg-[#b7cf3a]',
  netease: 'bg-[#c20c0c]',
  kugou: 'bg-[#2ba0f5]',
  kuwo: 'bg-[#f5a623]',
}

const PLATFORM_ICON: Record<MusicViewId, string> = {
  all: 'bg-ink/10 text-ink',
  qq: 'bg-[#31c27c]/12 text-[#1a9e63]',
  soda: 'bg-[#b7cf3a]/20 text-[#71820f]',
  netease: 'bg-[#c20c0c]/10 text-[#c20c0c]',
  kugou: 'bg-[#2ba0f5]/12 text-[#1677c8]',
  kuwo: 'bg-[#f5a623]/15 text-[#b5741b]',
}

// 酷狗 / 酷我匿名都只有 128K，页面上就只给能得到的那档，不摆 320K / 无损诱饵
const QUALITY_OPTIONS: Record<MusicViewId, MusicQualityOption[]> = {
  all: ['auto'],
  qq: ['auto', 'flac', 'mp3_320', 'mp3_128'],
  soda: ['auto'],
  netease: ['auto', 'flac', 'mp3_320', 'mp3_128'],
  kugou: ['auto', 'mp3_128'],
  kuwo: ['auto', 'mp3_128'],
}

// 行内音质只列这首曲子真实有的档位；ape / aac 分别归到 FLAC / 128K 选项
const QUALITY_ALIASES: Record<string, MusicQualityOption[]> = {
  ape: ['flac'],
  aac: ['mp3_128'],
}

function supportsQuality(track: MusicTrack, option: MusicQualityOption): boolean {
  if (option === 'auto') return true
  const qualities = track.qualities ?? []
  if ((qualities as string[]).includes(option)) return true
  return qualities.some((quality) => (QUALITY_ALIASES[quality] ?? []).includes(option))
}

function qualityChoices(track: MusicTrack): MusicQualityOption[] {
  const options =
    QUALITY_OPTIONS[(track.platform || 'qq') as MusicViewId] ?? ['auto']
  if (!track.qualities?.length) return ['auto']
  const usable = new Set<MusicQualityOption>(['auto'])
  for (const quality of track.qualities) {
    if ((options as string[]).includes(quality)) {
      usable.add(quality as MusicQualityOption)
    }
    for (const alias of QUALITY_ALIASES[quality] ?? []) {
      if (options.includes(alias)) usable.add(alias)
    }
  }
  return options.filter((option) => usable.has(option))
}

const HOT_SEARCHES: Record<MusicViewId, string[]> = {
  all: ['周杰伦', '林俊杰', '邓紫棋', '五月天', '陈奕迅', '孙燕姿'],
  qq: ['周杰伦', '林俊杰', '邓紫棋', '五月天', '陈奕迅', '孙燕姿'],
  soda: ['周杰伦', '林俊杰', '邓紫棋', '五月天', '陈奕迅', '孙燕姿'],
  netease: ['周杰伦', '林俊杰', '邓紫棋', '五月天', '陈奕迅', '孙燕姿'],
  kugou: ['周杰伦', '林俊杰', '邓紫棋', '五月天', '陈奕迅', '孙燕姿'],
  kuwo: ['周杰伦', '林俊杰', '邓紫棋', '五月天', '陈奕迅', '孙燕姿'],
}

const RESOLVE_KINDS = ['song', 'playlist', 'album', 'toplist', 'singer', 'artist']

const EMPTY_LOGIN: MusicLoginState = { logged_in: false, account: '', error: '' }

/** 每个平台一份空登录态：平台清单在 types/music.ts 里加项时这里不用再改 */
function emptyLoginStates(): Record<MusicPlatformId, MusicLoginState> {
  return Object.fromEntries(
    MUSIC_PLATFORM_IDS.map((id) => [id, EMPTY_LOGIN]),
  ) as Record<MusicPlatformId, MusicLoginState>
}

/** 把接口回来的登录态合并进来，缺的平台保留原值（旧后端不会带新平台） */
function mergeLoginStates(
  prev: Record<MusicPlatformId, MusicLoginState>,
  incoming: Partial<Record<string, MusicLoginState>> | undefined,
): Record<MusicPlatformId, MusicLoginState> {
  const next = { ...prev }
  for (const id of MUSIC_PLATFORM_IDS) {
    const state = incoming?.[id]
    if (state) next[id] = state
  }
  return next
}

/** 'all' 只是第四个页签，不是真实平台；调单源接口前必须落到具体 id */
function viewRealId(id: MusicViewId): MusicPlatformId {
  return id === 'all' ? 'qq' : id
}

function asRealId(id: string): MusicPlatformId {
  return (MUSIC_PLATFORM_IDS as string[]).includes(id) ? (id as MusicPlatformId) : 'qq'
}

function candidateKey(track: MusicTrack): string {
  return `${track.platform}:${track.songmid || track.id || track.url}`
}

type NoteTone = 'ok' | 'warn' | 'error'

interface ActionNote {
  tone: NoteTone
  text: string
  detail?: string
}

/** 操作反馈落在结果面板内，不用顶部自动消失的提示条 */
function InlineNote({
  tone,
  children,
  onClose,
}: {
  tone: NoteTone
  children: ReactNode
  onClose?: () => void
}) {
  return (
    <div
      className={cn(
        'flex shrink-0 items-start gap-1.5 border-b px-4 py-2 text-[11px] leading-[1.5]',
        tone === 'ok' && 'border-good/20 bg-good-soft text-good',
        tone === 'warn' && 'border-warn/20 bg-warn-soft text-warn',
        tone === 'error' && 'border-bad/20 bg-bad-soft text-bad',
      )}
    >
      <Info className="mt-px h-3 w-3 shrink-0" />
      <div className="min-w-0 flex-1">{children}</div>
      {onClose && (
        <button
          type="button"
          onClick={onClose}
          aria-label="close"
          className="rounded p-0.5 opacity-70 transition-opacity hover:opacity-100"
        >
          <X className="h-3 w-3" />
        </button>
      )}
    </div>
  )
}

function qualityTone(quality: string): string {
  if (quality === 'flac' || quality === 'ape') {
    return 'border-good/25 bg-good-soft text-good'
  }
  if (quality === 'mp3_320') return 'border-line bg-app-surface-3 text-ink-secondary'
  return 'border-line bg-app-surface text-ink-muted'
}

function TrackCover({ track, index }: { track: MusicTrack; index: number }) {
  const [broken, setBroken] = useState(false)

  useEffect(() => {
    setBroken(false)
  }, [track.cover])

  if (track.cover && !broken) {
    return (
      <img
        src={musicApi.coverUrl(track.cover)}
        alt=""
        loading="lazy"
        onError={() => setBroken(true)}
        className="h-9 w-9 shrink-0 rounded-md border border-line object-cover"
      />
    )
  }

  return (
    <span
      className="flex h-9 w-9 shrink-0 items-center justify-center rounded-md text-[13px] font-semibold text-white shadow-sm"
      style={{ background: COVER_GRADIENTS[index % COVER_GRADIENTS.length] }}
    >
      {track.title.slice(0, 1)}
    </span>
  )
}

export function MusicPage() {
  const { t } = useTranslation('music')
  const platform = useMusicStore((state) => state.platform)
  const query = useMusicStore((state) => state.query)
  const quality = useMusicStore((state) => state.quality)
  const searched = useMusicStore((state) => state.searched)
  const resolved = useMusicStore((state) => state.resolved)
  const results = useMusicStore((state) => state.results)
  const sources = useMusicStore((state) => state.sources)
  const notice = useMusicStore((state) => state.notice)
  const switched = useMusicStore((state) => state.switched)
  const rowQuality = useMusicStore((state) => state.rowQuality)
  const selected = useMusicStore((state) => state.selected)
  const searching = useMusicStore((state) => state.searching)
  const setQuery = useMusicStore((state) => state.setQuery)
  const setQuality = useMusicStore((state) => state.setQuality)
  const setSelected = useMusicStore((state) => state.setSelected)
  const toggleSelected = useMusicStore((state) => state.toggleSelected)
  const setSwitched = useMusicStore((state) => state.setSwitched)
  const setRowQuality = useMusicStore((state) => state.setRowQuality)
  const clearResults = useMusicStore((state) => state.clearResults)
  const switchPlatform = useMusicStore((state) => state.switchPlatform)
  const beginSearch = useMusicStore((state) => state.beginSearch)
  const applyResults = useMusicStore((state) => state.applyResults)
  const failSearch = useMusicStore((state) => state.failSearch)
  const [loginState, setLoginState] = useState<Record<MusicPlatformId, MusicLoginState>>(
    emptyLoginStates,
  )
  const [loginTarget, setLoginTarget] = useState<MusicPlatformId | null>(null)
  const [loginBusy, setLoginBusy] = useState(false)
  const [loginChecking, setLoginChecking] = useState(false)
  const [jobs, setJobs] = useState<MusicJob[]>([])
  const [jobsError, setJobsError] = useState('')
  // 聚合视图的操作反馈：一律落在结果面板内，不新增顶部提示条
  const [actionNote, setActionNote] = useState<ActionNote | null>(null)
  const [linkPick, setLinkPick] = useState<string | null>(null)
  // 行内换源的瞬时状态：展开 / 候选 / 查找中 / 单条失败
  const [openRows, setOpenRows] = useState<Set<string>>(new Set())
  const [loadedRows, setLoadedRows] = useState<Set<string>>(new Set())
  const [switchingRows, setSwitchingRows] = useState<Set<string>>(new Set())
  const [switchCandidates, setSwitchCandidates] = useState<Record<string, MusicTrack[]>>({})
  const [switchErrors, setSwitchErrors] = useState<Record<string, string>>({})
  // 试听：解析中 / 该行的失败原因。反馈一律落在行内，不弹顶部提示条
  const [previewLoadingId, setPreviewLoadingId] = useState('')
  const [previewErrors, setPreviewErrors] = useState<Record<string, string>>({})
  const seenCompleted = useRef<Set<string> | null>(null)

  const isAll = platform === 'all'
  const realId = viewRealId(platform)
  // 聚合视图里点开整单时，结果面板头标明这张单子属于哪个平台；
  // 普通三源搜索仍显示「全部平台」，每行结果另有平台短名徽标
  const firstPlatform = results.length > 0 ? String(results[0]?.platform || '') : ''
  const resolvedPlatform = (MUSIC_PLATFORM_IDS as string[]).includes(firstPlatform)
    ? firstPlatform
    : ''
  const resultPlatform: string = isAll
    ? (resolved && resolvedPlatform ? resolvedPlatform : 'all')
    : realId
  const platformLabel = useCallback((id: MusicViewId) => t(`tab.${id}`), [t])
  const signedInCount = MUSIC_PLATFORM_IDS.filter(
    (id) => loginState[id]?.logged_in ?? false,
  ).length
  const platformOnline = isAll
    ? signedInCount === MUSIC_PLATFORM_IDS.length
    : (loginState[realId]?.logged_in ?? false)
  const account = isAll ? '' : (loginState[realId]?.account ?? '')

  // 'all' 结果里每行自带具体平台，会员拦截 / 音质估算必须按该行平台判断
  const trackOnline = (track: MusicTrack) =>
    loginState[
      (MUSIC_PLATFORM_IDS as string[]).includes(track.platform)
        ? (track.platform as MusicPlatformId)
        : realId
    ]?.logged_in ?? false

  // 试听复用全局小窗播放器：搜索结果里点播放就能先听，觉得合适再下载。
  // 先问一次后端「能听到哪儿」，才有办法如实标「试听片段」而不是假装整首。
  const playerTrackId = useMusicPlayerStore((state) => state.queue[state.index]?.id ?? '')
  const playerPlaying = useMusicPlayerStore((state) => state.playing)
  const playTracks = useMusicPlayerStore((state) => state.play)
  const togglePlayback = useMusicPlayerStore((state) => state.toggle)

  // 汽水搜索结果的 id 是空串，行 id 必须带平台和 songmid，否则多行会撞成同一个
  const previewRowId = (track: MusicTrack, index: number) =>
    `${asRealId(track.platform || realId)}:${track.songmid || track.id || String(index)}`

  const previewTrack = async (track: MusicTrack, index: number) => {
    const target = asRealId(track.platform || realId)
    const rowKey = previewRowId(track, index)
    const ident = String(track.songmid || track.id || '')
    if (playerTrackId === rowKey) {
      togglePlayback()
      return
    }
    setPreviewErrors((prev) => {
      if (!(rowKey in prev)) return prev
      const next = { ...prev }
      delete next[rowKey]
      return next
    })
    if (!ident) {
      setPreviewErrors((prev) => ({ ...prev, [rowKey]: t('preview.missingId') }))
      return
    }
    setPreviewLoadingId(rowKey)
    try {
      const { data: info } = await musicApi.previewInfo(
        target,
        ident,
        Boolean(track.vip),
        track.duration,
      )
      playTracks(
        [
          {
            id: rowKey,
            title: track.title,
            artist: track.artist,
            album: track.album,
            cover: track.cover ? musicApi.coverUrl(track.cover) : '',
            media: musicApi.previewUrl(target, ident, Boolean(track.vip), track.duration),
            path: '',
            hasLyrics: false,
            duration: track.duration,
            clipSeconds: info.clip ? (info.seconds > 0 ? info.seconds : -1) : 0,
          },
        ],
        rowKey,
      )
    } catch (error) {
      setPreviewErrors((prev) => ({ ...prev, [rowKey]: getApiErrorMessage(error) }))
    } finally {
      setPreviewLoadingId('')
    }
  }

  // 「用此源」只换展示与入队用的曲目内容，行 id 保持不变，勾选状态不会丢；
  // 候选列表留在 row 上供换源面板使用，不进 /music/jobs 的 payload
  const effectiveTrack = (row: MusicTrack): MusicTrack => {
    const chosen = switched[row.id]
    if (!chosen) return row
    return { ...chosen, id: row.id, candidates: [], group_key: row.group_key }
  }

  const effectiveTracks = results.map(effectiveTrack)
  const allSelected =
    effectiveTracks.length > 0 && effectiveTracks.every((track) => selected.has(track.id))
  const selectedTracks = effectiveTracks.filter((track) => selected.has(track.id))
  const estimateMb = Math.round(
    selectedTracks.reduce((sum, track) => {
      const effective = effectiveQuality(
        track,
        rowQuality[track.id] ?? quality,
        trackOnline(track),
      )
      return sum + (effective ? trackSizeMb(track.duration, effective) : 0)
    }, 0),
  )

  const activeJobs = jobs.filter(
    (job) => job.status === 'waiting' || job.status === 'downloading',
  )
  const failedJobs = jobs.filter((job) => job.status === 'failed')
  const recentJobs = jobs
    .filter((job) => job.status === 'completed')
    .sort((a, b) => (b.finished_at || '').localeCompare(a.finished_at || ''))
    .slice(0, 4)

  const refreshStatus = useCallback(async () => {
    try {
      const { data } = await musicApi.status()
      setLoginState((prev) => mergeLoginStates(prev, data.platforms))
    } catch {
      // 登录态读不到时保持上次结果，不打扰用户
    }
  }, [])

  const refreshJobs = useCallback(async () => {
    try {
      const { data } = await musicApi.jobs()
      setJobs(data.jobs)
      setJobsError('')
      const completed = data.jobs.filter((job) => job.status === 'completed')
      if (seenCompleted.current === null) {
        seenCompleted.current = new Set(completed.map((job) => job.id))
        return
      }
      const fresh = completed.filter((job) => !seenCompleted.current?.has(job.id))
      if (fresh.length === 0) return
      fresh.forEach((job) => seenCompleted.current?.add(job.id))
      toast.success(t('queue.doneToast', { count: fresh.length, title: fresh[0].title }), {
        description: t('queue.doneHint', { platform: platformLabel(fresh[0].platform) }),
      })
    } catch (error) {
      setJobsError(getApiErrorMessage(error))
    }
  }, [platformLabel, t])

  useEffect(() => {
    void refreshStatus()
    void refreshJobs()
    const timer = window.setInterval(() => {
      void refreshJobs()
    }, 2000)
    return () => window.clearInterval(timer)
  }, [refreshJobs, refreshStatus])

  // 换页签就是换一批结果：展开的候选、页面内反馈都跟着复位
  useEffect(() => {
    setOpenRows(new Set())
    setLoadedRows(new Set())
    setSwitchingRows(new Set())
    setSwitchCandidates({})
    setSwitchErrors({})
    setActionNote(null)
    setLinkPick(null)
  }, [platform])

  const runSearch = async (raw?: string, override?: MusicViewId) => {
    const active = override ?? platform
    const value = (raw ?? query).trim()
    if (!value) {
      toast.warning(t('search.emptyQuery'))
      return
    }
    const isLink = /^https?:\/\//i.test(value)
    setActionNote(null)
    setLinkPick(null)
    // 链接属于具体平台，聚合视图没有可落地的 resolve 目标；把选择权放在结果面板里
    if (isLink && active === 'all') {
      setLinkPick(value)
      setActionNote({
        tone: 'warn',
        text: t('result.allLinkTitle'),
        detail: t('result.allLinkHint'),
      })
      return
    }
    if (raw !== undefined) setQuery(value)
    const token = beginSearch()
    try {
      if (isLink) {
        const { data } = await musicApi.resolve(viewRealId(active), value)
        const applied = applyResults(token, {
          searched: '',
          resolved: {
            kind: RESOLVE_KINDS.includes(data.kind) ? data.kind : 'link',
            title: data.title || value,
            total: data.total || data.tracks.length,
          },
          results: data.tracks,
        })
        if (applied) toast.success(t('search.linkParsed', { count: data.tracks.length }))
      } else if (active === 'all') {
        // 聚合搜索：三源并发结果 + 逐源状态，反馈只落在结果面板里
        const { data } = await musicApi.searchMulti(MUSIC_PLATFORM_IDS, value)
        applyResults(token, {
          searched: value,
          resolved: null,
          results: data.tracks,
          sources: data.sources ?? [],
          notice: data.notice ?? '',
        })
      } else {
        const { data } = await musicApi.search(viewRealId(active), value)
        const applied = applyResults(token, {
          searched: value,
          resolved: null,
          results: data.tracks,
        })
        if (applied && data.notice) toast.info(data.notice)
      }
    } catch (error) {
      if (failSearch(token)) {
        if (active === 'all') {
          setActionNote({ tone: 'error', text: getApiErrorMessage(error) })
        } else {
          toast.error(getApiErrorMessage(error))
        }
      }
    }
  }

  const pickLinkPlatform = (id: MusicPlatformId) => {
    const link = linkPick
    setLinkPick(null)
    setActionNote(null)
    if (!link) return
    switchPlatform(id)
    void runSearch(link, id)
  }

  const clearSearch = () => {
    setQuery('')
    clearResults()
  }

  const toggleAll = () => {
    setSelected(allSelected ? new Set() : new Set(results.map((track) => track.id)))
  }

  const enqueue = async (tracks: MusicTrack[]) => {
    if (tracks.length === 0) return
    // 聚合结果里每行自带平台，必须按平台分组入队；把 'all' 传给后端会被拒
    const vipBlocked = tracks.filter((track) => track.vip && !trackOnline(track))
    const blockedIds = new Set(vipBlocked.map((track) => track.id))
    const sendable = tracks.filter((track) => !blockedIds.has(track.id))
    if (vipBlocked.length > 0 && sendable.length === 0) {
      if (isAll) {
        setActionNote({
          tone: 'warn',
          text: t('result.vipBlockedMixed', { count: vipBlocked.length }),
        })
      } else {
        toast.warning(
          t('queue.vipNeedsLogin', {
            count: vipBlocked.length,
            platform: platformLabel(platform),
          }),
          {
            description: t('queue.vipNeedsLoginHint'),
            action: { label: t('queue.goLogin'), onClick: () => void startLogin(realId) },
          },
        )
      }
      return
    }
    // 每行音质可能不同，按「平台 + 音质」分组入队，后端接口不用改
    const groups = new Map<
      string,
      { platform: MusicPlatformId; option: MusicQualityOption; tracks: MusicTrack[] }
    >()
    sendable.forEach((track) => {
      const id = asRealId(track.platform || realId)
      const option = rowQuality[track.id] ?? quality
      const key = `${id}:${option}`
      const group = groups.get(key) ?? { platform: id, option, tracks: [] }
      group.tracks.push(track)
      groups.set(key, group)
    })
    try {
      let queued = 0
      let missingQuality = 0
      for (const { platform: id, option, tracks } of groups.values()) {
        const { data } = await musicApi.enqueue(id, option, tracks)
        queued += data.jobs.length
        setJobs((prev) => {
          const merged = new Map(prev.map((job) => [job.id, job]))
          data.jobs.forEach((job) => merged.set(job.id, job))
          return [...merged.values()]
        })
        if (option !== 'auto') {
          missingQuality += tracks.filter((track) => !supportsQuality(track, option)).length
        }
      }
      const hint =
        vipBlocked.length > 0
          ? isAll
            ? t('result.vipBlockedMixed', { count: vipBlocked.length })
            : t('queue.vipNeedsLogin', {
                count: vipBlocked.length,
                platform: platformLabel(platform),
              })
          : missingQuality > 0
            ? t('queue.downgradeQuality', { count: missingQuality })
            : ''
      if (isAll) {
        setActionNote({
          tone: hint ? 'warn' : 'ok',
          text: t('result.enqueuedMixed', { count: queued }),
          detail: hint || undefined,
        })
      } else {
        const message = t('queue.queued', { count: queued })
        if (hint) toast.success(message, { description: hint })
        else toast.success(message)
      }
    } catch (error) {
      if (isAll) setActionNote({ tone: 'error', text: getApiErrorMessage(error) })
      else toast.error(getApiErrorMessage(error))
    }
  }

  const enqueueSelected = () => {
    const tracks = selectedTracks
    setSelected(new Set())
    void enqueue(tracks)
  }

  // 展开行内换源：先用已折叠的 candidates 立即出结果，再向其它平台补查同曲
  const toggleSourcePanel = async (row: MusicTrack) => {
    const rowId = row.id
    if (openRows.has(rowId)) {
      setOpenRows((prev) => {
        const next = new Set(prev)
        next.delete(rowId)
        return next
      })
      return
    }
    setOpenRows((prev) => new Set(prev).add(rowId))
    const seeded = row.candidates ?? []
    if (!switchCandidates[rowId]) {
      setSwitchCandidates((prev) => ({ ...prev, [rowId]: seeded }))
    }
    if (loadedRows.has(rowId) || switchingRows.has(rowId)) return
    setLoadedRows((prev) => new Set(prev).add(rowId))
    setSwitchErrors((prev) => {
      const next = { ...prev }
      delete next[rowId]
      return next
    })
    setSwitchingRows((prev) => new Set(prev).add(rowId))
    const current = effectiveTrack(row)
    try {
      const { data } = await musicApi.switchSource(
        asRealId(current.platform || realId),
        current.title,
        current.artist,
        current.duration,
      )
      const seen = new Set<string>([candidateKey(current)])
      const merged: MusicTrack[] = []
      for (const item of [...seeded, ...(data.candidates ?? [])]) {
        const key = candidateKey(item)
        if (seen.has(key)) continue
        seen.add(key)
        merged.push(item)
      }
      setSwitchCandidates((prev) => ({ ...prev, [rowId]: merged }))
      setSwitchErrors((prev) => {
        const next = { ...prev }
        if (merged.length === 0) {
          next[rowId] = data.sources?.some((item) => item.status === 'error')
            ? t('source.switchFailed')
            : t('source.switchEmpty')
        } else {
          delete next[rowId]
        }
        return next
      })
    } catch (error) {
      setSwitchErrors((prev) => ({ ...prev, [rowId]: getApiErrorMessage(error) }))
    } finally {
      setSwitchingRows((prev) => {
        const next = new Set(prev)
        next.delete(rowId)
        return next
      })
    }
  }

  const useSource = (rowId: string, candidate: MusicTrack) => {
    setSwitched(rowId, candidate)
    setOpenRows((prev) => {
      const next = new Set(prev)
      next.delete(rowId)
      return next
    })
    setActionNote(null)
  }

  const restoreSource = (rowId: string) => {
    setSwitched(rowId, null)
    setActionNote(null)
  }

  const cancelItem = async (job: MusicJob) => {
    try {
      const { data: updated } = await musicApi.cancelJob(job.id)
      setJobs((prev) => prev.map((item) => (item.id === updated.id ? updated : item)))
    } catch (error) {
      toast.error(getApiErrorMessage(error))
    }
  }

  const removeItem = async (job: MusicJob) => {
    try {
      await musicApi.dismissJob(job.id)
      setJobs((prev) => prev.filter((item) => item.id !== job.id))
    } catch (error) {
      toast.error(getApiErrorMessage(error))
    }
  }

  const retryItem = async (job: MusicJob) => {
    try {
      const { data: updated } = await musicApi.retryJob(job.id)
      setJobs((prev) => prev.map((item) => (item.id === updated.id ? updated : item)))
    } catch (error) {
      toast.error(getApiErrorMessage(error))
    }
  }

  const retryAllFailed = async () => {
    try {
      const { data } = await musicApi.retryFailedJobs()
      const byId = new Map(data.jobs.map((j) => [j.id, j]))
      setJobs((prev) => prev.map((item) => byId.get(item.id) ?? item))
      if (data.jobs.length > 0) {
        toast.success(`已重新加入队列 ${data.jobs.length} 首`)
      }
    } catch (error) {
      toast.error(getApiErrorMessage(error))
    }
  }

  const startLogin = async (target: MusicPlatformId) => {
    setLoginTarget(target)
    setLoginBusy(true)
    try {
      await musicApi.login(target)
      toast.message(t('login.opened', { platform: platformLabel(target) }))
    } catch (error) {
      toast.error(getApiErrorMessage(error))
    } finally {
      setLoginBusy(false)
    }
  }

  const checkLogin = async () => {
    if (!loginTarget) return
    setLoginChecking(true)
    try {
      await refreshStatus()
      const { data } = await musicApi.status()
      const state = data.platforms[loginTarget]
      setLoginState((prev) => mergeLoginStates(prev, data.platforms))
      if (state?.logged_in) {
        toast.success(t('login.success', { platform: platformLabel(loginTarget) }))
        setLoginTarget(null)
      } else {
        toast.warning(t('login.notDetected'))
      }
    } catch (error) {
      toast.error(getApiErrorMessage(error))
    } finally {
      setLoginChecking(false)
    }
  }

  const openPath = async (path: string) => {
    try {
      await musicApi.openFolder(path)
    } catch (error) {
      toast.error(getApiErrorMessage(error))
    }
  }

  const openMusicRoot = () => void openPath('')

  const clearFinished = async () => {
    try {
      await musicApi.clearFinished()
      setJobs((prev) => prev.filter((job) => job.status === 'waiting' || job.status === 'downloading'))
    } catch (error) {
      toast.error(getApiErrorMessage(error))
    }
  }

  const formatRecentTime = (iso: string) => {
    const minutes = minutesSince(iso)
    if (minutes < 1) return t('recent.justNow')
    if (minutes < 60) return t('recent.minutesAgo', { count: minutes })
    const hours = Math.floor(minutes / 60)
    if (hours < 24) return t('recent.hoursAgo', { count: hours })
    return t('recent.daysAgo', { count: Math.floor(hours / 24) })
  }

  const formatSpeed = (speed: number) => {
    if (!speed || speed <= 0) return ''
    const mb = speed / 1024 / 1024
    return mb >= 1 ? `${mb.toFixed(1)} MB/s` : `${Math.max(1, Math.round(speed / 1024))} KB/s`
  }

  const hotChips = (className?: string) => {
    const items = HOT_SEARCHES[platform]
    if (items.length === 0) return null
    return (
      <div className={cn('flex flex-wrap gap-1.5', className)}>
        {items.map((item) => (
          <button
            key={item}
            type="button"
            onClick={() => void runSearch(item)}
            className="rounded-full border border-line bg-app-surface px-2 py-0.5 text-[11px] text-ink-secondary transition-colors hover:border-line-strong hover:text-ink"
          >
            {item}
          </button>
        ))}
      </div>
    )
  }

  const resolvedKind = resolved
    ? RESOLVE_KINDS.includes(resolved.kind)
      ? resolved.kind
      : 'link'
    : ''

  return (
    <div className="flex h-full min-h-0 flex-col">
      <header className="mb-4 flex flex-none flex-col gap-3 px-5 pt-6 lg:px-7 lg:pt-7">
        <div className="flex min-w-0 items-start gap-2.5">
          <span className="mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-ink text-app-surface">
            <AudioLines className="h-4 w-4" />
          </span>
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <h1 className="text-[17px] font-semibold tracking-tight text-ink">
                {t('page.title')}
              </h1>
              <span className="rounded border border-line bg-app-surface-3 px-1.5 py-0.5 text-[10px] font-medium text-ink-muted">
                {t('page.local')}
              </span>
            </div>
            <p className="mt-0.5 text-[11.5px] text-ink-muted">{t('page.description')}</p>
          </div>
        </div>
        <div
          className="inline-flex max-w-full flex-wrap self-start rounded-lg border border-line bg-app-surface-2 p-0.5 lg:flex-nowrap"
          role="tablist"
          aria-label={t('tab.label')}
        >
          {PLATFORMS.map((id) => {
            const active = platform === id
            return (
              <button
                key={id}
                type="button"
                role="tab"
                aria-selected={active}
                onClick={() => switchPlatform(id)}
                className={cn(
                  'flex shrink-0 items-center gap-1.5 whitespace-nowrap rounded-[6px] px-3 py-1.5 text-[12.5px] transition-colors',
                  active
                    ? 'bg-app-surface-3 font-medium text-ink'
                    : 'text-ink-muted hover:text-ink',
                )}
              >
                <span
                  className={cn(
                    'h-1.5 w-1.5 rounded-full',
                    PLATFORM_DOT[id],
                  )}
                />
                {/* 窄面板里放不下六个全名：换短名 + 换行，别让「酷我」被挤到横向滚动外面 */}
                <span className="hidden sm:inline">{t(`tab.${id}`)}</span>
                <span className="sm:hidden">
                  {id === 'all' ? t('browse.all') : t(`source.short.${id}`)}
                </span>              </button>
            )
          })}
        </div>
      </header>

      {/* 宽屏下页面本身不滚：结果列表在 panel 内独立滚动；窄屏仍保留整页滚动兜底 */}
      <div className="min-h-0 flex-1 overflow-y-auto px-5 pb-6 lg:px-7 lg:pb-7 xl:flex xl:flex-col xl:overflow-hidden">
        <div className="grid grid-cols-1 items-start gap-4 xl:min-h-0 xl:flex-1 xl:items-stretch xl:grid-cols-[minmax(0,1fr)_332px]">
          <div className="flex min-w-0 flex-col gap-4 xl:min-h-0">
            <section className="panel shrink-0">
              <form
                className="flex flex-wrap items-center gap-2.5 px-4 py-3"
                onSubmit={(event) => {
                  event.preventDefault()
                  void runSearch()
                }}
              >
                <Search className="h-4 w-4 shrink-0 text-ink-faint" />
                <input
                  value={query}
                  onChange={(event) => setQuery(event.target.value)}
                  placeholder={
                    platform === 'soda' ? t('search.placeholderSoda') : t('search.placeholder')
                  }
                  aria-label={t('search.placeholder')}
                  spellCheck={false}
                  className="h-8 min-w-[180px] flex-1 bg-transparent text-[13px] text-ink outline-none placeholder:text-ink-faint"
                />
                {query.trim().length > 0 && (
                  <button
                    type="button"
                    aria-label={t('search.clear')}
                    title={t('search.clear')}
                    onClick={clearSearch}
                    className="rounded-md p-1.5 text-ink-faint transition-colors hover:bg-app-surface-3 hover:text-ink-secondary"
                  >
                    <X className="h-3.5 w-3.5" />
                  </button>
                )}
                <span className="hidden text-[11px] text-ink-faint sm:inline">
                  {t('quality.label')}
                </span>
                <Select
                  value={quality}
                  onValueChange={(value) => setQuality(value as MusicQualityOption)}
                >
                  <SelectTrigger
                    className="h-8 w-[136px] rounded-md text-[12px]"
                    aria-label={t('quality.label')}
                  >
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {QUALITY_OPTIONS[platform].map((option) => (
                      <SelectItem key={option} value={option}>
                        {t(`quality.${option}`)}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
                <Button type="submit" size="sm" className="h-8" disabled={searching}>
                  {searching ? <Loader2 className="animate-spin" /> : <Search />}
                  {searching ? t('search.searching') : t('search.submit')}
                </Button>
              </form>
              <div className="flex flex-wrap items-center gap-x-2 gap-y-1.5 border-t border-line px-4 py-2">
                {HOT_SEARCHES[platform].length > 0 && (
                  <>
                    <span className="text-[11px] text-ink-faint">{t('search.hot')}</span>
                    {HOT_SEARCHES[platform].map((item) => (
                      <button
                        key={item}
                        type="button"
                        onClick={() => void runSearch(item)}
                        className="rounded-full border border-line bg-app-surface px-2 py-0.5 text-[11px] text-ink-secondary transition-colors hover:border-line-strong hover:text-ink"
                      >
                        {item}
                      </button>
                    ))}
                  </>
                )}
                <span
                  className={cn(
                    'hidden items-center gap-1 text-[11px] text-ink-faint md:inline-flex',
                    HOT_SEARCHES[platform].length === 0 ? 'ml-0' : 'ml-auto',
                  )}
                >
                  <Link2 className="h-3 w-3" />
                  {platform === 'all'
                    ? t('search.allLinkHint')
                    : platform === 'soda'
                      ? t('search.sodaLinkHint')
                      : t('search.linkHint')}
                </span>
              </div>
            </section>

            {/* M2-a：榜单 / 分类歌单入口，点开整单后复用下方结果区勾选入队。
                展开的入口面板也要有高度上限，否则会把下方结果列表挤没。 */}
            <div className="min-h-0 shrink-0 xl:max-h-[30%] xl:overflow-y-auto">
              <MusicBrowse platform={platform} />
            </div>

            <section className="panel flex min-h-0 flex-col overflow-hidden xl:min-h-[160px] xl:flex-1">
              <div className="panel-header flex-wrap gap-y-2 shrink-0">
                <div className="flex min-w-0 items-center gap-2.5">
                  <Checkbox
                    checked={allSelected}
                    disabled={results.length === 0}
                    onCheckedChange={toggleAll}
                    aria-label={t('result.selectAll')}
                  />
                  <div className="flex min-w-0 flex-wrap items-baseline gap-x-2 gap-y-0.5">
                    <h2 className="text-[13px] font-semibold tracking-tight text-ink">
                      {resolved
                        ? t('result.resolveTitle')
                        : searched
                          ? t('result.searchTitle')
                          : t('result.idleTitle')}
                    </h2>
                    {resolved && (
                      <span className="max-w-[320px] truncate text-[11px] text-ink-muted">
                        {t(`result.kind.${resolvedKind}`)} · {resolved.title}
                      </span>
                    )}
                    {searched && (
                      <span className="max-w-[280px] truncate text-[11px] text-ink-muted">
                        {t('result.forKeyword', { keyword: searched })}
                      </span>
                    )}
                    {results.length > 0 && (
                      <span className="num text-[11px] text-ink-faint">
                        {t('result.count', { count: results.length })}
                      </span>
                    )}
                    {results.length > 0 && (
                      <span
                        data-result-platform={resultPlatform}
                        className="shrink-0 rounded border border-line bg-app-surface-3 px-1.5 py-0.5 text-[10px] font-medium text-ink-muted"
                      >
                        {resultPlatform === 'all'
                          ? t('tab.all')
                          : t(`tab.${resultPlatform}`)}
                      </span>
                    )}
                  </div>
                </div>
                <div className="flex items-center gap-2.5">
                  {selected.size > 0 && (
                    <span className="num hidden text-[11px] text-ink-muted sm:inline">
                      {t('result.selected', { count: selected.size })} ·{' '}
                      {t('result.estimate', { size: estimateMb })}
                    </span>
                  )}
                  <Button
                    type="button"
                    size="sm"
                    disabled={selected.size === 0 || searching}
                    onClick={enqueueSelected}
                  >
                    <Download />
                    {selected.size > 0
                      ? t('result.downloadSelected', { count: selected.size })
                      : t('result.downloadSelectedAny')}
                  </Button>
                </div>
              </div>

              {isAll && sources.length > 0 && (
                <div className="flex shrink-0 flex-wrap items-center gap-1.5 border-b border-line bg-app-surface-2/60 px-4 py-2 text-[10.5px]">
                  <span className="shrink-0 text-ink-faint">{t('result.sourcesLabel')}</span>
                  {sources.map((item) => (
                    <span
                      key={item.platform}
                      className={cn(
                        'rounded border px-1.5 py-0.5',
                        item.status === 'ok'
                          ? 'border-good/25 bg-good-soft text-good'
                          : 'border-warn/25 bg-warn-soft text-warn',
                      )}
                    >
                      {t(`tab.${asRealId(item.platform)}`)} ·{' '}
                      {item.status === 'ok'
                        ? t('result.sourceCount', { count: item.count })
                        : t('result.sourceFailed')}
                    </span>
                  ))}
                </div>
              )}
              {isAll && notice && <InlineNote tone="warn">{notice}</InlineNote>}
              {actionNote && (
                <InlineNote
                  tone={actionNote.tone}
                  onClose={() => {
                    setActionNote(null)
                    setLinkPick(null)
                  }}
                >
                  <span>{actionNote.text}</span>
                  {actionNote.detail && (
                    <span className="ml-1 opacity-80">{actionNote.detail}</span>
                  )}
                  {linkPick && (
                    <div className="mt-1.5 flex flex-wrap gap-1.5">
                      {MUSIC_PLATFORM_IDS.map((id) => (
                        <button
                          key={id}
                          type="button"
                          onClick={() => pickLinkPlatform(id)}
                          className="rounded border border-line bg-app-surface px-2 py-0.5 text-[10.5px] text-ink-secondary transition-colors hover:border-line-strong hover:text-ink"
                        >
                          {t('result.switchTo', { platform: t(`tab.${id}`) })}
                        </button>
                      ))}
                    </div>
                  )}
                </InlineNote>
              )}

              {searching ? (
                <div className="max-h-[46vh] min-h-0 divide-y divide-line overflow-y-auto xl:max-h-none xl:flex-1 xl:[contain:paint]">
                  {[0, 1, 2].map((index) => (
                    <div key={index} className="flex items-center gap-3 px-4 py-3">
                      <span className="h-4 w-4 animate-pulse rounded bg-app-surface-3" />
                      <span className="h-9 w-9 animate-pulse rounded-md bg-app-surface-3" />
                      <div className="flex-1 space-y-1.5">
                        <span className="block h-2.5 w-1/3 animate-pulse rounded bg-app-surface-3" />
                        <span className="block h-2 w-1/5 animate-pulse rounded bg-app-surface-3" />
                      </div>
                    </div>
                  ))}
                </div>
              ) : results.length === 0 ? (
                <div className="flex max-h-[46vh] min-h-0 flex-col items-center gap-1.5 overflow-y-auto px-6 py-12 text-center xl:max-h-none xl:flex-1 xl:[contain:paint]">
                  <span className="flex h-10 w-10 items-center justify-center rounded-full bg-app-surface-3 text-ink-faint">
                    {searched || resolved ? (
                      <SearchX className="h-4 w-4" />
                    ) : (
                      <Music2 className="h-4 w-4" />
                    )}
                  </span>
                  <p className="mt-1 text-[12.5px] font-medium text-ink">
                    {searched || resolved ? t('result.empty') : t('result.idle')}
                  </p>
                  <p className="text-[11.5px] text-ink-muted">
                    {searched || resolved ? t('result.emptyHint') : t('result.idleHint')}
                  </p>
                  {hotChips('mt-2 justify-center')}
                </div>
              ) : (
                <>
                  <div className="grid shrink-0 grid-cols-[auto_minmax(0,1fr)_24px] items-center gap-3 border-b border-line bg-app-surface-2/60 px-4 py-1.5 text-[10.5px] text-ink-faint sm:grid-cols-[auto_minmax(0,1fr)_44px_56px_76px_24px_24px]">
                    <span className="w-4" />
                    <span>{t('result.colSong')}</span>
                    <span className="hidden text-right sm:block">{t('result.colDuration')}</span>
                    <span className="hidden text-right sm:block">{t('result.colSize')}</span>
                    <span className="hidden text-center sm:block">{t('result.colQuality')}</span>
                    {/* 窄面板不单独给试听留列：那一列会挤掉标题，试听改点封面 */}
                    <span className="hidden sm:block" />
                    <span />
                  </div>
                  <div
                    data-result-list=""
                    className="max-h-[46vh] min-h-0 divide-y divide-line overflow-y-auto xl:max-h-none xl:flex-1 xl:[contain:paint]"
                  >
                    {results.map((row, index) => {
                      const track = effectiveTrack(row)
                      const rowId = row.id
                      const playRowId = previewRowId(row, index)
                      const playingRow = playerTrackId === playRowId
                      const playLabel =
                        playingRow && playerPlaying
                          ? t('preview.pause')
                          : t('preview.play', { title: track.title })
                      const qualityOption = rowQuality[rowId] ?? quality
                      const shownQuality = effectiveQuality(
                        track,
                        qualityOption,
                        trackOnline(track),
                      )
                      const choices = qualityChoices(track)
                      const sizeMb = shownQuality
                        ? trackSizeMb(track.duration, shownQuality)
                        : 0
                      const candidates = switchCandidates[rowId] ?? row.candidates ?? []
                      const panelOpen = openRows.has(rowId)
                      const switching = switchingRows.has(rowId)
                      const switchError = switchErrors[rowId] ?? ''
                      const hasSwitched = Boolean(switched[rowId])
                      const candidateCount = row.candidates?.length ?? 0
                      return (
                        <div key={`${rowId}-${index}`}>
                          <div className="group grid grid-cols-[auto_minmax(0,1fr)_24px] items-center gap-3 px-4 py-2.5 transition-colors hover:bg-app-surface-2 sm:grid-cols-[auto_minmax(0,1fr)_44px_56px_76px_24px_24px]">
                            <Checkbox
                              checked={selected.has(rowId)}
                              onCheckedChange={() => toggleSelected(rowId)}
                              aria-label={track.title}
                            />
                            <div className="flex min-w-0 items-center gap-2.5">
                              <button
                                type="button"
                                onClick={() => void previewTrack(track, index)}
                                aria-label={playLabel}
                                title={playLabel}
                                className="relative shrink-0 rounded-md outline-none focus-visible:ring-2 focus-visible:ring-accent"
                              >
                                <TrackCover track={track} index={index} />
                                <span
                                  className={cn(
                                    'pointer-events-none absolute inset-0 flex items-center justify-center rounded-md bg-[rgb(20_20_18_/_0.45)] text-white transition-opacity',
                                    playingRow
                                      ? 'opacity-100'
                                      : 'opacity-100 sm:opacity-0 sm:group-hover:opacity-100',
                                  )}
                                >
                                  {playingRow && playerPlaying ? (
                                    <Pause className="h-3.5 w-3.5" />
                                  ) : (
                                    <Play className="h-3.5 w-3.5" />
                                  )}
                                </span>
                              </button>
                              <div className="min-w-0">
                                <div className="flex min-w-0 flex-wrap items-center gap-1.5">
                                  <span className="truncate text-[12.5px] font-medium text-ink">
                                    {track.title}
                                  </span>
                                  {/* 单平台视图也要标明来源：链接解析落到具体平台后同样看得出是哪一家 */}
                                  <span
                                    data-track-platform={asRealId(track.platform || realId)}
                                    className="shrink-0 rounded border border-line bg-app-surface-3 px-1 py-px text-[9.5px] font-medium text-ink-muted"
                                  >
                                    {t(`source.short.${asRealId(track.platform || realId)}`)}
                                  </span>
                                  {track.vip && (
                                    <span className="shrink-0 rounded border border-warn/20 bg-warn-soft px-1 py-px text-[9.5px] font-medium text-warn">
                                      {t('track.vip')}
                                    </span>
                                  )}
                                  {isAll && (
                                    <button
                                      type="button"
                                      onClick={() => void toggleSourcePanel(row)}
                                      aria-expanded={panelOpen}
                                      className={cn(
                                        'shrink-0 rounded border px-1.5 py-px text-[9.5px] transition-colors',
                                        hasSwitched
                                          ? 'border-good/25 bg-good-soft text-good'
                                          : 'border-info/25 bg-info-soft text-info hover:border-info/50',
                                      )}
                                    >
                                      {hasSwitched
                                        ? t('source.switched')
                                        : candidateCount > 0
                                          ? t('source.switchCount', { count: candidateCount })
                                          : t('source.switch')}
                                    </button>
                                  )}
                                  {isAll && hasSwitched && (
                                    <button
                                      type="button"
                                      onClick={() => restoreSource(rowId)}
                                      className="shrink-0 text-[9.5px] text-ink-faint underline underline-offset-2 hover:text-ink"
                                    >
                                      {t('source.restore')}
                                    </button>
                                  )}
                                </div>
                                <p className="truncate text-[11px] text-ink-muted">
                                  {[track.artist, track.album].filter(Boolean).join(' · ')}
                                  {/* 窄面板把时长/音质收进歌曲信息行，避免下载按钮被挤出可视区 */}
                                  <span className="sm:hidden">
                                    {' · '}
                                    {formatDuration(track.duration)}
                                    {sizeMb > 0 && ` · ${sizeMb} MB`}
                                    {' · '}
                                    {shownQuality
                                      ? QUALITY_SHORT[shownQuality]
                                      : t('result.unknownQuality')}
                                  </span>
                                </p>
                              </div>
                            </div>
                            <span className="num hidden text-right text-[11.5px] text-ink-muted sm:block">
                              {formatDuration(track.duration)}
                            </span>
                            <span className="num hidden text-right text-[11px] text-ink-faint sm:block">
                              {sizeMb > 0 ? `${sizeMb} MB` : '--'}
                            </span>
                            <span className="hidden justify-center sm:flex">
                              {choices.length > 1 ? (
                                <Select
                                  value={qualityOption}
                                  onValueChange={(value) =>
                                    setRowQuality(rowId, value as MusicQualityOption)
                                  }
                                >
                                  <SelectTrigger
                                    aria-label={t('result.colQuality')}
                                    title={t(
                                      `quality.${shownQuality === 'aac' ? 'mp3_128' : shownQuality || 'auto'}`,
                                    )}
                                    className={cn(
                                      'h-6 w-[74px] justify-between gap-0.5 rounded px-1.5 py-0 font-mono text-[9.5px] font-medium',
                                      qualityTone(shownQuality),
                                    )}
                                  >
                                    <span className="truncate">
                                      {shownQuality
                                        ? QUALITY_SHORT[shownQuality]
                                        : t('quality.auto')}
                                    </span>
                                  </SelectTrigger>
                                  <SelectContent className="min-w-[136px]">
                                    {choices.map((option) => (
                                      <SelectItem
                                        key={option}
                                        value={option}
                                        className="text-[11.5px]"
                                      >
                                        {t(`quality.${option}`)}
                                      </SelectItem>
                                    ))}
                                  </SelectContent>
                                </Select>
                              ) : shownQuality ? (
                                <span
                                  title={t(`quality.${shownQuality === 'aac' ? 'mp3_128' : shownQuality}`)}
                                  className={cn(
                                    'rounded border px-1.5 py-0.5 font-mono text-[9.5px] font-medium',
                                    qualityTone(shownQuality),
                                  )}
                                >
                                  {QUALITY_SHORT[shownQuality]}
                                </span>
                              ) : (
                                <span className="text-[10.5px] text-ink-faint">
                                  {t('result.unknownQuality')}
                                </span>
                              )}
                            </span>
                            <button
                              type="button"
                              onClick={() => void previewTrack(track, index)}
                              aria-label={playLabel}
                              title={playLabel}
                              className={cn(
                                'hidden h-6 w-6 items-center justify-center rounded-md transition-colors sm:flex',
                                playingRow
                                  ? 'text-accent hover:bg-app-surface-3'
                                  : 'text-ink-faint hover:bg-app-surface-3 hover:text-ink',
                              )}
                            >
                              {previewLoadingId === playRowId ? (
                                <Loader2 className="h-3.5 w-3.5 animate-spin" />
                              ) : playingRow && playerPlaying ? (
                                <Pause className="h-3.5 w-3.5" />
                              ) : (
                                <Play className="h-3.5 w-3.5" />
                              )}
                            </button>
                            <button
                              type="button"
                              onClick={() => void enqueue([track])}
                              aria-label={t('result.download', { title: track.title })}
                              title={t('result.download', { title: track.title })}
                              className="flex h-6 w-6 items-center justify-center rounded-md text-ink-faint transition-colors hover:bg-app-surface-3 hover:text-ink"
                            >
                              <Download className="h-3.5 w-3.5" />
                            </button>
                          </div>
                          {previewErrors[playRowId] && (
                            <div className="border-t border-dashed border-warn/30 bg-warn-soft/40 px-4 py-1.5">
                              <p className="flex items-start gap-1.5 text-[10.5px] text-warn">
                                <Info className="mt-px h-3 w-3 shrink-0" />
                                <span className="min-w-0 flex-1">{previewErrors[playRowId]}</span>
                              </p>
                            </div>
                          )}
                          {isAll && panelOpen && (
                            <div className="border-t border-dashed border-line bg-app-surface-2/60 px-4 py-2.5">
                              <div className="mb-1.5 flex items-center justify-between gap-2">
                                <span className="text-[10.5px] font-medium text-ink-secondary">
                                  {t('source.candidateTitle', { count: candidates.length })}
                                </span>
                                <button
                                  type="button"
                                  onClick={() => void toggleSourcePanel(row)}
                                  className="text-[10.5px] text-ink-faint hover:text-ink"
                                >
                                  {t('source.close')}
                                </button>
                              </div>
                              {switching && (
                                <p className="mb-1.5 flex items-center gap-1.5 text-[10.5px] text-ink-muted">
                                  <Loader2 className="h-3 w-3 animate-spin" />
                                  {t('source.switching')}
                                </p>
                              )}
                              {switchError && !switching && (
                                <p className="mb-1.5 text-[10.5px] text-warn">{switchError}</p>
                              )}
                              {candidates.length === 0 && !switching ? (
                                <p className="text-[10.5px] text-ink-faint">
                                  {switchError || t('source.switchEmpty')}
                                </p>
                              ) : (
                                <div className="flex flex-wrap gap-1.5">
                                  {candidates.map((candidate, cIndex) => (
                                    <div
                                      key={`${candidateKey(candidate)}-${cIndex}`}
                                      className="flex min-w-0 max-w-full items-center gap-2 rounded-md border border-line bg-app-surface px-2 py-1.5"
                                    >
                                      <span className="shrink-0 rounded border border-line bg-app-surface-3 px-1 py-px text-[9.5px] text-ink-muted">
                                        {t(`source.short.${asRealId(candidate.platform || realId)}`)}
                                      </span>
                                      <div className="min-w-0">
                                        <p className="truncate text-[11px] font-medium text-ink">
                                          {candidate.title}
                                          {candidate.vip && (
                                            <span className="ml-1 text-[9.5px] text-warn">
                                              {t('track.vip')}
                                            </span>
                                          )}
                                        </p>
                                        <p className="truncate text-[10px] text-ink-muted">
                                          {[
                                            candidate.artist,
                                            formatDuration(candidate.duration),
                                            qualityLabel(
                                              candidate.max_quality,
                                              undefined,
                                              undefined,
                                              t('result.unknownQuality'),
                                            ),
                                          ]
                                            .filter(Boolean)
                                            .join(' · ')}
                                        </p>
                                      </div>
                                      <button
                                        type="button"
                                        onClick={() => useSource(rowId, candidate)}
                                        className="ml-auto shrink-0 rounded border border-line px-1.5 py-0.5 text-[10px] text-ink-secondary transition-colors hover:border-line-strong hover:text-ink"
                                      >
                                        {t('source.use')}
                                      </button>
                                    </div>
                                  ))}
                                </div>
                              )}
                            </div>
                          )}
                        </div>
                      )
                    })}
                  </div>
                </>
              )}

              <div className="flex shrink-0 flex-wrap items-center gap-1.5 border-t border-line px-4 py-2 text-[10.5px] text-ink-faint">
                <Info className="h-3 w-3" />
                {t('result.savedNote')}
              </div>
            </section>
          </div>

          <aside className="space-y-4 xl:min-h-0 xl:overflow-y-auto xl:pr-0.5">
            <section className="panel">
              <div className="flex items-center justify-between gap-2 border-b border-line px-5 py-3">
                <h2 className="text-[13px] font-semibold tracking-tight text-ink">
                  {t('account.title')}
                </h2>
                <span className="inline-flex items-center gap-1.5 text-[11px] text-ink-muted">
                  <span
                    className={cn(
                      'h-1.5 w-1.5 rounded-full',
                      platformOnline
                        ? 'bg-good'
                        : isAll && signedInCount > 0
                          ? 'bg-warn'
                          : 'bg-ink-faint',
                    )}
                  />
                  {isAll
                    ? t('account.signedInCount', {
                        count: signedInCount,
                        total: MUSIC_PLATFORM_IDS.length,
                      })
                    : platformOnline
                      ? t('account.loggedIn')
                      : t('account.loggedOut')}
                </span>
              </div>
              <div className="flex items-start gap-2.5 px-5 py-3">
                <span
                  className={cn(
                    'flex h-8 w-8 shrink-0 items-center justify-center rounded-lg',
                    PLATFORM_ICON[platform],
                  )}
                >
                  <Music2 className="h-4 w-4" />
                </span>
                <div className="min-w-0 flex-1">
                  <p className="truncate text-[12.5px] font-medium text-ink">
                    {platformLabel(platform)}
                    {platformOnline && account ? (
                      <span className="ml-1 font-normal text-ink-muted">· {account}</span>
                    ) : null}
                  </p>
                  <p className="mt-0.5 text-[11px] leading-[1.5] text-ink-muted">
                    {t(platformOnline ? `account.${platform}InHint` : `account.${platform}OutHint`)}
                  </p>
                </div>
                {platform !== 'all' && (
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    className="h-7 gap-1 px-2 text-[11px] [&_svg]:size-3"
                    onClick={() => void startLogin(realId)}
                  >
                    <LogIn />
                    {platformOnline ? t('account.switch') : t('account.login')}
                  </Button>
                )}
              </div>
              {isAll && (
                <div className="grid gap-1.5 border-t border-line px-5 py-2.5">
                  {MUSIC_PLATFORM_IDS.map((id) => (
                    <div key={id} className="flex items-center gap-2">
                      <span
                        className={cn(
                          'h-1.5 w-1.5 shrink-0 rounded-full',
                          loginState[id]?.logged_in ? 'bg-good' : 'bg-ink-faint',
                        )}
                      />
                      <span className="min-w-0 flex-1 truncate text-[11px] text-ink-secondary">
                        {platformLabel(id)}
                      </span>
                      <button
                        type="button"
                        onClick={() => void startLogin(id)}
                        className="shrink-0 rounded border border-line px-1.5 py-0.5 text-[10px] text-ink-muted transition-colors hover:bg-app-surface-3 hover:text-ink"
                      >
                        {loginState[id]?.logged_in ? t('account.switch') : t('account.login')}
                      </button>
                    </div>
                  ))}
                </div>
              )}
              <div className="flex items-center gap-1.5 border-t border-line px-5 py-2 text-[10.5px] text-ink-faint">
                <Sparkles className="h-3 w-3" />
                {t('account.tip')}
              </div>
            </section>

            <section className="panel">
              <div className="panel-header py-3">
                <div className="flex items-baseline gap-2">
                  <h2 className="text-[13px] font-semibold tracking-tight text-ink">
                    {t('queue.title')}
                  </h2>
                  {activeJobs.length + failedJobs.length > 0 && (
                    <span className="num text-[11px] text-ink-faint">
                      {t('queue.count', { count: activeJobs.length + failedJobs.length })}
                    </span>
                  )}
                </div>
                <div className="flex items-center gap-1.5">
                  {failedJobs.length > 0 && (
                    <button
                      type="button"
                      onClick={() => void retryAllFailed()}
                      className="rounded px-1.5 py-0.5 text-[10.5px] text-ink-muted transition-colors hover:bg-app-surface-3 hover:text-ink"
                    >
                      重试全部
                    </button>
                  )}
                  <ListMusic className="h-3.5 w-3.5 text-ink-faint" />
                </div>
              </div>
              {activeJobs.length + failedJobs.length === 0 ? (
                <div className="flex flex-col items-center gap-1 px-5 py-6 text-center">
                  <ListMusic className="h-4 w-4 text-ink-faint" />
                  <p className="mt-1 text-[12px] text-ink-secondary">
                    {jobsError ? t('queue.syncError') : t('queue.empty')}
                  </p>
                  <p className="text-[10.5px] leading-[1.5] text-ink-faint">
                    {jobsError ? t('queue.syncErrorHint') : t('queue.emptyHint')}
                  </p>
                  {jobsError && (
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      className="mt-2 h-6 gap-1 px-2 text-[10.5px] [&_svg]:size-3"
                      onClick={() => void refreshJobs()}
                    >
                      <RefreshCw />
                      {t('queue.retry')}
                    </Button>
                  )}
                </div>
              ) : (
                <div className="divide-y divide-line">
                  {[...activeJobs, ...failedJobs].map((job) => {
                    const failed = job.status === 'failed'
                    const speed = formatSpeed(job.speed)
                    return (
                      <div key={job.id} className="px-5 py-2.5">
                        <div className="flex items-start gap-2">
                          <div className="min-w-0 flex-1">
                            <div className="flex items-center gap-1.5">
                              <p className="truncate text-[12px] font-medium text-ink">
                                {job.title}
                              </p>
                              <span
                                className={cn(
                                  'shrink-0 rounded border px-1 py-px font-mono text-[9px]',
                                  qualityTone(job.quality),
                                )}
                              >
                                {qualityLabel(
                                  job.quality,
                                  job.ext,
                                  job.bitrate,
                                  t(job.quality ? 'queue.unknownQuality' : 'queue.auto'),
                                )}
                              </span>
                            </div>
                            <p
                              className={cn(
                                'mt-0.5 truncate text-[10.5px]',
                                failed ? 'text-warn' : 'text-ink-muted',
                              )}
                              title={failed ? job.error : undefined}
                            >
                              {failed
                                ? job.error || t('queue.failed')
                                : job.status === 'waiting'
                                  ? t('queue.waiting')
                                  : `${t('queue.downloading')} ${Math.round(job.progress)}%${
                                      speed ? ` · ${speed}` : ''
                                    }`}
                            </p>
                          </div>
                          <span className="num shrink-0 text-[10px] text-ink-faint">
                            {formatSize(job.size)}
                          </span>
                          {failed && (
                            <button
                              type="button"
                              onClick={() => void retryItem(job)}
                              aria-label={t('queue.retry')}
                              title={t('queue.retry')}
                              className="rounded p-0.5 text-ink-muted transition-colors hover:bg-app-surface-3 hover:text-ink"
                            >
                              <RefreshCw className="h-3 w-3" />
                            </button>
                          )}
                          <button
                            type="button"
                            onClick={() => void (failed ? removeItem(job) : cancelItem(job))}
                            aria-label={failed ? t('queue.remove') : t('queue.cancel')}
                            title={failed ? t('queue.remove') : t('queue.cancel')}
                            className="rounded p-0.5 text-ink-faint transition-colors hover:bg-app-surface-3 hover:text-ink"
                          >
                            <X className="h-3 w-3" />
                          </button>
                        </div>
                        {!failed && (
                          <div className="mt-1.5 h-[3px] overflow-hidden rounded-full bg-app-surface-3">
                            <div
                              className="h-full rounded-full bg-ink transition-[width] duration-500"
                              style={{
                                width:
                                  job.progress > 0 ? `${Math.max(2, job.progress)}%` : '0%',
                              }}
                            />
                          </div>
                        )}
                      </div>
                    )
                  })}
                </div>
              )}
            </section>

            <section className="panel overflow-hidden">
              <div className="panel-header py-3">
                <div className="flex items-baseline gap-2">
                  <h2 className="text-[13px] font-semibold tracking-tight text-ink">
                    {t('recent.title')}
                  </h2>
                  {recentJobs.length > 0 && (
                    <span className="num text-[11px] text-ink-faint">{recentJobs.length}</span>
                  )}
                </div>
                <div className="flex items-center gap-1">
                  {jobs.some((job) => job.status !== 'waiting' && job.status !== 'downloading') && (
                    <button
                      type="button"
                      onClick={() => void clearFinished()}
                      title={t('recent.clear')}
                      className="rounded px-1 py-0.5 text-[10.5px] text-ink-faint transition-colors hover:bg-app-surface-3 hover:text-ink"
                    >
                      {t('recent.clear')}
                    </button>
                  )}
                  <button
                    type="button"
                    onClick={openMusicRoot}
                    aria-label={t('recent.openRoot')}
                    title={t('recent.openRoot')}
                    className="rounded p-1 text-ink-faint transition-colors hover:bg-app-surface-3 hover:text-ink"
                  >
                    <FolderOpen className="h-3.5 w-3.5" />
                  </button>
                </div>
              </div>
              {recentJobs.length === 0 ? (
                <p className="px-5 py-6 text-center text-[11.5px] text-ink-muted">
                  {t('recent.empty')}
                </p>
              ) : (
                <div className="divide-y divide-line">
                  {recentJobs.map((job) => (
                    <div key={job.id} className="flex items-center gap-2.5 px-5 py-2.5">
                      <span className="flex h-7 w-7 shrink-0 items-center justify-center rounded-md bg-good-soft text-good">
                        <Check className="h-3.5 w-3.5" />
                      </span>
                      <div className="min-w-0 flex-1">
                        <p className="truncate text-[12px] font-medium text-ink">{job.title}</p>
                        <p className="truncate text-[10.5px] text-ink-muted">
                          {job.artist} · {platformLabel(job.platform)} ·{' '}
                          {formatRecentTime(job.finished_at)} ·{' '}
                          {qualityLabel(
                            job.quality,
                            job.ext,
                            job.bitrate,
                            t('queue.unknownQuality'),
                          )}
                          {job.has_lyrics ? ' + LRC' : ''}
                        </p>
                      </div>
                      <button
                        type="button"
                        onClick={() => void openPath(job.path)}
                        aria-label={t('recent.open')}
                        title={t('recent.open')}
                        className="rounded p-1 text-ink-faint transition-colors hover:bg-app-surface-3 hover:text-ink"
                      >
                        <FolderOpen className="h-3.5 w-3.5" />
                      </button>
                    </div>
                  ))}
                </div>
              )}
            </section>
          </aside>
        </div>
      </div>

      <Dialog
        open={loginTarget !== null}
        onOpenChange={(open) => {
          if (!open) setLoginTarget(null)
        }}
      >
        <DialogContent className="sm:max-w-[420px]">
          <DialogHeader>
            <DialogTitle>
              {t('login.title', {
                platform: loginTarget ? platformLabel(loginTarget) : '',
              })}
            </DialogTitle>
            <DialogDescription>{t('login.desc')}</DialogDescription>
          </DialogHeader>
          <div className="flex flex-col items-center gap-3 rounded-lg border border-dashed border-line-strong bg-app-surface-2 px-5 py-6">
            <div className="flex h-24 w-24 items-center justify-center rounded-lg border border-line bg-app-surface text-ink-faint">
              <QrCode className="h-12 w-12" strokeWidth={1.3} />
            </div>
            <div className="text-center">
              <p className="text-[12px] font-medium text-ink">{t('login.qr')}</p>
              <p className="mt-0.5 text-[11px] text-ink-muted">{t('login.qrHint')}</p>
            </div>
          </div>
          <ol className="grid gap-1.5 text-[11.5px] text-ink-muted">
            {['step1', 'step2', 'step3'].map((key, index) => (
              <li key={key} className="flex items-center gap-2">
                <span className="flex h-4 w-4 shrink-0 items-center justify-center rounded-full bg-app-surface-3 font-mono text-[9.5px] text-ink-secondary">
                  {index + 1}
                </span>
                {t(`login.${key}`)}
              </li>
            ))}
          </ol>
          <DialogFooter className="gap-2 sm:justify-between">
            <Button
              type="button"
              variant="ghost"
              size="sm"
              className="h-8 text-[11.5px]"
              disabled={loginBusy}
              onClick={() => {
                if (loginTarget) void startLogin(loginTarget)
              }}
            >
              {loginBusy ? <Loader2 className="animate-spin" /> : <RefreshCw />}
              {t('login.reopen')}
            </Button>
            <div className="flex items-center gap-2">
              <Button
                type="button"
                variant="outline"
                size="sm"
                className="h-8 text-[11.5px]"
                onClick={() => setLoginTarget(null)}
              >
                {t('login.cancel')}
              </Button>
              <Button
                type="button"
                size="sm"
                className="h-8 text-[11.5px]"
                disabled={loginChecking || loginBusy}
                onClick={() => void checkLogin()}
              >
                {loginChecking ? <Loader2 className="animate-spin" /> : <CheckCircle2 />}
                {t('login.confirm')}
              </Button>
            </div>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  )
}
