import { useEffect, useMemo, useRef, useState } from 'react'
import Hls from 'hls.js'
import mpegts from 'mpegts.js'
import {
  Headphones,
  Loader2,
  MessageSquare,
  Radio,
  RefreshCw,
  SlidersHorizontal,
  TriangleAlert,
} from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { API_BASE, liveApi } from '@/lib/api'
import { VideoToolbar } from '@/components/ui/video-toolbar'
import { useVideoTools } from '@/hooks/useVideoTools'
import type { LiveDanmakuItem } from '@/types/live'

interface LivePlayerProps {
  /** 观看中的会话；为空表示当前房间没有打开的会话 */
  sid: string
  /** 会话是否处于可播放状态（live/reconnecting） */
  playable: boolean
  /** 实时弹幕列表，由 /ws/live 推送 */
  danmaku?: LiveDanmakuItem[]
  /** 最近一次起播失败原因（会话已退出，无活跃 sid 时展示） */
  failedReason?: string
  /** 多画面同屏模式下的紧凑样式 */
  compact?: boolean
  /** 用于截图/录屏文件命名 */
  title?: string
  /**
   * 同一 sid 内「换了一路流」的世代号：会话中换清晰度时后端会重开 ffmpeg，
   * 分片序号接着数但时间戳是重新起算的。世代号变了就重新挂一次 hls，
   * 让播放器直接贴到新的 live edge，而不是拿着旧时间轴硬追。
   */
  streamEpoch?: number
  /** 实时语音转写/翻译字幕（仅开启实时字幕时由外层轮询传入） */
  subtitle?: { text?: string; translated?: string } | null
  /** 外部受控静音（多画面 Solo 模式用） */
  muted?: boolean
  /** 源流协议（flv / hls）与是否录制中：纯观看 FLV 优先走直推秒开 */
  protocol?: string
  record?: boolean
}

interface DanmakuPrefs {
  blockedWords: string
  hideGifts: boolean
  fontSize: 12 | 14 | 16
  opacity: number
  halfScreen: boolean
}

const DEFAULT_DANMAKU_PREFS: DanmakuPrefs = {
  blockedWords: '',
  hideGifts: false,
  fontSize: 13 as 12 | 14 | 16,
  opacity: 0.9,
  halfScreen: false,
}

function loadDanmakuPrefs(): DanmakuPrefs {
  try {
    const raw = localStorage.getItem('mwb_live_danmaku_prefs')
    if (!raw) return DEFAULT_DANMAKU_PREFS
    return { ...DEFAULT_DANMAKU_PREFS, ...JSON.parse(raw) }
  } catch {
    return DEFAULT_DANMAKU_PREFS
  }
}

interface FloatingDanmaku {
  key: string
  text: string
  lane: number
  isGift: boolean
}

type Phase = 'idle' | 'connecting' | 'playing' | 'error'

/**
 * 页内播放器（docs/10 §9 P2）。
 *
 * 播放源是 `/api/live/hls/{sid}/index.m3u8`——**后端正在录的那份本地分片**，
 * 与平台协议无关（B站 FLV、快手 FLV 都一样能播），不需要额外的转封装进程。
 * 起播要等第一个分片切出来（约一个分片时长），这段时间是「起播中」而不是错误。
 */
