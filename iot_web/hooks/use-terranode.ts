'use client'

import { useCallback, useEffect, useRef, useState } from 'react'
import { isAuthModalOpen, onAuthChanged } from '@/lib/api-auth'
import {
  apiFetch,
  fetchBatteries,
  fetchBattery,
  fetchDevices,
  fetchHealth,
  fetchNodes,
  fetchOverrides,
  reconnectBattery,
  restoreAllOverridesApi,
  fetchRules,
  fetchSchedules,
  toggleRule,
  toggleSchedule,
  triggerSchedule,
  type BatterySnapshot,
  type Device,
  type Health,
  type Mode,
  type Override,
  type RuleState,
  type ScheduleState,
  type TerraNode,
} from '@/lib/terranode-api'

export function useTerraNode(pollIntervalMs = 2000) {
  const [health, setHealth] = useState<Health | null>(null)
  const [nodes, setNodes] = useState<TerraNode[]>([])
  const [devices, setDevices] = useState<Device[]>([])
  const [batteries, setBatteries] = useState<BatterySnapshot[]>([])
  const [overrides, setOverrides] = useState<Override[]>([])
  const [schedules, setSchedules] = useState<ScheduleState[]>([])
  const [rules, setRules] = useState<RuleState[]>([])

  const [loading, setLoading] = useState(true)
  const [isRefreshing, setIsRefreshing] = useState(false)
  const [error, setError] = useState('')
  const [toast, setToast] = useState('')
  const [busyId, setBusyId] = useState('')

  const activeAbortController = useRef<AbortController | null>(null)
  const inFlightRef = useRef(false)
  const toastTimerRef = useRef<number | null>(null)

  const notify = useCallback((message: string) => {
    setToast(message)
    if (toastTimerRef.current !== null) {
      window.clearTimeout(toastTimerRef.current)
    }
    toastTimerRef.current = window.setTimeout(() => {
      setToast('')
      toastTimerRef.current = null
    }, 3200)
  }, [])

  const refresh = useCallback(async (isManual = false) => {
    // Skip background polling while the auth modal is waiting for a valid API key
    if (!isManual && (inFlightRef.current || isAuthModalOpen())) {
      return
    }

    if (isManual) setIsRefreshing(true)

    if (activeAbortController.current) {
      activeAbortController.current.abort()
    }

    const abortController = new AbortController()
    activeAbortController.current = abortController
    inFlightRef.current = true

    try {
      const [h, n, d, o, s, r, b] = await Promise.all([
        fetchHealth(abortController.signal),
        fetchNodes(abortController.signal),
        fetchDevices(abortController.signal),
        fetchOverrides(abortController.signal),
        fetchSchedules(abortController.signal).catch(() => []),
        fetchRules(abortController.signal).catch(() => []),
        fetchBatteries(abortController.signal).catch(() => []),
      ])

      if (activeAbortController.current !== abortController || abortController.signal.aborted) {
        return
      }

      setHealth(h)
      setNodes(n)
      setDevices(d)
      setOverrides(o)
      setSchedules(Array.isArray(s) ? s : [])
      setRules(Array.isArray(r) ? r : [])
      setBatteries(Array.isArray(b) ? b : [])
      setError('')
    } catch (e: any) {
      if (activeAbortController.current !== abortController || abortController.signal.aborted || e?.name === 'AbortError') {
        return
      }
      setError(e instanceof Error ? e.message : 'No se pudo comunicar con el controlador TerraNode')
    } finally {
      if (activeAbortController.current === abortController) {
        inFlightRef.current = false
        setLoading(false)
        setIsRefreshing(false)
      }
    }
  }, [])

  // Auto-polling con pausa en pérdida de foco (tab hidden)
  useEffect(() => {
    refresh()

    let intervalId: number | null = null

    const startPolling = () => {
      if (!intervalId) {
        intervalId = window.setInterval(() => {
          if (document.visibilityState === 'visible') {
            refresh()
          }
        }, pollIntervalMs)
      }
    }

    const stopPolling = () => {
      if (intervalId) {
        window.clearInterval(intervalId)
        intervalId = null
      }
    }

    const handleVisibilityChange = () => {
      if (document.visibilityState === 'visible') {
        refresh()
        startPolling()
      } else {
        stopPolling()
      }
    }

    startPolling()
    document.addEventListener('visibilitychange', handleVisibilityChange)
    const unsubscribeAuth = onAuthChanged((apiKey) => {
      if (apiKey) {
        refresh(true)
      }
    })

    return () => {
      stopPolling()
      unsubscribeAuth()
      document.removeEventListener('visibilitychange', handleVisibilityChange)
      if (activeAbortController.current) {
        activeAbortController.current.abort()
      }
      if (toastTimerRef.current !== null) {
        window.clearTimeout(toastTimerRef.current)
      }
    }
  }, [refresh, pollIntervalMs])

  const executeDeviceCommand = async (
    device: Device,
    action: string,
    params: Record<string, any> = {},
    targetMode?: Mode,
    ttlSeconds: number | null = 300
  ) => {
    setBusyId(device.id)

    const computedTargetMode =
      targetMode ||
      (device.type === 'relay' || device.type === 'led'
        ? action === 'turn_on'
          ? 'MANUAL_ON'
          : 'MANUAL_OFF'
        : 'MANUAL_VALUE')

    // 1. Instant Optimistic Local UI Update (0ms latency for button state)
    setDevices((prev) =>
      prev.map((d) => {
        if (d.id === device.id) {
          const nextState = { ...d.current_state }
          if (action === 'turn_on') nextState.state = 'ON'
          if (action === 'turn_off') nextState.state = 'OFF'
          if (action === 'set_position' && typeof params.angle === 'number') {
            nextState.angle = params.angle
          }
          return {
            ...d,
            control_mode: computedTargetMode as Mode,
            override_active: true,
            current_state: nextState,
          }
        }
        return d
      })
    )

    try {
      const res = await apiFetch<any>(`/devices/${encodeURIComponent(device.id)}/command`, undefined, {
        method: 'POST',
        body: JSON.stringify({
          action,
          params,
          target_mode: computedTargetMode,
          user_id: 'dashboard_web',
          ttl_seconds: ttlSeconds,
        }),
      })

      // 2. Authoritative update from server response payload
      if (res && res.state_payload) {
        setDevices((prev) =>
          prev.map((d) => {
            if (d.id === device.id) {
              return {
                ...d,
                control_mode: (res.current_mode || computedTargetMode) as Mode,
                override_active: true,
                current_state: res.state_payload,
              }
            }
            return d
          })
        )
      }

      notify(`Comando '${action}' aplicado a ${device.id}`)
      // 3. Trigger non-blocking background refresh to sync other components
      refresh()
    } catch (e: any) {
      notify(e instanceof Error ? e.message : 'Error al enviar el comando al dispositivo')
      // Rollback on error
      refresh()
    } finally {
      setBusyId('')
    }
  }

  const restoreDeviceControl = async (deviceId: string) => {
    setBusyId(deviceId)

    // Instant Optimistic UI Update
    setDevices((prev) =>
      prev.map((d) => {
        if (d.id === deviceId) {
          return {
            ...d,
            control_mode: 'AUTO' as Mode,
            override_active: false,
          }
        }
        return d
      })
    )

    try {
      const res = await apiFetch<any>(`/devices/${encodeURIComponent(deviceId)}/restore-control`, undefined, {
        method: 'POST',
      })

      if (res && res.state_payload) {
        setDevices((prev) =>
          prev.map((d) => {
            if (d.id === deviceId) {
              return {
                ...d,
                control_mode: 'AUTO' as Mode,
                override_active: false,
                current_state: res.state_payload,
              }
            }
            return d
          })
        )
      }

      notify(`Control automático (AUTO) restaurado para ${deviceId}`)
      refresh()
    } catch (e: any) {
      notify(e instanceof Error ? e.message : 'Error al restaurar el control')
      refresh()
    } finally {
      setBusyId('')
    }
  }

  const triggerScheduleAction = async (scheduleId: string) => {
    setBusyId(`sched-${scheduleId}`)
    try {
      const res = await triggerSchedule(scheduleId)
      notify(res.message || `Tarea programada '${scheduleId}' disparada manualmente`)
      refresh()
    } catch (e: any) {
      notify(e instanceof Error ? e.message : 'Error al disparar la tarea programada')
    } finally {
      setBusyId('')
    }
  }

  const toggleScheduleAction = async (scheduleId: string) => {
    setBusyId(`sched-${scheduleId}`)
    try {
      const res = await toggleSchedule(scheduleId)
      notify(res.message || `Estado de '${scheduleId}' actualizado`)
      refresh()
    } catch (e: any) {
      notify(e instanceof Error ? e.message : 'Error al alternar la tarea programada')
    } finally {
      setBusyId('')
    }
  }

  const toggleRuleAction = async (ruleId: string) => {
    setBusyId(`rule-${ruleId}`)
    try {
      const res = await toggleRule(ruleId)
      notify(res.message || `Estado de regla '${ruleId}' actualizado`)
      refresh()
    } catch (e: any) {
      notify(e instanceof Error ? e.message : 'Error al alternar la regla de automatización')
    } finally {
      setBusyId('')
    }
  }

  const executeRawPinCommand = async (
    nodeId: string,
    commandType: 'digital_write' | 'analog_write',
    pin: string,
    value: number
  ) => {
    setBusyId(`node-${nodeId}`)
    try {
      await apiFetch(`/nodes/${encodeURIComponent(nodeId)}/pin`, undefined, {
        method: 'POST',
        body: JSON.stringify({ command_type: commandType, pin, value }),
      })
      notify(`Comando de Pin (${pin} = ${value}) enviado a nodo ${nodeId}`)
      refresh()
    } catch (e: any) {
      notify(e instanceof Error ? e.message : 'Fallo en la ejecución de pin crudo')
    } finally {
      setBusyId('')
    }
  }

  const restoreAllOverrides = async () => {
    if (!overrides.length) return
    setBusyId('global-restore')
    try {
      const res = await restoreAllOverridesApi()
      notify(res.message || 'Todos los dispositivos fueron restaurados al modo AUTO')
      refresh()
    } catch (e: any) {
      notify(e instanceof Error ? e.message : 'Error al restaurar overrides')
      refresh()
    } finally {
      setBusyId('')
    }
  }

  const refreshBatteryAction = async (batteryId: string) => {
    setBusyId(`bat-${batteryId}`)
    try {
      const updated = await fetchBattery(batteryId, true)
      setBatteries((prev) => prev.map((b) => (b.id === batteryId ? updated : b)))
      notify(`Lectura actualizada de batería '${batteryId}'`)
    } catch (e: any) {
      notify(e instanceof Error ? e.message : `No se pudo leer la batería '${batteryId}'`)
    } finally {
      setBusyId('')
    }
  }

  const reconnectBatteryAction = async (batteryId: string) => {
    setBusyId(`bat-${batteryId}`)
    try {
      const updated = await reconnectBattery(batteryId)
      setBatteries((prev) => prev.map((b) => (b.id === batteryId ? updated : b)))
      notify(`Reconexión completada para batería '${batteryId}'`)
    } catch (e: any) {
      notify(e instanceof Error ? e.message : `Error al reconectar batería '${batteryId}'`)
    } finally {
      setBusyId('')
    }
  }

  return {
    health,
    nodes,
    devices,
    batteries,
    overrides,
    schedules,
    rules,
    loading,
    isRefreshing,
    error,
    toast,
    busyId,
    notify,
    setToast,
    refresh: () => refresh(true),
    executeDeviceCommand,
    restoreDeviceControl,
    triggerScheduleAction,
    toggleScheduleAction,
    toggleRuleAction,
    executeRawPinCommand,
    restoreAllOverrides,
    refreshBatteryAction,
    reconnectBatteryAction,
  }
}
