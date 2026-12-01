import type { PublishHandoff } from '@/store/publishStore'
import { usePublishStore } from '@/store/publishStore'

/** 统一成「相对 data 目录」的路径，素材库的 local_path 与记录里的 media.path 才能对上。 */
export function publishWorkPath(raw: string): string {
  const cleaned = String(raw || '')
    .replace(/\\/g, '/')
    .replace(/^\.\//, '')
  if (!cleaned) return ''
  return cleaned.startsWith('data/') ? cleaned.slice(5) : cleaned
}

/** 写入发布交接单并切到发布页；调用方负责把按钮只给「有本地视频」的详情。 */
export function handoffToPublish(
  payload: PublishHandoff,
  onGoPublish?: () => void,
): boolean {
  if (!payload.workId && !payload.workPath) return false
  usePublishStore.getState().handoffTo(payload)
  onGoPublish?.()
  return true
}
