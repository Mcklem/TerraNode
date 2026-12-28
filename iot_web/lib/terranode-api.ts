import { z } from 'zod'
import { getAuthHeaders, notifyAuthRequired } from './api-auth'
import {
  Device,
  DeviceSchema,
  DeviceState,
  Health,
  HealthSchema,
  NodeInfoSchema,
  Override,
  OverrideSchema,
  TerraNode,
  PaginatedMeasurementsSchema,
  PaginatedActuatorsSchema,
  PaginatedNodesSchema,
  PaginatedEventsSchema,
  PaginatedSchedulesHistorySchema,
  HistorySummarySchema,
  ScheduleStateSchema,
  RuleStateSchema,
  TriggerResponseSchema,
  FirmwareManifestSchema,
  BuildRecordSchema,
  PaginatedFirmwareHistorySchema,
  PrebuiltTemplateStatusSchema,
  PrebuiltStatusResponseSchema,
  GitHubPrebuiltSyncResponseSchema,
  BatterySnapshotSchema,
  BatteryProviderMetaSchema,
  DiscoveredBatteryDeviceSchema,
  PaginatedBatteriesHistorySchema,
  isSensor,
  isActuator,
  type Mode,
  type DeviceStatus,
  type NodeStatus,
  type CommandPayload,
  type CommandResult,
  type RawPinPayload,
  type MeasurementRecord,
  type PaginatedMeasurements,
  type ActuatorHistoryRecord,
  type PaginatedActuators,
  type NodeHistoryRecord,
  type PaginatedNodes,
  type EventRecord,
  type PaginatedEvents,
  type ScheduleHistoryRecord,
  type PaginatedSchedulesHistory,
  type HistorySummary,
  type ScheduleState,
  type RuleState,
  type TriggerResponse,
  type FirmwareManifest,
  type FirmwareParameter,
  type BuildRecord,
  type PaginatedFirmwareHistory,
  type PrebuiltTemplateStatus,
  type PrebuiltStatusResponse,
  type GitHubPrebuiltSyncResponse,
  type BatteryStatus,
  type ChargeState,
  type BatteryProtectionFlag,
  type BatteryMosfetState,
  type BatteryCellMetrics,
  type BatteryTelemetry,
  type BatteryHealth,
  type BatteryProviderCapabilities,
  type BatterySnapshot,
  type BatteryProviderField,
  type BatteryProviderMeta,
  type DiscoveredBatteryDevice,
  type BatteryHistoryRecord,
  type PaginatedBatteriesHistory,
} from './schemas'

export { isSensor, isActuator }

export type {
  Mode,
  DeviceStatus,
  NodeStatus,
  TerraNode,
  DeviceState,
  Device,
  Health,
  Override,
  CommandPayload,
  CommandResult,
  RawPinPayload,
  MeasurementRecord,
  PaginatedMeasurements,
  ActuatorHistoryRecord,
  PaginatedActuators,
  NodeHistoryRecord,
  PaginatedNodes,
  EventRecord,
  PaginatedEvents,
  ScheduleHistoryRecord,
  PaginatedSchedulesHistory,
  HistorySummary,
  ScheduleState,
  RuleState,
  TriggerResponse,
  FirmwareManifest,
  FirmwareParameter,
  BuildRecord,
  PaginatedFirmwareHistory,
  BatteryStatus,
  ChargeState,
  BatteryProtectionFlag,
  BatteryMosfetState,
  BatteryCellMetrics,
  BatteryTelemetry,
  BatteryHealth,
  BatteryProviderCapabilities,
  BatterySnapshot,
  BatteryProviderField,
  BatteryProviderMeta,
  DiscoveredBatteryDevice,
  BatteryHistoryRecord,
  PaginatedBatteriesHistory,
}


