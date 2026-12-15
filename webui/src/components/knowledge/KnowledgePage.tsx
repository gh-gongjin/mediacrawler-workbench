import { useEffect, useMemo, useState } from 'react'
import { useTranslation } from 'react-i18next'
import {
  ArrowLeftRight,
  ChevronDown,
  LayoutGrid,
  LibraryBig,
  ListChecks,
  Loader2,
  Plus,
  RefreshCw,
  X,
} from 'lucide-react'
import { toast } from 'sonner'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { useDebouncedValue } from '@/hooks/useCrawler'
import {
  useDeleteKnowledgeCreator,
  useDeletePoolItem,
  useKnowledgeOverview,
  useKnowledgePool,
  useKnowledgeWorks,
  usePatchPoolItem,
  useSyncKnowledgeCreator,
} from '@/hooks/useKnowledge'
import { getApiErrorMessage } from '@/lib/apiError'
import { readLocal, writeLocal } from '@/lib/storage'
import { cn } from '@/lib/utils'
import type { KBCreator, KBPoolItem, KBScope, PoolStatus } from '@/types/knowledge'
import {
  AddCreatorDialog,
  CUSTOM_COUNT_MAX,
  CUSTOM_DAYS_MAX,
  SCOPES,
} from './AddCreatorDialog'
import { AnalysisView } from './AnalysisView'
import { CardPanel } from './CardPanel'
import { CreatorRail, creatorKey } from './CreatorRail'
import { IdeaDialog, type OutlinePayload } from './IdeaDialog'
import { PoolView } from './PoolView'
import { WorksPanel, type KBWorkFilter, type KBLayout } from './WorksPanel'

const SELECTED_KEY = 'kb_selected_creator'
const VIEW_KEY = 'kb_view'
const LAYOUT_KEY = 'kb_layout'

type KBView = 'works' | 'analysis' | 'pool'

function initialView(): KBView {
  const stored = readLocal(VIEW_KEY)
  return stored === 'analysis' || stored === 'pool' ? stored : 'works'
}

function initialLayout(): KBLayout {
  return readLocal(LAYOUT_KEY) === 'grid' ? 'grid' : 'list'
}

function formatSyncTime(value?: string): string {
  if (!value) return '—'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return value
  return date.toLocaleString()
}

interface KnowledgePageProps {
  onGoVoices?: () => void
}

