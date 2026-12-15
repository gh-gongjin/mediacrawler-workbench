import {
  Camera,
  Circle,
  FlipHorizontal2,
  Maximize,
  PictureInPicture2,
  Square,
} from 'lucide-react'
import { formatRecordDuration } from '@/hooks/useVideoTools'

interface VideoToolbarProps {
  mirrored: boolean
  playbackRate: number
  isRecording: boolean
  recordSeconds: number
  pipActive: boolean
  onScreenshot: () => void
  onToggleRecord: () => void
  onCycleRate?: () => void
  onToggleMirror: () => void
  onTogglePip: () => void
  onToggleFullscreen?: () => void
  allowRate?: boolean
  compact?: boolean
}

export function VideoToolbar({
  mirrored,
  playbackRate,
  isRecording,
  recordSeconds,
  pipActive,
  onScreenshot,
  onToggleRecord,
  onCycleRate,
  onToggleMirror,
  onTogglePip,
  onToggleFullscreen,
  allowRate = false,
  compact = false,
}: VideoToolbarProps) {
  const btnCls =
    'flex items-center gap-1 rounded-md px-2 py-1 text-[11px] text-white/90 transition-colors hover:bg-white/20'

  return (
    <div className="flex items-center gap-1 rounded-lg bg-black/60 p-1 backdrop-blur-sm">
      <button
        type="button"
        onClick={onScreenshot}
        className={btnCls}
        title="截图（保存当前帧 PNG）"
      >
        <Camera className="h-3.5 w-3.5" />
        {!compact && <span>截图</span>}
      </button>

      <button
        type="button"
        onClick={onToggleRecord}
        className={
          'flex items-center gap-1 rounded-md px-2 py-1 text-[11px] transition-colors ' +
          (isRecording
            ? 'bg-red-500/85 text-white hover:bg-red-500'
            : 'text-white/90 hover:bg-white/20')
        }
        title={isRecording ? '停止录屏并保存' : '开始录屏'}
      >
        {isRecording ? (
          <>
            <Square className="h-3 w-3 fill-current" />
            <span className="font-mono">{formatRecordDuration(recordSeconds)}</span>
          </>
        ) : (
          <>
            <Circle className="h-3 w-3 text-red-400" />
            {!compact && <span>录屏</span>}
          </>
        )}
      </button>

      {allowRate && onCycleRate && (
        <button
          type="button"
          onClick={onCycleRate}
          className={btnCls}
          title="切换播放倍速"
        >
          <span className="font-mono">{playbackRate}x</span>
        </button>
      )}

      <button
        type="button"
        onClick={onToggleMirror}
        className={
          'flex items-center gap-1 rounded-md px-2 py-1 text-[11px] transition-colors ' +
          (mirrored ? 'bg-white/25 text-white' : 'text-white/80 hover:bg-white/20')
        }
        title="画面水平镜像"
      >
        <FlipHorizontal2 className="h-3.5 w-3.5" />
      </button>

      <button
        type="button"
        onClick={onTogglePip}
        className={
          'flex items-center gap-1 rounded-md px-2 py-1 text-[11px] transition-colors ' +
          (pipActive ? 'bg-white/25 text-white' : 'text-white/80 hover:bg-white/20')
        }
        title="画中画"
      >
        <PictureInPicture2 className="h-3.5 w-3.5" />
      </button>

      {onToggleFullscreen && (
        <button
          type="button"
          onClick={onToggleFullscreen}
          className={btnCls}
          title="全屏"
        >
          <Maximize className="h-3.5 w-3.5" />
        </button>
      )}
    </div>
  )
}
