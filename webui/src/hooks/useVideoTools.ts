import { useCallback, useEffect, useRef, useState, type RefObject } from 'react'
import { toast } from 'sonner'

export const PLAYBACK_RATES = [0.75, 1, 1.25, 1.5, 2] as const

const MIME_CANDIDATES = [
  'video/webm;codecs=vp9,opus',
  'video/webm;codecs=vp8,opus',
  'video/webm',
  'video/mp4',
]

export function pickSupportedMimeType(
  isTypeSupported?: (mime: string) => boolean,
): string {
  const check =
    isTypeSupported ??
    (typeof MediaRecorder !== 'undefined' && typeof MediaRecorder.isTypeSupported === 'function'
      ? (m: string) => MediaRecorder.isTypeSupported(m)
      : null)
  if (!check) return ''
  for (const mime of MIME_CANDIDATES) {
    if (check(mime)) return mime
  }
  return ''
}

export function formatRecordDuration(totalSeconds: number): string {
  const s = Math.max(0, Math.floor(totalSeconds))
  const m = Math.floor(s / 60)
  const r = s % 60
  return `${String(m).padStart(2, '0')}:${String(r).padStart(2, '0')}`
}

export function buildCaptureFilename(
  title: string | undefined,
  kind: 'shot' | 'clip',
  ext: string,
  now: Date = new Date(),
): string {
  const safe = (title || 'video')
    .trim()
    .replace(/[\\/:*?"<>|\s]+/g, '_')
    .replace(/^_+|_+$/g, '')
    .slice(0, 48)
  const pad = (n: number) => String(n).padStart(2, '0')
  const stamp = `${now.getFullYear()}${pad(now.getMonth() + 1)}${pad(now.getDate())}_${pad(
    now.getHours(),
  )}${pad(now.getMinutes())}${pad(now.getSeconds())}`
  return `${safe || 'video'}_${kind}_${stamp}.${ext}`
}

function triggerBlobDownload(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = filename
  document.body.appendChild(a)
  a.click()
  a.remove()
  window.setTimeout(() => URL.revokeObjectURL(url), 1_500)
}

interface UseVideoToolsOptions {
  videoRef: RefObject<HTMLVideoElement | null>
  containerRef?: RefObject<HTMLElement | null>
  title?: string
  resetKey?: string
}

export function useVideoTools({
  videoRef,
  containerRef,
  title,
  resetKey,
}: UseVideoToolsOptions) {
  const [mirrored, setMirrored] = useState(false)
  const [playbackRate, setPlaybackRate] = useState<number>(1)
  const [isRecording, setIsRecording] = useState(false)
  const [recordSeconds, setRecordSeconds] = useState(0)
  const [pipActive, setPipActive] = useState(false)

  const recorderRef = useRef<MediaRecorder | null>(null)
  const chunksRef = useRef<BlobPart[]>([])
  const timerRef = useRef<number | null>(null)

  const stopRecording = useCallback(() => {
    if (timerRef.current !== null) {
      window.clearInterval(timerRef.current)
      timerRef.current = null
    }
    const rec = recorderRef.current
    if (rec && rec.state !== 'inactive') {
      rec.stop()
    }
    recorderRef.current = null
    setIsRecording(false)
    setRecordSeconds(0)
  }, [])

  useEffect(() => {
    stopRecording()
  }, [resetKey, stopRecording])

  useEffect(() => {
    return () => {
      if (timerRef.current !== null) {
        window.clearInterval(timerRef.current)
      }
      const rec = recorderRef.current
      if (rec && rec.state !== 'inactive') {
        rec.stop()
      }
    }
  }, [])

  useEffect(() => {
    const video = videoRef.current
    if (!video) return
    const onEnter = () => setPipActive(true)
    const onLeave = () => setPipActive(false)
    video.addEventListener('enterpictureinpicture', onEnter)
    video.addEventListener('leavepictureinpicture', onLeave)
    return () => {
      video.removeEventListener('enterpictureinpicture', onEnter)
      video.removeEventListener('leavepictureinpicture', onLeave)
    }
  }, [videoRef])

  const takeScreenshot = useCallback(() => {
    const video = videoRef.current
    if (!video || video.videoWidth <= 0 || video.videoHeight <= 0) {
      toast.error('当前没有可截取的画面')
      return
    }
    const canvas = document.createElement('canvas')
    canvas.width = video.videoWidth
    canvas.height = video.videoHeight
    const ctx = canvas.getContext('2d')
    if (!ctx) return
    if (mirrored) {
      ctx.translate(canvas.width, 0)
      ctx.scale(-1, 1)
    }
    try {
      ctx.drawImage(video, 0, 0, canvas.width, canvas.height)
      canvas.toBlob((blob) => {
        if (!blob) {
          toast.error('截图生成失败')
          return
        }
        triggerBlobDownload(blob, buildCaptureFilename(title, 'shot', 'png'))
        toast.success('截图已保存')
      }, 'image/png')
    } catch {
      toast.error('该视频流受跨域限制，无法截图')
    }
  }, [mirrored, title, videoRef])

  const toggleRecording = useCallback(() => {
    if (isRecording) {
      stopRecording()
      return
    }
    const video = videoRef.current
    if (!video || video.readyState < 2) {
      toast.error('请等待视频开始播放后再录屏')
      return
    }
    const captureFn =
      (video as HTMLVideoElement & { captureStream?: () => MediaStream }).captureStream ??
      (video as HTMLVideoElement & { mozCaptureStream?: () => MediaStream }).mozCaptureStream
    if (typeof captureFn !== 'function' || typeof MediaRecorder === 'undefined') {
      toast.error('当前浏览器环境不支持视频流录屏')
      return
    }
    try {
      const stream = captureFn.call(video)
      const mimeType = pickSupportedMimeType()
      const recorder = mimeType
        ? new MediaRecorder(stream, { mimeType })
        : new MediaRecorder(stream)
      chunksRef.current = []
      recorder.ondataavailable = (ev) => {
        if (ev.data && ev.data.size > 0) {
          chunksRef.current.push(ev.data)
        }
      }
      recorder.onstop = () => {
        const chunks = chunksRef.current
        chunksRef.current = []
        if (chunks.length === 0) return
        const actualMime = recorder.mimeType || mimeType || 'video/webm'
        const ext = actualMime.includes('mp4') ? 'mp4' : 'webm'
        const blob = new Blob(chunks, { type: actualMime })
        triggerBlobDownload(blob, buildCaptureFilename(title, 'clip', ext))
        toast.success('录屏片段已保存')
      }
      recorder.start(1_000)
      recorderRef.current = recorder
      setIsRecording(true)
      setRecordSeconds(0)
      timerRef.current = window.setInterval(() => {
        setRecordSeconds((s) => s + 1)
      }, 1_000)
    } catch {
      toast.error('启动录屏失败')
    }
  }, [isRecording, stopRecording, title, videoRef])

  const cycleRate = useCallback(() => {
    const video = videoRef.current
    if (!video) return
    const idx = PLAYBACK_RATES.indexOf(playbackRate as (typeof PLAYBACK_RATES)[number])
    const next = PLAYBACK_RATES[(idx + 1) % PLAYBACK_RATES.length]
    video.playbackRate = next
    setPlaybackRate(next)
  }, [playbackRate, videoRef])

  const toggleMirror = useCallback(() => {
    setMirrored((m) => !m)
  }, [])

  const togglePip = useCallback(async () => {
    const video = videoRef.current
    if (!video || !document.pictureInPictureEnabled) {
      toast.error('当前环境不支持画中画')
      return
    }
    try {
      if (document.pictureInPictureElement === video) {
        await document.exitPictureInPicture()
      } else {
        await video.requestPictureInPicture()
      }
    } catch {
      toast.error('切换画中画失败')
    }
  }, [videoRef])

  const toggleFullscreen = useCallback(async () => {
    const target = containerRef?.current ?? videoRef.current
    if (!target) return
    try {
      if (document.fullscreenElement) {
        await document.exitFullscreen()
      } else {
        await target.requestFullscreen()
      }
    } catch {
      // ignore fullscreen rejection
    }
  }, [containerRef, videoRef])

  return {
    mirrored,
    playbackRate,
    isRecording,
    recordSeconds,
    pipActive,
    takeScreenshot,
    toggleRecording,
    cycleRate,
    toggleMirror,
    togglePip,
    toggleFullscreen,
  }
}
