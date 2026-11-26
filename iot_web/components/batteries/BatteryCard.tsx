'use client'

import {
  Activity,
  AlertTriangle,
  BatteryCharging,
  BatteryFull,
  BatteryLow,
  BatteryMedium,
  BatteryWarning,
  Clock,
  Cpu,
  Gauge,
  RefreshCw,
  ShieldAlert,
  Thermometer,
  WifiOff,
  Zap,
} from 'lucide-react'
import type { BatterySnapshot } from '@/lib/terranode-api'

interface BatteryCardProps {
  battery: BatterySnapshot
  busy?: boolean
  onRefresh: (batteryId: string) => void
  onReconnect: (batteryId: string) => void
  onInspect: (battery: BatterySnapshot) => void
}

function getSocTone(soc: number | undefined, isOffline: boolean, hasFault: boolean) {
  if (isOffline) {
    return {
      text: 'text-muted-foreground',
      bar: 'bg-zinc-600',
      badge: 'bg-surface-2 border-border text-muted-foreground',
    }
  }
  if (hasFault || (soc !== undefined && soc < 20)) {
    return {
      text: 'text-rose-400',
      bar: 'bg-rose-500',
      badge: 'bg-rose-500/10 border-rose-500/30 text-rose-400',
    }
  }
  if (soc !== undefined && soc < 50) {
    return {
      text: 'text-amber-400',
      bar: 'bg-amber-400',
      badge: 'bg-amber-500/10 border-amber-500/30 text-amber-400',
    }
  }
  return {
    text: 'text-emerald-400',
    bar: 'bg-emerald-400',
    badge: 'bg-emerald-500/10 border-emerald-500/30 text-emerald-400',
  }
}

