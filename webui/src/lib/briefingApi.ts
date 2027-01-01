import axios from 'axios'
import type {
  BriefingAudioMeta,
  BriefingAvatarConfig,
  BriefingChannel,
  BriefingChannelType,
  BriefingFeedbackItem,
  BriefingProfile,
  BriefingRecord,
  BriefingRegion,
  BriefingRun,
  BriefingSocialCopy,
  BriefingSource,
  BriefingSourceType,
  BriefingVideoBgmStyle,
  BriefingVideoScriptMode,
  BriefingVideoStatus,
  BriefingVideoStudioConfig,
  BriefingVideoTheme,
  BriefingVideoTtsProvider,
  BriefingVoiceOption,
} from '@/types/briefing'

const client = axios.create({
  baseURL: '/api/briefing',
  timeout: 60000,
})

export const briefingApi = {
  // Briefings
  listBriefings: (
    profileId = '',
    limit = 40,
    opts?: { summaryOnly?: boolean; q?: string },
  ) =>
    client.get<{ items: BriefingRecord[] }>('/briefings', {
      params: {
        profile_id: profileId,
        limit,
        summary_only: opts?.summaryOnly ?? false,
        q: opts?.q ?? '',
      },
    }),
  getBriefing: (id: string) => client.get<BriefingRecord>(`/briefings/${id}`),
  deleteBriefing: (id: string) => client.delete<{ ok: boolean }>(`/briefings/${id}`),
  generateWeeklyDigest: (profileId = '', days = 7) =>
    client.post<{ ok: boolean; briefing: BriefingRecord }>(
      '/briefings/weekly-digest',
      { profile_id: profileId, days },
      { timeout: 120000 },
    ),
  pushBriefing: (id: string, channelIds: string[] = []) =>
    client.post<{ results: Array<{ channel_id: string; channel_name?: string; ok: boolean; message: string }> }>(
      `/briefings/${id}/push`,
      { channel_ids: channelIds },
    ),
  sendToPool: (
    briefingId: string,
    payload: {
      title: string
      summary: string
      url: string
      source_name: string
      angle: string
      tags: string[]
      fingerprint: string
    },
  ) => client.post<{ ok: boolean; pool_item: Record<string, unknown> }>(`/briefings/${briefingId}/to-pool`, payload),
  submitFeedback: (payload: {
    briefing_id: string
    item_fingerprint: string
    title: string
    action: 'like' | 'dislike'
    profile_id?: string
    source_name?: string
  }) => client.post<{ ok: boolean }>('/feedback', payload),
  listFeedback: (limit = 50) =>
    client.get<{ items: BriefingFeedbackItem[] }>('/feedback', { params: { limit } }),
  deleteFeedback: (id: string) => client.delete<{ ok: boolean }>(`/feedback/${id}`),

  // Voice & Bilingual (Phase 2)
  listVoices: () =>
    client.get<{
      voices: BriefingVoiceOption[]
      styles: Array<{ id: 'broadcast' | 'podcast'; label: string }>
    }>('/voices'),
  generateAudio: (
    briefingId: string,
    payload: { style: 'broadcast' | 'podcast'; voice: string; partner_voice?: string; rate?: string },
  ) =>
    client.post<{ ok: boolean; audio_meta: BriefingAudioMeta }>(
      `/briefings/${briefingId}/audio`,
      payload,
      { timeout: 120000 },
    ),
  audioUrl: (briefingId: string, cacheBust?: string) =>
    `/api/briefing/briefings/${briefingId}/audio${cacheBust ? `?v=${encodeURIComponent(cacheBust)}` : ''}`,
  generateBilingual: (briefingId: string) =>
    client.post<{ ok: boolean; briefing: BriefingRecord }>(
      `/briefings/${briefingId}/bilingual`,
      {},
      { timeout: 120000 },
    ),
  generatePoster: (briefingId: string) =>
    client.post<{ ok: boolean; poster_url: string; width: number; height: number; bytes: number }>(
      `/briefings/${briefingId}/poster`,
    ),
  posterUrl: (briefingId: string, cacheBust?: string | number) =>
    `/api/briefing/briefings/${briefingId}/poster${cacheBust ? `?v=${encodeURIComponent(String(cacheBust))}` : ''}`,
  generateSocialCopy: (briefingId: string, platform: 'xhs' | 'wechat' | 'weibo') =>
    client.post<{ ok: boolean } & BriefingSocialCopy>(
      `/briefings/${briefingId}/social-copy`,
      { platform },
      { timeout: 60000 },
    ),
  generateVideo: (
    briefingId: string,
    payload: {
      theme: BriefingVideoTheme
      voice: string
      rate: string
      item_indices?: number[]
      auto_publish_douyin?: boolean
      douyin_visibility?: 'private' | 'public'
      enable_bgm?: boolean
      enable_bg_media?: boolean
      enable_avatar?: boolean
      script_mode?: BriefingVideoScriptMode
      bgm_style?: BriefingVideoBgmStyle
    },
  ) => client.post<{ ok: boolean } & BriefingVideoStatus>(`/briefings/${briefingId}/video`, payload),
  listVideoJobs: () => client.get<{ items: BriefingVideoStatus[] }>('/video/jobs'),
  getVideoStudioConfig: () => client.get<BriefingVideoStudioConfig>('/video/studio-config'),
  saveVideoStudioConfig: (payload: {
    pexels_api_key?: string
    clear_pexels_key?: boolean
    pixabay_api_key?: string
    clear_pixabay_key?: boolean
    tts_provider?: BriefingVideoTtsProvider
    tts_api_key?: string
    clear_tts_key?: boolean
    tts_app_id?: string
    tts_endpoint?: string
    tts_voice_id?: string
    tts_model?: string
    bgm_style?: BriefingVideoBgmStyle
    custom_bgm_file?: string
  }) => client.put<BriefingVideoStudioConfig>('/video/studio-config', payload),
  testVideoTts: () =>
    client.post<{ ok: boolean; provider: string; message: string; bytes?: number }>(
      '/video/studio-config/test-tts',
      {},
      { timeout: 30000 },
    ),
  uploadCustomBgm: (file: File) =>
    client.post<{ ok: boolean; filename: string; config: BriefingVideoStudioConfig }>(
      '/video/bgm/upload',
      file,
      {
        params: { filename: file.name },
        headers: { 'Content-Type': file.type || 'application/octet-stream' },
        timeout: 60000,
      },
    ),
  getAvatarConfig: () => client.get<BriefingAvatarConfig>('/video/avatar-config'),
  saveAvatarConfig: (payload: {
    provider?: 'custom_webhook' | 'heygen'
    endpoint_url?: string
    api_key?: string
    clear_api_key?: boolean
    avatar_id?: string
    layout?: 'pip_circle' | 'pip_rounded'
    timeout_sec?: number
  }) => client.put<BriefingAvatarConfig>('/video/avatar-config', payload),
  testAvatarConfig: () =>
    client.post<{ ok: boolean; message: string }>('/video/avatar-config/test', {}, { timeout: 20000 }),
  getVideoStatus: (briefingId: string) =>
    client.get<BriefingVideoStatus>(`/briefings/${briefingId}/video/status`),
  cancelVideo: (briefingId: string) =>
    client.post<{ ok: boolean } & BriefingVideoStatus>(`/briefings/${briefingId}/video/cancel`),
  publishVideoToDouyin: (
    briefingId: string,
    payload: { title: string; description: string; tags: string[]; visibility: 'private' | 'public' },
  ) =>
    client.post<{ ok: boolean; tasks?: Array<{ id: string }> }>(
      `/briefings/${briefingId}/video/publish`,
      payload,
    ),
  videoFileUrl: (briefingId: string, cacheBust?: string | number) =>
    `/api/briefing/briefings/${briefingId}/video/file${cacheBust ? `?v=${encodeURIComponent(String(cacheBust))}` : ''}`,
  videoCoverUrl: (briefingId: string, cacheBust?: string | number) =>
    `/api/briefing/briefings/${briefingId}/video/cover${cacheBust ? `?v=${encodeURIComponent(String(cacheBust))}` : ''}`,
  exportProfile: (profileId: string) =>
    client.get<Record<string, unknown>>(`/profiles/${profileId}/export`),
  importProfile: (content: string) =>
    client.post<{ ok: boolean; item: BriefingProfile }>('/profiles/import', { content }),
  muteProfileKeyword: (profileId: string, keyword: string) =>
    client.post<{ ok: boolean; profile: BriefingProfile }>(`/profiles/${profileId}/mute-keyword`, {
      keyword,
    }),

  // Runs & Audit
  triggerRun: (profileId: string, forceIgnoreSeen = false, enableEnrich = true) =>
    client.post<{ run: BriefingRun }>('/runs', {
      profile_id: profileId,
      force_ignore_seen: forceIgnoreSeen,
      enable_enrich: enableEnrich,
    }),
  listRuns: (limit = 30) => client.get<{ items: BriefingRun[] }>('/runs', { params: { limit } }),
  getRun: (runId: string, includeAudit = true) =>
    client.get<BriefingRun>(`/runs/${runId}`, { params: { include_audit: includeAudit } }),
  cancelRun: (runId: string) =>
    client.post<{ ok: boolean; run: BriefingRun }>(`/runs/${runId}/cancel`),
  rescueItem: (runId: string, itemId: string, aiCompose = false) =>
    client.post<{ ok: boolean; briefing: BriefingRecord }>(
      `/runs/${runId}/items/${itemId}/rescue`,
      {},
      { params: { ai_compose: aiCompose }, timeout: aiCompose ? 90000 : 30000 },
    ),

  // Sources
  listSources: (region: 'all' | BriefingRegion = 'all') =>
    client.get<{ items: BriefingSource[] }>('/sources', { params: { region } }),
  createSource: (payload: {
    name: string
    type: BriefingSourceType
    region: BriefingRegion
    enabled?: boolean
    config: Record<string, unknown>
  }) => client.post<{ item: BriefingSource }>('/sources', payload),
  updateSource: (id: string, patch: Partial<Pick<BriefingSource, 'name' | 'region' | 'enabled' | 'config'>>) =>
    client.patch<{ item: BriefingSource }>(`/sources/${id}`, patch),
  deleteSource: (id: string) => client.delete<{ ok: boolean }>(`/sources/${id}`),
  testSource: (id: string) =>
    client.post<{
      ok: boolean
      count: number
      error: string
      samples: Array<{ title: string; url: string; summary: string }>
    }>(`/sources/${id}/test`),
  importOpml: (opmlText: string) =>
    client.post<{ imported: number; skipped: number; items: BriefingSource[] }>('/sources/import-opml', {
      opml_text: opmlText,
    }),

  // Profiles
  listProfiles: () => client.get<{ items: BriefingProfile[] }>('/profiles'),
  createProfile: (payload: Partial<BriefingProfile> & { name: string }) =>
    client.post<{ item: BriefingProfile }>('/profiles', payload),
  updateProfile: (id: string, patch: Partial<BriefingProfile>) =>
    client.patch<{ item: BriefingProfile }>(`/profiles/${id}`, patch),
  deleteProfile: (id: string) => client.delete<{ ok: boolean }>(`/profiles/${id}`),

  // Channels
  listChannels: () => client.get<{ items: BriefingChannel[] }>('/channels'),
  createChannel: (payload: {
    name: string
    type: BriefingChannelType
    webhook_url: string
    secret?: string
    enabled?: boolean
  }) => client.post<{ item: BriefingChannel }>('/channels', payload),
  updateChannel: (
    id: string,
    patch: {
      name?: string
      type?: BriefingChannelType
      webhook_url?: string
      secret?: string
      enabled?: boolean
    },
  ) => client.patch<{ item: BriefingChannel }>(`/channels/${id}`, patch),
  deleteChannel: (id: string) => client.delete<{ ok: boolean }>(`/channels/${id}`),
  testChannel: (id: string) =>
    client.post<{ ok: boolean; status_code: number; message: string }>(`/channels/${id}/test`),
}
