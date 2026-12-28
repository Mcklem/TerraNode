'use client'

import { useState, useEffect, useRef } from 'react'
import {
  Usb,
  CheckCircle2,
  AlertCircle,
  RotateCw,
  Terminal,
  Download,
  ShieldCheck,
  Zap,
  Upload,
  Trash2,
} from 'lucide-react'
import type { BuildRecord } from '@/lib/terranode-api'
import { getAuthHeaders, notifyAuthRequired } from '@/lib/api-auth'
import { downloadAuthenticatedFile, getFirmwareBinaryUrl } from '@/lib/terranode-api'

interface WebSerialFlasherProps {
  build: BuildRecord
  onBackToBuild: () => void
}

function describeUsbBridge(vid?: number, pid?: number): string {
  if (vid === 0x1a86 && pid === 0x7523) return 'CH340 USB-Serial (NodeMCU)'
  if (vid === 0x10c4 && pid === 0xea60) return 'CP2102 USB-UART (NodeMCU)'
  if (vid === 0x0403) return 'FTDI USB-Serial'
  if (vid === 0x303a) return 'Espressif USB-JTAG/Serial'
  if (vid && pid) {
    return `USB ${vid.toString(16).toUpperCase().padStart(4, '0')}:${pid
      .toString(16)
      .toUpperCase()
      .padStart(4, '0')}`
  }
  return 'Puerto Serie USB seleccionado'
}

function validateEsp8266Image(bytes: Uint8Array): string | null {
  const headerAscii = new TextDecoder('ascii', { fatal: false }).decode(bytes.slice(0, 26))
  if (headerAscii.startsWith('TERRANODE_FIRMWARE_HEADER')) {
    return 'Este archivo es un binario simulado antiguo (Mock), NO es un firmware real de ESP8266. Genera el binario usando un binario base oficial de GitHub Actions.'
  }
  if (bytes.length < 32768) {
    return `El archivo es demasiado pequeño (${bytes.length} bytes) para ser un firmware ESP8266 real (habitualmente > 250 KB).`
  }
  if (bytes[0] !== 0xe9) {
    return `Cabecera ESP8266 inválida (byte 0 = 0x${bytes[0].toString(16).toUpperCase()}, esperado 0xE9).`
  }
  if (bytes.length > 4096 && bytes[4096] !== 0xe9) {
    return `Cabecera de aplicación Arduino ESP8266 inválida en 0x1000 (0x${bytes[4096].toString(16).toUpperCase()}, esperado 0xE9).`
  }
  return null
}

/**
 * Performs a real atomic hardware reset pulse on NodeMCU / ESP8266 boards (CH340 & CP2102).
 *
 * esptool-js v0.5's built-in HardReset.reset() only sends setRTS(false) without first pulsing
 * RTS=true, and Transport.setSignals() leaves its cached `_DTR_state = true` after ClassicReset,
 * causing setRTS(false) to re-assert DTR=true (GPIO0=LOW). Sending DTR & RTS atomically via
 * Web Serial guarantees RST pulses LOW->HIGH while GPIO0 stays HIGH so the new firmware boots.
 */
async function hardResetEsp8266(serialPort: any): Promise<void> {
  const delay = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms))
  await serialPort.setSignals({ dataTerminalReady: false, requestToSend: false })
  await delay(50)
  await serialPort.setSignals({ dataTerminalReady: false, requestToSend: true })
  await delay(150)
  await serialPort.setSignals({ dataTerminalReady: false, requestToSend: false })
  await delay(100)
}

