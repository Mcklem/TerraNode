'use client'

import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  Activity,
  AlertTriangle,
  Filter,
  Layers,
  LineChart,
  RefreshCw,
  Scissors,
  Search,
  Trash2,
} from 'lucide-react'
import {
  deleteHistoryRecords,
  fetchMeasurementsSeries,
  isSensor,
  type DeleteHistoryPayload,
  type DeleteHistoryResponse,
  type Device,
  type DeviceSeriesItem,
  type ExportHistoryParams,
  type StorageStats,
} from '@/lib/terranode-api'

const SERIES_COLORS = ['#9eff62', '#54d5ed', '#f9bb57', '#c084fc']

interface ReadingsAnalyticsTabProps {
  storageStats: StorageStats | null
  devices: Device[]
  initialSensors?: string[]
  initialFromTs?: number
  initialToTs?: number
  onNotify: (msg: string) => void
  onJumpToExplorer: (sensors: string[], fromTs?: number, toTs?: number) => void
  onOpenPreviewDelete: (
    preview: DeleteHistoryResponse,
    payload: DeleteHistoryPayload,
    exportHelperParams?: ExportHistoryParams,
    title?: string
  ) => void
}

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

function formatBucketLabel(sec: number): string {
  if (sec <= 1) return 'Crudo (sin agrupar)'
  if (sec < 60) return `${sec}s`
  if (sec < 3600) return `${Math.round(sec / 60)} min`
  if (sec < 86400) return `${(sec / 3600).toFixed(sec % 3600 === 0 ? 0 : 1)} h`
  return `${Math.round(sec / 86400)} d`
}

