import { create } from 'zustand'
import { readLocal, writeLocal } from '@/lib/storage'

export type Theme = 'light' | 'dark' | 'system'

export interface SolarSchedule {
  sunriseMinutes: number
  sunsetMinutes: number
  sunriseText: string
  sunsetText: string
  isDaytime: boolean
  resolvedTheme: 'light' | 'dark'
}

interface ThemeState {
  theme: Theme
  resolvedTheme: 'light' | 'dark'
  solar: SolarSchedule
  setTheme: (theme: Theme) => void
  refreshSolarTheme: () => void
}

const THEME_KEY = 'theme'

const TIMEZONE_COORDS: Record<string, [number, number]> = {
  'Asia/Shanghai': [31.23, 121.47],
  'Asia/Chongqing': [29.56, 106.55],
  'Asia/Harbin': [45.8, 126.53],
  'Asia/Urumqi': [43.82, 87.62],
  'Asia/Hong_Kong': [22.32, 114.17],
  'Asia/Macau': [22.2, 113.54],
  'Asia/Taipei': [25.03, 121.56],
  'Asia/Tokyo': [35.68, 139.77],
  'Asia/Seoul': [37.57, 126.98],
  'Asia/Singapore': [1.35, 103.82],
  'Europe/London': [51.51, -0.13],
  'America/New_York': [40.71, -74.01],
  'America/Los_Angeles': [34.05, -118.24],
}

function getApproxCoords(now: Date): [number, number] {
  if (typeof window !== 'undefined') {
    try {
      const tz = Intl.DateTimeFormat().resolvedOptions().timeZone
      if (tz && TIMEZONE_COORDS[tz]) {
        return TIMEZONE_COORDS[tz]
      }
    } catch {
      // ignore
    }
  }
  const offsetHours = -now.getTimezoneOffset() / 60
  return [31.23, offsetHours * 15]
}

function formatMinutes(totalMinutes: number): string {
  const clamped = ((Math.round(totalMinutes) % 1440) + 1440) % 1440
  const hh = String(Math.floor(clamped / 60)).padStart(2, '0')
  const mm = String(clamped % 60).padStart(2, '0')
  return `${hh}:${mm}`
}

export function getSolarSchedule(now: Date = new Date()): SolarSchedule {
  const [lat, lon] = getApproxCoords(now)
  const startOfYear = new Date(now.getFullYear(), 0, 0)
  const diff = now.getTime() - startOfYear.getTime()
  const dayOfYear = Math.floor(diff / 86400000)

  const rad = Math.PI / 180
  const gamma = ((2 * Math.PI) / 365) * (dayOfYear - 1 + (now.getHours() - 12) / 24)

  const eqTime =
    229.18 *
    (0.000075 +
      0.001868 * Math.cos(gamma) -
      0.032077 * Math.sin(gamma) -
      0.014615 * Math.cos(2 * gamma) -
      0.040849 * Math.sin(2 * gamma))

  const decl =
    0.006918 -
    0.399912 * Math.cos(gamma) +
    0.070257 * Math.sin(gamma) -
    0.006758 * Math.cos(2 * gamma) +
    0.000907 * Math.sin(2 * gamma) -
    0.002697 * Math.cos(3 * gamma) +
    0.00148 * Math.sin(3 * gamma)

  const latRad = lat * rad
  const zenith = 90.833 * rad
  const cosHaRaw =
    Math.cos(zenith) / (Math.cos(latRad) * Math.cos(decl)) -
    Math.tan(latRad) * Math.tan(decl)

  let sunriseMinutes = 360
  let sunsetMinutes = 1080

  if (cosHaRaw >= -1 && cosHaRaw <= 1) {
    const haDeg = Math.acos(cosHaRaw) / rad
    const tzOffsetMinutes = -now.getTimezoneOffset()
    const solarNoonUTC = 720 - 4 * lon - eqTime
    const solarNoonLocal = solarNoonUTC + tzOffsetMinutes
    const deltaMinutes = haDeg * 4
    sunriseMinutes = Math.round(solarNoonLocal - deltaMinutes)
    sunsetMinutes = Math.round(solarNoonLocal + deltaMinutes)
  }

  const currentMinutes = now.getHours() * 60 + now.getMinutes()
  const isDaytime = currentMinutes >= sunriseMinutes && currentMinutes < sunsetMinutes

  return {
    sunriseMinutes,
    sunsetMinutes,
    sunriseText: formatMinutes(sunriseMinutes),
    sunsetText: formatMinutes(sunsetMinutes),
    isDaytime,
    resolvedTheme: isDaytime ? 'light' : 'dark',
  }
}

function getStoredTheme(): Theme {
  if (typeof window === 'undefined') return 'system'
  const stored = readLocal(THEME_KEY) as Theme | null
  if (stored && ['light', 'dark', 'system'].includes(stored)) {
    return stored
  }
  return 'system'
}

function applyTheme(resolved: 'light' | 'dark') {
  if (typeof document === 'undefined') return
  const root = document.documentElement
  if (resolved === 'dark') {
    root.classList.add('dark')
  } else {
    root.classList.remove('dark')
  }
}

function resolveTheme(theme: Theme, solar: SolarSchedule): 'light' | 'dark' {
  return theme === 'system' ? solar.resolvedTheme : theme
}

const initialSolar = getSolarSchedule()
const initialTheme = getStoredTheme()
const initialResolved = resolveTheme(initialTheme, initialSolar)
if (typeof window !== 'undefined') {
  applyTheme(initialResolved)
}

export const useThemeStore = create<ThemeState>((set, get) => ({
  theme: initialTheme,
  resolvedTheme: initialResolved,
  solar: initialSolar,

  setTheme: (theme) => {
    const solar = getSolarSchedule()
    const resolved = resolveTheme(theme, solar)
    writeLocal(THEME_KEY, theme)
    applyTheme(resolved)
    set({ theme, resolvedTheme: resolved, solar })
  },

  refreshSolarTheme: () => {
    const solar = getSolarSchedule()
    const currentTheme = get().theme
    const resolved = resolveTheme(currentTheme, solar)
    if (resolved !== get().resolvedTheme) {
      applyTheme(resolved)
    }
    set({ solar, resolvedTheme: resolved })
  },
}))

if (typeof window !== 'undefined') {
  window.setInterval(() => {
    useThemeStore.getState().refreshSolarTheme()
  }, 60 * 1000)

  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'visible') {
      useThemeStore.getState().refreshSolarTheme()
    }
  })
}
