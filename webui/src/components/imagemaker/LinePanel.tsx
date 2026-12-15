import { useEffect } from 'react'
import { useQuery } from '@tanstack/react-query'
import { AlignCenter, AlignLeft, AlignRight, Loader2, Plus, RefreshCw, Trash2 } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { loadCustomWatermarkFont } from '@/components/compose/WatermarkStamp'
import { Input } from '@/components/ui/input'
import { Switch } from '@/components/ui/switch'
import { videoComposeApi } from '@/lib/api'
import { cn } from '@/lib/utils'
import type { ImageMakerItem, ImageMakerLine } from '@/types/imageMaker'
import { COLOR_PRESETS, FONT_KEYS, isCustomFontKey, MAX_TEXT } from './utils'

interface Props {
  item: ImageMakerItem | null
  name: string
  lines: ImageMakerLine[]
  selectedLineId: string
  saveState: 'idle' | 'saving' | 'error'
  erasing: boolean
  onRename: (name: string) => void
  onSelectLine: (lineId: string) => void
  onLineChange: (lineId: string, patch: Partial<ImageMakerLine>) => void
  onDeleteLine: (lineId: string) => void
  onAddLine: () => void
  onReprepare: () => void
  onDeleteItem: () => void
}

function miniButton(active = false) {
  return cn(
    'inline-flex h-6 min-w-[22px] items-center justify-center whitespace-nowrap rounded border px-1.5 text-[10.5px] transition-colors',
    active
      ? 'border-info/40 bg-info-soft text-info'
      : 'border-line bg-app-surface text-ink-muted hover:border-line-strong hover:text-ink',
  )
}

