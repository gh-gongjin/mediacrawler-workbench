import { create } from 'zustand'
import type { MusicPlayerTrack } from '@/types/music'

export type MusicPlayMode = 'list' | 'single' | 'shuffle'

const MODE_KEY = 'mw.musicPlayer.mode'
const VOLUME_KEY = 'mw.musicPlayer.volume'

const readPlayMode = (): MusicPlayMode => {
  try {
    const raw = localStorage.getItem(MODE_KEY)
    if (raw === 'single' || raw === 'shuffle') return raw
  } catch {
    // ignore
  }
  return 'list'
}

const readVolume = (): number => {
  try {
    const raw = Number(localStorage.getItem(VOLUME_KEY))
    if (Number.isFinite(raw) && raw >= 0 && raw <= 1) return raw
  } catch {
    // ignore
  }
  return 0.85
}

// 播放器挂在 Workbench 根部，素材库切页签卸载后音乐继续播；整页只保留一个 audio。
const audio = typeof Audio === 'undefined' ? null : new Audio()

interface MusicPlayerState {
  queue: MusicPlayerTrack[]
  index: number
  playing: boolean
  playMode: MusicPlayMode
  volume: number
  muted: boolean
  /** 歌词在小窗内展开 */
  lyricsOpen: boolean
  /** 小窗收起为悬浮球 */
  collapsed: boolean
  currentTime: number
  duration: number
  /** 当前曲目只是试听片段时的片段秒数；0 表示整首（试听解析出来才有） */
  clip: number
  error: string
  play: (tracks: MusicPlayerTrack[], trackId: string) => void
  toggle: () => void
  next: () => void
  prev: () => void
  seek: (seconds: number) => void
  cyclePlayMode: () => void
  setVolume: (volume: number) => void
  toggleMute: () => void
  close: () => void
  setLyricsOpen: (open: boolean) => void
  setCollapsed: (collapsed: boolean) => void
}

