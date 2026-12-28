'use client'

import { Fragment, useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  Activity,
  AlertTriangle,
  BatteryCharging,
  CheckSquare,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  Clock,
  Code,
  Cpu,
  Download,
  FileJson,
  Filter,
  LineChart,
  Power,
  RefreshCw,
  RotateCcw,
  Search,
  Square,
  Trash2,
  Zap,
} from 'lucide-react'
import {
  deleteHistoryRecords,
  deleteSingleHistoryRecord,
  exportHistoryFile,
  isActuator,
  isSensor,
  queryAdvancedActuators,
  queryAdvancedBatteries,
  queryAdvancedEvents,
  queryAdvancedMeasurements,
  queryAdvancedNodes,
  queryAdvancedSchedules,
  type ActuatorHistoryRecord,
  type BatteryHistoryRecord,
  type BatterySnapshot,
  type DeleteHistoryPayload,
  type DeleteHistoryResponse,
  type Device,
  type EventRecord,
  type ExportHistoryParams,
  type FilteredStats,
  type HistoryTableCategory,
  type MeasurementRecord,
  type NodeHistoryRecord,
  type ScheduleHistoryRecord,
  type StorageStats,
  type TerraNode,
} from '@/lib/terranode-api'
import { formatDriverName } from '@/lib/constants'

interface ReadingsExplorerTabProps {
  storageStats: StorageStats | null
  devices: Device[]
  nodes: TerraNode[]
  batteries: BatterySnapshot[]
  initialCategory?: HistoryTableCategory
  initialDevice?: string
  initialFromTs?: number
  initialToTs?: number
  onNotify: (msg: string) => void
  onDataMutated: () => void
  onOpenPreviewDelete: (
    preview: DeleteHistoryResponse,
    payload: DeleteHistoryPayload,
    exportHelperParams?: ExportHistoryParams,
    title?: string
  ) => void
  onInspectInChart: (sensorIds: string[], fromTs?: number, toTs?: number) => void
}

type PresetRange = 'all' | '1h' | '6h' | '24h' | '7d' | '30d' | 'custom'

