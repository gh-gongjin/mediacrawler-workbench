import { Globe } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { cn } from '@/lib/utils'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'

const languages = [
  { code: 'zh-CN', label: '中文' },
  { code: 'en-US', label: 'EN' },
  { code: 'ko-KR', label: '한국어' },
]

export function LanguageSwitch({ className }: { className?: string }) {
  const { i18n, t } = useTranslation()

  const currentLang = languages.find((lang) => lang.code === i18n.language) || languages[0]

  return (
    <Select value={i18n.language} onValueChange={(lang) => i18n.changeLanguage(lang)}>
      <SelectTrigger
        aria-label={t('language.label')}
        className={cn('h-8 w-[82px] px-2 text-[11.5px] text-ink-secondary', className)}
      >
        <Globe className="h-3.5 w-3.5 shrink-0 text-ink-muted" />
        <SelectValue>{currentLang.label}</SelectValue>
      </SelectTrigger>
      <SelectContent>
        {languages.map((lang) => (
          <SelectItem key={lang.code} value={lang.code} className="text-[12.5px]">
            {lang.label}
          </SelectItem>
        ))}
      </SelectContent>
    </Select>
  )
}
