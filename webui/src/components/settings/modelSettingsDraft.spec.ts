import { describe, expect, it } from 'vitest'
import { rememberKey, selectProvider } from './modelSettingsDraft'
import type { ModelProvider, ModelSettingsUpdate } from '@/types/modelSettings'

const deepseek: ModelProvider = {
  id: 'deepseek',
  label: 'DeepSeek',
  base_url: 'https://api.deepseek.com/v1',
  model: 'deepseek-chat',
}
const qwen: ModelProvider = {
  id: 'qwen',
  label: '通义千问',
  base_url: 'https://dashscope.aliyuncs.com/compatible-mode/v1',
  model: 'qwen-plus',
}

const configured: ModelSettingsUpdate = {
  provider: 'deepseek',
  base_url: deepseek.base_url,
  model: deepseek.model,
  api_key: 'sk-deepseek',
}

const keys = { deepseek: 'sk-deepseek' }

describe('model settings provider switching', () => {
  it('does not carry the previous provider key to another provider', () => {
    const next = selectProvider(configured, qwen, keys)
    expect(next.provider).toBe('qwen')
    expect(next.base_url).toBe(qwen.base_url)
    expect(next.model).toBe('qwen-plus')
    expect(next.api_key).toBe('')
  })

  it('restores the key remembered for the provider being switched back to', () => {
    const withQwenKey = rememberKey(keys, 'qwen', 'sk-qwen')
    const next = selectProvider(
      { ...configured, provider: 'qwen', api_key: 'sk-qwen' },
      deepseek,
      withQwenKey,
    )
    expect(next.api_key).toBe('sk-deepseek')
    expect(withQwenKey.qwen).toBe('sk-qwen')
  })

  it('keeps each provider key in its own slot', () => {
    const withDeepSeek = rememberKey({}, 'deepseek', 'sk-deepseek')
    const withQwen = rememberKey(withDeepSeek, 'qwen', 'sk-qwen')
    expect(withQwen).toEqual({ deepseek: 'sk-deepseek', qwen: 'sk-qwen' })
  })
})
