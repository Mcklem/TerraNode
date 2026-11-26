'use client'

import { useState } from 'react'
import Link from 'next/link'
import { ArrowUpRight, BatteryCharging, Settings2 } from 'lucide-react'
import type { BatterySnapshot } from '@/lib/terranode-api'
import { BatteryCard } from '@/components/batteries/BatteryCard'
import { BatteryDetailModal } from '@/components/batteries/BatteryDetailModal'

interface BatteryGridProps {
  batteries: BatterySnapshot[]
  busyId: string
  onRefreshBattery: (batteryId: string) => void
  onReconnectBattery: (batteryId: string) => void
}

export function BatteryGrid({
  batteries,
  busyId,
  onRefreshBattery,
  onReconnectBattery,
}: BatteryGridProps) {
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const selectedBattery = batteries.find((b) => b.id === selectedId) || null

  return (
    <section className="section-block" aria-label="Monitorización de Baterías">
      <div className="section-heading">
        <div>
          <p className="eyebrow">ENERGY STORAGE / BMS TELEMETRY</p>
          <h3>
            Batteries <span className="count-badge">{batteries.length}</span>
          </h3>
        </div>

        <div className="flex items-center gap-2">
          <Link
            href="/batteries"
            className="quiet-button text-xs font-mono flex items-center gap-1.5"
          >
            <BatteryCharging size={14} className="text-accent" />
            Centro de Baterías
            <ArrowUpRight size={13} />
          </Link>
          <Link
            href="/system-manager?tab=batteries"
            className="quiet-button text-xs font-mono flex items-center gap-1.5"
          >
            <Settings2 size={13} />
            Configurar
          </Link>
        </div>
      </div>

      {batteries.length > 0 ? (
        <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-4">
          {batteries.map((bat) => (
            <BatteryCard
              key={bat.id}
              battery={bat}
              busy={busyId === `bat-${bat.id}`}
              onRefresh={onRefreshBattery}
              onReconnect={onReconnectBattery}
              onInspect={(b) => setSelectedId(b.id)}
            />
          ))}
        </div>
      ) : (
        <div className="p-6 rounded-xl border border-dashed border-border bg-card/50 flex flex-col sm:flex-row items-start sm:items-center justify-between gap-4">
          <div className="flex items-center gap-3">
            <div className="p-2.5 rounded-lg bg-accent/10 border border-accent/20 text-accent">
              <BatteryCharging size={20} />
            </div>
            <div>
              <p className="text-sm font-semibold text-foreground">
                Sin monitores de batería configurados
              </p>
              <p className="text-xs text-muted-foreground mt-0.5">
                Conecta baterías Eco-Worthy / JBD por Bluetooth LE, un endpoint HTTP/JSON o una batería simulada para monitorizar SOC, celdas y automatizar reglas.
              </p>
            </div>
          </div>

          <Link
            href="/system-manager?tab=batteries"
            className="px-3.5 py-2 rounded-lg text-xs font-mono font-medium bg-accent text-accent-foreground hover:opacity-90 shrink-0"
          >
            Añadir Batería
          </Link>
        </div>
      )}

      <BatteryDetailModal
        battery={selectedBattery}
        onClose={() => setSelectedId(null)}
        onRefresh={onRefreshBattery}
      />
    </section>
  )
}
