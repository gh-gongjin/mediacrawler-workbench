import i18n from 'i18next'
import { initReactI18next } from 'react-i18next'
import LanguageDetector from 'i18next-browser-languagedetector'
import { readLocal } from '../lib/storage'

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
import zhTasks from './locales/zh-CN/tasks.json'
import zhDownload from './locales/zh-CN/download.json'
import zhVideoSite from './locales/zh-CN/videoSite.json'
import zhSettings from './locales/zh-CN/settings.json'
import zhNotifications from './locales/zh-CN/notifications.json'
import zhDiscover from './locales/zh-CN/discover.json'
import zhMusic from './locales/zh-CN/music.json'
import zhAi from './locales/zh-CN/ai.json'
import zhLive from './locales/zh-CN/live.json'
import zhVoices from './locales/zh-CN/voices.json'
import zhCompose from './locales/zh-CN/compose.json'
import zhHighlights from './locales/zh-CN/highlights.json'
import zhPublish from './locales/zh-CN/publish.json'
import zhKnowledge from './locales/zh-CN/knowledge.json'
import zhImageMaker from './locales/zh-CN/imageMaker.json'
import zhInsights from './locales/zh-CN/insights.json'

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
import enTasks from './locales/en-US/tasks.json'
import enDownload from './locales/en-US/download.json'
import enVideoSite from './locales/en-US/videoSite.json'
import enSettings from './locales/en-US/settings.json'
import enNotifications from './locales/en-US/notifications.json'
import enDiscover from './locales/en-US/discover.json'
import enMusic from './locales/en-US/music.json'
import enAi from './locales/en-US/ai.json'
import enLive from './locales/en-US/live.json'
import enVoices from './locales/en-US/voices.json'
import enCompose from './locales/en-US/compose.json'
import enHighlights from './locales/en-US/highlights.json'
import enPublish from './locales/en-US/publish.json'
import enKnowledge from './locales/en-US/knowledge.json'
import enImageMaker from './locales/en-US/imageMaker.json'
import enInsights from './locales/en-US/insights.json'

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
import koTasks from './locales/ko-KR/tasks.json'
import koDownload from './locales/ko-KR/download.json'
import koVideoSite from './locales/ko-KR/videoSite.json'
import koSettings from './locales/ko-KR/settings.json'
import koNotifications from './locales/ko-KR/notifications.json'
import koDiscover from './locales/ko-KR/discover.json'
import koMusic from './locales/ko-KR/music.json'
import koAi from './locales/ko-KR/ai.json'
import koLive from './locales/ko-KR/live.json'
import koVoices from './locales/ko-KR/voices.json'
import koCompose from './locales/ko-KR/compose.json'
import koHighlights from './locales/ko-KR/highlights.json'
import koPublish from './locales/ko-KR/publish.json'
import koKnowledge from './locales/ko-KR/knowledge.json'
import koImageMaker from './locales/ko-KR/imageMaker.json'
import koInsights from './locales/ko-KR/insights.json'

// 日文翻译
import jaAccount from './locales/ja-JP/account.json'
import jaCommon from './locales/ja-JP/common.json'
import jaConfig from './locales/ja-JP/config.json'
import jaTerminal from './locales/ja-JP/terminal.json'
import jaData from './locales/ja-JP/data.json'
import jaEnv from './locales/ja-JP/env.json'
import jaFavorites from './locales/ja-JP/favorites.json'
import jaLibrary from './locales/ja-JP/library.json'
import jaLicense from './locales/ja-JP/license.json'
import jaPlatformConfig from './locales/ja-JP/platformConfig.json'
import jaTasks from './locales/ja-JP/tasks.json'
import jaDownload from './locales/ja-JP/download.json'
import jaVideoSite from './locales/ja-JP/videoSite.json'
import jaSettings from './locales/ja-JP/settings.json'
import jaNotifications from './locales/ja-JP/notifications.json'
import jaDiscover from './locales/ja-JP/discover.json'
import jaMusic from './locales/ja-JP/music.json'
import jaAi from './locales/ja-JP/ai.json'
import jaLive from './locales/ja-JP/live.json'
import jaVoices from './locales/ja-JP/voices.json'
import jaCompose from './locales/ja-JP/compose.json'
import jaHighlights from './locales/ja-JP/highlights.json'
import jaPublish from './locales/ja-JP/publish.json'
import jaKnowledge from './locales/ja-JP/knowledge.json'
import jaImageMaker from './locales/ja-JP/imageMaker.json'
import jaInsights from './locales/ja-JP/insights.json'

