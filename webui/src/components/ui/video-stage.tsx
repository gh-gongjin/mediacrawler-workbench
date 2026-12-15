import { useRef, type ReactNode } from 'react'
import * as DialogPrimitive from '@radix-ui/react-dialog'
import { Minimize2 } from 'lucide-react'
import type { SubtitleTrack } from '@/lib/subtitles'
import { SubtitlePositionSelect } from '@/components/ui/subtitle-position-select'
import { VideoProgressBar } from '@/components/ui/video-progress-bar'
import { VideoToolbar } from '@/components/ui/video-toolbar'
import { useVideoTools } from '@/hooks/useVideoTools'

interface VideoStageProps {
  src: string
  title?: string
  poster?: string
  /** 标题左侧的附加徽标，例如下载库里的清晰度标签。 */
  badge?: ReactNode
  /** 打开前的播放进度（秒），全屏后从原处续播，不用从头看起。 */
  startTime?: number
  /** 字幕轨（WebVTT blob），全屏后原样带上。 */
  tracks?: SubtitleTrack[]
  exitLabel?: string
  onClose: () => void
}

/**
 * 全屏视频播放层。
 *
 * 必须走 Portal 挂到 body：调用方多半在 Dialog 里，而 `DialogContent` 带 transform，
 * 里面写 `fixed inset-0` 会以抽屉为包含块，全屏只能在抽屉范围内撑满。
 *
 * 用嵌套 Radix Dialog 而不是自绘浮层，是为了让 ESC 只关这一层：Radix 按图层栈分发
 * ESC，不会连带关掉下面的抽屉；顺带拿到焦点圈定与滚动锁计数。
 */
export function VideoStage({
  src,
  title,
  poster,
  badge,
  startTime = 0,
  tracks = [],
  exitLabel = '退出全屏',
  onClose,
}: VideoStageProps) {
  const videoRef = useRef<HTMLVideoElement | null>(null)
  const tools = useVideoTools({ videoRef, title, resetKey: src })

  return (
    <DialogPrimitive.Root
      open
      onOpenChange={(next) => {
        if (!next) onClose()
      }}
    >
      <DialogPrimitive.Portal>
        <DialogPrimitive.Overlay className="fixed inset-0 z-[9998] bg-black/95 backdrop-blur-md data-[state=open]:animate-in data-[state=closed]:animate-out data-[state=closed]:fade-out-0 data-[state=open]:fade-in-0" />
        <DialogPrimitive.Content
          className="fixed inset-0 z-[9999] flex flex-col bg-black/95 outline-none data-[state=open]:animate-in data-[state=closed]:animate-out data-[state=closed]:fade-out-0 data-[state=open]:fade-in-0"
          // 不抢焦点，交给视频控件，方向键与空格仍能直接操作播放器
          onOpenAutoFocus={(event) => event.preventDefault()}
        >
          <DialogPrimitive.Title className="sr-only">{title || '视频'}</DialogPrimitive.Title>
          <DialogPrimitive.Description className="sr-only">
            ESC 或双击画面退出全屏
          </DialogPrimitive.Description>

          <div className="flex shrink-0 items-center justify-between gap-3 border-b border-white/10 bg-black/80 px-5 py-3 text-white">
            <div className="flex min-w-0 items-center gap-2.5">
              {badge}
              <span className="truncate text-[13.5px] font-semibold">{title}</span>
            </div>
            <div className="flex shrink-0 items-center gap-2">
              <VideoToolbar
                mirrored={tools.mirrored}
                playbackRate={tools.playbackRate}
                isRecording={tools.isRecording}
                recordSeconds={tools.recordSeconds}
                pipActive={tools.pipActive}
                onScreenshot={tools.takeScreenshot}
                onToggleRecord={tools.toggleRecording}
                onCycleRate={tools.cycleRate}
                onToggleMirror={tools.toggleMirror}
                onTogglePip={() => void tools.togglePip()}
                allowRate
              />
              {tracks.length > 0 && <SubtitlePositionSelect compact />}
              <button
                type="button"
                onClick={onClose}
                className="flex shrink-0 items-center gap-1.5 rounded-lg border border-white/20 bg-white/10 px-3 py-1.5 text-[12px] font-medium text-white transition hover:bg-white/20"
              >
                <Minimize2 className="h-3.5 w-3.5" />
                <span>{exitLabel}</span>
              </button>
            </div>
          </div>

          <div className="relative flex min-h-0 flex-1 items-center justify-center bg-black">
            <video
              ref={videoRef}
              src={src}
              poster={poster}
              controls
              controlsList="nofullscreen"
              autoPlay
              playsInline
              onLoadedMetadata={() => {
                if (startTime > 0 && videoRef.current) {
                  videoRef.current.currentTime = startTime
                }
              }}
              onDoubleClick={onClose}
              className={
                'h-full w-full bg-black object-contain ' +
                (tools.mirrored ? 'scale-x-[-1]' : '')
              }
            >
              {tracks.map((track) => (
                <track
                  key={track.key}
                  kind="subtitles"
                  src={track.src}
                  srcLang={track.lang}
                  label={track.label}
                  default={track.default}
                />
              ))}
            </video>
          </div>
          <div className="shrink-0 border-t border-white/10 bg-black/90 px-5 py-2.5">
            <VideoProgressBar videoRef={videoRef} srcKey={src} variant="dark" />
          </div>
        </DialogPrimitive.Content>
      </DialogPrimitive.Portal>
    </DialogPrimitive.Root>
  )
}
