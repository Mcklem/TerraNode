'use client'

import { useState } from 'react'
import {
  Cpu,
  ShieldCheck,
  Wifi,
  ArrowRight,
  Search,
  FileCode,
  CheckCircle2,
  AlertTriangle,
  CloudDownload,
  Upload,
  RotateCw,
  ChevronDown,
  ChevronUp,
} from 'lucide-react'
import {
  syncPrebuiltFromGitHub,
  uploadPrebuiltBinary,
  type FirmwareManifest,
} from '@/lib/terranode-api'

interface CatalogGridProps {
  templates: FirmwareManifest[]
  loading: boolean
  onSelectTemplate: (template: FirmwareManifest) => void
  onRefreshTemplates?: () => Promise<void> | void
}

export function CatalogGrid({
  templates,
  loading,
  onSelectTemplate,
  onRefreshTemplates,
}: CatalogGridProps) {
  const [search, setSearch] = useState('')
  const [showPrebuiltPanel, setShowPrebuiltPanel] = useState(false)
  const [ghRepo, setGhRepo] = useState('')
  const [ghTag, setGhTag] = useState('firmware-latest')
  const [syncing, setSyncing] = useState(false)
  const [uploadingId, setUploadingId] = useState<string | null>(null)
  const [prebuiltNotice, setPrebuiltNotice] = useState<{ kind: 'ok' | 'err'; text: string } | null>(null)

  const missingPrebuiltCount = templates.filter((t) => !t.prebuilt?.available).length

  const filtered = templates.filter((t) => {
    const q = search.toLowerCase()
    return (
      t.name.toLowerCase().includes(q) ||
      t.description.toLowerCase().includes(q) ||
      t.board.fqbn.toLowerCase().includes(q) ||
      t.id.toLowerCase().includes(q)
    )
  })

  const handleGitHubSync = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!ghRepo.trim()) return
    try {
      setSyncing(true)
      setPrebuiltNotice(null)
      const res = await syncPrebuiltFromGitHub(ghRepo.trim(), ghTag.trim() || 'firmware-latest')
      if (res.synced.length > 0) {
        setPrebuiltNotice({
          kind: 'ok',
          text: `Sincronizados ${res.synced.length} binario(s) base verificados desde ${res.repo} (${res.tag}).${
            res.errors.length ? ` Avisos: ${res.errors.map((x) => `${x.template_id}: ${x.error}`).join(' | ')}` : ''
          }`,
        })
        await onRefreshTemplates?.()
      } else {
        setPrebuiltNotice({
          kind: 'err',
          text:
            res.errors.map((x) => `${x.template_id}: ${x.error}`).join(' | ') ||
            'No se encontraron binarios en ese release de GitHub.',
        })
      }
    } catch (err: any) {
      setPrebuiltNotice({ kind: 'err', text: err?.message || 'Error sincronizando desde GitHub Releases.' })
    } finally {
      setSyncing(false)
    }
  }

  const handleUploadPrebuilt = async (templateId: string, file: File) => {
    try {
      setUploadingId(templateId)
      setPrebuiltNotice(null)
      const installed = await uploadPrebuiltBinary(templateId, file)
      setPrebuiltNotice({
        kind: 'ok',
        text: `Binario base '${installed.filename}' instalado y verificado (${((installed.size_bytes || 0) / 1024).toFixed(1)} KB, bloque config en 0x${(installed.config_offset ?? 0).toString(16).toUpperCase()}).`,
      })
      await onRefreshTemplates?.()
    } catch (err: any) {
      setPrebuiltNotice({ kind: 'err', text: err?.message || 'Binario inválido.' })
    } finally {
      setUploadingId(null)
    }
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
        <div>
          <h2 className="text-xl font-bold tracking-tight text-foreground flex items-center gap-2">
            <Cpu className="text-primary" size={20} />
            Catálogo de Firmwares Oficiales (Sin Compilador Local)
          </h2>
          <p className="text-sm text-muted-foreground mt-1">
            TerraNode inyecta tus credenciales e IP directamente en el binario universal precompilado (generado en GitHub Actions) y lo graba por Web Serial sin instalar Arduino IDE ni CLI.
          </p>
        </div>

        <div className="relative w-full sm:w-72">
          <Search size={16} className="absolute left-3 top-1/2 -translate-y-1/2 text-muted-foreground" />
          <input
            type="text"
            placeholder="Buscar por placa o función..."
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            className="w-full pl-9 pr-3 py-1.5 rounded-lg bg-card border border-border text-sm text-foreground placeholder:text-muted-foreground focus:outline-none focus:border-accent"
          />
        </div>
      </div>

      {/* Prebuilt Base Binaries Manager Banner */}
      {!loading && templates.length > 0 && (
        <div
          className={`rounded-xl border p-4 space-y-3 ${
            missingPrebuiltCount > 0
              ? 'border-amber-500/40 bg-amber-500/5'
              : 'border-primary/30 bg-primary/5'
          }`}
        >
          <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
            <div className="flex items-start gap-2.5">
              {missingPrebuiltCount > 0 ? (
                <AlertTriangle size={18} className="text-amber-400 shrink-0 mt-0.5" />
              ) : (
                <CheckCircle2 size={18} className="text-primary shrink-0 mt-0.5" />
              )}
              <div className="text-xs">
                <p className="font-mono font-semibold text-foreground">
                  {missingPrebuiltCount > 0
                    ? `${missingPrebuiltCount} plantilla(s) sin binario base precompilado todavía`
                    : 'Todos los binarios base universales están listos (modo 100% offline, 0 compiladores locales)'}
                </p>
                <p className="text-muted-foreground mt-0.5">
                  Los binarios base se compilan gratis en la nube con <code className="text-foreground">.github/workflows/build-firmware.yml</code>. Puedes sincronizarlos desde GitHub Releases o subir el archivo <code className="text-foreground">.bin</code> del artifact.
                </p>
              </div>
            </div>

            <button
              type="button"
              onClick={() => setShowPrebuiltPanel((v) => !v)}
              className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-mono border border-border bg-card text-foreground hover:border-accent shrink-0 self-start sm:self-auto"
            >
              <CloudDownload size={14} className="text-accent" />
              <span>Gestionar Binarios Base</span>
              {showPrebuiltPanel ? <ChevronUp size={13} /> : <ChevronDown size={13} />}
            </button>
          </div>

          {prebuiltNotice && (
            <div
              className={`p-2.5 rounded-lg text-xs font-mono border ${
                prebuiltNotice.kind === 'ok'
                  ? 'border-primary/40 bg-primary/10 text-primary'
                  : 'border-destructive/40 bg-destructive/10 text-destructive'
              }`}
            >
              {prebuiltNotice.text}
            </div>
          )}

          {showPrebuiltPanel && (
            <div className="pt-3 border-t border-border/60 space-y-4">
              <form onSubmit={handleGitHubSync} className="grid grid-cols-1 md:grid-cols-12 gap-3 items-end">
                <div className="md:col-span-6">
                  <label className="block text-[11px] font-mono text-muted-foreground mb-1">
                    Repositorio GitHub (propietario/repositorio)
                  </label>
                  <input
                    type="text"
                    value={ghRepo}
                    onChange={(e) => setGhRepo(e.target.value)}
                    placeholder="ej. usuario/TerraNode"
                    className="w-full px-3 py-1.5 rounded-lg bg-surface-2 border border-border text-xs font-mono text-foreground focus:outline-none focus:border-accent"
                  />
                </div>
                <div className="md:col-span-3">
                  <label className="block text-[11px] font-mono text-muted-foreground mb-1">
                    Etiqueta Release
                  </label>
                  <input
                    type="text"
                    value={ghTag}
                    onChange={(e) => setGhTag(e.target.value)}
                    placeholder="firmware-latest"
                    className="w-full px-3 py-1.5 rounded-lg bg-surface-2 border border-border text-xs font-mono text-foreground focus:outline-none focus:border-accent"
                  />
                </div>
                <div className="md:col-span-3">
                  <button
                    type="submit"
                    disabled={syncing || !ghRepo.trim()}
                    className="w-full flex items-center justify-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-mono font-medium bg-accent text-accent-foreground hover:opacity-90 disabled:opacity-50"
                  >
                    {syncing ? <RotateCw size={13} className="animate-spin" /> : <CloudDownload size={13} />}
                    <span>{syncing ? 'Descargando...' : 'Sincronizar Release'}</span>
                  </button>
                </div>
              </form>

              <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                {templates.map((tmpl) => (
                  <div
                    key={`pre-${tmpl.id}`}
                    className="flex items-center justify-between gap-2 p-2.5 rounded-lg bg-card border border-border text-xs font-mono"
                  >
                    <div className="min-w-0">
                      <p className="font-semibold text-foreground truncate">{tmpl.id}.bin</p>
                      <p className="text-[11px] text-muted-foreground truncate">
                        {tmpl.prebuilt?.available
                          ? `${((tmpl.prebuilt.size_bytes || 0) / 1024).toFixed(1)} KB • SHA256 ${tmpl.prebuilt.sha256?.slice(0, 10)}…`
                          : 'No instalado aún'}
                      </p>
                    </div>
                    <label className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded border border-border bg-surface-2 hover:border-accent cursor-pointer shrink-0">
                      {uploadingId === tmpl.id ? (
                        <RotateCw size={12} className="animate-spin" />
                      ) : (
                        <Upload size={12} />
                      )}
                      <span>Subir .bin</span>
                      <input
                        type="file"
                        accept=".bin"
                        className="hidden"
                        disabled={uploadingId !== null}
                        onChange={(e) => {
                          const f = e.target.files?.[0]
                          if (f) handleUploadPrebuilt(tmpl.id, f)
                          e.target.value = ''
                        }}
                      />
                    </label>
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>
      )}

      {loading ? (
        <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
          {[1, 2].map((i) => (
            <div key={i} className="p-6 rounded-xl border border-border bg-card animate-pulse h-48" />
          ))}
        </div>
      ) : filtered.length === 0 ? (
        <div className="text-center py-12 border border-dashed border-border rounded-xl">
          <FileCode size={36} className="mx-auto text-muted-foreground mb-3 opacity-60" />
          <p className="text-sm font-medium text-muted-foreground">
            No se encontraron plantillas que coincidan con la búsqueda.
          </p>
        </div>
      ) : (
        <div className="grid grid-cols-1 md:grid-cols-2 gap-6">
          {filtered.map((tmpl) => {
            const isSecure = tmpl.id.includes('secure')
            const prebuiltReady = Boolean(tmpl.prebuilt?.available)

            return (
              <div
                key={tmpl.id}
                className="group relative flex flex-col justify-between p-6 rounded-xl border border-border bg-card hover:border-accent transition-all duration-200"
              >
                <div>
                  <div className="flex items-start justify-between gap-3 mb-3">
                    <div className="flex items-center gap-2.5">
                      <div className="p-2 rounded-lg bg-surface-2 border border-border text-primary group-hover:text-accent transition-colors">
                        {isSecure ? <ShieldCheck size={20} /> : <Wifi size={20} />}
                      </div>
                      <div>
                        <h3 className="text-base font-semibold text-foreground group-hover:text-accent transition-colors">
                          {tmpl.name}
                        </h3>
                        <p className="text-xs font-mono text-muted-foreground">
                          v{tmpl.version} • {tmpl.category.toUpperCase()}
                        </p>
                      </div>
                    </div>

                    <span className="px-2 py-0.5 rounded text-[11px] font-mono font-medium border border-border bg-surface-2 text-muted-foreground">
                      {tmpl.board.architecture?.toUpperCase() || 'ESP8266'}
                    </span>
                  </div>

                  <p className="text-xs text-muted-foreground leading-relaxed mb-4 line-clamp-3">
                    {tmpl.description}
                  </p>

                  <div className="flex flex-wrap gap-1.5 mb-5 text-[11px] font-mono">
                    <span className="px-2 py-0.5 rounded bg-surface-2 border border-border text-foreground">
                      FQBN: {tmpl.board.fqbn}
                    </span>
                    <span className="px-2 py-0.5 rounded bg-surface-2 border border-border text-foreground">
                      {tmpl.parameters?.length || 0} parámetros
                    </span>
                    {prebuiltReady ? (
                      <span className="px-2 py-0.5 rounded bg-emerald-500/10 border border-emerald-500/30 text-emerald-400 flex items-center gap-1">
                        <CheckCircle2 size={11} /> Binario base listo ({((tmpl.prebuilt?.size_bytes || 0) / 1024).toFixed(0)} KB)
                      </span>
                    ) : (
                      <span className="px-2 py-0.5 rounded bg-amber-500/10 border border-amber-500/30 text-amber-400 flex items-center gap-1">
                        <AlertTriangle size={11} /> Falta binario base CI
                      </span>
                    )}
                    {isSecure && (
                      <span className="px-2 py-0.5 rounded bg-primary/10 border border-primary/20 text-primary flex items-center gap-1">
                        <ShieldCheck size={11} /> Sysex Auth
                      </span>
                    )}
                  </div>
                </div>

                <div className="pt-4 border-t border-border flex items-center justify-between">
                  <div className="text-[11px] text-muted-foreground font-mono">
                    Por: {tmpl.author || 'TerraNode Core'}
                  </div>

                  <button
                    type="button"
                    onClick={() => onSelectTemplate(tmpl)}
                    className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium font-mono bg-primary text-primary-foreground hover:opacity-90 transition-opacity"
                  >
                    <span>Configurar</span>
                    <ArrowRight size={14} />
                  </button>
                </div>
              </div>
            )
          })}
        </div>
      )}
    </div>
  )
}
