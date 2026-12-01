import { isAxiosError } from 'axios'

export function getApiErrorMessage(error: unknown): string {
  if (isAxiosError(error)) {
    const detail = error.response?.data?.detail
    if (typeof detail === 'string' && detail.trim()) return detail
    if (Array.isArray(detail) && detail.length > 0) {
      const first = detail[0] as { msg?: unknown } | undefined
      if (typeof first?.msg === 'string' && first.msg.trim()) {
        return first.msg.replace(/^Value error,\s*/i, '')
      }
    }
    if (detail && typeof detail === 'object') {
      const payload = detail as { message?: unknown; detail?: unknown }
      const message = [payload.message, payload.detail].find(
        (value): value is string => typeof value === 'string' && value.trim().length > 0,
      )
      if (message) return message
    }
    return error.message
  }
  if (error instanceof Error) return error.message
  return String(error)
}

export function getApiErrorDetail(error: unknown): string {
  if (!isAxiosError(error)) return ''
  const detail = error.response?.data?.detail
  if (detail && typeof detail === 'object') {
    const payload = detail as { detail?: unknown }
    if (typeof payload.detail === 'string' && payload.detail.trim()) return payload.detail
  }
  if (typeof detail === 'string' && detail.trim()) return detail
  return ''
}

/** 后端在 detail.code 里给的分支码（need_code / login_required / unsupported…）。 */
export function getApiErrorCode(error: unknown): string {
  if (!isAxiosError(error)) return ''
  const detail = error.response?.data?.detail
  if (detail && typeof detail === 'object') {
    const code = (detail as { code?: unknown }).code
    if (typeof code === 'string') return code
  }
  return ''
}
