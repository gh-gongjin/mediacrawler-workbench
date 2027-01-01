import { useEffect, useState } from 'react'
import { toast } from 'sonner'
import { Link2, Loader2, Search } from 'lucide-react'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { crawlerApi, creatorApi } from '@/lib/api'
import { getApiErrorMessage } from '@/lib/apiError'
import { cn } from '@/lib/utils'
import type { CreatorCandidate, CreatorFavorite } from '@/types/crawler'

interface RebindCreatorDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  favorite: CreatorFavorite | null
  onRebound: (updated: CreatorFavorite) => void
}

const DIRECT_URL_RE =
  /(https?:\/\/|douyin\.com|v\.douyin\.com|iesdouyin\.com|xiaohongshu\.com|bilibili\.com|kuaishou\.com|weibo\.com|zhihu\.com)/i

function isDirectAccountInput(raw: string, platform: string): boolean {
  const val = raw.trim()
  if (!val) return false
  if (DIRECT_URL_RE.test(val)) return true
  if (platform === 'dy' && val.startsWith('MS4wLjABAAAA')) return true
  return false
}

export function RebindCreatorDialog({
  open,
  onOpenChange,
  favorite,
  onRebound,
}: RebindCreatorDialogProps) {
  const [input, setInput] = useState('')
  const [searching, setSearching] = useState(false)
  const [submitting, setSubmitting] = useState(false)
  const [candidates, setCandidates] = useState<CreatorCandidate[]>([])
  const [selected, setSelected] = useState<CreatorCandidate | null>(null)
  const [error, setError] = useState('')

  useEffect(() => {
    if (!open || !favorite) return
    setInput(favorite.nickname || '')
    setCandidates([])
    setSelected(null)
    setError('')
  }, [open, favorite?.platform, favorite?.creator_id])

  const handleSearch = async () => {
    if (!favorite) return
    const q = input.trim()
    if (!q) {
      setError('请输入新账号昵称、抖音号、主页链接或 sec_uid')
      return
    }
    setSearching(true)
    setError('')
    setSelected(null)
    try {
      const { data } = await crawlerApi.resolveCreators([q], favorite.platform)
      const list = data?.results?.[0]?.candidates ?? []
      setCandidates(list)
      if (list.length === 0) {
        setError('未搜索到匹配的新账号，可直接粘贴主页链接或 sec_uid 后点确认衔接')
      } else if (list.length === 1) {
        setSelected(list[0])
      }
    } catch (err) {
      setError(getApiErrorMessage(err) || '搜索新账号失败，也可直接粘贴主页链接后衔接')
    } finally {
      setSearching(false)
    }
  }

  const handleConfirm = async () => {
    if (!favorite) return
    const targetId = (selected?.creator_id || selected?.sec_uid || input).trim()
    if (!targetId) {
      setError('请粘贴新账号主页链接 / sec_uid，或先搜索并点选候选账号')
      return
    }
    if (targetId === favorite.creator_id) {
      setError('新账号不能与当前账号相同')
      return
    }
    setSubmitting(true)
    setError('')
    try {
      const { data } = await creatorApi.rebindFavorite({
        platform: favorite.platform,
        old_creator_id: favorite.creator_id,
        new_creator_id: targetId,
        nickname: selected?.nickname || '',
        unique_id: selected?.unique_id || '',
        avatar: selected?.avatar || '',
        source: selected?.creator_id
          ? favorite.platform === 'dy'
            ? `https://www.douyin.com/user/${selected.creator_id}`
            : ''
          : input.trim().startsWith('http')
            ? input.trim()
            : '',
      })
      toast.success('已衔接新账号，旧号已采集作品已保留合并')
      onRebound(data)
      onOpenChange(false)
    } catch (err) {
      setError(getApiErrorMessage(err) || '衔接新账号失败')
    } finally {
      setSubmitting(false)
    }
  }

  const legacyCount = favorite?.legacy_creator_ids?.length ?? 0
  const canConfirm =
    Boolean(selected) || isDirectAccountInput(input, favorite?.platform || 'dy')

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-[540px]">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <Link2 className="h-4 w-4 text-ink-muted" />
            衔接新账号
          </DialogTitle>
          <DialogDescription>
            将「{favorite?.nickname || favorite?.creator_id}」换绑到新账号。旧号已采集的作品会保留并自动合并显示，自动追更也会同步迁移。
          </DialogDescription>
        </DialogHeader>

        {favorite && (
          <div className="grid gap-3 py-1">
            <div className="rounded-lg border border-line bg-app-surface-2 px-3 py-2 text-[11.5px] text-ink-muted">
              <div className="flex items-center justify-between gap-2">
                <span className="font-medium text-ink">
                  当前账号：{favorite.nickname || '未命名'}
                </span>
                {legacyCount > 0 && (
                  <span className="rounded bg-app-surface-3 px-1.5 py-0.5 text-[10.5px] text-ink-muted">
                    已关联 {legacyCount} 个旧号
                  </span>
                )}
              </div>
              <p className="mt-0.5 truncate font-mono text-[10.5px]">{favorite.creator_id}</p>
            </div>

            <div className="flex gap-2">
              <Input
                value={input}
                onChange={(e) => {
                  setInput(e.target.value)
                  if (selected) setSelected(null)
                }}
                onKeyDown={(e) => {
                  if (e.key === 'Enter') {
                    e.preventDefault()
                    void handleSearch()
                  }
                }}
                placeholder="粘贴新账号主页链接 / 分享短链 / sec_uid，或输入昵称搜索"
                className="h-9 bg-app-surface text-[12.5px]"
              />
              <Button
                type="button"
                variant="outline"
                size="sm"
                className="h-9 shrink-0 gap-1.5 px-3"
                disabled={searching || !input.trim()}
                onClick={() => void handleSearch()}
              >
                {searching ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <Search className="h-3.5 w-3.5" />
                )}
                搜索新号
              </Button>
            </div>

            {!canConfirm && input.trim() && candidates.length === 0 && (
              <p className="text-[11px] text-ink-muted">
                输入昵称后请先点「搜索新号」并选择候选账号；或直接粘贴新号主页链接 / sec_uid
              </p>
            )}

            {candidates.length > 0 && (
              <div className="grid max-h-56 gap-1.5 overflow-y-auto rounded-lg border border-line bg-app-surface-2 p-2">
                {candidates.map((cand) => {
                  const cid = cand.creator_id || cand.sec_uid || ''
                  const isCurrent = cid === favorite.creator_id
                  const isPicked = selected && (selected.creator_id || selected.sec_uid) === cid
                  return (
                    <button
                      key={cid}
                      type="button"
                      disabled={isCurrent}
                      onClick={() => setSelected(cand)}
                      className={cn(
                        'flex w-full items-center gap-2.5 rounded-md border px-2.5 py-2 text-left transition-colors',
                        isPicked
                          ? 'border-ink bg-app-surface'
                          : 'border-transparent hover:bg-app-surface',
                        isCurrent && 'cursor-not-allowed opacity-45',
                      )}
                    >
                      {cand.avatar ? (
                        <img
                          src={cand.avatar}
                          alt=""
                          referrerPolicy="no-referrer"
                          className="h-8 w-8 shrink-0 rounded-full object-cover"
                        />
                      ) : (
                        <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-app-surface-3 text-[11px] font-medium text-ink-muted">
                          {(cand.nickname || '?').slice(0, 1)}
                        </span>
                      )}
                      <div className="min-w-0 flex-1">
                        <div className="flex items-center gap-1.5">
                          <span className="truncate text-[12.5px] font-medium text-ink">
                            {cand.nickname || cid}
                          </span>
                          {isCurrent && (
                            <span className="rounded bg-app-surface-3 px-1 text-[10px] text-ink-muted">
                              当前旧号
                            </span>
                          )}
                        </div>
                        <p className="truncate font-mono text-[10.5px] text-ink-muted">
                          {cand.unique_id ? `@${cand.unique_id} · ` : ''}
                          {cid}
                        </p>
                      </div>
                    </button>
                  )
                })}
              </div>
            )}

            {error && (
              <div className="rounded-lg border border-warn/25 bg-warn-soft px-3 py-2 text-[11.5px] text-warn">
                {error}
              </div>
            )}
          </div>
        )}

        <DialogFooter className="gap-2">
          <Button type="button" variant="outline" onClick={() => onOpenChange(false)}>
            取消
          </Button>
          <Button
            type="button"
            disabled={submitting || !canConfirm}
            onClick={() => void handleConfirm()}
            className="gap-1.5 bg-ink text-app-surface hover:bg-ink/90"
          >
            {submitting && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
            确认衔接
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