export function LinePanel({
  item,
  name,
  lines,
  selectedLineId,
  saveState,
  erasing,
  onRename,
  onSelectLine,
  onLineChange,
  onDeleteLine,
  onAddLine,
  onReprepare,
  onDeleteItem,
}: Props) {
  const { t } = useTranslation('imageMaker')
  const fontsQuery = useQuery({
    queryKey: ['videoCompose', 'watermarkFonts'],
    queryFn: async () => (await videoComposeApi.fonts()).data.fonts,
    staleTime: 60_000,
  })
  const customFonts = (fontsQuery.data ?? []).filter((font) => font.kind === 'custom' && font.available)

  useEffect(() => {
    for (const line of lines) {
      if (isCustomFontKey(line.font)) loadCustomWatermarkFont(line.font)
    }
  }, [lines])

  return (
    <aside className="flex w-[300px] flex-none flex-col border-l border-line bg-app-surface-3">
      {!item ? (
        <div className="flex flex-1 items-center justify-center px-6 text-center text-[11.5px] leading-[1.7] text-ink-faint">
          {t('panelEmpty')}
        </div>
      ) : (
        <>
          <div className="flex-none border-b border-line px-3.5 pb-3 pt-3">
            <div className="flex items-center justify-between">
              <span className="text-[11px] font-medium text-ink-muted">{t('itemName')}</span>
              <span className="text-[10.5px] text-ink-faint">
                {erasing ? (
                  <span className="inline-flex items-center gap-1 text-info">
                    <Loader2 className="h-2.5 w-2.5 animate-spin" />
                    {t('erasing')}
                  </span>
                ) : saveState === 'saving' ? (
                  <span className="inline-flex items-center gap-1">
                    <Loader2 className="h-2.5 w-2.5 animate-spin" />
                    {t('saving')}
                  </span>
                ) : saveState === 'error' ? (
                  <span className="text-bad">{t('saveFailed')}</span>
                ) : null}
              </span>
            </div>
            <Input
              className="mt-1 h-8 px-2.5 text-[12.5px]"
              value={name}
              maxLength={80}
              onChange={(event) => onRename(event.target.value)}
            />
            <div className="mt-2 flex items-center gap-1.5">
              <button
                type="button"
                onClick={onReprepare}
                className="flex h-7 items-center gap-1 rounded-md border border-line-strong bg-app-surface px-2 text-[11.5px] text-ink-secondary hover:border-ink-muted hover:text-ink"
              >
                <RefreshCw className="h-3 w-3" />
                {t('reprepare')}
              </button>
              <button
                type="button"
                onClick={onDeleteItem}
                className="flex h-7 items-center gap-1 rounded-md px-2 text-[11.5px] text-ink-muted hover:bg-bad-soft hover:text-bad"
              >
                <Trash2 className="h-3 w-3" />
                {t('delete')}
              </button>
              <span
                className={cn(
                  'ml-auto inline-flex items-center gap-1 text-[10.5px]',
                  !item.prepared ? 'text-warn' : item.erased ? 'text-good' : 'text-warn',
                )}
              >
                <span
                  className={cn(
                    'h-1.5 w-1.5 rounded-full',
                    !item.prepared ? 'bg-warn' : item.erased ? 'bg-good' : 'bg-warn',
                  )}
                />
                {!item.prepared
                  ? t('prepareFailed')
                  : item.erased
                    ? t('erasedHint')
                    : t('notErasedHint')}
              </span>
            </div>
          </div>

          <div className="flex flex-none items-center justify-between px-3.5 pb-1.5 pt-2.5">
            <h2 className="text-[12.5px] font-semibold text-ink">
              {t('panelTitle')}
              <span className="ml-1.5 font-mono text-[10.5px] font-normal text-ink-faint">
                {lines.length}
              </span>
            </h2>
            <button
              type="button"
              onClick={onAddLine}
              className="flex h-6 items-center gap-0.5 rounded-md px-1.5 text-[11.5px] text-ink-secondary hover:bg-ink/[0.05] hover:text-ink"
            >
              <Plus className="h-3 w-3" />
              {t('addLine')}
            </button>
          </div>

          <div className="min-h-0 flex-1 overflow-y-auto px-2 pb-3">
            {lines.length === 0 && (
              <p className="px-2 py-4 text-[11px] leading-[1.7] text-ink-faint">{t('panelEmpty')}</p>
            )}
            {lines.map((line, index) => {
              const selected = line.id === selectedLineId
              const inactive = !line.erase && line.box.length > 0 && line.text.trim() !== ''
              return (
                <div
                  key={line.id}
                  data-im-row={line.id}
                  className={cn(
                    'mb-1.5 rounded-lg border px-2 py-1.5 transition-colors',
                    selected
                      ? 'border-info/30 bg-app-surface shadow-sm'
                      : 'border-line/70 bg-app-surface-2/60 hover:bg-app-surface',
                  )}
                >
                  <div className="flex items-center gap-1.5">
                    <span className="w-[17px] flex-none font-mono text-[10px] text-ink-faint">
                      {String(index + 1).padStart(2, '0')}
                    </span>
                    <input
                      value={line.text}
                      maxLength={MAX_TEXT}
                      placeholder={t('linePlaceholder')}
                      title={inactive ? t('inactiveHint') : undefined}
                      onFocus={() => onSelectLine(line.id)}
                      onChange={(event) => onLineChange(line.id, { text: event.target.value })}
                      className={cn(
                        'h-7 min-w-0 flex-1 rounded border bg-transparent px-1 text-[12px] text-ink outline-none focus:border-line-strong focus:bg-app-surface',
                        inactive ? 'border-warn/35 bg-warn/[0.04]' : 'border-transparent',
                      )}
                    />
                    {line.box.length > 0 && (
                      <span
                        className={cn('flex flex-none items-center gap-1', erasing && 'opacity-60')}
                        title={erasing ? t('erasing') : t('replaceHint')}
                      >
                        <span className="text-[10px] text-ink-muted">{t('replaceToggle')}</span>
                        <Switch
                          checked={line.erase}
                          disabled={erasing}
                          onCheckedChange={(value) => onLineChange(line.id, { erase: value })}
                          aria-label={t('replaceToggle')}
                        />
                      </span>
                    )}
                    <button
                      type="button"
                      aria-label={t('deleteLine')}
                      onClick={() => onDeleteLine(line.id)}
                      className="flex h-6 w-6 flex-none items-center justify-center rounded text-ink-faint hover:bg-bad-soft hover:text-bad"
                    >
                      ×
                    </button>
                  </div>
                  <div className="mt-1 flex items-center gap-1 pl-[23px]">
                    <input
                      type="number"
                      min={6}
                      max={600}
                      value={line.size}
                      title={t('size')}
                      onFocus={() => onSelectLine(line.id)}
                      onChange={(event) =>
                        onLineChange(line.id, { size: Number(event.target.value) || line.size })
                      }
                      className="h-6 w-[46px] rounded border border-line bg-app-surface px-1 text-[10.5px] text-ink outline-none focus:border-line-strong"
                    />
                    <select
                      value={line.font}
                      title={t('font')}
                      onFocus={() => onSelectLine(line.id)}
                      onChange={(event) => onLineChange(line.id, { font: event.target.value })}
                      className="h-6 min-w-0 flex-1 rounded border border-line bg-app-surface px-1 text-[10.5px] text-ink outline-none focus:border-line-strong"
                    >
                      {FONT_KEYS.map((key) => (
                        <option key={key} value={key}>
                          {t(`font${key.charAt(0).toUpperCase()}${key.slice(1)}`)}
                        </option>
                      ))}
                      {customFonts.map((font) => (
                        <option key={font.id} value={font.id}>
                          {font.name}
                        </option>
                      ))}
                    </select>
                    <button
                      type="button"
                      onClick={() =>
                        onLineChange(line.id, { weight: line.weight === 700 ? 600 : 700 })
                      }
                      title={t('bold')}
                      className={cn(miniButton(line.weight === 700), 'font-bold')}
                    >
                      B
                    </button>
                    <button
                      type="button"
                      onClick={() => onLineChange(line.id, { vertical: !line.vertical })}
                      title={t('vertical')}
                      className={miniButton(line.vertical)}
                    >
                      {line.vertical ? t('vertical') : t('horizontal')}
                    </button>
                  </div>
                  <div className="mt-1 flex items-center gap-1 pl-[23px]">
                    <div className="flex items-center gap-1">
                      {COLOR_PRESETS.map((color) => (
                        <button
                          key={color}
                          type="button"
                          aria-label={`${t('color')} ${color}`}
                          onClick={() => onLineChange(line.id, { color })}
                          className={cn(
                            'h-4 w-4 rounded-full border transition-transform hover:scale-110',
                            line.color.toLowerCase() === color
                              ? 'border-info ring-1 ring-info/40'
                              : 'border-line-strong',
                          )}
                          style={{ background: color }}
                        />
                      ))}
                      <label
                        className="relative flex h-4 w-4 cursor-pointer items-center justify-center rounded-full border border-dashed border-line-strong text-[8px] text-ink-muted"
                        title={t('color')}
                      >
                        +
                        <input
                          type="color"
                          value={line.color}
                          onChange={(event) => onLineChange(line.id, { color: event.target.value })}
                          className="absolute inset-0 h-full w-full cursor-pointer opacity-0"
                        />
                      </label>
                    </div>
                    <button
                      type="button"
                      onClick={() => onLineChange(line.id, { stroke: !line.stroke })}
                      title={t('stroke')}
                      className={cn(miniButton(line.stroke), 'ml-auto')}
                    >
                      {t('stroke')}
                    </button>
                  </div>
                  <div className="mt-1 flex items-center gap-1 pl-[23px]">
                    <div className="flex items-center gap-0.5">
                      {(
                        [
                          { id: 'left', icon: AlignLeft, label: t('alignLeft') },
                          { id: 'center', icon: AlignCenter, label: t('alignCenter') },
                          { id: 'right', icon: AlignRight, label: t('alignRight') },
                        ] as const
                      ).map(({ id, icon: Icon, label }) => {
                        const active = (line.align ?? 'center') === id
                        return (
                          <button
                            key={id}
                            type="button"
                            title={label}
                            aria-label={label}
                            onClick={() => onLineChange(line.id, { align: id })}
                            className={miniButton(active)}
                          >
                            <Icon className="h-3 w-3" />
                          </button>
                        )
                      })}
                    </div>
                    <label
                      className="flex items-center gap-0.5 text-[10px] text-ink-faint"
                      title={t('angle')}
                    >
                      <span>{t('angleShort')}</span>
                      <input
                        type="number"
                        min={-180}
                        max={180}
                        step={0.5}
                        value={line.angle ?? 0}
                        onFocus={() => onSelectLine(line.id)}
                        onChange={(event) =>
                          onLineChange(line.id, { angle: Number(event.target.value) || 0 })
                        }
                        className="h-6 w-[44px] rounded border border-line bg-app-surface px-1 text-[10.5px] text-ink outline-none focus:border-line-strong"
                      />
                    </label>
                    <label
                      className="ml-auto flex items-center gap-0.5 text-[10px] text-ink-faint"
                      title={t('letterSpacing')}
                    >
                      <span>{t('letterSpacingShort')}</span>
                      <input
                        type="number"
                        min={-5}
                        max={40}
                        step={0.5}
                        value={line.letter_spacing ?? 0}
                        onFocus={() => onSelectLine(line.id)}
                        onChange={(event) =>
                          onLineChange(line.id, { letter_spacing: Number(event.target.value) || 0 })
                        }
                        className="h-6 w-[40px] rounded border border-line bg-app-surface px-1 text-[10.5px] text-ink outline-none focus:border-line-strong"
                      />
                    </label>
                  </div>
                </div>
              )
            })}
          </div>
        </>
      )}
    </aside>
  )
}
