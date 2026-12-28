'use client'

import { useCallback, useEffect, useState } from 'react'
import Link from 'next/link'
import { useSearchParams } from 'next/navigation'
import {
  Activity,
  AlertTriangle,
  ArrowLeft,
  BatteryCharging,
  Cpu,
  Database,
  HardDrive,
  LineChart,
  RefreshCw,
  Search,
  Settings2,
  SlidersHorizontal,
} from 'lucide-react'
import {
  deleteHistoryRecords,
  exportHistoryFile,
  fetchBatteries,
  fetchDevices,
  fetchNodes,
  fetchStorageStats,
  type BatterySnapshot,
  type DeleteHistoryPayload,
  type DeleteHistoryResponse,
  type Device,
  type ExportHistoryParams,
  type HistoryTableCategory,
  type StorageStats,
  type TerraNode,
} from '@/lib/terranode-api'
import { ErrorBoundary } from '@/components/ErrorBoundary'
import { ToastNotification } from '@/components/dashboard/ToastNotification'
import { DataOperationsTab } from './DataOperationsTab'
import { DeletePreviewModal } from './DeletePreviewModal'
import { ReadingsAnalyticsTab } from './ReadingsAnalyticsTab'
import { ReadingsExplorerTab } from './ReadingsExplorerTab'

type StudioTab = 'explorer' | 'analytics' | 'operations'

const VALID_CATEGORIES = new Set<HistoryTableCategory>([
  'measurements',
  'batteries',
  'actuators',
  'nodes',
  'schedules',
  'events',
])

