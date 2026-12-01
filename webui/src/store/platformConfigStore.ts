import { create } from 'zustand'

interface PlatformConfigState {
  /** 当前查看的平台；切到别的页再回来还停在这一项 */
  platform: string
  setPlatform: (platform: string) => void
}

export const usePlatformConfigStore = create<PlatformConfigState>((set) => ({
  platform: 'dy',
  setPlatform: (platform) => set({ platform }),
}))
