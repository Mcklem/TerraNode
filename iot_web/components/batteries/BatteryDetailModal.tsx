'use client'

import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import Link from 'next/link'
import {
  Activity,
  AlertTriangle,
  BatteryCharging,
  Cpu,
  Download,
  RefreshCw,
  ShieldAlert,
  Sparkles,
  Thermometer,
  TrendingUp,
  X,
} from 'lucide-react'
import {
  fetchBatteryHistory,
  type BatteryHistoryRecord,
  type BatterySnapshot,
} from '@/lib/terranode-api'

interface BatteryDetailModalProps {
  battery: BatterySnapshot | null
  onClose: () => void
  onRefresh?: (batteryId: string) => void
}

type ChartMetric = 'soc_percent' | 'voltage_v' | 'power_w' | 'current_a' | 'temperature_c' | 'cell_delta_mv'

const METRIC_META: Record<ChartMetric, { label: string; unit: string; color: string }> = {
  soc_percent: { label: 'SOC (%)', unit: '%', color: '#34d399' },
  voltage_v: { label: 'Voltaje (V)', unit: 'V', color: '#38bdf8' },
  power_w: { label: 'Potencia (W)', unit: 'W', color: '#fbbf24' },
  current_a: { label: 'Corriente (A)', unit: 'A', color: '#a78bfa' },
  temperature_c: { label: 'Temperatura (°C)', unit: '°C', color: '#fb7185' },
  cell_delta_mv: { label: 'Desbalanceo Δ (mV)', unit: 'mV', color: '#22d3ee' },
}

