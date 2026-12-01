import { useQuery } from '@tanstack/react-query'
import { healthApi } from '@/lib/api'

/**
 * 应用版本号，唯一来源是后端 /api/health 的 app_version
 * （后端从 server/api/app_version.py 读，再由版本同步工具与各清单对齐）。
 *
 * 拿不到就返回空串——界面据此不显示版本号，绝不回退到写死的常量，
 * 否则装的是 1.1.0、界面写着 1.0.0，出问题时没法判断到底跑的哪一版。
 */
export function useAppVersion() {
  return useQuery({
    queryKey: ['appVersion'],
    queryFn: async () => {
      const { data } = await healthApi.get()
      return data.app_version ?? ''
    },
    staleTime: 5 * 60 * 1000,
    retry: 1,
    refetchOnWindowFocus: false,
  })
}
