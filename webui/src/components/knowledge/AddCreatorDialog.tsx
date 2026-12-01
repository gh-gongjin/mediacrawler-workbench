import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { BadgeCheck, Check, Link2, Loader2, Search, UserRound } from 'lucide-react'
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
import { useAddKnowledgeCreator } from '@/hooks/useKnowledge'
import { knowledgeApi } from '@/lib/api'
import { getApiErrorMessage } from '@/lib/apiError'
import { formatCompactNumber } from '@/lib/format'
import { cn } from '@/lib/utils'
import type {
  KBPlatform,
  KBPlatformMeta,
  KBScope,
  KBSearchCandidate,
} from '@/types/knowledge'

interface AddCreatorDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  platforms: KBPlatformMeta[]
}

const URL_PATTERNS: { platform: KBPlatform; pattern: RegExp }[] = [
  { platform: 'dy', pattern: /(?:douyin|iesdouyin)\.com\/(?:share\/)?user\/([A-Za-z0-9_-]+)/i },
  { platform: 'dy', pattern: /sec_uid=([A-Za-z0-9_-]+)/i },
  { platform: 'xhs', pattern: /xiaohongshu\.com\/user\/profile\/([A-Za-z0-9]+)/i },
  { platform: 'bili', pattern: /space\.bilibili\.com\/(\d+)/i },
  { platform: 'zhihu', pattern: /zhihu\.com\/people\/([A-Za-z0-9_-]+)/i },
]

const SHORT_LINK = /(v\.douyin\.com|xhslink\.com|b23\.tv)/i

function detectLink(url: string): { platform: KBPlatform; creatorId: string } | null {
  for (const item of URL_PATTERNS) {
    const match = item.pattern.exec(url)
    if (match?.[1]) return { platform: item.platform, creatorId: match[1] }
  }
  return null
}

export const SCOPES: KBScope[] = ['all', 'since90', 'latest100', 'custom']

export const CUSTOM_DAYS_MAX = 3650
export const CUSTOM_COUNT_MAX = 10000