function formatBytes(bytes: number): string {
  if (!bytes || bytes <= 0) return '0 B'
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`
}

export default function ReadingsStudio() {
  const searchParams = useSearchParams()

  const paramTab = searchParams.get('tab')
  const paramCategory = searchParams.get('category') as HistoryTableCategory | null
  const paramDevice = searchParams.get('device') || undefined

  const [activeTab, setActiveTab] = useState<StudioTab>(
    paramTab === 'analytics' || paramTab === 'operations' ? paramTab : 'explorer'
  )

  const [explorerFocus, setExplorerFocus] = useState<{
    category: HistoryTableCategory
    device?: string
    fromTs?: number
    toTs?: number
  }>({
    category: paramCategory && VALID_CATEGORIES.has(paramCategory) ? paramCategory : 'measurements',
    device: paramDevice,
  })

  const [analyticsFocus, setAnalyticsFocus] = useState<{
    sensors?: string[]
    fromTs?: number
    toTs?: number
  }>({
    sensors: paramDevice ? [paramDevice] : undefined,
  })

  const [storageStats, setStorageStats] = useState<StorageStats | null>(null)
  const [devices, setDevices] = useState<Device[]>([])
  const [nodes, setNodes] = useState<TerraNode[]>([])
  const [batteries, setBatteries] = useState<BatterySnapshot[]>([])

  const [loading, setLoading] = useState(true)
  const [refreshing, setRefreshing] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [toast, setToast] = useState('')

  // Shared Delete Preview Modal state
  const [deleteModal, setDeleteModal] = useState<{
    open: boolean
    preview: DeleteHistoryResponse | null
    payload: DeleteHistoryPayload | null
    exportParams?: ExportHistoryParams
    title?: string
  }>({
    open: false,
    preview: null,
    payload: null,
  })
  const [executingDelete, setExecutingDelete] = useState(false)
  const [exportingBackupTable, setExportingBackupTable] = useState<string | null>(null)
  const [mutationCounter, setMutationCounter] = useState(0)

  const notify = useCallback((msg: string) => {
    setToast(msg)
  }, [])

  const loadMetadata = useCallback(async (isManual = false) => {
    if (isManual) setRefreshing(true)
    try {
      const [stats, devs, nds, bats] = await Promise.all([
        fetchStorageStats(),
        fetchDevices().catch(() => [] as Device[]),
        fetchNodes().catch(() => [] as TerraNode[]),
        fetchBatteries().catch(() => [] as BatterySnapshot[]),
      ])
      setStorageStats(stats)
      setDevices(Array.isArray(devs) ? devs : [])
      setNodes(Array.isArray(nds) ? nds : [])
      setBatteries(Array.isArray(bats) ? bats : [])
      setError(null)
    } catch (e: any) {
      setError(e?.message || 'No se pudo conectar con el servicio de almacenamiento histórico.')
    } finally {
      setLoading(false)
      if (isManual) setRefreshing(false)
    }
  }, [])

  useEffect(() => {
    loadMetadata(false)
  }, [loadMetadata])

  const handleDataMutated = useCallback(() => {
    setMutationCounter((c) => c + 1)
    loadMetadata(false)
  }, [loadMetadata])

  const handleOpenPreviewDelete = useCallback(
    (
      preview: DeleteHistoryResponse,
      payload: DeleteHistoryPayload,
      exportParams?: ExportHistoryParams,
      title?: string
    ) => {
      setDeleteModal({
        open: true,
        preview,
        payload,
        exportParams,
        title,
      })
    },
    []
  )

  const handleConfirmDelete = async () => {
    if (!deleteModal.payload) return
    setExecutingDelete(true)
    try {
      const res = await deleteHistoryRecords({
        ...deleteModal.payload,
        dry_run: false,
      })
      setDeleteModal({ open: false, preview: null, payload: null })
      notify(`Eliminados ${res.total_deleted.toLocaleString()} registro(s) correctamente.`)
      handleDataMutated()
    } catch (e: any) {
      notify(e?.message || 'Error ejecutando el borrado de registros.')
    } finally {
      setExecutingDelete(false)
    }
  }

  const handleExportBeforeDelete = async (table: HistoryTableCategory) => {
    setExportingBackupTable(table)
    try {
      const base = deleteModal.exportParams
      await exportHistoryFile({
        ...(base || { table }),
        table,
        format: 'csv',
      })
      notify(`Respaldo CSV de '${table}' descargado correctamente.`)
    } catch (e: any) {
      notify(e?.message || 'Error descargando el respaldo CSV.')
    } finally {
      setExportingBackupTable(null)
    }
  }

  const anomalyTotal =
    (storageStats?.anomaly_counts?.measurement_errors ?? 0) +
    (storageStats?.anomaly_counts?.battery_faults ?? 0)
  const orphanTotal =
    (storageStats?.anomaly_counts?.orphan_sensors ?? 0) +
    (storageStats?.anomaly_counts?.orphan_batteries ?? 0) +
    (storageStats?.anomaly_counts?.orphan_actuators ?? 0)

  return (
    <main className="min-h-screen bg-background text-foreground font-sans pb-16">
      {/* Topbar */}
      <header className="topbar">
        <div className="brand">
          <Link
            href="/"
            className="icon-button mr-1 hover:text-[var(--foreground)]"
            title="Volver al Dashboard principal"
            aria-label="Volver al Dashboard"
          >
            <ArrowLeft size={17} />
          </Link>
          <div className="brand-mark" aria-hidden="true">
            <Database size={18} />
          </div>
          <div>
            <p className="eyebrow">TELEMETRY LIFECYCLE / ADVANCED DATA STUDIO</p>
            <h1>
              TerraNode <span>Centro de Lecturas y Datos</span>
            </h1>
          </div>
        </div>

        <div className="header-actions">
          <Link
            href="/batteries"
            className="quiet-button text-xs font-mono hidden sm:flex items-center gap-1.5"
          >
            <BatteryCharging size={14} />
            Baterías
          </Link>
          <Link
            href="/system-manager"
            className="quiet-button text-xs font-mono hidden sm:flex items-center gap-1.5"
          >
            <Settings2 size={14} />
            System Manager
          </Link>
          <Link
            href="/firmware-studio"
            className="quiet-button text-xs font-mono hidden md:flex items-center gap-1.5"
          >
            <Cpu size={14} />
            Firmware
          </Link>
          <button
            type="button"
            className="icon-button"
            onClick={() => loadMetadata(true)}
            disabled={refreshing}
            title="Refrescar métricas de almacenamiento"
          >
            <RefreshCw size={17} className={refreshing ? 'animate-spin' : ''} />
          </button>
        </div>
      </header>

      <div className="shell pt-6 space-y-6">
        {error && (
          <div className="p-4 rounded-xl border border-rose-500/40 bg-rose-500/10 text-rose-300 text-xs font-mono flex items-center gap-2">
            <AlertTriangle size={16} />
            <span>{error}</span>
          </div>
        )}

        {/* Storage KPI Strip */}
        <div className="grid grid-cols-2 lg:grid-cols-5 gap-3 font-mono">
          <div className="p-4 rounded-xl border border-[var(--border)] bg-[var(--card)]">
            <span className="text-[10px] text-[var(--muted-foreground)] uppercase flex items-center gap-1.5">
              <HardDrive size={12} className="text-[var(--primary)]" />
              ALMACENAMIENTO SQLITE
            </span>
            <p className="text-2xl font-bold text-[var(--foreground)] mt-1">
              {loading && !storageStats ? '…' : formatBytes(storageStats?.disk?.total_bytes ?? 0)}
            </p>
            <span className="text-[10px] text-[var(--muted-foreground)]">
              {(storageStats?.total_records ?? 0).toLocaleString()} registros totales
            </span>
          </div>

          <div className="p-4 rounded-xl border border-[var(--border)] bg-[var(--card)]">
            <span className="text-[10px] text-[var(--muted-foreground)] uppercase flex items-center gap-1.5">
              <Activity size={12} className="text-[var(--accent)]" />
              LECTURAS DE SENSORES
            </span>
            <p className="text-2xl font-bold text-[var(--primary)] mt-1">
              {(storageStats?.tables?.measurements?.count ?? 0).toLocaleString()}
            </p>
            <span className="text-[10px] text-[var(--muted-foreground)]">
              {(storageStats?.sensors?.length ?? 0)} sensor(es) en histórico
            </span>
          </div>

          <div className="p-4 rounded-xl border border-[var(--border)] bg-[var(--card)]">
            <span className="text-[10px] text-[var(--muted-foreground)] uppercase flex items-center gap-1.5">
              <BatteryCharging size={12} className="text-emerald-400" />
              TELEMETRÍA BMS
            </span>
            <p className="text-2xl font-bold text-emerald-400 mt-1">
              {(storageStats?.tables?.batteries?.count ?? 0).toLocaleString()}
            </p>
            <span className="text-[10px] text-[var(--muted-foreground)]">
              {(storageStats?.batteries?.length ?? 0)} banco(s) registrados
            </span>
          </div>

          <div className="p-4 rounded-xl border border-[var(--border)] bg-[var(--card)]">
            <span className="text-[10px] text-[var(--muted-foreground)] uppercase">
              INGESTA ÚLTIMAS 24H
            </span>
            <p className="text-2xl font-bold text-[var(--accent)] mt-1">
              +{(storageStats?.last_24h_records ?? 0).toLocaleString()}
            </p>
            <span className="text-[10px] text-[var(--muted-foreground)]">
              Retención: {storageStats?.retention?.data_retention_days ?? 30}d (
              {storageStats?.retention?.db_auto_purge ? 'Auto' : 'Manual'})
            </span>
          </div>

          <div className="p-4 rounded-xl border border-[var(--border)] bg-[var(--card)] col-span-2 lg:col-span-1">
            <span className="text-[10px] text-[var(--muted-foreground)] uppercase">
              CALIDAD / HUÉRFANOS
            </span>
            <p
              className={`text-2xl font-bold mt-1 ${
                anomalyTotal > 0
                  ? 'text-rose-400'
                  : orphanTotal > 0
                  ? 'text-amber-400'
                  : 'text-emerald-400'
              }`}
            >
              {anomalyTotal.toLocaleString()} err · {orphanTotal} huérf.
            </p>
            <span className="text-[10px] text-[var(--muted-foreground)]">
              {anomalyTotal === 0 && orphanTotal === 0
                ? 'Series limpias y sincronizadas'
                : 'Revisar en Gestión y Limpieza'}
            </span>
          </div>
        </div>

        {/* Main Studio Tabs */}
        <div className="flex items-center gap-2 border-b border-[var(--border)] overflow-x-auto">
          {[
            {
              id: 'explorer' as StudioTab,
              label: 'Explorador y Búsqueda Avanzada',
              icon: Search,
            },
            {
              id: 'analytics' as StudioTab,
              label: 'Gráficas y Comparador Multi-Sensor',
              icon: LineChart,
            },
            {
              id: 'operations' as StudioTab,
              label: 'Gestión, Borrado de Periodos y Limpieza',
              icon: SlidersHorizontal,
            },
          ].map((tab) => {
            const Icon = tab.icon
            const isActive = activeTab === tab.id
            return (
              <button
                key={tab.id}
                type="button"
                onClick={() => setActiveTab(tab.id)}
                className={`flex items-center gap-2 px-4 py-2.5 text-xs font-mono border-b-2 transition-colors whitespace-nowrap ${
                  isActive
                    ? 'border-[var(--accent)] text-[var(--accent)] bg-[#0a1d24] font-bold'
                    : 'border-transparent text-[var(--muted-foreground)] hover:text-[var(--foreground)] hover:bg-white/[0.02]'
                }`}
              >
                <Icon size={14} />
                <span>{tab.label}</span>
              </button>
            )
          })}
        </div>

        {/* Active Tab View */}
        {activeTab === 'explorer' && (
          <ErrorBoundary fallbackTitle="Error en Explorador de Lecturas">
            <ReadingsExplorerTab
              key={`explorer-${mutationCounter}`}
              storageStats={storageStats}
              devices={devices}
              nodes={nodes}
              batteries={batteries}
              initialCategory={explorerFocus.category}
              initialDevice={explorerFocus.device}
              initialFromTs={explorerFocus.fromTs}
              initialToTs={explorerFocus.toTs}
              onNotify={notify}
              onDataMutated={handleDataMutated}
              onOpenPreviewDelete={handleOpenPreviewDelete}
              onInspectInChart={(sensorIds, fromTs, toTs) => {
                setAnalyticsFocus({
                  sensors: sensorIds.length ? sensorIds : undefined,
                  fromTs,
                  toTs,
                })
                setActiveTab('analytics')
              }}
            />
          </ErrorBoundary>
        )}

        {activeTab === 'analytics' && (
          <ErrorBoundary fallbackTitle="Error en Comparador Analítico">
            <ReadingsAnalyticsTab
              key={`analytics-${mutationCounter}`}
              storageStats={storageStats}
              devices={devices}
              initialSensors={analyticsFocus.sensors}
              initialFromTs={analyticsFocus.fromTs}
              initialToTs={analyticsFocus.toTs}
              onNotify={notify}
              onJumpToExplorer={(sensors, fromTs, toTs) => {
                setExplorerFocus({
                  category: 'measurements',
                  device: sensors[0],
                  fromTs,
                  toTs,
                })
                setActiveTab('explorer')
              }}
              onOpenPreviewDelete={handleOpenPreviewDelete}
            />
          </ErrorBoundary>
        )}

        {activeTab === 'operations' && (
          <ErrorBoundary fallbackTitle="Error en Panel de Operaciones de Datos">
            <DataOperationsTab
              storageStats={storageStats}
              devices={devices}
              batteries={batteries}
              onNotify={notify}
              onDataMutated={handleDataMutated}
              onOpenPreviewDelete={handleOpenPreviewDelete}
            />
          </ErrorBoundary>
        )}
      </div>

      {/* Shared Dry-Run Preview & Confirmation Modal */}
      <DeletePreviewModal
        open={deleteModal.open}
        preview={deleteModal.preview}
        title={deleteModal.title}
        executing={executingDelete}
        exportingTable={exportingBackupTable}
        onClose={() => {
          if (!executingDelete) {
            setDeleteModal({ open: false, preview: null, payload: null })
          }
        }}
        onConfirmDelete={handleConfirmDelete}
        onExportBackup={handleExportBeforeDelete}
      />

      <ToastNotification message={toast} onClose={() => setToast('')} />
    </main>
  )
}
