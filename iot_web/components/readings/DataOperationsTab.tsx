'use client'

import { useState } from 'react'
import {
  AlertTriangle,
  ArchiveRestore,
  ArrowRightLeft,
  CalendarX2,
  CheckCircle2,
  Database,
  HardDrive,
  Loader2,
  Minimize2,
  ShieldCheck,
  Sparkles,
  Trash2,
} from 'lucide-react'
import {
  compactHistoryRecords,
  deleteHistoryRecords,
  purgeHistoryRecords,
  renameHistoryEntity,
  runSqliteMaintenance,
  type BatterySnapshot,
  type CompactHistoryResponse,
  type DeleteHistoryPayload,
  type DeleteHistoryResponse,
  type Device,
  type ExportHistoryParams,
  type HistoryTableCategory,
  type RenameEntityResponse,
  type StorageStats,
} from '@/lib/terranode-api'
import { TABLE_LABELS_ES } from './DeletePreviewModal'

const ALL_TABLES: HistoryTableCategory[] = [
  'measurements',
  'batteries',
  'actuators',
  'schedules',
  'nodes',
  'events',
]

function formatBytes(bytes: number): string {
  if (!bytes || bytes <= 0) return '0 B'
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`
}

function parseLocalDatetimeInput(val: string): number | undefined {
  if (!val) return undefined
  const ms = new Date(val).getTime()
  return Number.isFinite(ms) ? ms / 1000 : undefined
}

function toLocalDatetimeInputValue(unixSec: number): string {
  const d = new Date(unixSec * 1000)
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`
}

interface DataOperationsTabProps {
  storageStats: StorageStats | null
  devices: Device[]
  batteries: BatterySnapshot[]
  onNotify: (msg: string) => void
  onDataMutated: () => void
  onOpenPreviewDelete: (
    preview: DeleteHistoryResponse,
    payload: DeleteHistoryPayload,
    exportHelperParams?: ExportHistoryParams,
    title?: string
  ) => void
}