export function KnowledgePage({ onGoVoices }: KnowledgePageProps = {}) {
  const { t } = useTranslation('knowledge')
  const { t: tc } = useTranslation()

  const overview = useKnowledgeOverview()
  const creators = overview.data?.creators ?? []
  const platforms = overview.data?.platforms ?? []

  const [selectedKey, setSelectedKey] = useState<string | null>(() => readLocal(SELECTED_KEY))
  const [view, setView] = useState<KBView>(initialView)
  const [layout, setLayout] = useState<KBLayout>(initialLayout)
  const [filter, setFilter] = useState<KBWorkFilter>({ kind: 'all', hot: false, q: '' })
  const [searchInput, setSearchInput] = useState('')
  const debouncedSearch = useDebouncedValue(searchInput.trim(), 300)
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [addOpen, setAddOpen] = useState(false)
  const [removeTarget, setRemoveTarget] = useState<KBCreator | null>(null)
  const [outline, setOutline] = useState<OutlinePayload | null>(null)
  const [scopeMenu, setScopeMenu] = useState(false)
  const [draftScope, setDraftScope] = useState<KBScope>('all')
  const [customUnit, setCustomUnit] = useState<'days' | 'count'>('days')
  const [customValue, setCustomValue] = useState('30')

  const creator = useMemo(() => {
    if (creators.length === 0) return undefined
    return creators.find((item) => creatorKey(item) === selectedKey) ?? creators[0]
  }, [creators, selectedKey])

  useEffect(() => {
    if (!creator) return
    const key = creatorKey(creator)
    if (key !== selectedKey) {
      setSelectedKey(key)
      writeLocal(SELECTED_KEY, key)
    }
  }, [creator, selectedKey])

  useEffect(() => {
    setFilter((current) =>
      current.q === debouncedSearch ? current : { ...current, q: debouncedSearch },
    )
  }, [debouncedSearch])

  useEffect(() => {
    if (!scopeMenu) return
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setScopeMenu(false)
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [scopeMenu])

  const worksQuery = useKnowledgeWorks(
    creator?.platform,
    creator?.creator_id,
    filter,
    Boolean(creator),
  )
  const pool = useKnowledgePool()
  const poolItems = pool.data ?? []

  const syncCreator = useSyncKnowledgeCreator()
  const deleteCreator = useDeleteKnowledgeCreator()
  const patchPool = usePatchPoolItem()
  const deletePool = useDeletePoolItem()

  const works = (worksQuery.data?.pages ?? []).flatMap((page) => page.items)
  const summary = worksQuery.data?.pages?.[0]?.summary
  const totalWorks = worksQuery.data?.pages?.[0]?.total ?? creator?.work_count ?? 0

  useEffect(() => {
    if (view !== 'works') return
    if (!works.length) {
      if (selectedId) setSelectedId(null)
      return
    }
    if (!selectedId || !works.some((item) => item.content_id === selectedId)) {
      setSelectedId(works[0].content_id)
    }
  }, [works, selectedId, view])

  const switchCreator = (next: KBCreator) => {
    const key = creatorKey(next)
    setSelectedKey(key)
    writeLocal(SELECTED_KEY, key)
    setSelectedId(null)
    setFilter({ kind: 'all', hot: false, q: '' })
    setSearchInput('')
    setScopeMenu(false)
  }

  const changeView = (next: KBView) => {
    setView(next)
    writeLocal(VIEW_KEY, next)
  }

  const changeLayout = (next: KBLayout) => {
    setLayout(next)
    writeLocal(LAYOUT_KEY, next)
  }

  const handleSync = async (
    scope?: KBScope,
    custom?: { days?: number; count?: number },
  ) => {
    if (!creator) return
    try {
      const result = await syncCreator.mutateAsync({
        platform: creator.platform,
        creatorId: creator.creator_id,
        scope,
        custom,
      })
      if (result.fetch) {
        toast.success(t('owner.syncStarted'))
      } else {
        toast.success(t('owner.syncLocal', { count: result.local_works }))
      }
    } catch (error) {
      toast.error(getApiErrorMessage(error))
    }
  }

  const scopeLabelOf = (item: KBCreator) => {
    if (item.scope === 'custom') {
      if (item.custom_count) return t('owner.scopeCustomCount', { count: item.custom_count })
      if (item.custom_days) return t('owner.scopeCustomDays', { days: item.custom_days })
    }
    return t(`add.scope.${item.scope || 'all'}.title`)
  }

  const toggleScopeMenu = () => {
    if (scopeMenu) {
      setScopeMenu(false)
      return
    }
    if (!creator) return
    setDraftScope(creator.scope === 'custom' ? 'custom' : creator.scope || 'all')
    const unit = creator.scope === 'custom' && creator.custom_count ? 'count' : 'days'
    setCustomUnit(unit)
    setCustomValue(
      String(
        (unit === 'count' ? creator.custom_count : creator.custom_days) ||
          (unit === 'count' ? 100 : 30),
      ),
    )
    setScopeMenu(true)
  }

  const chooseScope = (item: KBScope) => {
    setDraftScope(item)
    if (item === 'custom') return
    setScopeMenu(false)
    void handleSync(item)
  }

  const customLimit = customUnit === 'days' ? CUSTOM_DAYS_MAX : CUSTOM_COUNT_MAX
  const customNumber = Number(customValue)
  const customValid =
    Number.isInteger(customNumber) && customNumber >= 1 && customNumber <= customLimit

  const applyCustomScope = () => {
    if (!customValid) return
    setScopeMenu(false)
    void handleSync(
      'custom',
      customUnit === 'days' ? { days: customNumber } : { count: customNumber },
    )
  }

  const handleRemove = async () => {
    if (!removeTarget) return
    try {
      await deleteCreator.mutateAsync({
        platform: removeTarget.platform,
        creatorId: removeTarget.creator_id,
      })
      toast.success(t('owner.removed'))
      setRemoveTarget(null)
      setSelectedKey(null)
      setScopeMenu(false)
    } catch (error) {
      toast.error(getApiErrorMessage(error))
    }
  }

  const changePoolStatus = async (item: KBPoolItem, status: PoolStatus) => {
    try {
      await patchPool.mutateAsync({ id: item.id, status })
    } catch (error) {
      toast.error(getApiErrorMessage(error))
    }
  }

  const removePool = async (item: KBPoolItem) => {
    try {
      await deletePool.mutateAsync(item.id)
    } catch (error) {
      toast.error(getApiErrorMessage(error))
    }
  }

  const clearDone = async () => {
    const targets = poolItems.filter((item) => item.status === 'done')
    for (const item of targets) {
      await removePool(item)
    }
  }

  const openIdeaFromPool = (item: KBPoolItem) => {
    setOutline({
      title: item.title,
      hook: item.hook,
      refs: item.refs ?? [],
      score: item.score,
      creator: item.creator,
      platform: item.platform,
    })
  }

  const syncing = Boolean(creator?.syncing)
  const progress = creator?.sync_progress
  const progressPct =
    progress && progress.total > 0
      ? Math.min(100, Math.round((progress.done / progress.total) * 100))
      : 0

  return (
    <div className="flex h-full min-h-0 flex-col">
      <header className="flex flex-none flex-wrap items-start justify-between gap-3 px-5 pb-3.5 pt-6 lg:px-7 lg:pt-7">
        <div className="flex min-w-0 items-start gap-2.5">
          <span className="mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-ink text-app-surface">
            <LibraryBig className="h-4 w-4" />
          </span>
          <div className="min-w-0">
            <h1 className="text-[17px] font-semibold tracking-tight text-ink">
              {t('page.title')}
            </h1>
            <p className="mt-0.5 text-[11.5px] text-ink-muted">{t('page.description')}</p>
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-3">
          <span className="text-[11px] text-ink-faint">
            {t('page.lastSync')}{' '}
            <b className="font-mono font-normal text-ink-secondary">
              {formatSyncTime(overview.data?.recent_sync_at)}
            </b>
          </span>
          <Button
            type="button"
            size="sm"
            onClick={() => setAddOpen(true)}
            className="h-[30px] gap-1 px-2.5 text-[12px]"
          >
            <Plus className="h-3.5 w-3.5" />
            {t('page.addCreator')}
          </Button>
        </div>
      </header>

      <div className="flex min-h-0 flex-1 border-t border-line">
        <CreatorRail
          creators={creators}
          storage={overview.data?.storage}
          selectedKey={creator ? creatorKey(creator) : null}
          onSelect={switchCreator}
          onAdd={() => setAddOpen(true)}
          onRemove={setRemoveTarget}
        />

        <div className="flex min-w-0 flex-1 flex-col">
          {!creator ? (
            <div className="flex flex-1 flex-col items-center justify-center gap-2 px-6 text-center">
              <LibraryBig className="h-6 w-6 text-ink-faint" />
              <p className="text-[13px] font-medium text-ink-secondary">
                {t('page.emptyTitle')}
              </p>
              <p className="max-w-[420px] text-[11.5px] leading-5 text-ink-faint">
                {t('page.emptyHint')}
              </p>
              <Button
                type="button"
                size="sm"
                onClick={() => setAddOpen(true)}
                className="mt-1 gap-1"
              >
                <Plus className="h-3.5 w-3.5" />
                {t('page.addCreator')}
              </Button>
            </div>
          ) : (
            <>
              <section className="flex flex-none items-start gap-2.5 border-b border-line px-3.5 py-2.5">
                <span className="flex h-9 w-9 flex-shrink-0 items-center justify-center overflow-hidden rounded-full bg-app-surface-3 text-[13px] font-medium text-ink-secondary">
                  {creator.avatar ? (
                    <img
                      src={creator.avatar}
                      alt=""
                      loading="lazy"
                      referrerPolicy="no-referrer"
                      className="h-full w-full object-cover"
                    />
                  ) : (
                    String(creator.nickname || '?').slice(0, 1)
                  )}
                </span>
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-center gap-1.5">
                    <h2 className="truncate text-[14px] font-semibold text-ink">
                      {creator.nickname || creator.creator_id}
                    </h2>
                    <span className="rounded border border-line px-1 py-px text-[9.5px] text-ink-muted">
                      {tc(`platform.${creator.platform}`, { defaultValue: creator.platform })}
                    </span>
                    {creator.warning && (
                      <em className="not-italic text-[10.5px] text-warn">
                        {creator.warning}
                      </em>
                    )}
                    {creator.error && (
                      <em className="not-italic text-[10.5px] text-bad">
                        {creator.error}
                      </em>
                    )}
                  </div>
                  <p className="mt-0.5 text-[10.5px] text-ink-faint">
                    {t('owner.worksArchived', { total: totalWorks })} ·{' '}
                    {t('owner.syncAt')}{' '}
                    {formatSyncTime(creator.last_sync_at)}
                  </p>
                </div>
                <div className="flex flex-shrink-0 items-center gap-3.5">
                  <div className="text-right">
                    <div className="text-[9.5px] text-ink-faint">{t('owner.avgRate')}</div>
                    <div className="font-mono text-[13px] font-semibold text-ink">
                      {(summary?.avg_rate ?? 0).toFixed(1)}
                      <em className="ml-0.5 text-[9.5px] font-normal not-italic text-ink-muted">
                        %
                      </em>
                    </div>
                  </div>
                  <div className="text-right">
                    <div className="text-[9.5px] text-ink-faint">{t('owner.hitRate')}</div>
                    <div className="font-mono text-[13px] font-semibold text-ink">
                      {(summary?.hit_rate ?? 0).toFixed(1)}
                      <em className="ml-0.5 text-[9.5px] font-normal not-italic text-ink-muted">
                        %
                      </em>
                    </div>
                  </div>
                  <div className="text-right">
                    <div className="text-[9.5px] text-ink-faint">{t('owner.recent30')}</div>
                    <div className="font-mono text-[13px] font-semibold text-ink">
                      {summary?.recent30 ?? 0}
                      <em className="ml-0.5 text-[9.5px] font-normal not-italic text-ink-muted">
                        {t('owner.unitWorks')}
                      </em>
                    </div>
                  </div>
                </div>
                <div className="relative flex flex-shrink-0 items-center">
                  <div className="inline-flex overflow-hidden rounded-md border border-line-strong bg-app-surface">
                    <button
                      type="button"
                      disabled={syncCreator.isPending || syncing}
                      onClick={() => void handleSync()}
                      className="inline-flex h-[28px] items-center gap-1 px-2 text-[11.5px] text-ink transition-colors hover:bg-app-surface-2 disabled:cursor-not-allowed disabled:opacity-40"
                    >
                      {syncCreator.isPending || syncing ? (
                        <Loader2 className="h-3.5 w-3.5 animate-spin" />
                      ) : (
                        <RefreshCw className="h-3.5 w-3.5" />
                      )}
                      {syncing ? t('owner.syncing') : t('owner.syncNow')}
                    </button>
                    <button
                      type="button"
                      title={t('owner.scopeTitle')}
                      aria-label={t('owner.scopeTitle')}
                      aria-haspopup="menu"
                      aria-expanded={scopeMenu}
                      disabled={syncCreator.isPending || syncing}
                      onClick={toggleScopeMenu}
                      className="inline-flex h-[28px] w-6 items-center justify-center border-l border-line-strong text-ink-muted transition-colors hover:bg-app-surface-2 hover:text-ink disabled:cursor-not-allowed disabled:opacity-40"
                    >
                      <ChevronDown className="h-3.5 w-3.5" />
                    </button>
                  </div>
                  {scopeMenu && (
                    <>
                      <div
                        aria-hidden="true"
                        onClick={() => setScopeMenu(false)}
                        className="fixed inset-0 z-10"
                      />
                      <div
                        role="menu"
                        aria-label={t('owner.scopeTitle')}
                        className="absolute right-0 top-[32px] z-20 w-[276px] overflow-hidden rounded-lg border border-line bg-app-surface shadow-pop"
                      >
                        <div className="flex items-center justify-between gap-2 border-b border-line px-2.5 py-1.5">
                          <span className="text-[10.5px] font-medium text-ink-secondary">
                            {t('owner.scopeTitle')}
                          </span>
                          <span className="truncate text-[10.5px] text-ink-faint">
                            {t('owner.scopeCurrent')} {scopeLabelOf(creator)}
                          </span>
                        </div>
                        <div className="py-1">
                          {SCOPES.map((item) => (
                            <button
                              key={item}
                              type="button"
                              role="menuitemradio"
                              aria-checked={draftScope === item}
                              onClick={() => chooseScope(item)}
                              className={cn(
                                'flex w-full items-start gap-2 px-2.5 py-1.5 text-left transition-colors',
                                draftScope === item ? 'bg-ink/[0.05]' : 'hover:bg-ink/[0.035]',
                              )}
                            >
                              <span
                                className={cn(
                                  'mt-[3px] flex h-3 w-3 flex-shrink-0 items-center justify-center rounded-full border',
                                  draftScope === item ? 'border-ink bg-ink' : 'border-line-strong',
                                )}
                              >
                                {draftScope === item && (
                                  <span className="h-1 w-1 rounded-full bg-app-surface" />
                                )}
                              </span>
                              <span className="min-w-0 flex-1">
                                <span className="block text-[12px] font-medium text-ink">
                                  {t(`add.scope.${item}.title`)}
                                </span>
                                <span className="block text-[10.5px] leading-4 text-ink-faint">
                                  {item === 'custom' && creator.scope === 'custom'
                                    ? scopeLabelOf(creator)
                                    : t(`add.scope.${item}.desc`)}
                                </span>
                              </span>
                            </button>
                          ))}
                        </div>
                        {draftScope === 'custom' && (
                          <div className="border-t border-line bg-app-surface-2 px-2.5 py-2">
                            <div className="flex items-center gap-1.5">
                              <div className="inline-flex rounded-md border border-line bg-app-surface p-0.5">
                                {(['days', 'count'] as const).map((unit) => (
                                  <button
                                    key={unit}
                                    type="button"
                                    onClick={() => setCustomUnit(unit)}
                                    className={cn(
                                      'rounded-[5px] px-2 py-1 text-[11.5px] transition-colors',
                                      customUnit === unit
                                        ? 'bg-app-surface-3 font-medium text-ink'
                                        : 'text-ink-muted hover:text-ink',
                                    )}
                                  >
                                    {unit === 'days'
                                      ? t('add.scope.custom.byDays')
                                      : t('add.scope.custom.byCount')}
                                  </button>
                                ))}
                              </div>
                              <div className="flex items-center gap-1 rounded-md border border-line bg-app-surface px-2 py-1">
                                <input
                                  aria-label={t('add.scope.custom.valueAria')}
                                  inputMode="numeric"
                                  value={customValue}
                                  onChange={(event) =>
                                    setCustomValue(
                                      event.target.value.replace(/[^\d]/g, '').slice(0, 5),
                                    )
                                  }
                                  className="w-12 bg-transparent text-right text-[12.5px] text-ink outline-none"
                                />
                                <span className="text-[11px] text-ink-muted">
                                  {customUnit === 'days'
                                    ? t('add.scope.custom.daysUnit')
                                    : t('add.scope.custom.countUnit')}
                                </span>
                              </div>
                            </div>
                            <p className="mt-1 text-[10.5px] leading-4 text-ink-faint">
                              {t('add.scope.custom.hint', { max: customLimit })}
                            </p>
                            <Button
                              type="button"
                              size="sm"
                              disabled={!customValid}
                              onClick={applyCustomScope}
                              className="mt-1.5 h-[28px] w-full text-[11.5px]"
                            >
                              {t('owner.scopeApply')}
                            </Button>
                          </div>
                        )}
                      </div>
                    </>
                  )}
                </div>
              </section>

              {syncing && (
                <div className="flex flex-none items-center gap-2 border-b border-line bg-app-surface-2 px-3.5 py-1.5">
                  <span className="text-[10.5px] text-ink-muted">
                    {progress?.label || t('owner.syncing')}
                    {progress && progress.total > 0
                      ? ` · ${progress.done}/${progress.total}`
                      : ''}
                  </span>
                  <span className="h-1.5 min-w-0 flex-1 overflow-hidden rounded-full bg-app-surface-3">
                    <span
                      className="block h-full rounded-full bg-info transition-[width]"
                      style={{ width: `${Math.max(3, progressPct)}%` }}
                    />
                  </span>
                  <span className="font-mono text-[10px] text-ink-faint">{progressPct}%</span>
                </div>
              )}

              <div className="flex flex-none items-center gap-2 border-b border-line px-3.5 py-1.5">
                <div
                  className="inline-flex rounded-lg border border-line bg-app-surface-2 p-0.5"
                  role="tablist"
                  aria-label={t('view.aria')}
                >
                  {(
                    [
                      { key: 'works', label: t('view.works'), icon: LayoutGrid },
                      { key: 'analysis', label: t('view.analysis'), icon: ArrowLeftRight },
                      { key: 'pool', label: t('view.pool'), icon: ListChecks },
                    ] as const
                  ).map((item) => {
                    const Icon = item.icon
                    return (
                      <button
                        key={item.key}
                        type="button"
                        role="tab"
                        aria-selected={view === item.key}
                        onClick={() => changeView(item.key)}
                        className={cn(
                          'inline-flex items-center gap-1 rounded-[6px] px-2.5 py-1 text-[11.5px] transition-colors',
                          view === item.key
                            ? 'bg-app-surface-3 font-medium text-ink'
                            : 'text-ink-muted hover:text-ink',
                        )}
                      >
                        <Icon className="h-3 w-3" />
                        {item.label}
                        {item.key === 'pool' && poolItems.length > 0 && (
                          <em className="rounded bg-ink/10 px-1 not-italic text-[10px] text-ink-secondary">
                            {poolItems.length}
                          </em>
                        )}
                      </button>
                    )
                  })}
                </div>
                {view !== 'analysis' && (
                  <span className="ml-auto text-[10.5px] text-ink-faint">
                    {view === 'works' ? t('view.hintWorks') : t('view.hintPool')}
                  </span>
                )}
              </div>

              {view === 'works' && (
                <div className="flex min-h-0 flex-1">
                  <WorksPanel
                    query={worksQuery}
                    filter={filter}
                    searchInput={searchInput}
                    onFilterChange={setFilter}
                    onSearchInput={setSearchInput}
                    layout={layout}
                    onLayoutChange={changeLayout}
                    selectedId={selectedId}
                    onSelect={(work) => setSelectedId(work.content_id)}
                    hotDisabled={(summary?.hit_count ?? 0) === 0}
                  />
                  <CardPanel
                    platform={creator.platform}
                    contentId={selectedId}
                    creatorName={creator.nickname}
                    onIdea={({ card, work }) =>
                      setOutline({
                        title: work.title || card.hook,
                        hook: card.hook,
                        refs: [
                          {
                            content_id: String(work.content_id),
                            title: work.title || '',
                            vs: 0,
                            rate: Number(card.compare?.current || 0),
                          },
                        ],
                        creator: creator.nickname,
                        platform: creator.platform,
                        steps: card.struct,
                      })
                    }
                  />
                </div>
              )}

              {view === 'analysis' && (
                <div className="flex min-h-0 flex-1 flex-col">
                  <AnalysisView
                    platform={creator.platform}
                    creatorId={creator.creator_id}
                    enabled={Boolean(creator)}
                    onIdea={(payload) =>
                      setOutline({
                        title: payload.title,
                        hook: payload.hook,
                        refs: payload.refs,
                        score: payload.score,
                        creator: creator.nickname,
                        platform: creator.platform,
                      })
                    }
                  />
                </div>
              )}

              {view === 'pool' && (
                <div className="flex min-h-0 flex-1 flex-col">
                  <PoolView
                    items={poolItems}
                    loading={pool.isPending}
                    onStatus={(item, status) => void changePoolStatus(item, status)}
                    onRemove={(item) => void removePool(item)}
                    onClearDone={() => void clearDone()}
                    onOutline={openIdeaFromPool}
                  />
                </div>
              )}
            </>
          )}
        </div>
      </div>

      <AddCreatorDialog open={addOpen} onOpenChange={setAddOpen} platforms={platforms} />

      <IdeaDialog payload={outline} onClose={() => setOutline(null)} onGoVoices={onGoVoices} />

      <Dialog open={Boolean(removeTarget)} onOpenChange={(open) => !open && setRemoveTarget(null)}>
        <DialogContent className="max-w-[420px] gap-3 p-5">
          <DialogHeader>
            <DialogTitle>{t('remove.title')}</DialogTitle>
            <DialogDescription>
              {t('remove.desc', { name: removeTarget?.nickname || removeTarget?.creator_id || '' })}
            </DialogDescription>
          </DialogHeader>
          <DialogFooter className="gap-2">
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={() => setRemoveTarget(null)}
            >
              {t('remove.cancel')}
            </Button>
            <Button
              type="button"
              variant="destructive"
              size="sm"
              disabled={deleteCreator.isPending}
              onClick={() => void handleRemove()}
              className="gap-1"
            >
              {deleteCreator.isPending ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <X className="h-3.5 w-3.5" />
              )}
              {t('remove.confirm')}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  )
}