export const apiFetch = async <T>(
  path: string,
  schema?: z.ZodType<T>,
  init?: RequestInit
): Promise<T> => {
  const url = `/api/terranode${path}`
  const response = await fetch(url, {
    ...init,
    headers: {
      Accept: 'application/json',
      ...(init?.body ? { 'Content-Type': 'application/json' } : {}),
      ...getAuthHeaders(),
      ...init?.headers,
    },
  })

  let body: any
  try {
    body = await response.json()
  } catch {
    body = { detail: `Respuesta no válida del controlador (${response.status})` }
  }

  if (!response.ok) {
    const errorMsg = body?.detail || body?.message || `Error del controlador (${response.status})`
    if (response.status === 401) {
      notifyAuthRequired(errorMsg)
    }
    throw new Error(errorMsg)
  }

  if (schema) {
    const parseResult = schema.safeParse(body)
    if (!parseResult.success) {
      console.warn(`[TerraNode API] Advertencia de validación de esquema en ${path}:`, parseResult.error.format())
      return body as T
    }
    return parseResult.data
  }

  return body as T
}

export const fetchHealth = (signal?: AbortSignal) =>
  apiFetch<Health>('/health', HealthSchema, { signal })

export const fetchNodes = (signal?: AbortSignal) =>
  apiFetch<TerraNode[]>('/nodes', z.array(NodeInfoSchema), { signal })

export const fetchDevices = (signal?: AbortSignal) =>
  apiFetch<Device[]>('/devices', z.array(DeviceSchema), { signal })

export const fetchOverrides = (signal?: AbortSignal) =>
  apiFetch<Override[]>('/overrides', z.array(OverrideSchema), { signal })

export const restoreAllOverridesApi = () =>
  apiFetch<{ success: boolean; restored_count: number; message: string }>('/overrides', undefined, {
    method: 'DELETE',
  })

export const fetchSchedules = (signal?: AbortSignal) =>
  apiFetch<ScheduleState[]>('/schedules', z.array(ScheduleStateSchema), { signal })

export const triggerSchedule = (scheduleId: string) =>
  apiFetch<TriggerResponse>(`/schedules/${scheduleId}/trigger`, TriggerResponseSchema, {
    method: 'POST',
  })

export const toggleSchedule = (scheduleId: string) =>
  apiFetch<{ schedule_id: string; enabled: boolean; message: string }>(
    `/schedules/${scheduleId}/toggle`,
    undefined,
    { method: 'POST' }
  )

export const fetchRules = (signal?: AbortSignal) =>
  apiFetch<RuleState[]>('/rules', z.array(RuleStateSchema), { signal })

export const toggleRule = (ruleId: string) =>
  apiFetch<{ rule_id: string; enabled: boolean; message: string }>(
    `/rules/${ruleId}/toggle`,
    undefined,
    { method: 'POST' }
  )

/* History API Fetchers */

export const fetchHistorySummary = (signal?: AbortSignal) =>
  apiFetch<HistorySummary>('/history/summary', HistorySummarySchema, { signal })

export const fetchMeasurementsHistory = (
  deviceId?: string,
  limit = 50,
  offset = 0,
  signal?: AbortSignal,
  order = 'desc',
  hours?: number
) => {
  const params = new URLSearchParams()
  if (deviceId) params.append('device_id', deviceId)
  if (hours !== undefined) params.append('hours', String(hours))
  params.append('limit', String(limit))
  params.append('offset', String(offset))
  params.append('order', order)
  return apiFetch<PaginatedMeasurements>(
    `/history/measurements?${params.toString()}`,
    PaginatedMeasurementsSchema,
    { signal }
  )
}

export const fetchActuatorsHistory = (
  deviceId?: string,
  source?: string,
  limit = 50,
  offset = 0,
  signal?: AbortSignal
) => {
  const params = new URLSearchParams()
  if (deviceId) params.append('device_id', deviceId)
  if (source) params.append('source', source)
  params.append('limit', String(limit))
  params.append('offset', String(offset))
  return apiFetch<PaginatedActuators>(
    `/history/actuators?${params.toString()}`,
    PaginatedActuatorsSchema,
    { signal }
  )
}

