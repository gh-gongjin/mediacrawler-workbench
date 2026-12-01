import { useEffect, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { subtitleApi } from '@/lib/api'
import { cuesToVtt, mergeBilingual, parseSrt, pickDefaultSubtitleLang, type SubtitleTrack } from '@/lib/subtitles'
import { useSubtitleLine } from '@/lib/subtitlePrefs'
import type { SubtitleLang } from '@/types/subtitle'

const LANGS = ['zh', 'en', 'ko', 'ja'] as const
const TARGETS = ['en', 'ko', 'ja'] as const

/** 素材库视频的字幕轨：读取视频旁的 .zh/.en/.ko/.ja.srt，转成 WebVTT blob 挂到 <track>。 */
export function useVideoSubtitles(localPath: string, enabled: boolean) {
  const { t } = useTranslation('library')
  const line = useSubtitleLine()
  const statusQuery = useQuery({
    queryKey: ['subtitleStatus', localPath],
    queryFn: async () => (await subtitleApi.status(localPath)).data,
    enabled: enabled && Boolean(localPath),
    staleTime: 30_000,
    retry: false,
  })
  const status = statusQuery.data
  const flags: Record<SubtitleLang, boolean> = {
    zh: Boolean(status?.has_zh),
    en: Boolean(status?.has_en),
    ko: Boolean(status?.has_ko),
    ja: Boolean(status?.has_ja),
  }
  const present = LANGS.filter((lang) => flags[lang])

  const filesQuery = useQuery({
    queryKey: ['subtitleFiles', localPath, ...LANGS.map((lang) => flags[lang])],
    queryFn: async () => {
      const entries = await Promise.all(
        present.map(async (lang) => {
          const res = await subtitleApi.file(localPath, lang)
          return [lang, res.data.content] as const
        }),
      )
      return Object.fromEntries(entries) as Partial<Record<SubtitleLang, string>>
    },
    enabled: enabled && present.length > 0,
    staleTime: 5 * 60_000,
    retry: false,
  })

  const [tracks, setTracks] = useState<SubtitleTrack[]>([])
  useEffect(() => {
    const files = filesQuery.data
    if (!files) {
      setTracks([])
      return
    }
    const cues: Partial<Record<SubtitleLang, ReturnType<typeof parseSrt>>> = {}
    for (const lang of LANGS) {
      const content = files[lang]
      if (content) cues[lang] = parseSrt(content)
    }
    const targets = TARGETS.filter((lang) => (cues[lang]?.length ?? 0) > 0)
    const available = LANGS.filter((lang) => (cues[lang]?.length ?? 0) > 0)
    const defaultLang = pickDefaultSubtitleLang(available)
    const make = (
      key: string,
      lang: SubtitleLang,
      label: string,
      content: string,
      isDefault: boolean,
    ): SubtitleTrack => ({
      key,
      lang,
      label,
      default: isDefault,
      src: URL.createObjectURL(new Blob([content], { type: 'text/vtt' })),
    })

    const next: SubtitleTrack[] = []
    for (const lang of targets) {
      next.push(make(lang, lang, t(`subtitle.lang.${lang}`), cuesToVtt(cues[lang] ?? [], line), lang === defaultLang))
    }
    for (const target of targets) {
      const source = LANGS.find(
        (lang) => lang !== target && (cues[lang]?.length ?? 0) > 0,
      )
      if (!source) continue
      next.push(
        make(
          `bilingual-${target}`,
          target,
          t('subtitle.track.bilingual', {
            source: t(`subtitle.lang.${source}`),
            target: t(`subtitle.lang.${target}`),
          }),
          cuesToVtt(mergeBilingual(cues[source] ?? [], cues[target] ?? []), line),
          false,
        ),
      )
    }
    if ((cues.zh?.length ?? 0) > 0) {
      next.push(make('zh', 'zh', t('subtitle.lang.zh'), cuesToVtt(cues.zh ?? [], line), defaultLang === 'zh'))
    }
    setTracks(next)
    return () => {
      for (const track of next) URL.revokeObjectURL(track.src)
    }
  }, [filesQuery.data, t, line])

  return { status, tracks, refresh: statusQuery.refetch }
}
