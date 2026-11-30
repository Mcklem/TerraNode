'use client'

import { useCallback, useEffect, useRef, useState } from 'react'
import {
  fetchActuatorsHistory,
  fetchBatteriesHistory,
  fetchEventsHistory,
  fetchHistorySummary,
  fetchMeasurementsHistory,
  fetchNodesHistory,
  fetchSchedulesHistory,
  type ActuatorHistoryRecord,
  type BatteryHistoryRecord,
  type EventRecord,
  type MeasurementRecord,
  type NodeHistoryRecord,
  type ScheduleHistoryRecord,
} from '@/lib/terranode-api'

export type HistoryTab = 'measurements' | 'batteries' | 'actuators' | 'nodes' | 'schedules' | 'events'

export function useHistory() {
  const [activeTab, setActiveTab] = useState<HistoryTab>('measurements')

  const [page, setPage] = useState(1)
  const [limit, setLimit] = useState(25)

  const [deviceIdFilter, setDeviceIdFilter] = useState('')
  const [batteryIdFilter, setBatteryIdFilter] = useState('')
  const [nodeIdFilter, setNodeIdFilter] = useState('')
  const [scheduleIdFilter, setScheduleIdFilter] = useState('')
  const [sourceFilter, setSourceFilter] = useState('')
  const [topicFilter, setTopicFilter] = useState('')

  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')

  // Totales para los badges de las pestañas
  const [totals, setTotals] = useState({
    measurements: 0,
    batteries: 0,
    actuators: 0,
    nodes: 0,
    schedules: 0,
    events: 0,
  })

  const [measurementsData, setMeasurementsData] = useState<{ total: number; records: MeasurementRecord[] }>({
    total: 0,
    records: [],
  })

  const [batteriesData, setBatteriesData] = useState<{ total: number; records: BatteryHistoryRecord[] }>({
    total: 0,
    records: [],
  })

  const [actuatorsData, setActuatorsData] = useState<{ total: number; records: ActuatorHistoryRecord[] }>({
    total: 0,
    records: [],
  })

  const [nodesData, setNodesData] = useState<{ total: number; records: NodeHistoryRecord[] }>({
    total: 0,
    records: [],
  })

  const [schedulesData, setSchedulesData] = useState<{ total: number; records: ScheduleHistoryRecord[] }>({
    total: 0,
    records: [],
  })

  const [eventsData, setEventsData] = useState<{ total: number; records: EventRecord[] }>({
    total: 0,
    records: [],
  })

  const activeAbortRef = useRef<AbortController | null>(null)
  const totalsAbortRef = useRef<AbortController | null>(null)

  const [debouncedDeviceId, setDebouncedDeviceId] = useState('')
  const [debouncedBatteryId, setDebouncedBatteryId] = useState('')
  const [debouncedNodeId, setDebouncedNodeId] = useState('')
  const [debouncedScheduleId, setDebouncedScheduleId] = useState('')
  const [debouncedSource, setSourceDebounced] = useState('')
  const [debouncedTopic, setDebouncedTopic] = useState('')

  // Debounce filter inputs by 300ms
  useEffect(() => {
    const timer = setTimeout(() => {
      setDebouncedDeviceId(deviceIdFilter)
      setDebouncedBatteryId(batteryIdFilter)
      setDebouncedNodeId(nodeIdFilter)
      setDebouncedScheduleId(scheduleIdFilter)
      setSourceDebounced(sourceFilter)
      setDebouncedTopic(topicFilter)
    }, 300)
    return () => clearTimeout(timer)
  }, [deviceIdFilter, batteryIdFilter, nodeIdFilter, scheduleIdFilter, sourceFilter, topicFilter])

  // Carga de totales en una sola petición consolidada (/history/summary)
  const loadTotals = useCallback(async () => {
    if (totalsAbortRef.current) {
      totalsAbortRef.current.abort()
    }
    const controller = new AbortController()
    totalsAbortRef.current = controller

    try {
      const summary = await fetchHistorySummary(controller.signal)
      if (totalsAbortRef.current !== controller || controller.signal.aborted) return
      setTotals({
        measurements: summary?.measurements ?? 0,
        batteries: summary?.batteries ?? 0,
        actuators: summary?.actuators ?? 0,
        nodes: summary?.nodes ?? 0,
        schedules: summary?.schedules ?? 0,
        events: summary?.events ?? 0,
      })
    } catch {
      // Ignorar errores silenciosos en la precarga de contadores
    }
  }, [])

  const loadData = useCallback(async () => {
    if (activeAbortRef.current) {
      activeAbortRef.current.abort()
    }
    const controller = new AbortController()
    activeAbortRef.current = controller

    setLoading(true)
    setError('')

    const offset = (page - 1) * limit

    try {
      if (activeTab === 'measurements') {
        const res = await fetchMeasurementsHistory(debouncedDeviceId || undefined, limit, offset, controller.signal)
        if (activeAbortRef.current !== controller || controller.signal.aborted) return
        const records = Array.isArray(res?.data) ? res.data : []
        const total = typeof res?.total === 'number' ? res.total : records.length
        setMeasurementsData({ total, records })
        if (!debouncedDeviceId) {
          setTotals((prev) => ({ ...prev, measurements: total }))
        }
      } else if (activeTab === 'batteries') {
        const res = await fetchBatteriesHistory(debouncedBatteryId || undefined, limit, offset, controller.signal)
        if (activeAbortRef.current !== controller || controller.signal.aborted) return
        const records = Array.isArray(res?.data) ? res.data : []
        const total = typeof res?.total === 'number' ? res.total : records.length
        setBatteriesData({ total, records })
        if (!debouncedBatteryId) {
          setTotals((prev) => ({ ...prev, batteries: total }))
        }
      } else if (activeTab === 'actuators') {
        const res = await fetchActuatorsHistory(
          debouncedDeviceId || undefined,
          debouncedSource || undefined,
          limit,
          offset,
          controller.signal
        )
        if (activeAbortRef.current !== controller || controller.signal.aborted) return
        const records = Array.isArray(res?.data) ? res.data : []
        const total = typeof res?.total === 'number' ? res.total : records.length
        setActuatorsData({ total, records })
        if (!debouncedDeviceId && !debouncedSource) {
          setTotals((prev) => ({ ...prev, actuators: total }))
        }
      } else if (activeTab === 'nodes') {
        const res = await fetchNodesHistory(debouncedNodeId || undefined, limit, offset, controller.signal)
        if (activeAbortRef.current !== controller || controller.signal.aborted) return
        const records = Array.isArray(res?.data) ? res.data : []
        const total = typeof res?.total === 'number' ? res.total : records.length
        setNodesData({ total, records })
        if (!debouncedNodeId) {
          setTotals((prev) => ({ ...prev, nodes: total }))
        }
      } else if (activeTab === 'schedules') {
        const res = await fetchSchedulesHistory(
          debouncedScheduleId || undefined,
          debouncedDeviceId || undefined,
          limit,
          offset,
          controller.signal
        )
        if (activeAbortRef.current !== controller || controller.signal.aborted) return
        const records = Array.isArray(res?.data) ? res.data : []
        const total = typeof res?.total === 'number' ? res.total : records.length
        setSchedulesData({ total, records })
        if (!debouncedScheduleId && !debouncedDeviceId) {
          setTotals((prev) => ({ ...prev, schedules: total }))
        }
      } else if (activeTab === 'events') {
        const res = await fetchEventsHistory(debouncedTopic || undefined, limit, offset, controller.signal)
        if (activeAbortRef.current !== controller || controller.signal.aborted) return
        const records = Array.isArray(res?.data) ? res.data : []
        const total = typeof res?.total === 'number' ? res.total : records.length
        setEventsData({ total, records })
        if (!debouncedTopic) {
          setTotals((prev) => ({ ...prev, events: total }))
        }
      }
    } catch (e: any) {
      if (activeAbortRef.current !== controller || controller.signal.aborted || e?.name === 'AbortError') {
        return
      }
      setError(e instanceof Error ? e.message : 'No se pudieron cargar los registros de histórico')
    } finally {
      if (activeAbortRef.current === controller) {
        setLoading(false)
      }
    }
  }, [
    activeTab,
    page,
    limit,
    debouncedDeviceId,
    debouncedBatteryId,
    debouncedNodeId,
    debouncedScheduleId,
    debouncedSource,
    debouncedTopic,
  ])

  useEffect(() => {
    loadTotals()
    return () => {
      if (totalsAbortRef.current) {
        totalsAbortRef.current.abort()
      }
    }
  }, [loadTotals])

  useEffect(() => {
    loadData()
    return () => {
      if (activeAbortRef.current) {
        activeAbortRef.current.abort()
      }
    }
  }, [loadData])

  const refresh = useCallback(() => {
    loadTotals()
    return loadData()
  }, [loadTotals, loadData])

  const handleTabChange = (tab: HistoryTab) => {
    setActiveTab(tab)
    setPage(1)
  }

  const handleLimitChange = (newLimit: number) => {
    setLimit(newLimit)
    setPage(1)
  }

  return {
    activeTab,
    setActiveTab: handleTabChange,
    page,
    setPage,
    limit,
    setLimit: handleLimitChange,
    deviceIdFilter,
    setDeviceIdFilter: (val: string) => { setDeviceIdFilter(val); setPage(1); },
    batteryIdFilter,
    setBatteryIdFilter: (val: string) => { setBatteryIdFilter(val); setPage(1); },
    nodeIdFilter,
    setNodeIdFilter: (val: string) => { setNodeIdFilter(val); setPage(1); },
    scheduleIdFilter,
    setScheduleIdFilter: (val: string) => { setScheduleIdFilter(val); setPage(1); },
    sourceFilter,
    setSourceFilter: (val: string) => { setSourceFilter(val); setPage(1); },
    topicFilter,
    setTopicFilter: (val: string) => { setTopicFilter(val); setPage(1); },
    loading,
    error,
    totals,
    measurementsData,
    batteriesData,
    actuatorsData,
    nodesData,
    schedulesData,
    eventsData,
    refresh,
  }
}
