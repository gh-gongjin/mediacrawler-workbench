export interface ModelProvider {
  id: string
  label: string
  group?: 'cn' | 'intl' | 'local' | string
  base_url: string
  model: string
  protocol?: 'openai' | 'anthropic' | string
}

export interface ModelSettings {
  provider: string
  base_url: string
  model: string
  api_key: string
  configured: boolean
  providers: ModelProvider[]
}

export interface ModelSettingsUpdate {
  provider: string
  base_url: string
  model: string
  api_key: string
}

export interface ModelSettingsTestResponse {
  ok: boolean
  message: string
  detail: string
  latency_ms: number
  model: string
}
