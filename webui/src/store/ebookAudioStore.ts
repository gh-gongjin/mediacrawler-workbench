import { create } from 'zustand'

const PROGRESS_STORAGE_KEY = 'mw_ebook_listen_progress_v1'

export interface SavedListenProgress {
  bookKey: string
  title: string
  location?: string
  paragraphIndex: number
  charOffset?: number
  totalParagraphs: number
  paragraphs?: string[]
  snippet: string
  rate: number
  ttsTaskId?: string
  ttsTime?: number
  updatedAt: number
}

function readAllProgress(): Record<string, SavedListenProgress> {
  try {
    const raw = localStorage.getItem(PROGRESS_STORAGE_KEY)
    if (!raw) return {}
    const parsed = JSON.parse(raw) as Record<string, SavedListenProgress>
    return parsed && typeof parsed === 'object' ? parsed : {}
  } catch {
    return {}
  }
}

function writeBookProgress(entry: SavedListenProgress): void {
  if (!entry.bookKey) return
  try {
    const all = readAllProgress()
    all[entry.bookKey] = entry
    localStorage.setItem(PROGRESS_STORAGE_KEY, JSON.stringify(all))
  } catch {
    // ignore storage quota errors
  }
}

export function getSavedListenProgress(bookKey: string): SavedListenProgress | null {
  if (!bookKey) return null
  const all = readAllProgress()
  return all[bookKey] ?? null
}

// 全局单例 audio，确保关闭听书浮窗或阅读器弹框后后台仍可继续播放
const ttsAudio = typeof Audio === 'undefined' ? null : new Audio()
let speechRunToken = 0

interface EbookAudioState {
  bookKey: string
  title: string
  location: string
  mode: 'speech' | 'tts'
  paragraphs: string[]
  paragraphIndex: number
  charOffset: number
  rate: number
  status: 'idle' | 'playing' | 'paused'
  ttsTaskId: string
  ttsTime: number
  ttsDuration: number
  visible: boolean

  startSpeech: (opts: {
    bookKey: string
    title: string
    location?: string
    paragraphs: string[]
    startIndex?: number
    charOffset?: number
    rate?: number
  }) => void
  playTtsAudio: (opts: {
    bookKey: string
    title: string
    taskId: string
    startTime?: number
    rate?: number
  }) => void
  togglePlayPause: () => void
  jumpToParagraph: (index: number) => void
  nextParagraph: () => void
  prevParagraph: () => void
  setRate: (rate: number) => void
  seekTts: (seconds: number) => void
  stopAndClose: () => void
}

