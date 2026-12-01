import { Sun, Moon, Monitor } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { useThemeStore } from '@/store/themeStore'
import { cn } from '@/lib/utils'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'

type Theme = 'light' | 'dark' | 'system'

const themes: { value: Theme; key: string; icon: typeof Sun }[] = [
  { value: 'light', key: 'light', icon: Sun },
  { value: 'dark', key: 'dark', icon: Moon },
  { value: 'system', key: 'system', icon: Monitor },
]

export function ThemeToggle({ className }: { className?: string }) {
  const { t } = useTranslation()
  const { theme, setTheme } = useThemeStore()

  const currentTheme = themes.find((item) => item.value === theme) || themes[0]
  const Icon = currentTheme.icon

  return (
    <Select value={theme} onValueChange={(value: Theme) => setTheme(value)}>
      <SelectTrigger
        aria-label={t('theme.label')}
        className={cn('h-8 w-[104px] px-2 text-[11.5px] text-ink-secondary', className)}
      >
        <Icon className="h-3.5 w-3.5 shrink-0 text-ink-muted" />
        <SelectValue>{t(`theme.${currentTheme.key}`)}</SelectValue>
      </SelectTrigger>
      <SelectContent>
        {themes.map(({ value, key, icon: ItemIcon }) => (
          <SelectItem key={value} value={value} className="text-[12.5px]">
            <div className="flex items-center gap-2">
              <ItemIcon className="h-3.5 w-3.5 text-ink-muted" />
              {t(`theme.${key}`)}
            </div>
          </SelectItem>
        ))}
      </SelectContent>
    </Select>
  )
}
