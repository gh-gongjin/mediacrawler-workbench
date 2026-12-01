import { describe, expect, it } from 'vitest'
import type { TFunction } from 'i18next'
import { titleParams } from './notificationUi'
import type { AppNotification } from '@/types/notification'

function fakeT(): TFunction {
  const common: Record<string, string> = {
    'platform.dy': '抖音',
    'platform.unknown': '未知平台',
  }
  return ((key: string, options?: { count?: number; defaultValue?: string }) => {
    if (key === 'target.more') return ` 等 ${options?.count ?? 0} 个`
    if (key === 'target.crawlFallback') return '采集任务'
    if (key === 'target.downloadFallback') return '下载任务'
    return common[key] ?? options?.defaultValue ?? key
  }) as unknown as TFunction
}

function item(titleParamsValue: Record<string, string | number>): AppNotification {
  return {
    id: 'n1',
    type: 'download.completed',
    category: 'download',
    level: 'good',
    created_at: '2026-11-25T10:00:00',
    title_key: 'notification.downloadCompleted.title',
    title_params: titleParamsValue,
    body_key: 'notification.downloadCompleted.body',
    body_params: {},
    detail: '',
    dedupe_key: '',
    action: null,
    origin: 'manual',
    toast: true,
    read: false,
  }
}

describe('notificationUi titleParams', () => {
  it('本地化平台并保留任务标题', () => {
    const params = titleParams(item({ platform: 'dy', title: '示例视频' }), fakeT())

    expect(params.platform).toBe('抖音')
    expect(params.title).toBe('示例视频')
  })

  it('把其余采集目标数量拼成本地化后缀', () => {
    const params = titleParams(
      item({ platform: 'dy', target: '张三', target_more: 2 }),
      fakeT(),
    )

    expect(params.target).toBe('张三')
    expect(params.target_more_text).toBe(' 等 2 个')
  })

  it('缺失平台和标题时给出可读兜底', () => {
    const params = titleParams(item({ platform: '', title: '  ' }), fakeT())

    expect(params.platform).toBe('未知平台')
    expect(params.title).toBe('下载任务')
  })
})
