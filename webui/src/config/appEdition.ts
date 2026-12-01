/**
 * 应用渠道与打包版本配置 (App Market Edition Configuration)
 *
 * 支持打包两套独立分发包：
 * 1. 国外版 (`global`)：向后台服务查询国外版套餐配置，展示美元 ($ USD) 定价与海外版权益配置
 * 2. 国内版 (`cn`)：向后台服务查询国内版套餐配置，展示人民币 (¥ CNY) 定价与国内版权益配置
 *
 * 构建切换方式：
 * - 打国外版包（默认）：`MWB_MARKET=global ./apple_client/scripts/build_macos_sidecar.sh`
 * - 打国内版包：`MWB_MARKET=cn ./apple_client/scripts/build_macos_sidecar.sh`
 */

export type AppMarketEdition = 'global' | 'cn'

export interface AppEditionConfig {
  /** 当前包所属市场版本：'global' (国外版) | 'cn' (国内版) */
  market: AppMarketEdition
  isGlobal: boolean
  isCn: boolean
  /** 货币符号：国外版 '$'，国内版 '¥' */
  currencySymbol: '$' | '¥'
  /** ISO 货币代码：国外版 'USD'，国内版 'CNY' */
  currencyCode: 'USD' | 'CNY'
}

const MARKET_OVERRIDE_STORAGE_KEY = 'mwb_app_market_edition'

function normalizeMarket(raw: unknown): AppMarketEdition | null {
  if (typeof raw !== 'string') return null
  const val = raw.trim().toLowerCase()
  if (val === 'global' || val === 'overseas' || val === 'intl' || val === 'us' || val === 'usd') {
    return 'global'
  }
  if (val === 'cn' || val === 'domestic' || val === 'china' || val === 'cny') {
    return 'cn'
  }
  return null
}

/**
 * 获取当前客户端包的市场版本（默认查询国外版 'global'）
 * 优先级：
 * 1. URL 参数 `?market=global|cn` 或本地调试覆盖（如有）
 * 2. 原生宿主注入的全局变量 `window.__MWB_APP_MARKET__`
 * 3. 构建期注入的环境变量 `import.meta.env.VITE_APP_MARKET`
 * 4. 默认值：'global'（国外版）
 */
export function getAppMarketEdition(): AppMarketEdition {
  if (typeof window !== 'undefined') {
    try {
      const urlMarket = normalizeMarket(new URLSearchParams(window.location.search).get('market'))
      if (urlMarket) {
        return urlMarket
      }
      const winMarket = normalizeMarket(
        (window as unknown as { __MWB_APP_MARKET__?: string }).__MWB_APP_MARKET__,
      )
      if (winMarket) {
        return winMarket
      }
      const savedOverride = normalizeMarket(
        window.localStorage.getItem(MARKET_OVERRIDE_STORAGE_KEY),
      )
      if (savedOverride) {
        return savedOverride
      }
    } catch {
      // ignore storage/search access errors
    }
  }

  const envMarket = normalizeMarket(import.meta.env.VITE_APP_MARKET)
  if (envMarket) {
    return envMarket
  }

  // 默认使用国外版配置
  return 'global'
}

export function setAppMarketEditionOverride(market: AppMarketEdition | null): void {
  if (typeof window === 'undefined') return
  if (market) {
    window.localStorage.setItem(MARKET_OVERRIDE_STORAGE_KEY, market)
  } else {
    window.localStorage.removeItem(MARKET_OVERRIDE_STORAGE_KEY)
  }
}

export function getAppEditionConfig(marketOverride?: AppMarketEdition): AppEditionConfig {
  const market = marketOverride ?? getAppMarketEdition()
  const isGlobal = market === 'global'
  return {
    market,
    isGlobal,
    isCn: !isGlobal,
    currencySymbol: isGlobal ? '$' : '¥',
    currencyCode: isGlobal ? 'USD' : 'CNY',
  }
}

export function formatEditionPrice(amount: number, marketOverride?: AppMarketEdition): string {
  const { isGlobal, currencySymbol } = getAppEditionConfig(marketOverride)
  const num = Number(amount || 0)
  if (num <= 0) {
    return `${currencySymbol}0`
  }
  if (isGlobal) {
    // 美元保留最多两位小数（如 $4.99 / $29.99，整数则显示 $5）
    const formatted = Number.isInteger(num) ? String(num) : num.toFixed(2)
    return `${currencySymbol}${formatted}`
  }
  // 人民币整数不带小数，有小数则保留
  const formatted = Number.isInteger(num) ? String(num) : num.toFixed(2)
  return `${currencySymbol}${formatted}`
}
