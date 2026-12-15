import { create } from 'zustand'

export interface ComposeHandoffClip {
  materialId: string
  start: number
  end: number
  title?: string
}

interface ComposeHandoffState {
  pending: ComposeHandoffClip[]
  handoff: (clips: ComposeHandoffClip[]) => void
  consume: () => ComposeHandoffClip[]
}

export const useComposeHandoffStore = create<ComposeHandoffState>((set, get) => ({
  pending: [],
  handoff: (clips) => set({ pending: clips }),
  consume: () => {
    const items = get().pending
    if (items.length > 0) set({ pending: [] })
    return items
  },
}))
