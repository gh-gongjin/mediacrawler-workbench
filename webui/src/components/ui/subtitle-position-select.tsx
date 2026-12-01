import { useTranslation } from 'react-i18next'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { SUBTITLE_POSITIONS, setSubtitleLine, useSubtitleLine } from '@/lib/subtitlePrefs'

interface SubtitlePositionSelectProps {
  className?: string
  compact?: boolean
}

/** 字幕高度选择：值写入本地偏好，所有播放器与全屏层的字幕轨同时生效。 */
export function SubtitlePositionSelect({ className, compact = false }: SubtitlePositionSelectProps) {
  const { t } = useTranslation('library')
  const line = useSubtitleLine()
  return (
    <Select value={String(line)} onValueChange={(value) => setSubtitleLine(Number(value))}>
      <SelectTrigger
        className={className ?? (compact ? 'h-8 w-[132px] text-[12px]' : undefined)}
        aria-label={t('subtitle.position')}
        title={t('subtitle.positionDesc')}
      >
        <SelectValue />
      </SelectTrigger>
      <SelectContent>
        {SUBTITLE_POSITIONS.map((value) => (
          <SelectItem key={value} value={String(value)}>
            {t(`subtitle.positionOption.${value}`)}
          </SelectItem>
        ))}
      </SelectContent>
    </Select>
  )
}
