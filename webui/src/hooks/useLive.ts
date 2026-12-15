import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { liveApi } from '@/lib/api'
import type {
  LivePatrolSnapshot,
  LivePlatformsResponse,
  LiveProbePatrolSnapshot,
  LiveRoom,
  LiveRoomQualities,
  LiveRoomSearchResponse,
  LiveRoomsResponse,
  LiveSessionsResponse,
  LiveSettings,
  LiveSettingsResponse,
  LiveStartSessionResponse,
} from '@/types/live'

// 项目里的 api 实例返回原始 AxiosResponse，queryFn 都要像 useDownloads.ts
// 那样解包一层，否则 data 会变成 AxiosResponse<T>。
export const LIVE_QUERY_KEYS = {
  settings: ['liveSettings'] as const,
  platforms: ['livePlatforms'] as const,
  rooms: ['liveRooms'] as const,
  sessions: ['liveSessions'] as const,
  patrol: ['livePatrol'] as const,
  // 平台探针巡检：与开播自动录巡检是两个快照，别共用一个 key
  probePatrol: ['liveProbePatrol'] as const,
  // 房间档位：按房间 id 分开缓存，切房间不必重新问平台
  qualities: (roomId: string) => ['liveQualities', roomId] as const,
}

export function useLiveSettings() {
  return useQuery({
    queryKey: LIVE_QUERY_KEYS.settings,
    queryFn: async (): Promise<LiveSettingsResponse> => {
      const { data } = await liveApi.getSettings()
      return data
    },
    // 设置页不订阅 /ws/live，靠短轮询保持槽位数字新鲜（10 秒，不是录制进度）
    refetchInterval: 10_000,
  })
}

export function useSaveLiveSettings() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (payload: LiveSettings): Promise<LiveSettingsResponse> => {
      const { data } = await liveApi.saveSettings(payload)
      return data
    },
    onSuccess: (data) => {
      queryClient.setQueryData(LIVE_QUERY_KEYS.settings, data)
      queryClient.invalidateQueries({ queryKey: LIVE_QUERY_KEYS.sessions })
    },
  })
}

export function useLivePlatforms() {
  return useQuery({
    queryKey: LIVE_QUERY_KEYS.platforms,
    queryFn: async (): Promise<LivePlatformsResponse> => {
      const { data } = await liveApi.getPlatforms()
      return data
    },
    staleTime: 60_000,
  })
}

export function useLiveRooms() {
  return useQuery({
    queryKey: LIVE_QUERY_KEYS.rooms,
    queryFn: async (): Promise<LiveRoomsResponse> => {
      const { data } = await liveApi.getRooms()
      return data
    },
  })
}

// 起播前问一次「这个房间有哪些清晰度」。只列后端真的拿到过的档位，
// 平台没给档位码时 items 为空，页面据此说「没有可切换档位」而不是摆假按钮。
export function useLiveRoomQualities(roomId: string | undefined, enabled: boolean) {
  return useQuery({
    queryKey: LIVE_QUERY_KEYS.qualities(roomId ?? ''),
    queryFn: async (): Promise<LiveRoomQualities> => {
      const { data } = await liveApi.getRoomQualities(roomId as string)
      return data
    },
    enabled: Boolean(roomId) && enabled,
    // 后端自己缓存 15 秒（要真去问平台），前端跟着走同一节奏
    staleTime: 15_000,
    // 不跟窗口焦点重取：会话中这个查询是常开的，每切一次窗口就去 `enter` 一次
    // 抖音，等于拿风控当闹钟。换房间时 key 变了自然会重取，够用。
    refetchOnWindowFocus: false,
    retry: false,
  })
}

export function useAddLiveRoom() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (payload: {
      platform?: string
      room_id?: string
      url?: string
      name?: string
    }): Promise<LiveRoom> => {
      const { data } = await liveApi.addRoom(payload)
      return data
    },
    onSuccess: () => queryClient.invalidateQueries({ queryKey: LIVE_QUERY_KEYS.rooms }),
  })
}

