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
import koVoices from './locales/ko-KR/voices.json'
import koCompose from './locales/ko-KR/compose.json'
import koHighlights from './locales/ko-KR/highlights.json'
import koPublish from './locales/ko-KR/publish.json'
import koKnowledge from './locales/ko-KR/knowledge.json'
import koImageMaker from './locales/ko-KR/imageMaker.json'
import koInsights from './locales/ko-KR/insights.json'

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
    voices: koVoices,
    compose: koCompose,
    highlights: koHighlights,
    publish: koPublish,
    knowledge: koKnowledge,
    imageMaker: koImageMaker,
    insights: koInsights,
  },
}

readLocal('language')

const savedLng =
  typeof window !== 'undefined'
    ? window.localStorage.getItem('media_workbench_language') ||
      window.localStorage.getItem('mwb_locale')
    : null
const initialLng =
  savedLng === 'en-US' ? 'en-US' : savedLng === 'ko-KR' ? 'ko-KR' : 'zh-CN'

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
