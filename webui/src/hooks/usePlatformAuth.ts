import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { toast } from 'sonner'
import { getApiErrorMessage } from '@/lib/apiError'
import { platformAuthApi } from '@/lib/api'
import type { PlatformAuthEntry, ScanLoginSession } from '@/types/platformAuth'

const QUERY_KEY = ['platformAuth']

export function usePlatformAuthList() {
  return useQuery({
    queryKey: QUERY_KEY,
    queryFn: async () => {
      const { data } = await platformAuthApi.list()
      return data.platforms
    },
    staleTime: 10000,
  })
}

export function useSavePlatformCookie() {
  const queryClient = useQueryClient()
  const { t } = useTranslation('platformConfig')
  return useMutation({
    mutationFn: (input: {
      platform: string
      cookies: string
      account: string
      accountId?: string
    }) =>
      platformAuthApi.saveCookies(
        input.platform,
        input.cookies,
        input.account,
        input.accountId ?? '',
      ),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: QUERY_KEY })
      toast.success(t('toast.saved'))
    },
    onError: (error: Error) => {
      toast.error(t('toast.saveFailed', { message: getApiErrorMessage(error) }))
    },
  })
}

export function useCreatePlatformAccount() {
  const queryClient = useQueryClient()
  const { t } = useTranslation('platformConfig')
  return useMutation({
    mutationFn: (input: {
      platform: string
      name?: string
      account?: string
      cookies?: string
    }) => platformAuthApi.createAccount(input.platform, input),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: QUERY_KEY })
      toast.success(t('toast.accountCreated'))
    },
    onError: (error: Error) => {
      toast.error(t('toast.accountCreateFailed', { message: getApiErrorMessage(error) }))
    },
  })
}

export function useUpdatePlatformAccount() {
  const queryClient = useQueryClient()
  const { t } = useTranslation('platformConfig')
  return useMutation({
    mutationFn: (input: {
      platform: string
      accountId: string
      name?: string
      account?: string
      cookies?: string
    }) =>
      platformAuthApi.updateAccount(input.platform, input.accountId, {
        name: input.name,
        account: input.account,
        cookies: input.cookies,
      }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: QUERY_KEY })
      toast.success(t('toast.accountUpdated'))
    },
    onError: (error: Error) => {
      toast.error(t('toast.accountUpdateFailed', { message: getApiErrorMessage(error) }))
    },
  })
}

export function useDeletePlatformAccount() {
  const queryClient = useQueryClient()
  const { t } = useTranslation('platformConfig')
  return useMutation({
    mutationFn: (input: { platform: string; accountId: string }) =>
      platformAuthApi.deleteAccount(input.platform, input.accountId),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: QUERY_KEY })
      toast.success(t('toast.accountDeleted'))
    },
    onError: (error: Error) => {
      toast.error(t('toast.accountDeleteFailed', { message: getApiErrorMessage(error) }))
    },
  })
}

export function useSetDefaultPlatformAccount() {
  const queryClient = useQueryClient()
  const { t } = useTranslation('platformConfig')
  return useMutation({
    mutationFn: (input: { platform: string; accountId: string }) =>
      platformAuthApi.setDefaultAccount(input.platform, input.accountId),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: QUERY_KEY })
      toast.success(t('toast.defaultAccountSet'))
    },
    onError: (error: Error) => {
      toast.error(t('toast.defaultAccountFailed', { message: getApiErrorMessage(error) }))
    },
  })
}

export function useCheckPlatformAccount() {
  const queryClient = useQueryClient()
  const { t } = useTranslation('platformConfig')
  return useMutation({
    mutationFn: (input: { platform: string; accountId: string }) =>
      platformAuthApi.checkAccount(input.platform, input.accountId),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: QUERY_KEY })
      toast.success(t('toast.checked'))
    },
    onError: (error: Error) => {
      toast.error(t('toast.checkFailed', { message: getApiErrorMessage(error) }))
    },
  })
}

export function useDeletePlatformAuth() {
  const queryClient = useQueryClient()
  const { t } = useTranslation('platformConfig')
  return useMutation({
    mutationFn: (platform: string) => platformAuthApi.remove(platform),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: QUERY_KEY })
      toast.success(t('toast.deleted'))
    },
    onError: (error: Error) => {
      toast.error(t('toast.deleteFailed', { message: getApiErrorMessage(error) }))
    },
  })
}

export function useCheckPlatformAuth() {
  const queryClient = useQueryClient()
  const { t } = useTranslation('platformConfig')
  return useMutation({
    mutationFn: async (platform: string): Promise<PlatformAuthEntry> => {
      const { data } = await platformAuthApi.check(platform)
      return data
    },
    onSuccess: (entry: PlatformAuthEntry) => {
      queryClient.invalidateQueries({ queryKey: QUERY_KEY })
      toast.success(t('toast.checked', { platform: entry.platform }))
    },
    onError: (error: Error) => {
      toast.error(t('toast.checkFailed', { message: getApiErrorMessage(error) }))
    },
  })
}

export function useCheckAllPlatformAuth() {
  const queryClient = useQueryClient()
  const { t } = useTranslation('platformConfig')
  return useMutation({
    mutationFn: () => platformAuthApi.checkAll(),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: QUERY_KEY })
      toast.success(t('toast.checkedAll'))
    },
    onError: (error: Error) => {
      toast.error(t('toast.checkFailed', { message: getApiErrorMessage(error) }))
    },
  })
}

export function useStartScanLogin() {
  const { t } = useTranslation('platformConfig')
  return useMutation({
    mutationFn: async (input: string | { platform: string; accountId?: string }) => {
      const platform = typeof input === 'string' ? input : input.platform
      const accountId = typeof input === 'string' ? '' : input.accountId ?? ''
      const { data } = await platformAuthApi.startScanLogin(platform, accountId)
      return data
    },
    onError: (error: Error) => {
      toast.error(t('toast.scanFailed', { message: getApiErrorMessage(error) }))
    },
  })
}

export function useConfirmScanLogin() {
  const queryClient = useQueryClient()
  const { t } = useTranslation('platformConfig')
  return useMutation({
    mutationFn: async (sessionId: string): Promise<ScanLoginSession> => {
      const { data } = await platformAuthApi.confirmScanLogin(sessionId)
      return data
    },
    onSuccess: (session: ScanLoginSession) => {
      if (session.status === 'saved') {
        queryClient.invalidateQueries({ queryKey: QUERY_KEY })
      }
    },
    onError: (error: Error) => {
      toast.error(t('toast.scanFailed', { message: getApiErrorMessage(error) }))
    },
  })
}

export function useCancelScanLogin() {
  const queryClient = useQueryClient()
  const { t } = useTranslation('platformConfig')
  return useMutation({
    mutationFn: async (sessionId: string): Promise<ScanLoginSession> => {
      const { data } = await platformAuthApi.cancelScanLogin(sessionId)
      return data
    },
    onSuccess: (session: ScanLoginSession) => {
      if (session.status === 'saved') {
        queryClient.invalidateQueries({ queryKey: QUERY_KEY })
      }
    },
    onError: (error: Error) => {
      toast.error(t('toast.scanFailed', { message: getApiErrorMessage(error) }))
    },
  })
}