export const fetchNodesHistory = (
  nodeId?: string,
  limit = 50,
  offset = 0,
  signal?: AbortSignal
) => {
  const params = new URLSearchParams()
  if (nodeId) params.append('node_id', nodeId)
  params.append('limit', String(limit))
  params.append('offset', String(offset))
  return apiFetch<PaginatedNodes>(
    `/history/nodes?${params.toString()}`,
    PaginatedNodesSchema,
    { signal }
  )
}

export const fetchSchedulesHistory = (
  scheduleId?: string,
  deviceId?: string,
  limit = 50,
  offset = 0,
  signal?: AbortSignal
) => {
  const params = new URLSearchParams()
  if (scheduleId) params.append('schedule_id', scheduleId)
  if (deviceId) params.append('device_id', deviceId)
  params.append('limit', String(limit))
  params.append('offset', String(offset))
  return apiFetch<PaginatedSchedulesHistory>(
    `/history/schedules?${params.toString()}`,
    PaginatedSchedulesHistorySchema,
    { signal }
  )
}

export const fetchEventsHistory = (
  topic?: string,
  limit = 50,
  offset = 0,
  signal?: AbortSignal
) => {
  const params = new URLSearchParams()
  if (topic) params.append('topic', topic)
  params.append('limit', String(limit))
  params.append('offset', String(offset))
  return apiFetch<PaginatedEvents>(
    `/history/events?${params.toString()}`,
    PaginatedEventsSchema,
    { signal }
  )
}

export const deviceValue = (device: Device): string => {
  const state = device.current_state
  if (device.type === 'relay' || device.type === 'led') {
    return state.state ?? '—'
  }
  if (device.type === 'servo') {
    return state.angle == null ? '—' : `${state.angle}°`
  }
  if (device.type === 'soil_moisture') {
    if (state.moisture_percent != null) return `${state.moisture_percent.toFixed(1)}%`
    if (state.value != null) return `${state.value.toFixed(1)}%`
    return '—'
  }
  if (device.type === 'bmp180') {
    if (state.temperature != null) return `${state.temperature.toFixed(1)}°C`
    if (state.value != null) return `${state.value.toFixed(1)}°C`
    return '—'
  }
  if (device.type === 'ldr') {
    const raw = state.raw_value ?? state.value
    return raw == null ? '—' : `${raw} raw`
  }
  const genericVal = state.value ?? state.raw_value
  return genericVal == null ? '—' : String(genericVal)
}

export const getDeviceMetrics = (device: Device): Array<{ label: string; value: string }> => {
  const state = device.current_state
  const metrics: Array<{ label: string; value: string }> = []

  if (device.type === 'bmp180') {
    if (state.pressure != null) {
      metrics.push({ label: 'PRESIÓN', value: `${state.pressure.toFixed(1)} hPa` })
    }
    if (state.altitude != null) {
      metrics.push({ label: 'ALTITUD', value: `${state.altitude.toFixed(0)} m` })
    }
  } else if (device.type === 'soil_moisture') {
    if (state.raw_value != null) {
      metrics.push({ label: 'RAW', value: String(state.raw_value) })
    }
  } else if (device.type === 'ldr') {
    if (state.raw_value != null) {
      metrics.push({ label: 'RAW ADC', value: String(state.raw_value) })
    }
  }

  return metrics
}

export const deviceAction = (device: Device): string => {
  if (device.type === 'relay' || device.type === 'led') {
    return device.current_state.state === 'ON' ? 'turn_off' : 'turn_on'
  }
  return 'set_position'
}

/* ==============================================================================
 * FIRMWARE STUDIO API CLIENT FUNCTIONS
 * ============================================================================== */

