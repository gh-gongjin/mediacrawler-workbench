export interface ModelProvider {
  id: string
  label: string
  group?: 'cn' | 'intl' | 'local' | string
  base_url: string
  model: string
  protocol?: 'openai' | 'anthropic' | string
}

export interface SavedModelItem {
  id: string
  label: string
  provider: string
  base_url: string
  model: string
  api_key: string
  has_api_key: boolean
  is_active: boolean
}

export interface SavedModelUpsert {
  id?: string
  label?: string
  provider: string
  base_url: string
  model: string
  api_key: string
  activate?: boolean
}

export interface ModelSettings {
  provider: string
  base_url: string
  model: string
  api_key: string
  configured: boolean
  providers: ModelProvider[]
  saved_models?: SavedModelItem[]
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