export const useMusicPlayerStore = create<MusicPlayerState>((set, get) => {
  const initialVolume = readVolume()
  if (audio) {
    audio.volume = initialVolume
  }

  const syncMediaSession = (track: MusicPlayerTrack) => {
    if (typeof navigator === 'undefined' || !('mediaSession' in navigator)) return
    try {
      const MetadataCtor = (window as unknown as { MediaMetadata?: typeof MediaMetadata }).MediaMetadata
      if (MetadataCtor) {
        navigator.mediaSession.metadata = new MetadataCtor({
          title: track.title,
          artist: track.artist,
          album: track.album || '',
          artwork: track.cover ? [{ src: track.cover }] : [],
        })
      }
    } catch {
      // ignore unsupported MediaSession
    }
  }

  const start = (track: MusicPlayerTrack) => {
    if (!audio || !track.media) {
      set({ playing: false, error: 'playFailed' })
      return
    }
    audio.src = track.media
    audio.currentTime = 0
    syncMediaSession(track)
    set({
      currentTime: 0,
      duration: track.duration || 0,
      clip: track.clipSeconds ?? 0,
      error: '',
      playing: true,
    })
    void audio.play().catch(() => set({ playing: false, error: 'playFailed' }))
  }

  if (audio) {
    audio.preload = 'metadata'
    audio.addEventListener('timeupdate', () => set({ currentTime: audio.currentTime }))
    audio.addEventListener('loadedmetadata', () =>
      set({
        duration: Number.isFinite(audio.duration)
          ? audio.duration
          : get().queue[get().index]?.duration || 0,
      }),
    )
    audio.addEventListener('play', () => set({ playing: true, error: '' }))
    audio.addEventListener('pause', () => set({ playing: false }))
    audio.addEventListener('ended', () => {
      const { queue, playMode } = get()
      if (queue.length === 0) return
      if (playMode === 'single') {
        audio.currentTime = 0
        set({ currentTime: 0 })
        void audio.play().catch(() => undefined)
        return
      }
      if (queue.length > 1) {
        get().next()
        return
      }
      if (playMode === 'list') {
        audio.currentTime = 0
        set({ playing: false, currentTime: 0 })
        return
      }
      audio.currentTime = 0
      set({ currentTime: 0 })
      void audio.play().catch(() => undefined)
    })
    audio.addEventListener('error', () => {
      // close() 会先摘掉 src 再清空队列，这里按队列是否为空过滤掉这类误报
      if (get().queue.length > 0) set({ playing: false, error: 'playFailed' })
    })
  }

  if (typeof navigator !== 'undefined' && 'mediaSession' in navigator) {
    try {
      navigator.mediaSession.setActionHandler('play', () => {
        if (!get().playing) get().toggle()
      })
      navigator.mediaSession.setActionHandler('pause', () => {
        if (get().playing) get().toggle()
      })
      navigator.mediaSession.setActionHandler('previoustrack', () => get().prev())
      navigator.mediaSession.setActionHandler('nexttrack', () => get().next())
      navigator.mediaSession.setActionHandler('seekto', (details) => {
        if (typeof details.seekTime === 'number') get().seek(details.seekTime)
      })
    } catch {
      // ignore unsupported handlers
    }
  }

  return {
    queue: [],
    index: 0,
    playing: false,
    playMode: readPlayMode(),
    volume: initialVolume,
    muted: false,
    lyricsOpen: false,
    collapsed: false,
    currentTime: 0,
    duration: 0,
    clip: 0,
    error: '',
    play: (tracks, trackId) => {
      const index = tracks.findIndex((track) => track.id === trackId)
      if (index < 0) return
      set({ queue: tracks, index, lyricsOpen: false, collapsed: false })
      start(tracks[index])
    },
    toggle: () => {
      const { queue, index, playing } = get()
      const track = queue[index]
      if (!audio || !track) return
      if (playing) {
        audio.pause()
        return
      }
      if (!audio.src) {
        start(track)
        return
      }
      void audio.play().catch(() => set({ playing: false, error: 'playFailed' }))
    },
    next: () => {
      const { queue, index, playMode } = get()
      if (queue.length === 0) return
      let nextIndex = (index + 1) % queue.length
      if (playMode === 'shuffle' && queue.length > 1) {
        let pick = Math.floor(Math.random() * queue.length)
        if (pick === index) pick = (index + 1) % queue.length
        nextIndex = pick
      }
      set({ index: nextIndex })
      start(queue[nextIndex])
    },
    cyclePlayMode: () => {
      const order: MusicPlayMode[] = ['list', 'single', 'shuffle']
      const nextMode = order[(order.indexOf(get().playMode) + 1) % order.length]
      try {
        localStorage.setItem(MODE_KEY, nextMode)
      } catch {
        // ignore
      }
      set({ playMode: nextMode })
    },
    setVolume: (volume) => {
      const clamped = Math.max(0, Math.min(1, volume))
      if (audio) {
        audio.volume = clamped
        audio.muted = clamped === 0
      }
      try {
        localStorage.setItem(VOLUME_KEY, String(clamped))
      } catch {
        // ignore
      }
      set({ volume: clamped, muted: clamped === 0 })
    },
    toggleMute: () => {
      const nextMuted = !get().muted
      if (audio) audio.muted = nextMuted
      set({ muted: nextMuted })
    },
    prev: () => {
      const { queue, index } = get()
      if (!audio || queue.length === 0) return
      // 播过 3 秒以上先回到本曲开头，符合常见播放器的操作习惯
      if (audio.currentTime > 3) {
        audio.currentTime = 0
        set({ currentTime: 0 })
        return
      }
      const prevIndex = (index - 1 + queue.length) % queue.length
      set({ index: prevIndex })
      start(queue[prevIndex])
    },
    seek: (seconds) => {
      if (!audio) return
      const total = Number.isFinite(audio.duration) ? audio.duration : get().duration
      const time = Math.max(0, total > 0 ? Math.min(seconds, total) : seconds)
      audio.currentTime = time
      set({ currentTime: time })
    },
    close: () => {
      if (audio) {
        audio.pause()
        audio.removeAttribute('src')
        audio.load()
      }
      set({
        queue: [],
        index: 0,
        playing: false,
        lyricsOpen: false,
        collapsed: false,
        currentTime: 0,
        duration: 0,
        clip: 0,
        error: '',
      })
    },
    setLyricsOpen: (lyricsOpen) => set({ lyricsOpen }),
    setCollapsed: (collapsed) => set({ collapsed }),
  }
})
