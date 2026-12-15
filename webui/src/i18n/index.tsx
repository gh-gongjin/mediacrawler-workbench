import React, { createContext, useContext, useEffect, useState } from 'react'
import i18n from 'i18next'
import { initReactI18next } from 'react-i18next'
import { getSolarSchedule, useThemeStore, type SolarSchedule } from '../store/themeStore'

// 中文翻译
import zhCommon from './locales/zh-CN/common.json'
import zhConfig from './locales/zh-CN/config.json'
import zhTerminal from './locales/zh-CN/terminal.json'
import zhData from './locales/zh-CN/data.json'
import zhEnv from './locales/zh-CN/env.json'
import zhFavorites from './locales/zh-CN/favorites.json'
import zhLibrary from './locales/zh-CN/library.json'
import zhLicense from './locales/zh-CN/license.json'
import zhPlatformConfig from './locales/zh-CN/platformConfig.json'
import zhSettings from './locales/zh-CN/settings.json'
import zhTasks from './locales/zh-CN/tasks.json'
import zhDownload from './locales/zh-CN/download.json'
import zhVideoSite from './locales/zh-CN/videoSite.json'

// 英文翻译
import enCommon from './locales/en-US/common.json'
import enConfig from './locales/en-US/config.json'
import enTerminal from './locales/en-US/terminal.json'
import enData from './locales/en-US/data.json'
import enEnv from './locales/en-US/env.json'
import enFavorites from './locales/en-US/favorites.json'
import enLibrary from './locales/en-US/library.json'
import enLicense from './locales/en-US/license.json'
import enPlatformConfig from './locales/en-US/platformConfig.json'
import enSettings from './locales/en-US/settings.json'
import enTasks from './locales/en-US/tasks.json'
import enDownload from './locales/en-US/download.json'
import enVideoSite from './locales/en-US/videoSite.json'

// 韩文翻译
import koCommon from './locales/ko-KR/common.json'
import koConfig from './locales/ko-KR/config.json'
import koTerminal from './locales/ko-KR/terminal.json'
import koData from './locales/ko-KR/data.json'
import koEnv from './locales/ko-KR/env.json'
import koFavorites from './locales/ko-KR/favorites.json'
import koLibrary from './locales/ko-KR/library.json'
import koLicense from './locales/ko-KR/license.json'
import koPlatformConfig from './locales/ko-KR/platformConfig.json'
import koSettings from './locales/ko-KR/settings.json'
import koTasks from './locales/ko-KR/tasks.json'
import koDownload from './locales/ko-KR/download.json'
import koVideoSite from './locales/ko-KR/videoSite.json'

// 日文翻译
import jaCommon from './locales/ja-JP/common.json'
import jaConfig from './locales/ja-JP/config.json'
import jaTerminal from './locales/ja-JP/terminal.json'
import jaData from './locales/ja-JP/data.json'
import jaEnv from './locales/ja-JP/env.json'
import jaFavorites from './locales/ja-JP/favorites.json'
import jaLibrary from './locales/ja-JP/library.json'
import jaLicense from './locales/ja-JP/license.json'
import jaPlatformConfig from './locales/ja-JP/platformConfig.json'
import jaSettings from './locales/ja-JP/settings.json'
import jaTasks from './locales/ja-JP/tasks.json'
import jaDownload from './locales/ja-JP/download.json'
import jaVideoSite from './locales/ja-JP/videoSite.json'

// 繁体中文翻译
import zhTwCommon from './locales/zh-TW/common.json'
import zhTwConfig from './locales/zh-TW/config.json'
import zhTwTerminal from './locales/zh-TW/terminal.json'
import zhTwData from './locales/zh-TW/data.json'
import zhTwEnv from './locales/zh-TW/env.json'
import zhTwFavorites from './locales/zh-TW/favorites.json'
import zhTwLibrary from './locales/zh-TW/library.json'
import zhTwLicense from './locales/zh-TW/license.json'
import zhTwPlatformConfig from './locales/zh-TW/platformConfig.json'
import zhTwSettings from './locales/zh-TW/settings.json'
import zhTwTasks from './locales/zh-TW/tasks.json'
import zhTwDownload from './locales/zh-TW/download.json'
import zhTwVideoSite from './locales/zh-TW/videoSite.json'