export const fetchFirmwareTemplates = (signal?: AbortSignal) =>
  apiFetch<FirmwareManifest[]>('/firmware/templates', z.array(FirmwareManifestSchema), { signal })

export const fetchFirmwareTemplate = (templateId: string, signal?: AbortSignal) =>
  apiFetch<FirmwareManifest>(`/firmware/templates/${encodeURIComponent(templateId)}`, FirmwareManifestSchema, { signal })

export const validateFirmwareConfig = (templateId: string, parameters: Record<string, unknown>) =>
  apiFetch<{ valid: boolean; template_id: string; parameters: Record<string, unknown> }>(
    `/firmware/templates/${encodeURIComponent(templateId)}/validate`,
    undefined,
    {
      method: 'POST',
      body: JSON.stringify({ parameters }),
    }
  )

export const generateFirmware = (templateId: string, parameters: Record<string, unknown>) =>
  apiFetch<BuildRecord>(
    `/firmware/templates/${encodeURIComponent(templateId)}/generate`,
    BuildRecordSchema,
    {
      method: 'POST',
      body: JSON.stringify({ parameters }),
    }
  )

export const compileFirmware = (buildId: string, forceMock: boolean = false) =>
  apiFetch<BuildRecord>(
    `/firmware/builds/${encodeURIComponent(buildId)}/compile`,
    BuildRecordSchema,
    {
      method: 'POST',
      body: JSON.stringify({ force_mock: forceMock }),
    }
  )

export const fetchBuildStatus = (buildId: string, signal?: AbortSignal) =>
  apiFetch<BuildRecord>(`/firmware/builds/${encodeURIComponent(buildId)}`, BuildRecordSchema, { signal })

export const fetchFirmwareHistory = (limit = 50, offset = 0, signal?: AbortSignal) => {
  const params = new URLSearchParams()
  params.append('limit', String(limit))
  params.append('offset', String(offset))
  return apiFetch<PaginatedFirmwareHistory>(
    `/firmware/history?${params.toString()}`,
    PaginatedFirmwareHistorySchema,
    { signal }
  )
}

export const getFirmwareBinaryUrl = (buildId: string): string =>
  `/api/terranode/firmware/builds/${encodeURIComponent(buildId)}/binary`

export const getFirmwareSourceUrl = (buildId: string): string =>
  `/api/terranode/firmware/builds/${encodeURIComponent(buildId)}/source`

export const fetchPrebuiltFirmwareStatus = (signal?: AbortSignal) =>
  apiFetch<PrebuiltStatusResponse>('/firmware/prebuilt', PrebuiltStatusResponseSchema, { signal })

export const syncPrebuiltFromGitHub = (repo: string, tag = 'firmware-latest', templateId?: string) =>
  apiFetch<GitHubPrebuiltSyncResponse>('/firmware/prebuilt/sync', GitHubPrebuiltSyncResponseSchema, {
    method: 'POST',
    body: JSON.stringify({ repo, tag, template_id: templateId || undefined }),
  })

