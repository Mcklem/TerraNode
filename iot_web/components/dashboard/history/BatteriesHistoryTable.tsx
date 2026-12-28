'use client'

import { Search } from 'lucide-react'
import type { BatteryHistoryRecord } from '@/lib/terranode-api'

interface BatteriesHistoryTableProps {
  records: BatteryHistoryRecord[]
  batteryIdFilter: string
  onBatteryIdChange: (val: string) => void
  loading: boolean
}

export function BatteriesHistoryTable({
  records,
  batteryIdFilter,
  onBatteryIdChange,
  loading,
}: BatteriesHistoryTableProps) {
  return (
    <div className="space-y-3 p-4">
      <div className="flex items-center gap-2 max-w-xs">
        <div className="relative flex-1">
          <Search size={13} className="absolute left-2.5 top-1/2 -translate-y-1/2 text-muted-foreground" />
          <input
            type="text"
            value={batteryIdFilter}
            onChange={(e) => onBatteryIdChange(e.target.value)}
            placeholder="Filtrar por battery_id..."
            className="w-full pl-8 pr-3 py-1.5 text-xs font-mono rounded bg-[#050e12] border border-[var(--border)] text-[var(--foreground)] focus:outline-none focus:border-[var(--accent)]"
          />
        </div>
      </div>

      <div className="overflow-x-auto">
        <table className="w-full text-left text-xs font-mono">
          <thead className="border-b border-[var(--border)] text-[10px] uppercase text-[var(--muted-foreground)]">
            <tr>
              <th className="py-2 px-3">Fecha / Hora</th>
              <th className="py-2 px-3">Batería</th>
              <th className="py-2 px-3">SOC</th>
              <th className="py-2 px-3">Voltaje</th>
              <th className="py-2 px-3">Corriente / Pot.</th>
              <th className="py-2 px-3">Temp</th>
              <th className="py-2 px-3">Δ Celdas</th>
              <th className="py-2 px-3">Estado</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-[var(--border)]/50">
            {loading && records.length === 0 ? (
              <tr>
                <td colSpan={8} className="py-8 text-center text-[var(--muted-foreground)]">
                  Cargando lecturas de baterías…
                </td>
              </tr>
            ) : records.length === 0 ? (
              <tr>
                <td colSpan={8} className="py-8 text-center text-[var(--muted-foreground)]">
                  No hay registros históricos de baterías disponibles.
                </td>
              </tr>
            ) : (
              records.map((r) => (
                <tr key={r.id} className="hover:bg-white/[0.02]">
                  <td className="py-2 px-3 whitespace-nowrap text-[var(--muted-foreground)]">
                    {new Date(r.timestamp * 1000).toLocaleString()}
                  </td>
                  <td className="py-2 px-3 font-semibold text-[var(--foreground)]">
                    {r.battery_id}
                    <span className="ml-1.5 text-[10px] font-normal text-[var(--muted-foreground)]">
                      ({r.provider})
                    </span>
                  </td>
                  <td className="py-2 px-3 font-bold text-emerald-400">
                    {typeof r.soc_percent === 'number' ? `${r.soc_percent.toFixed(1)}%` : '—'}
                  </td>
                  <td className="py-2 px-3">
                    {typeof r.voltage_v === 'number' ? `${r.voltage_v.toFixed(2)} V` : '—'}
                  </td>
                  <td className="py-2 px-3">
                    {typeof r.current_a === 'number' && r.current_a >= 0 ? '+' : ''}
                    {typeof r.current_a === 'number' ? r.current_a.toFixed(2) : '—'} A ·{' '}
                    {typeof r.power_w === 'number' ? r.power_w.toFixed(1) : '—'} W
                  </td>
                  <td className="py-2 px-3">
                    {typeof r.temperature_c === 'number' ? `${r.temperature_c.toFixed(1)} °C` : '—'}
                  </td>
                  <td className="py-2 px-3">
                    {r.cell_delta_mv != null ? `${r.cell_delta_mv} mV` : '—'}
                  </td>
                  <td className="py-2 px-3">
                    {r.has_fault ? (
                      <span className="px-1.5 py-0.5 rounded bg-rose-500/15 text-rose-400 border border-rose-500/30 text-[10px]">
                        ALARMA BMS
                      </span>
                    ) : (
                      <span className="uppercase text-[10px] text-[var(--muted-foreground)]">
                        {r.charge_state}
                      </span>
                    )}
                  </td>
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>
    </div>
  )
}
