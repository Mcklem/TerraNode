'use client'

import React, { useState } from 'react'
import {
  BatteryCharging,
  BluetoothSearching,
  Check,
  Loader2,
  Lock,
  Plus,
  Radio,
  Settings,
  ShieldCheck,
  Trash2,
  X,
} from 'lucide-react'
import type { BatteryConfig, DeviceConfig, SchemaMetadata } from '@/lib/config-api'
import {
  discoverBatteries,
  type BatteryProviderField,
  type BatteryProviderMeta,
  type DiscoveredBatteryDevice,
} from '@/lib/terranode-api'

interface BatteriesTabProps {
  batteries: Record<string, BatteryConfig>
  devices: Record<string, DeviceConfig>
  schema: SchemaMetadata | null
  onChange: (updatedBatteries: Record<string, BatteryConfig>) => void
}

const FALLBACK_PROVIDERS: Record<string, BatteryProviderMeta> = {
  ecoworthy_ble: {
    id: 'ecoworthy_ble',
    name: 'Eco-Worthy / JBD BMS (Bluetooth LE)',
    description: 'Monitorización local 100% Bluetooth LE compatible con baterías Eco-Worthy y BMS JBD.',
    transport: 'ble',
    capabilities: {
      supports_cells: true,
      supports_temperatures: true,
      supports_protections: true,
      supports_mosfet_status: true,
      supports_scan: true,
      read_only: true,
    },
    config_fields: [
      {
        id: 'mac_address',
        label: 'Dirección MAC Bluetooth (o código QR)',
        type: 'mac',
        required: true,
        sensitive: false,
        placeholder: 'C0:D1:1F:F0:7A:49',
      },
      {
        id: 'connection_mode',
        label: 'Modo de conexión BLE',
        type: 'select',
        required: true,
        sensitive: false,
        default: 'persistent',
        options: [
          { value: 'persistent', label: 'Persistente (rápido, enlace continuo)' },
          { value: 'on_demand', label: 'Bajo demanda (libera BLE entre lecturas)' },
        ],
      },
      {
        id: 'include_cells',
        label: 'Leer voltajes por celda (0x04)',
        type: 'boolean',
        required: false,
        sensitive: false,
        default: true,
      },
    ],
  },
  http_json: {
    id: 'http_json',
    name: 'HTTP / JSON Genérico (ESPHome / Victron / REST)',
    description: 'Consulta telemetría JSON desde cualquier inversor, ESPHome o pasarela REST.',
    transport: 'http',
    capabilities: {
      supports_cells: true,
      supports_temperatures: true,
      supports_protections: false,
      supports_mosfet_status: false,
      supports_scan: false,
      read_only: true,
    },
    config_fields: [
      { id: 'url', label: 'URL del endpoint JSON', type: 'url', required: true, sensitive: false, placeholder: 'http://192.168.1.90/battery/status' },
      { id: 'auth_token', label: 'Bearer Token (opcional)', type: 'secret', required: false, sensitive: true },
      { id: 'soc_path', label: 'Ruta JSON para SOC (%)', type: 'string', required: true, sensitive: false, default: 'soc' },
      { id: 'voltage_path', label: 'Ruta JSON para Voltaje (V)', type: 'string', required: true, sensitive: false, default: 'voltage' },
      { id: 'current_path', label: 'Ruta JSON para Corriente (A)', type: 'string', required: false, sensitive: false, default: 'current' },
      { id: 'temperature_path', label: 'Ruta JSON para Temperatura (°C)', type: 'string', required: false, sensitive: false, default: 'temperature' },
    ],
  },
  mock: {
    id: 'mock',
    name: 'Batería Simulada LiFePO4 (Mock)',
    description: 'Simulador LiFePO4 con celdas, temperaturas y protecciones para pruebas.',
    transport: 'mock',
    capabilities: {
      supports_cells: true,
      supports_temperatures: true,
      supports_protections: true,
      supports_mosfet_status: true,
      supports_scan: false,
      read_only: true,
    },
    config_fields: [
      {
        id: 'cell_count',
        label: 'Número de celdas en serie',
        type: 'select',
        required: true,
        sensitive: false,
        default: 4,
        options: [
          { value: 4, label: '4S (12.8V LiFePO4)' },
          { value: 8, label: '8S (25.6V LiFePO4)' },
          { value: 16, label: '16S (51.2V LiFePO4)' },
        ],
      },
      { id: 'nominal_capacity_ah', label: 'Capacidad nominal (Ah)', type: 'number', required: true, sensitive: false, default: 100 },
      { id: 'initial_soc', label: 'SOC inicial (%)', type: 'number', required: true, sensitive: false, default: 78 },
      {
        id: 'mode',
        label: 'Perfil de simulación',
        type: 'select',
        required: true,
        sensitive: false,
        default: 'cycle',
        options: [
          { value: 'cycle', label: 'Ciclo carga/descarga automático' },
          { value: 'charging', label: 'Cargando' },
          { value: 'discharging', label: 'Descargando' },
          { value: 'static', label: 'Estático' },
        ],
      },
      { id: 'simulate_fault', label: 'Simular alarma BMS activa', type: 'boolean', required: false, sensitive: false, default: false },
    ],
  },
}

