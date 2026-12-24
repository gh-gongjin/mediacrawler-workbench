import { useEffect, useRef, useState } from 'react'
import Hls from 'hls.js'
import { Download, Headphones, Loader2, Repeat, Subtitles, Video } from 'lucide-react'
import { toast } from 'sonner'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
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
import { getApiErrorMessage } from '@/lib/apiError'
import {
  galleryApi,
  proxySourceHlsUrl,
  proxySourceImageUrl,
  proxySourceMediaUrl,
  sourcePluginsApi,
} from '@/lib/workbenchExtensionsApi'
import { cn } from '@/lib/utils'

export interface MediaStreamOption {
  label: string
  url: string
  kind?: string
  headers?: Record<string, string>
}

export interface MediaEpisodeOption {
  id: string
  title: string
  url?: string
}

interface PrivateMediaPlayerDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  title: string
  cover?: string
  mode: 'video' | 'audio'
  streams: MediaStreamOption[]
  episodes?: MediaEpisodeOption[]
  sourceId?: string
  itemId?: string
  incognito?: boolean
  localMediaPath?: string
  onOfflineSaved?: () => void
}

const SPEED_OPTIONS = ['0.5', '0.75', '1', '1.25', '1.5', '2']

export function PrivateMediaPlayerDialog({
  open,
  onOpenChange,
  title,
  cover,
  mode,
  streams,
  episodes = [],
  sourceId,
  itemId,
  incognito = false,
  localMediaPath,
  onOfflineSaved,
}: PrivateMediaPlayerDialogProps) {
  const [videoEl, setVideoEl] = useState<HTMLVideoElement | null>(null)
  const [audioEl, setAudioEl] = useState<HTMLAudioElement | null>(null)
  const [activeStreams, setActiveStreams] = useState<MediaStreamOption[]>(streams)
  const [selectedStreamUrl, setSelectedStreamUrl] = useState<string>(streams[0]?.url || '')
  const [activeEpisodeIdx, setActiveEpisodeIdx] = useState(0)
  const [resolvingEp, setResolvingEp] = useState(false)
  const [downloadingMedia, setDownloadingMedia] = useState(false)
  const [generatingSub, setGeneratingSub] = useState(false)
  const [playbackError, setPlaybackError] = useState<string | null>(null)
  const [speed, setSpeed] = useState('1')
  const speedRef = useRef(speed)
  speedRef.current = speed
  const [loop, setLoop] = useState(mode === 'audio')

  const mediaEl = mode === 'video' ? videoEl : audioEl

  useEffect(() => {
    setActiveStreams(streams)
    setSelectedStreamUrl(streams[0]?.url || '')
    setActiveEpisodeIdx(0)
    setLoop(mode === 'audio')
    setPlaybackError(null)
  }, [streams, mode, open])

  // Attach HLS or native source once the Radix Dialog portal mounts the <video>/<audio> element
  useEffect(() => {
    if (!open || !selectedStreamUrl || !mediaEl) return
    setPlaybackError(null)

    let hls: Hls | null = null
    const lowerUrl = selectedStreamUrl.toLowerCase()
    const activeStreamObj = activeStreams.find((s) => s.url === selectedStreamUrl)
    const isHls =
      activeStreamObj?.kind === 'hls' || lowerUrl.includes('.m3u8') || lowerUrl.includes('/hls/')
    if (mode === 'video' && isHls && Hls.isSupported()) {
      hls = new Hls({
        enableWorker: true,
        lowLatencyMode: false,
      })
      hls.on(Hls.Events.MANIFEST_PARSED, () => {
        mediaEl.playbackRate = Number(speedRef.current) || 1
        void mediaEl.play().catch(() => {})
      })
      hls.on(Hls.Events.ERROR, (_evt, data) => {
        if (data.fatal) {
          const detail = data.details || data.type || 'HLS 播放失败'
          setPlaybackError(`视频流加载失败：${detail}`)
          hls?.destroy()
        }
      })
      hls.loadSource(
        sourceId
          ? proxySourceHlsUrl(sourceId, selectedStreamUrl, activeStreamObj?.headers)
          : selectedStreamUrl,
      )
      hls.attachMedia(mediaEl)
    } else {
      mediaEl.src =
        sourceId && /^https?:\/\//i.test(selectedStreamUrl)
          ? proxySourceMediaUrl(sourceId, selectedStreamUrl, activeStreamObj?.headers)
          : selectedStreamUrl
      mediaEl.load()
      void mediaEl.play().catch(() => {})
    }
    mediaEl.playbackRate = Number(speedRef.current) || 1

    return () => {
      if (hls) {
        hls.destroy()
      }
    }
  }, [open, selectedStreamUrl, mode, sourceId, activeStreams, mediaEl])

  useEffect(() => {
    if (mediaEl) {
      mediaEl.playbackRate = Number(speed) || 1
    }
  }, [speed, mediaEl])

  const handleSelectEpisode = async (idx: number, ep: MediaEpisodeOption) => {
    setActiveEpisodeIdx(idx)
    if (!incognito && sourceId && itemId) {
      void galleryApi
        .saveProgress(`${sourceId}:${itemId}`, {
          page: idx,
          total_pages: episodes.length,
          mode: 'single',
        })
        .catch(() => {})
    }
    if (ep.url) {
      setActiveStreams([{ label: ep.title, url: ep.url }])
      setSelectedStreamUrl(ep.url)
      return
    }
    if (!sourceId) return
    setResolvingEp(true)
    try {
      const res = (await sourcePluginsApi.invoke(sourceId, 'media', {
        id: itemId || ep.id,
        episodeId: ep.id,
        chapterId: ep.id,
      })) as { url?: string; streams?: MediaStreamOption[] } | null
      const nextStreams = Array.isArray(res?.streams) && res.streams.length
        ? res.streams
        : res?.url
          ? [{ label: ep.title, url: res.url }]
          : []
      if (!nextStreams.length) {
        toast.info('该分集未返回可播放流地址')
        return
      }
      setActiveStreams(nextStreams)
      setSelectedStreamUrl(nextStreams[0].url)
    } catch (err) {
      toast.error(getApiErrorMessage(err))
    } finally {
      setResolvingEp(false)
    }
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-3xl border-line bg-app-surface text-ink">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2 text-[15px]">
            {mode === 'audio' ? (
              <Headphones className="h-4 w-4 text-ink-muted" />
            ) : (
              <Video className="h-4 w-4 text-ink-muted" />
            )}
            <span className="truncate">{title}</span>
          </DialogTitle>
          <DialogDescription className="text-[12px] text-ink-muted">
            {mode === 'audio' ? '音声 (ASMR) 播放器 · 支持倍速与单曲循环' : '视频播放器 · 支持 HLS (.m3u8) / MP4、倍速与选集切换'}
          </DialogDescription>
        </DialogHeader>

        <div className="space-y-3">
          {mode === 'video' ? (
            <div className="overflow-hidden rounded-md border border-line bg-black">
              {selectedStreamUrl ? (
                <video
                  ref={setVideoEl}
                  controls
                  autoPlay
                  playsInline
                  onError={() => setPlaybackError('视频加载或解码失败，请尝试切换线路或确认代理连通')}
                  className="max-h-[52vh] w-full bg-black"
                />
              ) : (
                <div className="flex h-56 items-center justify-center text-[12px] text-white/60">
                  {episodes.length ? '请在下方选择分集开始播放' : '暂无可用视频流地址'}
                </div>
              )}
              {playbackError && (
                <div className="border-t border-line bg-bad-soft px-3 py-1.5 text-[11.5px] text-bad">
                  {playbackError}
                </div>
              )}
            </div>
          ) : (
            <div className="flex flex-col items-center gap-3 rounded-md border border-line bg-app-surface-2 p-4 sm:flex-row">
              {cover && (
                <img
                  src={sourceId ? proxySourceImageUrl(sourceId, cover) : cover}
                  alt={title}
                  referrerPolicy="no-referrer"
                  className="h-24 w-24 shrink-0 rounded-md border border-line object-cover"
                />
              )}
              <div className="min-w-0 flex-1 space-y-2">
                <div className="truncate text-[13px] font-medium text-ink">
                  {episodes[activeEpisodeIdx]?.title || title}
                </div>
                {selectedStreamUrl ? (
                  <audio
                    ref={setAudioEl}
                    controls
                    autoPlay
                    loop={loop}
                    onError={() => setPlaybackError('音频加载失败，请确认代理连通或稍后重试')}
                    className="w-full"
                  />
                ) : (
                  <div className="text-[12px] text-ink-muted">暂无可用音频流地址</div>
                )}
                {playbackError && (
                  <div className="text-[11.5px] text-bad">{playbackError}</div>
                )}
              </div>
            </div>
          )}

          <div className="flex flex-wrap items-center gap-2 rounded-md border border-line bg-app-surface-2 p-2.5 text-[12px]">
            <span className="text-ink-muted">倍速</span>
            <Select value={speed} onValueChange={setSpeed}>
              <SelectTrigger className="h-8 w-[90px] bg-app-surface text-[12px]">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {SPEED_OPTIONS.map((sp) => (
                  <SelectItem key={sp} value={sp} className="text-[12px]">
                    {sp}x
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>

            {activeStreams.length > 1 && (
              <>
                <span className="ml-2 text-ink-muted">线路</span>
                <Select value={selectedStreamUrl} onValueChange={setSelectedStreamUrl}>
                  <SelectTrigger className="h-8 w-[160px] bg-app-surface text-[12px]">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {activeStreams.map((s) => (
                      <SelectItem key={s.url} value={s.url} className="text-[12px]">
                        {s.label}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </>
            )}

            {mode === 'audio' && (
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={() => setLoop((v) => !v)}
                className={cn('h-8', loop && 'border-warn/40 bg-warn-soft text-warn')}
              >
                <Repeat className="mr-1.5 h-3.5 w-3.5" />
                {loop ? '循环：开' : '循环：关'}
              </Button>
            )}

            <div className="ml-auto flex items-center gap-2">
              {selectedStreamUrl && /^https?:\/\//i.test(selectedStreamUrl) && (
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  disabled={downloadingMedia}
                  onClick={async () => {
                    setDownloadingMedia(true)
                    try {
                      const activeStreamObj = activeStreams.find((s) => s.url === selectedStreamUrl)
                      await galleryApi.enqueueTask({
                        kind: mode,
                        item_key: `${sourceId || 'media'}:${itemId || Date.now()}`,
                        title: episodes[activeEpisodeIdx]?.title || title,
                        media_url: selectedStreamUrl,
                        source_id: sourceId,
                        item_id: itemId,
                        stream_headers: activeStreamObj?.headers,
                      })
                      toast.success('已加入离线缓存任务队列，可在「缓存任务」查看进度')
                      onOfflineSaved?.()
                    } catch (err) {
                      toast.error(getApiErrorMessage(err))
                    } finally {
                      setDownloadingMedia(false)
                    }
                  }}
                  className="h-8 bg-app-surface"
                >
                  {downloadingMedia ? (
                    <Loader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" />
                  ) : (
                    <Download className="mr-1.5 h-3.5 w-3.5" />
                  )}
                  离线下载
                </Button>
              )}
              {localMediaPath && (
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  disabled={generatingSub}
                  onClick={async () => {
                    setGeneratingSub(true)
                    try {
                      await galleryApi.generateSubtitleForPath(localMediaPath)
                      toast.success('已提交本地 Whisper 中文字幕生成任务')
                    } catch (err) {
                      toast.error(getApiErrorMessage(err))
                    } finally {
                      setGeneratingSub(false)
                    }
                  }}
                  className="h-8 bg-app-surface"
                >
                  {generatingSub ? (
                    <Loader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" />
                  ) : (
                    <Subtitles className="mr-1.5 h-3.5 w-3.5" />
                  )}
                  生成中文字幕
                </Button>
              )}
            </div>
          </div>

          {episodes.length > 0 && (
            <div className="rounded-md border border-line bg-app-surface-2 p-3">
              <div className="mb-2 flex items-center justify-between text-[12px] font-medium text-ink">
                <span>选集 / 音轨列表 ({episodes.length})</span>
                {resolvingEp && <Loader2 className="h-3.5 w-3.5 animate-spin text-ink-muted" />}
              </div>
              <div className="grid max-h-40 grid-cols-2 gap-1.5 overflow-y-auto sm:grid-cols-3">
                {episodes.map((ep, idx) => (
                  <button
                    key={`${ep.id}-${idx}`}
                    type="button"
                    onClick={() => void handleSelectEpisode(idx, ep)}
                    className={cn(
                      'truncate rounded px-2.5 py-1.5 text-left text-[11.5px] transition-colors',
                      activeEpisodeIdx === idx
                        ? 'bg-ink text-app-surface font-medium'
                        : 'border border-line bg-app-surface text-ink-secondary hover:text-ink',
                    )}
                  >
                    {ep.title}
                  </button>
                ))}
              </div>
            </div>
          )}
        </div>
      </DialogContent>
    </Dialog>
  )
}
