import { useEffect, useRef, useState } from 'react'
import { ChevronDown, FolderOpen, Info, Play } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { cn } from '@/lib/utils'
import {
  BUDGET_STEPS,
  RESOLUTIONS,
  length,
  resolutionLabel,
  type OutputKind,
  type Ratio,
} from './utils'

export type MixMode = 'blur' | 'black' | 'skip'

interface Props {
  kind: OutputKind
  ratio: Ratio
  budget: number
  resolution: string
  mix: MixMode
  subs: boolean
  hookFirst: boolean
  pickedCount: number
  pickedDuration: number
  minDur: number
  maxDur: number
  sourceCount: number
  /** 池子里一共几条素材，用来显示「1/2」这种口径 */
  sourceTotal: number
  /** 出片中：按钮显示进度并禁用，避免连点建两个任务 */
  rendering: boolean
  renderProgress: number
  outputDir: string
  onKind: (kind: OutputKind) => void
  onRatio: (ratio: Ratio) => void
  onBudget: (budget: number) => void
  onResolution: (value: string) => void
  onMix: (mix: MixMode) => void
  onSubs: (value: boolean) => void
  onHookFirst: (value: boolean) => void
  onStart: () => void
  onOpenOutputs: () => void
}

function Segmented<T extends string | number>({
  value,
  options,
  disabledValues,
  onChange,
  labelOf,
}: {
  value: T
  options: T[]
  disabledValues?: T[]
  onChange: (value: T) => void
  labelOf: (value: T) => string
}) {
  return (
    <div className="flex gap-0.5 rounded-lg bg-app-surface-3 p-0.5">
      {options.map((option) => {
        const disabled = disabledValues?.includes(option) ?? false
        return (
          <button
            key={String(option)}
            type="button"
            disabled={disabled}
            onClick={() => onChange(option)}
            className={cn(
              'h-[26px] flex-1 rounded-md text-[11.5px] transition-colors',
              value === option
                ? 'bg-app-surface font-semibold text-ink shadow-sm'
                : 'text-ink-muted hover:text-ink',
              disabled && 'cursor-not-allowed opacity-40 hover:text-ink-muted',
            )}
          >
            {labelOf(option)}
          </button>
        )
      })}
    </div>
  )
}

function Switch({ on, onToggle, label }: { on: boolean; onToggle: () => void; label: string }) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={on}
      aria-label={label}
      onClick={onToggle}
      className={cn(
        'relative h-[19px] w-[34px] flex-none rounded-full transition-colors',
        on ? 'bg-ink' : 'bg-line-strong',
      )}
    >
      <span
        className={cn(
          // 没有 left-0 时绝对定位会落到静态位置，圆点会跑到胶囊外面去
          'absolute left-0 top-0.5 h-[15px] w-[15px] rounded-full bg-app-surface shadow transition-transform',
          on ? 'translate-x-[17px]' : 'translate-x-0.5',
        )}
      />
    </button>
  )
}

