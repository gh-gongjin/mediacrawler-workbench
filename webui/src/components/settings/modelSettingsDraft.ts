import type { ModelProvider, ModelSettingsUpdate } from '@/types/modelSettings'

export type ProviderKeys = Record<string, string>

/** 切换服务商时只带入这家自己的密钥，避免把上一家的 key 发给新服务商。 */
export function selectProvider(
  current: ModelSettingsUpdate,
  provider: ModelProvider,
  keys: ProviderKeys,
): ModelSettingsUpdate {
  return {
    ...current,
    provider: provider.id,
    base_url: provider.base_url,
    model: provider.model,
    api_key: keys[provider.id] ?? '',
  }
}

export function rememberKey(keys: ProviderKeys, provider: string, key: string): ProviderKeys {
  return { ...keys, [provider]: key }
}
