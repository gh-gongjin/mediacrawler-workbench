import { useSyncExternalStore } from 'react'

const STORAGE_KEY = 'mw.subtitle.line'

/** 可选的字幕高度（WebVTT line 百分比），0 表示播放器默认贴底（约 87%）。 */
export const SUBTITLE_POSITIONS = [0, 75, 65, 50, 35] as const

type Listener = () => void
const listeners = new Set<Listener>()

function readStored(): number {
  try {
    const value = Number(window.localStorage.getItem(STORAGE_KEY))
    return (SUBTITLE_POSITIONS as readonly number[]).includes(value) ? value : 0
  } catch {
    return 0
  }
}

let current = typeof window === 'undefined' ? 0 : readStored()

export function setSubtitleLine(line: number) {
  if (!(SUBTITLE_POSITIONS as readonly number[]).includes(line)) return
  current = line
  try {
    window.localStorage.setItem(STORAGE_KEY, String(line))
  } catch {
    // 隐私模式下写不进去也不影响本次会话
  }
  for (const listener of listeners) listener()
}

export function useSubtitleLine(): number {
  return useSyncExternalStore(
    (listener) => {
      listeners.add(listener)
      return () => listeners.delete(listener)
    },
    () => current,
    () => 0,
  )
}