export function AddCreatorDialog({ open, onOpenChange, platforms }: AddCreatorDialogProps) {
  const { t } = useTranslation('knowledge')
  const { t: tc } = useTranslation()
  const addCreator = useAddKnowledgeCreator()

  const [mode, setMode] = useState<'link' | 'name'>('link')
  const [url, setUrl] = useState('')
  const [platform, setPlatform] = useState<KBPlatform>('dy')
  const [keyword, setKeyword] = useState('')
  const [scope, setScope] = useState<KBScope>('all')
  const [customUnit, setCustomUnit] = useState<'days' | 'count'>('days')
  const [customValue, setCustomValue] = useState('30')
  const [searching, setSearching] = useState(false)
  const [candidates, setCandidates] = useState<KBSearchCandidate[]>([])
  const [picked, setPicked] = useState<KBSearchCandidate | null>(null)
  const [searched, setSearched] = useState(false)
  const [error, setError] = useState('')

  useEffect(() => {
    if (!open) {
      setMode('link')
      setUrl('')
      setKeyword('')
      setCandidates([])
      setPicked(null)
      setSearched(false)
      setError('')
      setScope('all')
      setCustomUnit('days')
      setCustomValue('30')
    }
  }, [open])

  const customLimit = customUnit === 'days' ? CUSTOM_DAYS_MAX : CUSTOM_COUNT_MAX
  const customNumber = Number(customValue)
  const customValid =
    Number.isInteger(customNumber) && customNumber >= 1 && customNumber <= customLimit

  const scopePayload = () => {
    if (scope !== 'custom') return { scope }
    return {
      scope,
      ...(customUnit === 'days'
        ? { custom_days: customNumber }
        : { custom_count: customNumber }),
    }
  }

  const metaOf = (key: KBPlatform) => platforms.find((item) => item.key === key)
  const detected = detectLink(url.trim())
  const isShortLink = SHORT_LINK.test(url.trim())

  const runSearch = async (target: KBPlatform, query: string) => {
    const text = query.trim()
    if (!text) {
      setError(t('add.needKeyword'))
      return
    }
    setSearching(true)
    setError('')
    setSearched(true)
    try {
      const { data } = await knowledgeApi.searchCreators(target, text)
      setCandidates(data.candidates ?? [])
    } catch (err) {
      setCandidates([])
      setError(getApiErrorMessage(err))
    } finally {
      setSearching(false)
    }
  }

  const switchPlatform = (next: KBPlatform) => {
    if (next === platform) return
    setPlatform(next)
    setPicked(null)
    setCandidates([])
    setSearched(false)
    setError('')
    if (keyword.trim()) void runSearch(next, keyword)
  }

  const handleConfirm = async () => {
    setError('')
    if (scope === 'custom' && !customValid) {
      setError(t('add.scope.custom.needValue', { max: customLimit }))
      return
    }
    if (mode === 'link') {
      const text = url.trim()
      if (!text) {
        setError(t('add.needUrl'))
        return
      }
      if (!detected && !isShortLink) {
        setError(t('add.unsupportedUrl'))
        return
      }
      try {
        const result = await addCreator.mutateAsync({
          platform: detected?.platform ?? 'dy',
          url: text,
          creator_id: detected?.creatorId,
          ...scopePayload(),
        })
        if (result.sync?.fetch) {
          toast.success(t('add.addedSyncing'))
        } else {
          toast.success(t('add.addedLocal'))
        }
        onOpenChange(false)
      } catch (err) {
        setError(getApiErrorMessage(err))
      }
      return
    }

    if (!picked) {
      setError(t('add.needPick'))
      return
    }
    try {
      const result = await addCreator.mutateAsync({
        platform,
        creator_id: picked.creator_id,
        nickname: picked.nickname,
        ...scopePayload(),
      })
      if (result.sync?.fetch) {
        toast.success(t('add.addedSyncing'))
      } else {
        toast.success(t('add.addedLocal'))
      }
      onOpenChange(false)
    } catch (err) {
      setError(getApiErrorMessage(err))
    }
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-[520px] gap-3 p-5">
        <DialogHeader>
          <DialogTitle>{t('add.title')}</DialogTitle>
          <DialogDescription>{t('add.desc')}</DialogDescription>
        </DialogHeader>

        <div
          className="inline-flex self-start rounded-lg border border-line bg-app-surface-2 p-0.5"
          role="tablist"
          aria-label={t('add.modeAria')}
        >
          {(['link', 'name'] as const).map((item) => (
            <button
              key={item}
              type="button"
              role="tab"
              aria-selected={mode === item}
              onClick={() => {
                setMode(item)
                setError('')
              }}
              className={cn(
                'rounded-[6px] px-3 py-1.5 text-[12.5px] transition-colors',
                mode === item
                  ? 'bg-app-surface-3 font-medium text-ink'
                  : 'text-ink-muted hover:text-ink',
              )}
            >
              {item === 'link' ? t('add.modeLink') : t('add.modeName')}
            </button>
          ))}
        </div>

        {mode === 'link' ? (
          <div className="space-y-1.5">
            <label
              htmlFor="kb-add-url"
              className="block text-[11.5px] font-medium text-ink-secondary"
            >
              {t('add.urlLabel')}
            </label>
            <div className="flex items-center gap-1.5 rounded-md border border-line bg-app-surface px-2.5 py-1.5 focus-within:border-line-strong">
              <Link2 className="h-3.5 w-3.5 flex-shrink-0 text-ink-faint" />
              <input
                id="kb-add-url"
                value={url}
                onChange={(event) => setUrl(event.target.value)}
                placeholder={t('add.urlPlaceholder')}
                className="min-w-0 flex-1 bg-transparent text-[12.5px] text-ink outline-none placeholder:text-ink-faint"
              />
            </div>
            {url.trim() && (
              <p className="flex items-center gap-1 text-[11px] text-ink-muted">
                <BadgeCheck className="h-3 w-3 text-good" />
                {detected
                  ? t('add.detected', {
                      platform: tc(`platform.${detected.platform}`, {
                        defaultValue: detected.platform,
                      }),
                    })
                  : isShortLink
                    ? t('add.shortLink')
                    : t('add.unsupportedUrl')}
              </p>
            )}
          </div>
        ) : (
          <div className="space-y-2">
            <div>
              <span className="mb-1 block text-[11.5px] font-medium text-ink-secondary">
                {t('add.searchPlatform')}
              </span>
              <div className="inline-flex flex-wrap rounded-lg border border-line bg-app-surface-2 p-0.5">
                {platforms.map((item) => {
                  const disabled = !item.search
                  return (
                    <button
                      key={item.key}
                      type="button"
                      disabled={disabled}
                      title={disabled ? t('add.searchUnsupported') : undefined}
                      onClick={() => switchPlatform(item.key)}
                      className={cn(
                        'rounded-[6px] px-2.5 py-1.5 text-[12px] transition-colors',
                        platform === item.key
                          ? 'bg-app-surface-3 font-medium text-ink'
                          : 'text-ink-muted hover:text-ink',
                        disabled &&
                          'cursor-not-allowed text-ink-faint/60 hover:text-ink-faint/60',
                      )}
                    >
                      {tc(`platform.${item.key}`, { defaultValue: item.label })}
                    </button>
                  )
                })}
              </div>
              {!metaOf(platform)?.search && (
                <p className="mt-1 text-[10.5px] text-ink-faint">
                  {t('add.searchUnsupported')}
                </p>
              )}
            </div>
            <div>
              <label
                htmlFor="kb-add-name"
                className="mb-1 block text-[11.5px] font-medium text-ink-secondary"
              >
                {t('add.nameLabel')}
              </label>
              <div className="flex items-center gap-1.5">
                <div className="flex flex-1 items-center gap-1.5 rounded-md border border-line bg-app-surface px-2.5 py-1.5">
                  <Search className="h-3.5 w-3.5 flex-shrink-0 text-ink-faint" />
                  <input
                    id="kb-add-name"
                    value={keyword}
                    onChange={(event) => setKeyword(event.target.value)}
                    onKeyDown={(event) => {
                      if (event.key === 'Enter' && !searching) {
                        void runSearch(platform, keyword)
                      }
                    }}
                    placeholder={t('add.namePlaceholder')}
                    className="min-w-0 flex-1 bg-transparent text-[12.5px] text-ink outline-none placeholder:text-ink-faint"
                  />
                </div>
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  disabled={searching || !metaOf(platform)?.search}
                  onClick={() => void runSearch(platform, keyword)}
                  className="h-[32px] gap-1 px-2.5 text-[12px]"
                >
                  {searching ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  ) : (
                    <Search className="h-3.5 w-3.5" />
                  )}
                  {t('add.search')}
                </Button>
              </div>
            </div>

            <div className="max-h-[210px] overflow-y-auto rounded-md border border-line">
              {searching ? (
                <div className="flex items-center justify-center gap-1.5 py-8 text-[11.5px] text-ink-faint">
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  {t('add.searching')}
                </div>
              ) : candidates.length === 0 ? (
                <div className="py-8 text-center text-[11.5px] text-ink-faint">
                  {searched ? t('add.noCandidates') : t('add.searchHint')}
                </div>
              ) : (
                candidates.map((candidate) => {
                  const active = picked?.creator_id === candidate.creator_id
                  return (
                    <button
                      key={candidate.creator_id}
                      type="button"
                      onClick={() => {
                        setPicked(candidate)
                        setError('')
                      }}
                      className={cn(
                        'flex w-full items-center gap-2 border-b border-line/60 px-2.5 py-2 text-left last:border-0',
                        active ? 'bg-ink/[0.06]' : 'hover:bg-ink/[0.035]',
                      )}
                    >
                      <span className="flex h-7 w-7 flex-shrink-0 items-center justify-center overflow-hidden rounded-full bg-app-surface-3 text-ink-muted">
                        {candidate.avatar ? (
                          <img
                            src={candidate.avatar}
                            alt=""
                            loading="lazy"
                            referrerPolicy="no-referrer"
                            className="h-full w-full object-cover"
                          />
                        ) : (
                          <UserRound className="h-3.5 w-3.5" />
                        )}
                      </span>
                      <span className="min-w-0 flex-1">
                        <span className="block truncate text-[12px] font-medium text-ink">
                          {candidate.nickname || candidate.creator_id}
                        </span>
                        <span className="block truncate text-[10.5px] text-ink-faint">
                          {t('add.candidateMeta', {
                            works: candidate.aweme_count ?? 0,
                            followers: formatCompactNumber(candidate.follower_count ?? 0),
                          })}
                          {candidate.unique_id ? ` · ${candidate.unique_id}` : ''}
                        </span>
                      </span>
                      {active && <Check className="h-3.5 w-3.5 flex-shrink-0 text-info" />}
                    </button>
                  )
                })
              )}
            </div>
            {picked && (
              <p className="flex items-center gap-1 text-[11px] text-ink-muted">
                <BadgeCheck className="h-3 w-3 text-good" />
                {t('add.picked', { name: picked.nickname || picked.creator_id })}
              </p>
            )}
          </div>
        )}

        <div>
          <span className="mb-1.5 block text-[11.5px] font-medium text-ink-secondary">
            {t('add.scopeLabel')}
          </span>
          <div className="space-y-1">
            {SCOPES.map((item) => (
              <button
                key={item}
                type="button"
                onClick={() => setScope(item)}
                className={cn(
                  'flex w-full items-start gap-2 rounded-md border px-2.5 py-1.5 text-left transition-colors',
                  scope === item
                    ? 'border-ink/30 bg-ink/[0.05]'
                    : 'border-line hover:border-line-strong',
                )}
              >
                <span
                  className={cn(
                    'mt-[3px] flex h-3 w-3 flex-shrink-0 items-center justify-center rounded-full border',
                    scope === item ? 'border-ink bg-ink' : 'border-line-strong',
                  )}
                >
                  {scope === item && <span className="h-1 w-1 rounded-full bg-app-surface" />}
                </span>
                <span>
                  <span className="block text-[12px] font-medium text-ink">
                    {t(`add.scope.${item}.title`)}
                  </span>
                  <span className="block text-[10.5px] leading-4 text-ink-faint">
                    {t(`add.scope.${item}.desc`)}
                  </span>
                </span>
              </button>
            ))}
          </div>
          {scope === 'custom' && (
            <div className="mt-1.5 rounded-md border border-line bg-app-surface-2 px-2.5 py-2">
              <div className="flex items-center gap-1.5">
                <div className="inline-flex rounded-md border border-line bg-app-surface p-0.5">
                  {(['days', 'count'] as const).map((unit) => (
                    <button
                      key={unit}
                      type="button"
                      onClick={() => {
                        setCustomUnit(unit)
                        setError('')
                      }}
                      className={cn(
                        'rounded-[5px] px-2 py-1 text-[11.5px] transition-colors',
                        customUnit === unit
                          ? 'bg-app-surface-3 font-medium text-ink'
                          : 'text-ink-muted hover:text-ink',
                      )}
                    >
                      {unit === 'days' ? t('add.scope.custom.byDays') : t('add.scope.custom.byCount')}
                    </button>
                  ))}
                </div>
                <div className="flex items-center gap-1 rounded-md border border-line bg-app-surface px-2 py-1 focus-within:border-line-strong">
                  <input
                    aria-label={t('add.scope.custom.valueAria')}
                    inputMode="numeric"
                    value={customValue}
                    onChange={(event) =>
                      setCustomValue(event.target.value.replace(/[^\d]/g, '').slice(0, 5))
                    }
                    className="w-12 bg-transparent text-right text-[12.5px] text-ink outline-none"
                  />
                  <span className="text-[11px] text-ink-muted">
                    {customUnit === 'days' ? t('add.scope.custom.daysUnit') : t('add.scope.custom.countUnit')}
                  </span>
                </div>
              </div>
              <p className="mt-1 text-[10.5px] leading-4 text-ink-faint">
                {t('add.scope.custom.hint', { max: customLimit })}
              </p>
            </div>
          )}
        </div>

        {error && (
          <p className="rounded-md border border-bad/25 bg-bad-soft px-2.5 py-1.5 text-[11.5px] leading-4 text-bad">
            {error}
          </p>
        )}

        <DialogFooter className="gap-2">
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={() => onOpenChange(false)}
          >
            {t('add.cancel')}
          </Button>
          <Button
            type="button"
            size="sm"
            disabled={addCreator.isPending}
            onClick={() => void handleConfirm()}
            className="gap-1"
          >
            {addCreator.isPending && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
            {t('add.confirm')}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