function normalizeMacInput(raw: string): string {
  const clean = raw.trim().toUpperCase()
  if (/^[0-9A-F]{12}$/.test(clean)) {
    return clean.match(/.{1,2}/g)!.join(':')
  }
  return clean.replaceAll('-', ':')
}

function defaultConfigForProvider(meta: BatteryProviderMeta | undefined): Record<string, any> {
  const defaults: Record<string, any> = {}
  meta?.config_fields?.forEach((f) => {
    if (f.default !== undefined && f.default !== null) {
      defaults[f.id] = f.default
    } else if (f.type === 'boolean') {
      defaults[f.id] = false
    } else {
      defaults[f.id] = ''
    }
  })
  return defaults
}

export function BatteriesTab({
  batteries,
  devices,
  schema,
  onChange,
}: BatteriesTabProps) {
  const providersMap =
    schema?.battery_providers && Object.keys(schema.battery_providers).length > 0
      ? schema.battery_providers
      : FALLBACK_PROVIDERS
  const providerList = Object.values(providersMap)

  const [isCreating, setIsCreating] = useState(false)
  const [editingId, setEditingId] = useState<string | null>(null)

  const [formId, setFormId] = useState('')
  const [formName, setFormName] = useState('')
  const [formProvider, setFormProvider] = useState('ecoworthy_ble')
  const [formEnabled, setFormEnabled] = useState(true)
  const [formPollInterval, setFormPollInterval] = useState(30)
  const [formConfig, setFormConfig] = useState<Record<string, any>>({})
  const [formError, setFormError] = useState<string | null>(null)

  // BLE Scan inside modal
  const [scanning, setScanning] = useState(false)
  const [scanError, setScanError] = useState<string | null>(null)
  const [discovered, setDiscovered] = useState<DiscoveredBatteryDevice[]>([])

  const activeProviderMeta = providersMap[formProvider] || providerList[0]

  const openCreateModal = () => {
    const defaultPid = providersMap['ecoworthy_ble'] ? 'ecoworthy_ble' : providerList[0]?.id || 'mock'
    setFormId('')
    setFormName('')
    setFormProvider(defaultPid)
    setFormEnabled(true)
    setFormPollInterval(30)
    setFormConfig(defaultConfigForProvider(providersMap[defaultPid]))
    setFormError(null)
    setScanError(null)
    setDiscovered([])
    setIsCreating(true)
    setEditingId(null)
  }

  const openEditModal = (batId: string) => {
    const bat = batteries[batId]
    if (!bat) return
    const pid = bat.provider || 'ecoworthy_ble'
    setFormId(batId)
    setFormName(bat.name || batId)
    setFormProvider(pid)
    setFormEnabled(bat.enabled ?? true)
    setFormPollInterval(bat.poll_interval ?? 30)
    setFormConfig({
      ...defaultConfigForProvider(providersMap[pid]),
      ...(bat.config || {}),
    })
    setFormError(null)
    setScanError(null)
    setDiscovered([])
    setEditingId(batId)
    setIsCreating(false)
  }

  const handleProviderChange = (nextPid: string) => {
    setFormProvider(nextPid)
    setFormConfig(defaultConfigForProvider(providersMap[nextPid]))
    setScanError(null)
    setDiscovered([])
  }

  const handleFieldChange = (field: BatteryProviderField, rawVal: any) => {
    let val = rawVal
    if (field.type === 'number') {
      val = rawVal === '' ? '' : Number(rawVal)
    } else if (field.type === 'select' && field.options?.some((o) => typeof o.value === 'number')) {
      val = Number(rawVal)
    }
    setFormConfig((prev) => ({ ...prev, [field.id]: val }))
  }

  const handleBleScan = async () => {
    setScanning(true)
    setScanError(null)
    try {
      const results = await discoverBatteries(formProvider, 6.0)
      setDiscovered(results)
      if (results.length === 0) {
        setScanError('No se detectaron dispositivos Bluetooth cercanos. Verifica que la batería esté encendida y fuera de conexión con el móvil.')
      }
    } catch (e: any) {
      setScanError(e?.message || 'Error ejecutando escaneo Bluetooth.')
    } finally {
      setScanning(false)
    }
  }

  const handleSaveModal = (e: React.FormEvent) => {
    e.preventDefault()
    const cleanId = formId.trim()
    if (!cleanId) {
      setFormError('El identificador de la batería es obligatorio.')
      return
    }
    if (!/^[a-zA-Z0-9_-]+$/.test(cleanId)) {
      setFormError('El identificador solo puede contener letras, números, guiones y guiones bajos.')
      return
    }
    if (isCreating && batteries[cleanId]) {
      setFormError(`Ya existe una batería con el identificador '${cleanId}'.`)
      return
    }
    if (devices[cleanId]) {
      setFormError(`El identificador '${cleanId}' ya está en uso por un dispositivo. Elige un ID único.`)
      return
    }
    if (formPollInterval < 2) {
      setFormError('El intervalo de sondeo debe ser de al menos 2 segundos.')
      return
    }

    const cleanedConfig: Record<string, any> = {}
    for (const field of activeProviderMeta?.config_fields || []) {
      const raw = formConfig[field.id]
      if (field.required && (raw === '' || raw === null || raw === undefined)) {
        setFormError(`El campo '${field.label}' es obligatorio para el proveedor ${activeProviderMeta.name}.`)
        return
      }
      if (raw === '' || raw === null || raw === undefined) {
        continue
      }
      if (field.type === 'mac') {
        const normalized = normalizeMacInput(String(raw))
        if (!/^([0-9A-F]{2}:){5}[0-9A-F]{2}$/.test(normalized)) {
          setFormError(`Dirección MAC inválida: '${raw}'. Usa formato AA:BB:CC:DD:EE:FF o los 12 hexadecimales del QR.`)
          return
        }
        cleanedConfig[field.id] = normalized
      } else {
        cleanedConfig[field.id] = raw
      }
    }

    const updated = { ...batteries }
    if (!isCreating && editingId && editingId !== cleanId) {
      delete updated[editingId]
    }

    updated[cleanId] = {
      name: formName.trim() || cleanId,
      provider: formProvider,
      enabled: formEnabled,
      poll_interval: Number(formPollInterval) || 30,
      config: cleanedConfig,
    }

    onChange(updated)
    setIsCreating(false)
    setEditingId(null)
  }

  const handleDelete = (batId: string) => {
    if (confirm(`¿Eliminar el monitor de batería '${batId}'?`)) {
      const updated = { ...batteries }
      delete updated[batId]
      onChange(updated)
    }
  }

  const handleToggleEnabled = (batId: string) => {
    const bat = batteries[batId]
    if (!bat) return
    onChange({
      ...batteries,
      [batId]: { ...bat, enabled: !(bat.enabled ?? true) },
    })
  }

  return (
    <div className="space-y-6 animate-in fade-in duration-200">
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4 p-5 rounded-xl border border-border bg-surface-1">
        <div>
          <h3 className="text-base font-semibold text-foreground flex items-center gap-2">
            <BatteryCharging size={18} className="text-accent" />
            Monitorización de Baterías / BMS (`batteries`)
          </h3>
          <p className="text-xs text-muted-foreground mt-0.5">
            Configura múltiples bancos de baterías eligiendo el proveedor (Eco-Worthy/JBD BLE, HTTP/JSON o simulador Mock). Operación estrictamente en modo solo lectura.
          </p>
        </div>

        <button
          type="button"
          onClick={openCreateModal}
          className="flex items-center gap-1.5 px-3.5 py-2 rounded-lg text-xs font-mono font-medium bg-accent text-accent-foreground hover:bg-accent/90 transition-colors shadow-sm self-start sm:self-auto"
        >
          <Plus size={14} />
          <span>AÑADIR BATERÍA</span>
        </button>
      </div>

      {/* Batteries Grid */}
      <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-4">
        {Object.entries(batteries).map(([batId, bat]) => {
          const isEnabled = bat.enabled ?? true
          const pMeta = providersMap[bat.provider]
          const cfg = bat.config || {}
          const endpointSummary =
            cfg.mac_address || cfg.url || (bat.provider === 'mock' ? `${cfg.cell_count || 4}S · ${cfg.mode || 'cycle'}` : 'Configurado')

          return (
            <div
              key={batId}
              className={`p-5 rounded-xl border bg-surface-1 transition-all ${
                isEnabled ? 'border-border' : 'border-border/60 opacity-75'
              }`}
            >
              <div className="flex items-start justify-between gap-2">
                <div className="flex items-center gap-2.5 min-w-0">
                  <div className="p-2 rounded-lg border bg-emerald-500/10 border-emerald-500/30 text-emerald-400 shrink-0">
                    <BatteryCharging size={18} />
                  </div>
                  <div className="min-w-0">
                    <h4 className="font-mono font-bold text-sm text-foreground truncate">
                      {bat.name || batId}
                    </h4>
                    <div className="flex items-center gap-1.5 mt-0.5 flex-wrap">
                      <span className="text-[10px] font-mono text-muted-foreground">{batId}</span>
                      <span className="px-1.5 py-0.2 rounded text-[10px] font-mono border bg-surface-2 border-border text-accent">
                        {bat.provider}
                      </span>
                    </div>
                  </div>
                </div>

                <div className="flex items-center gap-1 shrink-0">
                  <button
                    type="button"
                    onClick={() => handleToggleEnabled(batId)}
                    className={`px-2 py-0.5 rounded text-[10px] font-mono border ${
                      isEnabled
                        ? 'bg-emerald-500/10 border-emerald-500/30 text-emerald-400'
                        : 'bg-surface-2 border-border text-muted-foreground'
                    }`}
                  >
                    {isEnabled ? 'ACTIVA' : 'PAUSADA'}
                  </button>
                  <button
                    type="button"
                    onClick={() => openEditModal(batId)}
                    className="p-1.5 rounded-lg text-muted-foreground hover:text-foreground hover:bg-surface-2"
                    title="Editar batería"
                  >
                    <Settings size={15} />
                  </button>
                  <button
                    type="button"
                    onClick={() => handleDelete(batId)}
                    className="p-1.5 rounded-lg text-muted-foreground hover:text-rose-400 hover:bg-surface-2"
                    title="Eliminar batería"
                  >
                    <Trash2 size={15} />
                  </button>
                </div>
              </div>

              <div className="mt-4 pt-3 border-t border-border/50 grid grid-cols-2 gap-y-2 text-xs font-mono">
                <div className="col-span-2">
                  <span className="text-muted-foreground text-[11px]">Origen / Conexión:</span>
                  <p className="text-foreground truncate" title={String(endpointSummary)}>
                    {String(endpointSummary)}
                  </p>
                </div>
                <div>
                  <span className="text-muted-foreground text-[11px]">Sondeo:</span>
                  <p className="text-foreground">{bat.poll_interval ?? 30}s</p>
                </div>
                <div>
                  <span className="text-muted-foreground text-[11px]">Transporte:</span>
                  <p className="text-foreground uppercase">{pMeta?.transport || '—'}</p>
                </div>
              </div>
            </div>
          )
        })}

        {Object.keys(batteries).length === 0 && (
          <div className="col-span-full py-12 flex flex-col items-center justify-center border border-dashed border-border rounded-xl text-muted-foreground">
            <BatteryCharging size={32} className="mb-2 text-muted-foreground/60" />
            <p className="font-sans font-medium text-foreground text-sm">
              No hay monitores de batería configurados
            </p>
            <p className="text-xs text-muted-foreground mt-0.5">
              Pulsa &quot;AÑADIR BATERÍA&quot; para conectar Eco-Worthy BLE, un endpoint HTTP/JSON o un simulador Mock.
            </p>
          </div>
        )}
      </div>

      {/* Add / Edit Battery Modal */}
      {(isCreating || editingId) && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 backdrop-blur-xs p-4">
          <div className="bg-surface-1 border border-border rounded-xl shadow-2xl w-full max-w-2xl max-h-[90vh] overflow-y-auto">
            <div className="flex items-center justify-between px-6 py-4 border-b border-border bg-surface-2/50">
              <h3 className="text-sm font-semibold text-foreground flex items-center gap-2">
                <BatteryCharging size={16} className="text-accent" />
                {isCreating ? 'Añadir Monitor de Batería' : `Editar Batería: ${editingId}`}
              </h3>
              <button
                type="button"
                onClick={() => {
                  setIsCreating(false)
                  setEditingId(null)
                }}
                className="p-1 rounded text-muted-foreground hover:text-foreground"
              >
                <X size={16} />
              </button>
            </div>

            <form onSubmit={handleSaveModal} className="p-6 space-y-4">
              {formError && (
                <div className="p-3 rounded-lg border border-rose-500/30 bg-rose-500/10 text-rose-300 text-xs">
                  {formError}
                </div>
              )}

              {/* ID & Display Name */}
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                <div className="space-y-1">
                  <label className="text-xs font-mono font-medium text-foreground">
                    Identificador (`battery_id`) *
                  </label>
                  <input
                    type="text"
                    value={formId}
                    onChange={(e) => setFormId(e.target.value)}
                    placeholder="ej. bateria_solar_01"
                    className="w-full px-3 py-1.5 text-xs font-mono rounded-lg border border-border bg-surface-2 text-foreground focus:outline-none focus:border-accent"
                    required
                  />
                </div>
                <div className="space-y-1">
                  <label className="text-xs font-mono font-medium text-foreground">
                    Nombre Descriptivo
                  </label>
                  <input
                    type="text"
                    value={formName}
                    onChange={(e) => setFormName(e.target.value)}
                    placeholder="ej. Eco-Worthy 12V 100Ah"
                    className="w-full px-3 py-1.5 text-xs font-mono rounded-lg border border-border bg-surface-2 text-foreground focus:outline-none focus:border-accent"
                  />
                </div>
              </div>

              {/* Provider Selector + Poll Interval */}
              <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
                <div className="sm:col-span-2 space-y-1">
                  <label className="text-xs font-mono font-medium text-foreground">
                    Proveedor / Sistema de Monitorización *
                  </label>
                  <select
                    value={formProvider}
                    onChange={(e) => handleProviderChange(e.target.value)}
                    className="w-full px-3 py-1.5 text-xs font-mono rounded-lg border border-border bg-surface-2 text-foreground focus:outline-none focus:border-accent"
                  >
                    {providerList.map((p) => (
                      <option key={p.id} value={p.id}>
                        {p.name}
                      </option>
                    ))}
                  </select>
                </div>

                <div className="space-y-1">
                  <label className="text-xs font-mono font-medium text-foreground">
                    Sondeo (segundos)
                  </label>
                  <input
                    type="number"
                    min={2}
                    max={3600}
                    value={formPollInterval}
                    onChange={(e) => setFormPollInterval(Number(e.target.value))}
                    className="w-full px-3 py-1.5 text-xs font-mono rounded-lg border border-border bg-surface-2 text-foreground"
                  />
                </div>
              </div>

              {activeProviderMeta && (
                <div className="p-3 rounded-lg border border-accent/25 bg-accent/5 text-[11px] text-muted-foreground flex items-start gap-2.5">
                  <ShieldCheck size={15} className="text-accent shrink-0 mt-0.5" />
                  <div className="space-y-1">
                    <p className="text-foreground font-medium">{activeProviderMeta.description}</p>
                    <p className="font-mono text-[10px]">
                      Modo de seguridad: Solo lectura · Transporte: {activeProviderMeta.transport.toUpperCase()}
                    </p>
                  </div>
                </div>
              )}

              {/* Built-in BLE Discovery Assistant when supported */}
              {activeProviderMeta?.capabilities?.supports_scan && (
                <div className="p-3 rounded-lg border border-border bg-surface-2/40 space-y-2.5">
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-xs font-mono font-semibold text-foreground flex items-center gap-1.5">
                      <BluetoothSearching size={14} className="text-accent" />
                      Asistente de Escaneo Bluetooth LE
                    </span>
                    <button
                      type="button"
                      onClick={handleBleScan}
                      disabled={scanning}
                      className="px-2.5 py-1 rounded text-[11px] font-mono bg-accent/15 border border-accent/40 text-accent hover:bg-accent/25 disabled:opacity-50 flex items-center gap-1.5"
                    >
                      {scanning ? (
                        <>
                          <Loader2 size={12} className="animate-spin" /> Escaneando…
                        </>
                      ) : (
                        <>
                          <Radio size={12} /> Escanear Bluetooth
                        </>
                      )}
                    </button>
                  </div>

                  {scanError && (
                    <p className="text-[11px] text-amber-300 font-mono">{scanError}</p>
                  )}

                  {discovered.length > 0 && (
                    <div className="max-h-40 overflow-y-auto space-y-1.5">
                      {discovered.map((d) => (
                        <button
                          key={d.address}
                          type="button"
                          onClick={() => {
                            setFormConfig((prev) => ({ ...prev, mac_address: d.address }))
                            if (!formName && d.name) setFormName(d.name)
                          }}
                          className={`w-full text-left p-2 rounded border text-[11px] font-mono flex items-center justify-between hover:border-accent transition-colors ${
                            formConfig.mac_address === d.address
                              ? 'border-accent bg-accent/10'
                              : d.is_known_vendor
                              ? 'border-emerald-500/40 bg-emerald-500/5'
                              : 'border-border bg-surface-1'
                          }`}
                        >
                          <div>
                            <strong className="text-foreground">{d.name || 'Sin nombre'}</strong>{' '}
                            <span className="text-muted-foreground">({d.address})</span>
                            {d.is_known_vendor && (
                              <span className="ml-1.5 px-1 rounded text-[9px] bg-emerald-500/20 text-emerald-300">
                                {d.vendor_hint || 'Eco-Worthy/JBD'}
                              </span>
                            )}
                          </div>
                          <span className="text-[10px] text-muted-foreground flex items-center gap-1">
                            {d.rssi != null ? `${d.rssi} dBm` : ''}
                            {formConfig.mac_address === d.address && <Check size={12} className="text-accent" />}
                          </span>
                        </button>
                      ))}
                    </div>
                  )}
                </div>
              )}

              {/* Dynamic Provider-Specific Config Fields */}
              <div className="p-4 rounded-lg border border-border bg-surface-2/30 space-y-3">
                <span className="text-xs font-mono font-semibold text-accent block">
                  PARÁMETROS DE {activeProviderMeta?.id.toUpperCase()}
                </span>

                <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                  {(activeProviderMeta?.config_fields || []).map((field) => {
                    const val = formConfig[field.id] ?? ''
                    const isSecret = field.sensitive || field.type === 'secret' || field.type === 'password'
                    return (
                      <div
                        key={field.id}
                        className={field.type === 'url' || field.type === 'mac' || field.type === 'boolean' ? 'sm:col-span-2 space-y-1' : 'space-y-1'}
                      >
                        {field.type === 'boolean' ? (
                          <label className="flex items-center justify-between p-2.5 rounded-lg border border-border bg-surface-1 cursor-pointer">
                            <div>
                              <span className="text-xs font-mono font-medium text-foreground block">
                                {field.label}
                              </span>
                              {field.description && (
                                <span className="text-[10px] text-muted-foreground">{field.description}</span>
                              )}
                            </div>
                            <input
                              type="checkbox"
                              checked={Boolean(val)}
                              onChange={(e) => handleFieldChange(field, e.target.checked)}
                              className="h-4 w-4 accent-accent rounded border-border"
                            />
                          </label>
                        ) : (
                          <>
                            <label className="text-xs font-mono font-medium text-foreground flex items-center gap-1">
                              {isSecret && <Lock size={11} className="text-accent" />}
                              <span>{field.label}</span>
                              {field.required && <span className="text-rose-400">*</span>}
                            </label>

                            {field.type === 'select' ? (
                              <select
                                value={String(val)}
                                onChange={(e) => handleFieldChange(field, e.target.value)}
                                className="w-full px-3 py-1.5 text-xs font-mono rounded-lg border border-border bg-surface-1 text-foreground focus:outline-none focus:border-accent"
                              >
                                {(field.options || []).map((opt) => (
                                  <option key={String(opt.value)} value={String(opt.value)}>
                                    {opt.label}
                                  </option>
                                ))}
                              </select>
                            ) : (
                              <input
                                type={field.type === 'number' ? 'number' : isSecret ? 'password' : 'text'}
                                value={val}
                                min={field.min ?? undefined}
                                max={field.max ?? undefined}
                                step={field.step ?? undefined}
                                placeholder={field.placeholder || ''}
                                onChange={(e) => handleFieldChange(field, e.target.value)}
                                className="w-full px-3 py-1.5 text-xs font-mono rounded-lg border border-border bg-surface-1 text-foreground focus:outline-none focus:border-accent"
                                required={field.required}
                              />
                            )}

                            {field.description && (
                              <p className="text-[10px] text-muted-foreground leading-snug">
                                {field.description}
                              </p>
                            )}
                          </>
                        )}
                      </div>
                    )
                  })}
                </div>
              </div>

              <div className="flex items-center justify-end gap-3 pt-4 border-t border-border">
                <button
                  type="button"
                  onClick={() => {
                    setIsCreating(false)
                    setEditingId(null)
                  }}
                  className="px-4 py-2 text-xs font-medium text-muted-foreground hover:text-foreground border border-border rounded-lg"
                >
                  Cancelar
                </button>
                <button
                  type="submit"
                  className="px-4 py-2 text-xs font-mono font-medium bg-accent text-accent-foreground rounded-lg hover:bg-accent/90 shadow-sm"
                >
                  Guardar Batería
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  )
}
