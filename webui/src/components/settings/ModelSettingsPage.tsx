import { useEffect, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import {
  CheckCircle2,
  Eye,
  EyeOff,
  Loader2,
  Plus,
  ShieldCheck,
  Sparkles,
  Trash2,
  XCircle,
} from 'lucide-react'
import { toast } from 'sonner'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { modelSettingsApi } from '@/lib/api'
import { getApiErrorMessage } from '@/lib/apiError'
import { LocalModelsBoard } from './LocalModelsBoard'
import { rememberKey, selectProvider } from './modelSettingsDraft'
import { cn } from '@/lib/utils'
import type {
  ModelProvider,
  ModelSettings,
  ModelSettingsTestResponse,
  ModelSettingsUpdate,
  SavedModelItem,
} from '@/types/modelSettings'

function toDraft(value: ModelSettings): ModelSettingsUpdate {
  return {
    provider: value.provider,
    base_url: value.base_url,
    model: value.model,
    api_key: value.api_key,
  }
}

function isSameDraft(a: ModelSettingsUpdate, b: ModelSettingsUpdate): boolean {
  return (
    a.provider === b.provider &&
    a.base_url === b.base_url &&
    a.model === b.model &&
    a.api_key === b.api_key
  )
}

export function ModelSettingsPage() {
  const { t } = useTranslation('ai')
  const queryClient = useQueryClient()
  const [draft, setDraft] = useState<ModelSettingsUpdate>({
    provider: 'deepseek',
    base_url: '',
    model: '',
    api_key: '',
  })
  // 各服务商的密钥分开记草稿：切到别家时不能把上一家的 key 带过去，否则会把
  // DeepSeek 的密钥发给通义/智谱。
  const [keyByProvider, setKeyByProvider] = useState<Record<string, string>>({})
  const [showKey, setShowKey] = useState(false)
  const [testResult, setTestResult] = useState<ModelSettingsTestResponse | null>(null)

  const settingsQuery = useQuery({
    queryKey: ['modelSettings'],
    queryFn: async () => (await modelSettingsApi.get()).data,
    staleTime: 30_000,
    retry: false,
  })
  const saved = settingsQuery.data

  useEffect(() => {
    if (!saved) return
    setDraft(toDraft(saved))
    setKeyByProvider((current) => ({ ...current, [saved.provider]: saved.api_key }))
  }, [saved])

  const saveSettings = useMutation({
    mutationFn: async (payload: ModelSettingsUpdate) => (await modelSettingsApi.save(payload)).data,
    onSuccess: (data) => {
      queryClient.setQueryData(['modelSettings'], data)
      setDraft(toDraft(data))
      toast.success(t('models.saved'))
    },
    onError: (error) => {
      toast.error(t('models.saveFailed', { message: getApiErrorMessage(error) }))
    },
  })

  const testConnection = useMutation({
    mutationFn: async (payload: ModelSettingsUpdate) =>
      (await modelSettingsApi.test(payload)).data,
    onSuccess: (data) => setTestResult(data),
    onError: (error) =>
      setTestResult({
        ok: false,
        message: getApiErrorMessage(error),
        detail: '',
        latency_ms: 0,
        model: '',
      }),
  })

  const upsertSaved = useMutation({
    mutationFn: async (payload: ModelSettingsUpdate & { activate?: boolean }) =>
      (await modelSettingsApi.upsertSaved(payload)).data,
    onSuccess: (data) => {
      queryClient.setQueryData(['modelSettings'], data)
      toast.success('已加入多模型池（不影响当前默认模型）')
    },
    onError: (error) => toast.error(getApiErrorMessage(error) || '加入多模型池失败'),
  })

  const activateSaved = useMutation({
    mutationFn: async (modelId: string) => (await modelSettingsApi.activateSaved(modelId)).data,
    onSuccess: (data) => {
      queryClient.setQueryData(['modelSettings'], data)
      toast.success(`已切换默认模型为 ${data.model}`)
    },
    onError: (error) => toast.error(getApiErrorMessage(error) || '切换默认模型失败'),
  })

  const deleteSaved = useMutation({
    mutationFn: async (modelId: string) => (await modelSettingsApi.deleteSaved(modelId)).data,
    onSuccess: (data) => {
      queryClient.setQueryData(['modelSettings'], data)
      toast.success('已从多模型池移除')
    },
    onError: (error) => toast.error(getApiErrorMessage(error) || '移除失败'),
  })

  const loadSavedIntoDraft = (item: SavedModelItem) => {
    setShowKey(false)
    setKeyByProvider((current) => ({ ...current, [item.provider]: item.api_key }))
    setDraft({
      provider: item.provider,
      base_url: item.base_url,
      model: item.model,
      api_key: item.api_key,
    })
    setTestResult(null)
  }

  const savedModels = saved?.saved_models ?? []

  const dirty = saved ? !isSameDraft(draft, toDraft(saved)) : false
  const configured = Boolean(saved?.configured)
  const testing = testConnection.isPending
  const saving = saveSettings.isPending

  const update = <K extends keyof ModelSettingsUpdate>(key: K, value: ModelSettingsUpdate[K]) => {
    if (key === 'api_key') {
      setKeyByProvider((current) => rememberKey(current, draft.provider, String(value)))
    }
    setDraft((current) => ({ ...current, [key]: value }))
    setTestResult(null)
  }

  const chooseProvider = (provider: ModelProvider) => {
    setShowKey(false)
    setDraft((current) => selectProvider(current, provider, keyByProvider))
    setTestResult(null)
  }

  const resetDraft = () => {
    if (!saved) return
    setShowKey(false)
    setDraft(toDraft(saved))
    setKeyByProvider((current) => ({ ...current, [saved.provider]: saved.api_key }))
    setTestResult(null)
  }

  const providers = saved?.providers ?? []
  const groupOrder = ['cn', 'intl', 'local']
  // 服务商多了以后按国内/国际/本地分行，未知分组排在最后，避免直接丢按钮
  const groupIds = Array.from(new Set(providers.map((item) => item.group ?? 'local'))).sort(
    (a, b) => {
      const ai = groupOrder.indexOf(a)
      const bi = groupOrder.indexOf(b)
      return (ai === -1 ? groupOrder.length : ai) - (bi === -1 ? groupOrder.length : bi)
    },
  )

  if (settingsQuery.isError) {
    return (
      <div className="flex h-full flex-col items-center justify-center gap-2 px-6 text-center">
        <span className="flex h-11 w-11 items-center justify-center rounded-full bg-bad-soft text-bad">
          <XCircle className="h-5 w-5" />
        </span>
        <p className="mt-1 text-[13px] font-medium text-ink">{t('models.loadFailed')}</p>
        <p className="max-w-sm text-[12px] leading-5 text-ink-muted">
          {getApiErrorMessage(settingsQuery.error)} {t('models.loadHint')}
        </p>
        <Button variant="outline" size="sm" className="mt-2" onClick={() => void settingsQuery.refetch()}>
          {t('models.retry')}
        </Button>
      </div>
    )
  }

  return (
    <div className="h-full overflow-y-auto">
      <div className="w-full px-5 py-5 lg:px-7 lg:py-6">
        <header className="flex flex-wrap items-start justify-between gap-3">
          <div className="min-w-0">
            <h1 className="text-[17px] font-semibold tracking-tight text-ink">{t('models.title')}</h1>
            <p className="mt-1 max-w-2xl text-[12px] leading-5 text-ink-muted">
              {t('models.description')}
            </p>
          </div>
          <div className="flex items-center gap-2">
            {dirty && (
              <span className="inline-flex items-center gap-1.5 text-[11px] text-warn">
                <span className="h-1.5 w-1.5 rounded-full bg-warn" />
                {t('models.dirty')}
              </span>
            )}
            <Button
              variant="outline"
              size="sm"
              disabled={!dirty || saving}
              onClick={resetDraft}
            >
              {t('models.reset')}
            </Button>
            <Button
              size="sm"
              disabled={!dirty || saving}
              onClick={() => saveSettings.mutate(draft)}
            >
              {saving && <Loader2 className="animate-spin" />}
              {t('models.save')}
            </Button>
          </div>
        </header>

        <section className="mt-4 rounded-xl border border-line bg-app-surface">
          <header className="flex items-start gap-3 border-b border-line px-4 py-3.5 lg:px-5">
            <span className="flex h-8 w-8 flex-none items-center justify-center rounded-lg bg-info-soft text-info">
              <Sparkles className="h-4 w-4" />
            </span>
            <div className="min-w-0">
              <h2 className="text-[13.5px] font-semibold text-ink">{t('models.defaultService')}</h2>
              <p className="mt-0.5 text-[11.5px] leading-5 text-ink-muted">{t('models.defaultDesc')}</p>
            </div>
            <span
              className={cn(
                'ml-auto inline-flex h-6 flex-none items-center gap-1 rounded-full border px-2.5 text-[11px]',
                configured && !dirty
                  ? 'border-good/30 bg-good-soft text-good'
                  : 'border-line bg-app-surface-3 text-ink-muted',
              )}
            >
              {configured && !dirty && <CheckCircle2 className="h-3 w-3" />}
              {configured && !dirty ? t('models.enabled') : t('models.unconfigured')}
            </span>
          </header>

          <div className="px-4 py-4 lg:px-5">
            <Label>{t('models.providerLabel')}</Label>
            <div className="mt-1.5 space-y-2">
              {groupIds.map((groupId) => (
                <div key={groupId} className="flex flex-wrap items-center gap-1.5">
                  <span className="w-[52px] flex-none text-[10.5px] text-ink-faint">
                    {t(`models.providerGroup.${groupId}`, { defaultValue: '' })}
                  </span>
                  {providers
                    .filter((provider) => (provider.group ?? 'local') === groupId)
                    .map((provider) => {
                      const active = draft.provider === provider.id
                      return (
                        <button
                          key={provider.id}
                          type="button"
                          aria-pressed={active}
                          onClick={() => chooseProvider(provider)}
                          className={cn(
                            'inline-flex h-8 items-center rounded-lg border px-3 text-[12px] transition-colors',
                            active
                              ? 'border-ink bg-ink font-medium text-app-surface'
                              : 'border-line bg-app-surface text-ink-secondary hover:border-line-strong hover:text-ink',
                          )}
                        >
                          {provider.label}
                        </button>
                      )
                    })}
                </div>
              ))}
            </div>

            <div className="mt-4 grid gap-x-4 gap-y-4 lg:grid-cols-2">
              <div>
                <Label htmlFor="model-base-url">{t('models.baseUrl')}</Label>
                <Input
                  id="model-base-url"
                  className="mt-1.5"
                  value={draft.base_url}
                  placeholder={t('models.baseUrlPlaceholder')}
                  spellCheck={false}
                  onChange={(event) => update('base_url', event.target.value)}
                />
                <p className="mt-1 text-[10.5px] leading-4 text-ink-faint">
                  {t('models.baseUrlHint')}
                </p>
              </div>
              <div>
                <Label htmlFor="model-name">{t('models.modelName')}</Label>
                <Input
                  id="model-name"
                  className="mt-1.5"
                  value={draft.model}
                  placeholder={t('models.modelPlaceholder')}
                  spellCheck={false}
                  onChange={(event) => update('model', event.target.value)}
                />
                <p className="mt-1 text-[10.5px] leading-4 text-ink-faint">
                  {t('models.modelHint')}
                </p>
              </div>
              <div className="lg:col-span-2">
                <Label htmlFor="model-api-key">{t('models.apiKey')}</Label>
                <div className="relative mt-1.5">
                  <Input
                    id="model-api-key"
                    type={showKey ? 'text' : 'password'}
                    className="pr-16"
                    value={draft.api_key}
                    placeholder={t('models.keyPlaceholder')}
                    spellCheck={false}
                    autoComplete="off"
                    onChange={(event) => update('api_key', event.target.value)}
                  />
                  <button
                    type="button"
                    onClick={() => setShowKey((value) => !value)}
                    className="absolute right-1.5 top-1/2 inline-flex h-7 -translate-y-1/2 items-center gap-1 rounded-md px-2 text-[11px] text-ink-muted transition-colors hover:bg-app-surface-3 hover:text-ink"
                  >
                    {showKey ? <EyeOff className="h-3.5 w-3.5" /> : <Eye className="h-3.5 w-3.5" />}
                    {showKey ? t('models.hide') : t('models.show')}
                  </button>
                </div>
                <p className="mt-1 text-[10.5px] leading-4 text-ink-faint">
                  {t('models.apiKeyHint')}
                </p>
              </div>
            </div>

            <div className="mt-4 flex flex-wrap items-center gap-2.5">
              <Button
                type="button"
                variant="outline"
                size="sm"
                disabled={testing || !draft.base_url.trim() || !draft.model.trim()}
                onClick={() => testConnection.mutate(draft)}
              >
                {testing && <Loader2 className="animate-spin" />}
                {testing ? t('models.testing') : t('models.test')}
              </Button>
              <Button
                type="button"
                variant="outline"
                size="sm"
                disabled={upsertSaved.isPending || !draft.base_url.trim() || !draft.model.trim()}
                onClick={() => upsertSaved.mutate({ ...draft, activate: false })}
                className="gap-1.5"
              >
                {upsertSaved.isPending ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Plus className="h-3.5 w-3.5" />}
                加入多模型池
              </Button>
              {testResult && (
                <span
                  className={cn(
                    'inline-flex items-center gap-1.5 text-[11.5px]',
                    testResult.ok ? 'text-good' : 'text-bad',
                  )}
                  title={testResult.detail}
                >
                  {testResult.ok ? (
                    <CheckCircle2 className="h-3.5 w-3.5" />
                  ) : (
                    <XCircle className="h-3.5 w-3.5" />
                  )}
                  {testResult.ok
                    ? t('models.testOk', { latency: testResult.latency_ms })
                    : t('models.testFail', {
                        message: testResult.detail || testResult.message,
                      })}
                </span>
              )}
              <span className="ml-auto text-[10.5px] text-ink-faint">{t('models.testHint')}</span>
            </div>

            <div className="mt-4 flex items-start gap-2 rounded-lg border border-line bg-app-surface-2 px-3 py-2.5 text-[11px] leading-5 text-ink-muted">
              <ShieldCheck className="mt-0.5 h-3.5 w-3.5 flex-none text-ink-faint" />
              <div>{t('models.privacy')}</div>
            </div>

            {savedModels.length > 0 && (
              <div className="mt-4 rounded-xl border border-line bg-app-surface-2/60 p-3.5">
                <div className="mb-2 flex items-center justify-between">
                  <div className="text-[12.5px] font-semibold text-ink">
                    已保存的模型（多模型池 · {savedModels.length}）
                  </div>
                  <span className="text-[11px] text-ink-faint">
                    可在「AI 简报 → 主题档案」里为评分与撰写分别指定不同模型
                  </span>
                </div>
                <div className="grid grid-cols-1 gap-2 md:grid-cols-2">
                  {savedModels.map((item) => (
                    <div
                      key={item.id}
                      className={cn(
                        'flex items-center justify-between gap-2 rounded-lg border px-3 py-2',
                        item.is_active
                          ? 'border-good/30 bg-good-soft/50'
                          : 'border-line bg-app-surface',
                      )}
                    >
                      <div className="min-w-0">
                        <div className="flex items-center gap-1.5">
                          <span className="truncate text-[12.5px] font-medium text-ink">
                            {item.label || item.model}
                          </span>
                          {item.is_active && (
                            <span className="shrink-0 rounded bg-good-soft px-1.5 py-0.5 text-[10px] font-medium text-good">
                              当前默认
                            </span>
                          )}
                        </div>
                        <div className="truncate font-mono text-[10.5px] text-ink-faint">
                          {item.model}
                        </div>
                      </div>
                      <div className="flex shrink-0 items-center gap-1">
                        {!item.is_active && (
                          <Button
                            type="button"
                            variant="outline"
                            size="sm"
                            disabled={activateSaved.isPending}
                            onClick={() => activateSaved.mutate(item.id)}
                            className="h-7 px-2 text-[11px]"
                          >
                            设为默认
                          </Button>
                        )}
                        <Button
                          type="button"
                          variant="outline"
                          size="sm"
                          onClick={() => loadSavedIntoDraft(item)}
                          className="h-7 px-2 text-[11px]"
                        >
                          载入
                        </Button>
                        <Button
                          type="button"
                          variant="outline"
                          size="sm"
                          disabled={deleteSaved.isPending}
                          onClick={() => deleteSaved.mutate(item.id)}
                          className="h-7 px-2 text-ink-muted hover:text-bad"
                        >
                          <Trash2 className="h-3 w-3" />
                        </Button>
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            )}
          </div>
        </section>

        <section className="mt-4 rounded-xl border border-line bg-app-surface">
          <header className="flex items-start gap-3 border-b border-line px-4 py-3.5 lg:px-5">
            <span className="flex h-8 w-8 flex-none items-center justify-center rounded-lg bg-app-surface-3 text-ink-secondary">
              <Sparkles className="h-4 w-4" />
            </span>
            <div className="min-w-0">
              <h2 className="text-[13.5px] font-semibold text-ink">{t('models.featuresTitle')}</h2>
              <p className="mt-0.5 text-[11.5px] leading-5 text-ink-muted">
                {t('models.featuresDesc')}
              </p>
            </div>
          </header>
          <div className="divide-y divide-line">
            <div className="flex flex-wrap items-center gap-x-4 gap-y-1.5 px-4 py-3 lg:px-5">
              <div className="min-w-0 flex-1">
                <div className="text-[12.5px] font-medium text-ink">{t('models.featureSummary')}</div>
                <div className="mt-0.5 text-[11px] text-ink-muted">
                  {t('models.featureSummaryDesc')}
                </div>
              </div>
              <span className="inline-flex h-5 items-center rounded-full border border-good/30 bg-good-soft px-2 text-[10.5px] text-good">
                {t('models.enabled')}
              </span>
              <span className="w-[92px] text-right text-[11px] text-ink-secondary">
                {t('models.defaultServiceValue')}
              </span>
            </div>
            <div className="flex flex-wrap items-center gap-x-4 gap-y-1.5 px-4 py-3 lg:px-5">
              <div className="min-w-0 flex-1">
                <div className="text-[12.5px] font-medium text-ink">{t('models.featureTranslate')}</div>
                <div className="mt-0.5 text-[11px] text-ink-muted">
                  {t('models.featureTranslateDesc')}
                </div>
              </div>
              <span className="inline-flex h-5 items-center rounded-full border border-line bg-app-surface-3 px-2 text-[10.5px] text-ink-secondary">
                {t('models.local')}
              </span>
              <span className="w-[92px] text-right text-[11px] text-ink-secondary">M2M100</span>
            </div>
            <div className="flex flex-wrap items-center gap-x-4 gap-y-1.5 px-4 py-3 opacity-70 lg:px-5">
              <div className="min-w-0 flex-1">
                <div className="text-[12.5px] font-medium text-ink">{t('models.featureArticle')}</div>
                <div className="mt-0.5 text-[11px] text-ink-muted">
                  {t('models.featureArticleDesc')}
                </div>
              </div>
              <span className="inline-flex h-5 items-center rounded-full border border-dashed border-line-strong px-2 text-[10.5px] text-ink-faint">
                {t('models.notImplemented')}
              </span>
              <span className="w-[92px] text-right text-[11px] text-ink-faint">—</span>
            </div>
            <div className="flex flex-wrap items-center gap-x-4 gap-y-1.5 px-4 py-3 opacity-70 lg:px-5">
              <div className="min-w-0 flex-1">
                <div className="text-[12.5px] font-medium text-ink">{t('models.featureCopy')}</div>
                <div className="mt-0.5 text-[11px] text-ink-muted">
                  {t('models.featureCopyDesc')}
                </div>
              </div>
              <span className="inline-flex h-5 items-center rounded-full border border-dashed border-line-strong px-2 text-[10.5px] text-ink-faint">
                {t('models.notImplemented')}
              </span>
              <span className="w-[92px] text-right text-[11px] text-ink-faint">—</span>
            </div>
          </div>
        </section>

        <LocalModelsBoard />
      </div>
    </div>
  )
}
