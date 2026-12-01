import { useEffect, useRef, useState } from 'react'
import { Dialog, DialogContent, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { videoComposeApi } from '@/lib/api'
import type { ComposeClip, VideoComposeWatermark } from '@/types/videoCompose'
import { WatermarkStamp, containFrame } from './WatermarkStamp'

interface ClipPreviewDialogProps {
  clip: ComposeClip | null
  onClose: () => void
  /** 已填好内容的水印；播放预览也按成片规则实时叠一层，用来判断效果 */
  watermark?: VideoComposeWatermark | null
  /** 水印图片的宽高比（宽/高） */
  watermarkAspect?: number
}

/** 单条素材的播放预览：水印直接叠在视频画面上，未合成也能判断位置/字号/透明度 */
export function ClipPreviewDialog({
  clip,
  onClose,
  watermark,
  watermarkAspect,
}: ClipPreviewDialogProps) {
  const videoRef = useRef<HTMLVideoElement>(null)
  const [box, setBox] = useState({ w: 0, h: 0 })
  const [nativeAspect, setNativeAspect] = useState(0)

  useEffect(() => {
    setNativeAspect(0)
    const el = videoRef.current
    if (!el) return
    const update = () => setBox({ w: el.clientWidth, h: el.clientHeight })
    update()
    const observer = new ResizeObserver(update)
    observer.observe(el)
    return () => observer.disconnect()
  }, [clip?.uid])

  return (
    <Dialog open={Boolean(clip)} onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="max-w-[860px]">
        <DialogHeader>
          <DialogTitle className="truncate text-[14px]">{clip?.item.title ?? ''}</DialogTitle>
        </DialogHeader>
        {clip && (
          <div className="relative overflow-hidden rounded-lg bg-black">
            <video
              ref={videoRef}
              key={clip.uid}
              src={videoComposeApi.clipFileUrl(clip.item.kind, clip.item.id)}
              controls
              autoPlay
              playsInline
              className="block max-h-[70vh] w-full object-contain"
              onLoadedMetadata={(event) => {
                const video = event.currentTarget
                if (video.videoWidth > 0) {
                  setBox({ w: video.clientWidth, h: video.clientHeight })
                  setNativeAspect(video.videoWidth / video.videoHeight)
                }
              }}
            />
            {watermark && watermark.size > 0 && nativeAspect > 0 && (
              <WatermarkStamp
                frame={containFrame({ left: 0, top: 0, width: box.w, height: box.h }, nativeAspect)}
                watermark={watermark}
                aspect={watermarkAspect}
              />
            )}
          </div>
        )}
      </DialogContent>
    </Dialog>
  )
}