const resources = {
  'zh-CN': {
    common: zhCommon,
    config: zhConfig,
    terminal: zhTerminal,
    data: zhData,
    env: zhEnv,
    favorites: zhFavorites,
    library: zhLibrary,
    license: zhLicense,
    platformConfig: zhPlatformConfig,
    settings: zhSettings,
    tasks: zhTasks,
    download: zhDownload,
    videoSite: zhVideoSite,
  },
  'en-US': {
    common: enCommon,
    config: enConfig,
    terminal: enTerminal,
    data: enData,
    env: enEnv,
    favorites: enFavorites,
    library: enLibrary,
    license: enLicense,
    platformConfig: enPlatformConfig,
    settings: enSettings,
    tasks: enTasks,
    download: enDownload,
    videoSite: enVideoSite,
  },
  'ko-KR': {
    common: koCommon,
    config: koConfig,
    terminal: koTerminal,
    data: koData,
    env: koEnv,
    favorites: koFavorites,
    library: koLibrary,
    license: koLicense,
    platformConfig: koPlatformConfig,
    settings: koSettings,
    tasks: koTasks,
    download: koDownload,
    videoSite: koVideoSite,
  },
  'zh-TW': {
    common: zhTwCommon,
    config: zhTwConfig,
    terminal: zhTwTerminal,
    data: zhTwData,
    env: zhTwEnv,
    favorites: zhTwFavorites,
    library: zhTwLibrary,
    license: zhTwLicense,
    platformConfig: zhTwPlatformConfig,
    settings: zhTwSettings,
    tasks: zhTwTasks,
    download: zhTwDownload,
    videoSite: zhTwVideoSite,
  },
  'ja-JP': {
    common: jaCommon,
    config: jaConfig,
    terminal: jaTerminal,
    data: jaData,
    env: jaEnv,
    favorites: jaFavorites,
    library: jaLibrary,
    license: jaLicense,
    platformConfig: jaPlatformConfig,
    settings: jaSettings,
    tasks: jaTasks,
    download: jaDownload,
    videoSite: jaVideoSite,
  },
}

export type LocaleCode = 'zh-CN' | 'zh-TW' | 'en-US' | 'ko-KR' | 'ja-JP'
export type ThemeMode = 'dark' | 'light'
export type ThemePreference = 'auto' | 'light' | 'dark'

function resolveInitialLocale(): LocaleCode {
  if (typeof window === 'undefined') return 'zh-CN'
  const saved =
    (window.localStorage.getItem('mwb_locale') as LocaleCode | null) ||
    (window.localStorage.getItem('media_workbench_language') as LocaleCode | null)
  if (
    saved === 'en-US' ||
    saved === 'zh-CN' ||
    saved === 'zh-TW' ||
    saved === 'ko-KR' ||
    saved === 'ja-JP'
  ) {
    return saved
  }
  return 'zh-CN'
}

function resolveI18nLng(loc: LocaleCode): LocaleCode {
  if (
    loc === 'en-US' ||
    loc === 'ko-KR' ||
    loc === 'zh-TW' ||
    loc === 'ja-JP'
  ) {
    return loc
  }
  return 'zh-CN'
}

export function trByLocale(locale: LocaleCode, zh: string, en: string, ko?: string): string {
  if (locale === 'en-US') return en
  if (locale === 'ko-KR') return ko || en
  return zh
}

const initialLocale = resolveInitialLocale()
const initialI18nLng = resolveI18nLng(initialLocale)

if (!i18n.isInitialized) {
  i18n.use(initReactI18next).init({
    resources,
    lng: initialI18nLng,
    fallbackLng: 'zh-CN',
    defaultNS: 'common',
    interpolation: {
      escapeValue: false,
    },
  })
}