export function DataOperationsTab({
  storageStats,
  devices,
  batteries,
  onNotify,
  onDataMutated,
  onOpenPreviewDelete,
}: DataOperationsTabProps) {
  // 1. Period & Criteria Deletion Wizard State
  const [delTables, setDelTables] = useState<HistoryTableCategory[]>(['measurements'])
  const [delFromInput, setDelFromInput] = useState('')
  const [delToInput, setDelToInput] = useState('')
  const [delEntityInput, setDelEntityInput] = useState('')
  const [delOnlyErrors, setDelOnlyErrors] = useState(false)
  const [delMinVal, setDelMinVal] = useState('')
  const [delMaxVal, setDelMaxVal] = useState('')
  const [delOutsideRange, setDelOutsideRange] = useState(true)
  const [busyDelPreview, setBusyDelPreview] = useState(false)

  // 2. Rename / Migrate Orphan ID State
  const [renameTable, setRenameTable] = useState<
    'measurements' | 'batteries' | 'actuators' | 'schedules' | 'nodes'
  >('measurements')
  const [oldId, setOldId] = useState('')
  const [newId, setNewId] = useState('')
  const [renamePreview, setRenamePreview] = useState<RenameEntityResponse | null>(null)
  const [busyRename, setBusyRename] = useState(false)

  // 3. Compaction / Downsampling State
  const [compactTable, setCompactTable] = useState<'measurements' | 'batteries'>('measurements')
  const [compactDays, setCompactDays] = useState<number>(14)
  const [compactBucket, setCompactBucket] = useState<number>(900)
  const [compactEntityInput, setCompactEntityInput] = useState('')
  const [compactPreview, setCompactPreview] = useState<CompactHistoryResponse | null>(null)
  const [busyCompact, setBusyCompact] = useState(false)

  // 4. Retention & SQLite Maintenance State
  const [retentionDays, setRetentionDays] = useState<number>(
    storageStats?.retention?.data_retention_days || 30
  )
  const [busyMaint, setBusyMaint] = useState<string>('')

  const toggleDelTable = (t: HistoryTableCategory) => {
    setDelTables((prev) =>
      prev.includes(t) ? prev.filter((x) => x !== t) : [...prev, t]
    )
  }

  const applyQuickPeriod = (kind: 'last_1h' | 'today' | 'yesterday') => {
    const now = new Date()
    if (kind === 'last_1h') {
      const end = Math.floor(now.getTime() / 1000)
      setDelFromInput(toLocalDatetimeInputValue(end - 3600))
      setDelToInput(toLocalDatetimeInputValue(end))
    } else if (kind === 'today') {
      const start = new Date(now.getFullYear(), now.getMonth(), now.getDate(), 0, 0, 0)
      setDelFromInput(toLocalDatetimeInputValue(Math.floor(start.getTime() / 1000)))
      setDelToInput(toLocalDatetimeInputValue(Math.floor(now.getTime() / 1000)))
    } else if (kind === 'yesterday') {
      const start = new Date(now.getFullYear(), now.getMonth(), now.getDate() - 1, 0, 0, 0)
      const end = new Date(now.getFullYear(), now.getMonth(), now.getDate() - 1, 23, 59, 59)
      setDelFromInput(toLocalDatetimeInputValue(Math.floor(start.getTime() / 1000)))
      setDelToInput(toLocalDatetimeInputValue(Math.floor(end.getTime() / 1000)))
    }
  }

  const handleWizardDeletePreview = async () => {
    if (delTables.length === 0) {
      onNotify('Selecciona al menos una categoría histórica.')
      return
    }
    setBusyDelPreview(true)
    try {
      const entities = delEntityInput
        .split(',')
        .map((s) => s.trim())
        .filter(Boolean)
      const minV = delMinVal.trim() !== '' ? Number(delMinVal) : undefined
      const maxV = delMaxVal.trim() !== '' ? Number(delMaxVal) : undefined
      const fromTs = parseLocalDatetimeInput(delFromInput)
      const toTs = parseLocalDatetimeInput(delToInput)

      const payload: DeleteHistoryPayload = {
        tables: delTables,
        from_ts: fromTs,
        to_ts: toTs,
        device_ids: entities.length ? entities : undefined,
        only_errors: delOnlyErrors || undefined,
        min_value: Number.isFinite(minV) ? minV : undefined,
        max_value: Number.isFinite(maxV) ? maxV : undefined,
        outside_range:
          Number.isFinite(minV) || Number.isFinite(maxV) ? delOutsideRange : undefined,
        dry_run: true,
      }

      const preview = await deleteHistoryRecords(payload)
      onOpenPreviewDelete(
        preview,
        payload,
        {
          table: delTables[0],
          format: 'csv',
          fromTs,
          toTs,
          deviceIds: entities.length ? entities : undefined,
          onlyErrors: delOnlyErrors || undefined,
          minValue: Number.isFinite(minV) ? minV : undefined,
          maxValue: Number.isFinite(maxV) ? maxV : undefined,
          outsideRange: delOutsideRange || undefined,
        },
        'Borrado Selectivo por Periodo y Criterios'
      )
    } catch (e: any) {
      onNotify(e?.message || 'Revisa los criterios del asistente de borrado.')
    } finally {
      setBusyDelPreview(false)
    }
  }

  const handleQuickEntityClean = async (
    table: HistoryTableCategory,
    entityId: string,
    onlyErrorsFlag: boolean
  ) => {
    setBusyDelPreview(true)
    try {
      const payload: DeleteHistoryPayload = {
        table,
        device_ids: table !== 'batteries' && table !== 'nodes' ? [entityId] : undefined,
        battery_ids: table === 'batteries' ? [entityId] : undefined,
        node_ids: table === 'nodes' ? [entityId] : undefined,
        only_errors: onlyErrorsFlag || undefined,
        dry_run: true,
      }
      const preview = await deleteHistoryRecords(payload)
      onOpenPreviewDelete(
        preview,
        payload,
        {
          table,
          format: 'csv',
          deviceIds: payload.device_ids,
          batteryIds: payload.battery_ids,
          nodeIds: payload.node_ids,
          onlyErrors: onlyErrorsFlag || undefined,
        },
        onlyErrorsFlag
          ? `Limpiar lecturas erróneas de '${entityId}'`
          : `Purgar todos los registros de '${entityId}'`
      )
    } catch (e: any) {
      onNotify(e?.message || 'No se pudo previsualizar la limpieza.')
    } finally {
      setBusyDelPreview(false)
    }
  }

  const handleRenameAction = async (dryRun: boolean) => {
    if (!oldId.trim() || !newId.trim()) {
      onNotify('Indica tanto el identificador origen como el nuevo identificador.')
      return
    }
    setBusyRename(true)
    try {
      const res = await renameHistoryEntity({
        table: renameTable,
        old_id: oldId.trim(),
        new_id: newId.trim(),
        dry_run: dryRun,
      })
      setRenamePreview(res)
      if (!dryRun) {
        onNotify(
          `Migrados ${res.updated_count.toLocaleString()} registros de '${res.old_id}' → '${res.new_id}'.`
        )
        setOldId('')
        setRenamePreview(null)
        onDataMutated()
      }
    } catch (e: any) {
      onNotify(e?.message || 'Error en la operación de renombrado.')
    } finally {
      setBusyRename(false)
    }
  }

  const handleCompactAction = async (dryRun: boolean) => {
    setBusyCompact(true)
    try {
      const entIds = compactEntityInput
        .split(',')
        .map((s) => s.trim())
        .filter(Boolean)
      const res = await compactHistoryRecords({
        table: compactTable,
        older_than_days: compactDays,
        bucket_seconds: compactBucket,
        entity_ids: entIds.length ? entIds : undefined,
        dry_run: dryRun,
      })
      setCompactPreview(res)
      if (!dryRun) {
        onNotify(
          `Compactación completada: ${res.rows_saved.toLocaleString()} filas consolidadas en '${res.table}'.`
        )
        onDataMutated()
      }
    } catch (e: any) {
      onNotify(e?.message || 'Error durante la compactación histórica.')
    } finally {
      setBusyCompact(false)
    }
  }

  const handleRetentionPurge = async () => {
    setBusyMaint('purge')
    try {
      const cutoffTs = Math.floor(Date.now() / 1000 - retentionDays * 86400)
      const payload: DeleteHistoryPayload = {
        tables: ALL_TABLES,
        to_ts: cutoffTs,
        dry_run: true,
      }
      const preview = await deleteHistoryRecords(payload)
      onOpenPreviewDelete(
        preview,
        payload,
        undefined,
        `Purgar registros con antigüedad mayor a ${retentionDays} días`
      )
    } catch (e: any) {
      onNotify(e?.message || 'Error al previsualizar purga de retención.')
    } finally {
      setBusyMaint('')
    }
  }

  const handleMaintenance = async (action: 'checkpoint' | 'vacuum') => {
    setBusyMaint(action)
    try {
      const res = await runSqliteMaintenance(action)
      const savedTxt =
        res.reclaimed_bytes > 0
          ? ` (${formatBytes(res.reclaimed_bytes)} liberados en disco)`
          : ''
      onNotify(`${res.message}${savedTxt}`)
      onDataMutated()
    } catch (e: any) {
      onNotify(e?.message || 'Error ejecutando mantenimiento SQLite.')
    } finally {
      setBusyMaint('')
    }
  }

  const allInventoryRows = [
    ...(storageStats?.sensors || []).map((s) => ({
      table: 'measurements' as HistoryTableCategory,
      badge: 'SENSOR',
      id: s.id,
      count: s.count,
      errors: s.error_count,
      isOrphan: s.is_orphan,
      firstTs: s.first_timestamp,
      lastTs: s.last_timestamp,
    })),
    ...(storageStats?.batteries || []).map((b) => ({
      table: 'batteries' as HistoryTableCategory,
      badge: 'BMS',
      id: b.id,
      count: b.count,
      errors: b.fault_count,
      isOrphan: b.is_orphan,
      firstTs: b.first_timestamp,
      lastTs: b.last_timestamp,
    })),
    ...(storageStats?.actuators || []).map((a) => ({
      table: 'actuators' as HistoryTableCategory,
      badge: 'ACTUADOR',
      id: a.id,
      count: a.count,
      errors: 0,
      isOrphan: a.is_orphan,
      firstTs: a.first_timestamp,
      lastTs: a.last_timestamp,
    })),
  ]

  return (
    <div className="grid grid-cols-1 xl:grid-cols-2 gap-5">
      {/* CARD 1: Period & Criteria Deletion Wizard */}
      <section className="rounded-xl border border-[var(--border)] bg-[var(--card)] p-5 space-y-4">
        <div className="flex items-start gap-3 border-b border-[var(--border)] pb-3.5">
          <div className="p-2.5 rounded-lg bg-rose-500/10 border border-rose-500/30 text-rose-400">
            <CalendarX2 size={18} />
          </div>
          <div>
            <p className="eyebrow text-[10px]">OPERACIÓN 1 / BORRADO QUIRÚRGICO CON DRY-RUN</p>
            <h3 className="text-sm font-bold text-[var(--foreground)] mt-0.5">
              Borrar Periodos de Datos o Anomalías
            </h3>
            <p className="text-xs text-[var(--muted-foreground)] mt-0.5">
              Elimina ventanas de mantenimiento, días de pruebas o picos corruptos en una o varias categorías con vista previa y opción de respaldo CSV previo.
            </p>
          </div>
        </div>

        {/* Target Tables */}
        <div className="space-y-1.5 font-mono text-xs">
          <div className="flex items-center justify-between text-[10px] text-[var(--muted-foreground)]">
            <span>CATEGORÍAS INCLUIDAS EN EL BORRADO:</span>
            <button
              type="button"
              onClick={() =>
                setDelTables(delTables.length === ALL_TABLES.length ? ['measurements'] : [...ALL_TABLES])
              }
              className="text-[var(--accent)] hover:underline"
            >
              {delTables.length === ALL_TABLES.length ? 'Solo sensores' : 'Seleccionar las 6 tablas'}
            </button>
          </div>
          <div className="flex flex-wrap gap-1.5">
            {ALL_TABLES.map((tbl) => {
              const active = delTables.includes(tbl)
              return (
                <button
                  key={tbl}
                  type="button"
                  onClick={() => toggleDelTable(tbl)}
                  className={`px-2.5 py-1 rounded-md border text-[11px] transition-colors ${
                    active
                      ? 'bg-rose-500/15 border-rose-500/50 text-rose-200 font-bold'
                      : 'bg-[#061014] border-[var(--border)] text-[var(--muted-foreground)] hover:text-[var(--foreground)]'
                  }`}
                >
                  {TABLE_LABELS_ES[tbl]}
                </button>
              )
            })}
          </div>
        </div>

        {/* Period Picker + Helpers */}
        <div className="space-y-2 font-mono text-xs">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="text-[10px] text-[var(--muted-foreground)]">PERIODO TEMPORAL (OPCIONAL):</span>
            <div className="flex gap-1.5 text-[10px]">
              <button
                type="button"
                onClick={() => applyQuickPeriod('last_1h')}
                className="px-2 py-0.5 rounded bg-[#061014] border border-[var(--border)] hover:border-[var(--accent)]"
              >
                Última 1h
              </button>
              <button
                type="button"
                onClick={() => applyQuickPeriod('today')}
                className="px-2 py-0.5 rounded bg-[#061014] border border-[var(--border)] hover:border-[var(--accent)]"
              >
                Hoy
              </button>
              <button
                type="button"
                onClick={() => applyQuickPeriod('yesterday')}
                className="px-2 py-0.5 rounded bg-[#061014] border border-[var(--border)] hover:border-[var(--accent)]"
              >
                Ayer completo
              </button>
              {(delFromInput || delToInput) && (
                <button
                  type="button"
                  onClick={() => {
                    setDelFromInput('')
                    setDelToInput('')
                  }}
                  className="px-2 py-0.5 rounded text-[var(--muted-foreground)] hover:text-[var(--foreground)]"
                >
                  Limpiar fechas
                </button>
              )}
            </div>
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
            <label className="space-y-1">
              <span className="text-[10px] text-[var(--muted-foreground)]">DESDE</span>
              <input
                type="datetime-local"
                value={delFromInput}
                onChange={(e) => setDelFromInput(e.target.value)}
                className="w-full px-2.5 py-1.5 rounded bg-[#061014] border border-[var(--border)] text-[var(--foreground)]"
              />
            </label>
            <label className="space-y-1">
              <span className="text-[10px] text-[var(--muted-foreground)]">HASTA</span>
              <input
                type="datetime-local"
                value={delToInput}
                onChange={(e) => setDelToInput(e.target.value)}
                className="w-full px-2.5 py-1.5 rounded bg-[#061014] border border-[var(--border)] text-[var(--foreground)]"
              />
            </label>
          </div>
        </div>

        {/* Entity & Value Filters */}
        <div className="grid grid-cols-1 sm:grid-cols-3 gap-3 font-mono text-xs">
          <label className="space-y-1 sm:col-span-3">
            <span className="text-[10px] text-[var(--muted-foreground)]">
              DISPOSITIVOS / BATERÍAS ESPECÍFICAS (SEPARADOS POR COMA, VACÍO = TODOS)
            </span>
            <input
              type="text"
              placeholder="ej. soil_01, ldr_01"
              value={delEntityInput}
              onChange={(e) => setDelEntityInput(e.target.value)}
              className="w-full px-3 py-1.5 rounded bg-[#061014] border border-[var(--border)] text-[var(--foreground)]"
            />
          </label>

          {delTables.every((t) => t === 'measurements' || t === 'batteries') && (
            <>
              <label className="space-y-1">
                <span className="text-[10px] text-[var(--muted-foreground)]">UMBRAL MÍN</span>
                <input
                  type="number"
                  step="any"
                  placeholder="Opcional"
                  value={delMinVal}
                  onChange={(e) => setDelMinVal(e.target.value)}
                  className="w-full px-2.5 py-1.5 rounded bg-[#061014] border border-[var(--border)] text-[var(--foreground)]"
                />
              </label>
              <label className="space-y-1">
                <span className="text-[10px] text-[var(--muted-foreground)]">UMBRAL MÁX</span>
                <input
                  type="number"
                  step="any"
                  placeholder="Opcional"
                  value={delMaxVal}
                  onChange={(e) => setDelMaxVal(e.target.value)}
                  className="w-full px-2.5 py-1.5 rounded bg-[#061014] border border-[var(--border)] text-[var(--foreground)]"
                />
              </label>
              <label className="space-y-1">
                <span className="text-[10px] text-[var(--muted-foreground)]">MODO UMBRAL</span>
                <select
                  value={delOutsideRange ? 'outside' : 'inside'}
                  onChange={(e) => setDelOutsideRange(e.target.value === 'outside')}
                  className="w-full px-2 py-1.5 rounded bg-[#061014] border border-[var(--border)] text-[var(--foreground)]"
                >
                  <option value="outside">Fuera de [Mín, Máx]</option>
                  <option value="inside">Dentro de [Mín, Máx]</option>
                </select>
              </label>
            </>
          )}
        </div>

        <div className="flex flex-wrap items-center justify-between gap-3 pt-2 border-t border-[var(--border)]/60">
          <label className="flex items-center gap-2 text-xs font-mono text-[var(--foreground)] cursor-pointer">
            <input
              type="checkbox"
              checked={delOnlyErrors}
              onChange={(e) => setDelOnlyErrors(e.target.checked)}
              className="accent-rose-500"
            />
            <span>Borrar únicamente lecturas con ERROR, NULL o alarma BMS</span>
          </label>

          <button
            type="button"
            onClick={handleWizardDeletePreview}
            disabled={busyDelPreview}
            className="danger-button px-4 py-2 text-xs font-bold"
          >
            {busyDelPreview ? (
              <Loader2 size={14} className="animate-spin" />
            ) : (
              <Trash2 size={14} />
            )}
            Calcular Impacto (Dry-Run)…
          </button>
        </div>
      </section>

      {/* CARD 2: Historical Compaction / Downsampling */}
      <section className="rounded-xl border border-[var(--border)] bg-[var(--card)] p-5 space-y-4">
        <div className="flex items-start gap-3 border-b border-[var(--border)] pb-3.5">
          <div className="p-2.5 rounded-lg bg-[var(--accent)]/10 border border-[var(--accent)]/30 text-[var(--accent)]">
            <Minimize2 size={18} />
          </div>
          <div>
            <p className="eyebrow text-[10px]">OPERACIÓN 2 / OPTIMIZACIÓN DE SERIES TEMPORALES</p>
            <h3 className="text-sm font-bold text-[var(--foreground)] mt-0.5">
              Compactación Histórica (Downsampling In-Place)
            </h3>
            <p className="text-xs text-[var(--muted-foreground)] mt-0.5">
              Consolida lecturas antiguas de alta frecuencia (ej. cada 5s) en su promedio por intervalo para ahorrar &gt;90% de tarjeta microSD conservando la tendencia histórica y las alarmas.
            </p>
          </div>
        </div>

        <div className="grid grid-cols-1 sm:grid-cols-3 gap-3 font-mono text-xs">
          <label className="space-y-1">
            <span className="text-[10px] text-[var(--muted-foreground)]">TABLA A COMPACTAR</span>
            <select
              value={compactTable}
              onChange={(e) => {
                setCompactTable(e.target.value as 'measurements' | 'batteries')
                setCompactPreview(null)
              }}
              className="w-full px-2.5 py-1.5 rounded bg-[#061014] border border-[var(--border)] text-[var(--foreground)]"
            >
              <option value="measurements">Sensores (measurements)</option>
              <option value="batteries">Baterías BMS (batteries)</option>
            </select>
          </label>

          <label className="space-y-1">
            <span className="text-[10px] text-[var(--muted-foreground)]">ANTIGÜEDAD MÍNIMA</span>
            <select
              value={compactDays}
              onChange={(e) => {
                setCompactDays(Number(e.target.value))
                setCompactPreview(null)
              }}
              className="w-full px-2.5 py-1.5 rounded bg-[#061014] border border-[var(--border)] text-[var(--foreground)]"
            >
              <option value={1}>Más de 1 día</option>
              <option value={7}>Más de 7 días</option>
              <option value={14}>Más de 14 días</option>
              <option value={30}>Más de 30 días</option>
              <option value={90}>Más de 90 días</option>
            </select>
          </label>

          <label className="space-y-1">
            <span className="text-[10px] text-[var(--muted-foreground)]">INTERVALO DESTINO</span>
            <select
              value={compactBucket}
              onChange={(e) => {
                setCompactBucket(Number(e.target.value))
                setCompactPreview(null)
              }}
              className="w-full px-2.5 py-1.5 rounded bg-[#061014] border border-[var(--border)] text-[var(--foreground)]"
            >
              <option value={300}>5 minutos (300s)</option>
              <option value={900}>15 minutos (900s)</option>
              <option value={1800}>30 minutos (1800s)</option>
              <option value={3600}>1 hora (3600s)</option>
              <option value={21600}>6 horas (21600s)</option>
            </select>
          </label>

          <label className="space-y-1 sm:col-span-3">
            <span className="text-[10px] text-[var(--muted-foreground)]">
              FILTRAR IDs ESPECÍFICOS (OPCIONAL, VACÍO = TODOS)
            </span>
            <input
              type="text"
              placeholder="ej. ldr_01, soil_01"
              value={compactEntityInput}
              onChange={(e) => {
                setCompactEntityInput(e.target.value)
                setCompactPreview(null)
              }}
              className="w-full px-3 py-1.5 rounded bg-[#061014] border border-[var(--border)] text-[var(--foreground)]"
            />
          </label>
        </div>

        {compactPreview && (
          <div className="p-3.5 rounded-lg border border-[var(--accent)]/40 bg-[#081a20] font-mono text-xs space-y-1">
            <p className="text-[var(--foreground)]">
              Filas previas: <strong>{compactPreview.rows_before.toLocaleString()}</strong> → Filas consolidadas:{' '}
              <strong className="text-[var(--accent)]">{compactPreview.rows_after.toLocaleString()}</strong>
            </p>
            <p className="text-emerald-400 font-bold">
              Ahorro neto: {compactPreview.rows_saved.toLocaleString()} filas eliminadas (
              {compactPreview.rows_before > 0
                ? `${((compactPreview.rows_saved / compactPreview.rows_before) * 100).toFixed(1)}%`
                : '0%'}
              )
            </p>
          </div>
        )}

        <div className="flex flex-wrap items-center justify-end gap-2.5 pt-2 border-t border-[var(--border)]/60">
          <button
            type="button"
            disabled={busyCompact}
            onClick={() => handleCompactAction(true)}
            className="quiet-button px-3.5 py-2 text-xs"
          >
            {busyCompact ? <Loader2 size={14} className="animate-spin" /> : <Sparkles size={14} />}
            Simular Ahorro (Dry-Run)
          </button>

          {compactPreview && compactPreview.rows_saved > 0 && compactPreview.dry_run && (
            <button
              type="button"
              disabled={busyCompact}
              onClick={() => handleCompactAction(false)}
              className="flex items-center gap-1.5 px-4 py-2 rounded text-xs font-mono font-bold bg-[var(--accent)] text-[#071014] hover:opacity-90"
            >
              <CheckCircle2 size={14} />
              Aplicar Compactación ({compactPreview.rows_saved.toLocaleString()} filas)
            </button>
          )}
        </div>
      </section>

      {/* CARD 3: Orphan Entities & ID Migration */}
      <section className="rounded-xl border border-[var(--border)] bg-[var(--card)] p-5 space-y-4">
        <div className="flex items-start gap-3 border-b border-[var(--border)] pb-3.5">
          <div className="p-2.5 rounded-lg bg-amber-500/10 border border-amber-500/30 text-amber-400">
            <ArrowRightLeft size={18} />
          </div>
          <div>
            <p className="eyebrow text-[10px]">OPERACIÓN 3 / CALIDAD DE DATOS Y SENSORES HUÉRFANOS</p>
            <h3 className="text-sm font-bold text-[var(--foreground)] mt-0.5">
              Inventario por Entidad y Migración de Identificadores
            </h3>
            <p className="text-xs text-[var(--muted-foreground)] mt-0.5">
              Detecta IDs que quedaron en SQLite tras editar `system.yaml` para purgarlos o reasignar sus lecturas al nuevo ID del dispositivo.
            </p>
          </div>
        </div>

        {/* Entity Inventory List */}
        <div className="max-h-56 overflow-y-auto rounded-lg border border-[var(--border)] bg-[#061014] divide-y divide-[var(--border)]/60 font-mono text-xs">
          {allInventoryRows.length === 0 ? (
            <div className="p-4 text-center text-[var(--muted-foreground)]">
              Todavía no hay series registradas en la base de datos.
            </div>
          ) : (
            allInventoryRows.map((row) => (
              <div
                key={`${row.table}-${row.id}`}
                className="p-2.5 px-3 flex flex-wrap items-center justify-between gap-2"
              >
                <div className="flex items-center gap-2 min-w-0">
                  <span className="px-1.5 py-0.5 rounded text-[9px] bg-[#0d2027] border border-[var(--border)] text-[var(--muted-foreground)]">
                    {row.badge}
                  </span>
                  <strong className="text-[var(--foreground)] truncate">{row.id}</strong>
                  {row.isOrphan && (
                    <span className="px-1.5 py-0.5 rounded text-[9px] bg-amber-500/20 text-amber-300 border border-amber-500/40">
                      HUÉRFANO
                    </span>
                  )}
                  <span className="text-[11px] text-[var(--muted-foreground)]">
                    ({row.count.toLocaleString()} filas)
                  </span>
                </div>

                <div className="flex items-center gap-1.5">
                  {row.errors > 0 && (
                    <button
                      type="button"
                      onClick={() => handleQuickEntityClean(row.table, row.id, true)}
                      className="px-2 py-0.5 rounded text-[10px] bg-rose-500/15 border border-rose-500/35 text-rose-300 hover:bg-rose-500/25"
                      title="Previsualizar borrado únicamente de lecturas fallidas"
                    >
                      Limpiar {row.errors} err.
                    </button>
                  )}
                  <button
                    type="button"
                    onClick={() => {
                      setRenameTable(row.table as any)
                      setOldId(row.id)
                      setRenamePreview(null)
                    }}
                    className="px-2 py-0.5 rounded text-[10px] bg-[#0d2027] border border-[var(--border)] text-[var(--accent)] hover:border-[var(--accent)]"
                  >
                    Migrar ID
                  </button>
                  {row.isOrphan && (
                    <button
                      type="button"
                      onClick={() => handleQuickEntityClean(row.table, row.id, false)}
                      className="px-2 py-0.5 rounded text-[10px] bg-amber-500/15 border border-amber-500/40 text-amber-300 hover:bg-amber-500/25"
                    >
                      Purgar
                    </button>
                  )}
                </div>
              </div>
            ))
          )}
        </div>

        {/* Rename Form */}
        <div className="p-3.5 rounded-lg border border-[var(--border)] bg-[#061014] space-y-3 font-mono text-xs">
          <p className="text-[10px] text-[var(--muted-foreground)] uppercase">
            REASIGNAR HISTORIAL DE UN IDENTIFICADOR ANTIGUO A UNO NUEVO:
          </p>
          <div className="grid grid-cols-1 sm:grid-cols-3 gap-2.5">
            <select
              value={renameTable}
              onChange={(e) => {
                setRenameTable(e.target.value as any)
                setRenamePreview(null)
              }}
              className="px-2.5 py-1.5 rounded bg-[#08151b] border border-[var(--border)] text-[var(--foreground)]"
            >
              <option value="measurements">measurements (Sensores)</option>
              <option value="batteries">batteries (BMS)</option>
              <option value="actuators">actuators (Actuadores)</option>
              <option value="schedules">schedules (Tareas)</option>
              <option value="nodes">nodes (Nodos)</option>
            </select>

            <input
              type="text"
              placeholder="ID origen (ej. soil_old)"
              value={oldId}
              onChange={(e) => {
                setOldId(e.target.value)
                setRenamePreview(null)
              }}
              className="px-2.5 py-1.5 rounded bg-[#08151b] border border-[var(--border)] text-[var(--foreground)]"
            />

            <input
              type="text"
              list="known-active-devices-list"
              placeholder="ID destino (ej. soil_01)"
              value={newId}
              onChange={(e) => {
                setNewId(e.target.value)
                setRenamePreview(null)
              }}
              className="px-2.5 py-1.5 rounded bg-[#08151b] border border-[var(--border)] text-[var(--foreground)]"
            />
            <datalist id="known-active-devices-list">
              {devices.map((d) => (
                <option key={d.id} value={d.id} />
              ))}
              {batteries.map((b) => (
                <option key={b.id} value={b.id} />
              ))}
            </datalist>
          </div>

          {renamePreview && (
            <p className="text-[11px] text-[var(--accent)]">
              Vista previa: se reasignarán <strong>{renamePreview.matched_count.toLocaleString()}</strong> registros de{' '}
              <code>{renamePreview.old_id}</code> hacia <code>{renamePreview.new_id}</code>.
            </p>
          )}

          <div className="flex justify-end gap-2">
            <button
              type="button"
              disabled={busyRename}
              onClick={() => handleRenameAction(true)}
              className="quiet-button px-3 py-1.5 text-[11px]"
            >
              Previsualizar
            </button>
            {renamePreview && renamePreview.matched_count > 0 && renamePreview.dry_run && (
              <button
                type="button"
                disabled={busyRename}
                onClick={() => handleRenameAction(false)}
                className="px-3.5 py-1.5 rounded text-[11px] font-bold bg-amber-400 text-[#071014] hover:bg-amber-300"
              >
                Confirmar Migración ({renamePreview.matched_count.toLocaleString()})
              </button>
            )}
          </div>
        </div>
      </section>

      {/* CARD 4: Retention Policy & Physical SQLite Maintenance */}
      <section className="rounded-xl border border-[var(--border)] bg-[var(--card)] p-5 space-y-4">
        <div className="flex items-start gap-3 border-b border-[var(--border)] pb-3.5">
          <div className="p-2.5 rounded-lg bg-[var(--primary)]/10 border border-[var(--primary)]/30 text-[var(--primary)]">
            <HardDrive size={18} />
          </div>
          <div>
            <p className="eyebrow text-[10px]">OPERACIÓN 4 / MOTOR SQLITE WAL Y RETENCIÓN</p>
            <h3 className="text-sm font-bold text-[var(--foreground)] mt-0.5">
              Política de Retención y Mantenimiento Físico en Disco
            </h3>
            <p className="text-xs text-[var(--muted-foreground)] mt-0.5">
              Purga datos antiguos según ventana de retención y ejecuta `WAL Checkpoint` o `VACUUM` para devolver físicamente los megabytes liberados al sistema operativo.
            </p>
          </div>
        </div>

        {/* Disk Breakdown */}
        <div className="grid grid-cols-3 gap-2.5 font-mono text-xs">
          <div className="p-3 rounded-lg border border-[var(--border)] bg-[#061014]">
            <span className="text-[10px] text-[var(--muted-foreground)] block">ARCHIVO .DB</span>
            <strong className="text-sm text-[var(--foreground)]">
              {formatBytes(storageStats?.disk?.db_bytes || 0)}
            </strong>
          </div>
          <div className="p-3 rounded-lg border border-[var(--border)] bg-[#061014]">
            <span className="text-[10px] text-[var(--muted-foreground)] block">JOURNAL -WAL</span>
            <strong className="text-sm text-[var(--accent)]">
              {formatBytes(storageStats?.disk?.wal_bytes || 0)}
            </strong>
          </div>
          <div className="p-3 rounded-lg border border-[var(--border)] bg-[#061014]">
            <span className="text-[10px] text-[var(--muted-foreground)] block">TOTAL EN DISCO</span>
            <strong className="text-sm text-[var(--primary)]">
              {formatBytes(storageStats?.disk?.total_bytes || 0)}
            </strong>
          </div>
        </div>

        {/* Active Retention Banner */}
        <div className="p-3 rounded-lg border border-[var(--border)] bg-[#061014] flex flex-wrap items-center justify-between gap-2 font-mono text-xs">
          <div className="flex items-center gap-2">
            <ShieldCheck size={15} className="text-[var(--primary)]" />
            <span>
              Auto-Purga Diaria:{' '}
              <strong className={storageStats?.retention?.db_auto_purge ? 'text-emerald-400' : 'text-amber-400'}>
                {storageStats?.retention?.db_auto_purge ? 'ACTIVA' : 'DESACTIVADA'}
              </strong>{' '}
              ({storageStats?.retention?.data_retention_days ?? 30} días en `.env`)
            </span>
          </div>
        </div>

        {/* Manual Retention Purge */}
        <div className="p-3.5 rounded-lg border border-[var(--border)] bg-[#061014] flex flex-wrap items-end justify-between gap-3 font-mono text-xs">
          <label className="space-y-1 flex-1 min-w-[180px]">
            <span className="text-[10px] text-[var(--muted-foreground)]">
              PURGA MANUAL POR ANTIGÜEDAD (MANTENER ÚLTIMOS N DÍAS)
            </span>
            <input
              type="number"
              min={1}
              max={3650}
              value={retentionDays}
              onChange={(e) => setRetentionDays(Math.max(1, Number(e.target.value)))}
              className="w-full px-3 py-1.5 rounded bg-[#08151b] border border-[var(--border)] text-[var(--foreground)]"
            />
          </label>
          <button
            type="button"
            disabled={!!busyMaint}
            onClick={handleRetentionPurge}
            className="danger-button px-3.5 py-2 text-xs"
          >
            <ArchiveRestore size={14} />
            Previsualizar Purga (&gt;{retentionDays}d)…
          </button>
        </div>

        {/* Physical SQLite Actions */}
        <div className="flex flex-wrap items-center justify-end gap-2.5 pt-2 border-t border-[var(--border)]/60">
          <button
            type="button"
            disabled={!!busyMaint}
            onClick={() => handleMaintenance('checkpoint')}
            className="quiet-button px-3.5 py-2 text-xs"
          >
            {busyMaint === 'checkpoint' ? (
              <Loader2 size={14} className="animate-spin" />
            ) : (
              <Database size={14} />
            )}
            Truncar WAL (Checkpoint)
          </button>

          <button
            type="button"
            disabled={!!busyMaint}
            onClick={() => handleMaintenance('vacuum')}
            className="flex items-center gap-1.5 px-4 py-2 rounded text-xs font-mono font-bold bg-[var(--primary)] text-[#071014] hover:opacity-90 disabled:opacity-50"
          >
            {busyMaint === 'vacuum' ? (
              <Loader2 size={14} className="animate-spin" />
            ) : (
              <HardDrive size={14} />
            )}
            Desfragmentar y Liberar Disco (VACUUM)
          </button>
        </div>
      </section>
    </div>
  )
}
