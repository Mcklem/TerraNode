'use client'

import { useEffect, useState } from 'react'
import { AlertTriangle, Download, Loader2, ShieldAlert, Trash2, X } from 'lucide-react'
import type { DeleteHistoryResponse, HistoryTableCategory } from '@/lib/terranode-api'

export const TABLE_LABELS_ES: Record<HistoryTableCategory, string> = {
  measurements: 'Lecturas de Sensores',
  batteries: 'Telemetría de Baterías BMS',
  actuators: 'Historial de Actuadores',
  schedules: 'Ejecuciones de Programaciones',
  nodes: 'Conexiones de Nodos Hardware',
  events: 'Auditoría del Bus de Eventos',
}

interface DeletePreviewModalProps {
  open: boolean
  preview: DeleteHistoryResponse | null
  title?: string
  description?: string
  executing: boolean
  exportingTable: string | null
  requireStrongConfirm?: boolean
  onClose: () => void
  onConfirmDelete: () => void
  onExportBackup: (table: HistoryTableCategory) => void
}

export function DeletePreviewModal({
  open,
  preview,
  title = 'Confirmar Borrado de Datos Históricos',
  description,
  executing,
  exportingTable,
  requireStrongConfirm = false,
  onClose,
  onConfirmDelete,
  onExportBackup,
}: DeletePreviewModalProps) {
  const [confirmWord, setConfirmWord] = useState('')

  useEffect(() => {
    if (open) {
      setConfirmWord('')
    }
  }, [open, preview])

  if (!open || !preview) return null

  const totalMatched = preview.total_matched
  const needsTyping = requireStrongConfirm || totalMatched >= 500
  const canConfirm = totalMatched > 0 && (!needsTyping || confirmWord.trim().toUpperCase() === 'BORRAR')

  const formatTs = (ts?: number | null) => {
    if (ts == null) return '—'
    return new Date(ts * 1000).toLocaleString()
  }

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 backdrop-blur-sm p-4"
      role="dialog"
      aria-modal="true"
      aria-labelledby="delete-preview-title"
    >
      <div className="w-full max-w-2xl rounded-xl border border-[#36545a] bg-[#0a161b] shadow-2xl overflow-hidden font-sans">
        {/* Header */}
        <div className="flex items-start justify-between gap-3 p-5 border-b border-[var(--border)] bg-[#071115]">
          <div className="flex items-start gap-3">
            <div className="p-2.5 rounded-lg bg-rose-500/15 border border-rose-500/35 text-rose-400 shrink-0">
              <ShieldAlert size={20} />
            </div>
            <div>
              <p className="eyebrow text-[10px]">VISTA PREVIA DRY-RUN / OPERACIÓN IRREVERSIBLE</p>
              <h3 id="delete-preview-title" className="text-base font-bold text-[var(--foreground)] mt-0.5">
                {title}
              </h3>
              {description && (
                <p className="text-xs text-[var(--muted-foreground)] mt-1">{description}</p>
              )}
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            disabled={executing}
            className="icon-button p-1 hover:text-[var(--foreground)]"
            aria-label="Cerrar modal"
          >
            <X size={18} />
          </button>
        </div>

        {/* Body */}
        <div className="p-5 space-y-4 max-h-[70vh] overflow-y-auto">
          {totalMatched === 0 ? (
            <div className="p-6 rounded-lg border border-[var(--border)] bg-[#061014] text-center font-mono text-xs text-[var(--muted-foreground)]">
              No existen registros en la base de datos que coincidan con los criterios indicados. No se realizará ningún borrado.
            </div>
          ) : (
            <>
              <div className="p-4 rounded-lg border border-amber-500/35 bg-amber-500/10 flex flex-wrap items-center justify-between gap-3">
                <div className="flex items-center gap-2.5">
                  <AlertTriangle size={18} className="text-amber-400 shrink-0" />
                  <div className="text-xs">
                    <p className="font-semibold text-amber-200">
                      Impacto calculado:{' '}
                      <span className="font-mono text-sm font-bold text-amber-300">
                        {totalMatched.toLocaleString()}
                      </span>{' '}
                      registro(s) serán eliminados permanentemente.
                    </p>
                    <p className="text-[11px] text-amber-200/75 mt-0.5">
                      Esta operación quedará registrada en la auditoría del sistema (`storage.data_modified`).
                    </p>
                  </div>
                </div>
              </div>

              {/* Per-Table Breakdown */}
              <div className="space-y-2.5">
                {preview.breakdown.map((item) => {
                  const tbl = item.table as HistoryTableCategory
                  const label = TABLE_LABELS_ES[tbl] || item.table
                  const isExporting = exportingTable === item.table
                  return (
                    <div
                      key={item.table}
                      className="p-3.5 rounded-lg border border-[var(--border)] bg-[#061014] space-y-2.5"
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div>
                          <span className="text-xs font-bold text-[var(--foreground)]">{label}</span>
                          <span className="ml-2 font-mono text-[11px] text-[var(--muted-foreground)]">
                            ({item.table})
                          </span>
                        </div>

                        <div className="flex items-center gap-2">
                          <span
                            className={`px-2 py-0.5 rounded text-xs font-mono font-bold ${
                              item.matched_count > 0
                                ? 'bg-rose-500/15 text-rose-300 border border-rose-500/30'
                                : 'bg-[#0b191f] text-[var(--muted-foreground)] border border-[var(--border)]'
                            }`}
                          >
                            {item.matched_count.toLocaleString()} filas
                          </span>

                          {item.matched_count > 0 && (
                            <button
                              type="button"
                              onClick={() => onExportBackup(tbl)}
                              disabled={isExporting || executing}
                              className="quiet-button px-2.5 py-1 text-[11px] text-[var(--accent)] border-[var(--accent)]/40"
                              title="Descargar respaldo CSV de estos registros antes de borrarlos"
                            >
                              {isExporting ? (
                                <Loader2 size={12} className="animate-spin" />
                              ) : (
                                <Download size={12} />
                              )}
                              Respaldo CSV
                            </button>
                          )}
                        </div>
                      </div>

                      {item.matched_count > 0 && (
                        <div className="text-[11px] font-mono text-[var(--muted-foreground)] flex flex-wrap gap-x-4 gap-y-1">
                          <span>
                            Desde: <strong className="text-[var(--foreground)]">{formatTs(item.first_timestamp)}</strong>
                          </span>
                          <span>
                            Hasta: <strong className="text-[var(--foreground)]">{formatTs(item.last_timestamp)}</strong>
                          </span>
                        </div>
                      )}

                      {item.entities && item.entities.length > 0 && (
                        <div className="flex flex-wrap gap-1.5 pt-1">
                          {item.entities.map((ent) => (
                            <span
                              key={ent.entity}
                              className="px-2 py-0.5 rounded bg-[#0c1d24] border border-[var(--border)] text-[10px] font-mono text-[var(--foreground)]"
                            >
                              {ent.entity}: <strong className="text-[var(--accent)]">{ent.count.toLocaleString()}</strong>
                            </span>
                          ))}
                        </div>
                      )}
                    </div>
                  )
                })}
              </div>

              {/* Strong confirmation input for large deletions */}
              {needsTyping && (
                <div className="p-3.5 rounded-lg border border-rose-500/35 bg-rose-950/20 space-y-2">
                  <label className="block text-xs font-mono text-rose-200">
                    Para confirmar la eliminación de {totalMatched.toLocaleString()} registros, escribe{' '}
                    <strong className="text-rose-400">BORRAR</strong> a continuación:
                  </label>
                  <input
                    type="text"
                    value={confirmWord}
                    onChange={(e) => setConfirmWord(e.target.value)}
                    placeholder="Escribe BORRAR para desbloquear"
                    disabled={executing}
                    className="w-full px-3 py-2 rounded bg-[#050c0f] border border-rose-500/40 text-xs font-mono text-[var(--foreground)] focus:outline-none focus:border-rose-400"
                  />
                </div>
              )}
            </>
          )}
        </div>

        {/* Footer */}
        <div className="flex flex-wrap items-center justify-end gap-2.5 p-4 border-t border-[var(--border)] bg-[#071115]">
          <button
            type="button"
            onClick={onClose}
            disabled={executing}
            className="quiet-button px-4 py-2 text-xs"
          >
            Cancelar
          </button>

          {totalMatched > 0 && (
            <button
              type="button"
              onClick={onConfirmDelete}
              disabled={!canConfirm || executing}
              className="flex items-center gap-2 px-4 py-2 rounded text-xs font-mono font-bold bg-rose-600 text-white border border-rose-400 hover:bg-rose-500 disabled:opacity-40 disabled:cursor-not-allowed transition-colors"
            >
              {executing ? (
                <>
                  <Loader2 size={14} className="animate-spin" />
                  Eliminando registros…
                </>
              ) : (
                <>
                  <Trash2 size={14} />
                  Confirmar y Borrar ({totalMatched.toLocaleString()})
                </>
              )}
            </button>
          )}
        </div>
      </div>
    </div>
  )
}