// 繁体中文翻译
import zhTwAccount from './locales/zh-TW/account.json'
import zhTwCommon from './locales/zh-TW/common.json'
import zhTwConfig from './locales/zh-TW/config.json'
import zhTwTerminal from './locales/zh-TW/terminal.json'
import zhTwData from './locales/zh-TW/data.json'
import zhTwEnv from './locales/zh-TW/env.json'
import zhTwFavorites from './locales/zh-TW/favorites.json'
import zhTwLibrary from './locales/zh-TW/library.json'
import zhTwLicense from './locales/zh-TW/license.json'
import zhTwPlatformConfig from './locales/zh-TW/platformConfig.json'
import zhTwTasks from './locales/zh-TW/tasks.json'
import zhTwDownload from './locales/zh-TW/download.json'
import zhTwVideoSite from './locales/zh-TW/videoSite.json'
import zhTwSettings from './locales/zh-TW/settings.json'
import zhTwNotifications from './locales/zh-TW/notifications.json'
import zhTwDiscover from './locales/zh-TW/discover.json'
import zhTwMusic from './locales/zh-TW/music.json'
import zhTwAi from './locales/zh-TW/ai.json'
import zhTwLive from './locales/zh-TW/live.json'
import zhTwVoices from './locales/zh-TW/voices.json'
import zhTwCompose from './locales/zh-TW/compose.json'
import zhTwHighlights from './locales/zh-TW/highlights.json'
import zhTwPublish from './locales/zh-TW/publish.json'
import zhTwKnowledge from './locales/zh-TW/knowledge.json'
import zhTwImageMaker from './locales/zh-TW/imageMaker.json'
import zhTwInsights from './locales/zh-TW/insights.json'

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
    tasks: zhTasks,
    download: zhDownload,
    videoSite: zhVideoSite,
    settings: zhSettings,
    notifications: zhNotifications,
    discover: zhDiscover,
    music: zhMusic,
    ai: zhAi,
    live: zhLive,
    voices: zhVoices,
    compose: zhCompose,
    highlights: zhHighlights,
    publish: zhPublish,
    knowledge: zhKnowledge,
    imageMaker: zhImageMaker,
    insights: zhInsights,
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
    tasks: enTasks,
    download: enDownload,
    videoSite: enVideoSite,
    settings: enSettings,
    notifications: enNotifications,
    discover: enDiscover,
    music: enMusic,
    ai: enAi,
    live: enLive,
    voices: enVoices,
    compose: enCompose,
    highlights: enHighlights,
    publish: enPublish,
    knowledge: enKnowledge,
    imageMaker: enImageMaker,
    insights: enInsights,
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
    tasks: koTasks,
    download: koDownload,
    videoSite: koVideoSite,
    settings: koSettings,
    notifications: koNotifications,
    discover: koDiscover,
    music: koMusic,
    ai: koAi,
    live: koLive,
    voices: koVoices,
    compose: koCompose,
    highlights: koHighlights,
    publish: koPublish,
    knowledge: koKnowledge,
    imageMaker: koImageMaker,
    insights: koInsights,
  },
  'zh-TW': {
    account: zhTwAccount,
    common: zhTwCommon,
    config: zhTwConfig,
    terminal: zhTwTerminal,
    data: zhTwData,
    env: zhTwEnv,
    favorites: zhTwFavorites,
    library: zhTwLibrary,
    license: zhTwLicense,
    platformConfig: zhTwPlatformConfig,
    tasks: zhTwTasks,
    download: zhTwDownload,
    videoSite: zhTwVideoSite,
    settings: zhTwSettings,
    notifications: zhTwNotifications,
    discover: zhTwDiscover,
    music: zhTwMusic,
    ai: zhTwAi,
    live: zhTwLive,
    voices: zhTwVoices,
    compose: zhTwCompose,
    highlights: zhTwHighlights,
    publish: zhTwPublish,
    knowledge: zhTwKnowledge,
    imageMaker: zhTwImageMaker,
    insights: zhTwInsights,
  },
  'ja-JP': {
    account: jaAccount,
    common: jaCommon,
    config: jaConfig,
    terminal: jaTerminal,
    data: jaData,
    env: jaEnv,
    favorites: jaFavorites,
    library: jaLibrary,
    license: jaLicense,
    platformConfig: jaPlatformConfig,
    tasks: jaTasks,
    download: jaDownload,
    videoSite: jaVideoSite,
    settings: jaSettings,
    notifications: jaNotifications,
    discover: jaDiscover,
    music: jaMusic,
    ai: jaAi,
    live: jaLive,
    voices: jaVoices,
    compose: jaCompose,
    highlights: jaHighlights,
    publish: jaPublish,
    knowledge: jaKnowledge,
    imageMaker: jaImageMaker,
    insights: jaInsights,
  },
}

readLocal('language')

const savedLng =
  typeof window !== 'undefined'
    ? window.localStorage.getItem('media_workbench_language') ||
      window.localStorage.getItem('mwb_locale')
    : null
const SUPPORTED_LNGS = new Set(['zh-CN', 'zh-TW', 'en-US', 'ko-KR', 'ja-JP'])
const initialLng = savedLng && SUPPORTED_LNGS.has(savedLng) ? savedLng : 'zh-CN'

i18n
  .use(LanguageDetector)
  .use(initReactI18next)
  .init({
    resources,
    lng: initialLng,
    fallbackLng: 'zh-CN',
    defaultNS: 'common',
    interpolation: {
      escapeValue: false,
    },
    detection: {
      order: ['localStorage'],
      caches: ['localStorage'],
      lookupLocalStorage: 'media_workbench_language',
    },
  })

export default i18n
