'use client'

import Link from 'next/link'
import { BatteryCharging, Cpu, Database, Radio, RefreshCw, Settings2 } from 'lucide-react'
import type { BatterySnapshot, Health, TerraNode } from '@/lib/terranode-api'

interface HeaderProps {
  health: Health | null
  nodes: TerraNode[]
  batteries?: BatterySnapshot[]
  devicesCount: number
  overridesCount: number
  hasError: boolean
  isRefreshing: boolean
  onRefresh: () => void
}

export function Header({
  health,
  nodes,
  batteries = [],
  devicesCount,
  overridesCount,
  hasError,
  isRefreshing,
  onRefresh,
}: HeaderProps) {
  const connectedNodesCount =
    health?.connected_nodes ?? nodes.filter((n) => n.connected).length
  const totalNodesCount = health?.total_nodes ?? nodes.length
  const socList = batteries
    .map((b) => b.telemetry?.soc_percent)
    .filter((v): v is number => typeof v === 'number')
  const lowestSoc = socList.length > 0 ? Math.min(...socList) : null
  const anyBatteryFault = batteries.some((b) => b.telemetry?.has_fault)

  return (
    <header className="topbar">
      <div className="brand">
        <div className="brand-mark" aria-hidden="true">
          <Radio size={18} />
        </div>
        <div>
          <p className="eyebrow">FIELD OPERATIONS / LIVE</p>
          <h1>
            TerraNode <span>IoT Control Center</span>
          </h1>
        </div>
      </div>

      <div className="header-actions">
        <div className="server-status">
          <i className={hasError ? 'bg-destructive shadow-none' : ''} />
          SERVER <strong>{hasError ? 'ERROR' : 'OK'}</strong>
        </div>

        <div className="quick-stat">
          <span>NODES</span>
          <b className={totalNodesCount > 0 && connectedNodesCount === 0 ? 'accent-rose' : connectedNodesCount < totalNodesCount ? 'accent-amber' : ''}>
            {connectedNodesCount}
            <span>/{totalNodesCount}</span>
          </b>
        </div>

        <div className="quick-stat">
          <span>DEVICES</span>
          <b>{health?.total_devices ?? devicesCount}</b>
        </div>

        <div className="quick-stat">
          <span>OVERRIDES</span>
          <b className="accent-amber">{overridesCount}</b>
        </div>

        {batteries.length > 0 && (
          <Link href="/batteries" className="quick-stat hover:opacity-90 transition-opacity" title="Ver Centro de Baterías">
            <span>BATTERY</span>
            <b
              className={
                anyBatteryFault || (lowestSoc !== null && lowestSoc < 20)
                  ? 'accent-rose'
                  : lowestSoc !== null && lowestSoc < 50
                  ? 'accent-amber'
                  : ''
              }
            >
              {lowestSoc !== null ? `${lowestSoc.toFixed(0)}%` : `${batteries.length}`}
            </b>
          </Link>
        )}

        <button
          type="button"
          className="icon-button"
          onClick={onRefresh}
          disabled={isRefreshing}
          title="Refrescar datos en vivo"
          aria-label="Refrescar datos"
        >
          <RefreshCw size={18} className={isRefreshing ? 'animate-spin' : ''} />
        </button>

        <Link
          href="/readings"
          className="icon-button"
          title="Centro de Lecturas y Gestión de Datos"
          aria-label="Centro de Lecturas y Datos"
        >
          <Database size={18} />
        </Link>

        <Link
          href="/batteries"
          className="icon-button"
          title="Centro de Baterías (BMS)"
          aria-label="Centro de Baterías"
        >
          <BatteryCharging size={18} />
        </Link>

        <Link
          href="/system-manager"
          className="icon-button"
          title="Configuración del Sistema (System Manager)"
          aria-label="Configuración del Sistema"
        >
          <Settings2 size={18} />
        </Link>

        <Link
          href="/firmware-studio"
          className="icon-button"
          title="Firmware Studio"
          aria-label="Firmware Studio"
        >
          <Cpu size={18} />
        </Link>
      </div>
    </header>
  )
}