export const useEbookAudioStore = create<EbookAudioState>((set, get) => {
  const speakAt = (idx: number, token: number, baseCharOffset = 0) => {
    const state = get()
    if (token !== speechRunToken || state.mode !== 'speech') return
    if (idx < 0 || idx >= state.paragraphs.length) {
      set({ status: 'idle', paragraphIndex: 0, charOffset: 0 })
      return
    }
    const fullText = (state.paragraphs[idx] || '').trim()
    const safeOffset = Math.max(0, Math.min(Math.max(0, fullText.length - 1), baseCharOffset))
    const text = fullText.slice(safeOffset).trim()
    if (!text) {
      speakAt(idx + 1, token, 0)
      return
    }
    const synth = typeof window !== 'undefined' ? window.speechSynthesis : null
    if (!synth) {
      set({ status: 'idle' })
      return
    }
    synth.cancel()
    const utter = new SpeechSynthesisUtterance(text.slice(0, 3500))
    utter.rate = state.rate || 1.0
    set({ paragraphIndex: idx, charOffset: safeOffset, status: 'playing', visible: true })
    writeBookProgress({
      bookKey: state.bookKey,
      title: state.title,
      location: state.location,
      paragraphIndex: idx,
      charOffset: safeOffset,
      totalParagraphs: state.paragraphs.length,
      paragraphs: state.paragraphs.slice(0, 60),
      snippet: text.slice(0, 60),
      rate: state.rate,
      updatedAt: Date.now(),
    })
    let lastSaveAt = 0
    utter.onboundary = (ev: SpeechSynthesisEvent) => {
      if (token !== speechRunToken) return
      const curChar = Math.min(fullText.length, safeOffset + (ev.charIndex || 0))
      set({ charOffset: curChar })
      const now = Date.now()
      if (now - lastSaveAt > 350) {
        lastSaveAt = now
        const curState = get()
        writeBookProgress({
          bookKey: curState.bookKey,
          title: curState.title,
          location: curState.location,
          paragraphIndex: idx,
          charOffset: curChar,
          totalParagraphs: curState.paragraphs.length,
          paragraphs: curState.paragraphs.slice(0, 60),
          snippet: fullText.slice(curChar, curChar + 60) || text.slice(0, 60),
          rate: curState.rate,
          updatedAt: now,
        })
      }
    }
    utter.onend = () => {
      if (token !== speechRunToken) return
      const cur = get()
      if (cur.status !== 'playing' || cur.mode !== 'speech') return
      if (idx + 1 < cur.paragraphs.length) {
        speakAt(idx + 1, token, 0)
      } else {
        set({ status: 'idle', charOffset: 0 })
      }
    }
    utter.onerror = () => {
      if (token === speechRunToken) {
        set({ status: 'idle' })
      }
    }
    synth.speak(utter)
  }

  if (ttsAudio) {
    ttsAudio.addEventListener('timeupdate', () => {
      const s = get()
      if (s.mode !== 'tts') return
      const cur = ttsAudio.currentTime || 0
      const dur = Number.isFinite(ttsAudio.duration) ? ttsAudio.duration : 0
      set({ ttsTime: cur, ttsDuration: dur })
      if (Math.floor(cur) % 2 === 0 && s.bookKey) {
        writeBookProgress({
          bookKey: s.bookKey,
          title: s.title,
          paragraphIndex: s.paragraphIndex,
          totalParagraphs: s.paragraphs.length,
          snippet: s.paragraphs[s.paragraphIndex]?.slice(0, 60) || '',
          rate: s.rate,
          ttsTaskId: s.ttsTaskId,
          ttsTime: cur,
          updatedAt: Date.now(),
        })
      }
    })
    ttsAudio.addEventListener('ended', () => {
      if (get().mode === 'tts') set({ status: 'idle', ttsTime: 0 })
    })
    ttsAudio.addEventListener('pause', () => {
      if (get().mode === 'tts' && !ttsAudio.ended && get().status === 'playing') {
        set({ status: 'paused' })
      }
    })
    ttsAudio.addEventListener('play', () => {
      if (get().mode === 'tts') set({ status: 'playing', visible: true })
    })
  }

  return {
    bookKey: '',
    title: '',
    location: '',
    mode: 'speech',
    paragraphs: [],
    paragraphIndex: 0,
    charOffset: 0,
    rate: 1.0,
    status: 'idle',
    ttsTaskId: '',
    ttsTime: 0,
    ttsDuration: 0,
    visible: false,

    startSpeech: ({ bookKey, title, location = '', paragraphs, startIndex = 0, charOffset = 0, rate }) => {
      const clean = paragraphs.map((p) => p.trim()).filter(Boolean)
      if (clean.length === 0) return
      speechRunToken += 1
      const token = speechRunToken
      if (ttsAudio) ttsAudio.pause()
      const safeIdx = Math.max(0, Math.min(clean.length - 1, startIndex))
      const nextRate = rate ?? get().rate ?? 1.0
      set({
        bookKey,
        title,
        location,
        mode: 'speech',
        paragraphs: clean,
        paragraphIndex: safeIdx,
        charOffset,
        rate: nextRate,
        status: 'playing',
        visible: true,
      })
      speakAt(safeIdx, token, charOffset)
    },

    playTtsAudio: ({ bookKey, title, taskId, startTime = 0, rate }) => {
      if (!ttsAudio) return
      speechRunToken += 1
      try {
        window.speechSynthesis?.cancel()
      } catch {
        // ignore
      }
      const nextRate = rate ?? get().rate ?? 1.0
      const src = `/api/tts/tasks/${encodeURIComponent(taskId)}/audio`
      if (ttsAudio.src !== new URL(src, window.location.origin).href) {
        ttsAudio.src = src
      }
      ttsAudio.currentTime = Math.max(0, startTime)
      ttsAudio.playbackRate = nextRate
      set({
        bookKey,
        title,
        mode: 'tts',
        ttsTaskId: taskId,
        ttsTime: startTime,
        rate: nextRate,
        status: 'playing',
        visible: true,
      })
      void ttsAudio.play().catch(() => set({ status: 'paused' }))
    },

    togglePlayPause: () => {
      const s = get()
      if (s.mode === 'tts' && ttsAudio) {
        if (s.status === 'playing') {
          ttsAudio.pause()
          set({ status: 'paused' })
        } else {
          void ttsAudio.play().catch(() => {})
          set({ status: 'playing', visible: true })
        }
        return
      }
      const synth = typeof window !== 'undefined' ? window.speechSynthesis : null
      if (!synth) return
      if (s.status === 'playing') {
        synth.pause()
        set({ status: 'paused' })
      } else if (s.status === 'paused') {
        if (synth.paused) {
          synth.resume()
          set({ status: 'playing' })
        } else {
          speechRunToken += 1
          speakAt(s.paragraphIndex, speechRunToken, s.charOffset)
        }
      } else if (s.paragraphs.length > 0) {
        speechRunToken += 1
        speakAt(s.paragraphIndex, speechRunToken, s.charOffset)
      }
    },

    jumpToParagraph: (index) => {
      const s = get()
      if (s.paragraphs.length === 0) return
      const safe = Math.max(0, Math.min(s.paragraphs.length - 1, index))
      if (s.mode === 'speech') {
        speechRunToken += 1
        speakAt(safe, speechRunToken, 0)
      } else {
        set({ paragraphIndex: safe })
      }
    },

    nextParagraph: () => {
      const s = get()
      if (s.paragraphIndex + 1 < s.paragraphs.length) {
        get().jumpToParagraph(s.paragraphIndex + 1)
      }
    },

    prevParagraph: () => {
      const s = get()
      if (s.paragraphIndex > 0) {
        get().jumpToParagraph(s.paragraphIndex - 1)
      }
    },

    setRate: (rate) => {
      const s = get()
      set({ rate })
      if (s.mode === 'tts' && ttsAudio) {
        ttsAudio.playbackRate = rate
      } else if (s.mode === 'speech' && s.status === 'playing') {
        speechRunToken += 1
        speakAt(s.paragraphIndex, speechRunToken, s.charOffset)
      }
    },

    seekTts: (seconds) => {
      if (!ttsAudio) return
      ttsAudio.currentTime = Math.max(0, seconds)
      set({ ttsTime: ttsAudio.currentTime })
    },

    stopAndClose: () => {
      speechRunToken += 1
      try {
        window.speechSynthesis?.cancel()
      } catch {
        // ignore
      }
      if (ttsAudio) {
        ttsAudio.pause()
      }
      set({ status: 'idle', visible: false })
    },
  }
})