export function ReadingsAnalyticsTab({
  storageStats,
  devices,
  initialSensors,
  initialFromTs,
  initialToTs,
  onNotify,
  onJumpToExplorer,
  onOpenPreviewDelete,
}: ReadingsAnalyticsTabProps) {
  const sensorCatalog = useMemo(() => {
    const map = new Map<string, { id: string; unit: string; count: number; isOrphan: boolean }>()
    ;(storageStats?.sensors || []).forEach((s) => {
      map.set(s.id, {
        id: s.id,
        unit: s.unit || '',
        count: s.count,
        isOrphan: Boolean(s.is_orphan),
      })
    })
    devices.filter(isSensor).forEach((d) => {
      if (!map.has(d.id)) {
        map.set(d.id, { id: d.id, unit: '', count: 0, isOrphan: false })
      }
    })
    return Array.from(map.values())
  }, [storageStats, devices])

  const [selectedSensors, setSelectedSensors] = useState<string[]>([])
  const [rangeMode, setRangeMode] = useState<'1h' | '6h' | '24h' | '7d' | '30d' | 'custom'>(
    initialFromTs || initialToTs ? 'custom' : '24h'
  )
  const [fromInput, setFromInput] = useState(toLocalDatetimeInputValue(initialFromTs))
  const [toInput, setToInput] = useState(toLocalDatetimeInputValue(initialToTs))
  const [bucketSeconds, setBucketSeconds] = useState<number>(0) // 0 = auto
  const [normalizeScale, setNormalizeScale] = useState<boolean>(false)

  const [seriesList, setSeriesList] = useState<DeviceSeriesItem[]>([])
  const [appliedBucket, setAppliedBucket] = useState<number>(0)
  const [totalRawPoints, setTotalRawPoints] = useState<number>(0)
  const [loading, setLoading] = useState<boolean>(false)
  const [error, setError] = useState<string>('')

  // Interactive hover & period brush selection on chart
  const [hoverTs, setHoverTs] = useState<number | null>(null)
  const [brushStartAnchor, setBrushStartAnchor] = useState<number | null>(null)
  const [brushWindow, setBrushWindow] = useState<{ fromTs: number; toTs: number } | null>(null)
  const [busyDeletePreview, setBusyDeletePreview] = useState<boolean>(false)

  const svgRef = useRef<SVGSVGElement | null>(null)
  const abortRef = useRef<AbortController | null>(null)

  // Auto-select first sensor or external initialSensors
  useEffect(() => {
    if (initialSensors && initialSensors.length > 0) {
      setSelectedSensors(initialSensors.slice(0, 4))
    } else if (selectedSensors.length === 0 && sensorCatalog.length > 0) {
      setSelectedSensors([sensorCatalog[0].id])
    }
  }, [initialSensors, sensorCatalog])

  useEffect(() => {
    if (initialFromTs || initialToTs) {
      setRangeMode('custom')
      setFromInput(toLocalDatetimeInputValue(initialFromTs))
      setToInput(toLocalDatetimeInputValue(initialToTs))
    }
  }, [initialFromTs, initialToTs])

  const resolvedWindow = useMemo(() => {
    const hoursMap: Record<string, number> = {
      '1h': 1,
      '6h': 6,
      '24h': 24,
      '7d': 168,
      '30d': 720,
    }
    if (rangeMode === 'custom') {
      return {
        hours: undefined,
        fromTs: parseLocalDatetimeInput(fromInput),
        toTs: parseLocalDatetimeInput(toInput),
      }
    }
    return {
      hours: hoursMap[rangeMode] || 24,
      fromTs: undefined,
      toTs: undefined,
    }
  }, [rangeMode, fromInput, toInput])

  const loadSeries = useCallback(async () => {
    if (selectedSensors.length === 0) {
      setSeriesList([])
      setTotalRawPoints(0)
      return
    }
    if (abortRef.current) {
      abortRef.current.abort()
    }
    const controller = new AbortController()
    abortRef.current = controller

    setLoading(true)
    setError('')

    try {
      const res = await fetchMeasurementsSeries(
        {
          deviceIds: selectedSensors,
          hours: resolvedWindow.hours,
          fromTs: resolvedWindow.fromTs,
          toTs: resolvedWindow.toTs,
          bucketSeconds: bucketSeconds === 0 ? undefined : bucketSeconds,
          maxPoints: 320,
        },
        controller.signal
      )
      if (controller.signal.aborted) return
      setSeriesList(res.series || [])
      setAppliedBucket(res.bucket_seconds || 0)
      setTotalRawPoints(res.total_raw_points || 0)
    } catch (e: any) {
      if (controller.signal.aborted || e?.name === 'AbortError') return
      setError(e?.message || 'No se pudo cargar la serie agregada.')
    } finally {
      if (abortRef.current === controller) {
        setLoading(false)
      }
    }
  }, [selectedSensors, resolvedWindow, bucketSeconds])

  useEffect(() => {
    loadSeries()
  }, [loadSeries])

  // Auto-enable normalized scale if comparing multiple sensors with different units
  useEffect(() => {
    const distinctUnits = new Set(seriesList.map((s) => s.unit).filter(Boolean))
    if (seriesList.length > 1 && distinctUnits.size > 1) {
      setNormalizeScale(true)
    }
  }, [seriesList])

  const toggleSensor = (id: string) => {
    setSelectedSensors((prev) => {
      if (prev.includes(id)) {
        return prev.filter((s) => s !== id)
      }
      if (prev.length >= 4) {
        onNotify('Puedes superponer hasta 4 sensores simultáneamente.')
        return prev
      }
      return [...prev, id]
    })
  }

  // Geometry computation for multi-series SVG
  const chartGeometry = useMemo(() => {
    const activeSeries = seriesList.filter((s) => s.points.length > 0)
    if (activeSeries.length === 0) return null

    const width = 900
    const height = 260
    const padL = 44
    const padR = 24
    const padT = 24
    const padB = 34
    const plotW = width - padL - padR
    const plotH = height - padT - padB

    let minTs = Infinity
    let maxTs = -Infinity
    let globalMinVal = Infinity
    let globalMaxVal = -Infinity

    activeSeries.forEach((s) => {
      s.points.forEach((p) => {
        if (p.timestamp < minTs) minTs = p.timestamp
        if (p.timestamp > maxTs) maxTs = p.timestamp
        if (p.min < globalMinVal) globalMinVal = p.min
        if (p.max > globalMaxVal) globalMaxVal = p.max
      })
    })

    if (!Number.isFinite(minTs) || !Number.isFinite(maxTs)) return null
    const timeSpan = Math.max(1, maxTs - minTs)
    const globalValSpan = globalMaxVal - globalMinVal || 1

    const tsToX = (ts: number) => padL + ((ts - minTs) / timeSpan) * plotW
    const xToTs = (x: number) => {
      const ratio = Math.max(0, Math.min(1, (x - padL) / plotW))
      return minTs + ratio * timeSpan
    }

    const rendered = activeSeries.map((s, idx) => {
      const color = SERIES_COLORS[idx % SERIES_COLORS.length]
      const sMin = Math.min(...s.points.map((p) => p.min))
      const sMax = Math.max(...s.points.map((p) => p.max))
      const sAvg =
        s.points.reduce((acc, p) => acc + p.avg * p.count, 0) /
        Math.max(1, s.points.reduce((acc, p) => acc + p.count, 0))
      const sSpan = sMax - sMin || 1

      const valToY = (v: number) => {
        const norm = normalizeScale
          ? (v - sMin) / sSpan
          : (v - globalMinVal) / globalValSpan
        return height - padB - norm * plotH
      }

      const coords = s.points.map((p) => ({
        ...p,
        x: tsToX(p.timestamp),
        yAvg: valToY(p.avg),
        yMin: valToY(p.min),
        yMax: valToY(p.max),
      }))

      const linePath = coords
        .map((c, i) => `${i === 0 ? 'M' : 'L'} ${c.x.toFixed(1)},${c.yAvg.toFixed(1)}`)
        .join(' ')

      let envelopePath = ''
      if (coords.length >= 2 && appliedBucket > 1) {
        const upper = coords.map((c, i) => `${i === 0 ? 'M' : 'L'} ${c.x.toFixed(1)},${c.yMax.toFixed(1)}`).join(' ')
        const lower = [...coords]
          .reverse()
          .map((c) => `L ${c.x.toFixed(1)},${c.yMin.toFixed(1)}`)
          .join(' ')
        envelopePath = `${upper} ${lower} Z`
      }

      return {
        device_id: s.device_id,
        unit: s.unit,
        color,
        min: sMin,
        max: sMax,
        avg: sAvg,
        samples: s.points.reduce((acc, p) => acc + p.count, 0),
        coords,
        linePath,
        envelopePath,
      }
    })

    return {
      width,
      height,
      padL,
      padR,
      padT,
      padB,
      plotW,
      plotH,
      minTs,
      maxTs,
      globalMinVal,
      globalMaxVal,
      tsToX,
      xToTs,
      rendered,
    }
  }, [seriesList, normalizeScale, appliedBucket])

  const getSvgTimestampFromMouse = (e: React.MouseEvent<SVGSVGElement>): number | null => {
    if (!svgRef.current || !chartGeometry) return null
    const rect = svgRef.current.getBoundingClientRect()
    if (rect.width <= 0) return null
    const svgX = ((e.clientX - rect.left) / rect.width) * chartGeometry.width
    return chartGeometry.xToTs(svgX)
  }

  const handleSvgClick = (e: React.MouseEvent<SVGSVGElement>) => {
    const ts = getSvgTimestampFromMouse(e)
    if (ts == null) return
    if (brushStartAnchor == null) {
      setBrushStartAnchor(ts)
      setBrushWindow(null)
    } else {
      const a = Math.min(brushStartAnchor, ts)
      const b = Math.max(brushStartAnchor, ts)
      setBrushStartAnchor(null)
      if (b - a >= 1) {
        setBrushWindow({ fromTs: Math.floor(a), toTs: Math.ceil(b) })
      }
    }
  }

  const hoverSnapshot = useMemo(() => {
    if (hoverTs == null || !chartGeometry) return null
    const items = chartGeometry.rendered.map((s) => {
      let nearest = s.coords[0]
      let bestDist = Math.abs(nearest.timestamp - hoverTs)
      for (const pt of s.coords) {
        const d = Math.abs(pt.timestamp - hoverTs)
        if (d < bestDist) {
          bestDist = d
          nearest = pt
        }
      }
      return {
        device_id: s.device_id,
        unit: s.unit,
        color: s.color,
        point: nearest,
      }
    })
    return {
      x: chartGeometry.tsToX(hoverTs),
      ts: hoverTs,
      items,
    }
  }, [hoverTs, chartGeometry])

  const handleDeleteBrushedPeriod = async () => {
    if (!brushWindow || selectedSensors.length === 0) return
    setBusyDeletePreview(true)
    try {
      const payload: DeleteHistoryPayload = {
        table: 'measurements',
        device_ids: selectedSensors,
        from_ts: brushWindow.fromTs,
        to_ts: brushWindow.toTs,
        dry_run: true,
      }
      const preview = await deleteHistoryRecords(payload)
      onOpenPreviewDelete(
        preview,
        payload,
        {
          table: 'measurements',
          format: 'csv',
          deviceIds: selectedSensors,
          fromTs: brushWindow.fromTs,
          toTs: brushWindow.toTs,
        },
        'Borrar tramo seleccionado en la gráfica'
      )
    } catch (e: any) {
      onNotify(e?.message || 'Error calculando vista previa del tramo seleccionado.')
    } finally {
      setBusyDeletePreview(false)
    }
  }

  return (
    <div className="space-y-4">
      {/* Controls Panel */}
      <div className="rounded-xl border border-[var(--border)] bg-[var(--card)] p-4 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-[var(--border)] pb-3">
          <div className="flex items-center gap-2 text-xs font-mono text-[var(--primary)]">
            <LineChart size={15} />
            <span className="font-bold uppercase tracking-wider">
              Comparador Multi-Sensor con Agregación Temporal (Downsampling SQL)
            </span>
          </div>

          <div className="flex flex-wrap items-center gap-2 text-xs font-mono">
            {/* Time Presets */}
            <div className="flex items-center rounded-lg border border-[var(--border)] bg-[#061014] p-0.5 text-[11px]">
              {(['1h', '6h', '24h', '7d', '30d', 'custom'] as const).map((m) => (
                <button
                  key={m}
                  type="button"
                  onClick={() => setRangeMode(m)}
                  className={`px-2.5 py-1 rounded-md transition-colors ${
                    rangeMode === m
                      ? 'bg-[var(--primary)] text-[#071014] font-bold'
                      : 'text-[var(--muted-foreground)] hover:text-[var(--foreground)]'
                  }`}
                >
                  {m === 'custom' ? 'Personalizado' : m}
                </button>
              ))}
            </div>

            {/* Granularity Bucket Selector */}
            <select
              value={bucketSeconds}
              onChange={(e) => setBucketSeconds(Number(e.target.value))}
              className="px-2.5 py-1.5 rounded-lg bg-[#061014] border border-[var(--border)] text-[var(--foreground)] text-[11px]"
              title="Resolución temporal de agregación"
            >
              <option value={0}>Resolución: Automática</option>
              <option value={1}>Crudo (Sin agrupar)</option>
              <option value={60}>Buckets de 1 min</option>
              <option value={300}>Buckets de 5 min</option>
              <option value={900}>Buckets de 15 min</option>
              <option value={3600}>Buckets de 1 hora</option>
              <option value={21600}>Buckets de 6 horas</option>
              <option value={86400}>Buckets de 1 día</option>
            </select>

            <button
              type="button"
              onClick={() => setNormalizeScale((v) => !v)}
              className={`px-2.5 py-1.5 rounded-lg border text-[11px] flex items-center gap-1.5 ${
                normalizeScale
                  ? 'bg-[var(--accent)]/15 border-[var(--accent)] text-[var(--accent)] font-bold'
                  : 'bg-[#061014] border-[var(--border)] text-[var(--muted-foreground)]'
              }`}
              title="Normaliza cada serie entre 0% y 100% de su propio rango para comparar sensores con unidades distintas"
            >
              <Layers size={13} />
              {normalizeScale ? 'Escala Normalizada' : 'Escala Absoluta'}
            </button>

            <button
              type="button"
              onClick={loadSeries}
              disabled={loading}
              className="quiet-button px-2.5 py-1.5 text-[11px]"
            >
              <RefreshCw size={13} className={loading ? 'animate-spin' : ''} />
            </button>
          </div>
        </div>

        {rangeMode === 'custom' && (
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 p-3 rounded-lg bg-[#061014] border border-[var(--border)] font-mono text-xs">
            <label className="space-y-1">
              <span className="text-[10px] text-[var(--muted-foreground)]">DESDE</span>
              <input
                type="datetime-local"
                value={fromInput}
                onChange={(e) => setFromInput(e.target.value)}
                className="w-full px-3 py-1.5 rounded bg-[#08151b] border border-[var(--border)] text-[var(--foreground)]"
              />
            </label>
            <label className="space-y-1">
              <span className="text-[10px] text-[var(--muted-foreground)]">HASTA</span>
              <input
                type="datetime-local"
                value={toInput}
                onChange={(e) => setToInput(e.target.value)}
                className="w-full px-3 py-1.5 rounded bg-[#08151b] border border-[var(--border)] text-[var(--foreground)]"
              />
            </label>
          </div>
        )}

        {/* Sensor Multi-Select Chips */}
        <div className="space-y-1.5">
          <p className="text-[10px] font-mono text-[var(--muted-foreground)] uppercase">
            SELECCIONA HASTA 4 SENSORES A SUPERPONER:
          </p>
          <div className="flex flex-wrap gap-2">
            {sensorCatalog.map((s) => {
              const idx = selectedSensors.indexOf(s.id)
              const active = idx >= 0
              const color = active ? SERIES_COLORS[idx % SERIES_COLORS.length] : undefined
              return (
                <button
                  key={s.id}
                  type="button"
                  onClick={() => toggleSensor(s.id)}
                  style={active ? { borderColor: color, color } : undefined}
                  className={`flex items-center gap-2 px-3 py-1.5 rounded-lg text-xs font-mono border transition-colors ${
                    active
                      ? 'bg-[#08181e] font-bold'
                      : 'bg-[#061014] border-[var(--border)] text-[var(--muted-foreground)] hover:text-[var(--foreground)]'
                  }`}
                >
                  <span
                    className="w-2.5 h-2.5 rounded-full"
                    style={{ backgroundColor: active ? color : '#3b5258' }}
                  />
                  <span>{s.id}</span>
                  {s.unit && <span className="text-[10px] opacity-75">({s.unit})</span>}
                  {s.isOrphan && (
                    <span className="px-1 py-0.2 rounded text-[9px] bg-amber-500/20 text-amber-300 border border-amber-500/40">
                      HUÉRFANO
                    </span>
                  )}
                </button>
              )
            })}
          </div>
        </div>
      </div>

      {/* Series Summary Cards */}
      {chartGeometry && (
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3 font-mono text-xs">
          {chartGeometry.rendered.map((s) => (
            <div
              key={s.device_id}
              className="p-3.5 rounded-xl border border-[var(--border)] bg-[#071318] space-y-1"
              style={{ borderLeftWidth: '3px', borderLeftColor: s.color }}
            >
              <div className="flex items-center justify-between">
                <strong className="text-[var(--foreground)]">{s.device_id}</strong>
                <span className="text-[10px] text-[var(--muted-foreground)]">
                  {s.samples.toLocaleString()} muestras
                </span>
              </div>
              <p className="text-sm font-bold" style={{ color: s.color }}>
                Prom: {s.avg.toFixed(2)} {s.unit}
              </p>
              <p className="text-[11px] text-[var(--muted-foreground)]">
                Mín: {s.min.toFixed(2)} · Máx: {s.max.toFixed(2)} {s.unit}
              </p>
            </div>
          ))}
        </div>
      )}

      {/* Interactive Chart Canvas */}
      <div className="rounded-xl border border-[var(--border)] bg-[#050c0f] p-4 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] font-mono text-[var(--muted-foreground)]">
          <span>
            RESOLUCIÓN APLICADA:{' '}
            <strong className="text-[var(--accent)]">{formatBucketLabel(appliedBucket)}</strong> · MUESTRAS CRUDAS EN PERIODO:{' '}
            <strong className="text-[var(--foreground)]">{totalRawPoints.toLocaleString()}</strong>
          </span>

          <span className="text-[10px]">
            {brushStartAnchor != null ? (
              <strong className="text-amber-300 animate-pulse">
                Haz clic en un segundo punto de la gráfica para cerrar el tramo seleccionado…
              </strong>
            ) : (
              'Consejo: haz 2 clics sobre la gráfica para acotar un periodo anómalo e inspeccionarlo o borrarlo.'
            )}
          </span>
        </div>

        {/* Brushed Period Action Bar */}
        {brushWindow && (
          <div className="flex flex-wrap items-center justify-between gap-3 p-3 rounded-lg border border-amber-500/45 bg-amber-500/10 font-mono text-xs">
            <div className="flex items-center gap-2 text-amber-200">
              <Scissors size={14} className="text-amber-400" />
              <span>
                Tramo seleccionado:{' '}
                <strong>{new Date(brushWindow.fromTs * 1000).toLocaleString()}</strong> →{' '}
                <strong>{new Date(brushWindow.toTs * 1000).toLocaleString()}</strong>
              </span>
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <button
                type="button"
                onClick={() =>
                  onJumpToExplorer(selectedSensors, brushWindow.fromTs, brushWindow.toTs)
                }
                className="quiet-button px-2.5 py-1 text-[11px] text-[var(--foreground)] border-[var(--accent)]/50"
              >
                <Search size={12} />
                Ver filas en Explorador
              </button>

              <button
                type="button"
                disabled={busyDeletePreview}
                onClick={handleDeleteBrushedPeriod}
                className="flex items-center gap-1.5 px-3 py-1 rounded bg-rose-600 text-white hover:bg-rose-500 font-bold text-[11px]"
              >
                <Trash2 size={12} />
                Borrar este tramo…
              </button>

              <button
                type="button"
                onClick={() => setBrushWindow(null)}
                className="text-[11px] text-[var(--muted-foreground)] hover:text-[var(--foreground)]"
              >
                Limpiar tramo
              </button>
            </div>
          </div>
        )}

        {loading ? (
          <div className="py-20 text-center font-mono text-xs text-[var(--muted-foreground)]">
            <RefreshCw size={22} className="mx-auto mb-2 animate-spin text-[var(--primary)]" />
            Calculando series agregadas en SQLite…
          </div>
        ) : error ? (
          <div className="py-12 text-center font-mono text-xs text-rose-400 space-y-2">
            <AlertTriangle size={22} className="mx-auto" />
            <p>{error}</p>
          </div>
        ) : !chartGeometry ? (
          <div className="py-16 text-center font-mono text-xs text-[var(--muted-foreground)]">
            <Activity size={24} className="mx-auto mb-2 opacity-40 text-[var(--primary)]" />
            No hay lecturas disponibles para los sensores y ventana temporal seleccionados.
          </div>
        ) : (
          <div className="relative">
            <svg
              ref={svgRef}
              viewBox={`0 0 ${chartGeometry.width} ${chartGeometry.height}`}
              onMouseMove={(e) => setHoverTs(getSvgTimestampFromMouse(e))}
              onMouseLeave={() => setHoverTs(null)}
              onClick={handleSvgClick}
              className="w-full h-64 overflow-visible select-none cursor-crosshair"
            >
              {/* Horizontal Grid */}
              {[0, 0.5, 1].map((ratio) => {
                const y = chartGeometry.padT + ratio * chartGeometry.plotH
                const labelVal = normalizeScale
                  ? `${Math.round((1 - ratio) * 100)}%`
                  : (
                      chartGeometry.globalMaxVal -
                      ratio * (chartGeometry.globalMaxVal - chartGeometry.globalMinVal)
                    ).toFixed(1)
                return (
                  <g key={ratio}>
                    <line
                      x1={chartGeometry.padL}
                      y1={y}
                      x2={chartGeometry.width - chartGeometry.padR}
                      y2={y}
                      stroke="var(--border)"
                      strokeDasharray="3 3"
                      opacity="0.6"
                    />
                    <text
                      x={chartGeometry.padL - 6}
                      y={y + 3}
                      textAnchor="end"
                      fill="var(--muted-foreground)"
                      fontSize="9"
                      fontFamily="var(--font-mono)"
                    >
                      {labelVal}
                    </text>
                  </g>
                )
              })}

              {/* Brushed Selection Highlight */}
              {brushWindow && (
                <rect
                  x={Math.max(chartGeometry.padL, chartGeometry.tsToX(brushWindow.fromTs))}
                  y={chartGeometry.padT}
                  width={Math.max(
                    2,
                    Math.min(chartGeometry.width - chartGeometry.padR, chartGeometry.tsToX(brushWindow.toTs)) -
                      Math.max(chartGeometry.padL, chartGeometry.tsToX(brushWindow.fromTs))
                  )}
                  height={chartGeometry.plotH}
                  fill="rgba(249, 187, 87, 0.16)"
                  stroke="#f9bb57"
                  strokeDasharray="4 2"
                />
              )}

              {/* Pending first click anchor */}
              {brushStartAnchor != null && (
                <line
                  x1={chartGeometry.tsToX(brushStartAnchor)}
                  y1={chartGeometry.padT}
                  x2={chartGeometry.tsToX(brushStartAnchor)}
                  y2={chartGeometry.height - chartGeometry.padB}
                  stroke="#f9bb57"
                  strokeWidth="1.5"
                  strokeDasharray="3 2"
                />
              )}

              {/* Series Min-Max Envelopes + Average Lines */}
              {chartGeometry.rendered.map((s) => (
                <g key={s.device_id}>
                  {s.envelopePath && (
                    <path d={s.envelopePath} fill={s.color} fillOpacity="0.12" />
                  )}
                  <path
                    d={s.linePath}
                    fill="none"
                    stroke={s.color}
                    strokeWidth="2"
                    strokeLinecap="round"
                    strokeLinejoin="round"
                  />
                </g>
              ))}

              {/* Hover Crosshair */}
              {hoverSnapshot && (
                <g>
                  <line
                    x1={hoverSnapshot.x}
                    y1={chartGeometry.padT}
                    x2={hoverSnapshot.x}
                    y2={chartGeometry.height - chartGeometry.padB}
                    stroke="var(--accent)"
                    strokeWidth="1"
                    strokeDasharray="2 2"
                  />
                  {hoverSnapshot.items.map((it) => (
                    <circle
                      key={it.device_id}
                      cx={it.point.x}
                      cy={it.point.yAvg}
                      r="4"
                      fill={it.color}
                      stroke="#050c0f"
                      strokeWidth="1.5"
                    />
                  ))}
                </g>
              )}

              {/* X-Axis Timestamps */}
              <g fill="var(--muted-foreground)" fontSize="9" fontFamily="var(--font-mono)">
                <text x={chartGeometry.padL} y={chartGeometry.height - 10} textAnchor="start">
                  {new Date(chartGeometry.minTs * 1000).toLocaleString()}
                </text>
                <text
                  x={chartGeometry.padL + chartGeometry.plotW / 2}
                  y={chartGeometry.height - 10}
                  textAnchor="middle"
                >
                  {new Date(((chartGeometry.minTs + chartGeometry.maxTs) / 2) * 1000).toLocaleString()}
                </text>
                <text
                  x={chartGeometry.width - chartGeometry.padR}
                  y={chartGeometry.height - 10}
                  textAnchor="end"
                >
                  {new Date(chartGeometry.maxTs * 1000).toLocaleString()}
                </text>
              </g>
            </svg>

            {/* Hover Values Strip */}
            {hoverSnapshot && (
              <div className="mt-2 p-2.5 rounded-lg bg-[#081318] border border-[var(--border)] flex flex-wrap items-center justify-between gap-3 font-mono text-[11px]">
                <span className="text-[var(--muted-foreground)]">
                  Instante: <strong className="text-[var(--foreground)]">{new Date(hoverSnapshot.ts * 1000).toLocaleString()}</strong>
                </span>
                <div className="flex flex-wrap items-center gap-4">
                  {hoverSnapshot.items.map((it) => (
                    <span key={it.device_id} style={{ color: it.color }}>
                      <strong>{it.device_id}:</strong> {it.point.avg.toFixed(2)} {it.unit}
                      {it.point.count > 1 && (
                        <span className="text-[10px] opacity-75 ml-1">
                          [{it.point.min.toFixed(1)}..{it.point.max.toFixed(1)}, n={it.point.count}]
                        </span>
                      )}
                    </span>
                  ))}
                </div>
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  )
}
