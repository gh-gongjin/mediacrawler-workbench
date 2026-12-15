import { useMemo, useState } from 'react'
import { useTranslation } from 'react-i18next'
import {
  useLivePlatforms,
  useLiveProbePatrol,
  useRunLiveProbePatrol,
} from '@/hooks/useLive'
import { getApiErrorMessage } from '@/lib/apiError'
import type { LivePlatformItem } from '@/types/live'

type FilterKey = 'all' | 'available' | 'abnormal' | 'unimplemented' | 'retired'

const FILTERS: FilterKey[] = ['all', 'available', 'abnormal', 'unimplemented', 'retired']

function matchesFilter(item: LivePlatformItem, filter: FilterKey): boolean {
  if (filter === 'all') return true
  if (filter === 'available') return item.implemented
  if (filter === 'unimplemented') return !item.implemented && item.probe_status !== 'p0_pending'
  if (filter === 'retired') return item.retired
  // 链路实测失败也算异常：不能只有「接口改版/需登录」这类静态证据才算问题
  return (
    item.probe_status === 'api_changed' ||
    item.probe_status === 'needs_login' ||
    item.link_check?.status === 'failed'
  )
}

function clockOf(seconds: number): string {
  if (!seconds) return ''
  return new Date(seconds * 1000).toLocaleTimeString(undefined, {
    hour: '2-digit',
    minute: '2-digit',
  })
}