export const SUPPORTED_LOCALES: { code: LocaleCode; label: string; shortLabel: string }[] = [
  { code: 'zh-CN', label: '🌐 简体中文', shortLabel: '简体中文' },
  { code: 'en-US', label: '🌐 English', shortLabel: 'English' },
  { code: 'ko-KR', label: '🌐 한국어', shortLabel: '한국어' },
  { code: 'zh-TW', label: '🌐 繁體中文', shortLabel: '繁體中文' },
  { code: 'ja-JP', label: '🌐 日本語', shortLabel: '日本語' },
]

export interface I18nDict {
  navGroupCore: string
  navCrawl: string
  navVideo: string
  navWeb: string
  navLibrary: string
  navFavorites: string
  navTracking: string
  navData: string
  navTasks: string
  navGroupAccount: string
  navUser: string
  navSub: string
  navReferral: string
  navFeedback: string
  navSettings: string
  navAdmin: string
  themeDark: string
  themeLight: string
  tierPro: string
  tierStudio: string
  tierTrial: string
  tierGuest: string
}

const DICTIONARIES: Record<LocaleCode, I18nDict> = {
  'zh-CN': {
    navGroupCore: '一、核心功能区',
    navCrawl: '自媒体整理',
    navVideo: '视频站整理',
    navWeb: '网页地址整理',
    navLibrary: '素材库',
    navFavorites: '我的收藏',
    navTracking: '自动追更',
    navData: '整理数据与文件',
    navTasks: '任务队列',
    navGroupAccount: '二、账户与配置',
    navUser: '用户中心',
    navSub: '订阅中心',
    navReferral: '分享有礼',
    navFeedback: '问题反馈',
    navSettings: '系统设置',
    navAdmin: '运营管理后台',
    themeDark: '暗色模式',
    themeLight: '亮色模式',
    tierPro: '💎 专业版',
    tierStudio: '👑 旗舰版',
    tierTrial: '体验版 · 升级 ↗',
    tierGuest: '未登录 · 点击登录',
  },
  'zh-TW': {
    navGroupCore: '一、核心功能區',
    navCrawl: '自媒體整理',
    navVideo: '影片站整理',
    navWeb: '網頁網址整理',
    navLibrary: '素材庫',
    navFavorites: '我的收藏',
    navTracking: '自動追蹤',
    navData: '整理數據與檔案',
    navTasks: '任務佇列',
    navGroupAccount: '二、帳戶與設定',
    navUser: '用戶中心',
    navSub: '訂閱中心',
    navReferral: '分享有禮',
    navFeedback: '問題反饋',
    navSettings: '系統設定',
    navAdmin: '營運管理後台',
    themeDark: '暗色模式',
    themeLight: '亮色模式',
    tierPro: '💎 專業版',
    tierStudio: '👑 旗艦版',
    tierTrial: '體驗版 · 升級 ↗',
    tierGuest: '未登入 · 點擊登入',
  },
  'en-US': {
    navGroupCore: 'I. CORE WORKSPACE',
    navCrawl: 'Social Media Organize',
    navVideo: 'Video Sites Organize',
    navWeb: 'Web Link Organize',
    navLibrary: 'Media Library',
    navFavorites: 'Favorites',
    navTracking: 'Auto Tracking',
    navData: 'Organized Data',
    navTasks: 'Task Queue',
    navGroupAccount: 'II. ACCOUNT & SETTINGS',
    navUser: 'User Center',
    navSub: 'Subscription',
    navReferral: 'Refer & Earn',
    navFeedback: 'Feedback & Support',
    navSettings: 'System Settings',
    navAdmin: 'Admin Console',
    themeDark: 'Dark Mode',
    themeLight: 'Light Mode',
    tierPro: '💎 Pro Plan',
    tierStudio: '👑 Studio Plan',
    tierTrial: 'Free Trial · Upgrade ↗',
    tierGuest: 'Guest · Sign In',
  },
  'ko-KR': {
    navGroupCore: 'I. 핵심 정리 워크스페이스',
    navCrawl: '소셜 미디어 정리',
    navVideo: '비디오 사이트 정리',
    navWeb: '웹 링크 정리',
    navLibrary: '미디어 라이브러리',
    navFavorites: '내 즐겨찾기',
    navTracking: '자동 추적',
    navData: '정리 데이터 및 파일',
    navTasks: '작업 대기열',
    navGroupAccount: 'II. 계정 및 시스템 설정',
    navUser: '사용자 센터',
    navSub: '구독 센터',
    navReferral: '친구 초대 혜택',
    navFeedback: '피드백 및 문의',
    navSettings: '시스템 설정',
    navAdmin: '운영 관리 콘솔',
    themeDark: '다크 모드',
    themeLight: '라이트 모드',
    tierPro: '💎 Pro 플랜',
    tierStudio: '👑 Studio 플랜',
    tierTrial: '무료 체험 · 업그레이드 ↗',
    tierGuest: '미로그인 · 로그인하기',
  },
  'ja-JP': {
    navGroupCore: '一、コア機能',
    navCrawl: 'SNS整理',
    navVideo: '動画サイト整理',
    navWeb: 'Webリンク整理',
    navLibrary: '素材ライブラリ',
    navFavorites: 'お気に入り',
    navTracking: '自動追跡',
    navData: '整理データ・ファイル',
    navTasks: 'タスクキュー',
    navGroupAccount: '二、アカウント・設定',
    navUser: 'ユーザーセンター',
    navSub: 'サブスクリプション',
    navReferral: '招待特典',
    navFeedback: 'フィードバック',
    navSettings: 'システム設定',
    navAdmin: '運営管理コンソール',
    themeDark: 'ダークモード',
    themeLight: 'ライトモード',
    tierPro: '💎 Pro プラン',
    tierStudio: '👑 Studio プラン',
    tierTrial: '体験版 · アップグレード ↗',
    tierGuest: '未ログイン · ログイン',
  },
}

