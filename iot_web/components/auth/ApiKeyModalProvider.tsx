'use client'

import React, { useCallback, useEffect, useRef, useState } from 'react'
import { AlertCircle, Eye, EyeOff, KeyRound, Lock, RotateCw, ShieldCheck } from 'lucide-react'
import {
  clearStoredApiKey,
  getStoredApiKey,
  onAuthRequired,
  setAuthModalOpen,
  setStoredApiKey,
} from '@/lib/api-auth'

interface ApiKeyModalProviderProps {
  children: React.ReactNode
}

export function ApiKeyModalProvider({ children }: ApiKeyModalProviderProps) {
  const [isOpen, setIsOpen] = useState(false)
  const [apiKeyInput, setApiKeyInput] = useState('')
  const [showKey, setShowKey] = useState(false)
  const [submitting, setSubmitting] = useState(false)
  const [reason, setReason] = useState('')
  const [error, setError] = useState('')
  const wasReauthRef = useRef(false)
  const inputRef = useRef<HTMLInputElement>(null)

  const openModal = useCallback((message?: string) => {
    setIsOpen((alreadyOpen) => {
      if (alreadyOpen) return true
      const hadKey = Boolean(getStoredApiKey())
      wasReauthRef.current = hadKey
      if (hadKey) {
        clearStoredApiKey()
        setError('La API Key guardada fue rechazada por el controlador. Introduce una clave válida.')
      } else {
        setError('')
      }
      setReason(
        message ||
          'Acceso no autorizado: Se requiere cabecera de autenticación X-API-Key o Bearer en producción.'
      )
      setApiKeyInput('')
      setShowKey(false)
      return true
    })
  }, [])

  useEffect(() => {
    setAuthModalOpen(isOpen)
    if (isOpen) {
      window.setTimeout(() => inputRef.current?.focus(), 0)
    }
    return () => {
      if (isOpen) setAuthModalOpen(false)
    }
  }, [isOpen])

  useEffect(() => {
    return onAuthRequired((message) => {
      openModal(message)
    })
  }, [openModal])

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    const trimmed = apiKeyInput.trim()
    if (!trimmed) {
      setError('Introduce la API Key antes de continuar.')
      return
    }

    setSubmitting(true)
    setError('')

    try {
      // Validate against a protected endpoint (health is exempt from auth in FastAPI)
      const res = await fetch('/api/terranode/nodes', {
        method: 'GET',
        headers: {
          Accept: 'application/json',
          'X-API-Key': trimmed,
        },
        cache: 'no-store',
      })

      if (res.status === 401 || res.status === 403) {
        const body = await res.json().catch(() => ({}))
        setError(body?.detail || 'API Key incorrecta o rechazada por el controlador.')
        return
      }

      if (!res.ok) {
        const body = await res.json().catch(() => ({}))
        setError(body?.detail || `No se pudo validar la API Key (HTTP ${res.status}).`)
        return
      }

      const shouldReload = !wasReauthRef.current
      setStoredApiKey(trimmed)
      setAuthModalOpen(false)
      setIsOpen(false)
      setApiKeyInput('')
      setError('')

      // On first login, reload so mount-time fetches across all pages run with the valid key
      if (shouldReload) {
        window.location.reload()
      }
    } catch {
      setError('Error de red al conectar con el servidor de TerraNode.')
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <>
      {children}

      {isOpen && (
        <div
          className="fixed inset-0 z-[100] flex items-center justify-center bg-black/80 backdrop-blur-md p-4"
          role="dialog"
          aria-modal="true"
          aria-labelledby="terranode-auth-title"
        >
          <div className="w-full max-w-md rounded-xl border border-border bg-card shadow-2xl overflow-hidden">
            <div className="flex items-center gap-3 px-6 py-4 border-b border-border bg-[#091418]">
              <div className="flex h-9 w-9 shrink-0 items-center justify-center border border-[#2d5d3b] bg-[#10271b] text-primary rounded">
                <Lock size={17} />
              </div>
              <div>
                <p className="font-mono text-[10px] font-semibold tracking-[0.14em] text-muted-foreground uppercase">
                  TerraNode · Producción
                </p>
                <h2
                  id="terranode-auth-title"
                  className="text-base font-semibold tracking-tight text-foreground"
                >
                  Autenticación API requerida
                </h2>
              </div>
            </div>

            <form onSubmit={handleSubmit} className="p-6 space-y-4">
              <div className="flex items-start gap-2.5 rounded-lg border border-amber-500/30 bg-amber-500/10 p-3 text-xs text-amber-200 leading-relaxed">
                <AlertCircle size={15} className="shrink-0 mt-0.5 text-amber-400" />
                <span>{reason}</span>
              </div>

              <p className="text-xs text-muted-foreground leading-relaxed">
                Introduce la clave configurada en{' '}
                <code className="font-mono text-accent">API_SECRET_KEY</code>. Se enviará en la
                cabecera <code className="font-mono text-foreground">X-API-Key</code> y se guardará
                solo en la sesión de esta pestaña (<code className="font-mono">sessionStorage</code>
                ).
              </p>

              <div className="space-y-1.5">
                <label
                  htmlFor="terranode-api-key-input"
                  className="flex items-center gap-1.5 font-mono text-[11px] font-semibold uppercase tracking-wider text-muted-foreground"
                >
                  <KeyRound size={12} />
                  <span>API Key</span>
                </label>

                <div className="relative">
                  <input
                    ref={inputRef}
                    id="terranode-api-key-input"
                    type={showKey ? 'text' : 'password'}
                    value={apiKeyInput}
                    onChange={(e) => {
                      setApiKeyInput(e.target.value)
                      if (error) setError('')
                    }}
                    placeholder="Introduce tu X-API-Key..."
                    autoComplete="off"
                    spellCheck={false}
                    disabled={submitting}
                    className="w-full rounded-lg border border-border bg-[#071014] px-3.5 py-2.5 pr-10 font-mono text-sm text-foreground placeholder:text-muted-foreground/60 focus:border-accent focus:outline-none focus:ring-1 focus:ring-accent/40 disabled:opacity-50"
                  />
                  <button
                    type="button"
                    onClick={() => setShowKey((prev) => !prev)}
                    tabIndex={-1}
                    aria-label={showKey ? 'Ocultar API Key' : 'Mostrar API Key'}
                    className="absolute right-2.5 top-1/2 -translate-y-1/2 text-muted-foreground hover:text-foreground transition-colors"
                  >
                    {showKey ? <EyeOff size={16} /> : <Eye size={16} />}
                  </button>
                </div>
              </div>

              {error && (
                <div className="flex items-start gap-2 rounded-lg border border-destructive/40 bg-destructive/10 px-3 py-2.5 text-xs text-destructive font-mono">
                  <AlertCircle size={14} className="shrink-0 mt-0.5" />
                  <span>{error}</span>
                </div>
              )}

              <button
                type="submit"
                disabled={submitting || !apiKeyInput.trim()}
                className="w-full flex items-center justify-center gap-2 rounded-lg bg-primary px-4 py-2.5 font-mono text-xs font-semibold text-primary-foreground transition-opacity hover:opacity-90 disabled:opacity-50 disabled:cursor-not-allowed"
              >
                {submitting ? (
                  <>
                    <RotateCw size={14} className="animate-spin" />
                    <span>Validando clave...</span>
                  </>
                ) : (
                  <>
                    <ShieldCheck size={15} />
                    <span>Validar y acceder</span>
                  </>
                )}
              </button>
            </form>
          </div>
        </div>
      )}
    </>
  )
}
