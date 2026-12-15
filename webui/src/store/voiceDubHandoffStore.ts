import { create } from 'zustand'

export interface VoiceDubHandoffPayload {
  title: string
  text: string
}

interface VoiceDubHandoffState {
  pending: VoiceDubHandoffPayload | null
  handoff: (payload: VoiceDubHandoffPayload) => void
  consume: () => VoiceDubHandoffPayload | null
}

export const useVoiceDubHandoffStore = create<VoiceDubHandoffState>((set, get) => ({
  pending: null,
  handoff: (payload) => set({ pending: payload }),
  consume: () => {
    const item = get().pending
    if (item) set({ pending: null })
    return item
  },
}))