interface I18nAndThemeContextValue {
  locale: LocaleCode
  setLocale: (loc: LocaleCode) => void
  theme: ThemeMode
  themeMode: ThemePreference
  solar: SolarSchedule
  setTheme: (mode: ThemeMode) => void
  setThemeMode: (pref: ThemePreference) => void
  toggleTheme: () => void
  dict: I18nDict
  tr: (zh: string, en: string, ko?: string) => string
}

const defaultSolar = getSolarSchedule()

const I18nContext = createContext<I18nAndThemeContextValue>({
  locale: 'zh-CN',
  setLocale: () => {},
  theme: defaultSolar.resolvedTheme,
  themeMode: 'auto',
  solar: defaultSolar,
  setTheme: () => {},
  setThemeMode: () => {},
  toggleTheme: () => {},
  dict: DICTIONARIES['zh-CN'],
  tr: (zh) => zh,
})

export const I18nAndThemeProvider: React.FC<{ children: React.ReactNode }> = ({
  children,
}) => {
  const [locale, setLocaleState] = useState<LocaleCode>(() => resolveInitialLocale())
  const [solar, setSolar] = useState<SolarSchedule>(() => getSolarSchedule())

  const [themeMode, setThemeModeState] = useState<ThemePreference>(() => {
    const savedPref = window.localStorage.getItem('mwb_theme_mode')
    if (savedPref === 'auto' || savedPref === 'light' || savedPref === 'dark') {
      return savedPref
    }
    return 'auto'
  })

  const [theme, setThemeState] = useState<ThemeMode>(() => {
    const savedPref = window.localStorage.getItem('mwb_theme_mode')
    if (savedPref === 'light' || savedPref === 'dark') {
      return savedPref
    }
    return getSolarSchedule().resolvedTheme
  })

  const setLocale = (loc: LocaleCode) => {
    const targetI18n = resolveI18nLng(loc)
    setLocaleState(loc)
    window.localStorage.setItem('mwb_locale', loc)
    window.localStorage.setItem('media_workbench_language', targetI18n)
    document.documentElement.setAttribute('lang', loc)
    void i18n.changeLanguage(targetI18n)
  }

  useEffect(() => {
    const targetI18n = resolveI18nLng(locale)
    window.localStorage.setItem('mwb_locale', locale)
    window.localStorage.setItem('media_workbench_language', targetI18n)
    document.documentElement.setAttribute('lang', locale)
    if (i18n.language !== targetI18n) {
      void i18n.changeLanguage(targetI18n)
    }
  }, [locale])

  useEffect(() => {
    const handleLngChanged = (lng: string) => {
      if (
        lng === 'en-US' ||
        lng === 'ko-KR' ||
        lng === 'zh-CN' ||
        lng === 'zh-TW' ||
        lng === 'ja-JP'
      ) {
        setLocaleState((prev) => {
          if (resolveI18nLng(prev) === lng) return prev
          window.localStorage.setItem('mwb_locale', lng)
          return lng as LocaleCode
        })
      }
    }
    i18n.on('languageChanged', handleLngChanged)
    return () => {
      i18n.off('languageChanged', handleLngChanged)
    }
  }, [])

  const setThemeMode = (pref: ThemePreference) => {
    setThemeModeState(pref)
    window.localStorage.setItem('mwb_theme_mode', pref)
    const nextSolar = getSolarSchedule()
    setSolar(nextSolar)
    const resolved: ThemeMode = pref === 'auto' ? nextSolar.resolvedTheme : pref
    setThemeState(resolved)
    window.localStorage.setItem('mwb_theme', resolved)
    window.localStorage.setItem('media_workbench_theme', pref === 'auto' ? 'system' : pref)
    const storeTarget = pref === 'auto' ? 'system' : pref
    if (useThemeStore.getState().theme !== storeTarget) {
      useThemeStore.getState().setTheme(storeTarget)
    }
  }

  const setTheme = (mode: ThemeMode) => {
    setThemeMode(mode)
  }

  const toggleTheme = () => {
    const order: ThemePreference[] = ['auto', 'light', 'dark']
    const nextPref = order[(order.indexOf(themeMode) + 1) % order.length]
    setThemeMode(nextPref)
  }

  // 每分钟及页面唤醒时自动计算最新日出日落时间，若处于 auto 模式则自动切换亮/暗色
  useEffect(() => {
    const syncSolar = () => {
      const nextSolar = getSolarSchedule()
      setSolar(nextSolar)
      if (themeMode === 'auto') {
        setThemeState((prev) => {
          if (prev === nextSolar.resolvedTheme) return prev
          window.localStorage.setItem('mwb_theme', nextSolar.resolvedTheme)
          return nextSolar.resolvedTheme
        })
      }
    }
    syncSolar()
    const timer = window.setInterval(syncSolar, 60_000)
    const onVis = () => {
      if (document.visibilityState === 'visible') syncSolar()
    }
    document.addEventListener('visibilitychange', onVis)
    return () => {
      window.clearInterval(timer)
      document.removeEventListener('visibilitychange', onVis)
    }
  }, [themeMode])

  useEffect(() => {
    const root = document.documentElement
    root.setAttribute('data-theme', theme)
    if (theme === 'light') {
      root.classList.remove('dark')
      root.classList.add('light')
    } else {
      root.classList.remove('light')
      root.classList.add('dark')
    }
    const storeTarget = themeMode === 'auto' ? 'system' : theme
    if (
      useThemeStore.getState().theme !== storeTarget ||
      useThemeStore.getState().resolvedTheme !== theme
    ) {
      useThemeStore.getState().setTheme(storeTarget)
    }
  }, [theme, themeMode])

  const tr = (zh: string, en: string, ko?: string) => trByLocale(locale, zh, en, ko)

  return (
    <I18nContext.Provider
      value={{
        locale,
        setLocale,
        theme,
        themeMode,
        solar,
        setTheme,
        setThemeMode,
        toggleTheme,
        dict: DICTIONARIES[locale] || DICTIONARIES['zh-CN'],
        tr,
      }}
    >
      {children}
    </I18nContext.Provider>
  )
}

export function useI18nAndTheme() {
  return useContext(I18nContext)
}

export default i18n
