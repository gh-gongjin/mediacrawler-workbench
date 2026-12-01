import { create } from 'zustand'
import { crawlerApi } from '@/lib/api'
import { creatorProfileUrl } from '@/lib/urlParser'
import type { CreatorCandidate } from '@/types/crawler'

// Nickname / handle -> account, kept for display and for the next crawl.
// The input box keeps the human-readable text; the creator id stays internal.
export interface CreatorAlias {
  creator_id: string
  nickname: string
  unique_id: string
  short_id: string
  avatar: string
}

interface CreatorAliasState {
  aliases: Record<string, CreatorAlias>
  remember: (platform: string, values: string[], candidate: CreatorCandidate) => void
}

export function creatorIdOf(
  candidate: { creator_id?: string; sec_uid?: string },
): string {
  return (candidate.creator_id || candidate.sec_uid || '').trim()
}

export function creatorAliasKey(platform: string, value: string): string {
  return `${platform}:${value.trim().toLowerCase()}`
}

export const useCreatorAliasStore = create<CreatorAliasState>((set) => ({
  aliases: {},
  remember: (platform, values, candidate) =>
    set((state) => {
      const creatorId = creatorIdOf(candidate)
      const alias: CreatorAlias = {
        creator_id: creatorId,
        nickname: candidate.nickname || creatorId,
        unique_id: candidate.unique_id || '',
        short_id: candidate.short_id || '',
        avatar: candidate.avatar || '',
      }
      const next = { ...state.aliases }
      for (const value of values) {
        if (value.trim()) next[creatorAliasKey(platform, value)] = alias
      }
      return { aliases: next }
    }),
}))

export function lookupCreatorAlias(
  platform: string,
  value: string,
  aliases = useCreatorAliasStore.getState().aliases,
): CreatorAlias | undefined {
  if (!value.trim()) return undefined
  return aliases[creatorAliasKey(platform, value)]
}

// Remembers locally right away (chip shows the nickname) and pins the mapping
// so the crawler reuses the same account for later runs.
export async function rememberCreatorAlias(
  platform: string,
  query: string,
  candidate: CreatorCandidate,
): Promise<void> {
  const creatorId = creatorIdOf(candidate)
  const profile = creatorProfileUrl(platform, creatorId)
  useCreatorAliasStore
    .getState()
    .remember(
      platform,
      [
        query,
        candidate.nickname,
        candidate.unique_id,
        candidate.short_id,
        creatorId,
        profile,
      ],
      candidate,
    )
  await crawlerApi.rememberCreatorAlias({
    platform,
    query,
    creator_id: creatorId,
    nickname: candidate.nickname || '',
    unique_id: candidate.unique_id || '',
    short_id: candidate.short_id || '',
  })
}