export function BatteryDetailModal({
  battery,
  onClose,
  onRefresh,
}: BatteryDetailModalProps) {
  const [hours, setHours] = useState<number>(24)
  const [metric, setMetric] = useState<ChartMetric>('soc_percent')
  const [history, setHistory] = useState<BatteryHistoryRecord[]>([])
  const [loadingHist, setLoadingHist] = useState(false)
  const [histError, setHistError] = useState('')
  const histAbortRef = useRef<AbortController | null>(null)
  const batteryId = battery?.id ?? null

  const loadHistory = useCallback(async () => {
    if (!batteryId) return
    if (histAbortRef.current) {
      histAbortRef.current.abort()
    }
    const controller = new AbortController()
    histAbortRef.current = controller

    setLoadingHist(true)
    setHistError('')
    try {
      // Request newest 500 points (desc) so recent data is never truncated on busy intervals,
      // then sort ascending chronologically for SVG chart plotting.
      const res = await fetchBatteryHistory(batteryId, hours, 500, 0, 'desc', controller.signal)
      if (histAbortRef.current !== controller || controller.signal.aborted) return
      const rows = Array.isArray(res?.data) ? [...res.data].sort((a, b) => a.timestamp - b.timestamp) : []
      setHistory(rows)
    } catch (e: any) {
      if (histAbortRef.current !== controller || controller.signal.aborted || e?.name === 'AbortError') return
      setHistory([])
      setHistError(e instanceof Error ? e.message : 'No se pudo cargar el historial de batería')
    } finally {
      if (histAbortRef.current === controller) {
        setLoadingHist(false)
      }
    }
  }, [batteryId, hours])

  useEffect(() => {
    if (batteryId) {
      loadHistory()
    }
    return () => {
      if (histAbortRef.current) {
        histAbortRef.current.abort()
      }
    }
  }, [batteryId, loadHistory])

  const seriesPoints = useMemo(() => {
    return history
      .map((row) => ({
        ts: row.timestamp,
        val: row[metric],
      }))
      .filter((p): p is { ts: number; val: number } => p.val !== null && p.val !== undefined && !isNaN(Number(p.val)))
  }, [history, metric])

  const chartStats = useMemo(() => {
    if (!seriesPoints.length) return null
    const vals = seriesPoints.map((p) => p.val)
    const min = Math.min(...vals)
    const max = Math.max(...vals)
    const avg = vals.reduce((a, b) => a + b, 0) / vals.length
    const latest = vals[vals.length - 1]
    return { min, max, avg, latest, count: vals.length }
  }, [seriesPoints])

  const svgPaths = useMemo(() => {
    if (seriesPoints.length < 2) return null
    const width = 760
    const height = 160
    const padX = 24
    const padTop = 18
    const padBottom = 26

    const vals = seriesPoints.map((p) => p.val)
    const minVal = Math.min(...vals)
    const maxVal = Math.max(...vals)
    const valSpan = maxVal - minVal || 1
    const t0 = seriesPoints[0].ts
    const t1 = seriesPoints[seriesPoints.length - 1].ts
    const tSpan = t1 - t0 || 1

    const pts = seriesPoints.map((p) => ({
      x: padX + ((p.ts - t0) / tSpan) * (width - 2 * padX),
      y: height - padBottom - ((p.val - minVal) / valSpan) * (height - padTop - padBottom),
      ts: p.ts,
    }))

    const line = pts.map((p, idx) => `${idx === 0 ? 'M' : 'L'} ${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(' ')
    const area = `${line} L ${pts[pts.length - 1].x.toFixed(1)},${height - padBottom} L ${pts[0].x.toFixed(1)},${height - padBottom} Z`
    return { line, area, pts }
  }, [seriesPoints])

  if (!battery) return null

  const tel = battery.telemetry
  const cells = tel?.cells
  const meta = METRIC_META[metric]

  const exportCsv = () => {
    if (!history.length) return
    const header = 'timestamp,iso_utc,battery_id,soc_percent,voltage_v,current_a,power_w,temperature_c,cell_min_mv,cell_max_mv,cell_delta_mv,charge_state,has_fault\n'
    const rows = history
      .map((r) =>
        [
          r.timestamp,
          new Date(r.timestamp * 1000).toISOString(),
          r.battery_id,
          r.soc_percent,
          r.voltage_v,
          r.current_a,
          r.power_w,
          r.temperature_c ?? '',
          r.cell_min_mv ?? '',
          r.cell_max_mv ?? '',
          r.cell_delta_mv ?? '',
          r.charge_state,
          r.has_fault,
        ].join(',')
      )
      .join('\n')
    const blob = new Blob([header + rows], { type: 'text/csv;charset=utf-8;' })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = `terranode_battery_${battery.id}_${hours}h.csv`
    document.body.appendChild(a)
    a.click()
    document.body.removeChild(a)
    URL.revokeObjectURL(url)
  }

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 backdrop-blur-xs p-4"
      role="dialog"
      aria-modal="true"
      aria-label={`Detalle de batería ${battery.name}`}
    >
      <div className="bg-surface-1 border border-border rounded-xl shadow-2xl w-full max-w-4xl max-h-[90vh] overflow-y-auto">
        {/* Header */}
        <div className="sticky top-0 z-10 flex items-center justify-between px-6 py-4 border-b border-border bg-surface-1/95 backdrop-blur-xs">
          <div className="flex items-center gap-3">
            <div className="p-2 rounded-lg bg-accent/10 border border-accent/30 text-accent">
              <BatteryCharging size={18} />
            </div>
            <div>
              <h3 className="text-base font-bold text-foreground">{battery.name}</h3>
              <p className="text-xs font-mono text-muted-foreground">
                {battery.id} · {battery.provider} · Modo solo lectura
              </p>
            </div>
          </div>

          <div className="flex items-center gap-2">
            <Link
              href={`/system-manager?tab=rules&source=${encodeURIComponent(battery.id)}`}
              className="px-3 py-1.5 rounded-lg text-xs font-mono border border-accent/40 bg-accent/10 text-accent hover:bg-accent/20 flex items-center gap-1.5"
            >
              <Sparkles size={13} />
              Crear regla
            </Link>
            {onRefresh && (
              <button
                type="button"
                onClick={() => onRefresh(battery.id)}
                className="p-2 rounded-lg border border-border text-muted-foreground hover:text-foreground hover:bg-surface-2"
                title="Forzar lectura"
              >
                <RefreshCw size={15} />
              </button>
            )}
            <button
              type="button"
              onClick={onClose}
              className="p-2 rounded-lg text-muted-foreground hover:text-foreground hover:bg-surface-2"
              aria-label="Cerrar"
            >
              <X size={18} />
            </button>
          </div>
        </div>

        <div className="p-6 space-y-6">
          {/* Cell Voltages Visualizer */}
          <section className="p-4 rounded-xl border border-border bg-card space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h4 className="text-xs font-mono font-semibold uppercase tracking-wider text-foreground flex items-center gap-2">
                <Cpu size={14} className="text-accent" />
                Voltaje Individual por Celda ({cells ? `${cells.cell_count}S` : 'No disponible'})
              </h4>
              {cells && (
                <div className="flex flex-wrap items-center gap-3 text-[11px] font-mono text-muted-foreground">
                  <span>
                    Mín: <strong className="text-amber-400">{cells.min_mv} mV (C{cells.min_cell_index})</strong>
                  </span>
                  <span>
                    Máx: <strong className="text-emerald-400">{cells.max_mv} mV (C{cells.max_cell_index})</strong>
                  </span>
                  <span>
                    Prom: <strong className="text-foreground">{cells.avg_mv.toFixed(1)} mV</strong>
                  </span>
                  <span className="px-2 py-0.5 rounded bg-surface-2 border border-border text-foreground">
                    Δ {cells.delta_mv} mV
                  </span>
                </div>
              )}
            </div>

            {cells && cells.voltages_mv.length > 0 ? (
              <div className="grid grid-cols-2 sm:grid-cols-4 gap-3 pt-1">
                {cells.voltages_mv.map((mv, idx) => {
                  const cellNum = idx + 1
                  const isMin = cellNum === cells.min_cell_index
                  const isMax = cellNum === cells.max_cell_index
                  const isBalancing = cells.balancing_cells?.includes(cellNum)
                  // Normalize LiFePO4 bar range 2500mV..3650mV
                  const pct = Math.max(4, Math.min(100, ((mv - 2500) / 1150) * 100))

                  return (
                    <div
                      key={cellNum}
                      className={`p-3 rounded-lg border font-mono text-xs space-y-1.5 ${
                        isBalancing
                          ? 'border-cyan-500/50 bg-cyan-500/5'
                          : isMin
                          ? 'border-amber-500/40 bg-amber-500/5'
                          : isMax
                          ? 'border-emerald-500/40 bg-emerald-500/5'
                          : 'border-border bg-surface-2/40'
                      }`}
                    >
                      <div className="flex items-center justify-between">
                        <span className="text-[11px] text-muted-foreground font-semibold">
                          Celda {cellNum}
                        </span>
                        <div className="flex items-center gap-1">
                          {isBalancing && (
                            <span className="px-1 rounded text-[9px] bg-cyan-500/20 text-cyan-300">
                              BAL
                            </span>
                          )}
                          {isMax && (
                            <span className="px-1 rounded text-[9px] bg-emerald-500/20 text-emerald-300">
                              MAX
                            </span>
                          )}
                          {isMin && !isMax && (
                            <span className="px-1 rounded text-[9px] bg-amber-500/20 text-amber-300">
                              MIN
                            </span>
                          )}
                        </div>
                      </div>
                      <p className="text-sm font-bold text-foreground">
                        {(mv / 1000).toFixed(3)} V{' '}
                        <span className="text-[10px] font-normal text-muted-foreground">({mv} mV)</span>
                      </p>
                      <div className="h-1.5 w-full rounded-full bg-surface-2 overflow-hidden">
                        <div
                          className={`h-full rounded-full ${
                            isBalancing
                              ? 'bg-cyan-400'
                              : isMin
                              ? 'bg-amber-400'
                              : 'bg-emerald-400'
                          }`}
                          style={{ width: `${pct}%` }}
                        />
                      </div>
                    </div>
                  )
                })}
              </div>
            ) : (
              <p className="text-xs font-mono text-muted-foreground py-4 text-center">
                Este proveedor aún no ha reportado voltajes individuales de celdas.
              </p>
            )}
          </section>

          {/* Historical Chart */}
          <section className="p-4 rounded-xl border border-border bg-card space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h4 className="text-xs font-mono font-semibold uppercase tracking-wider text-foreground flex items-center gap-2">
                <Activity size={14} className="text-accent" />
                Histórico de Batería ({meta.label})
              </h4>

              <div className="flex flex-wrap items-center gap-2 text-xs font-mono">
                <select
                  value={metric}
                  onChange={(e) => setMetric(e.target.value as ChartMetric)}
                  className="bg-surface-2 border border-border rounded px-2.5 py-1 text-xs text-foreground"
                >
                  {(Object.keys(METRIC_META) as ChartMetric[]).map((k) => (
                    <option key={k} value={k}>
                      {METRIC_META[k].label}
                    </option>
                  ))}
                </select>

                <select
                  value={hours}
                  onChange={(e) => setHours(Number(e.target.value))}
                  className="bg-surface-2 border border-border rounded px-2.5 py-1 text-xs text-foreground"
                >
                  <option value={1}>Última 1h</option>
                  <option value={6}>Últimas 6h</option>
                  <option value={24}>Últimas 24h</option>
                  <option value={168}>Últimos 7 días</option>
                </select>

                <button
                  type="button"
                  onClick={loadHistory}
                  disabled={loadingHist}
                  className="px-2 py-1 rounded border border-border bg-surface-2 text-foreground hover:border-accent"
                  title="Actualizar gráfico"
                >
                  <RefreshCw size={12} className={loadingHist ? 'animate-spin' : ''} />
                </button>

                <button
                  type="button"
                  onClick={exportCsv}
                  disabled={!history.length}
                  className="px-2.5 py-1 rounded border border-primary/40 text-primary hover:bg-primary/10 disabled:opacity-40 flex items-center gap-1"
                >
                  <Download size={12} /> CSV
                </button>
              </div>
            </div>

            {chartStats && (
              <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 font-mono text-xs">
                <div className="p-2 rounded bg-surface-2/60 border border-border/50">
                  <span className="text-[10px] text-muted-foreground block">ÚLTIMO</span>
                  <strong className="text-foreground">{chartStats.latest.toFixed(1)} {meta.unit}</strong>
                </div>
                <div className="p-2 rounded bg-surface-2/60 border border-border/50">
                  <span className="text-[10px] text-muted-foreground block">MÍNIMO</span>
                  <strong className="text-foreground">{chartStats.min.toFixed(1)} {meta.unit}</strong>
                </div>
                <div className="p-2 rounded bg-surface-2/60 border border-border/50">
                  <span className="text-[10px] text-muted-foreground block">PROMEDIO</span>
                  <strong className="text-accent">{chartStats.avg.toFixed(1)} {meta.unit}</strong>
                </div>
                <div className="p-2 rounded bg-surface-2/60 border border-border/50">
                  <span className="text-[10px] text-muted-foreground block">MÁXIMO ({chartStats.count})</span>
                  <strong className="text-foreground">{chartStats.max.toFixed(1)} {meta.unit}</strong>
                </div>
              </div>
            )}

            <div className="rounded-lg border border-border bg-[#04090c] p-3 overflow-hidden">
              {loadingHist ? (
                <div className="py-10 text-center text-xs font-mono text-muted-foreground">
                  Cargando historial…
                </div>
              ) : histError ? (
                <div className="py-8 text-center text-xs font-mono text-destructive flex flex-col items-center gap-2">
                  <AlertTriangle size={18} />
                  <span>{histError}</span>
                </div>
              ) : svgPaths && chartStats ? (
                <svg viewBox="0 0 760 160" className="w-full h-44 overflow-visible select-none">
                  <defs>
                    <linearGradient id="batGrad" x1="0" y1="0" x2="0" y2="1">
                      <stop offset="0%" stopColor={meta.color} stopOpacity="0.28" />
                      <stop offset="100%" stopColor={meta.color} stopOpacity="0.0" />
                    </linearGradient>
                  </defs>
                  <line x1="24" y1="18" x2="736" y2="18" stroke="var(--border)" strokeDasharray="3 3" opacity="0.5" />
                  <line x1="24" y1="76" x2="736" y2="76" stroke="var(--border)" strokeDasharray="3 3" opacity="0.5" />
                  <line x1="24" y1="134" x2="736" y2="134" stroke="var(--border)" strokeDasharray="3 3" opacity="0.5" />
                  <path d={svgPaths.area} fill="url(#batGrad)" />
                  <path d={svgPaths.line} fill="none" stroke={meta.color} strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" />
                  <text x="28" y="14" fill="var(--muted-foreground)" fontSize="9" fontFamily="var(--font-mono)">
                    MÁX: {chartStats.max.toFixed(1)} {meta.unit}
                  </text>
                  <text x="28" y="130" fill="var(--muted-foreground)" fontSize="9" fontFamily="var(--font-mono)">
                    MÍN: {chartStats.min.toFixed(1)} {meta.unit}
                  </text>
                  <circle
                    cx={svgPaths.pts[svgPaths.pts.length - 1].x}
                    cy={svgPaths.pts[svgPaths.pts.length - 1].y}
                    r="4"
                    fill={meta.color}
                    stroke="#04090c"
                    strokeWidth="2"
                  />
                </svg>
              ) : (
                <div className="py-10 text-center text-xs font-mono text-muted-foreground flex flex-col items-center gap-2">
                  <TrendingUp size={20} className="opacity-40" />
                  <span>Aún no hay suficientes muestras históricas en las últimas {hours}h.</span>
                </div>
              )}
            </div>
          </section>

          {/* Temperatures, Protections & Provider Diagnostics */}
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            <section className="p-4 rounded-xl border border-border bg-card space-y-2.5 text-xs font-mono">
              <h4 className="uppercase tracking-wider text-foreground font-semibold flex items-center gap-2">
                <Thermometer size={14} className="text-accent" />
                Sondas NTC y Protecciones BMS
              </h4>
              {tel?.temperatures_c && tel.temperatures_c.length > 0 ? (
                <div className="flex flex-wrap gap-2">
                  {tel.temperatures_c.map((t, i) => (
                    <span
                      key={i}
                      className="px-2.5 py-1 rounded bg-surface-2 border border-border text-foreground"
                    >
                      NTC {i + 1}: <strong>{t.toFixed(1)} °C</strong>
                    </span>
                  ))}
                </div>
              ) : (
                <p className="text-muted-foreground">Sin lecturas de sondas NTC.</p>
              )}

              <div className="pt-2 border-t border-border/50">
                {tel?.active_protections && tel.active_protections.length > 0 ? (
                  <ul className="space-y-1.5">
                    {tel.active_protections.map((p) => (
                      <li
                        key={p.bit}
                        className={`p-2 rounded border flex items-center gap-2 ${
                          p.is_fault
                            ? 'border-rose-500/40 bg-rose-500/10 text-rose-300'
                            : 'border-border bg-surface-2 text-muted-foreground'
                        }`}
                      >
                        <ShieldAlert size={13} className="shrink-0" />
                        <span>{p.description_es}</span>
                      </li>
                    ))}
                  </ul>
                ) : (
                  <p className="text-emerald-400">Sin alarmas ni protecciones activas.</p>
                )}
              </div>
            </section>

            <section className="p-4 rounded-xl border border-border bg-card space-y-2 text-xs font-mono">
              <h4 className="uppercase tracking-wider text-foreground font-semibold flex items-center gap-2">
                <AlertTriangle size={14} className="text-accent" />
                Diagnóstico del BMS y Proveedor
              </h4>
              <div className="grid grid-cols-2 gap-y-1.5 text-[11px]">
                <span className="text-muted-foreground">Estado enlace:</span>
                <span className="text-foreground font-semibold">{battery.status}</span>
                <span className="text-muted-foreground">Hardware BMS:</span>
                <span className="text-foreground">{tel?.hardware_name || '—'}</span>
                <span className="text-muted-foreground">Versión SW:</span>
                <span className="text-foreground">{tel?.software_version || '—'}</span>
                <span className="text-muted-foreground">Fabricación:</span>
                <span className="text-foreground">{tel?.production_date || '—'}</span>
                <span className="text-muted-foreground">Tramas / Errores CRC:</span>
                <span className="text-foreground">
                  {battery.health.frames_received} / {battery.health.checksum_errors}
                </span>
                <span className="text-muted-foreground">Intervalo sondeo:</span>
                <span className="text-foreground">{battery.poll_interval} s</span>
                {Object.entries(battery.health.details || {}).map(([k, v]) =>
                  v != null && v !== '' ? (
                    <div key={k} className="contents">
                      <span className="text-muted-foreground truncate">{k}:</span>
                      <span className="text-foreground truncate" title={String(v)}>
                        {String(v)}
                      </span>
                    </div>
                  ) : null
                )}
              </div>
            </section>
          </div>
        </div>
      </div>
    </div>
  )
}