export function useDeleteLiveRoom() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (roomId: string) => {
      const { data } = await liveApi.deleteRoom(roomId)
      return data
    },
    onSuccess: () => queryClient.invalidateQueries({ queryKey: LIVE_QUERY_KEYS.rooms }),
  })
}

export function useSearchLiveRooms() {
  return useMutation({
    mutationFn: async ({
      platform,
      q,
    }: {
      platform: string
      q: string
    }): Promise<LiveRoomSearchResponse> => {
      const { data } = await liveApi.searchRooms(platform, q)
      return data
    },
  })
}

export function useSetRoomWatch() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async ({ roomId, enabled }: { roomId: string; enabled: boolean }) => {
      const { data } = await liveApi.setWatch(roomId, enabled)
      return data
    },
    onSuccess: () => queryClient.invalidateQueries({ queryKey: LIVE_QUERY_KEYS.rooms }),
  })
}

export function useSetRoomAutoRecord() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async ({ roomId, enabled }: { roomId: string; enabled: boolean }) => {
      const { data } = await liveApi.setAutoRecord(roomId, enabled)
      return data
    },
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: LIVE_QUERY_KEYS.rooms })
      // 巡检状态跟着刷：否则底部还显示「查 0 间」，看着像开关没生效
      queryClient.invalidateQueries({ queryKey: LIVE_QUERY_KEYS.patrol })
    },
  })
}

export function useLivePatrol() {
  return useQuery({
    queryKey: LIVE_QUERY_KEYS.patrol,
    queryFn: async (): Promise<LivePatrolSnapshot> => {
      const { data } = await liveApi.getPatrol()
      return data
    },
    // 巡检默认 60 秒一轮，30 秒轮询足够看到上一轮结果，不会给后端添麻烦
    refetchInterval: 30_000,
  })
}

export function useRunLivePatrol() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (): Promise<LivePatrolSnapshot> => {
      const { data } = await liveApi.runPatrol()
      return data
    },
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: LIVE_QUERY_KEYS.patrol })
      queryClient.invalidateQueries({ queryKey: LIVE_QUERY_KEYS.rooms })
      queryClient.invalidateQueries({ queryKey: LIVE_QUERY_KEYS.sessions })
    },
  })
}

export function useLiveProbePatrol() {
  return useQuery({
    queryKey: LIVE_QUERY_KEYS.probePatrol,
    queryFn: async (): Promise<LiveProbePatrolSnapshot> => {
      const { data } = await liveApi.getProbePatrol()
      return data
    },
    // 探针默认 300 秒一轮，页面 60 秒取一次上一轮结果就够了
    refetchInterval: 60_000,
  })
}

export function useRunLiveProbePatrol() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (): Promise<LiveProbePatrolSnapshot> => {
      const { data } = await liveApi.runProbePatrol()
      return data
    },
    onSuccess: () => {
      // /platforms 里每平台的 link_check 也来自这份快照，两个 key 都要失效
      queryClient.invalidateQueries({ queryKey: LIVE_QUERY_KEYS.probePatrol })
      queryClient.invalidateQueries({ queryKey: LIVE_QUERY_KEYS.platforms })
    },
  })
}

export function useLiveSessions(streamConnected = false) {
  return useQuery({
    queryKey: LIVE_QUERY_KEYS.sessions,
    queryFn: async (): Promise<LiveSessionsResponse> => {
      const { data } = await liveApi.getSessions()
      return data
    },
    // 有 /ws/live 推送时不再轮询；推送断开（或设置页这类不订阅推送的页面）
    // 退回 5 秒轮询，进度不会停在旧值上。
    refetchInterval: streamConnected ? false : 5_000,
  })
}

// 起录/停止都会同时改变会话表与设置页的 running/queued 计数，
// 两个 key 都要失效，否则槽位预览会停在旧数字上。
function useInvalidateSessions() {
  const queryClient = useQueryClient()
  return () => {
    queryClient.invalidateQueries({ queryKey: LIVE_QUERY_KEYS.sessions })
    queryClient.invalidateQueries({ queryKey: LIVE_QUERY_KEYS.settings })
  }
}

