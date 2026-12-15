import { useEffect, useMemo, useRef, useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import {
  Flame,
  LayoutGrid,
  Loader2,
  Maximize,
  Maximize2,
  Minimize2,
  Plus,
  RefreshCw,
  Scissors,
  Search,
  Square,
  Subtitles,
  Trash2,
  Tv,
  Volume2,
  VolumeX,
  Wand2,
} from 'lucide-react'
import {
  LIVE_QUERY_KEYS,
  useAddLiveRoom,
  useBurnDanmaku,
  useClipLiveSession,
  useDeleteLiveRoom,
  useLivePlatforms,
  useLivePatrol,
  useLiveRooms,
  useLiveRoomQualities,
  useRunLivePatrol,
  useSearchLiveRooms,
  useLiveSessions,
  useLiveSettings,
  useSetRoomAutoRecord,
  useSetRoomQuality,
  useSetRoomRules,
  useSetRoomWatch,
  useStartLiveSession,
  useStopLiveSession,
  useRefreshLiveRoomQualities,
  useSwitchSessionQuality,
  useUpgradeSessionRecord,
} from '@/hooks/useLive'
import { liveApi } from '@/lib/api'
import { getApiErrorMessage } from '@/lib/apiError'
import { formatBytes } from '@/lib/format'
import { PlatformStatusPanel } from './PlatformStatusPanel'
import { LivePlayer } from './LivePlayer'
import { activeQualityId, shouldSwitchQuality } from './qualitySelection'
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
import { useLiveStream } from '@/hooks/useLiveStream'
import { useHighlightsHandoffStore } from '@/store/highlightsHandoffStore'
import { isLiveSessionOpen } from '@/types/live'
import type {
  LiveDanmakuDensity,
  LiveM3uChannel,
  LiveRecommendItem,
  LiveRoom,
  LiveRoomSearchCandidate,
  LiveSession,
} from '@/types/live'

interface LivePageProps {
  onGoLiveSettings?: () => void
  onGoHighlights?: () => void
}

type ViewKey = 'workbench' | 'platforms'

// 能按昵称搜直播间的平台。**后端按能力探测**决定支不支持，
// 这里只决定「要不要显示搜索框」——两边任一不认，就是不显示搜索框。
const SEARCHABLE_PLATFORMS = new Set(['douyin', 'huya', 'bilibili', 'douyu'])

// 有实时弹幕的平台。同样以后端适配器实现了 DanmakuProvider 为准，
// 这里只决定面板里显示「弹幕列」还是「暂未接入」。
const DANMAKU_PLATFORMS = new Set([
  'douyin',
  'huya',
  'bilibili',
  'douyu',
  'twitch',
  'kick',
  'youtube',
])

function formatClock(seconds: number): string {
  const total = Math.max(0, Math.floor(seconds || 0))
  const hours = Math.floor(total / 3600)
  const minutes = Math.floor((total % 3600) / 60)
  const rest = total % 60
  const pad = (value: number) => String(value).padStart(2, '0')
  return hours > 0 ? `${hours}:${pad(minutes)}:${pad(rest)}` : `${pad(minutes)}:${pad(rest)}`
}

function formatWallClock(seconds: number): string {
  return new Date(seconds * 1000).toLocaleTimeString(undefined, {
    hour: '2-digit',
    minute: '2-digit',
  })
}

export function LivePage({ onGoLiveSettings, onGoHighlights }: LivePageProps) {
  const { t } = useTranslation('live')
  const queryClient = useQueryClient()
  const requestHighlightsOpen = useHighlightsHandoffStore((s) => s.requestOpen)
  const [view, setView] = useState<ViewKey>('workbench')
  const [stageMode, setStageMode] = useState<'single' | 'multi'>('single')
  const [multiFullscreen, setMultiFullscreen] = useState(false)
  const [soloSid, setSoloSid] = useState('')
  const [densityMap, setDensityMap] = useState<Record<string, LiveDanmakuDensity>>({})
  const [discoverOpen, setDiscoverOpen] = useState(false)
  const [discoverPlatform, setDiscoverPlatform] = useState('bilibili')
  const [discoverItems, setDiscoverItems] = useState<LiveRecommendItem[]>([])
  const [discoverLoading, setDiscoverLoading] = useState(false)
  const [discoverError, setDiscoverError] = useState('')
  const [iptvOpen, setIptvOpen] = useState(false)
  const [m3uUrl, setM3uUrl] = useState('')
  const [m3uText, setM3uText] = useState('')
  const [m3uChannels, setM3uChannels] = useState<LiveM3uChannel[]>([])
  const [m3uLoading, setM3uLoading] = useState(false)
  const [m3uError, setM3uError] = useState('')
  const multiGridRef = useRef<HTMLDivElement | null>(null)
  const [selectedRoomId, setSelectedRoomId] = useState<string | null>(null)
  const [roomSearch, setRoomSearch] = useState('')
  const [roomFilter, setRoomFilter] = useState<'all' | 'pending' | 'watch'>('all')
  const [note, setNote] = useState('')
  // 本次起播是否录制：默认关（只看不录）。只管「这一次」，
  // 与房间级 auto_record（开播自动录，由巡检调度消费）互不影响。
  const [recordNext, setRecordNext] = useState(false)
  // 起播档位：'' = 平台默认（不传 quality_id）。会话进行中也能换档——
  // 后端会重开一路拉流（平台不给轨道级切换），但会话、分片目录、录像都不换。
  const [qualityId, setQualityId] = useState('')
  // 换档世代号：同一会话里每换一次流 +1，用来让播放器重挂 hls
  const [streamEpoch, setStreamEpoch] = useState(0)
  const [addOpen, setAddOpen] = useState(false)
  const [addPlatform, setAddPlatform] = useState('bilibili')
  const [addRoomId, setAddRoomId] = useState('')
  const [addUrl, setAddUrl] = useState('')
  const [addError, setAddError] = useState('')
  const [searchNickname, setSearchNickname] = useState('')
  const [searchResults, setSearchResults] = useState<LiveRoomSearchCandidate[]>([])
  const [searchDone, setSearchDone] = useState(false)
  const [searchError, setSearchError] = useState('')
  const [lastStartedSid, setLastStartedSid] = useState('')

  const settings = useLiveSettings()
  const platformsQuery = useLivePlatforms()
  const roomsQuery = useLiveRooms()
  // 会话快照优先走推送；连不上时 useLiveSessions 自动回落到轮询
  const stream = useLiveStream()
  const sessionsQuery = useLiveSessions(stream.connected)
  const setWatch = useSetRoomWatch()
  const setAutoRecord = useSetRoomAutoRecord()
  const patrolQuery = useLivePatrol()
  const runPatrol = useRunLivePatrol()
  const addRoom = useAddLiveRoom()
  const deleteRoom = useDeleteLiveRoom()
  const searchRooms = useSearchLiveRooms()
  const startSession = useStartLiveSession()
  const stopSession = useStopLiveSession()
  const upgradeRecord = useUpgradeSessionRecord()
  const clipSession = useClipLiveSession()
  const setRoomQuality = useSetRoomQuality()
  const setRoomRules = useSetRoomRules()
  const burnDanmaku = useBurnDanmaku()
  const [ruleKeywords, setRuleKeywords] = useState('')
  const [ruleSchedule, setRuleSchedule] = useState('')
  const [liveSubtitleOn, setLiveSubtitleOn] = useState(false)
  const [liveSubtitle, setLiveSubtitle] = useState<{ text?: string; translated?: string } | null>(null)
  const [lastClip, setLastClip] = useState<{
    materialId: string
    filename: string
    seconds: number
    size: number
  } | null>(null)
  const switchQuality = useSwitchSessionQuality()
  const refreshQualities = useRefreshLiveRoomQualities()

  const rooms = roomsQuery.data?.items ?? []
  const sessions = sessionsQuery.data?.items ?? []
  const effectiveLimit = settings.data?.effective_limit ?? 4
  const running = settings.data?.running ?? 0
  // running 把「只看不录」也算进去了（同样占槽），统计卡分开显示才不会
  // 让人以为在看直播就等于在录制。
  const recording = settings.data?.recording ?? 0
  // 已接入平台集合来自 /live/platforms，前端不硬编码平台 id（docs/10 §5.3）
  const implementedPlatforms = useMemo(
    () =>
      new Set(
        (platformsQuery.data?.items ?? []).filter((item) => item.implemented).map((item) => item.id),
      ),
    [platformsQuery.data],
  )
  const addPlatformOptions = useMemo(() => {
    const items = (platformsQuery.data?.items ?? []).filter(
      (item) => item.implemented || item.id === 'iptv',
    )
    if (items.length > 0) {
      return items.map((item) => ({ id: item.id, name: item.name }))
    }
    return [
      { id: 'bilibili', name: '哔哩哔哩' },
      { id: 'douyu', name: '斗鱼' },
      { id: 'huya', name: '虎牙' },
      { id: 'douyin', name: '抖音' },
      { id: 'kuaishou', name: '快手' },
      { id: 'iptv', name: 'IPTV' },
    ]
  }, [platformsQuery.data])
  const p0Pending = platformsQuery.data?.p0_pending ?? true
  const visibleRooms = useMemo(() => {
    const needle = roomSearch.trim().toLowerCase()
    return rooms.filter((room) => {
      if (needle && !`${room.name} ${room.room_id} ${room.platform}`.toLowerCase().includes(needle)) {
        return false
      }
      // 关注筛选：开了自动录的房间即使取消关注也照样露出来。
      // 否则会出现「列表里看不到、后台却在录」的鬼状态，用户没法关掉它。
      if (roomFilter === 'watch') return room.watch || room.auto_record
      return true
    })
  }, [rooms, roomSearch, roomFilter])
  const selectedRoom: LiveRoom | undefined =
    rooms.find((room) => room.id === selectedRoomId) ?? visibleRooms[0]

  // 一个房间最多一条打开的会话：起录按钮据它切换成「停止录制」，不重复起会话
  const sessionsByRoom = useMemo(() => {
    const map = new Map<string, LiveSession>()
    for (const session of sessions) {
      if (!isLiveSessionOpen(session)) continue
      if (!map.has(session.room_key)) map.set(session.room_key, session)
    }
    return map
  }, [sessions])
  const selectedSession = selectedRoom ? sessionsByRoom.get(selectedRoom.id) : undefined
  // 档位表在会话中也要留着：会话里同样能换档（后端会重开一路拉流，会话不变）。
  // 15 秒缓存 + 只在页面打开时取，不会因为切档把平台接口打烂。
  const qualitiesQuery = useLiveRoomQualities(
    selectedRoom?.id,
    Boolean(selectedRoom && implementedPlatforms.has(selectedRoom.platform)),
  )
  const qualityOptions = qualitiesQuery.data?.items ?? []
  useEffect(() => {
    // 换房间读取该房间记忆的画质偏好与录制规则
    setQualityId(selectedRoom?.preferred_quality ?? '')
    setRuleKeywords(selectedRoom?.record_keywords ?? '')
    setRuleSchedule(selectedRoom?.record_schedule ?? '')
    setLiveSubtitle(null)
    switchQuality.reset()
    refreshQualities.reset()
  }, [selectedRoom?.id, switchQuality.reset, refreshQualities.reset])
  // 只有进入 live / reconnecting 阶段，后端中继才已登记 lease 并开始切分片；
  // resolving / starting / queued 阶段提前拉 index.m3u8 会直接命中 404。
  const playableSession =
    selectedSession &&
    (selectedSession.status === 'live' || selectedSession.status === 'reconnecting')
      ? selectedSession
      : undefined
  const selectedDanmaku = selectedSession
    ? sessionsQuery.data?.danmaku?.[selectedSession.sid] ?? []
    : []

  useEffect(() => {
    if (!liveSubtitleOn || !playableSession?.sid) {
      setLiveSubtitle(null)
      return
    }
    let stopped = false
    const poll = async () => {
      try {
        const { data } = await liveApi.getSessionSubtitles(playableSession.sid, 'zh')
        if (!stopped && (data.text || data.translated)) {
          setLiveSubtitle({ text: data.text, translated: data.translated })
        }
      } catch {
        // 识别偶发超时或模型未就绪时不打断观看
      }
    }
    void poll()
    const timer = setInterval(() => void poll(), 4000)
    return () => {
      stopped = true
      clearInterval(timer)
    }
  }, [liveSubtitleOn, playableSession?.sid])
  const openSessions = useMemo(
    () => sessions.filter((s) => isLiveSessionOpen(s)),
    [sessions],
  )

  // 弹幕自动跟随：新消息到达就贴底。用户手动上滑翻历史时暂停跟随，
  // 自己回到底部附近再恢复——否则每次推送都把滚动条抢回去，历史根本翻不动。
  const danmakuListRef = useRef<HTMLDivElement | null>(null)
  const danmakuPinnedRef = useRef(true)
  const danmakuTailSeq = selectedDanmaku.length
    ? selectedDanmaku[selectedDanmaku.length - 1].seq
    : 0

  useEffect(() => {
    // 换会话：重置为跟随并直接贴底
    danmakuPinnedRef.current = true
    const el = danmakuListRef.current
    if (el) el.scrollTop = el.scrollHeight
  }, [selectedSession?.sid])

  useEffect(() => {
    const el = danmakuListRef.current
    if (!el || !danmakuPinnedRef.current) return
    el.scrollTop = el.scrollHeight
  }, [danmakuTailSeq])

  // 失败原因码 → 文案。**必须把码登记完**：漏一个就会把 `process_restart`
  // 这种内部码原样甩到播放器上（用户看到的是一句英文标识符，什么也没说明）。
  // 只有真的不认识的码才带码显示，留个给排查用的抓手。
  function formatFailure(session: LiveSession): string {
    const keyMap: Record<string, string> = {
      stream_unavailable: 'workbench.failureStreamUnavailable',
      network: 'workbench.failureNetwork',
      auth_required: 'workbench.failureAuthRequired',
      api_changed: 'workbench.failureApiChanged',
      ffmpeg_missing: 'workbench.failureFfmpegMissing',
      disk_full: 'workbench.failureDiskFull',
      process_restart: 'workbench.failureProcessRestart',
      no_playable_line: 'workbench.failureNoPlayableLine',
      stalled_no_data: 'workbench.failureStalled',
      upstream_closed: 'workbench.failureUpstreamClosed',
      queue_full: 'workbench.failureQueueFull',
      already_running: 'workbench.failureAlreadyRunning',
      platform_not_implemented: 'workbench.failurePlatformNotImplemented',
      disk_limit_reached: 'workbench.failureDiskLimit',
      stopped_by_user: 'workbench.failureStopped',
    }
    const reasonKey = keyMap[session.error_code] || keyMap[session.reason]
    if (reasonKey) return t(reasonKey)
    const code = session.reason || session.error_code
    return code ? t('workbench.failureUnknownWithCode', { code }) : t('workbench.failureUnknown')
  }

  const recentFailedSession = useMemo(() => {
    if (!selectedRoom || selectedSession) return undefined
    if (lastStartedSid) {
      const target = sessions.find(
        (s) => s.sid === lastStartedSid && s.room_key === selectedRoom.id,
      )
      if (target && target.status === 'failed') return target
    }
    let latest: LiveSession | undefined
    for (const s of sessions) {
      if (s.room_key !== selectedRoom.id) continue
      if (!latest || (s.created_at || 0) > (latest.created_at || 0)) {
        latest = s
      }
    }
    if (
      latest &&
      latest.status === 'failed' &&
      Date.now() / 1000 - (latest.ended_at || latest.created_at || 0) < 120
    ) {
      return latest
    }
    return undefined
  }, [lastStartedSid, selectedRoom, selectedSession, sessions])

  const failedReasonText = recentFailedSession ? formatFailure(recentFailedSession) : ''

  useEffect(() => {
    const onFsChange = () => {
      setMultiFullscreen(
        Boolean(multiGridRef.current && document.fullscreenElement === multiGridRef.current),
      )
    }
    document.addEventListener('fullscreenchange', onFsChange)
    return () => document.removeEventListener('fullscreenchange', onFsChange)
  }, [])

  function toggleMultiFullscreen() {
    const el = multiGridRef.current
    if (!el) return
    if (document.fullscreenElement === el) {
      void document.exitFullscreen().catch(() => undefined)
    } else {
      void el.requestFullscreen().catch(() => undefined)
    }
  }

  useEffect(() => {
    if (!lastStartedSid || !selectedRoom) return
    const target = sessions.find(
      (s) => s.sid === lastStartedSid && s.room_key === selectedRoom.id,
    )
    if (target && target.status === 'failed') {
      // 失败原因已在播放器内直接展示，清空底部提示避免重复
      setNote('')
      setLastStartedSid('')
    }
  }, [lastStartedSid, selectedRoom, sessions])
  const selectedImplemented = selectedRoom
    ? implementedPlatforms.has(selectedRoom.platform)
    : false

  // 会话一旦打开，录不录就只能升级不能反悔：开关分别对应「起播前」和「会话中补录」
  const sessionRecording = Boolean(selectedSession?.record)
  const recordSwitchOn = selectedSession ? sessionRecording : recordNext
  const recordSwitchDisabled =
    startSession.isPending || upgradeRecord.isPending || sessionRecording
  const qualityDisabled =
    !selectedRoom ||
    !selectedImplemented ||
    startSession.isPending ||
    switchQuality.isPending ||
    qualityOptions.length === 0
  // 会话中高亮的是「服务端实给」的档位，不是用户点过的档位：点了没给（如抖音
  // 只下发原画）时按钮必须落回实际那一档，不能把点过的值当成结果。
  const sessionAppliedQuality = selectedSession
    ? selectedSession.applied_quality_id || ''
    : null
  const activeQuality = activeQualityId(qualityId, sessionAppliedQuality)
  // 正在切的档位文案：优先用按钮上的中文名，找不到就退回档位码
  const switchingLabel = (() => {
    const pendingId = switchQuality.variables?.qualityId
    if (pendingId === undefined) return ''
    if (!pendingId) return t('workbench.qualityAuto')
    return qualityOptions.find((option) => option.id === pendingId)?.label || pendingId
  })()
  let qualityHint = ''
  if (selectedRoom && selectedImplemented) {
    if (switchQuality.isPending) {
      qualityHint = t('workbench.qualitySwitching', { label: switchingLabel })
    } else if (switchQuality.isError) {
      // 失败原因就地写在档位这一行，不弹条：切档失败时用户正盯着这里
      qualityHint = t('workbench.qualitySwitchFailed', {
        message: getApiErrorMessage(switchQuality.error),
      })
    } else if (refreshQualities.isPending) {
      qualityHint = t('workbench.qualityRefreshing')
    } else if (refreshQualities.isError) {
      qualityHint = t('workbench.qualityFailed', {
        message: getApiErrorMessage(refreshQualities.error),
      })
    } else if (selectedSession) {
      qualityHint = t('workbench.qualitySwitchHint')
    } else if (qualitiesQuery.isLoading) {
      qualityHint = t('workbench.qualityLoading')
    } else if (qualitiesQuery.isError) {
      qualityHint = t('workbench.qualityFailed', {
        message: getApiErrorMessage(qualitiesQuery.error),
      })
    } else if (qualityOptions.length === 0) {
      // 平台这次没给档位码：如实说没有可选项，不摆四个点不动的假按钮。
      // 后端 reason 说明「为什么没给」（未开播 / 风控 / 接口改版），照它说，
      // 不要一律说成「平台没有可切换档位」——未开播和接口改版是两件事。
      const reason = qualitiesQuery.data?.reason
      qualityHint = reason
        ? t('workbench.qualityUnavailableWithReason', { message: reason })
        : t('workbench.qualityUnavailable')
    }
  }

  function pickQuality(optionId: string) {
    if (selectedRoom) {
      setRoomQuality.mutate({ roomId: selectedRoom.id, qualityId: optionId })
    }
    if (!selectedSession) {
      setQualityId(optionId)
      return
    }
    // 点当前实给的档位不重开流：每重开一次都是一次断流风险
    if (!shouldSwitchQuality(optionId, sessionAppliedQuality)) return
    switchQuality.mutate(
      { sid: selectedSession.sid, qualityId: optionId },
      {
        // 换档 = 换了一路流：让播放器重新挂 hls，直接贴新的 live edge，
        // 不然它会拿着旧时间轴去追一段重新起算的流，画面会卡住
        onSuccess: () => setStreamEpoch((value) => value + 1),
      },
    )
  }

  const completedToday = useMemo(() => {
    const midnight = new Date()
    midnight.setHours(0, 0, 0, 0)
    const since = midnight.getTime() / 1000
    return sessions.filter(
      (session) =>
        session.status === 'completed' && (session.ended_at || session.created_at) >= since,
    ).length
  }, [sessions])

  const stats = [
    {
      label: t('workbench.statPlatforms'),
      value: String(platformsQuery.data?.implemented_total ?? 0),
      hint: t('workbench.statPlatformsHint', { count: platformsQuery.data?.total ?? 0 }),
    },
    {
      label: t('workbench.statRooms'),
      value: String(rooms.length),
      hint: t('workbench.roomsCount', { count: rooms.length }),
    },
    {
      label: t('workbench.statRecording'),
      value: String(recording),
      hint: t('workbench.statRecordingHint', { running, limit: effectiveLimit }),
    },
    {
      label: t('workbench.statWaiting'),
      value: String(sessionsQuery.data?.queued ?? 0),
      hint: t('workbench.statQueuedHint'),
    },
    {
      label: t('workbench.statToday'),
      value: String(completedToday),
      hint: t('workbench.statTodayHint'),
    },
  ]

  const apiError = settings.isError || roomsQuery.isError || sessionsQuery.isError

  // 录制会话显示「段 · 体积」；只看不录显示环形缓冲，不把缓冲说成录像
  function sessionMeter(session: LiveSession): string {
    if (session.record) {
      return t('workbench.sessionSegments', {
        segments: session.segments,
        size: formatBytes(session.bytes),
      })
    }
    if (session.protocol === 'flv' && session.segments === 0) {
      return t('workbench.sessionWatchFlvDirect')
    }
    return t('workbench.sessionWatchOnly', { segments: session.segments })
  }

  function patrolText(): { text: string; tone: string } {
    const patrol = patrolQuery.data
    if (!patrol) return { text: t('workbench.patrolUnknown'), tone: 'text-ink-faint' }
    if (patrol.last_error) {
      return { text: t('workbench.patrolFailed'), tone: 'text-bad' }
    }
    if (!patrol.enabled) {
      return { text: t('workbench.patrolGlobalOff'), tone: 'text-ink-faint' }
    }
    if (!patrol.last_run_at) {
      return { text: t('workbench.patrolIdle'), tone: 'text-ink-faint' }
    }
    const clock = new Date(patrol.last_run_at * 1000).toLocaleTimeString(undefined, {
      hour: '2-digit',
      minute: '2-digit',
    })
    const platforms = Object.values(patrol.platforms ?? {})
    const live = platforms.reduce((sum, item) => sum + (item.live || 0), 0)
    // 巡检走没走批量必须在页面上看得出来：逐个查询慢且容易触发风控，
    // 静默退化成逐个时用户应当能发现，而不是等到漏录才知道。
    const modes = platforms
      .map((item) => item.refresh_mode)
      .filter((value): value is string => Boolean(value))
    const modeSuffix =
      patrol.rooms_checked <= 0 || modes.length === 0
        ? ''
        : modes.every((value) => value === 'batch')
          ? t('workbench.patrolModeBatch')
          : t('workbench.patrolModeSingle')
    return {
      text:
        t('workbench.patrolLine', {
          clock,
          rooms: patrol.rooms_checked,
          live,
        }) + modeSuffix,
      tone: 'text-ink-muted',
    }
  }

  function roomBadge(room: LiveRoom): string {
    const open = sessionsByRoom.get(room.id)
    if (open) return open.record ? t('workbench.statRecording') : t('workbench.statWatching')
    if (!implementedPlatforms.has(room.platform)) return t('workbench.roomStatusPending')
    // 巡检看到过就优先用真实开播态：比落盘的 status 新，也比「unknown」有用
    const live = room.live_status
    if (live === 'live') return t('workbench.roomLive')
    if (live === 'offline') return t('workbench.roomOffline')
    return room.status === 'unknown' ? t('workbench.roomStatusUnknown') : room.status
  }

  function handleAddRoom() {
    setAddError('')
    const payload = addUrl.trim()
      ? { url: addUrl.trim() }
      : { platform: addPlatform, room_id: addRoomId.trim() }
    addRoom.mutate(payload, {
      onSuccess: () => {
        setAddOpen(false)
        setAddRoomId('')
        setAddUrl('')
        setNote(t('workbench.noteRooms', { count: rooms.length + 1 }))
      },
      onError: (error) => setAddError(getApiErrorMessage(error)),
    })
  }

  function handleDeleteRoom(room: LiveRoom) {
    deleteRoom.mutate(room.id, {
      onSuccess: () => {
        if (selectedRoomId === room.id) {
          setSelectedRoomId(null)
        }
        setNote(t('workbench.noteRoomDeleted', { name: room.name }))
      },
      onError: (error) =>
        setNote(t('workbench.roomsDeleteFailed', { message: getApiErrorMessage(error) })),
    })
  }

  function handleSearchStreamers() {
    const q = searchNickname.trim()
    if (!q) return
    setSearchError('')
    setSearchDone(false)
    searchRooms.mutate(
      { platform: addPlatform, q },
      {
        onSuccess: (data) => {
          setSearchResults(data.items ?? [])
          setSearchDone(true)
        },
        onError: (error) => {
          setSearchResults([])
          setSearchDone(false)
          setSearchError(getApiErrorMessage(error))
        },
      },
    )
  }

  function handlePickSearchCandidate(candidate: LiveRoomSearchCandidate) {
    const targetRoomId = (candidate.web_rid || candidate.live_room_id || '').trim()
    if (!targetRoomId) return
    setAddError('')
    addRoom.mutate(
      {
        platform: addPlatform,
        room_id: targetRoomId,
        name: candidate.nickname || '',
      },
      {
        onSuccess: () => {
          setAddOpen(false)
          setAddRoomId('')
          setAddUrl('')
          setSearchNickname('')
          setSearchResults([])
          setSearchDone(false)
          setSearchError('')
          setNote(t('workbench.noteRooms', { count: rooms.length + 1 }))
        },
        onError: (error) => setAddError(getApiErrorMessage(error)),
      },
    )
  }

  function handleWatch(room: LiveRoom) {
    // 目标状态必须在 mutate 之前算好：onSuccess 执行时缓存可能已被刷新，
    // 那时再读 room.watch 会把「刚加入关注」说成「已移出关注」。
    const next = !room.watch
    setWatch.mutate(
      { roomId: room.id, enabled: next },
      {
        onSuccess: () =>
          setNote(
            t('workbench.notePage') +
              '：' +
              room.name +
              (next ? t('workbench.noteWatchOn') : t('workbench.noteWatchOff')),
          ),
      },
    )
  }

  function handleAutoRecord(room: LiveRoom) {
    const next = !room.auto_record
    setAutoRecord.mutate(
      { roomId: room.id, enabled: next },
      {
        onSuccess: () =>
          setNote(
            room.name +
              (next
                ? t('workbench.noteAutoRecordOn')
                : t('workbench.noteAutoRecordOff')),
          ),
        onError: (error) =>
          setNote(t('workbench.autoRecordFailed', { message: getApiErrorMessage(error) })),
      },
    )
  }

  function handleToggleRecord(room: LiveRoom) {
    const open = sessionsByRoom.get(room.id)
    if (open) {
      stopSession.mutate(open.sid, {
        onSuccess: () =>
          setNote(
            (open.record ? t('workbench.stopRecord') : t('workbench.watchStop')) + '：' + room.name,
          ),
        onError: (error) =>
          setNote(t('workbench.stopFailed', { message: getApiErrorMessage(error) })),
      })
      return
    }
    startSession.mutate(
      { roomId: room.id, record: recordNext, qualityId: qualityId || undefined },
      {
        // 幂等：后端返回 already_running 时给现有会话，不新建、不报错
        onSuccess: (data) => {
          if (data.session?.sid) {
            setLastStartedSid(data.session.sid)
          }
          if (data.code === 'already_running') {
            setNote(t('workbench.startAlreadyRunning'))
            return
          }
          if (data.session?.status === 'queued') {
            setNote(t('workbench.startQueued'))
            return
          }
          setNote(
            (recordNext ? t('workbench.startRecord') : t('workbench.watchStart')) +
              '：' +
              room.name,
          )
        },
        onError: (error) =>
          setNote(t('workbench.startFailed', { message: getApiErrorMessage(error) })),
      },
    )
  }

  function handleUpgradeRecord(session: LiveSession) {
    const room = rooms.find((item) => item.id === session.room_key)
    upgradeRecord.mutate(session.sid, {
      // 反馈落在页面内的 note 行：不做浮动提示条
      onSuccess: () =>
        setNote(
          t('workbench.noteRecordUpgraded', {
            name: room?.name ?? session.title ?? session.room_id,
          }),
        ),
      onError: (error) =>
        setNote(
          t('workbench.noteRecordUpgradeFailed', { message: getApiErrorMessage(error) }),
        ),
    })
  }

  return (
    <div className="flex h-full min-h-0 flex-col bg-app-bg">
      <div className="flex h-[46px] shrink-0 items-center gap-2 border-b border-line bg-app-surface px-4">
        <span className="mr-2 text-[11px] text-ink-faint">{t('workbench.protoLabel')}</span>
        <button
          type="button"
          onClick={() => setView('workbench')}
          className={
            'rounded-md px-3 py-1.5 text-[11.5px] ' +
            (view === 'workbench'
              ? 'bg-app-surface-3 font-semibold text-ink'
              : 'text-ink-muted hover:text-ink')
          }
        >
          {t('workbench.tabWorkbench')}
        </button>
        <button
          type="button"
          onClick={() => setView('platforms')}
          className={
            'rounded-md px-3 py-1.5 text-[11.5px] ' +
            (view === 'platforms'
              ? 'bg-app-surface-3 font-semibold text-ink'
              : 'text-ink-muted hover:text-ink')
          }
        >
          {t('workbench.tabPlatforms')}
        </button>
        <button
          type="button"
          onClick={onGoLiveSettings}
          className="rounded-md px-3 py-1.5 text-[11.5px] text-ink-muted hover:text-ink"
        >
          {t('settings.title')}
        </button>
        <button
          type="button"
          onClick={() => {
            setDiscoverOpen(true)
            if (discoverItems.length === 0) {
              setDiscoverLoading(true)
              setDiscoverError('')
              void liveApi
                .getRecommend(discoverPlatform)
                .then((res) => setDiscoverItems(res.data.items))
                .catch((err) => setDiscoverError(getApiErrorMessage(err)))
                .finally(() => setDiscoverLoading(false))
            }
          }}
          className="inline-flex items-center gap-1 rounded-md px-2.5 py-1.5 text-[11.5px] text-ink-muted hover:bg-app-surface-2 hover:text-ink"
        >
          <Flame className="h-3.5 w-3.5 text-warn" />
          热门发现
        </button>
        <button
          type="button"
          onClick={() => setIptvOpen(true)}
          className="inline-flex items-center gap-1 rounded-md px-2.5 py-1.5 text-[11.5px] text-ink-muted hover:bg-app-surface-2 hover:text-ink"
        >
          <Tv className="h-3.5 w-3.5 text-info" />
          IPTV 导入
        </button>
        <span
          className={
            'ml-auto rounded px-2 py-1 text-[10.5px] ' +
            (p0Pending
              ? 'border border-info/30 bg-info-soft text-info'
              : 'border border-good/30 bg-good-soft text-good')
          }
        >
          {p0Pending ? t('common.p0Pending') : t('common.readyTag')}
        </span>
      </div>

      {apiError && (
        <div className="mx-4 mt-3 rounded-lg border border-bad/30 bg-bad-soft px-3 py-2 text-[11.5px] text-bad">
          {t('common.error')}
        </div>
      )}

      {view === 'platforms' ? (
        <PlatformStatusPanel />
      ) : (
        <div className="flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto p-4">
          <div className="shrink-0">
            <h1 className="text-[17px] font-semibold text-ink">{t('workbench.title')}</h1>
          </div>

          <div className="grid shrink-0 grid-cols-5 gap-px overflow-hidden rounded-xl border border-line bg-line">
            {stats.map((stat) => (
              <div key={stat.label} className="bg-app-surface px-3.5 py-3">
                <div className="text-[11px] text-ink-muted">{stat.label}</div>
                <div className="num mt-1 font-mono text-[22px] font-semibold leading-6 text-ink">
                  {stat.value}
                </div>
                <div className="mt-0.5 truncate text-[10.5px] text-ink-faint">{stat.hint}</div>
              </div>
            ))}
          </div>

          <div className="grid min-h-[360px] shrink-0 grid-cols-[248px_1fr] gap-3">
            {/* 房间列表的高度上限：不设的话卡片会跟着房间数一起长高、把整页顶成滚动，
                右边播放器跟着下滑。上限取右列（播放器 + 会话信息）的实际高度量级，
                多出来的房间在列表内部滚——列表自己滚，页面不动。 */}
            <div className="flex max-h-[600px] min-h-0 flex-col rounded-xl border border-line bg-app-surface">
              <div className="flex shrink-0 items-center justify-between border-b border-line px-3 py-2.5">
                <span className="text-[12px] font-semibold text-ink">
                  {t('workbench.roomsTitle')}
                </span>
                <span className="num font-mono text-[10.5px] text-ink-muted">
                  {t('workbench.roomsCount', { count: visibleRooms.length })}
                </span>
              </div>
              <div className="flex shrink-0 items-center gap-1.5 border-b border-line p-2">
                <input
                  value={roomSearch}
                  onChange={(event) => setRoomSearch(event.target.value)}
                  placeholder={t('workbench.roomsSearch')}
                  className="h-7 min-w-0 flex-1 rounded-md border border-line bg-app-surface-2 px-2 text-[11px] text-ink outline-none placeholder:text-ink-faint"
                />
                <Select
                  value={roomFilter}
                  onValueChange={(value) => setRoomFilter(value as typeof roomFilter)}
                >
                  <SelectTrigger className="h-7 w-[76px] shrink-0 rounded-md bg-app-surface-2 px-2 py-0 text-[11px]">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="all" className="text-[11.5px]">
                      {t('workbench.filterAll')}
                    </SelectItem>
                    <SelectItem value="watch" className="text-[11.5px]">
                      {t('workbench.filterWatch')}
                    </SelectItem>
                  </SelectContent>
                </Select>
              </div>
              <div className="flex shrink-0 gap-1.5 border-b border-line p-2">
                <button
                  type="button"
                  onClick={() => setAddOpen(true)}
                  className="flex h-7 flex-1 items-center justify-center gap-1 rounded-md border border-line text-[11px] text-ink-muted hover:text-ink"
                >
                  <Plus className="h-3 w-3" />
                  {t('workbench.roomsAdd')}
                </button>
                <button
                  type="button"
                  onClick={() => {
                    queryClient.invalidateQueries({ queryKey: LIVE_QUERY_KEYS.rooms })
                    setNote(t('workbench.noteRooms', { count: rooms.length }))
                  }}
                  className="flex h-7 flex-1 items-center justify-center gap-1 rounded-md border border-line text-[11px] text-ink-muted hover:text-ink"
                >
                  <RefreshCw className="h-3 w-3" />
                  {t('workbench.roomsRefresh')}
                </button>
              </div>
              <div className="min-h-0 flex-1 overflow-y-auto p-2">
                {visibleRooms.length === 0 && (
                  <div className="py-10 text-center text-[11.5px] text-ink-muted">
                    {t('workbench.roomsEmpty')}
                  </div>
                )}
                {visibleRooms.map((room) => (
                  <div
                    key={room.id}
                    onClick={() => setSelectedRoomId(room.id)}
                    className={
                      'mb-1.5 cursor-pointer rounded-lg border p-2.5 transition-colors ' +
                      (selectedRoom?.id === room.id
                        ? 'border-line-strong bg-info-soft'
                        : 'border-line bg-app-surface-2 hover:border-line-strong')
                    }
                  >
                    <div className="truncate text-[12px] font-semibold text-ink">{room.name}</div>
                    <div className="mt-0.5 truncate text-[10.5px] text-ink-faint">
                      {room.platform_name} · {room.room_id}
                    </div>
                    <div className="mt-1.5 flex items-center justify-between gap-1">
                      <div className="flex min-w-0 items-center gap-1">
                        <span
                          className={
                            'shrink-0 rounded px-1.5 py-0.5 text-[10px] ' +
                            (sessionsByRoom.has(room.id) || room.live_status === 'live'
                              ? 'bg-good-soft text-good'
                              : implementedPlatforms.has(room.platform)
                                ? 'bg-info-soft text-info'
                                : 'bg-warn-soft text-warn')
                          }
                        >
                          {roomBadge(room)}
                        </span>
                        {/* 自动录标记：只表示「开播会自动录」，与关注开关是两件事 */}
                        {room.auto_record && (
                          <span
                            className="shrink-0 rounded bg-good-soft px-1 py-0.5 text-[10px] text-good"
                            title={t('workbench.autoRecordBadgeHint')}
                          >
                            {t('workbench.autoRecordBadge')}
                          </span>
                        )}
                      </div>
                      <div className="flex shrink-0 items-center gap-1.5">
                        <button
                          type="button"
                          onClick={(event) => {
                            event.stopPropagation()
                            handleDeleteRoom(room)
                          }}
                          disabled={deleteRoom.isPending}
                          aria-label={t('workbench.roomsDelete')}
                          title={t('workbench.roomsDelete')}
                          className="rounded p-0.5 text-ink-faint transition-colors hover:bg-bad-soft hover:text-bad disabled:opacity-40"
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                        </button>
                        <button
                          type="button"
                          onClick={(event) => {
                            event.stopPropagation()
                            handleWatch(room)
                          }}
                          aria-label={t('workbench.watchToggle')}
                          aria-checked={room.watch}
                          role="switch"
                          title={t('workbench.watchToggle')}
                          className={
                            'relative h-4 w-7 shrink-0 rounded-full transition-colors ' +
                            (room.watch ? 'bg-info' : 'bg-app-surface-3')
                          }
                        >
                          <i
                            className={
                              'absolute top-0.5 h-3 w-3 rounded-full bg-white transition-all ' +
                              (room.watch ? 'left-3.5' : 'left-0.5')
                            }
                          />
                        </button>
                      </div>
                    </div>
                  </div>
                ))}
              </div>
              <div className="flex shrink-0 items-center justify-between gap-2 border-t border-line px-2 py-1.5">
                <span className={'truncate text-[10px] ' + patrolText().tone}>
                  {patrolText().text}
                </span>
                <button
                  type="button"
                  disabled={
                    runPatrol.isPending ||
                    patrolQuery.data?.ticking ||
                    patrolQuery.data?.enabled === false
                  }
                  onClick={() =>
                    runPatrol.mutate(undefined, {
                      onSuccess: (data) =>
                        setNote(
                          data.skipped_reason
                            ? t('workbench.patrolSkipped', {
                                reason: data.skipped_reason,
                              })
                            : t('workbench.patrolDone', {
                                rooms: data.rooms_checked,
                                started: data.started.length,
                              }),
                        ),
                      onError: (error) =>
                        setNote(
                          t('workbench.patrolFailed') +
                            '：' +
                            getApiErrorMessage(error),
                        ),
                    })
                  }
                  className="shrink-0 text-[10px] text-info disabled:opacity-40"
                >
                  {runPatrol.isPending ? t('workbench.patrolRunning') : t('workbench.patrolRun')}
                </button>
              </div>
            </div>

            <div className="flex min-h-0 flex-col gap-3">
              <div className="flex flex-col gap-2">
                <div className="flex items-center justify-between gap-2">
                  <div className="truncate text-[13px] font-semibold text-ink">
                    {stageMode === 'multi'
                      ? `${t('workbench.viewMulti')} (${openSessions.length})`
                      : selectedRoom
                        ? selectedRoom.name
                        : t('workbench.playerTitle')}
                  </div>
                  <div className="flex shrink-0 items-center gap-2">
                    {stageMode === 'single' && (
                      <div className="text-[11px] text-ink-muted">
                        {selectedSession
                          ? `${selectedSession.protocol || '—'} · ${formatClock(
                              selectedSession.wall_seconds,
                            )} · ${sessionMeter(selectedSession)}`
                          : t('workbench.playerNoSession')}
                      </div>
                    )}
                    {stageMode === 'multi' && openSessions.length > 0 && (
                      <button
                        type="button"
                        onClick={toggleMultiFullscreen}
                        className="flex items-center gap-1 rounded-md border border-line bg-app-surface px-2.5 py-1 text-[11px] font-medium text-ink transition-colors hover:bg-app-surface-2"
                      >
                        <Maximize className="h-3 w-3" />
                        <span>{t('workbench.multiFullscreen')}</span>
                      </button>
                    )}
                    <div className="flex items-center rounded-md border border-line bg-app-surface p-0.5 text-[11px]">
                      <button
                        type="button"
                        onClick={() => setStageMode('single')}
                        className={
                          'rounded px-2 py-0.5 transition-colors ' +
                          (stageMode === 'single'
                            ? 'bg-app-surface-3 font-medium text-ink'
                            : 'text-ink-muted hover:text-ink')
                        }
                      >
                        {t('workbench.viewSingle')}
                      </button>
                      <button
                        type="button"
                        onClick={() => setStageMode('multi')}
                        className={
                          'flex items-center gap-1 rounded px-2 py-0.5 transition-colors ' +
                          (stageMode === 'multi'
                            ? 'bg-app-surface-3 font-medium text-ink'
                            : 'text-ink-muted hover:text-ink')
                        }
                      >
                        <LayoutGrid className="h-3 w-3" />
                        <span>{t('workbench.viewMulti')}</span>
                      </button>
                    </div>
                  </div>
                </div>
                {stageMode === 'multi' ? (
                  openSessions.length === 0 ? (
                    <div className="flex aspect-video max-h-[400px] w-full items-center justify-center rounded-xl border border-line bg-app-surface px-4 text-center text-[12px] text-ink-muted">
                      {t('workbench.multiEmpty')}
                    </div>
                  ) : (
                    <div
                      ref={multiGridRef}
                      className={
                        multiFullscreen
                          ? 'flex h-screen w-screen flex-col gap-3 overflow-y-auto bg-neutral-950 p-4'
                          : ''
                      }
                    >
                      {multiFullscreen && (
                        <div className="flex shrink-0 items-center justify-between text-white">
                          <span className="text-[14px] font-semibold">
                            {t('workbench.viewMulti')} ({openSessions.length})
                          </span>
                          <button
                            type="button"
                            onClick={toggleMultiFullscreen}
                            className="flex items-center gap-1.5 rounded-lg border border-white/20 bg-white/10 px-3 py-1.5 text-[12px] text-white hover:bg-white/20"
                          >
                            <Minimize2 className="h-3.5 w-3.5" />
                            <span>{t('workbench.multiExitFullscreen')}</span>
                          </button>
                        </div>
                      )}
                      <div
                        className={
                          'grid gap-2.5 ' +
                          (multiFullscreen ? 'flex-1 content-start ' : '') +
                          (openSessions.length >= 5
                            ? 'grid-cols-1 md:grid-cols-2 xl:grid-cols-3'
                            : 'grid-cols-1 md:grid-cols-2')
                        }
                      >
                      {openSessions.map((session) => {
                        const roomName =
                          rooms.find((r) => r.id === session.room_key)?.name ||
                          session.anchor_name ||
                          session.room_id
                        const isPlayable =
                          session.status === 'live' || session.status === 'reconnecting'
                        return (
                          <div
                            key={session.sid}
                            className={
                              'flex flex-col gap-1.5 rounded-xl border p-2 ' +
                              (multiFullscreen
                                ? 'border-white/15 bg-neutral-900 text-white'
                                : 'border-line bg-app-surface')
                            }
                          >
                            <div className="flex items-center justify-between gap-2 px-1">
                              <div
                                className={
                                  'min-w-0 truncate text-[11.5px] font-semibold ' +
                                  (multiFullscreen ? 'text-white' : 'text-ink')
                                }
                              >
                                {roomName}
                              </div>
                              <div className="flex shrink-0 items-center gap-1.5 text-[10.5px] text-ink-muted">
                                <span>{formatClock(session.wall_seconds)}</span>
                                <button
                                  type="button"
                                  onClick={() =>
                                    setSoloSid((prev) => (prev === session.sid ? '' : session.sid))
                                  }
                                  className={
                                    'rounded border px-1.5 py-0.5 text-[10px] ' +
                                    (soloSid === session.sid
                                      ? 'border-info/50 bg-info-soft text-info'
                                      : 'border-line text-ink-muted hover:text-ink')
                                  }
                                  title={soloSid === session.sid ? '静音该路' : '设为唯一声音（Solo）'}
                                >
                                  {soloSid === session.sid ? (
                                    <Volume2 className="h-3 w-3" />
                                  ) : (
                                    <VolumeX className="h-3 w-3" />
                                  )}
                                </button>
                                {!multiFullscreen && (
                                  <button
                                    type="button"
                                    onClick={() => {
                                      setSelectedRoomId(session.room_key)
                                      setStageMode('single')
                                    }}
                                    className="rounded border border-line px-1.5 py-0.5 text-[10px] text-ink-muted hover:text-ink"
                                    title={t('workbench.multiFocus')}
                                  >
                                    <Maximize2 className="h-3 w-3" />
                                  </button>
                                )}
                                <button
                                  type="button"
                                  disabled={stopSession.isPending}
                                  onClick={() => stopSession.mutate(session.sid)}
                                  className="rounded border border-bad/40 bg-bad-soft px-1.5 py-0.5 text-[10px] text-bad disabled:opacity-50"
                                >
                                  {session.status === 'queued'
                                    ? t('common.cancel')
                                    : t('workbench.sessionStop')}
                                </button>
                              </div>
                            </div>
                            <LivePlayer
                              sid={session.sid}
                              playable={isPlayable}
                              danmaku={sessionsQuery.data?.danmaku?.[session.sid] ?? []}
                              compact={!multiFullscreen}
                              title={roomName}
                              muted={soloSid ? soloSid !== session.sid : true}
                              protocol={session.protocol}
                              record={session.record}
                            />
                          </div>
                        )
                      })}
                      </div>
                    </div>
                  )
                ) : (
                  <div className="grid grid-cols-1 gap-2.5 xl:grid-cols-[1fr_260px]">
                    <LivePlayer
                      sid={selectedSession?.sid ?? ''}
                      playable={Boolean(playableSession)}
                      danmaku={selectedDanmaku}
                      failedReason={failedReasonText}
                      title={selectedRoom?.name}
                      streamEpoch={streamEpoch}
                      subtitle={liveSubtitle}
                      protocol={selectedSession?.protocol}
                      record={selectedSession?.record}
                    />
                    <div className="flex max-h-[440px] min-h-[260px] flex-col rounded-xl border border-line bg-app-surface p-3">
                      <div className="mb-2 flex shrink-0 items-center justify-between border-b border-line pb-2">
                        <span className="text-[11.5px] font-semibold text-ink">
                          {t('workbench.danmakuTitle')}
                        </span>
                        <span className="num font-mono text-[10.5px] text-ink-faint">
                          {selectedDanmaku.length}
                        </span>
                      </div>
                      <div
                        ref={danmakuListRef}
                        onScroll={(event) => {
                          const el = event.currentTarget
                          // 距底部 32px 内视为「跟随中」，超过就认为用户在翻历史
                          danmakuPinnedRef.current =
                            el.scrollHeight - el.scrollTop - el.clientHeight < 32
                        }}
                        className="flex min-h-0 flex-1 flex-col gap-1.5 overflow-y-auto pr-1 text-[11.5px]"
                      >
                        {!selectedSession ? (
                          <div className="my-auto py-4 text-center text-[11px] text-ink-faint">
                            {t('workbench.playerNoSession')}
                          </div>
                        ) : !DANMAKU_PLATFORMS.has(selectedRoom?.platform ?? '') ? (
                          <div className="my-auto py-4 text-center text-[11px] text-ink-faint">
                            {t('workbench.danmakuUnsupported')}
                          </div>
                        ) : selectedDanmaku.length === 0 ? (
                          <div className="my-auto py-4 text-center text-[11px] text-ink-faint">
                            {t('workbench.danmakuEmpty')}
                          </div>
                        ) : (
                          selectedDanmaku.map((item) => (
                            <div key={`${item.seq}-${item.id}`} className="leading-4">
                              <span
                                className={
                                  'mr-1.5 font-medium ' +
                                  (item.type === 'gift'
                                    ? 'text-warn'
                                    : item.type === 'chat'
                                      ? 'text-info'
                                      : 'text-ink-faint')
                                }
                              >
                                {item.user}:
                              </span>
                              <span
                                className={
                                  item.type === 'chat'
                                    ? 'text-ink'
                                    : item.type === 'gift'
                                      ? 'text-warn'
                                      : 'text-ink-muted'
                                }
                              >
                                {item.content}
                              </span>
                            </div>
                          ))
                        )}
                      </div>
                    </div>
                  </div>
                )}
                <div className="flex items-center justify-between gap-2">
                  <div className="flex flex-wrap items-center gap-1.5">
                    {/* 档位表为空（平台没给 / 未开播）时退化成一块只读档位，
                        不摆一排点不动的假按钮；有表就一直是可点的按钮组，
                        会话中也一样——点了会让后端重开一路流，会话本身不换。 */}
                    {qualityOptions.length === 0 ? (
                      <>
                        <span className="rounded-md border border-line bg-app-surface-3 px-2 py-1 text-[10.5px] text-ink">
                          {(selectedSession
                            ? selectedSession.applied_quality_label ||
                              selectedSession.applied_quality_id
                            : '') || t('workbench.qualityAuto')}
                          {selectedSession?.quality_unconfirmed && (
                            <span className="ml-1 text-warn">
                              （{t('workbench.sessionUnconfirmed')}）
                            </span>
                          )}
                        </span>
                        {/* 空表最常见的原因是平台这一刻被判风控 / 还没开播，
                            过几秒再问一次常常就有了——给一个明确的重试入口。 */}
                        <button
                          type="button"
                          disabled={refreshQualities.isPending || switchQuality.isPending}
                          onClick={() =>
                            selectedRoom && refreshQualities.mutate(selectedRoom.id)
                          }
                          className="rounded-md px-1.5 py-1 text-[10.5px] text-ink-faint underline-offset-2 hover:text-ink hover:underline disabled:opacity-50"
                        >
                          {refreshQualities.isPending
                            ? t('workbench.qualityRefreshing')
                            : t('workbench.qualityRefresh')}
                        </button>
                      </>
                    ) : (
                      <>
                        {[
                          { id: '', label: t('workbench.qualityAuto') },
                          ...qualityOptions.map((option) => ({
                            id: option.id,
                            label: option.label,
                          })),
                        ].map((option) => {
                          const active = activeQuality === option.id
                          const switchingThis =
                            switchQuality.isPending &&
                            switchQuality.variables?.qualityId === option.id
                          return (
                            <button
                              key={option.id || 'auto'}
                              type="button"
                              aria-pressed={active}
                              disabled={qualityDisabled}
                              onClick={() => pickQuality(option.id)}
                              className={
                                'rounded-md border px-2 py-1 text-[10.5px] transition-colors disabled:opacity-60 ' +
                                (active
                                  ? 'border-ink/25 bg-app-surface-3 font-medium text-ink'
                                  : 'border-line text-ink-muted hover:text-ink')
                              }
                            >
                              {option.label}
                              {switchingThis && (
                                <span className="ml-1 text-ink-faint">
                                  {t('workbench.qualitySwitchingShort')}
                                </span>
                              )}
                            </button>
                          )
                        })}
                        {selectedSession?.quality_unconfirmed && (
                          <span className="text-[10px] text-warn">
                            {t('workbench.sessionUnconfirmed')}
                          </span>
                        )}
                        {/* 抖音同一房间不同请求给的档位会变（实测这秒 4 档、下秒只剩两档），
                            给一个能主动再问一次的入口，别让人干等 15 秒缓存过期。 */}
                        <button
                          type="button"
                          disabled={refreshQualities.isPending || switchQuality.isPending}
                          onClick={() =>
                            selectedRoom && refreshQualities.mutate(selectedRoom.id)
                          }
                          className="rounded-md px-1.5 py-1 text-[10.5px] text-ink-faint underline-offset-2 hover:text-ink hover:underline disabled:opacity-50"
                        >
                          {refreshQualities.isPending
                            ? t('workbench.qualityRefreshing')
                            : t('workbench.qualityRefresh')}
                        </button>
                      </>
                    )}
                  </div>
                  <span className="text-[10px] text-ink-faint">{qualityHint}</span>
                </div>
                <div className="mt-3 flex flex-wrap items-center gap-2">
                  <button
                    type="button"
                    disabled={
                      !selectedRoom ||
                      !selectedImplemented ||
                      startSession.isPending ||
                      stopSession.isPending
                    }
                    onClick={() => selectedRoom && handleToggleRecord(selectedRoom)}
                    className={
                      'flex items-center gap-1.5 rounded-md border px-3 py-1.5 text-[11.5px] disabled:opacity-60 ' +
                      (selectedSession
                        ? 'border-bad/40 bg-bad-soft text-bad'
                        : 'border-line bg-app-surface-2 text-ink')
                    }
                  >
                    {selectedSession && <Square className="h-3 w-3" />}
                    {selectedSession
                      ? selectedSession.status === 'queued'
                        ? t('common.cancel')
                        : selectedSession.record
                          ? t('workbench.stopRecord')
                          : t('workbench.watchStop')
                      : startSession.isPending
                        ? t('workbench.startPending')
                        : recordNext
                          ? t('workbench.startRecord')
                          : t('workbench.watchStart')}
                  </button>
                  {/* 录制开关：起播前决定「这一次录不录」；会话进行中只允许
                      「观看 → 录制」单向补录（反向要停会话，见下方说明） */}
                  <button
                    type="button"
                    role="switch"
                    aria-checked={recordSwitchOn}
                    aria-label={t('workbench.recordSwitch')}
                    disabled={recordSwitchDisabled}
                    onClick={() => {
                      if (selectedSession) {
                        if (!sessionRecording) handleUpgradeRecord(selectedSession)
                        return
                      }
                      setRecordNext((value) => !value)
                    }}
                    className={
                      'relative h-4 w-8 shrink-0 rounded-full transition-colors disabled:opacity-40 ' +
                      (recordSwitchOn ? 'bg-good' : 'bg-app-surface-3')
                    }
                  >
                    <i
                      className={
                        'absolute top-0.5 h-3 w-3 rounded-full bg-white transition-all ' +
                        (recordSwitchOn ? 'left-4' : 'left-0.5')
                      }
                    />
                  </button>
                  <span className="text-[11px] text-ink-muted">
                    {t('workbench.recordSwitch')}
                  </span>
                  <span
                    className={
                      'text-[10px] ' + (recordSwitchOn ? 'text-good' : 'text-ink-faint')
                    }
                  >
                    {upgradeRecord.isPending
                      ? t('workbench.recordUpgrading')
                      : recordSwitchOn
                        ? t('workbench.recordOn')
                        : t('workbench.recordOff')}
                  </span>
                  {selectedSession && playableSession && (
                    <div className="ml-auto flex items-center gap-1.5">
                      <button
                        type="button"
                        onClick={() => setLiveSubtitleOn((v) => !v)}
                        className={
                          'flex items-center gap-1 rounded-md border px-2 py-1 text-[11px] font-medium ' +
                          (liveSubtitleOn
                            ? 'border-info/40 bg-info-soft text-info'
                            : 'border-line bg-app-surface-2 text-ink-muted hover:text-ink')
                        }
                        title="开启后将利用本地 Whisper/M2M100 识别最新分片并叠加双语字幕"
                      >
                        <Subtitles className="h-3 w-3" />
                        {liveSubtitleOn ? '实时字幕 开' : '实时字幕'}
                      </button>
                      <button
                        type="button"
                        disabled={clipSession.isPending}
                        onClick={() => {
                          setNote('')
                          clipSession.mutate(
                            { sid: selectedSession.sid, seconds: 60 },
                            {
                              onSuccess: (res) => {
                                setLastClip({
                                  materialId: res.clip.material_id,
                                  filename: res.clip.filename,
                                  seconds: res.clip.seconds,
                                  size: res.clip.size,
                                })
                              },
                              onError: (error) => {
                                setNote(getApiErrorMessage(error) || '截取近 60 秒失败，当前分片可能不足')
                              },
                            },
                          )
                        }}
                        className="flex items-center gap-1 rounded-md border border-line bg-app-surface-2 px-2.5 py-1 text-[11px] font-medium text-ink hover:bg-app-surface-3 disabled:opacity-50"
                        title="无损截取当前直播最近 60 秒片段并保存到素材库"
                      >
                        <Scissors className="h-3 w-3" />
                        {clipSession.isPending ? '截取中...' : '截取近 60 秒'}
                      </button>
                    </div>
                  )}
                </div>
                {lastClip && (
                  <div className="mt-2 flex flex-wrap items-center justify-between gap-2 rounded-lg border border-good/30 bg-good-soft px-2.5 py-1.5 text-[11px] text-good">
                    <span>
                      已截取近 {lastClip.seconds} 秒片段（{formatBytes(lastClip.size)}），已自动入库
                    </span>
                    <button
                      type="button"
                      onClick={() => {
                        requestHighlightsOpen(lastClip.materialId)
                        onGoHighlights?.()
                      }}
                      className="flex items-center gap-1 rounded border border-good/40 bg-app-surface px-2 py-0.5 text-[10.5px] font-medium text-ink hover:bg-app-surface-2"
                    >
                      <Wand2 className="h-3 w-3" />
                      送入高光燃剪
                    </button>
                  </div>
                )}
                <div className="mt-1.5 text-[10px] leading-4">
                  {selectedSession && sessionRecording && (
                    <span className="text-ink-faint">
                      {selectedSession.record_upgraded_at
                        ? t('workbench.recordUpgraded', {
                            time: formatWallClock(selectedSession.record_upgraded_at),
                          })
                        : t('workbench.recordLockedOn')}
                    </span>
                  )}
                  {selectedSession && !sessionRecording && (
                    <span className="text-info">{t('workbench.recordUpgradeHint')}</span>
                  )}
                  {!selectedSession && !selectedRoom && (
                    <span className="text-ink-faint">{t('workbench.playerNoSession')}</span>
                  )}
                  {!selectedSession && selectedRoom && !selectedImplemented && (
                    <span className="text-warn">{t('workbench.startDisabled')}</span>
                  )}
                </div>
                {/* 开播自动录：与「本次录制」是两个概念，单独一行，避免用户
                    以为打开了这个就等于现在开始录 */}
                <div className="mt-2 flex flex-wrap items-center gap-2 border-t border-line pt-2">
                  <button
                    type="button"
                    role="switch"
                    aria-checked={Boolean(selectedRoom?.auto_record)}
                    aria-label={t('workbench.autoRecordSwitch')}
                    disabled={
                      !selectedRoom || !selectedImplemented || setAutoRecord.isPending
                    }
                    onClick={() => selectedRoom && handleAutoRecord(selectedRoom)}
                    className={
                      'relative h-4 w-8 shrink-0 rounded-full transition-colors disabled:opacity-40 ' +
                      (selectedRoom?.auto_record ? 'bg-good' : 'bg-app-surface-3')
                    }
                  >
                    <i
                      className={
                        'absolute top-0.5 h-3 w-3 rounded-full bg-white transition-all ' +
                        (selectedRoom?.auto_record ? 'left-4' : 'left-0.5')
                      }
                    />
                  </button>
                  <span className="text-[11px] text-ink-muted">
                    {t('workbench.autoRecordSwitch')}
                  </span>
                  <span
                    className={
                      'text-[10px] ' +
                      (selectedRoom?.auto_record ? 'text-good' : 'text-ink-faint')
                    }
                  >
                    {selectedRoom?.auto_record
                      ? t('workbench.autoRecordOn')
                      : t('workbench.autoRecordOff')}
                  </span>
                  <span className="text-[10px] text-ink-faint">
                    {t('workbench.autoRecordHint')}
                  </span>
                </div>
                {selectedRoom && (
                  <div className="mt-2 flex flex-wrap items-center gap-2 border-t border-line pt-2 text-[11px]">
                    <input
                      type="text"
                      value={ruleSchedule}
                      onChange={(e) => setRuleSchedule(e.target.value)}
                      placeholder="预约时段 如 20:00-23:00"
                      className="h-7 w-36 rounded border border-line bg-app-surface-2 px-2 text-[10.5px] text-ink outline-none focus:border-ink/40"
                    />
                    <input
                      type="text"
                      value={ruleKeywords}
                      onChange={(e) => setRuleKeywords(e.target.value)}
                      placeholder="关键词过滤 如 专场,赛事"
                      className="h-7 min-w-[160px] flex-1 rounded border border-line bg-app-surface-2 px-2 text-[10.5px] text-ink outline-none focus:border-ink/40"
                    />
                    <button
                      type="button"
                      disabled={setRoomRules.isPending}
                      onClick={() => {
                        setRoomRules.mutate(
                          {
                            roomId: selectedRoom.id,
                            recordKeywords: ruleKeywords.trim(),
                            recordSchedule: ruleSchedule.trim(),
                          },
                          {
                            onSuccess: () => setNote('已保存自动录制条件规则'),
                            onError: (err) => setNote(getApiErrorMessage(err) || '保存录制规则失败'),
                          },
                        )
                      }}
                      className="h-7 rounded border border-line bg-app-surface-2 px-2.5 text-[10.5px] font-medium text-ink hover:bg-app-surface-3 disabled:opacity-50"
                    >
                      {setRoomRules.isPending ? '保存中...' : '保存规则'}
                    </button>
                  </div>
                )}
              </div>
              <div className="rounded-xl border border-line bg-app-surface p-3">
                <div className="mb-2 text-[11.5px] font-semibold text-ink">
                  {t('workbench.infoCard')}
                </div>
                <div className="grid grid-cols-2 gap-x-4 gap-y-1.5 text-[11px] sm:grid-cols-4">
                  <div>
                    <span className="text-ink-muted">{t('workbench.infoProtocol')}：</span>
                    <span className="text-ink">{selectedSession?.protocol || '—'}</span>
                  </div>
                  <div className="truncate">
                    <span className="text-ink-muted">{t('workbench.infoLine')}：</span>
                    <span className="text-ink">
                      {selectedSession
                        ? selectedSession.applied_quality_label ||
                          selectedSession.applied_quality_id ||
                          (selectedSession.quality_id
                            ? t('workbench.sessionUnconfirmed')
                            : '—')
                        : '—'}
                    </span>
                  </div>
                  <div>
                    <span className="text-ink-muted">{t('workbench.infoLease')}：</span>
                    <span className="text-ink">
                      {selectedSession ? t('workbench.yes') : '—'}
                    </span>
                  </div>
                  <div>
                    <span className="text-ink-muted">{t('workbench.infoConsumers')}：</span>
                    <span className="text-ink">{selectedSession ? '1 / 1' : '0 / 0'}</span>
                  </div>
                </div>
              </div>
              {(() => {
                const completedRecordings = sessions
                  .filter((s) => s.status === 'completed' && Boolean(s.merged_path))
                  .slice(0, 6)
                if (completedRecordings.length === 0) return null
                return (
                  <div className="rounded-xl border border-line bg-app-surface p-3">
                    <div className="mb-2 flex items-center justify-between">
                      <span className="text-[11.5px] font-semibold text-ink">
                        近期录制完成
                      </span>
                      <span className="text-[10px] text-ink-faint">
                        {completedRecordings.length} 场可送入高光燃剪
                      </span>
                    </div>
                    <div className="space-y-1.5">
                      {completedRecordings.map((rec) => {
                        const roomName =
                          rooms.find((r) => r.id === rec.room_key)?.name ||
                          rec.anchor_name ||
                          rec.room_id
                        return (
                          <div
                            key={rec.sid}
                            className="flex items-center justify-between gap-2 rounded-lg border border-line bg-app-surface-2 px-2.5 py-1.5 text-[11px]"
                          >
                            <div className="min-w-0 flex-1">
                              <div className="truncate font-medium text-ink">
                                {roomName}
                                {rec.title ? ` · ${rec.title}` : ''}
                              </div>
                                <div className="text-[10px] text-ink-faint">
                                  {formatClock(rec.wall_seconds)} · {formatBytes(rec.bytes)}
                                  {densityMap[rec.sid] && (
                                    <span className="ml-2 text-info">
                                      弹幕 {densityMap[rec.sid].total} 条 · 峰值 {formatClock(densityMap[rec.sid].peak_sec)}
                                      {densityMap[rec.sid].highlights.length > 0 &&
                                        ` · 高能 ${densityMap[rec.sid].highlights.slice(0, 4).map(formatClock).join(', ')}`}
                                    </span>
                                  )}
                                </div>
                              </div>
                              <div className="flex shrink-0 items-center gap-1.5">
                                <button
                                  type="button"
                                  onClick={() => {
                                    void liveApi
                                      .getDanmakuDensity(rec.sid, 10)
                                      .then((res) =>
                                        setDensityMap((prev) => ({ ...prev, [rec.sid]: res.data })),
                                      )
                                      .catch((err) => setNote(getApiErrorMessage(err)))
                                  }}
                                  className="flex items-center gap-1 rounded-md border border-line bg-app-surface px-2 py-1 text-[10.5px] text-ink-muted hover:text-ink"
                                >
                                  高能分布
                                </button>
                                <button
                                  type="button"
                                  disabled={burnDanmaku.isPending}
                                onClick={() => {
                                  burnDanmaku.mutate(rec.sid, {
                                    onSuccess: () => setNote('弹幕已压制并生成弹幕版成片'),
                                    onError: (err) => setNote(getApiErrorMessage(err) || '当前录播暂无弹幕记录或压制失败'),
                                  })
                                }}
                                className="flex items-center gap-1 rounded-md border border-line bg-app-surface px-2 py-1 text-[10.5px] text-ink-muted hover:text-ink disabled:opacity-50"
                              >
                                压制弹幕
                              </button>
                              <button
                                type="button"
                                onClick={() => {
                                  requestHighlightsOpen(`live:${rec.sid}`)
                                  onGoHighlights?.()
                                }}
                                className="flex items-center gap-1 rounded-md border border-line bg-app-surface px-2 py-1 text-[10.5px] font-medium text-ink hover:bg-app-surface-3"
                              >
                                <Wand2 className="h-3 w-3" />
                                送入高光燃剪
                              </button>
                            </div>
                          </div>
                        )
                      })}
                    </div>
                  </div>
                )
              })()}
            </div>

          </div>

          {note && (
            <div className="rounded-lg border border-info/30 bg-info-soft px-3 py-2 text-[11px] leading-5 text-info">
              {note}
            </div>
          )}
        </div>
      )}

      <Dialog
        open={addOpen}
        onOpenChange={(open) => {
          setAddOpen(open)
          if (!open) {
            setAddError('')
            setSearchError('')
          }
        }}
      >
        <DialogContent className="max-w-[500px]">
          <DialogHeader>
            <DialogTitle>{t('workbench.addRoomTitle')}</DialogTitle>
            <DialogDescription>{t('workbench.addRoomDesc')}</DialogDescription>
          </DialogHeader>
          <div className="flex flex-col gap-3">
            <div className="flex flex-col gap-1.5">
              <label className="text-[12px] font-medium text-ink">
                {t('workbench.addUrlLabel')}
              </label>
              <input
                value={addUrl}
                onChange={(event) => setAddUrl(event.target.value)}
                placeholder={t('workbench.addUrlPlaceholder')}
                className="h-9 w-full rounded-lg border border-line bg-app-surface px-3 text-[13px] text-ink outline-none placeholder:text-ink-faint focus:border-line-strong focus:ring-2 focus:ring-ink/10"
              />
            </div>
            <div className="grid grid-cols-[150px_1fr] gap-2.5">
              <div className="flex flex-col gap-1.5">
                <label className="text-[12px] font-medium text-ink">
                  {t('workbench.addPlatformLabel')}
                </label>
                <Select
                  value={addPlatform}
                  onValueChange={(value) => {
                    setAddPlatform(value)
                    setSearchResults([])
                    setSearchDone(false)
                    setSearchError('')
                  }}
                >
                  <SelectTrigger>
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {addPlatformOptions.map((item) => (
                      <SelectItem key={item.id} value={item.id}>
                        {item.name}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
              <div className="flex flex-col gap-1.5">
                <label className="text-[12px] font-medium text-ink">
                  {t('workbench.addRoomIdLabel')}
                </label>
                <input
                  value={addRoomId}
                  onChange={(event) => setAddRoomId(event.target.value)}
                  placeholder={t('workbench.roomIdPlaceholder')}
                  className="h-9 w-full rounded-lg border border-line bg-app-surface px-3 text-[13px] text-ink outline-none placeholder:text-ink-faint focus:border-line-strong focus:ring-2 focus:ring-ink/10"
                />
              </div>
            </div>
            {SEARCHABLE_PLATFORMS.has(addPlatform) && (
              <div className="flex flex-col gap-2 rounded-lg border border-line bg-app-surface-2 p-3">
                <label className="text-[12px] font-medium text-ink">
                  {t('workbench.searchByNicknameLabel', {
                    platform:
                      addPlatformOptions.find((item) => item.id === addPlatform)?.name ||
                      addPlatform,
                  })}
                </label>
                <div className="flex items-center gap-2">
                  <input
                    value={searchNickname}
                    onChange={(event) => setSearchNickname(event.target.value)}
                    onKeyDown={(event) => {
                      if (event.key === 'Enter') {
                        event.preventDefault()
                        handleSearchStreamers()
                      }
                    }}
                    placeholder={t('workbench.searchByNicknamePlaceholder')}
                    className="h-8 min-w-0 flex-1 rounded-md border border-line bg-app-surface px-2.5 text-[12.5px] text-ink outline-none placeholder:text-ink-faint focus:border-line-strong"
                  />
                  <button
                    type="button"
                    onClick={handleSearchStreamers}
                    disabled={searchRooms.isPending || !searchNickname.trim()}
                    className="flex h-8 shrink-0 items-center gap-1 rounded-md border border-line bg-app-surface px-3 text-[12px] text-ink hover:bg-app-surface-3 disabled:opacity-50"
                  >
                    <Search className="h-3.5 w-3.5" />
                    {searchRooms.isPending ? t('workbench.searchingBtn') : t('workbench.searchBtn')}
                  </button>
                </div>
                {searchError && <div className="text-[11.5px] text-bad">{searchError}</div>}
                {searchDone && searchResults.length === 0 && (
                  <div className="py-2 text-center text-[11.5px] text-ink-muted">
                    {t('workbench.searchEmpty')}
                  </div>
                )}
                {searchResults.length > 0 && (
                  <div className="flex max-h-[190px] flex-col gap-1.5 overflow-y-auto pr-0.5">
                    {searchResults.map((candidate) => {
                      const resolvedId = (candidate.web_rid || candidate.live_room_id || '').trim()
                      return (
                        <div
                          key={candidate.sec_uid}
                          className="flex items-center justify-between gap-2 rounded-md border border-line bg-app-surface px-2.5 py-2"
                        >
                          <div className="flex min-w-0 items-center gap-2">
                            {candidate.avatar ? (
                              <img
                                src={candidate.avatar}
                                alt={candidate.nickname}
                                className="h-7 w-7 shrink-0 rounded-full object-cover"
                              />
                            ) : (
                              <div className="h-7 w-7 shrink-0 rounded-full bg-app-surface-3" />
                            )}
                            <div className="min-w-0">
                              <div className="flex items-center gap-1.5">
                                <span className="truncate text-[12px] font-medium text-ink">
                                  {candidate.nickname || candidate.unique_id || candidate.sec_uid}
                                </span>
                                <span
                                  className={
                                    'shrink-0 rounded px-1.5 py-0.5 text-[10px] ' +
                                    (candidate.is_live
                                      ? 'bg-good-soft text-good'
                                      : 'bg-app-surface-3 text-ink-faint')
                                  }
                                >
                                  {candidate.is_live
                                    ? t('workbench.roomLive')
                                    : t('workbench.searchOfflineHint')}
                                </span>
                              </div>
                              <div className="truncate text-[10.5px] text-ink-faint">
                                {resolvedId
                                  ? `${resolvedId}${candidate.live_title ? ` · ${candidate.live_title}` : ''}`
                                  : candidate.unique_id || candidate.short_id || candidate.sec_uid}
                              </div>
                            </div>
                          </div>
                          <button
                            type="button"
                            disabled={!resolvedId || addRoom.isPending}
                            onClick={() => handlePickSearchCandidate(candidate)}
                            className="h-7 shrink-0 rounded-md bg-ink px-2.5 text-[11px] font-medium text-app-surface disabled:opacity-40"
                          >
                            {t('workbench.searchAddBtn')}
                          </button>
                        </div>
                      )
                    })}
                  </div>
                )}
              </div>
            )}
            {addError && <div className="text-[12px] text-bad">{addError}</div>}
          </div>
          <DialogFooter>
            <button
              type="button"
              onClick={() => {
                setAddOpen(false)
                setAddError('')
                setSearchError('')
              }}
              className="h-8 rounded-lg border border-line px-3.5 text-[12px] text-ink-muted hover:text-ink"
            >
              {t('common.cancel')}
            </button>
            <button
              type="button"
              onClick={handleAddRoom}
              disabled={addRoom.isPending}
              className="h-8 rounded-lg bg-ink px-4 text-[12px] font-medium text-app-surface disabled:opacity-50"
            >
              {t('workbench.confirmAdd')}
            </button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <Dialog open={discoverOpen} onOpenChange={setDiscoverOpen}>
        <DialogContent className="flex max-h-[82vh] max-w-[680px] flex-col">
          <DialogHeader>
            <DialogTitle className="flex items-center gap-2">
              <Flame className="h-4 w-4 text-warn" />
              热门直播发现
            </DialogTitle>
            <DialogDescription>
              浏览 B站、斗鱼、虎牙当前热门直播间，一键加入关注列表。
            </DialogDescription>
          </DialogHeader>
          <div className="flex items-center gap-2">
            {(
              [
                { id: 'bilibili', label: '哔哩哔哩' },
                { id: 'douyu', label: '斗鱼' },
                { id: 'huya', label: '虎牙' },
              ] as const
            ).map((plat) => (
              <button
                key={plat.id}
                type="button"
                onClick={() => {
                  setDiscoverPlatform(plat.id)
                  setDiscoverLoading(true)
                  setDiscoverError('')
                  void liveApi
                    .getRecommend(plat.id)
                    .then((res) => setDiscoverItems(res.data.items))
                    .catch((err) => setDiscoverError(getApiErrorMessage(err)))
                    .finally(() => setDiscoverLoading(false))
                }}
                className={
                  'rounded-lg border px-3 py-1 text-[11.5px] transition-colors ' +
                  (discoverPlatform === plat.id
                    ? 'border-ink bg-ink text-app-surface'
                    : 'border-line bg-app-surface text-ink-muted hover:text-ink')
                }
              >
                {plat.label}
              </button>
            ))}
            <button
              type="button"
              disabled={discoverLoading}
              onClick={() => {
                setDiscoverLoading(true)
                setDiscoverError('')
                void liveApi
                  .getRecommend(discoverPlatform)
                  .then((res) => setDiscoverItems(res.data.items))
                  .catch((err) => setDiscoverError(getApiErrorMessage(err)))
                  .finally(() => setDiscoverLoading(false))
              }}
              className="ml-auto inline-flex items-center gap-1 rounded-lg border border-line bg-app-surface px-2.5 py-1 text-[11px] text-ink-muted hover:text-ink"
            >
              <RefreshCw className={discoverLoading ? 'h-3 w-3 animate-spin' : 'h-3 w-3'} />
              刷新
            </button>
          </div>
          {discoverError && (
            <p className="rounded-lg bg-bad-soft px-3 py-2 text-[11.5px] text-bad">
              {discoverError}
            </p>
          )}
          <div className="grid min-h-[200px] flex-1 grid-cols-1 gap-2 overflow-y-auto pr-1 sm:grid-cols-2">
            {discoverLoading ? (
              <div className="col-span-2 flex items-center justify-center py-12 text-[12px] text-ink-muted">
                <Loader2 className="mr-2 h-4 w-4 animate-spin" />
                正在加载热门直播间…
              </div>
            ) : (
              discoverItems.map((item) => {
                const exists = rooms.some(
                  (r) => r.platform === item.platform && r.room_id === item.room_id,
                )
                return (
                  <div
                    key={`${item.platform}-${item.room_id}`}
                    className="flex items-center justify-between gap-2 rounded-lg border border-line bg-app-surface-2 p-2.5"
                  >
                    <div className="min-w-0 flex-1">
                      <div className="truncate text-[12px] font-semibold text-ink">
                        {item.title || item.room_id}
                      </div>
                      <div className="mt-0.5 truncate text-[10.5px] text-ink-muted">
                        {item.anchor_name || item.room_id}
                        {item.area ? ` · ${item.area}` : ''}
                        {item.online > 0 ? ` · ${item.online} 人气` : ''}
                      </div>
                    </div>
                    <button
                      type="button"
                      disabled={exists || addRoom.isPending}
                      onClick={() =>
                        addRoom.mutate(
                          {
                            platform: item.platform,
                            room_id: item.room_id,
                            name: item.anchor_name || item.title,
                          },
                          {
                            onSuccess: (room) => {
                              setSelectedRoomId(room.id)
                              setNote(`已关注「${room.name}」`)
                            },
                          },
                        )
                      }
                      className={
                        'shrink-0 rounded-md px-2.5 py-1 text-[11px] ' +
                        (exists
                          ? 'bg-app-surface-3 text-ink-faint'
                          : 'bg-ink text-app-surface hover:opacity-90')
                      }
                    >
                      {exists ? '已关注' : '+ 关注'}
                    </button>
                  </div>
                )
              })
            )}
          </div>
        </DialogContent>
      </Dialog>

      <Dialog open={iptvOpen} onOpenChange={setIptvOpen}>
        <DialogContent className="flex max-h-[82vh] max-w-[560px] flex-col">
          <DialogHeader>
            <DialogTitle className="flex items-center gap-2">
              <Tv className="h-4 w-4 text-info" />
              IPTV / M3U 频道导入
            </DialogTitle>
            <DialogDescription>
              粘贴 M3U 订阅链接或 #EXTM3U 文本，批量解析并添加自定义直播流。
            </DialogDescription>
          </DialogHeader>
          <div className="flex flex-col gap-2.5">
            <input
              value={m3uUrl}
              onChange={(e) => setM3uUrl(e.target.value)}
              placeholder="远程 M3U 地址（可选），如：https://.../playlist.m3u"
              className="h-8 w-full rounded-lg border border-line bg-app-surface px-2.5 text-[12px] text-ink outline-none focus:border-line-strong"
            />
            <textarea
              rows={4}
              value={m3uText}
              onChange={(e) => setM3uText(e.target.value)}
              placeholder={'或直接粘贴 #EXTM3U 内容，例如：\n#EXTINF:-1,CCTV-1\nhttps://example.com/cctv1.m3u8'}
              className="w-full resize-none rounded-lg border border-line bg-app-surface px-2.5 py-2 font-mono text-[11.5px] text-ink outline-none focus:border-line-strong"
            />
            <div className="flex items-center gap-2">
              <button
                type="button"
                disabled={m3uLoading || (!m3uUrl.trim() && !m3uText.trim())}
                onClick={() => {
                  setM3uLoading(true)
                  setM3uError('')
                  void liveApi
                    .parseM3u({ url: m3uUrl.trim(), content: m3uText })
                    .then((res) => setM3uChannels(res.data.channels))
                    .catch((err) => setM3uError(getApiErrorMessage(err)))
                    .finally(() => setM3uLoading(false))
                }}
                className="inline-flex h-8 items-center gap-1.5 rounded-lg bg-ink px-3 text-[12px] font-medium text-app-surface disabled:opacity-50"
              >
                {m3uLoading && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                解析频道列表
              </button>
              {m3uChannels.length > 0 && (
                <span className="text-[11px] text-ink-muted">
                  共解析出 {m3uChannels.length} 个频道
                </span>
              )}
            </div>
            {m3uError && <p className="text-[11.5px] text-bad">{m3uError}</p>}
            {m3uChannels.length > 0 && (
              <div className="max-h-[220px] space-y-1.5 overflow-y-auto rounded-lg border border-line bg-app-surface-2 p-2">
                {m3uChannels.slice(0, 100).map((ch, idx) => (
                  <div
                    key={`${ch.url}-${idx}`}
                    className="flex items-center justify-between gap-2 rounded border border-line bg-app-surface px-2.5 py-1.5 text-[11.5px]"
                  >
                    <div className="min-w-0 flex-1">
                      <div className="truncate font-medium text-ink">
                        {ch.name}
                        {ch.group && (
                          <span className="ml-1.5 text-[10px] text-ink-faint">[{ch.group}]</span>
                        )}
                      </div>
                      <div className="truncate font-mono text-[10px] text-ink-faint">{ch.url}</div>
                    </div>
                    <button
                      type="button"
                      disabled={addRoom.isPending}
                      onClick={() =>
                        addRoom.mutate(
                          { platform: 'iptv', room_id: ch.url, name: ch.name },
                          {
                            onSuccess: (room) => {
                              setSelectedRoomId(room.id)
                              setNote(`已添加 IPTV 频道「${room.name}」`)
                            },
                          },
                        )
                      }
                      className="shrink-0 rounded border border-line bg-app-surface-2 px-2 py-0.5 text-[10.5px] text-ink hover:border-line-strong"
                    >
                      + 添加
                    </button>
                  </div>
                ))}
              </div>
            )}
          </div>
        </DialogContent>
      </Dialog>
    </div>
  )
}