export function SettingsPanel({
  kind,
  ratio,
  budget,
  resolution,
  mix,
  subs,
  hookFirst,
  pickedCount,
  pickedDuration,
  minDur,
  maxDur,
  sourceCount,
  sourceTotal,
  rendering,
  renderProgress,
  outputDir,
  onKind,
  onRatio,
  onBudget,
  onResolution,
  onMix,
  onSubs,
  onHookFirst,
  onStart,
  onOpenOutputs,
}: Props) {
  const { t } = useTranslation('highlights')
  const [resOpen, setResOpen] = useState(false)
  const resRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    if (!resOpen) return
    const onDown = (event: MouseEvent) => {
      if (!resRef.current?.contains(event.target as Node)) setResOpen(false)
    }
    document.addEventListener('mousedown', onDown)
    return () => document.removeEventListener('mousedown', onDown)
  }, [resOpen])

  const isComp = kind === 'comp'
  const options = RESOLUTIONS.filter(
    (item) => item.ratio === 'both' || item.ratio === ratio,
  )
  const remaining = Math.max(0, budget - pickedDuration)
  const canStart = pickedCount > 0 && !rendering

  return (
    <aside className="flex min-h-0 flex-col">
      <section className="flex min-h-0 flex-1 flex-col overflow-hidden rounded-xl border border-line bg-app-surface shadow-card">
        <div className="flex flex-none items-center justify-between border-b border-line px-3.5 py-3">
          <h2 className="text-[13px] font-semibold text-ink">{t('settings.title')}</h2>
        </div>

        <div className="flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto px-3.5 py-3">
          <div className="flex flex-col gap-1.5">
            <span className="text-[11.5px] font-semibold text-ink-secondary">
              {t('settings.kind')}
            </span>
            <Segmented
              value={kind}
              options={['clips', 'comp'] as OutputKind[]}
              onChange={onKind}
              labelOf={(value) => t(`settings.${value}`)}
            />
            <p className="text-[10.5px] leading-[1.5] text-ink-faint">
              {isComp ? t('settings.kindComp') : t('settings.kindClips')}
            </p>
          </div>

          <div className="flex flex-col gap-1.5">
            <span className="text-[11.5px] font-semibold text-ink-secondary">
              {t('settings.ratio')}
            </span>
            <Segmented
              value={ratio}
              options={['v', 'h'] as Ratio[]}
              disabledValues={isComp ? [] : ['h']}
              onChange={onRatio}
              labelOf={(value) =>
                value === 'v' ? t('settings.vertical') : t('settings.horizontal')
              }
            />
            {!isComp && (
              <p className="text-[10.5px] leading-[1.5] text-ink-faint">{t('settings.ratioLocked')}</p>
            )}
          </div>

          {isComp && (
            <div className="flex flex-col gap-1.5">
              <span className="text-[11.5px] font-semibold text-ink-secondary">
                {t('settings.budget')}
              </span>
              <Segmented
                value={budget}
                options={[...BUDGET_STEPS]}
                onChange={onBudget}
                labelOf={(value) => `${value}s`}
              />
            </div>
          )}

          <div className="flex flex-col gap-1.5">
            <span className="text-[11.5px] font-semibold text-ink-secondary">
              {t('settings.resolution')}
            </span>
            <div ref={resRef} className="relative">
              <button
                type="button"
                onClick={() => setResOpen((open) => !open)}
                className="flex h-[30px] w-full items-center justify-between rounded-md border border-line bg-app-surface-2 px-2 text-[12px] text-ink hover:border-line-strong"
              >
                <span>{resolutionLabel(resolution)}</span>
                <ChevronDown className="h-3 w-3 text-ink-faint" />
              </button>
              {resOpen && (
                <div className="absolute left-0 right-0 top-[calc(100%+4px)] z-20 rounded-[9px] border border-line bg-app-surface p-1 shadow-lg">
                  {options.map((item) => (
                    <button
                      key={item.value}
                      type="button"
                      onClick={() => {
                        onResolution(item.value)
                        setResOpen(false)
                      }}
                      className={cn(
                        'flex w-full items-baseline gap-1.5 rounded-md px-2 py-1.5 text-left text-[12px]',
                        resolution === item.value
                          ? 'bg-app-surface-3 font-semibold text-ink'
                          : 'text-ink-secondary hover:bg-app-surface-2',
                      )}
                    >
                      {item.label}
                      <small className="ml-auto text-[10.5px] font-normal text-ink-faint">
                        {item.note}
                      </small>
                    </button>
                  ))}
                </div>
              )}
            </div>
          </div>

          <div className="flex flex-col gap-1.5">
            <span className="text-[11.5px] font-semibold text-ink-secondary">{t('settings.mix')}</span>
            <Segmented
              value={mix}
              options={['blur', 'black', 'skip'] as MixMode[]}
              onChange={onMix}
              labelOf={(value) => t(`settings.mix${value[0].toUpperCase()}${value.slice(1)}`)}
            />
            <p className="text-[10.5px] leading-[1.5] text-ink-faint">{t('settings.mixHint')}</p>
          </div>

          <div className="flex items-start justify-between gap-2.5">
            <span className="flex flex-col gap-0.5 text-[11.5px] font-semibold text-ink-secondary">
              {t('settings.subs')}
              <small className="text-[10.5px] font-normal leading-[1.5] text-ink-faint">
                {ratio === 'v' ? t('settings.subsForced') : t('settings.subsHint')}
              </small>
            </span>
            <Switch on={subs} onToggle={() => onSubs(!subs)} label={t('settings.subs')} />
          </div>

          {isComp && (
            <div className="flex items-start justify-between gap-2.5">
              <span className="flex flex-col gap-0.5 text-[11.5px] font-semibold text-ink-secondary">
                {t('settings.hookFirst')}
                <small className="text-[10.5px] font-normal leading-[1.5] text-ink-faint">
                  {t('settings.hookFirstHint')}
                </small>
              </span>
              <Switch
                on={hookFirst}
                onToggle={() => onHookFirst(!hookFirst)}
                label={t('settings.hookFirst')}
              />
            </div>
          )}

          <div className="flex flex-col gap-1.5 border-t border-line pt-2.5 text-[11.5px] text-ink-muted">
            {isComp && (
              <div className="flex justify-between">
                <span>{t('settings.summary.source')}</span>
                <b className="font-semibold text-ink">
                  {sourceCount}
                  <span className="font-normal text-ink-faint">/{sourceTotal}</span>
                </b>
              </div>
            )}
            <div className="flex justify-between">
              <span>{t('settings.summary.segments')}</span>
              <b className="font-semibold text-ink">
                {t('settings.segmentsValue', { count: pickedCount })}
              </b>
            </div>
            <div className="flex justify-between">
              <span>
                {isComp ? t('settings.summary.compDuration') : t('settings.summary.clipDuration')}
              </span>
              <b className="font-semibold text-ink">
                {pickedCount === 0
                  ? '—'
                  : isComp
                    ? length(pickedDuration)
                    : `${Math.round(minDur)}–${Math.round(maxDur)}s`}
              </b>
            </div>
            <div className="flex justify-between">
              <span>{t('settings.summary.files')}</span>
              <b className="font-semibold text-ink">
                {pickedCount === 0
                  ? '—'
                  : isComp
                    ? t('settings.filesComp', { count: pickedCount })
                    : t('settings.filesClips', { count: pickedCount })}
              </b>
            </div>
            <div className="flex justify-between">
              <span>{t('settings.summary.spec')}</span>
              <b className="font-semibold text-ink">
                {resolution === 'source'
                  ? RESOLUTIONS[3].label
                  : resolution.replace('x', '×')}{' '}
                · 30fps
              </b>
            </div>
          </div>

          <div className="flex flex-col gap-2">
            <button
              type="button"
              data-start={canStart ? '1' : '0'}
              disabled={!canStart}
              onClick={onStart}
              className="flex h-[34px] w-full items-center justify-center gap-1.5 rounded-lg bg-ink text-[12.5px] font-semibold text-app-surface transition-opacity hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-40"
              title={pickedCount === 0 ? t('settings.noPick') : undefined}
            >
              <Play className="h-3.5 w-3.5" />
              {rendering
                ? t('settings.rendering', { progress: renderProgress })
                : isComp
                  ? t('settings.startComp')
                  : t('settings.startClips', { count: pickedCount })}
            </button>

            <p className="flex items-start gap-1.5 rounded-md bg-info-soft px-2 py-1.5 text-[11px] leading-[1.5] text-info">
              <Info className="mt-px h-3 w-3 flex-none" />
              <span>
                {subs
                  ? t('settings.subsNotice')
                  : !isComp
                    ? t('settings.clipsNotice')
                    : pickedCount > 0 && remaining > 0
                      ? t('settings.compShort', { rest: Math.round(remaining), budget })
                      : t('settings.compNotice')}
              </span>
            </p>
          </div>

          <div className="flex flex-col gap-1.5">
            <span className="text-[11.5px] font-semibold text-ink-secondary">
              {t('settings.outputDir')}
            </span>
            <div className="flex items-center gap-1.5 rounded-md border border-line bg-app-surface-2 px-2 py-1.5">
              <FolderOpen className="h-3.5 w-3.5 flex-none text-ink-faint" />
              <code className="min-w-0 flex-1 truncate font-mono text-[11px] text-ink-secondary" title={outputDir}>
                {outputDir || 'data/highlights'}
              </code>
              <button
                type="button"
                onClick={onOpenOutputs}
                className="flex-none text-[10.5px] text-info hover:underline"
              >
                {t('settings.open')}
              </button>
            </div>
          </div>
        </div>
      </section>
    </aside>
  )
}