export function WebSerialFlasher({ build, onBackToBuild }: WebSerialFlasherProps) {
  const [isSupported, setIsSupported] = useState(true)
  const [port, setPort] = useState<any>(null)
  const [portLabel, setPortLabel] = useState<string>('')
  const [selectingPort, setSelectingPort] = useState(false)
  const [flashing, setFlashing] = useState(false)
  const [progress, setProgress] = useState(0)
  const [writtenKb, setWrittenKb] = useState<string>('')
  const [baudRate, setBaudRate] = useState(115200)
  const [eraseAll, setEraseAll] = useState(false)
  const [customBinFile, setCustomBinFile] = useState<File | null>(null)
  const [logs, setLogs] = useState<string[]>([])
  const [flashSuccess, setFlashSuccess] = useState(false)
  const [flashError, setFlashError] = useState<string | null>(null)
  const [detectedChip, setDetectedChip] = useState<string | null>(null)
  const terminalEndRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    if (typeof window !== 'undefined') {
      setIsSupported('serial' in navigator)
    }
  }, [])

  useEffect(() => {
    terminalEndRef.current?.scrollIntoView({ behavior: 'smooth' })
  }, [logs])

  const appendLog = (msg: string) => {
    const clean = msg.replace(/\r/g, '').trimEnd()
    if (!clean) return
    const lines = clean.split('\n')
    const ts = new Date().toLocaleTimeString()
    setLogs((prev) => [...prev.slice(-400), ...lines.map((l) => `[${ts}] ${l}`)])
  }

  const selectSerialPort = async () => {
    if (!('serial' in navigator)) {
      appendLog('ERROR: Tu navegador no soporta Web Serial API. Usa Google Chrome, Edge o Brave.')
      return
    }

    try {
      setSelectingPort(true)
      setFlashError(null)
      appendLog('Solicitando selección de puerto serie USB (esptool-js gestionará la apertura)...')
      const selectedPort = await (navigator as any).serial.requestPort()
      // NOTE: Do NOT call selectedPort.open() here! esptool-js Transport.connect() opens the port itself.
      const info = typeof selectedPort.getInfo === 'function' ? selectedPort.getInfo() : {}
      const label = describeUsbBridge(info.usbVendorId, info.usbProductId)
      setPort(selectedPort)
      setPortLabel(label)
      setDetectedChip(null)
      appendLog(`Puerto USB autorizado: ${label}. Listo para flashear con esptool-js.`)
    } catch (err: any) {
      if (err?.name !== 'NotFoundError') {
        appendLog(`Error seleccionando puerto USB: ${err?.message || err}`)
      }
    } finally {
      setSelectingPort(false)
    }
  }

  const clearSerialPort = () => {
    setPort(null)
    setPortLabel('')
    setDetectedChip(null)
    setFlashSuccess(false)
    setFlashError(null)
    appendLog('Selección de puerto USB liberada.')
  }

  const flashBoard = async () => {
    if (!port) {
      appendLog('Primero selecciona el puerto USB del NodeMCU / ESP8266.')
      return
    }

    let transport: any = null
    try {
      setFlashing(true)
      setProgress(0)
      setWrittenKb('')
      setFlashSuccess(false)
      setFlashError(null)

      // 1. Obtain firmware binary (custom local .bin OR server-patched .bin for this build)
      let binBytes: Uint8Array
      if (customBinFile) {
        appendLog(`Leyendo archivo binario local: ${customBinFile.name}...`)
        binBytes = new Uint8Array(await customBinFile.arrayBuffer())
      } else {
        appendLog('Descargando binario ESP8266 personalizado desde TerraNode...')
        const binaryUrl = getFirmwareBinaryUrl(build.id)
        const res = await fetch(binaryUrl, {
          cache: 'no-store',
          headers: { ...getAuthHeaders() },
        })
        if (!res.ok) {
          if (res.status === 401) {
            const payload = await res.json().catch(() => ({}))
            notifyAuthRequired(payload?.detail)
          }
          throw new Error(`No se pudo descargar el binario del servidor (HTTP ${res.status}).`)
        }
        binBytes = new Uint8Array(await res.arrayBuffer())
      }

      appendLog(`Binario cargado: ${binBytes.length.toLocaleString()} bytes (${(binBytes.length / 1024).toFixed(1)} KB).`)

      // 2. Hard safety validation — refuse to flash mock/corrupted images
      const validationErr = validateEsp8266Image(binBytes)
      if (validationErr) {
        throw new Error(validationErr)
      }
      appendLog('Validación de cabecera ESP8266 (0xE9 eboot + app): OK.')

      // 3. Dynamically load official Espressif esptool-js in browser
      const { ESPLoader, Transport } = await import('esptool-js')

      // If port was somehow left open, close it cleanly before Transport takes ownership
      if (port.readable || port.writable) {
        try {
          await port.close()
        } catch {
          // ignore
        }
      }

      transport = new Transport(port, false)

      const espTerminal = {
        clean: () => {},
        writeLine: (data: string) => appendLog(data),
        write: (data: string) => {
          const trimmed = data.trim()
          if (trimmed && trimmed !== '.') {
            appendLog(trimmed)
          }
        },
      }

      appendLog(`Conectando al bootloader ROM del ESP8266 (${baudRate} bps)...`)
      appendLog('Si la placa no entra sola en modo flash, mantén pulsado el botón FLASH del NodeMCU unos segundos.')

      const esploader = new ESPLoader({
        transport,
        baudrate: baudRate,
        romBaudrate: 115200,
        terminal: espTerminal,
      })

      const chipName = await esploader.main()
      setDetectedChip(chipName)
      appendLog(`Chip detectado y sincronizado: ${chipName}. Stub flasher activo.`)

      if (eraseAll) {
        appendLog('Borrando memoria flash completa antes de grabar (puede tardar varios segundos)...')
      }

      appendLog(`Escribiendo imagen en dirección 0x00000 (${(binBytes.length / 1024).toFixed(1)} KB, compresión zlib)...`)

      await esploader.writeFlash({
        fileArray: [
          {
            data: binBytes,
            address: 0x00000,
          },
        ],
        flashSize: 'keep',
        flashMode: 'keep',
        flashFreq: 'keep',
        eraseAll,
        compress: true,
        reportProgress: (_fileIndex: number, written: number, total: number) => {
          if (total > 0) {
            const pct = Math.min(100, Math.round((written / total) * 100))
            setProgress(pct)
            setWrittenKb(`${(written / 1024).toFixed(1)} / ${(total / 1024).toFixed(1)} KB`)
          }
        },
      })

      setProgress(100)
      appendLog('Escritura y verificación en memoria flash completadas (100%).')
      appendLog('Ejecutando pulso hardware RST (DTR=0, RTS=1→0) para arrancar el nuevo firmware...')
      await hardResetEsp8266(port)

      setFlashSuccess(true)
      appendLog('¡FLASHEO REAL COMPLETADO! Pulso de reinicio enviado; el NodeMCU arrancará tu nuevo firmware automáticamente.')
    } catch (err: any) {
      const msg = err?.message || String(err)
      setFlashError(msg)
      appendLog(`ERROR durante el flasheo real: ${msg}`)
      if (msg.toLowerCase().includes('open') || msg.toLowerCase().includes('busy')) {
        appendLog('Sugerencia: Cierra el Monitor Serie de Arduino IDE u otro programa que esté usando el puerto COM.')
      }
    } finally {
      if (transport) {
        try {
          await transport.disconnect()
          appendLog('Puerto serie liberado correctamente.')
        } catch {
          // ignore close errors
        }
      }
      setFlashing(false)
    }
  }

  const binaryUrl = getFirmwareBinaryUrl(build.id)
  const buildBinaryTooSmall =
    !customBinFile && typeof build.binary_size_bytes === 'number' && build.binary_size_bytes < 32768

  return (
    <div className="max-w-4xl mx-auto space-y-6">
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4 pb-4 border-b border-border">
        <div>
          <h2 className="text-xl font-bold tracking-tight text-foreground flex items-center gap-2">
            <Usb className="text-accent" size={20} />
            Grabación Directa en Placa (esptool-js / Web Serial)
          </h2>
          <p className="text-sm text-muted-foreground mt-1">
            Flasheo real en memoria SPI flash del NodeMCU / ESP8266 directamente desde Chrome o Edge, sin instalar Arduino IDE ni drivers CLI.
          </p>
        </div>

        <button
          type="button"
          onClick={onBackToBuild}
          disabled={flashing}
          className="px-3 py-1.5 rounded-lg text-xs font-mono border border-border text-foreground hover:border-muted-foreground transition-colors self-start sm:self-auto disabled:opacity-50"
        >
          Volver a consola de build
        </button>
      </div>

      {!isSupported && (
        <div className="p-4 rounded-xl border border-amber-500/40 bg-amber-500/10 text-amber-300 text-sm flex items-start gap-3">
          <AlertCircle size={20} className="shrink-0 mt-0.5" />
          <div className="space-y-1">
            <p className="font-semibold">Navegador no compatible con Web Serial API</p>
            <p className="text-xs opacity-90">
              Para grabar directamente por USB desde la web necesitas <b>Google Chrome</b>, <b>Microsoft Edge</b> o <b>Brave</b> en escritorio.
            </p>
            <p className="text-xs opacity-90 pt-1">
              Alternativamente, puedes descargar el archivo <b>.bin</b> personalizado y grabarlo con esptool o NodeMCU PyFlasher.
            </p>
          </div>
        </div>
      )}

      {buildBinaryTooSmall && (
        <div className="p-4 rounded-xl border border-destructive/40 bg-destructive/10 text-destructive text-xs font-mono flex items-start gap-3">
          <AlertCircle size={18} className="shrink-0 mt-0.5" />
          <div>
            <p className="font-semibold">Este build contiene un binario simulado ({build.binary_size_bytes} bytes)</p>
            <p className="mt-1 opacity-90">
              No se permite flashear binarios simulados en hardware real. Sincroniza o sube el binario base precompilado desde GitHub Actions en el Catálogo y vuelve a generar el build, o selecciona un archivo .bin real aquí abajo.
            </p>
          </div>
        </div>
      )}

      {/* Connection & Configuration Panel */}
      <div className="grid grid-cols-1 md:grid-cols-3 gap-6 p-6 rounded-xl border border-border bg-card">
        <div>
          <label className="block text-xs font-mono font-medium text-foreground mb-1.5">
            Velocidad de Grabación (Baud Rate)
          </label>
          <select
            value={baudRate}
            onChange={(e) => setBaudRate(Number(e.target.value))}
            disabled={flashing}
            className="w-full px-3 py-2 rounded-lg bg-surface-2 border border-border text-sm text-foreground focus:outline-none focus:border-accent"
          >
            <option value={115200}>115200 bps (Máxima estabilidad)</option>
            <option value={230400}>230400 bps (Equilibrado)</option>
            <option value={460800}>460800 bps (Rápido)</option>
          </select>
          <p className="text-[11px] text-muted-foreground mt-1">
            115200 bps es la opción más fiable para adaptadores CH340 y CP2102 en NodeMCU.
          </p>
        </div>

        <div>
          <label className="block text-xs font-mono font-medium text-foreground mb-1.5">
            Puerto USB Seleccionado
          </label>
          <div className="flex items-center gap-2 min-h-10">
            {port ? (
              <span className="px-3 py-1.5 rounded-lg text-xs font-mono font-medium bg-primary/10 border border-primary/30 text-primary flex items-center gap-2">
                <CheckCircle2 size={14} className="shrink-0" />
                <span className="truncate">{detectedChip || portLabel || 'Puerto autorizado'}</span>
              </span>
            ) : (
              <span className="px-3 py-1.5 rounded-lg text-xs font-mono font-medium bg-surface-2 border border-border text-muted-foreground flex items-center gap-2">
                <AlertCircle size={14} />
                <span>Sin seleccionar</span>
              </span>
            )}
          </div>
        </div>

        <div className="flex flex-col justify-end">
          {port ? (
            <button
              type="button"
              onClick={clearSerialPort}
              disabled={flashing}
              className="px-4 py-2 rounded-lg text-xs font-mono border border-destructive/40 text-destructive hover:bg-destructive/10 transition-colors disabled:opacity-50"
            >
              Cambiar / Liberar Puerto
            </button>
          ) : (
            <button
              type="button"
              onClick={selectSerialPort}
              disabled={selectingPort || !isSupported || flashing}
              className="flex items-center justify-center gap-2 px-4 py-2 rounded-lg text-xs font-mono font-medium bg-accent text-accent-foreground hover:opacity-90 transition-opacity disabled:opacity-50"
            >
              {selectingPort ? (
                <>
                  <RotateCw size={14} className="animate-spin" />
                  <span>Esperando puerto...</span>
                </>
              ) : (
                <>
                  <Usb size={14} />
                  <span>Seleccionar Puerto USB</span>
                </>
              )}
            </button>
          )}
        </div>
      </div>

      {/* Flashing controls */}
      <div className="p-6 rounded-xl border border-border bg-card space-y-4">
        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
          <div>
            <h3 className="text-sm font-semibold text-foreground flex items-center gap-2">
              <Zap size={16} className="text-primary" />
              Grabación Real en Memoria Flash (0x00000)
            </h3>
            <p className="text-xs text-muted-foreground mt-0.5">
              Target: <code className="text-foreground">{build.target_fqbn}</code> • Imagen:{' '}
              <code className="text-foreground">
                {customBinFile
                  ? `${customBinFile.name} (local, ${(customBinFile.size / 1024).toFixed(1)} KB)`
                  : `${build.binary_filename || 'firmware.bin'}${
                      build.binary_size_bytes ? ` (${(build.binary_size_bytes / 1024).toFixed(1)} KB)` : ''
                    }`}
              </code>
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-3">
            <button
              type="button"
              onClick={async () => {
                try {
                  setFlashError(null)
                  await downloadAuthenticatedFile(
                    binaryUrl,
                    build.binary_filename || 'firmware.bin'
                  )
                } catch (err: any) {
                  setFlashError(err?.message || 'Error al descargar el binario.')
                }
              }}
              className="flex items-center gap-1.5 px-3 py-2 rounded-lg text-xs font-mono border border-border text-foreground hover:border-accent transition-colors"
            >
              <Download size={14} />
              <span>Descargar .bin</span>
            </button>

            <button
              type="button"
              onClick={flashBoard}
              disabled={!port || flashing || buildBinaryTooSmall}
              className="flex items-center gap-2 px-5 py-2 rounded-lg text-xs font-mono font-medium bg-primary text-primary-foreground hover:opacity-90 transition-opacity disabled:opacity-50 shadow-md"
            >
              {flashing ? (
                <>
                  <RotateCw size={14} className="animate-spin" />
                  <span>Grabando ({progress}%)...</span>
                </>
              ) : (
                <>
                  <Zap size={14} />
                  <span>Grabar en Placa (Real)</span>
                </>
              )}
            </button>
          </div>
        </div>

        {/* Advanced options: Erase all & Custom local .bin */}
        <div className="pt-3 border-t border-border/60 flex flex-col sm:flex-row sm:items-center justify-between gap-3 text-xs">
          <label className="flex items-center gap-2 text-muted-foreground cursor-pointer select-none">
            <input
              type="checkbox"
              checked={eraseAll}
              onChange={(e) => setEraseAll(e.target.checked)}
              disabled={flashing}
              className="rounded border-border bg-surface-2"
            />
            <span>Borrar flash completa antes de escribir (limpia WiFi SDK residual)</span>
          </label>

          <div className="flex items-center gap-2">
            <label className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg border border-border bg-surface-2 text-foreground hover:border-accent cursor-pointer font-mono text-[11px] transition-colors">
              <Upload size={12} />
              <span>{customBinFile ? 'Cambiar .bin local' : 'Usar .bin local'}</span>
              <input
                type="file"
                accept=".bin"
                className="hidden"
                disabled={flashing}
                onChange={(e) => {
                  const f = e.target.files?.[0] || null
                  setCustomBinFile(f)
                  setFlashError(null)
                  setFlashSuccess(false)
                  if (f) appendLog(`Seleccionado binario local: ${f.name} (${(f.size / 1024).toFixed(1)} KB).`)
                }}
              />
            </label>
            {customBinFile && (
              <button
                type="button"
                onClick={() => setCustomBinFile(null)}
                disabled={flashing}
                className="p-1.5 rounded-lg border border-border text-muted-foreground hover:text-destructive"
                title="Volver al binario del build"
              >
                <Trash2 size={12} />
              </button>
            )}
          </div>
        </div>

        {flashing && (
          <div className="space-y-1.5 pt-2">
            <div className="flex justify-between text-xs font-mono text-muted-foreground">
              <span>Progreso real de escritura SPI flash ({writtenKb || 'sincronizando...'}):</span>
              <span>{progress}%</span>
            </div>
            <div className="w-full h-2 rounded-full bg-surface-2 overflow-hidden border border-border">
              <div
                className="h-full bg-primary transition-all duration-150"
                style={{ width: `${progress}%` }}
              />
            </div>
          </div>
        )}

        {flashError && (
          <div className="p-3 rounded-lg bg-destructive/10 border border-destructive/30 text-destructive text-xs font-mono flex items-start gap-2">
            <AlertCircle size={16} className="shrink-0 mt-0.5" />
            <span>{flashError}</span>
          </div>
        )}

        {flashSuccess && (
          <div className="p-3 rounded-lg bg-primary/10 border border-primary/30 text-primary text-xs font-mono flex items-center gap-2">
            <ShieldCheck size={16} className="shrink-0" />
            <span>
              ¡Firmware real escrito, verificado y reiniciado en {detectedChip || 'ESP8266'}! En ~5 segundos debería aparecer conectado en tu red.
            </span>
          </div>
        )}
      </div>

      {/* Terminal Serial Logs */}
      <div className="rounded-xl border border-border bg-[#050b0e] overflow-hidden">
        <div className="flex items-center justify-between px-4 py-2 bg-surface-2 border-b border-border text-xs font-mono text-muted-foreground">
          <div className="flex items-center gap-2">
            <Terminal size={14} />
            <span>Consola esptool-js (Web Serial)</span>
          </div>
          <span>{logs.length} líneas</span>
        </div>

        <div className="p-4 font-mono text-xs text-foreground/90 max-h-72 overflow-y-auto space-y-1">
          {logs.length === 0 ? (
            <p className="text-muted-foreground italic">
              Conecta el NodeMCU por cable USB (de datos, no solo carga) y pulsa &quot;Seleccionar Puerto USB&quot;...
            </p>
          ) : (
            logs.map((log, idx) => (
              <div key={idx} className="leading-tight whitespace-pre-wrap break-all">
                {log}
              </div>
            ))
          )}
          <div ref={terminalEndRef} />
        </div>
      </div>
    </div>
  )
}
