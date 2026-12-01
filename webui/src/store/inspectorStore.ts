import { create } from 'zustand'

interface InspectorState {
  inspectorOpen: boolean
  selectedItemId: string | null
  selectedNoteId: string | null
  refreshTick: number
  setInspectorOpen: (open: boolean | ((prev: boolean) => boolean)) => void
  selectByItemId: (itemId: string | null) => void
  selectByNoteId: (noteId: string | null) => void
  openWithResource: (opts?: { itemId?: string | null; noteId?: string | null }) => void
}

export const useInspectorStore = create<InspectorState>((set) => ({
  inspectorOpen: false,
  selectedItemId: null,
  selectedNoteId: null,
  refreshTick: 0,
  setInspectorOpen: (next) =>
    set((state) => ({
      inspectorOpen: typeof next === 'function' ? next(state.inspectorOpen) : next,
    })),
  selectByItemId: (selectedItemId) =>
    set((state) => ({
      inspectorOpen: true,
      selectedItemId,
      selectedNoteId: null,
      refreshTick: state.refreshTick + 1,
    })),
  selectByNoteId: (selectedNoteId) =>
    set((state) => ({
      inspectorOpen: true,
      selectedNoteId,
      selectedItemId: null,
      refreshTick: state.refreshTick + 1,
    })),
  openWithResource: (opts) =>
    set((state) => ({
      inspectorOpen: true,
      selectedItemId: opts?.itemId !== undefined ? opts.itemId : state.selectedItemId,
      selectedNoteId: opts?.noteId !== undefined ? opts.noteId : state.selectedNoteId,
      refreshTick: state.refreshTick + 1,
    })),
}))
