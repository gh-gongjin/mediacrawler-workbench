const KEY_PREFIX = 'media_workbench_'
const LEGACY_KEY_PREFIX = 'mediacrawler_'

function storedKey(key: string): string {
  return `${KEY_PREFIX}${key}`
}

function legacyKey(key: string): string {
  return `${LEGACY_KEY_PREFIX}${key}`
}

export function readLocal(key: string): string | null {
  const current = localStorage.getItem(storedKey(key))
  if (current !== null) return current

  const legacy = localStorage.getItem(legacyKey(key))
  if (legacy === null) return null

  localStorage.setItem(storedKey(key), legacy)
  localStorage.removeItem(legacyKey(key))
  return legacy
}

export function writeLocal(key: string, value: string): void {
  localStorage.setItem(storedKey(key), value)
  localStorage.removeItem(legacyKey(key))
}

export function removeLocal(key: string): void {
  localStorage.removeItem(storedKey(key))
  localStorage.removeItem(legacyKey(key))
}

export function migrateLegacyKeys(): void {
  const legacyKeys: string[] = []
  for (let i = 0; i < localStorage.length; i += 1) {
    const key = localStorage.key(i)
    if (key && key.startsWith(LEGACY_KEY_PREFIX)) legacyKeys.push(key)
  }

  legacyKeys.forEach((legacyKey) => {
    const target = `${KEY_PREFIX}${legacyKey.slice(LEGACY_KEY_PREFIX.length)}`
    if (localStorage.getItem(target) === null) {
      localStorage.setItem(target, localStorage.getItem(legacyKey) as string)
    }
    localStorage.removeItem(legacyKey)
  })
}
