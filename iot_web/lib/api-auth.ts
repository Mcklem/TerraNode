const STORAGE_KEY = 'terranode_api_key'

type AuthRequiredListener = (reason?: string) => void
type AuthChangedListener = (apiKey: string) => void

let memoryFallbackKey = ''
let authModalOpen = false

const authRequiredListeners = new Set<AuthRequiredListener>()
const authChangedListeners = new Set<AuthChangedListener>()

export function getStoredApiKey(): string {
  if (typeof window === 'undefined') return ''
  try {
    return window.sessionStorage.getItem(STORAGE_KEY) || memoryFallbackKey || ''
  } catch {
    return memoryFallbackKey
  }
}

export function setStoredApiKey(apiKey: string): void {
  const trimmed = apiKey.trim()
  memoryFallbackKey = trimmed
  if (typeof window !== 'undefined') {
    try {
      if (trimmed) {
        window.sessionStorage.setItem(STORAGE_KEY, trimmed)
      } else {
        window.sessionStorage.removeItem(STORAGE_KEY)
      }
    } catch {
      // sessionStorage unavailable (e.g. strict privacy mode); keep in-memory fallback
    }
  }
  emitAuthChanged(trimmed)
}

export function clearStoredApiKey(): void {
  setStoredApiKey('')
}

export function getAuthHeaders(): Record<string, string> {
  const apiKey = getStoredApiKey()
  if (!apiKey) return {}
  return { 'X-API-Key': apiKey }
}

export function setAuthModalOpen(open: boolean): void {
  authModalOpen = open
}

export function isAuthModalOpen(): boolean {
  return authModalOpen
}

export function onAuthRequired(listener: AuthRequiredListener): () => void {
  authRequiredListeners.add(listener)
  return () => {
    authRequiredListeners.delete(listener)
  }
}

export function notifyAuthRequired(reason?: string): void {
  for (const listener of authRequiredListeners) {
    listener(reason)
  }
}

export function onAuthChanged(listener: AuthChangedListener): () => void {
  authChangedListeners.add(listener)
  return () => {
    authChangedListeners.delete(listener)
  }
}

export function emitAuthChanged(apiKey: string): void {
  for (const listener of authChangedListeners) {
    listener(apiKey)
  }
}
