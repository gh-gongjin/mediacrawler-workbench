import { create } from 'zustand'

interface HighlightsHandoffState {
  pendingMaterialId: string | null
  requestOpen: (materialId: string) => void
  consume: () => void
}

export const useHighlightsHandoffStore = create<HighlightsHandoffState>((set) => ({
  pendingMaterialId: null,
  requestOpen: (materialId) => set({ pendingMaterialId: materialId }),
  consume: () => set({ pendingMaterialId: null }),
}))
