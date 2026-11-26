'use client'

import { useCallback, useEffect, useState } from 'react'
import Link from 'next/link'
import {
  Activity,
  AlertTriangle,
  ArrowLeft,
  BatteryCharging,
  Bell,
  BluetoothSearching,
  Check,
  Copy,
  Layers,
  Loader2,
  Power,
  RefreshCw,
  Settings2,
  ShieldAlert,
  Sparkles,
  Zap,
} from 'lucide-react'
import {
  discoverBatteries,
  fetchBatteries,
  fetchBattery,
  fetchBatteryProviders,
  fetchRules,
  reconnectBattery,
  toggleRule,
  type BatteryProviderMeta,
  type BatterySnapshot,
  type DiscoveredBatteryDevice,
  type RuleState,
} from '@/lib/terranode-api'
import { BatteryCard } from './BatteryCard'
import { BatteryDetailModal } from './BatteryDetailModal'

export default function BatteriesStudio() {
  const [activeTab, setActiveTab] = useState<'live' | 'providers' | 'rules'>('live')
  const [batteries, setBatteries] = useState<BatterySnapshot[]>([])
  const [providers, setProviders] = useState<BatteryProviderMeta[]>([])
  const [rules, setRules] = useState<RuleState[]>([])
  const [selectedId, setSelectedId] = useState<string | null>(null)

  const [loading, setLoading] = useState(true)
  const [refreshing, setRefreshing] = useState(false)
  const [busyId, setBusyId] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [toast, setToast] = useState<string>('')

  // BLE Scanner state
  const [scanning, setScanning] = useState(false)
  const [scanError, setScanError] = useState<string | null>(null)
  const [discovered, setDiscovered] = useState<DiscoveredBatteryDevice[]>([])
  const [copiedMac, setCopiedMac] = useState<string | null>(null)

  const notify = (msg: string) => {
    setToast(msg)
    setTimeout(() => setToast(''), 3500)
  }

  const loadAll = useCallback(async (isManual = false) => {
    if (isManual) setRefreshing(true)
    try {
      const [bats, provs, rls] = await Promise.all([
        fetchBatteries(),
        fetchBatteryProviders().catch(() => []),
        fetchRules().catch(() => []),
      ])
      setBatteries(Array.isArray(bats) ? bats : [])
      setProviders(Array.isArray(provs) ? provs : [])
      setRules(Array.isArray(rls) ? rls : [])
      setError(null)
    } catch (e: any) {
      setError(e?.message || 'Error al comunicar con la API de baterías.')
    } finally {
      setLoading(false)
      if (isManual) setRefreshing(false)
    }
  }, [])

  useEffect(() => {
    loadAll()
    const timer = window.setInterval(() => {
      if (document.visibilityState === 'visible') {
        loadAll(false)
      }
    }, 10000)
    return () => window.clearInterval(timer)
  }, [loadAll])

  const handleRefreshBattery = async (batteryId: string) => {
    setBusyId(`bat-${batteryId}`)
    try {
      const updated = await fetchBattery(batteryId, true)
      setBatteries((prev) => prev.map((b) => (b.id === batteryId ? updated : b)))
      notify(`Lectura actualizada para '${batteryId}'`)
    } catch (e: any) {
      notify(e?.message || `Error al leer '${batteryId}'`)
    } finally {
      setBusyId('')
    }
  }

  const handleReconnectBattery = async (batteryId: string) => {
    setBusyId(`bat-${batteryId}`)
    try {
      const updated = await reconnectBattery(batteryId)
      setBatteries((prev) => prev.map((b) => (b.id === batteryId ? updated : b)))
      notify(`Reconexión completada para '${batteryId}'`)
    } catch (e: any) {
      notify(e?.message || `Error al reconectar '${batteryId}'`)
    } finally {
      setBusyId('')
    }
  }

  const handleScanBle = async () => {
    setScanning(true)
    setScanError(null)
    try {
      const found = await discoverBatteries('ecoworthy_ble', 6.0)
      setDiscovered(found)
      if (found.length === 0) {
        notify('Escaneo completado: no se encontraron dispositivos Bluetooth cercanos.')
      } else {
        notify(`Se encontraron ${found.length} dispositivo(s) Bluetooth cercanos.`)
      }
    } catch (e: any) {
      setScanError(e?.message || 'No se pudo completar el escaneo Bluetooth BLE.')
    } finally {
      setScanning(false)
    }
  }

  const handleCopyMac = (mac: string) => {
    navigator.clipboard?.writeText(mac).catch(() => {})
    setCopiedMac(mac)
    setTimeout(() => setCopiedMac(null), 2000)
  }

  const handleToggleRule = async (ruleId: string) => {
    setBusyId(`rule-${ruleId}`)
    try {
      const res = await toggleRule(ruleId)
      notify(res.message || `Estado de regla '${ruleId}' actualizado`)
      await loadAll(false)
    } catch (e: any) {
      notify(e?.message || 'Error al alternar la regla')
    } finally {
      setBusyId('')
    }
  }

  const selectedBattery = batteries.find((b) => b.id === selectedId) || null
  const batteryIds = new Set(batteries.map((b) => b.id))
  const linkedRules = rules.filter((r) => r.condition?.device && batteryIds.has(r.condition.device))

  const connectedCount = batteries.filter((b) => b.status === 'CONNECTED').length
  const faultCount = batteries.filter((b) => b.telemetry?.has_fault).length
  const socValues = batteries
    .map((b) => b.telemetry?.soc_percent)
    .filter((v): v is number => typeof v === 'number')
  const lowestSoc = socValues.length ? Math.min(...socValues) : null
  const totalPowerW = batteries.reduce((acc, b) => acc + (b.telemetry?.power_w ?? 0), 0)

  return (
    <main className="min-h-screen bg-background text-foreground font-sans pb-16">
      {/* Top Header */}
      <header className="topbar">
        <div className="brand">
          <Link
            href="/"
            className="icon-button mr-1"
            title="Volver al Dashboard principal"
            aria-label="Volver al Dashboard"
          >
            <ArrowLeft size={16} />
          </Link>
          <div className="brand-mark" aria-hidden="true">
            <BatteryCharging size={18} />
          </div>
          <div>
            <p className="eyebrow">ENERGY MONITORING / READ-ONLY BMS</p>
            <h1>
              TerraNode <span>Battery Center</span>
            </h1>
          </div>
        </div>

        <div className="header-actions">
          <Link
            href="/system-manager?tab=batteries"
            className="quiet-button text-xs font-mono flex items-center gap-1.5"
          >
            <Settings2 size={14} />
            Gestionar Proveedores
          </Link>
          <Link
            href="/system-manager?tab=rules"
            className="quiet-button text-xs font-mono flex items-center gap-1.5"
          >
            <Sparkles size={14} className="text-accent" />
            Reglas
          </Link>
          <button
            type="button"
            className="icon-button"
            onClick={() => loadAll(true)}
            disabled={refreshing}
            title="Refrescar telemetría"
          >
            <RefreshCw size={16} className={refreshing ? 'animate-spin' : ''} />
          </button>
        </div>
      </header>

      <div className="shell pt-6 space-y-6">
        {toast && (
          <div className="fixed bottom-6 right-6 z-50 px-4 py-3 rounded-xl border border-accent/40 bg-surface-1 shadow-xl text-xs font-mono text-foreground">
            {toast}
          </div>
        )}

        {error && (
          <div className="p-4 rounded-xl border border-rose-500/40 bg-rose-500/10 text-rose-300 text-xs font-mono flex items-center gap-2">
            <AlertTriangle size={16} />
            <span>{error}</span>
          </div>
        )}

        {/* KPI Summary Bar */}
        <div className="grid grid-cols-2 lg:grid-cols-5 gap-3 font-mono">
          <div className="p-4 rounded-xl border border-border bg-card">
            <span className="text-[10px] text-muted-foreground uppercase">BANCOS CONFIGURADOS</span>
            <p className="text-2xl font-bold text-foreground mt-1">{batteries.length}</p>
          </div>
          <div className="p-4 rounded-xl border border-border bg-card">
            <span className="text-[10px] text-muted-foreground uppercase">CONECTADAS</span>
            <p className="text-2xl font-bold text-emerald-400 mt-1">
              {connectedCount}
              <span className="text-sm text-muted-foreground font-normal">/{batteries.length}</span>
            </p>
          </div>
          <div className="p-4 rounded-xl border border-border bg-card">
            <span className="text-[10px] text-muted-foreground uppercase">SOC MÍNIMO</span>
            <p
              className={`text-2xl font-bold mt-1 ${
                lowestSoc == null
                  ? 'text-muted-foreground'
                  : lowestSoc < 20
                  ? 'text-rose-400'
                  : lowestSoc < 50
                  ? 'text-amber-400'
                  : 'text-emerald-400'
              }`}
            >
              {lowestSoc != null ? `${lowestSoc.toFixed(0)}%` : '—'}
            </p>
          </div>
          <div className="p-4 rounded-xl border border-border bg-card">
            <span className="text-[10px] text-muted-foreground uppercase">FLUJO NETO</span>
            <p
              className={`text-2xl font-bold mt-1 ${
                totalPowerW > 0
                  ? 'text-emerald-400'
                  : totalPowerW < 0
                  ? 'text-amber-400'
                  : 'text-foreground'
              }`}
            >
              {batteries.some((b) => b.telemetry)
                ? `${totalPowerW >= 0 ? '+' : ''}${totalPowerW.toFixed(1)} W`
                : '—'}
            </p>
          </div>
          <div className="p-4 rounded-xl border border-border bg-card">
            <span className="text-[10px] text-muted-foreground uppercase">ALARMAS BMS</span>
            <p
              className={`text-2xl font-bold mt-1 ${
                faultCount > 0 ? 'text-rose-400' : 'text-emerald-400'
              }`}
            >
              {faultCount}
            </p>
          </div>
        </div>

        {/* Navigation Tabs */}
        <div className="flex items-center gap-1.5 border-b border-border overflow-x-auto pb-1">
          {[
            { id: 'live', label: 'Monitor en Vivo', icon: Activity, count: batteries.length },
            { id: 'providers', label: 'Proveedores y Escáner BLE', icon: Layers, count: providers.length },
            { id: 'rules', label: 'Reglas Asociadas', icon: Sparkles, count: linkedRules.length },
          ].map((t) => {
            const Icon = t.icon
            const isActive = activeTab === t.id
            return (
              <button
                key={t.id}
                type="button"
                onClick={() => setActiveTab(t.id as any)}
                className={`flex items-center gap-2 px-3.5 py-2 rounded-t-lg text-xs font-mono font-medium transition-colors border-b-2 whitespace-nowrap ${
                  isActive
                    ? 'border-accent text-foreground bg-surface-1 font-bold'
                    : 'border-transparent text-muted-foreground hover:text-foreground hover:bg-surface-2/40'
                }`}
              >
                <Icon size={14} className={isActive ? 'text-accent' : 'text-muted-foreground'} />
                <span>{t.label}</span>
                <span className="px-1.5 py-0.2 rounded-full text-[10px] bg-surface-2 text-muted-foreground">
                  {t.count}
                </span>
              </button>
            )
          })}
        </div>

        {/* TAB 1: Live Monitor */}
        {activeTab === 'live' && (
          <>
            {loading ? (
              <div className="py-20 text-center text-xs font-mono text-muted-foreground">
                Cargando bancos de baterías…
              </div>
            ) : batteries.length === 0 ? (
              <div className="py-16 px-6 text-center border border-dashed border-border rounded-xl space-y-4">
                <BatteryCharging size={36} className="mx-auto text-accent opacity-70" />
                <div>
                  <h3 className="text-base font-bold text-foreground">
                    Todavía no tienes baterías registradas
                  </h3>
                  <p className="text-xs text-muted-foreground mt-1 max-w-lg mx-auto">
                    Añade tu batería Eco-Worthy / JBD por Bluetooth LE, un endpoint HTTP/JSON o una batería LiFePO4 simulada desde System Manager para monitorizar celdas y vincular reglas.
                  </p>
                </div>
                <Link
                  href="/system-manager?tab=batteries"
                  className="inline-flex items-center gap-2 px-4 py-2 rounded-lg text-xs font-mono font-medium bg-accent text-accent-foreground hover:opacity-90"
                >
                  <Settings2 size={14} />
                  Configurar Baterías en System Manager
                </Link>
              </div>
            ) : (
              <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-4">
                {batteries.map((bat) => (
                  <BatteryCard
                    key={bat.id}
                    battery={bat}
                    busy={busyId === `bat-${bat.id}`}
                    onRefresh={handleRefreshBattery}
                    onReconnect={handleReconnectBattery}
                    onInspect={(b) => setSelectedId(b.id)}
                  />
                ))}
              </div>
            )}
          </>
        )}

        {/* TAB 2: Providers & BLE Scanner */}
        {activeTab === 'providers' && (
          <div className="space-y-6">
            <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
              {providers.map((p) => (
                <div key={p.id} className="p-5 rounded-xl border border-border bg-card space-y-3">
                  <div className="flex items-start justify-between gap-2">
                    <div>
                      <span className="text-[10px] font-mono uppercase text-accent">
                        {p.transport} · {p.id}
                      </span>
                      <h3 className="text-sm font-bold text-foreground mt-0.5">{p.name}</h3>
                    </div>
                    <span className="px-2 py-0.5 rounded text-[9px] font-mono border border-border bg-surface-2 text-muted-foreground">
                      SOLO LECTURA
                    </span>
                  </div>
                  <p className="text-xs text-muted-foreground leading-relaxed">{p.description}</p>
                  <div className="flex flex-wrap gap-1.5 text-[10px] font-mono pt-2 border-t border-border/50">
                    {p.capabilities.supports_cells && (
                      <span className="px-1.5 py-0.5 rounded bg-emerald-500/10 text-emerald-400 border border-emerald-500/20">
                        Celdas mV
                      </span>
                    )}
                    {p.capabilities.supports_temperatures && (
                      <span className="px-1.5 py-0.5 rounded bg-cyan-500/10 text-cyan-400 border border-cyan-500/20">
                        Temp NTC
                      </span>
                    )}
                    {p.capabilities.supports_protections && (
                      <span className="px-1.5 py-0.5 rounded bg-amber-500/10 text-amber-400 border border-amber-500/20">
                        Alarmas BMS
                      </span>
                    )}
                    {p.capabilities.supports_scan && (
                      <span className="px-1.5 py-0.5 rounded bg-purple-500/10 text-purple-400 border border-purple-500/20">
                        Escáner BLE
                      </span>
                    )}
                  </div>
                </div>
              ))}
            </div>

            {/* Interactive BLE Scanner */}
            <div className="p-5 rounded-xl border border-border bg-card space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div>
                  <h3 className="text-sm font-bold text-foreground flex items-center gap-2">
                    <BluetoothSearching size={16} className="text-accent" />
                    Escáner Bluetooth LE (Eco-Worthy / JBD)
                  </h3>
                  <p className="text-xs text-muted-foreground mt-0.5">
                    Detecta baterías Bluetooth cercanas desde el adaptador del servidor TerraNode para copiar su dirección MAC.
                  </p>
                </div>

                <button
                  type="button"
                  onClick={handleScanBle}
                  disabled={scanning}
                  className="px-4 py-2 rounded-lg text-xs font-mono font-medium bg-accent text-accent-foreground hover:opacity-90 disabled:opacity-50 flex items-center gap-2"
                >
                  {scanning ? (
                    <>
                      <Loader2 size={14} className="animate-spin" />
                      Escaneando (6s)…
                    </>
                  ) : (
                    <>
                      <BluetoothSearching size={14} />
                      Escanear Bluetooth
                    </>
                  )}
                </button>
              </div>

              {scanError && (
                <div className="p-3 rounded-lg border border-rose-500/40 bg-rose-500/10 text-rose-300 text-xs font-mono">
                  {scanError}
                </div>
              )}

              {discovered.length > 0 && (
                <div className="grid grid-cols-1 md:grid-cols-2 gap-2.5">
                  {discovered.map((dev) => (
                    <div
                      key={dev.address}
                      className={`p-3 rounded-lg border font-mono text-xs flex items-center justify-between gap-3 ${
                        dev.is_known_vendor
                          ? 'border-emerald-500/40 bg-emerald-500/5'
                          : 'border-border bg-surface-2/40'
                      }`}
                    >
                      <div className="min-w-0">
                        <div className="flex items-center gap-2">
                          <strong className="text-foreground truncate">
                            {dev.name || 'Dispositivo sin nombre'}
                          </strong>
                          {dev.is_known_vendor && (
                            <span className="px-1.5 py-0.2 rounded text-[9px] bg-emerald-500/20 text-emerald-300 border border-emerald-500/30">
                              {dev.vendor_hint || 'BMS Compatible'}
                            </span>
                          )}
                        </div>
                        <p className="text-[11px] text-muted-foreground mt-0.5">
                          {dev.address} {dev.rssi != null ? `· ${dev.rssi} dBm` : ''}
                        </p>
                      </div>

                      <button
                        type="button"
                        onClick={() => handleCopyMac(dev.address)}
                        className="px-2.5 py-1 rounded border border-border bg-surface-1 hover:border-accent text-[11px] flex items-center gap-1 shrink-0"
                      >
                        {copiedMac === dev.address ? (
                          <>
                            <Check size={12} className="text-emerald-400" /> Copiada
                          </>
                        ) : (
                          <>
                            <Copy size={12} /> Copiar MAC
                          </>
                        )}
                      </button>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </div>
        )}

        {/* TAB 3: Linked Automation Rules */}
        {activeTab === 'rules' && (
          <div className="space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-3 p-4 rounded-xl border border-border bg-card">
              <div>
                <h3 className="text-sm font-bold text-foreground">
                  Automatizaciones asociadas a niveles de batería
                </h3>
                <p className="text-xs text-muted-foreground mt-0.5">
                  Reglas de `RuleEngine` que reaccionan al SOC %, voltaje, temperatura o alarmas BMS disparando actuadores o alertas.
                </p>
              </div>
              <Link
                href="/system-manager?tab=rules"
                className="px-3.5 py-2 rounded-lg text-xs font-mono font-medium bg-accent text-accent-foreground hover:opacity-90 flex items-center gap-1.5"
              >
                <Sparkles size={13} />
                Crear / Editar Reglas
              </Link>
            </div>

            {linkedRules.length === 0 ? (
              <div className="py-12 text-center border border-dashed border-border rounded-xl text-xs font-mono text-muted-foreground space-y-2">
                <ShieldAlert size={24} className="mx-auto opacity-50" />
                <p>No hay reglas configuradas que utilicen tus baterías como condición.</p>
                <p className="text-[11px]">
                  Ejemplo: &quot;Si bateria_solar.soc &lt; 20 → apagar bomba de riego + alerta Telegram&quot;.
                </p>
              </div>
            ) : (
              <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                {linkedRules.map((r) => (
                  <div
                    key={r.id}
                    className={`p-4 rounded-xl border bg-card font-mono text-xs space-y-3 ${
                      r.is_triggered ? 'border-amber-500/50' : 'border-border'
                    }`}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <div className="flex items-center gap-2">
                        <span
                          className={`h-2 w-2 rounded-full ${
                            r.is_triggered
                              ? 'bg-amber-400 animate-pulse'
                              : r.enabled
                              ? 'bg-emerald-400'
                              : 'bg-zinc-600'
                          }`}
                        />
                        <strong className="text-sm text-foreground">{r.id}</strong>
                      </div>

                      <button
                        type="button"
                        disabled={busyId === `rule-${r.id}`}
                        onClick={() => handleToggleRule(r.id)}
                        className={`px-2 py-0.5 rounded text-[10px] border ${
                          r.enabled
                            ? 'bg-emerald-500/10 border-emerald-500/30 text-emerald-400'
                            : 'bg-surface-2 border-border text-muted-foreground'
                        }`}
                      >
                        {r.enabled ? 'ACTIVA' : 'PAUSADA'}
                      </button>
                    </div>

                    <div className="p-2.5 rounded-lg bg-surface-2/60 border border-border flex items-center justify-between gap-2">
                      <div>
                        <span className="text-accent font-bold">{r.condition.device}</span>
                        <span className="text-muted-foreground">.{r.condition.property || 'soc'} </span>
                        <span className="font-bold text-foreground">{r.condition.operator} {String(r.condition.value)}</span>
                      </div>
                      {r.last_sensor_value != null && (
                        <span className="text-[10px] text-muted-foreground">
                          Actual: <strong className="text-foreground">{String(r.last_sensor_value)}</strong>
                        </span>
                      )}
                    </div>

                    <div className="space-y-1">
                      {(r.actions || []).map((act, idx) => {
                        const isNotif = act.type === 'notification' || Boolean(act.channel)
                        return (
                          <div
                            key={idx}
                            className="px-2.5 py-1.5 rounded bg-surface-2/40 border border-border/50 flex items-center gap-2 text-[11px]"
                          >
                            {isNotif ? (
                              <>
                                <Bell size={12} className="text-purple-400 shrink-0" />
                                <span className="text-purple-300 uppercase">{act.channel || 'all'}</span>
                                <span className="text-muted-foreground truncate">{act.message}</span>
                              </>
                            ) : (
                              <>
                                <Power size={12} className="text-emerald-400 shrink-0" />
                                <span className="text-foreground font-semibold">{act.device}</span>
                                <span className="text-muted-foreground">→ {act.command}</span>
                              </>
                            )}
                          </div>
                        )
                      })}
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>
        )}
      </div>

      <BatteryDetailModal
        battery={selectedBattery}
        onClose={() => setSelectedId(null)}
        onRefresh={handleRefreshBattery}
      />
    </main>
  )
}