export function BatteryCard({
  battery,
  busy = false,
  onRefresh,
  onReconnect,
  onInspect,
}: BatteryCardProps) {
  const tel = battery.telemetry
  const isOffline =
    !battery.enabled ||
    battery.status === 'DISCONNECTED' ||
    battery.status === 'ERROR' ||
    battery.status === 'DISABLED'
  const isReconnecting = battery.status === 'RECONNECTING'
  const hasFault = Boolean(tel?.has_fault)
  const soc = tel?.soc_percent
  const tone = getSocTone(soc, isOffline && !tel, hasFault)

  const renderBatteryIcon = () => {
    if (isOffline && !tel) return <WifiOff size={18} />
    if (hasFault) return <BatteryWarning size={18} />
    if (tel?.charge_state === 'charging') return <BatteryCharging size={18} />
    if (soc !== undefined && soc < 20) return <BatteryLow size={18} />
    if (soc !== undefined && soc < 65) return <BatteryMedium size={18} />
    return <BatteryFull size={18} />
  }

  const chargeLabel =
    !battery.enabled
      ? 'PAUSADA'
      : isReconnecting
      ? 'RECONECTANDO'
      : isOffline && !tel
      ? battery.status
      : tel?.charge_state === 'charging'
      ? 'CARGANDO'
      : tel?.charge_state === 'discharging'
      ? 'DESCARGANDO'
      : 'REPOSO'

  const activeFaults = (tel?.active_protections || []).filter((p) => p.is_fault)

  return (
    <article
      className={`p-5 rounded-xl border bg-card transition-all flex flex-col justify-between gap-4 ${
        hasFault
          ? 'border-rose-500/50 shadow-[0_0_20px_-8px_rgba(244,63,94,0.35)]'
          : isOffline
          ? 'border-border/60 opacity-85'
          : 'border-border hover:border-accent/40'
      }`}
      aria-label={`Batería ${battery.name}`}
    >
      {/* Header */}
      <div className="flex items-start justify-between gap-3">
        <div className="flex items-center gap-3 min-w-0">
          <div className={`p-2.5 rounded-lg border shrink-0 ${tone.badge}`}>
            {renderBatteryIcon()}
          </div>
          <div className="min-w-0">
            <div className="flex items-center gap-1.5 flex-wrap">
              <span className="text-[10px] font-mono uppercase tracking-wider text-muted-foreground">
                {battery.provider}
              </span>
              <span className="text-[9px] font-mono px-1.5 py-0.2 rounded bg-surface-2 border border-border text-muted-foreground">
                SOLO LECTURA
              </span>
            </div>
            <h4 className="font-bold text-sm text-foreground truncate" title={battery.name}>
              {battery.name}
            </h4>
            <p className="text-[11px] font-mono text-muted-foreground truncate">{battery.id}</p>
          </div>
        </div>

        <span
          className={`px-2 py-0.5 rounded text-[10px] font-mono font-semibold border shrink-0 ${tone.badge}`}
        >
          {chargeLabel}
        </span>
      </div>

      {/* SOC Primary Readout + Progress Bar */}
      <div className="space-y-2">
        <div className="flex items-end justify-between">
          <div className="flex items-baseline gap-1.5">
            <span className={`text-3xl font-mono font-bold tracking-tight ${tone.text}`}>
              {soc != null ? `${soc.toFixed(0)}` : '—'}
            </span>
            <span className="text-sm font-mono text-muted-foreground">% SOC</span>
          </div>

          <div className="text-right font-mono text-xs">
            <p className="text-foreground font-semibold">
              {tel ? `${tel.voltage_v.toFixed(2)} V` : '— V'}
            </p>
            <p
              className={`text-[11px] ${
                tel && tel.current_a > 0
                  ? 'text-emerald-400'
                  : tel && tel.current_a < 0
                  ? 'text-amber-400'
                  : 'text-muted-foreground'
              }`}
            >
              {tel
                ? `${tel.current_a >= 0 ? '+' : ''}${tel.current_a.toFixed(2)} A · ${tel.power_w >= 0 ? '+' : ''}${tel.power_w.toFixed(1)} W`
                : 'Sin telemetría'}
            </p>
          </div>
        </div>

        <div className="h-2.5 w-full rounded-full bg-surface-2 border border-border/60 overflow-hidden">
          <div
            className={`h-full rounded-full transition-all duration-500 ${tone.bar}`}
            style={{ width: `${Math.max(0, Math.min(100, soc ?? 0))}%` }}
          />
        </div>
      </div>

      {/* Key Metrics Grid */}
      <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 pt-1 font-mono text-[11px]">
        <div className="p-2 rounded-lg bg-surface-2/60 border border-border/50">
          <span className="text-[9px] text-muted-foreground block">CAPACIDAD</span>
          <strong className="text-foreground">
            {tel?.remaining_capacity_ah != null
              ? `${tel.remaining_capacity_ah.toFixed(1)}${tel.nominal_capacity_ah ? `/${tel.nominal_capacity_ah.toFixed(0)}` : ''} Ah`
              : '—'}
          </strong>
        </div>

        <div className="p-2 rounded-lg bg-surface-2/60 border border-border/50">
          <span className="text-[9px] text-muted-foreground flex items-center gap-1">
            <Thermometer size={10} /> TEMP
          </span>
          <strong className="text-foreground">
            {tel?.max_temperature_c != null ? `${tel.max_temperature_c.toFixed(1)} °C` : '—'}
          </strong>
        </div>

        <div className="p-2 rounded-lg bg-surface-2/60 border border-border/50">
          <span className="text-[9px] text-muted-foreground flex items-center gap-1">
            <Clock size={10} /> {tel?.charge_state === 'charging' ? 'CARGA' : 'AUTONOMÍA'}
          </span>
          <strong className="text-foreground">
            {tel?.estimated_remaining_hours != null ? `${tel.estimated_remaining_hours.toFixed(1)} h` : '—'}
          </strong>
        </div>

        <div className="p-2 rounded-lg bg-surface-2/60 border border-border/50">
          <span className="text-[9px] text-muted-foreground flex items-center gap-1">
            <Gauge size={10} /> CELDAS Δ
          </span>
          <strong
            className={
              tel?.cells && tel.cells.delta_mv > 80
                ? 'text-amber-400'
                : 'text-foreground'
            }
          >
            {tel?.cells ? `${tel.cells.delta_mv} mV (${tel.cells.cell_count}S)` : '—'}
          </strong>
        </div>
      </div>

      {/* Status Pills (MOSFET Read-Only, SOH, Cycles, Balancing) */}
      {tel && (
        <div className="flex flex-wrap items-center gap-1.5 text-[10px] font-mono">
          {tel.mosfet && (
            <>
              <span
                className={`px-2 py-0.5 rounded border ${
                  tel.mosfet.charge_enabled
                    ? 'bg-emerald-500/10 border-emerald-500/20 text-emerald-400'
                    : 'bg-surface-2 border-border text-muted-foreground'
                }`}
              >
                MOS Carga: {tel.mosfet.charge_enabled ? 'ON' : 'OFF'}
              </span>
              <span
                className={`px-2 py-0.5 rounded border ${
                  tel.mosfet.discharge_enabled
                    ? 'bg-emerald-500/10 border-emerald-500/20 text-emerald-400'
                    : 'bg-surface-2 border-border text-muted-foreground'
                }`}
              >
                MOS Descarga: {tel.mosfet.discharge_enabled ? 'ON' : 'OFF'}
              </span>
            </>
          )}
          {tel.balance_active && (
            <span className="px-2 py-0.5 rounded border bg-cyan-500/10 border-cyan-500/30 text-cyan-400">
              Balanceo activo
            </span>
          )}
          {tel.soh_percent != null && (
            <span className="px-2 py-0.5 rounded border bg-surface-2 border-border text-muted-foreground">
              SOH {tel.soh_percent.toFixed(0)}%
            </span>
          )}
          {tel.cycle_count != null && (
            <span className="px-2 py-0.5 rounded border bg-surface-2 border-border text-muted-foreground">
              {tel.cycle_count} ciclos
            </span>
          )}
        </div>
      )}

      {/* Active BMS Protections / Faults */}
      {activeFaults.length > 0 && (
        <div className="p-2.5 rounded-lg border border-rose-500/40 bg-rose-500/10 text-rose-300 text-[11px] flex items-start gap-2">
          <ShieldAlert size={15} className="shrink-0 mt-0.5 text-rose-400" />
          <div className="space-y-0.5">
            <p className="font-mono font-semibold text-rose-200">
              Protecciones BMS activas ({activeFaults.length})
            </p>
            <p className="text-[10px] leading-snug">
              {activeFaults.map((f) => f.description_es).join(' · ')}
            </p>
          </div>
        </div>
      )}

      {/* Connection Error Hint */}
      {battery.health.last_error && (
        <div className="p-2 rounded-lg border border-amber-500/30 bg-amber-500/10 text-amber-300 text-[10px] font-mono flex items-start gap-1.5">
          <AlertTriangle size={13} className="shrink-0 mt-0.5" />
          <span className="line-clamp-2">{battery.health.last_error}</span>
        </div>
      )}

      {/* Footer Actions */}
      <div className="pt-3 border-t border-border/60 flex items-center justify-between gap-2 text-xs font-mono">
        <div className="flex items-center gap-1.5">
          <button
            type="button"
            disabled={busy || !battery.enabled}
            onClick={() => onRefresh(battery.id)}
            className="px-2.5 py-1 rounded-lg border border-border bg-surface-2 text-foreground hover:border-accent transition-colors disabled:opacity-50 flex items-center gap-1 text-[11px]"
            title="Forzar lectura ahora"
          >
            <RefreshCw size={12} className={busy ? 'animate-spin' : ''} />
            Leer
          </button>

          {(isOffline || isReconnecting) && battery.enabled && (
            <button
              type="button"
              disabled={busy}
              onClick={() => onReconnect(battery.id)}
              className="px-2.5 py-1 rounded-lg border border-amber-500/40 bg-amber-500/10 text-amber-300 hover:bg-amber-500/20 transition-colors disabled:opacity-50 flex items-center gap-1 text-[11px]"
            >
              <Zap size={12} />
              Reconectar
            </button>
          )}
        </div>

        <button
          type="button"
          onClick={() => onInspect(battery)}
          className="px-3 py-1 rounded-lg border border-accent/40 bg-accent/10 text-accent hover:bg-accent/20 transition-colors flex items-center gap-1.5 text-[11px] font-semibold"
        >
          <Activity size={12} />
          Celdas e Histórico
        </button>
      </div>
    </article>
  )
}