export function useStartLiveSession() {
  const invalidate = useInvalidateSessions()
  return useMutation({
    mutationFn: async (payload: {
      roomId: string
      qualityId?: string
      record?: boolean
    }): Promise<LiveStartSessionResponse> => {
      const { data } = await liveApi.startSession(
        payload.roomId,
        payload.qualityId,
        payload.record ?? false,
      )
      return data
    },
    onSuccess: invalidate,
  })
}

export function useStopLiveSession() {
  const invalidate = useInvalidateSessions()
  return useMutation({
    mutationFn: async (sid: string) => {
      const { data } = await liveApi.stopSession(sid)
      return data
    },
    onSuccess: invalidate,
  })
}

// 会话内补录：把一条「只看不录」的会话升级为录制。
// 后端只认单向升级，失败时返回 code（session_not_active 等），由页面就地显示。
export function useUpgradeSessionRecord() {
  const invalidate = useInvalidateSessions()
  return useMutation({
    mutationFn: async (sid: string) => {
      const { data } = await liveApi.setSessionRecord(sid)
      return data
    },
    onSuccess: invalidate,
  })
}

// 会话中换清晰度：后端会重开一路拉流（平台不给轨道级切换），但会话不换——
// 分片目录续号、录像开关都留着，所以成片只有切换处一次分辨率跳变。
// 失败时页面就地显示原因，不弹条。
export function useSwitchSessionQuality() {
  const invalidate = useInvalidateSessions()
  return useMutation({
    mutationFn: async ({ sid, qualityId }: { sid: string; qualityId: string }) => {
      const { data } = await liveApi.setSessionQuality(sid, qualityId)
      return data
    },
    onSuccess: invalidate,
  })
}

// 重新问一次档位（refresh=true，绕过后端 15 秒缓存）。
// 抖音同一房间不同请求给的档位会变（实测同一房间这秒 4 档、下秒只剩原画+流畅），
// 所以用户看到「怎么只有两档」时要有一个能主动再问一次的入口，而不是干等缓存过期。
export function useRefreshLiveRoomQualities() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (roomId: string): Promise<LiveRoomQualities> => {
      const { data } = await liveApi.getRoomQualities(roomId, true)
      return data
    },
    onSuccess: (data, roomId) => {
      // 写回同一个 key：档位按钮立刻按最新结果重绘，不用整页刷新
      queryClient.setQueryData(LIVE_QUERY_KEYS.qualities(roomId), data)
    },
  })
}

export function useClipLiveSession() {
  return useMutation({
    mutationFn: async ({ sid, seconds = 60 }: { sid: string; seconds?: number }) => {
      const { data } = await liveApi.clipSession(sid, seconds)
      return data
    },
  })
}

export function useSetRoomQuality() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async ({ roomId, qualityId }: { roomId: string; qualityId: string }) => {
      const { data } = await liveApi.setRoomQuality(roomId, qualityId)
      return data
    },
    onSuccess: () => queryClient.invalidateQueries({ queryKey: LIVE_QUERY_KEYS.rooms }),
  })
}

export function useSetRoomRules() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async ({
      roomId,
      recordKeywords,
      recordSchedule,
    }: {
      roomId: string
      recordKeywords: string
      recordSchedule: string
    }) => {
      const { data } = await liveApi.setRoomRules(roomId, recordKeywords, recordSchedule)
      return data
    },
    onSuccess: () => queryClient.invalidateQueries({ queryKey: LIVE_QUERY_KEYS.rooms }),
  })
}

export function useBurnDanmaku() {
  const invalidate = useInvalidateSessions()
  return useMutation({
    mutationFn: async (sid: string) => {
      const { data } = await liveApi.burnDanmaku(sid)
      return data
    },
    onSuccess: invalidate,
  })
}
