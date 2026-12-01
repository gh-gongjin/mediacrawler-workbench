import { useTranslation } from 'react-i18next'
import { creatorLabel, platformParam, shortQuery } from './runText'
import type { TaskInfo } from './runTypes'

export function TaskSentence({ info }: { info: TaskInfo }) {
  const { t, i18n } = useTranslation('config')
  const { t: tc } = useTranslation()

  if (info.queries.length === 0) {
    return <span className="text-ink-muted">{t('run.taskEmpty')}</span>
  }

  const platformText = platformParam(info.platform, tc, i18n.language)
  const localeZh = i18n.language.startsWith('zh')
  const open = localeZh ? '「' : '“'
  const close = localeZh ? '」' : '”'
  const separator = localeZh ? '、' : ', '
  const labels = info.queries
    .slice(0, 2)
    .map((query) => `${open}${info.mode === 'creator' ? creatorLabel(query, info.platform) : shortQuery(query)}${close}`)
    .join(separator)
  const extra = Math.max(0, info.queries.length - 2)
  const resumeLabel =
    info.mode === 'creator' && info.resume
      ? t(info.resume === 'newer' ? 'run.resumeNewer' : 'run.resumeOlder')
      : null

  let text: string
  if (info.mode === 'detail') {
    text = t('run.taskDetail', { platform: platformText, count: info.count }).trim()
  } else if (info.mode === 'creator') {
    text = (
      extra > 0
        ? t('run.taskCreatorMore', { platform: platformText, queries: labels, count: extra })
        : t('run.taskCreator', { platform: platformText, queries: labels })
    ).trim()
  } else {
    text = (
      extra > 0
        ? t('run.taskSearchMore', { platform: platformText, queries: labels, count: extra })
        : t('run.taskSearch', { platform: platformText, queries: labels })
    ).trim()
  }

  return (
    <span>
      {text}
      {resumeLabel && (
        <span className="ml-1.5 inline-flex items-center rounded border border-line bg-app-surface-2 px-1 py-px text-[10px] leading-4 text-ink-muted">
          {resumeLabel}
        </span>
      )}
    </span>
  )
}