export function PlatformStatusPanel() {
  const { t } = useTranslation('live')
  const { data, isLoading, isError } = useLivePlatforms()
  // 探针巡检快照：每平台一条取流链路结果，与开播自动录巡检是两个来源
  const probe = useLiveProbePatrol()
  const runProbe = useRunLiveProbePatrol()
  const [query, setQuery] = useState('')
  const [filter, setFilter] = useState<FilterKey>('all')
  const [selectedId, setSelectedId] = useState<string | null>(null)
  // 手动检测的反馈落在页面上这一行，不用 toast 当唯一反馈
  const [checkNote, setCheckNote] = useState('')

  const items = data?.items ?? []
  const groups = data?.groups ?? []
  const okCount = probe.data?.ok ?? 0
  const failedCount = probe.data?.failed ?? 0
  const skippedCount = probe.data?.skipped ?? 0

  const visible = useMemo(() => {
    const needle = query.trim().toLowerCase()
    return items.filter(
      (item) =>
        (!needle ||
          item.name.toLowerCase().includes(needle) ||
          item.id.toLowerCase().includes(needle)) &&
        matchesFilter(item, filter),
    )
  }, [items, query, filter])
  const selected = items.find((item) => item.id === selectedId) ?? null

  // 卡片与详情共用同一套状态文案，别让两处对同一个 status 给出不同说法
  function linkStatusText(item: LivePlatformItem): string {
    if (!item.implemented) {
      return item.probe_status === 'p0_pending'
        ? t('workbench.statusPending')
        : t('workbench.statusUnimplemented')
    }
    const status = item.link_check?.status
    if (status === 'ok') return t('workbench.linkCheckOk')
    if (status === 'failed') return t('workbench.linkCheckFailed')
    if (status === 'skipped') return t('workbench.linkCheckSkipped')
    return t('workbench.linkCheckIdle')
  }

  function linkTone(status: string | undefined): string {
    if (status === 'ok') return 'text-good'
    if (status === 'failed') return 'text-bad'
    return 'text-ink-muted'
  }

  function linkDetailText(item: LivePlatformItem): string {
    if (!item.implemented) return t('workbench.linkCheckNotImplementedDetail')
    const link = item.link_check
    if (!link || !link.status) return t('workbench.linkCheckIdleDetail')
    if (link.status === 'ok') {
      return t('workbench.linkCheckOkDetail', {
        clock: clockOf(link.checked_at),
        room: link.room_id,
        lines: link.lines,
      })
    }
    if (link.status === 'failed') {
      const reason = link.message || link.error_kind || link.reason
      return [reason, link.next_action].filter(Boolean).join(' · ')
    }
    if (link.reason === 'no_live_sample') return t('workbench.linkCheckNoLive')
    if (link.reason === 'no_room') return t('workbench.linkCheckNoRoom')
    return t('workbench.linkCheckSkippedDetail')
  }

  const stats = [
    { label: t('workbench.statPlatforms'), value: String(data?.implemented_total ?? 0), hint: '0 / 35' },
    { label: t('workbench.statDomestic'), value: String(groups.find((g) => g.id === 'domestic')?.count ?? 0), hint: t('common.p0Tag') },
    { label: t('workbench.statOverseas'), value: String(groups.find((g) => g.id === 'overseas')?.count ?? 0), hint: t('common.p0Tag') },
    { label: t('workbench.statIptv'), value: String(groups.find((g) => g.id === 'iptv')?.count ?? 0), hint: 'M3U8 / M3U' },
    // 原来这里硬写 0；既然有了真实链路实测，就显示实测失败数
    { label: t('workbench.statAbnormal'), value: String(failedCount), hint: t('workbench.linkCheckShort') },
  ]

  if (isLoading) {
    return <div className="p-6 text-[12px] text-ink-muted">{t('common.loading')}</div>
  }
  if (isError) {
    return (
      <div className="m-4 rounded-lg border border-bad/30 bg-bad-soft p-4 text-[12px] text-bad">
        {t('common.error')}
      </div>
    )
  }

  return (
    <div className="flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto p-4">
      <div className="grid grid-cols-5 gap-px overflow-hidden rounded-xl border border-line bg-line">
        {stats.map((stat) => (
          <div key={stat.label} className="bg-app-surface px-3.5 py-3">
            <div className="text-[11px] text-ink-muted">{stat.label}</div>
            <div className="num mt-1 font-mono text-[22px] font-semibold leading-6 text-ink">
              {stat.value}
            </div>
            <div className="mt-0.5 text-[10.5px] text-ink-faint">{stat.hint}</div>
          </div>
        ))}
      </div>

      <div className="flex flex-wrap items-center gap-2">
        <input
          value={query}
          onChange={(event) => setQuery(event.target.value)}
          placeholder={t('workbench.platformSearch')}
          className="h-8 w-[260px] rounded-md border border-line bg-app-surface px-2.5 text-[12px] text-ink outline-none placeholder:text-ink-faint focus:border-line-strong"
        />
        <div className="flex items-center gap-1 rounded-md border border-line bg-app-surface p-0.5">
          {FILTERS.map((key) => (
            <button
              key={key}
              type="button"
              onClick={() => setFilter(key)}
              className={
                'rounded px-2.5 py-1 text-[11.5px] transition-colors ' +
                (filter === key
                  ? 'bg-app-surface-3 font-semibold text-ink'
                  : 'text-ink-muted hover:text-ink')
              }
            >
              {key === 'all'
                ? t('workbench.filterAll')
                : key === 'unimplemented'
                  ? t('workbench.filterUnimplemented')
                  : key === 'available'
                    ? t('workbench.filterAvailable')
                    : key === 'abnormal'
                      ? t('workbench.filterAbnormal')
                      : t('workbench.filterRetired')}
            </button>
          ))}
        </div>
        <div className="ml-auto flex items-center gap-2">
          <span className="text-[11px] text-ink-muted">
            {t('workbench.groupsImplemented', {
              count: data?.implemented_total ?? 0,
              total: data?.total ?? 35,
            })}
          </span>
          {/* 摘要与按钮之间留 8px，别让长文案贴住按钮（§24 踩过这个坑） */}
          <span className={'text-[11px] ' + (failedCount > 0 ? 'text-bad' : 'text-ink-muted')}>
            {t('workbench.linkCheckSummary', {
              ok: okCount,
              failed: failedCount,
              skipped: skippedCount,
            })}
          </span>
          <button
            type="button"
            disabled={runProbe.isPending || probe.data?.ticking}
            onClick={() =>
              runProbe.mutate(undefined, {
                onSuccess: (snapshot) =>
                  setCheckNote(
                    t('workbench.linkCheckDone', {
                      ok: snapshot.ok,
                      failed: snapshot.failed,
                      skipped: snapshot.skipped,
                    }),
                  ),
                onError: (error) =>
                  setCheckNote(
                    t('workbench.linkCheckFailedNote', {
                      reason: getApiErrorMessage(error),
                    }),
                  ),
              })
            }
            className="h-7 shrink-0 rounded-md border border-line bg-app-surface px-2.5 text-[11px] text-info hover:border-line-strong disabled:opacity-40"
          >
            {runProbe.isPending
              ? t('workbench.linkCheckRunning')
              : t('workbench.linkCheckRun')}
          </button>
        </div>
      </div>
      {checkNote && (
        <div className="rounded-md border border-line bg-app-surface-2 px-2.5 py-1.5 text-[11px] text-info">
          {checkNote}
        </div>
      )}

      <div className="grid min-h-0 flex-1 grid-cols-[1fr_248px] gap-3">
        <div className="overflow-y-auto rounded-xl border border-line bg-app-surface p-3">
          {groups.map((group) => {
            const rows = visible.filter((item) => item.group === group.id)
            if (rows.length === 0) return null
            return (
              <div key={group.id} className="mb-3">
                <div className="mb-2 flex items-center gap-2 text-[11.5px] font-semibold text-ink">
                  {group.label}
                  <span className="num rounded bg-app-surface-3 px-1.5 py-0.5 font-mono text-[10.5px] text-ink-muted">
                    {t('workbench.groupsImplemented', {
                      count: group.implemented,
                      total: group.count,
                    })}
                  </span>
                </div>
                <div className="grid grid-cols-4 gap-2 xl:grid-cols-5">
                  {rows.map((item) => {
                    const status = item.implemented ? item.link_check?.status : 'not_implemented'
                    const dot =
                      status === 'ok'
                        ? 'bg-good'
                        : status === 'failed'
                          ? 'bg-bad'
                          : 'bg-ink-faint'
                    return (
                      <button
                        key={item.id}
                        type="button"
                        onClick={() => setSelectedId(item.id)}
                        className={
                          'rounded-lg border p-2.5 text-left transition-colors ' +
                          (selectedId === item.id
                            ? 'border-line-strong bg-info-soft'
                            : 'border-line bg-app-surface-2 hover:border-line-strong')
                        }
                      >
                        <div className="truncate text-[12px] font-semibold text-ink">{item.name}</div>
                        <div className="mt-0.5 truncate font-mono text-[10px] text-ink-faint">
                          {item.id}
                        </div>
                        <div className="mt-1.5 flex items-center gap-1 text-[10.5px]">
                          <span className={'h-1.5 w-1.5 shrink-0 rounded-full ' + dot} />
                          <span className="truncate text-ink-muted">{linkStatusText(item)}</span>
                        </div>
                      </button>
                    )
                  })}
                </div>
              </div>
            )
          })}
          {visible.length === 0 && (
            <div className="py-10 text-center text-[12px] text-ink-muted">
              {t('workbench.roomsEmpty')}
            </div>
          )}
        </div>

        <div className="rounded-xl border border-line bg-app-surface">
          <div className="flex items-center justify-between border-b border-line px-3 py-2.5">
            <span className="text-[12px] font-semibold text-ink">
              {t('workbench.detailTitle')}
            </span>
            <span className="text-[10.5px] text-ink-faint">{t('workbench.detailMeta')}</span>
          </div>
          {selected ? (
            <div className="space-y-2.5 p-3 text-[11.5px]">
              <div className="text-[13px] font-semibold text-ink">{selected.name}</div>
              <div className="font-mono text-[10.5px] text-ink-faint">{selected.id}</div>
              <div className="flex items-center justify-between border-t border-line pt-2">
                <span className="text-ink-muted">{t('workbench.detailStatus')}</span>
                {/* 已接入平台不能还写「待 P0」/「未实现」：会和下面的链路实测自相矛盾。
                    probe_status 是 P0 静态证据，implemented 才是当前可用性。 */}
                <span className={selected.implemented ? 'text-good' : 'text-warn'}>
                  {selected.implemented
                    ? t('common.readyTag')
                    : selected.probe_status === 'p0_pending'
                      ? t('workbench.statusPending')
                      : t('workbench.statusUnimplemented')}
                </span>
              </div>
              <div className="flex items-center justify-between">
                <span className="text-ink-muted">{t('workbench.detailGroup')}</span>
                <span className="text-ink">{selected.group_label}</span>
              </div>
              <div className="flex items-center justify-between">
                <span className="text-ink-muted">{t('workbench.detailLogin')}</span>
                <span className="text-ink-muted">
                  {selected.requires_login === null ? t('common.p0Tag') : selected.requires_login ? t('workbench.yes') : t('workbench.no')}
                </span>
              </div>
              <div className="border-t border-line pt-2">
                <div className="mb-1 flex items-center justify-between">
                  <span className="text-ink-muted">{t('workbench.linkCheckTitle')}</span>
                  <span className={linkTone(selected.link_check?.status)}>
                    {linkStatusText(selected)}
                  </span>
                </div>
                <div className="rounded-md bg-app-surface-2 p-2 leading-5 text-ink">
                  {linkDetailText(selected)}
                </div>
                <div className="mt-1 text-[10.5px] leading-4 text-ink-faint">
                  {t('workbench.linkCheckScope')}
                </div>
              </div>
              <div className="border-t border-line pt-2">
                <div className="mb-1 text-ink-muted">{t('workbench.nextAction')}</div>
                <div className="rounded-md bg-app-surface-2 p-2 leading-5 text-ink">
                  {selected.next_action}
                </div>
              </div>
              <div className="border-t border-line pt-2 text-[10.5px] text-ink-faint">
                {t('common.p0Pending')}
              </div>
            </div>
          ) : (
            <div className="p-4 text-[11.5px] text-ink-muted">
              {t('workbench.detailEmpty')}
            </div>
          )}
        </div>
      </div>
    </div>
  )
}