function toLocalDatetimeInputValue(unixSec?: number): string {
  if (!unixSec) return ''
  const d = new Date(unixSec * 1000)
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`
}

function parseLocalDatetimeInput(val: string): number | undefined {
  if (!val) return undefined
  const ms = new Date(val).getTime()
  return Number.isFinite(ms) ? ms / 1000 : undefined
}

function fmtFixed(val: unknown, digits: number, fallback = '—'): string {
  if (val === null || val === undefined || val === '') return fallback
  const num = typeof val === 'number' ? val : Number(val)
  return Number.isFinite(num) ? num.toFixed(digits) : fallback
}

export function ReadingsExplorerTab({
  storageStats,
  devices,
  nodes,
  batteries,
  initialCategory = 'measurements',
  initialDevice,
  initialFromTs,
  initialToTs,
  onNotify,
  onDataMutated,
  onOpenPreviewDelete,
  onInspectInChart,
}: ReadingsExplorerTabProps) {
  const [category, setCategory] = useState<HistoryTableCategory>(initialCategory)
  const [selectedEntities, setSelectedEntities] = useState<string[]>(
    initialDevice ? [initialDevice] : []
  )
  const [nodeFilter, setNodeFilter] = useState('')
  const [unitFilter, setUnitFilter] = useState('')
  const [statusFilter, setStatusFilter] = useState('')
  const [sourceFilter, setSourceFilter] = useState('')
  const [chargeStateFilter, setChargeStateFilter] = useState('')
  const [scheduleIdFilter, setScheduleIdFilter] = useState('')
  const [topicFilter, setTopicFilter] = useState('')
  const [senderFilter, setSenderFilter] = useState('')
  const [textQuery, setTextQuery] = useState('')

  const [preset, setPreset] = useState<PresetRange>(
    initialFromTs || initialToTs ? 'custom' : '24h'
  )
  const [fromInput, setFromInput] = useState<string>(toLocalDatetimeInputValue(initialFromTs))
  const [toInput, setToInput] = useState<string>(toLocalDatetimeInputValue(initialToTs))

  const [minValInput, setMinValInput] = useState('')
  const [maxValInput, setMaxValInput] = useState('')
  const [minDeltaInput, setMinDeltaInput] = useState('')
  const [outsideRange, setOutsideRange] = useState(false)
  const [onlyErrors, setOnlyErrors] = useState(false)

  const [sortBy, setSortBy] = useState<string>('timestamp')
  const [order, setOrder] = useState<'desc' | 'asc'>('desc')
  const [limit, setLimit] = useState<number>(50)
  const [page, setPage] = useState<number>(1)

  const [loading, setLoading] = useState(false)
  const [busyAction, setBusyAction] = useState(false)
  const [error, setError] = useState('')

  const [resultState, setResultState] = useState<{
    category: HistoryTableCategory
    records: any[]
    total: number
    stats: FilteredStats | null
  }>({
    category: initialCategory,
    records: [],
    total: 0,
    stats: null,
  })

  const isCurrentCategoryLoaded = resultState.category === category
  const records = isCurrentCategoryLoaded ? resultState.records : []
  const total = isCurrentCategoryLoaded ? resultState.total : 0
  const stats = isCurrentCategoryLoaded ? resultState.stats : null

  const [selectedRowIds, setSelectedRowIds] = useState<Set<number>>(new Set())
  const [expandedEventId, setExpandedEventId] = useState<number | null>(null)

  const abortRef = useRef<AbortController | null>(null)

  // Sync external navigation props when jumping from Analytics or Dashboard deep link
  useEffect(() => {
    if (initialCategory) setCategory(initialCategory)
  }, [initialCategory])

  useEffect(() => {
    if (initialDevice) {
      setSelectedEntities([initialDevice])
      setPage(1)
    }
  }, [initialDevice])

  useEffect(() => {
    if (initialFromTs || initialToTs) {
      setPreset('custom')
      setFromInput(toLocalDatetimeInputValue(initialFromTs))
      setToInput(toLocalDatetimeInputValue(initialToTs))
      setPage(1)
    }
  }, [initialFromTs, initialToTs])

  // Entity chips catalog for current category (combining active config + historical/orphan DB entities)
  const entityCatalog = useMemo(() => {
    const map = new Map<string, { id: string; count?: number; isOrphan?: boolean; meta?: string }>()

    if (category === 'measurements') {
      ;(storageStats?.sensors || []).forEach((s) => {
        map.set(s.id, {
          id: s.id,
          count: s.count,
          isOrphan: s.is_orphan,
          meta: s.unit || undefined,
        })
      })
      devices.filter(isSensor).forEach((d) => {
        if (!map.has(d.id)) {
          map.set(d.id, { id: d.id, count: 0, isOrphan: false })
        }
      })
    } else if (category === 'batteries') {
      ;(storageStats?.batteries || []).forEach((b) => {
        map.set(b.id, {
          id: b.id,
          count: b.count,
          isOrphan: b.is_orphan,
          meta: b.provider,
        })
      })
      batteries.forEach((b) => {
        if (!map.has(b.id)) {
          map.set(b.id, { id: b.id, count: 0, isOrphan: false, meta: b.provider })
        }
      })
    } else if (category === 'actuators' || category === 'schedules') {
      ;(storageStats?.actuators || []).forEach((a) => {
        map.set(a.id, { id: a.id, count: a.count, isOrphan: a.is_orphan })
      })
      devices.filter(isActuator).forEach((d) => {
        if (!map.has(d.id)) {
          map.set(d.id, { id: d.id, count: 0, isOrphan: false })
        }
      })
    } else if (category === 'nodes') {
      ;(storageStats?.nodes || []).forEach((n) => {
        map.set(n.id, { id: n.id, count: n.count, isOrphan: n.is_orphan })
      })
      nodes.forEach((n) => {
        if (!map.has(n.id)) {
          map.set(n.id, { id: n.id, count: 0, isOrphan: false })
        }
      })
    }

    return Array.from(map.values())
  }, [category, storageStats, devices, batteries, nodes])

  const resolvedTimeWindow = useMemo(() => {
    const presetHoursMap: Record<string, number | undefined> = {
      '1h': 1,
      '6h': 6,
      '24h': 24,
      '7d': 168,
      '30d': 720,
    }
    if (preset === 'custom') {
      return {
        hours: undefined,
        fromTs: parseLocalDatetimeInput(fromInput),
        toTs: parseLocalDatetimeInput(toInput),
      }
    }
    if (preset === 'all') {
      return { hours: undefined, fromTs: undefined, toTs: undefined }
    }
    return { hours: presetHoursMap[preset], fromTs: undefined, toTs: undefined }
  }, [preset, fromInput, toInput])

  const parsedMin = minValInput.trim() !== '' ? Number(minValInput) : undefined
  const parsedMax = maxValInput.trim() !== '' ? Number(maxValInput) : undefined
  const parsedMinDelta = minDeltaInput.trim() !== '' ? Number(minDeltaInput) : undefined

  const loadRecords = useCallback(async () => {
    if (abortRef.current) {
      abortRef.current.abort()
    }
    const controller = new AbortController()
    abortRef.current = controller

    setLoading(true)
    setError('')

    const offset = (page - 1) * limit
    const { hours, fromTs, toTs } = resolvedTimeWindow

    try {
      if (category === 'measurements') {
        const res = await queryAdvancedMeasurements(
          {
            deviceIds: selectedEntities.length ? selectedEntities : undefined,
            nodeId: nodeFilter || undefined,
            hours,
            fromTs,
            toTs,
            status: statusFilter || undefined,
            onlyErrors,
            unit: unitFilter || undefined,
            minValue: Number.isFinite(parsedMin) ? parsedMin : undefined,
            maxValue: Number.isFinite(parsedMax) ? parsedMax : undefined,
            outsideRange,
            sortBy: (['timestamp', 'value', 'device_id', 'id'].includes(sortBy)
              ? sortBy
              : 'timestamp') as any,
            order,
            limit,
            offset,
            includeStats: true,
          },
          controller.signal
        )
        if (controller.signal.aborted) return
        setResultState({
          category: 'measurements',
          records: res.data || [],
          total: res.total || 0,
          stats: res.stats || null,
        })
      } else if (category === 'batteries') {
        const res = await queryAdvancedBatteries(
          {
            batteryIds: selectedEntities.length ? selectedEntities : undefined,
            hours,
            fromTs,
            toTs,
            chargeState: chargeStateFilter || undefined,
            onlyFaults: onlyErrors,
            minSoc: Number.isFinite(parsedMin) ? parsedMin : undefined,
            maxSoc: Number.isFinite(parsedMax) ? parsedMax : undefined,
            minDeltaMv: Number.isFinite(parsedMinDelta) ? parsedMinDelta : undefined,
            outsideRange,
            sortBy: (
              [
                'timestamp',
                'soc_percent',
                'voltage_v',
                'power_w',
                'temperature_c',
                'cell_delta_mv',
                'battery_id',
                'id',
              ].includes(sortBy)
                ? sortBy
                : 'timestamp'
            ) as any,
            order,
            limit,
            offset,
            includeStats: true,
          },
          controller.signal
        )
        if (controller.signal.aborted) return
        setResultState({
          category: 'batteries',
          records: res.data || [],
          total: res.total || 0,
          stats: res.stats || null,
        })
      } else if (category === 'actuators') {
        const res = await queryAdvancedActuators(
          {
            deviceIds: selectedEntities.length ? selectedEntities : undefined,
            source: sourceFilter || undefined,
            state: statusFilter || undefined,
            q: textQuery || undefined,
            hours,
            fromTs,
            toTs,
            order,
            limit,
            offset,
            includeStats: true,
          },
          controller.signal
        )
        if (controller.signal.aborted) return
        setResultState({
          category: 'actuators',
          records: res.data || [],
          total: res.total || 0,
          stats: res.stats || null,
        })
      } else if (category === 'nodes') {
        const res = await queryAdvancedNodes(
          {
            nodeIds: selectedEntities.length ? selectedEntities : undefined,
            event: statusFilter || undefined,
            hours,
            fromTs,
            toTs,
            order,
            limit,
            offset,
            includeStats: true,
          },
          controller.signal
        )
        if (controller.signal.aborted) return
        setResultState({
          category: 'nodes',
          records: res.data || [],
          total: res.total || 0,
          stats: res.stats || null,
        })
      } else if (category === 'schedules') {
        const res = await queryAdvancedSchedules(
          {
            scheduleId: scheduleIdFilter || undefined,
            deviceIds: selectedEntities.length ? selectedEntities : undefined,
            status: statusFilter || undefined,
            hours,
            fromTs,
            toTs,
            order,
            limit,
            offset,
            includeStats: true,
          },
          controller.signal
        )
        if (controller.signal.aborted) return
        setResultState({
          category: 'schedules',
          records: res.data || [],
          total: res.total || 0,
          stats: res.stats || null,
        })
      } else if (category === 'events') {
        const res = await queryAdvancedEvents(
          {
            topic: topicFilter || undefined,
            sender: senderFilter || undefined,
            q: textQuery || undefined,
            hours,
            fromTs,
            toTs,
            order,
            limit,
            offset,
            includeStats: true,
          },
          controller.signal
        )
        if (controller.signal.aborted) return
        setResultState({
          category: 'events',
          records: res.data || [],
          total: res.total || 0,
          stats: res.stats || null,
        })
      }
    } catch (e: any) {
      if (controller.signal.aborted || e?.name === 'AbortError') return
      setError(e?.message || 'Error al ejecutar la búsqueda avanzada.')
    } finally {
      if (abortRef.current === controller) {
        setLoading(false)
      }
    }
  }, [
    category,
    selectedEntities,
    nodeFilter,
    unitFilter,
    statusFilter,
    sourceFilter,
    chargeStateFilter,
    scheduleIdFilter,
    topicFilter,
    senderFilter,
    textQuery,
    resolvedTimeWindow,
    parsedMin,
    parsedMax,
    parsedMinDelta,
    outsideRange,
    onlyErrors,
    sortBy,
    order,
    limit,
    page,
  ])

  useEffect(() => {
    const delay = isCurrentCategoryLoaded ? 200 : 0
    if (!isCurrentCategoryLoaded) {
      setLoading(true)
    }
    const timer = setTimeout(() => {
      loadRecords()
    }, delay)
    return () => clearTimeout(timer)
  }, [loadRecords, isCurrentCategoryLoaded])

  useEffect(() => {
    setSelectedRowIds(new Set())
  }, [category, page, limit])

  const handleCategorySwitch = (next: HistoryTableCategory) => {
    if (next === category) return
    setLoading(true)
    setError('')
    setCategory(next)
    setSelectedEntities([])
    setStatusFilter('')
    setSourceFilter('')
    setUnitFilter('')
    setMinValInput('')
    setMaxValInput('')
    setMinDeltaInput('')
    setOutsideRange(false)
    setOnlyErrors(false)
    setSortBy('timestamp')
    setPage(1)
  }

  const resetFilters = () => {
    setSelectedEntities([])
    setNodeFilter('')
    setUnitFilter('')
    setStatusFilter('')
    setSourceFilter('')
    setChargeStateFilter('')
    setScheduleIdFilter('')
    setTopicFilter('')
    setSenderFilter('')
    setTextQuery('')
    setPreset('24h')
    setFromInput('')
    setToInput('')
    setMinValInput('')
    setMaxValInput('')
    setMinDeltaInput('')
    setOutsideRange(false)
    setOnlyErrors(false)
    setSortBy('timestamp')
    setOrder('desc')
    setPage(1)
  }

  const toggleEntityChip = (id: string) => {
    setSelectedEntities((prev) =>
      prev.includes(id) ? prev.filter((item) => item !== id) : [...prev, id]
    )
    setPage(1)
  }

  const toggleRowSelection = (id: number) => {
    setSelectedRowIds((prev) => {
      const next = new Set(prev)
      if (next.has(id)) next.delete(id)
      else next.add(id)
      return next
    })
  }

  const allPageSelected =
    records.length > 0 && records.every((r) => selectedRowIds.has(r.id))

  const toggleSelectPage = () => {
    if (allPageSelected) {
      setSelectedRowIds(new Set())
    } else {
      setSelectedRowIds(new Set(records.map((r) => r.id)))
    }
  }

  const buildCurrentExportParams = (
    fmt: 'csv' | 'json',
    explicitIds?: number[]
  ): ExportHistoryParams => {
    const { hours, fromTs, toTs } = resolvedTimeWindow
    return {
      table: category,
      format: fmt,
      ids: explicitIds,
      hours: explicitIds ? undefined : hours,
      fromTs: explicitIds ? undefined : fromTs,
      toTs: explicitIds ? undefined : toTs,
      deviceIds:
        !explicitIds && ['measurements', 'actuators', 'schedules'].includes(category) && selectedEntities.length
          ? selectedEntities
          : undefined,
      batteryIds:
        !explicitIds && category === 'batteries' && selectedEntities.length
          ? selectedEntities
          : undefined,
      nodeIds:
        !explicitIds && category === 'nodes' && selectedEntities.length
          ? selectedEntities
          : undefined,
      scheduleId: !explicitIds && scheduleIdFilter ? scheduleIdFilter : undefined,
      topic: !explicitIds && topicFilter ? topicFilter : undefined,
      sender: !explicitIds && senderFilter ? senderFilter : undefined,
      source: !explicitIds && sourceFilter ? sourceFilter : undefined,
      status: !explicitIds && statusFilter && category !== 'nodes' ? statusFilter : undefined,
      event: !explicitIds && statusFilter && category === 'nodes' ? statusFilter : undefined,
      unit: !explicitIds && unitFilter ? unitFilter : undefined,
      chargeState: !explicitIds && chargeStateFilter ? chargeStateFilter : undefined,
      q: !explicitIds && textQuery ? textQuery : undefined,
      onlyErrors: !explicitIds && onlyErrors ? true : undefined,
      minValue: !explicitIds && Number.isFinite(parsedMin) ? parsedMin : undefined,
      maxValue: !explicitIds && Number.isFinite(parsedMax) ? parsedMax : undefined,
      outsideRange: !explicitIds && outsideRange ? true : undefined,
      order,
    }
  }

  const handleExport = async (fmt: 'csv' | 'json', explicitIds?: number[]) => {
    setBusyAction(true)
    try {
      await exportHistoryFile(buildCurrentExportParams(fmt, explicitIds))
      onNotify(
        explicitIds
          ? `Exportados ${explicitIds.length} registros seleccionados en ${fmt.toUpperCase()}`
          : `Descarga ${fmt.toUpperCase()} iniciada para el filtro actual`
      )
    } catch (e: any) {
      onNotify(e?.message || 'No se pudo exportar el archivo.')
    } finally {
      setBusyAction(false)
    }
  }

  const handleDeleteSingle = async (recordId: number) => {
    setBusyAction(true)
    try {
      await deleteSingleHistoryRecord(category, recordId)
      setSelectedRowIds((prev) => {
        const next = new Set(prev)
        next.delete(recordId)
        return next
      })
      onNotify(`Registro #${recordId} eliminado correctamente.`)
      onDataMutated()
      await loadRecords()
    } catch (e: any) {
      onNotify(e?.message || `Error eliminando registro #${recordId}`)
    } finally {
      setBusyAction(false)
    }
  }

  const handleRequestDeleteSelected = async () => {
    const ids = Array.from(selectedRowIds)
    if (!ids.length) return
    setBusyAction(true)
    try {
      const payload: DeleteHistoryPayload = {
        table: category,
        ids,
        dry_run: true,
      }
      const preview = await deleteHistoryRecords(payload)
      onOpenPreviewDelete(
        preview,
        payload,
        buildCurrentExportParams('csv', ids),
        `Eliminar ${ids.length} registro(s) seleccionados`
      )
    } catch (e: any) {
      onNotify(e?.message || 'No se pudo calcular la vista previa de borrado.')
    } finally {
      setBusyAction(false)
    }
  }

  const handleRequestDeleteCurrentFilter = async () => {
    setBusyAction(true)
    try {
      const { hours, fromTs, toTs } = resolvedTimeWindow
      const computedFromTs =
        fromTs !== undefined
          ? fromTs
          : hours !== undefined
          ? Date.now() / 1000 - hours * 3600
          : undefined

      const payload: DeleteHistoryPayload = {
        table: category,
        from_ts: computedFromTs,
        to_ts: toTs,
        device_ids:
          ['measurements', 'actuators', 'schedules'].includes(category) && selectedEntities.length
            ? selectedEntities
            : undefined,
        battery_ids:
          category === 'batteries' && selectedEntities.length ? selectedEntities : undefined,
        node_ids: category === 'nodes' && selectedEntities.length ? selectedEntities : undefined,
        schedule_id: scheduleIdFilter || undefined,
        topic: topicFilter || undefined,
        sender: senderFilter || undefined,
        source: sourceFilter || undefined,
        status: category !== 'nodes' && statusFilter ? statusFilter : undefined,
        event: category === 'nodes' && statusFilter ? statusFilter : undefined,
        unit: unitFilter || undefined,
        charge_state: chargeStateFilter || undefined,
        q: textQuery || undefined,
        only_errors: onlyErrors || undefined,
        min_value: Number.isFinite(parsedMin) ? parsedMin : undefined,
        max_value: Number.isFinite(parsedMax) ? parsedMax : undefined,
        outside_range: outsideRange || undefined,
        dry_run: true,
      }
      const preview = await deleteHistoryRecords(payload)
      onOpenPreviewDelete(
        preview,
        payload,
        buildCurrentExportParams('csv'),
        'Borrar registros coincidentes con la búsqueda actual'
      )
    } catch (e: any) {
      onNotify(e?.message || 'Especifica al menos un filtro o rango temporal antes de borrar.')
    } finally {
      setBusyAction(false)
    }
  }

  const totalPages = Math.max(1, Math.ceil(total / limit))

  const categoryTabs: Array<{
    id: HistoryTableCategory
    label: string
    icon: any
    count: number
  }> = [
    {
      id: 'measurements',
      label: 'Sensores',
      icon: Activity,
      count: storageStats?.tables?.measurements?.count ?? 0,
    },
    {
      id: 'batteries',
      label: 'Baterías BMS',
      icon: BatteryCharging,
      count: storageStats?.tables?.batteries?.count ?? 0,
    },
    {
      id: 'actuators',
      label: 'Actuadores',
      icon: Power,
      count: storageStats?.tables?.actuators?.count ?? 0,
    },
    {
      id: 'schedules',
      label: 'Programaciones',
      icon: Clock,
      count: storageStats?.tables?.schedules?.count ?? 0,
    },
    {
      id: 'nodes',
      label: 'Nodos Hardware',
      icon: Cpu,
      count: storageStats?.tables?.nodes?.count ?? 0,
    },
    {
      id: 'events',
      label: 'Bus de Eventos',
      icon: Zap,
      count: storageStats?.tables?.events?.count ?? 0,
    },
  ]

  return (
    <div className="space-y-4">
      {/* Unified Category Switcher */}
      <div className="flex flex-wrap items-center gap-1.5 p-1.5 rounded-xl border border-[var(--border)] bg-[#071318]">
        {categoryTabs.map((t) => {
          const Icon = t.icon
          const active = category === t.id
          return (
            <button
              key={t.id}
              type="button"
              onClick={() => handleCategorySwitch(t.id)}
              className={`flex items-center gap-2 px-3.5 py-2 rounded-lg text-xs font-mono transition-colors ${
                active
                  ? 'bg-[#0e2a31] text-[var(--accent)] border border-[#1d5661] font-bold'
                  : 'text-[var(--muted-foreground)] hover:text-[var(--foreground)] hover:bg-white/[0.03] border border-transparent'
              }`}
            >
              <Icon size={14} />
              <span>{t.label}</span>
              <span className="px-1.5 py-0.2 rounded text-[10px] bg-[#050d11] text-[var(--muted-foreground)]">
                {t.count.toLocaleString()}
              </span>
            </button>
          )
        })}
      </div>

      {/* Advanced Filters Card */}
      <div className="rounded-xl border border-[var(--border)] bg-[var(--card)] p-4 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-[var(--border)] pb-3">
          <div className="flex items-center gap-2 text-xs font-mono text-[var(--accent)]">
            <Filter size={14} />
            <span className="font-bold uppercase tracking-wider">Motor de Búsqueda y Filtrado Avanzado</span>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            {/* Time Presets */}
            <div className="flex items-center rounded-lg border border-[var(--border)] bg-[#061014] p-0.5 font-mono text-[11px]">
              {(
                [
                  { id: '1h', label: '1h' },
                  { id: '6h', label: '6h' },
                  { id: '24h', label: '24h' },
                  { id: '7d', label: '7d' },
                  { id: '30d', label: '30d' },
                  { id: 'all', label: 'Todo' },
                  { id: 'custom', label: 'Fechas' },
                ] as Array<{ id: PresetRange; label: string }>
              ).map((p) => (
                <button
                  key={p.id}
                  type="button"
                  onClick={() => {
                    setPreset(p.id)
                    setPage(1)
                  }}
                  className={`px-2.5 py-1 rounded-md transition-colors ${
                    preset === p.id
                      ? 'bg-[var(--accent)] text-[#071014] font-bold'
                      : 'text-[var(--muted-foreground)] hover:text-[var(--foreground)]'
                  }`}
                >
                  {p.label}
                </button>
              ))}
            </div>

            <button
              type="button"
              onClick={resetFilters}
              className="quiet-button px-2.5 py-1.5 text-[11px]"
              title="Restablecer todos los filtros"
            >
              <RotateCcw size={13} />
              Limpiar
            </button>
          </div>
        </div>

        {/* Custom Date Range Row (always visible when preset === 'custom', or compact quick pickers) */}
        {preset === 'custom' && (
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 p-3 rounded-lg bg-[#061014] border border-[var(--border)] font-mono text-xs">
            <label className="space-y-1">
              <span className="text-[10px] text-[var(--muted-foreground)] uppercase">DESDE (FECHA Y HORA LOCAL)</span>
              <input
                type="datetime-local"
                value={fromInput}
                onChange={(e) => {
                  setFromInput(e.target.value)
                  setPage(1)
                }}
                className="w-full px-3 py-1.5 rounded bg-[#08151b] border border-[var(--border)] text-[var(--foreground)]"
              />
            </label>
            <label className="space-y-1">
              <span className="text-[10px] text-[var(--muted-foreground)] uppercase">HASTA (FECHA Y HORA LOCAL)</span>
              <input
                type="datetime-local"
                value={toInput}
                onChange={(e) => {
                  setToInput(e.target.value)
                  setPage(1)
                }}
                className="w-full px-3 py-1.5 rounded bg-[#08151b] border border-[var(--border)] text-[var(--foreground)]"
              />
            </label>
          </div>
        )}

        {/* Interactive Multi-Entity Chips */}
        {entityCatalog.length > 0 && (
          <div className="space-y-1.5">
            <div className="flex items-center justify-between text-[10px] font-mono text-[var(--muted-foreground)]">
              <span>
                FILTRAR POR ENTIDADES ({selectedEntities.length ? `${selectedEntities.length} seleccionadas` : 'Todas'}):
              </span>
              {selectedEntities.length > 0 && (
                <button
                  type="button"
                  onClick={() => {
                    setSelectedEntities([])
                    setPage(1)
                  }}
                  className="text-[var(--accent)] hover:underline"
                >
                  Mostrar todas
                </button>
              )}
            </div>
            <div className="flex flex-wrap gap-1.5">
              {entityCatalog.map((ent) => {
                const selected = selectedEntities.includes(ent.id)
                return (
                  <button
                    key={ent.id}
                    type="button"
                    onClick={() => toggleEntityChip(ent.id)}
                    className={`flex items-center gap-1.5 px-2.5 py-1 rounded-md text-xs font-mono border transition-colors ${
                      selected
                        ? 'bg-[var(--primary)]/15 border-[var(--primary)] text-[var(--primary)] font-bold'
                        : 'bg-[#061014] border-[var(--border)] text-[var(--foreground)] hover:border-[var(--accent)]/60'
                    }`}
                  >
                    <span>{ent.id}</span>
                    {ent.meta && (
                      <span className="text-[10px] text-[var(--muted-foreground)]">({ent.meta})</span>
                    )}
                    {ent.isOrphan && (
                      <span className="px-1 py-0.2 rounded text-[9px] bg-amber-500/20 text-amber-300 border border-amber-500/40">
                        HUÉRFANO
                      </span>
                    )}
                    {typeof ent.count === 'number' && ent.count > 0 && (
                      <span className="text-[10px] text-[var(--muted-foreground)]">
                        {ent.count.toLocaleString()}
                      </span>
                    )}
                  </button>
                )
              })}
            </div>
          </div>
        )}

        {/* Dynamic Category-Specific Filter Grid */}
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-3 font-mono text-xs">
          {category === 'measurements' && (
            <>
              <label className="space-y-1">
                <span className="text-[10px] text-[var(--muted-foreground)]">NODO HARDWARE</span>
                <select
                  value={nodeFilter}
                  onChange={(e) => {
                    setNodeFilter(e.target.value)
                    setPage(1)
                  }}
                  className="w-full px-2.5 py-1.5 rounded bg-[#061014] border border-[var(--border)] text-[var(--foreground)]"
                >
                  <option value="">Todos los nodos</option>
                  {nodes.map((n) => (
                    <option key={n.id} value={n.id}>
                      {n.id} ({n.host})
                    </option>
                  ))}
                </select>
              </label>

              <label className="space-y-1">
                <span className="text-[10px] text-[var(--muted-foreground)]">UNIDAD</span>
                <select
                  value={unitFilter}
                  onChange={(e) => {
                    setUnitFilter(e.target.value)
                    setPage(1)
                  }}
                  className="w-full px-2.5 py-1.5 rounded bg-[#061014] border border-[var(--border)] text-[var(--foreground)]"
                >
                  <option value="">Todas</option>
                  <option value="°C">°C (Temperatura)</option>
                  <option value="%">% (Humedad)</option>
                  <option value="raw">raw (ADC)</option>
                  <option value="hPa">hPa (Presión)</option>
                </select>
              </label>

              <label className="space-y-1">
                <span className="text-[10px] text-[var(--muted-foreground)]">VALOR MÍNIMO</span>
                <input
                  type="number"
                  step="any"
                  placeholder="ej. 0"
                  value={minValInput}
                  onChange={(e) => {
                    setMinValInput(e.target.value)
                    setPage(1)
                  }}
                  className="w-full px-2.5 py-1.5 rounded bg-[#061014] border border-[var(--border)] text-[var(--foreground)]"
                />
              </label>

              <label className="space-y-1">
                <span className="text-[10px] text-[var(--muted-foreground)]">VALOR MÁXIMO</span>
                <input
                  type="number"
                  step="any"
                  placeholder="ej. 100"
                  value={maxValInput}
                  onChange={(e) => {
                    setMaxValInput(e.target.value)
                    setPage(1)
                  }}
                  className="w-full px-2.5 py-1.5 rounded bg-[#061014] border border-[var(--border)] text-[var(--foreground)]"
                />
              </label>

              <label className="space-y-1">
                <span className="text-[10px] text-[var(--muted-foreground)]">ORDENAR POR</span>
                <div className="flex gap-1.5">
                  <select
                    value={sortBy}
                    onChange={(e) => {
                      setSortBy(e.target.value)
                      setPage(1)
                    }}
                    className="flex-1 px-2 py-1.5 rounded bg-[#061014] border border-[var(--border)] text-[var(--foreground)]"
                  >
                    <option value="timestamp">Fecha</option>
                    <option value="value">Valor</option>
                    <option value="device_id">Sensor</option>
                  </select>
                  <select
                    value={order}
                    onChange={(e) => {
                      setOrder(e.target.value as 'asc' | 'desc')
                      setPage(1)
                    }}
                    className="w-20 px-2 py-1.5 rounded bg-[#061014] border border-[var(--border)] text-[var(--foreground)]"
                  >
                    <option value="desc">DESC</option>
                    <option value="asc">ASC</option>
                  </select>
                </div>
              </label>
            </>
          )}

          {category === 'batteries' && (
            <>
              <label className="space-y-1">
                <span className="text-[10px] text-[var(--muted-foreground)]">ESTADO DE CARGA</span>
                <select
                  value={chargeStateFilter}
                  onChange={(e) => {
                    setChargeStateFilter(e.target.value)
                    setPage(1)
                  }}
                  className="w-full px-2.5 py-1.5 rounded bg-[#061014] border border-[var(--border)] text-[var(--foreground)]"
                >
                  <option value="">Todos</option>
                  <option value="charging">Cargando (charging)</option>
                  <option value="discharging">Descargando (discharging)</option>
                  <option value="idle">Reposo (idle)</option>
                </select>
              </label>

              <label className="space-y-1">
                <span className="text-[10px] text-[var(--muted-foreground)]">SOC MÍNIMO (%)</span>
                <input
                  type="number"
                  step="any"
                  placeholder="0"
                  value={minValInput}
                  onChange={(e) => {
                    setMinValInput(e.target.value)
                    setPage(1)
                  }}
                  className="w-full px-2.5 py-1.5 rounded bg-[#061014] border border-[var(--border)] text-[var(--foreground)]"
                />
              </label>

              <label className="space-y-1">
                <span className="text-[10px] text-[var(--muted-foreground)]">SOC MÁXIMO (%)</span>
                <input
                  type="number"
                  step="any"
                  placeholder="100"
                  value={maxValInput}
                  onChange={(e) => {
                    setMaxValInput(e.target.value)
                    setPage(1)
                  }}
                  className="w-full px-2.5 py-1.5 rounded bg-[#061014] border border-[var(--border)] text-[var(--foreground)]"
                />
              </label>

              <label className="space-y-1">
                <span className="text-[10px] text-[var(--muted-foreground)]">Δ CELDAS MÍN (mV)</span>
                <input
                  type="number"
                  placeholder="ej. 30"
                  value={minDeltaInput}
                  onChange={(e) => {
                    setMinDeltaInput(e.target.value)
                    setPage(1)
                  }}
                  className="w-full px-2.5 py-1.5 rounded bg-[#061014] border border-[var(--border)] text-[var(--foreground)]"
                />
              </label>

              <label className="space-y-1">
                <span className="text-[10px] text-[var(--muted-foreground)]">ORDENAR POR</span>
                <div className="flex gap-1.5">
                  <select
                    value={sortBy}
                    onChange={(e) => {
                      setSortBy(e.target.value)
                      setPage(1)
                    }}
                    className="flex-1 px-2 py-1.5 rounded bg-[#061014] border border-[var(--border)] text-[var(--foreground)]"
                  >
                    <option value="timestamp">Fecha</option>
                    <option value="soc_percent">SOC %</option>
                    <option value="voltage_v">Voltaje</option>
                    <option value="power_w">Potencia</option>
                    <option value="cell_delta_mv">Δ Celdas</option>
                  </select>
                  <select
                    value={order}
                    onChange={(e) => {
                      setOrder(e.target.value as 'asc' | 'desc')
                      setPage(1)
                    }}
                    className="w-20 px-2 py-1.5 rounded bg-[#061014] border border-[var(--border)] text-[var(--foreground)]"
                  >
                    <option value="desc">DESC</option>
                    <option value="asc">ASC</option>
                  </select>
                </div>
              </label>
            </>
          )}

          {category === 'actuators' && (
            <>
              <label className="space-y-1">
                <span className="text-[10px] text-[var(--muted-foreground)]">ORIGEN DE ORDEN</span>
                <select
                  value={sourceFilter}
                  onChange={(e) => {
                    setSourceFilter(e.target.value)
                    setPage(1)
                  }}
                  className="w-full px-2.5 py-1.5 rounded bg-[#061014] border border-[var(--border)] text-[var(--foreground)]"
                >
                  <option value="">Todos</option>
                  <option value="LIVE_MANUAL">LIVE_MANUAL</option>
                  <option value="RULE_ENGINE">RULE_ENGINE</option>
                  <option value="SCHEDULER">SCHEDULER</option>
                  <option value="OVERRIDE_REGISTRY">OVERRIDE_REGISTRY</option>
                  <option value="SYSTEM">SYSTEM</option>
                </select>
              </label>

              <label className="space-y-1 lg:col-span-3">
                <span className="text-[10px] text-[var(--muted-foreground)]">BÚSQUEDA LIBRE (ESTADO / OPERADOR / REGLA)</span>
                <div className="relative">
                  <Search size={13} className="absolute left-2.5 top-1/2 -translate-y-1/2 text-[var(--muted-foreground)]" />
                  <input
                    type="text"
                    placeholder="ej. turn_on, OVERRIDE, operador..."
                    value={textQuery}
                    onChange={(e) => {
                      setTextQuery(e.target.value)
                      setPage(1)
                    }}
                    className="w-full pl-8 pr-3 py-1.5 rounded bg-[#061014] border border-[var(--border)] text-[var(--foreground)]"
                  />
                </div>
              </label>

              <label className="space-y-1">
                <span className="text-[10px] text-[var(--muted-foreground)]">ORDEN FECHA</span>
                <select
                  value={order}
                  onChange={(e) => setOrder(e.target.value as 'asc' | 'desc')}
                  className="w-full px-2.5 py-1.5 rounded bg-[#061014] border border-[var(--border)] text-[var(--foreground)]"
                >
                  <option value="desc">Más recientes</option>
                  <option value="asc">Más antiguos</option>
                </select>
              </label>
            </>
          )}

          {category === 'schedules' && (
            <>
              <label className="space-y-1 lg:col-span-2">
                <span className="text-[10px] text-[var(--muted-foreground)]">ID DE PROGRAMACIÓN (SCHEDULE_ID)</span>
                <input
                  type="text"
                  placeholder="ej. riego_matutino"
                  value={scheduleIdFilter}
                  onChange={(e) => {
                    setScheduleIdFilter(e.target.value)
                    setPage(1)
                  }}
                  className="w-full px-2.5 py-1.5 rounded bg-[#061014] border border-[var(--border)] text-[var(--foreground)]"
                />
              </label>

              <label className="space-y-1 lg:col-span-2">
                <span className="text-[10px] text-[var(--muted-foreground)]">RESULTADO</span>
                <select
                  value={statusFilter}
                  onChange={(e) => {
                    setStatusFilter(e.target.value)
                    setPage(1)
                  }}
                  className="w-full px-2.5 py-1.5 rounded bg-[#061014] border border-[var(--border)] text-[var(--foreground)]"
                >
                  <option value="">Todos</option>
                  <option value="SUCCESS">SUCCESS</option>
                  <option value="BLOCKED">BLOCKED (Override activo)</option>
                  <option value="FAILED">FAILED</option>
                </select>
              </label>

              <label className="space-y-1">
                <span className="text-[10px] text-[var(--muted-foreground)]">ORDEN FECHA</span>
                <select
                  value={order}
                  onChange={(e) => setOrder(e.target.value as 'asc' | 'desc')}
                  className="w-full px-2.5 py-1.5 rounded bg-[#061014] border border-[var(--border)] text-[var(--foreground)]"
                >
                  <option value="desc">Más recientes</option>
                  <option value="asc">Más antiguos</option>
                </select>
              </label>
            </>
          )}

          {category === 'nodes' && (
            <>
              <label className="space-y-1 lg:col-span-2">
                <span className="text-[10px] text-[var(--muted-foreground)]">EVENTO DE CONEXIÓN</span>
                <select
                  value={statusFilter}
                  onChange={(e) => {
                    setStatusFilter(e.target.value)
                    setPage(1)
                  }}
                  className="w-full px-2.5 py-1.5 rounded bg-[#061014] border border-[var(--border)] text-[var(--foreground)]"
                >
                  <option value="">Todos los eventos</option>
                  <option value="CONNECTED">CONNECTED</option>
                  <option value="DISCONNECTED">DISCONNECTED</option>
                  <option value="RECONNECTING">RECONNECTING</option>
                  <option value="ERROR">ERROR</option>
                </select>
              </label>

              <label className="space-y-1">
                <span className="text-[10px] text-[var(--muted-foreground)]">ORDEN FECHA</span>
                <select
                  value={order}
                  onChange={(e) => setOrder(e.target.value as 'asc' | 'desc')}
                  className="w-full px-2.5 py-1.5 rounded bg-[#061014] border border-[var(--border)] text-[var(--foreground)]"
                >
                  <option value="desc">Más recientes</option>
                  <option value="asc">Más antiguos</option>
                </select>
              </label>
            </>
          )}

          {category === 'events' && (
            <>
              <label className="space-y-1">
                <span className="text-[10px] text-[var(--muted-foreground)]">TÓPICO EXACTO</span>
                <input
                  type="text"
                  placeholder="ej. storage.data_modified"
                  value={topicFilter}
                  onChange={(e) => {
                    setTopicFilter(e.target.value)
                    setPage(1)
                  }}
                  className="w-full px-2.5 py-1.5 rounded bg-[#061014] border border-[var(--border)] text-[var(--foreground)]"
                />
              </label>

              <label className="space-y-1">
                <span className="text-[10px] text-[var(--muted-foreground)]">EMISOR (SENDER)</span>
                <input
                  type="text"
                  placeholder="ej. RuleEngine, HistoryRepository"
                  value={senderFilter}
                  onChange={(e) => {
                    setSenderFilter(e.target.value)
                    setPage(1)
                  }}
                  className="w-full px-2.5 py-1.5 rounded bg-[#061014] border border-[var(--border)] text-[var(--foreground)]"
                />
              </label>

              <label className="space-y-1 lg:col-span-2">
                <span className="text-[10px] text-[var(--muted-foreground)]">BUSCAR EN PAYLOAD JSON / TEXTO</span>
                <div className="relative">
                  <Search size={13} className="absolute left-2.5 top-1/2 -translate-y-1/2 text-[var(--muted-foreground)]" />
                  <input
                    type="text"
                    placeholder="Buscar texto dentro del JSON..."
                    value={textQuery}
                    onChange={(e) => {
                      setTextQuery(e.target.value)
                      setPage(1)
                    }}
                    className="w-full pl-8 pr-3 py-1.5 rounded bg-[#061014] border border-[var(--border)] text-[var(--foreground)]"
                  />
                </div>
              </label>

              <label className="space-y-1">
                <span className="text-[10px] text-[var(--muted-foreground)]">ORDEN FECHA</span>
                <select
                  value={order}
                  onChange={(e) => setOrder(e.target.value as 'asc' | 'desc')}
                  className="w-full px-2.5 py-1.5 rounded bg-[#061014] border border-[var(--border)] text-[var(--foreground)]"
                >
                  <option value="desc">Más recientes</option>
                  <option value="asc">Más antiguos</option>
                </select>
              </label>
            </>
          )}
        </div>

        {/* Anomaly Hunter Toggles for numeric categories */}
        {(category === 'measurements' || category === 'batteries') && (
          <div className="flex flex-wrap items-center justify-between gap-3 pt-2 border-t border-[var(--border)]/60">
            <div className="flex flex-wrap items-center gap-2 text-xs font-mono">
              <button
                type="button"
                onClick={() => {
                  setOnlyErrors((v) => !v)
                  setPage(1)
                }}
                className={`flex items-center gap-1.5 px-3 py-1.5 rounded-md border transition-colors ${
                  onlyErrors
                    ? 'bg-rose-500/15 border-rose-500/50 text-rose-300 font-bold'
                    : 'bg-[#061014] border-[var(--border)] text-[var(--muted-foreground)] hover:text-[var(--foreground)]'
                }`}
              >
                <AlertTriangle size={13} />
                {category === 'batteries' ? 'Solo alarmas BMS' : 'Solo errores o nulos'}
              </button>

              <button
                type="button"
                onClick={() => {
                  setOutsideRange((v) => !v)
                  setPage(1)
                }}
                className={`flex items-center gap-1.5 px-3 py-1.5 rounded-md border transition-colors ${
                  outsideRange
                    ? 'bg-amber-500/15 border-amber-500/50 text-amber-300 font-bold'
                    : 'bg-[#061014] border-[var(--border)] text-[var(--muted-foreground)] hover:text-[var(--foreground)]'
                }`}
                title="Invierte el filtro Mín/Máx para cazar lecturas menores al mínimo o mayores al máximo"
              >
                <Filter size={13} />
                Fuera de rango [Mín, Máx] (Cazar picos)
              </button>
            </div>

            {category === 'measurements' && (
              <button
                type="button"
                onClick={() =>
                  onInspectInChart(
                    selectedEntities,
                    resolvedTimeWindow.fromTs ??
                      (resolvedTimeWindow.hours
                        ? Date.now() / 1000 - resolvedTimeWindow.hours * 3600
                        : undefined),
                    resolvedTimeWindow.toTs
                  )
                }
                className="quiet-button px-3 py-1.5 text-xs text-[var(--primary)] border-[var(--primary)]/35"
              >
                <LineChart size={13} />
                Visualizar en Gráfica Multi-Sensor
              </button>
            )}
          </div>
        )}
      </div>

      {/* SQL Aggregate Stats Strip + Bulk Operations Bar */}
      <div className="flex flex-wrap items-center justify-between gap-3 p-3.5 rounded-xl border border-[var(--border)] bg-[#071318] font-mono text-xs">
        <div className="flex flex-wrap items-center gap-4">
          <div>
            <span className="text-[10px] text-[var(--muted-foreground)] block">COINCIDENCIAS</span>
            <strong className="text-sm text-[var(--foreground)]">{total.toLocaleString()}</strong>
          </div>

          {stats?.min_value != null && (
            <div className="border-l border-[var(--border)] pl-4">
              <span className="text-[10px] text-[var(--muted-foreground)] block">MÍN / PROM / MÁX</span>
              <strong className="text-sm text-[var(--accent)]">
                {fmtFixed(stats.min_value, 2)} · {fmtFixed(stats.avg_value, 2)} · {fmtFixed(stats.max_value, 2)}
                {category === 'batteries' ? '%' : ''}
              </strong>
            </div>
          )}

          {stats?.error_count != null && stats.error_count > 0 && (
            <div className="border-l border-[var(--border)] pl-4">
              <span className="text-[10px] text-rose-300/80 block">ANOMALÍAS EN FILTRO</span>
              <strong className="text-sm text-rose-400">{stats.error_count.toLocaleString()}</strong>
            </div>
          )}

          {stats?.first_timestamp != null && stats?.last_timestamp != null && (
            <div className="border-l border-[var(--border)] pl-4 hidden xl:block">
              <span className="text-[10px] text-[var(--muted-foreground)] block">RANGO DETECTADO</span>
              <span className="text-[11px] text-[var(--foreground)]">
                {new Date(stats.first_timestamp * 1000).toLocaleString()} →{' '}
                {new Date(stats.last_timestamp * 1000).toLocaleString()}
              </span>
            </div>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            disabled={total === 0 || busyAction}
            onClick={() => handleExport('csv')}
            className="quiet-button px-3 py-1.5 text-[11px] text-[var(--primary)] border-[var(--primary)]/35"
          >
            <Download size={13} />
            Exportar CSV ({total.toLocaleString()})
          </button>

          <button
            type="button"
            disabled={total === 0 || busyAction}
            onClick={() => handleExport('json')}
            className="quiet-button px-3 py-1.5 text-[11px]"
          >
            <FileJson size={13} />
            JSON
          </button>

          <button
            type="button"
            disabled={total === 0 || busyAction}
            onClick={handleRequestDeleteCurrentFilter}
            className="danger-button px-3 py-1.5 text-[11px]"
            title="Previsualizar y borrar todos los registros que coinciden con los filtros actuales"
          >
            <Trash2 size={13} />
            Borrar Filtro…
          </button>

          <button
            type="button"
            onClick={loadRecords}
            disabled={loading}
            className="quiet-button px-2.5 py-1.5 text-[11px]"
            title="Actualizar resultados"
          >
            <RefreshCw size={13} className={loading ? 'animate-spin' : ''} />
          </button>
        </div>
      </div>

      {/* Contextual Selection Banner */}
      {selectedRowIds.size > 0 && (
        <div className="flex flex-wrap items-center justify-between gap-3 px-4 py-2.5 rounded-xl border border-[var(--accent)]/50 bg-[#0b232a] font-mono text-xs">
          <span className="text-[var(--foreground)]">
            <strong className="text-[var(--accent)]">{selectedRowIds.size}</strong> fila(s) seleccionada(s) en esta página
          </span>
          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={() => handleExport('csv', Array.from(selectedRowIds))}
              disabled={busyAction}
              className="quiet-button px-2.5 py-1 text-[11px] text-[var(--foreground)] border-[var(--accent)]/40"
            >
              <Download size={12} />
              Exportar Selección
            </button>
            <button
              type="button"
              onClick={handleRequestDeleteSelected}
              disabled={busyAction}
              className="flex items-center gap-1.5 px-3 py-1 rounded bg-rose-600 text-white hover:bg-rose-500 font-bold text-[11px]"
            >
              <Trash2 size={12} />
              Borrar Selección ({selectedRowIds.size})
            </button>
            <button
              type="button"
              onClick={() => setSelectedRowIds(new Set())}
              className="text-[11px] text-[var(--muted-foreground)] hover:text-[var(--foreground)] ml-1"
            >
              Cancelar
            </button>
          </div>
        </div>
      )}

      {error && (
        <div className="p-3.5 rounded-xl border border-rose-500/40 bg-rose-500/10 text-rose-300 text-xs font-mono">
          ⚠️ {error}
        </div>
      )}

      {/* Results Table */}
      <div className="rounded-xl border border-[var(--border)] bg-[var(--card)] overflow-hidden">
        <div className="history-table-wrapper">
          <table className="history-table">
            <thead>
              <tr>
                <th className="w-10">
                  <button
                    type="button"
                    onClick={toggleSelectPage}
                    className="text-[var(--muted-foreground)] hover:text-[var(--accent)] flex items-center"
                    title="Seleccionar o deseleccionar página visible"
                  >
                    {allPageSelected ? <CheckSquare size={15} className="text-[var(--accent)]" /> : <Square size={15} />}
                  </button>
                </th>
                <th>ID</th>
                <th>FECHA Y HORA</th>
                {category === 'measurements' && (
                  <>
                    <th>SENSOR</th>
                    <th>VALOR</th>
                    <th>UNIDAD</th>
                    <th>ESTADO</th>
                  </>
                )}
                {category === 'batteries' && (
                  <>
                    <th>BATERÍA</th>
                    <th>SOC %</th>
                    <th>VOLTAJE</th>
                    <th>CORRIENTE / POT.</th>
                    <th>TEMP / Δ CELDAS</th>
                    <th>ESTADO</th>
                  </>
                )}
                {category === 'actuators' && (
                  <>
                    <th>ACTUADOR</th>
                    <th>ACCIÓN / ESTADO</th>
                    <th>ORIGEN</th>
                    <th>OPERADOR / REGLA</th>
                  </>
                )}
                {category === 'schedules' && (
                  <>
                    <th>PROGRAMACIÓN</th>
                    <th>ACTUADOR</th>
                    <th>COMANDO</th>
                    <th>FASE</th>
                    <th>DURACIÓN</th>
                    <th>RESULTADO</th>
                  </>
                )}
                {category === 'nodes' && (
                  <>
                    <th>NODO</th>
                    <th>IP / PUERTO</th>
                    <th>DRIVER</th>
                    <th>EVENTO</th>
                  </>
                )}
                {category === 'events' && (
                  <>
                    <th>TÓPICO</th>
                    <th>EMISOR</th>
                    <th>PAYLOAD JSON</th>
                  </>
                )}
                <th className="text-right">ACCIÓN</th>
              </tr>
            </thead>

            <tbody>
              {loading && records.length === 0 ? (
                <tr>
                  <td colSpan={10} className="text-center py-10 text-[var(--muted-foreground)] font-mono">
                    Consultando registros históricos…
                  </td>
                </tr>
              ) : records.length === 0 ? (
                <tr>
                  <td colSpan={10} className="text-center py-10 text-[var(--muted-foreground)] font-mono">
                    No se encontraron registros para los criterios seleccionados.
                  </td>
                </tr>
              ) : (
                records.map((raw) => {
                  const isChecked = selectedRowIds.has(raw.id)

                  if (category === 'events') {
                    const r = raw as EventRecord
                    const isExpanded = expandedEventId === r.id
                    let pretty = r.payload
                    try {
                      pretty = JSON.stringify(JSON.parse(r.payload), null, 2)
                    } catch {
                      // leave raw string
                    }

                    return (
                      <Fragment key={r.id}>
                        <tr className={isChecked ? 'bg-[var(--accent)]/[0.06]' : ''}>
                          <td>
                            <button
                              type="button"
                              onClick={() => toggleRowSelection(r.id)}
                              className="text-[var(--muted-foreground)] hover:text-[var(--accent)] flex items-center"
                            >
                              {isChecked ? (
                                <CheckSquare size={15} className="text-[var(--accent)]" />
                              ) : (
                                <Square size={15} />
                              )}
                            </button>
                          </td>
                          <td className="font-mono text-[var(--muted-foreground)]">#{r.id}</td>
                          <td className="font-mono text-[var(--accent)]">
                            {new Date(r.timestamp * 1000).toLocaleString()}
                          </td>
                          <td className="font-mono font-bold text-[var(--primary)]">{r.topic}</td>
                          <td className="font-mono text-[var(--muted-foreground)]">{r.sender}</td>
                          <td>
                            <button
                              type="button"
                              onClick={() => setExpandedEventId(isExpanded ? null : r.id)}
                              className="flex items-center gap-1.5 font-mono text-[11px] text-[var(--muted-foreground)] hover:text-[var(--foreground)] max-w-xs truncate"
                            >
                              {isExpanded ? <ChevronDown size={13} /> : <ChevronRight size={13} />}
                              <span className="truncate">{r.payload}</span>
                            </button>
                          </td>
                          <td className="text-right">
                            <button
                              type="button"
                              onClick={() => handleDeleteSingle(r.id)}
                              disabled={busyAction}
                              className="p-1.5 rounded text-[var(--muted-foreground)] hover:text-rose-400 hover:bg-rose-500/10"
                              title={`Eliminar registro #${r.id}`}
                            >
                              <Trash2 size={14} />
                            </button>
                          </td>
                        </tr>
                        {isExpanded && (
                          <tr>
                            <td colSpan={7} className="bg-[#050e12] p-4">
                              <div className="flex items-center gap-2 text-[10px] font-mono text-[var(--accent)] mb-2">
                                <Code size={13} />
                                <span>PAYLOAD COMPLETO DEL EVENTO #{r.id}</span>
                              </div>
                              <pre className="p-3 rounded bg-[#081318] border border-[var(--border)] text-[11px] font-mono text-[var(--primary)] overflow-x-auto max-h-56 whitespace-pre-wrap">
                                {pretty}
                              </pre>
                            </td>
                          </tr>
                        )}
                      </Fragment>
                    )
                  }

                  return (
                    <tr key={raw.id} className={isChecked ? 'bg-[var(--accent)]/[0.06]' : ''}>
                      <td>
                        <button
                          type="button"
                          onClick={() => toggleRowSelection(raw.id)}
                          className="text-[var(--muted-foreground)] hover:text-[var(--accent)] flex items-center"
                        >
                          {isChecked ? (
                            <CheckSquare size={15} className="text-[var(--accent)]" />
                          ) : (
                            <Square size={15} />
                          )}
                        </button>
                      </td>
                      <td className="font-mono text-[var(--muted-foreground)]">#{raw.id}</td>
                      <td className="font-mono text-[var(--accent)]">
                        {new Date(raw.timestamp * 1000).toLocaleString()}
                      </td>

                      {category === 'measurements' && (() => {
                        const r = raw as MeasurementRecord
                        return (
                          <>
                            <td className="font-bold font-mono text-[var(--foreground)]">{r.device_id}</td>
                            <td className="font-mono font-bold text-[var(--primary)]">
                              {r.value != null ? r.value : 'NULL'}
                            </td>
                            <td className="font-mono text-[var(--muted-foreground)]">{r.unit || 'raw'}</td>
                            <td>
                              <span className={`status-pill ${r.status === 'OK' ? '' : 'text-destructive'}`}>
                                <i className={r.status !== 'OK' ? 'bg-destructive shadow-none' : ''} />
                                {r.status}
                              </span>
                            </td>
                          </>
                        )
                      })()}

                      {category === 'batteries' && (() => {
                        const r = raw as BatteryHistoryRecord
                        const currentVal = typeof r.current_a === 'number' ? r.current_a : Number(r.current_a ?? 0)
                        return (
                          <>
                            <td className="font-mono font-bold text-[var(--foreground)]">
                              {r.battery_id || '—'}{' '}
                              <span className="text-[10px] font-normal text-[var(--muted-foreground)]">
                                ({r.provider || 'unknown'})
                              </span>
                            </td>
                            <td className="font-mono font-bold text-emerald-400">
                              {fmtFixed(r.soc_percent, 1)}%
                            </td>
                            <td className="font-mono">{fmtFixed(r.voltage_v, 2)} V</td>
                            <td className="font-mono">
                              {Number.isFinite(currentVal) && currentVal >= 0 ? '+' : ''}
                              {fmtFixed(r.current_a, 2)} A · {fmtFixed(r.power_w, 1)} W
                            </td>
                            <td className="font-mono text-[var(--muted-foreground)]">
                              {r.temperature_c != null ? `${fmtFixed(r.temperature_c, 1)}°C` : '—'} ·{' '}
                              {r.cell_delta_mv != null ? `${r.cell_delta_mv} mV` : '—'}
                            </td>
                            <td>
                              {r.has_fault ? (
                                <span className="px-1.5 py-0.5 rounded bg-rose-500/15 text-rose-400 border border-rose-500/30 text-[10px] font-mono">
                                  ALARMA BMS
                                </span>
                              ) : (
                                <span className="uppercase text-[10px] font-mono text-[var(--muted-foreground)]">
                                  {r.charge_state || 'idle'}
                                </span>
                              )}
                            </td>
                          </>
                        )
                      })()}

                      {category === 'actuators' && (() => {
                        const r = raw as ActuatorHistoryRecord
                        return (
                          <>
                            <td className="font-mono font-bold text-[var(--foreground)]">{r.device_id}</td>
                            <td className="font-mono font-bold text-[var(--primary)]">{r.state}</td>
                            <td>
                              <span className={`mode ${r.source === 'LIVE_MANUAL' ? 'manual' : 'auto'}`}>
                                {r.source || 'SYSTEM'}
                              </span>
                            </td>
                            <td className="font-mono text-[11px] text-[var(--muted-foreground)]">
                              {r.user_id || '—'}
                            </td>
                          </>
                        )
                      })()}

                      {category === 'schedules' && (() => {
                        const r = raw as ScheduleHistoryRecord
                        return (
                          <>
                            <td className="font-mono font-bold text-[var(--foreground)]">{r.schedule_id}</td>
                            <td className="font-mono text-[var(--muted-foreground)]">{r.device_id}</td>
                            <td className="font-mono font-bold text-[var(--primary)]">{r.action}</td>
                            <td className="font-mono text-[11px]">{r.event_type}</td>
                            <td className="font-mono text-[var(--muted-foreground)]">
                              {r.duration != null ? `${r.duration}s` : '—'}
                            </td>
                            <td>
                              <span
                                className={`status-pill ${
                                  r.status === 'SUCCESS'
                                    ? ''
                                    : r.status === 'BLOCKED'
                                    ? 'text-amber-400'
                                    : 'text-destructive'
                                }`}
                              >
                                <i
                                  className={
                                    r.status === 'SUCCESS'
                                      ? ''
                                      : r.status === 'BLOCKED'
                                      ? 'bg-amber-400 shadow-none'
                                      : 'bg-destructive shadow-none'
                                  }
                                />
                                {r.status}
                              </span>
                            </td>
                          </>
                        )
                      })()}

                      {category === 'nodes' && (() => {
                        const r = raw as NodeHistoryRecord
                        return (
                          <>
                            <td className="font-mono font-bold text-[var(--foreground)]">{r.node_id}</td>
                            <td className="font-mono text-[var(--muted-foreground)]">
                              {r.host}:{r.port}
                            </td>
                            <td className="font-mono">{formatDriverName(r.driver)}</td>
                            <td>
                              <span
                                className={`status-pill ${
                                  r.event === 'CONNECTED'
                                    ? ''
                                    : r.event === 'RECONNECTING'
                                    ? 'text-amber-400'
                                    : 'text-destructive'
                                }`}
                              >
                                <i
                                  className={
                                    r.event === 'CONNECTED'
                                      ? ''
                                      : r.event === 'RECONNECTING'
                                      ? 'bg-amber-400 shadow-none'
                                      : 'bg-destructive shadow-none'
                                  }
                                />
                                {r.event}
                              </span>
                            </td>
                          </>
                        )
                      })()}

                      <td className="text-right">
                        <button
                          type="button"
                          onClick={() => handleDeleteSingle(raw.id)}
                          disabled={busyAction}
                          className="p-1.5 rounded text-[var(--muted-foreground)] hover:text-rose-400 hover:bg-rose-500/10"
                          title={`Eliminar registro #${raw.id}`}
                        >
                          <Trash2 size={14} />
                        </button>
                      </td>
                    </tr>
                  )
                })
              )}
            </tbody>
          </table>
        </div>

        {/* Footer Pagination */}
        <div className="flex flex-wrap items-center justify-between gap-4 p-3 bg-[#081318] border-t border-[var(--border)] text-[11px] font-mono">
          <div className="flex items-center gap-3">
            <span>FILAS POR PÁGINA:</span>
            <select
              value={limit}
              onChange={(e) => {
                setLimit(Number(e.target.value))
                setPage(1)
              }}
              className="bg-[#050e12] border border-[var(--border)] rounded px-2 py-1 text-[11px] text-[var(--foreground)]"
            >
              <option value={25}>25</option>
              <option value={50}>50</option>
              <option value={100}>100</option>
              <option value={250}>250</option>
            </select>
          </div>

          <div className="flex items-center gap-3">
            <span>
              PÁGINA <strong>{page}</strong> DE <strong>{totalPages}</strong> ({total.toLocaleString()} TOTALES)
            </span>
            <div className="flex gap-1">
              <button
                type="button"
                className="quiet-button px-2 py-1"
                disabled={page <= 1 || loading}
                onClick={() => setPage((p) => Math.max(1, p - 1))}
              >
                <ChevronLeft size={14} />
              </button>
              <button
                type="button"
                className="quiet-button px-2 py-1"
                disabled={page >= totalPages || loading}
                onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
              >
                <ChevronRight size={14} />
              </button>
            </div>
          </div>
        </div>
      </div>
    </div>
  )
}
