import type { DiscoverScope } from '@/types/discover'

/** 与后端 discover/hot.py 的适配器表对齐；顺序即界面顺序，国内按调用量把抖音/头条/B站排前面。 */
export const HOT_PLATFORM_CODES: Record<DiscoverScope, string[]> = {
  domestic: ['dy', 'tt', 'bili', 'wb', 'zhihu', 'ks', 'tieba'],
  foreign: ['rdt', 'yt', 'x', 'tk', 'ig', 'fb'],
}

/** 后端明确没有可用公开榜单的平台：只置灰展示，不发请求。 */
export const HOT_UNSUPPORTED_CODES = new Set(['ks', 'x', 'tk', 'ig', 'fb', 'yt'])

/** 榜单需要登录态的平台；未配置凭证时面板内给出去登录入口。 */
export const HOT_LOGIN_PLATFORM_CODES = new Set(['zhihu'])

/** 推荐流平台；当前只有抖音接通了采集链路，其余置灰标注「待接入」。 */
export const FEED_PLATFORM_CODES: Record<DiscoverScope, string[]> = {
  domestic: ['dy', 'xhs', 'bili', 'tt'],
  foreign: ['rdt', 'yt'],
}

export const FEED_SUPPORTED_CODES = new Set(['dy'])