export const downloadAuthenticatedFile = async (
  url: string,
  fallbackFilename: string
): Promise<void> => {
  const response = await fetch(url, {
    method: 'GET',
    headers: {
      ...getAuthHeaders(),
    },
    cache: 'no-store',
  })

  if (!response.ok) {
    const payload = await response.json().catch(() => ({}))
    const errorMsg = payload?.detail || `Error HTTP ${response.status} al descargar el archivo.`
    if (response.status === 401) {
      notifyAuthRequired(errorMsg)
    }
    throw new Error(errorMsg)
  }

  let filename = fallbackFilename
  const disposition = response.headers.get('content-disposition')
  if (disposition) {
    const match = disposition.match(/filename\*?=(?:UTF-8''|")?([^";\n]+)/i)
    if (match?.[1]) {
      try {
        filename = decodeURIComponent(match[1].replace(/"/g, '').trim())
      } catch {
        filename = match[1].replace(/"/g, '').trim()
      }
    }
  }

  const blob = await response.blob()
  const objectUrl = URL.createObjectURL(blob)
  try {
    const link = document.createElement('a')
    link.href = objectUrl
    link.download = filename
    document.body.appendChild(link)
    link.click()
    link.remove()
  } finally {
    URL.revokeObjectURL(objectUrl)
  }
}

export const uploadPrebuiltBinary = async (
  templateId: string,
  file: File
): Promise<PrebuiltTemplateStatus> => {
  const buf = await file.arrayBuffer()
  const res = await fetch(
    `/api/terranode/firmware/prebuilt/${encodeURIComponent(templateId)}/upload`,
    {
      method: 'POST',
      headers: {
        'Content-Type': 'application/octet-stream',
        ...getAuthHeaders(),
      },
      body: buf,
    }
  )
  const payload = await res.json().catch(() => ({}))
  if (!res.ok) {
    const errorMsg = payload?.detail || `Error HTTP ${res.status} subiendo binario base.`
    if (res.status === 401) {
      notifyAuthRequired(errorMsg)
    }
    throw new Error(errorMsg)
  }
  return PrebuiltTemplateStatusSchema.parse(payload)
}

/* ==============================================================================
 * BATTERY MONITORING API CLIENT FUNCTIONS (MULTI-PROVIDER READ-ONLY)
 * ============================================================================== */

export const fetchBatteryProviders = (signal?: AbortSignal) =>
  apiFetch<BatteryProviderMeta[]>('/batteries/providers', z.array(BatteryProviderMetaSchema), { signal })

export const discoverBatteries = (
  provider = 'ecoworthy_ble',
  timeout_s = 5.0,
  name_filter?: string
) =>
  apiFetch<DiscoveredBatteryDevice[]>(
    '/batteries/discover',
    z.array(DiscoveredBatteryDeviceSchema),
    {
      method: 'POST',
      body: JSON.stringify({ provider, timeout_s, name_filter: name_filter || undefined }),
    }
  )

export const fetchBatteries = (signal?: AbortSignal) =>
  apiFetch<BatterySnapshot[]>('/batteries', z.array(BatterySnapshotSchema), { signal })

export const fetchBattery = (batteryId: string, refresh = false, signal?: AbortSignal) =>
  apiFetch<BatterySnapshot>(
    `/batteries/${encodeURIComponent(batteryId)}?refresh=${refresh}`,
    BatterySnapshotSchema,
    { signal }
  )

export const reconnectBattery = (batteryId: string) =>
  apiFetch<BatterySnapshot>(
    `/batteries/${encodeURIComponent(batteryId)}/reconnect`,
    BatterySnapshotSchema,
    { method: 'POST' }
  )

export const fetchBatteryHistory = (
  batteryId: string,
  hours?: number,
  limit = 200,
  offset = 0,
  order: 'asc' | 'desc' = 'desc',
  signal?: AbortSignal
) => {
  const params = new URLSearchParams()
  if (hours !== undefined) params.append('hours', String(hours))
  params.append('limit', String(limit))
  params.append('offset', String(offset))
  params.append('order', order)
  return apiFetch<PaginatedBatteriesHistory>(
    `/batteries/${encodeURIComponent(batteryId)}/history?${params.toString()}`,
    PaginatedBatteriesHistorySchema,
    { signal }
  )
}

export const fetchBatteriesHistory = (
  batteryId?: string,
  limit = 50,
  offset = 0,
  signal?: AbortSignal,
  order: 'asc' | 'desc' = 'desc'
) => {
  const params = new URLSearchParams()
  if (batteryId) params.append('battery_id', batteryId)
  params.append('limit', String(limit))
  params.append('offset', String(offset))
  params.append('order', order)
  return apiFetch<PaginatedBatteriesHistory>(
    `/history/batteries?${params.toString()}`,
    PaginatedBatteriesHistorySchema,
    { signal }
  )
}