export function LivePlayer({
  sid,
  playable,
  danmaku = [],
  failedReason = '',
  compact = false,
  title,
  streamEpoch = 0,
  subtitle = null,
  muted,
  protocol = '',
  record = false,
}: LivePlayerProps) {
  const { t } = useTranslation('live')
  const containerRef = useRef<HTMLDivElement | null>(null)
  const videoRef = useRef<HTMLVideoElement | null>(null)
  const tools = useVideoTools({
    videoRef,
    containerRef,
    title: title || 'live',
    resetKey: sid,
  })
  const [phase, setPhase] = useState<Phase>('idle')
  const [retryCount, setRetryCount] = useState(0)
  const [flvFallback, setFlvFallback] = useState(false)
  // 致命错误的真实种类（hls.js 的 type/details/HTTP 状态）。
  // 只显示「播放失败」等于把排查线索丢了：用户看到的是结论，日志里什么都没有。
  const [errorDetail, setErrorDetail] = useState('')
  const [danmakuOn, setDanmakuOn] = useState(true)
  const [audioOnly, setAudioOnly] = useState(false)
  const [danmakuSettingsOpen, setDanmakuSettingsOpen] = useState(false)
  const [danmakuPrefs, setDanmakuPrefs] = useState<DanmakuPrefs>(loadDanmakuPrefs)
  const [floating, setFloating] = useState<FloatingDanmaku[]>([])
  const seenSeqRef = useRef(0)
  const laneCursorRef = useRef(0)

  const updateDanmakuPrefs = (patch: Partial<DanmakuPrefs>) => {
    setDanmakuPrefs((prev) => {
      const next = { ...prev, ...patch }
      try {
        localStorage.setItem('mwb_live_danmaku_prefs', JSON.stringify(next))
      } catch {
        // ignore storage quota errors
      }
      return next
    })
  }

  useEffect(() => {
    const video = videoRef.current
    if (!video || muted === undefined) return
    video.muted = muted
  }, [muted, phase])

  useEffect(() => {
    seenSeqRef.current = 0
    setFloating([])
    setFlvFallback(false)
  }, [sid, streamEpoch])

  const blockedTokens = useMemo(
    () =>
      danmakuPrefs.blockedWords
        .split(/[,，\n]/)
        .map((w) => w.trim().toLowerCase())
        .filter(Boolean),
    [danmakuPrefs.blockedWords],
  )

  const chatDanmaku = useMemo(
    () =>
      danmaku.filter((item) => {
        if (item.type !== 'chat' && item.type !== 'gift') return false
        if (danmakuPrefs.hideGifts && item.type === 'gift') return false
        if (blockedTokens.length > 0) {
          const text = `${item.user} ${item.content}`.toLowerCase()
          if (blockedTokens.some((tok) => text.includes(tok))) return false
        }
        return true
      }),
    [danmaku, danmakuPrefs.hideGifts, blockedTokens],
  )

  useEffect(() => {
    if (!danmakuOn || phase !== 'playing' || chatDanmaku.length === 0) return
    const fresh = chatDanmaku.filter((item) => item.seq > seenSeqRef.current)
    if (fresh.length === 0) return
    seenSeqRef.current = fresh[fresh.length - 1].seq
    const batch: FloatingDanmaku[] = fresh.slice(-12).map((item) => {
      const lane = laneCursorRef.current % 6
      laneCursorRef.current += 1
      return {
        key: `${item.seq}-${item.id}`,
        text: item.type === 'gift' ? `${item.user} ${item.content}` : item.content,
        lane,
        isGift: item.type === 'gift',
      }
    })
    setFloating((prev) => [...prev, ...batch].slice(-36))
    const timer = window.setTimeout(() => {
      const keys = new Set(batch.map((b) => b.key))
      setFloating((prev) => prev.filter((item) => !keys.has(item.key)))
    }, 8500)
    return () => window.clearTimeout(timer)
  }, [chatDanmaku, danmakuOn, phase])

  useEffect(() => {
    const video = videoRef.current
    if (!video || !sid || !playable) {
      setPhase('idle')
      return
    }
    const useFlv = !record && protocol === 'flv' && !flvFallback && mpegts.isSupported()
    setPhase('connecting')
    setErrorDetail('')

    let disposed = false
    let hls: Hls | null = null
    let flvPlayer: mpegts.Player | null = null

    if (useFlv) {
      const flvUrl = new URL(`${API_BASE}/live/flv/${sid}`, window.location.origin).toString()
      try {
        flvPlayer = mpegts.createPlayer(
          { type: 'flv', isLive: true, url: flvUrl },
          {
            enableWorker: true,
            enableStashBuffer: false,
            lazyLoad: false,
            liveBufferLatencyChasing: true,
          },
        )
        flvPlayer.attachMediaElement(video)
        flvPlayer.on(mpegts.Events.MEDIA_INFO, () => {
          if (disposed) return
          setPhase('playing')
        })
        flvPlayer.on(mpegts.Events.ERROR, () => {
          if (disposed) return
          // FLV 直推失败时通知后端按需启动 HLS 切片，并无缝回退到 HLS 播放
          void liveApi.ensureHlsFallback(sid).catch(() => undefined)
          try {
            flvPlayer?.destroy()
          } catch {
            // ignore
          }
          flvPlayer = null
          setFlvFallback(true)
        })
        flvPlayer.load()
        void Promise.resolve(flvPlayer.play()).catch(() => undefined)
        return () => {
          disposed = true
          try {
            flvPlayer?.destroy()
          } catch {
            // ignore
          }
        }
      } catch {
        void liveApi.ensureHlsFallback(sid).catch(() => undefined)
        setFlvFallback(true)
      }
    }

    const url = `${API_BASE}/live/hls/${sid}/index.m3u8`

    if (Hls.isSupported()) {
      hls = new Hls({
        // 贴 live edge：落后超过 2 个分片就跳，直播观看不该从最旧的片段开始播
        liveSyncDurationCount: 2,
        // 起播要等第一片切出来（B站/抖音都要十几秒），这段时间的列表请求失败是
        // 常态：多给几次机会，别在「等首片」阶段就把播放器判死。
        manifestLoadingMaxRetry: 40,
        manifestLoadingRetryDelay: 1_000,
        manifestLoadingMaxRetryTimeout: 60_000,
        levelLoadingMaxRetry: 12,
        fragLoadingMaxRetry: 12,
      })
      hls.on(Hls.Events.MANIFEST_PARSED, () => {
        if (disposed) return
        setPhase('playing')
        void video.play().catch(() => undefined)
      })
      hls.on(Hls.Events.ERROR, (_event, data) => {
        if (disposed || !data.fatal) return
        if (data.type === Hls.ErrorTypes.MEDIA_ERROR) {
          // 解码器状态坏了可以原地恢复，不必重建播放器
          hls?.recoverMediaError()
          return
        }
        const status = data.response?.code
        setErrorDetail(
          [data.type, data.details, status ? `HTTP ${status}` : ''].filter(Boolean).join(' · '),
        )
        setPhase('error')
      })
      hls.loadSource(url)
      hls.attachMedia(video)
    } else if (video.canPlayType('application/vnd.apple.mpegurl')) {
      // Safari 原生支持 HLS，不必引入 MSE
      video.src = url
      const onPlaying = () => setPhase('playing')
      video.addEventListener('playing', onPlaying)
      return () => {
        disposed = true
        video.removeEventListener('playing', onPlaying)
        video.removeAttribute('src')
        video.load()
      }
    } else {
      setPhase('error')
    }

    return () => {
      disposed = true
      hls?.destroy()
    }
  }, [sid, playable, retryCount, streamEpoch, protocol, record, flvFallback])

  const isFlvDirect = !record && protocol === 'flv' && !flvFallback
  const placeholder =
    !sid
      ? failedReason || t('workbench.playerNoSession')
      : !playable
        ? t('workbench.playerPending')
        : phase === 'connecting'
          ? isFlvDirect
            ? t('workbench.playerWaitingFlv')
            : t('workbench.playerWaiting')
          : phase === 'error'
            ? t('workbench.playerError')
            : t('workbench.playerPlaying')

  return (
    <div
      ref={containerRef}
      className={
        'relative flex aspect-video w-full items-center justify-center overflow-hidden rounded-xl border border-line bg-neutral-950 ' +
        (compact ? 'max-h-[260px]' : 'max-h-[440px]')
      }
    >
      <style>{`
        @keyframes mwb-danmaku-fly {
          from { transform: translateX(0); }
          to { transform: translateX(calc(-100% - 100vw)); }
        }
      `}</style>
      <video
        ref={videoRef}
        muted={muted ?? true}
        playsInline
        autoPlay
        controls={phase === 'playing' && !audioOnly}
        controlsList="nofullscreen"
        className={
          'h-full w-full object-contain ' +
          (phase === 'playing' && !audioOnly ? 'block ' : 'hidden ') +
          (tools.mirrored ? 'scale-x-[-1]' : '')
        }
      />
      {phase === 'playing' && audioOnly && (
        <div className="flex flex-col items-center justify-center gap-2 text-center text-white/80">
          <Headphones className="h-8 w-8 text-info" />
          <div className="text-[12px] font-medium">纯音频省流模式播放中</div>
          <div className="text-[10.5px] text-white/50">视频画面已隐藏，点击右上角耳机图标恢复画面</div>
        </div>
      )}
      {phase === 'playing' && !audioOnly && danmakuOn && floating.length > 0 && (
        <div
          className={
            'pointer-events-none absolute inset-x-0 top-2 overflow-hidden ' +
            (danmakuPrefs.halfScreen ? 'bottom-1/2' : 'bottom-12')
          }
          style={{ opacity: danmakuPrefs.opacity }}
        >
          {floating.map((item) => (
            <div
              key={item.key}
              style={{
                top: `${8 + item.lane * 26}px`,
                left: '100%',
                fontSize: `${danmakuPrefs.fontSize}px`,
                animation: 'mwb-danmaku-fly 8s linear forwards',
                textShadow: '0 1px 3px rgba(0,0,0,0.95)',
              }}
              className={
                'absolute whitespace-nowrap font-medium ' +
                (item.isGift ? 'text-amber-300' : 'text-white')
              }
            >
              {item.text}
            </div>
          ))}
        </div>
      )}
      {phase === 'playing' && subtitle && (subtitle.text || subtitle.translated) && (
        <div className="pointer-events-none absolute inset-x-4 bottom-10 z-10 flex flex-col items-center gap-0.5 text-center">
          {subtitle.text && (
            <div className="max-w-[90%] rounded bg-black/70 px-2.5 py-1 text-[12px] font-medium text-white shadow">
              {subtitle.text}
            </div>
          )}
          {subtitle.translated && (
            <div className="max-w-[90%] rounded bg-black/70 px-2.5 py-0.5 text-[11px] text-amber-200 shadow">
              {subtitle.translated}
            </div>
          )}
        </div>
      )}
      {phase === 'playing' && (
        <div className="absolute right-3 top-2.5 z-10 flex items-center gap-1.5">
          <VideoToolbar
            mirrored={tools.mirrored}
            playbackRate={tools.playbackRate}
            isRecording={tools.isRecording}
            recordSeconds={tools.recordSeconds}
            pipActive={tools.pipActive}
            onScreenshot={tools.takeScreenshot}
            onToggleRecord={tools.toggleRecording}
            onToggleMirror={tools.toggleMirror}
            onTogglePip={() => void tools.togglePip()}
            onToggleFullscreen={() => void tools.toggleFullscreen()}
            compact={compact}
          />
          <button
            type="button"
            onClick={() => setAudioOnly((v) => !v)}
            className={
              'flex items-center gap-1 rounded-lg px-2 py-1.5 text-[11px] backdrop-blur-sm transition-colors ' +
              (audioOnly
                ? 'bg-info/80 text-white hover:bg-info'
                : 'bg-black/45 text-white/75 hover:bg-black/70')
            }
            title="纯音频省流模式"
          >
            <Headphones className="h-3.5 w-3.5" />
            {!compact && <span>{audioOnly ? '音频中' : '纯音频'}</span>}
          </button>
          <button
            type="button"
            onClick={() => setDanmakuOn((v) => !v)}
            className={
              'flex items-center gap-1 rounded-lg px-2 py-1.5 text-[11px] backdrop-blur-sm transition-colors ' +
              (danmakuOn
                ? 'bg-black/60 text-white hover:bg-black/80'
                : 'bg-black/45 text-white/50 hover:bg-black/70')
            }
            title={t('workbench.danmakuTitle')}
          >
            <MessageSquare className="h-3.5 w-3.5" />
            {!compact && <span>{danmakuOn ? '弹幕 开' : '弹幕 关'}</span>}
          </button>
          {!compact && (
            <button
              type="button"
              onClick={() => setDanmakuSettingsOpen((v) => !v)}
              className="flex items-center rounded-lg bg-black/50 p-1.5 text-white/80 backdrop-blur-sm hover:bg-black/75"
              title="弹幕过滤与样式设置"
            >
              <SlidersHorizontal className="h-3.5 w-3.5" />
            </button>
          )}
        </div>
      )}
      {phase === 'playing' && danmakuSettingsOpen && !compact && (
        <div className="absolute right-3 top-12 z-20 w-[230px] space-y-2 rounded-xl border border-white/15 bg-neutral-900/95 p-3 text-[11px] text-white shadow-lg backdrop-blur">
          <div className="flex items-center justify-between font-semibold">
            <span>弹幕过滤与样式</span>
            <button
              type="button"
              onClick={() => setDanmakuSettingsOpen(false)}
              className="text-white/50 hover:text-white"
            >
              关闭
            </button>
          </div>
          <label className="block space-y-1">
            <span className="text-white/70">屏蔽关键词（逗号分隔）</span>
            <input
              value={danmakuPrefs.blockedWords}
              onChange={(e) => updateDanmakuPrefs({ blockedWords: e.target.value })}
              placeholder="如：抽奖, 刷屏"
              className="h-7 w-full rounded border border-white/15 bg-black/40 px-2 text-[11px] text-white outline-none placeholder:text-white/35"
            />
          </label>
          <label className="flex cursor-pointer items-center justify-between">
            <span className="text-white/80">屏蔽礼物消息</span>
            <input
              type="checkbox"
              checked={danmakuPrefs.hideGifts}
              onChange={(e) => updateDanmakuPrefs({ hideGifts: e.target.checked })}
              className="accent-info"
            />
          </label>
          <label className="flex cursor-pointer items-center justify-between">
            <span className="text-white/80">仅上半屏（防挡字幕）</span>
            <input
              type="checkbox"
              checked={danmakuPrefs.halfScreen}
              onChange={(e) => updateDanmakuPrefs({ halfScreen: e.target.checked })}
              className="accent-info"
            />
          </label>
          <div className="flex items-center justify-between">
            <span className="text-white/80">字号</span>
            <div className="flex gap-1">
              {([12, 14, 16] as const).map((sz) => (
                <button
                  key={sz}
                  type="button"
                  onClick={() => updateDanmakuPrefs({ fontSize: sz })}
                  className={
                    'rounded px-1.5 py-0.5 text-[10px] ' +
                    (danmakuPrefs.fontSize === sz
                      ? 'bg-white text-black'
                      : 'bg-white/10 text-white/70')
                  }
                >
                  {sz}
                </button>
              ))}
            </div>
          </div>
          <div className="flex items-center gap-2">
            <span className="text-white/80">透明度</span>
            <input
              type="range"
              min={0.4}
              max={1.0}
              step={0.1}
              value={danmakuPrefs.opacity}
              onChange={(e) => updateDanmakuPrefs({ opacity: Number(e.target.value) })}
              className="h-1 flex-1 accent-white"
            />
          </div>
        </div>
      )}
      {phase !== 'playing' && (
        <div className="absolute inset-0 flex flex-col items-center justify-center gap-2 p-4 text-center">
          {phase === 'error' || (!sid && failedReason) ? (
            <TriangleAlert className="h-7 w-7 text-warn" />
          ) : sid && (!playable || phase === 'connecting') ? (
            <Loader2 className="h-7 w-7 animate-spin text-white/80" />
          ) : (
            <Radio className="h-7 w-7 text-ink-faint" />
          )}
          <div className="max-w-[360px] text-[12px] text-white/80">{placeholder}</div>
          {sid && phase !== 'error' && (!playable || phase === 'connecting') && (
            <div className="text-[10.5px] text-white/40">
              {isFlvDirect
                ? t('workbench.playerWaitHintFlv')
                : !record && !flvFallback && !protocol
                  ? t('workbench.playerWaitHintResolving')
                  : t('workbench.playerWaitHint')}
            </div>
          )}
          {phase === 'error' && (
            <>
              <div className="text-[10.5px] text-white/40">{t('workbench.playerErrorHint')}</div>
              {errorDetail && (
                <div className="max-w-[360px] break-all font-mono text-[10px] text-white/35">
                  {errorDetail}
                </div>
              )}
              <button
                type="button"
                onClick={() => setRetryCount((n) => n + 1)}
                className="mt-1 flex items-center gap-1 rounded-md border border-white/20 bg-white/10 px-2.5 py-1 text-[11px] text-white/90 hover:bg-white/20"
              >
                <RefreshCw className="h-3 w-3" />
                {t('common.retry', { defaultValue: '重试' })}
              </button>
            </>
          )}
        </div>
      )}
    </div>
  )
}
