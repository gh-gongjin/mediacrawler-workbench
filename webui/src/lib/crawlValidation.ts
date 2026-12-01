import type { CrawlerConfig } from '@/types/crawler'
import { isNoBrowserPlatform, supportsComments, unitLabelKey } from '@/lib/platforms'

export const CRAWL_FIELD_IDS = {
  keywords: 'crawl-keywords',
  specifiedIds: 'crawl-specified-ids',
  creatorIds: 'crawl-creator-ids',
  cookies: 'crawl-cookies',
  startPage: 'crawl-start-page',
  maxNotes: 'crawl-max-notes',
  maxComments: 'crawl-max-comments',
  creatorSinceDate: 'crawl-creator-since-date',
} as const

function isValidDateInput(value: string): boolean {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(value)) return false
  const parsed = new Date(`${value}T00:00:00`)
  return !Number.isNaN(parsed.getTime())
}

export interface CrawlValidationIssue {
  key: string
  targetId: string
}

// 头条的公开主页、作品与评论都能匿名采集，Cookie 只是登录后才可见内容时才需要
function needsCookie(config: CrawlerConfig): boolean {
  if (isNoBrowserPlatform(config.platform)) return false
  if (config.platform === 'tt') return false
  if (config.login_type !== 'cookie') return false
  return true
}

export function getCrawlValidationIssue(
  config: CrawlerConfig,
  hasStoredAuth = false,
): CrawlValidationIssue | null {
  const isDouyinCreator = config.crawler_type === 'creator' && config.platform === 'dy'
  const hasFixedCreatorLimit = !isDouyinCreator || config.creator_scope === 'latest'

  if (config.crawler_type === 'search' && !config.keywords.trim()) {
    return { key: 'validation.keywords', targetId: CRAWL_FIELD_IDS.keywords }
  }
  if (config.crawler_type === 'detail' && !config.specified_ids.trim()) {
    return { key: 'validation.specifiedIds', targetId: CRAWL_FIELD_IDS.specifiedIds }
  }
  if (config.crawler_type === 'creator' && !config.creator_ids.trim()) {
    return {
      key: unitLabelKey(config.platform, 'required', 'validation.creatorIds'),
      targetId: CRAWL_FIELD_IDS.creatorIds,
    }
  }
  if (isDouyinCreator && config.creator_scope === 'since' && !isValidDateInput(config.creator_since_date)) {
    return { key: 'validation.creatorSinceDate', targetId: CRAWL_FIELD_IDS.creatorSinceDate }
  }
  if (needsCookie(config) && !config.cookies.trim() && !hasStoredAuth) {
    return { key: 'validation.cookies', targetId: CRAWL_FIELD_IDS.cookies }
  }
  if (!Number.isFinite(config.start_page) || config.start_page < 1) {
    return { key: 'validation.startPage', targetId: CRAWL_FIELD_IDS.startPage }
  }
  if (
    config.crawler_type !== 'detail' &&
    hasFixedCreatorLimit &&
    (config.max_notes_count === null || config.max_notes_count < 1)
  ) {
    return { key: 'validation.limits', targetId: CRAWL_FIELD_IDS.maxNotes }
  }
  if (
    supportsComments(config.platform) &&
    config.enable_comments &&
    (config.max_comments_count === null || config.max_comments_count < 1)
  ) {
    return { key: 'validation.limits', targetId: CRAWL_FIELD_IDS.maxComments }
  }
  return null
}
