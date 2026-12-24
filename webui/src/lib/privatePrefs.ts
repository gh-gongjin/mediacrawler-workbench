export const PRIVATE_MENU_VISIBLE_KEY = 'mwb_private_menu_visible'

export function isPrivateMenuVisible(): boolean {
  try {
    return localStorage.getItem(PRIVATE_MENU_VISIBLE_KEY) !== '0'
  } catch {
    return true
  }
}

export function setPrivateMenuVisible(visible: boolean): void {
  try {
    localStorage.setItem(PRIVATE_MENU_VISIBLE_KEY, visible ? '1' : '0')
    window.dispatchEvent(new CustomEvent('mwb:private-menu-changed'))
  } catch {
    // ignore storage failures
  }
}

function fallbackHash(input: string): string {
  let h = 0x811c9dc5
  for (let i = 0; i < input.length; i++) {
    h ^= input.charCodeAt(i)
    h = Math.imul(h, 0x01000193)
  }
  return `h1:${(h >>> 0).toString(16)}`
}

async function sha256Hex(payload: string): Promise<string> {
  const buf = new TextEncoder().encode(payload)
  const digest = await crypto.subtle.digest('SHA-256', buf)
  return Array.from(new Uint8Array(digest))
    .map((b) => b.toString(16).padStart(2, '0'))
    .join('')
}

function randomSaltHex(bytesLen = 16): string {
  const bytes = new Uint8Array(bytesLen)
  crypto.getRandomValues(bytes)
  return Array.from(bytes)
    .map((b) => b.toString(16).padStart(2, '0'))
    .join('')
}

export async function hashPin(pin: string): Promise<string> {
  const clean = pin.trim()
  if (!clean) return ''
  try {
    if (typeof crypto !== 'undefined' && crypto.subtle) {
      if (typeof crypto.getRandomValues === 'function') {
        const salt = randomSaltHex(16)
        const hex = await sha256Hex(`mwb_pin_v2:${salt}:${clean}`)
        return `sha256s:${salt}:${hex}`
      }
      const hex = await sha256Hex(`mwb_pin_v1:${clean}`)
      return `sha256:${hex}`
    }
  } catch {
    // fall through
  }
  return fallbackHash(clean)
}

export async function verifyPin(input: string, stored: string): Promise<boolean> {
  if (!stored) return true
  const clean = input.trim()
  if (stored.startsWith('sha256s:')) {
    const parts = stored.split(':')
    if (parts.length !== 3) return false
    const [, salt, expectedHex] = parts
    if (!salt || !expectedHex) return false
    try {
      if (typeof crypto !== 'undefined' && crypto.subtle) {
        const hex = await sha256Hex(`mwb_pin_v2:${salt}:${clean}`)
        return hex === expectedHex
      }
    } catch {
      return false
    }
    return false
  }
  if (stored.startsWith('sha256:')) {
    try {
      if (typeof crypto !== 'undefined' && crypto.subtle) {
        const hex = await sha256Hex(`mwb_pin_v1:${clean}`)
        return `sha256:${hex}` === stored
      }
    } catch {
      return false
    }
    return false
  }
  if (stored.startsWith('h1:')) {
    return fallbackHash(clean) === stored
  }
  return clean === stored
}
