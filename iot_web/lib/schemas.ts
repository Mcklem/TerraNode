import { z } from 'zod'

export const ControlModeSchema = z.enum(['AUTO', 'MANUAL_ON', 'MANUAL_OFF', 'MANUAL_VALUE'])
export type Mode = z.infer<typeof ControlModeSchema>

export const NodeStatusSchema = z.enum(['CONNECTED', 'DISCONNECTED', 'RECONNECTING', 'ERROR'])
export type NodeStatus = z.infer<typeof NodeStatusSchema>

export const DeviceStatusSchema = z.enum(['INITIALIZING', 'OK', 'WARNING', 'ERROR', 'DISCONNECTED'])
export type DeviceStatus = z.infer<typeof DeviceStatusSchema>

export const NodeInfoSchema = z.object({
  id: z.string(),
  connected: z.boolean(),
  driver: z.string(),
  host: z.string(),
  port: z.number(),
  enabled: z.boolean(),
  status: NodeStatusSchema,
  last_error: z.string().nullable().optional(),
}).passthrough()
export type TerraNode = z.infer<typeof NodeInfoSchema>

export const DeviceStateSchema = z.object({
  device_id: z.string().nullable().optional(),
  state: z.string().nullable().optional(),
  raw_value: z.number().nullable().optional(),
  value: z.number().nullable().optional(),
  moisture_percent: z.number().nullable().optional(),
  temperature: z.number().nullable().optional(),
  pressure: z.number().nullable().optional(),
  altitude: z.number().nullable().optional(),
  angle: z.number().nullable().optional(),
  timestamp: z.number().nullable().optional(),
  status: z.string().nullable().optional(),
}).passthrough()
export type DeviceState = z.infer<typeof DeviceStateSchema>

export const DeviceCategorySchema = z.enum(['sensor', 'actuator'])
export type DeviceCategory = z.infer<typeof DeviceCategorySchema>

export const DeviceSchema = z.object({
  id: z.string(),
  type: z.string(),
  category: z.enum(['sensor', 'actuator']).optional().default('sensor'),
  node_id: z.string(),
  status: DeviceStatusSchema,
  control_mode: ControlModeSchema,
  override_active: z.boolean(),
  current_state: DeviceStateSchema,
}).passthrough()
export type Device = z.infer<typeof DeviceSchema>

export function isSensor(device: Device): boolean {
  return device.category === 'sensor'
}

export function isActuator(device: Device): boolean {
  return device.category === 'actuator'
}

export const HealthSchema = z.object({
  status: z.string().optional().default('OK'),
  total_nodes: z.number().optional().default(0),
  connected_nodes: z.number().optional().default(0),
  total_devices: z.number().optional().default(0),
  total_batteries: z.number().optional().default(0),
  connected_batteries: z.number().optional().default(0),
  batteries_with_faults: z.number().optional().default(0),
  message: z.string().nullable().optional(),
  report: z.record(z.string(), z.unknown()).optional(),
  nodes: z.record(z.string(), z.unknown()).optional(),
  devices: z.record(z.string(), z.unknown()).optional(),
}).passthrough()
export type Health = z.infer<typeof HealthSchema>

export const OverrideSchema = z.object({
  device_id: z.string(),
  mode: ControlModeSchema,
  last_action: z.string().nullable().optional(),
  override_source: z.string().nullable().optional(),
  set_at: z.number(),
  expires_at: z.number().nullable().optional(),
})
export type Override = z.infer<typeof OverrideSchema>

export const CommandPayloadSchema = z.object({
  action: z.string(),
  params: z.record(z.string(), z.unknown()).optional(),
  target_mode: ControlModeSchema.optional(),
  user_id: z.string().optional(),
  ttl_seconds: z.number().nullable().optional(),
})
export type CommandPayload = z.infer<typeof CommandPayloadSchema>

export const CommandResultSchema = z.object({
  success: z.boolean(),
  device_id: z.string(),
  applied_action: z.string(),
  current_mode: ControlModeSchema,
  message: z.string(),
  state_payload: DeviceStateSchema,
})
export type CommandResult = z.infer<typeof CommandResultSchema>

export const RawPinCommandSchema = z.object({
  command_type: z.enum(['digital_write', 'analog_write']),
  pin: z.string(),
  value: z.number(),
})
export type RawPinPayload = z.infer<typeof RawPinCommandSchema>

/* History Schemas */

export const HistoryTableCategorySchema = z.enum([
  'measurements',
  'batteries',
  'actuators',
  'nodes',
  'schedules',
  'events',
])
export type HistoryTableCategory = z.infer<typeof HistoryTableCategorySchema>

export const FilteredStatsSchema = z.object({
  count: z.number(),
  min_value: z.number().nullable().optional(),
  max_value: z.number().nullable().optional(),
  avg_value: z.number().nullable().optional(),
  min_voltage: z.number().nullable().optional(),
  max_voltage: z.number().nullable().optional(),
  max_delta_mv: z.number().nullable().optional(),
  first_timestamp: z.number().nullable().optional(),
  last_timestamp: z.number().nullable().optional(),
  error_count: z.number().nullable().optional(),
}).passthrough()
export type FilteredStats = z.infer<typeof FilteredStatsSchema>

export const MeasurementRecordSchema = z.object({
  id: z.number(),
  timestamp: z.number(),
  device_id: z.string(),
  value: z.number().nullable().optional(),
  unit: z.string().nullable().optional(),
  status: z.string(),
})
export type MeasurementRecord = z.infer<typeof MeasurementRecordSchema>

export const PaginatedMeasurementsSchema = z.object({
  total: z.number(),
  limit: z.number(),
  offset: z.number(),
  data: z.array(MeasurementRecordSchema),
  stats: FilteredStatsSchema.nullable().optional(),
})
export type PaginatedMeasurements = z.infer<typeof PaginatedMeasurementsSchema>

export const ActuatorHistoryRecordSchema = z.object({
  id: z.number(),
  timestamp: z.number(),
  device_id: z.string(),
  state: z.string(),
  source: z.string().nullable().optional(),
  user_id: z.string().nullable().optional(),
})
export type ActuatorHistoryRecord = z.infer<typeof ActuatorHistoryRecordSchema>

export const PaginatedActuatorsSchema = z.object({
  total: z.number(),
  limit: z.number(),
  offset: z.number(),
  data: z.array(ActuatorHistoryRecordSchema),
  stats: FilteredStatsSchema.nullable().optional(),
})
export type PaginatedActuators = z.infer<typeof PaginatedActuatorsSchema>

export const NodeHistoryRecordSchema = z.object({
  id: z.number(),
  timestamp: z.number(),
  node_id: z.string(),
  host: z.string(),
  port: z.number(),
  driver: z.string(),
  event: z.string(),
})
export type NodeHistoryRecord = z.infer<typeof NodeHistoryRecordSchema>

export const PaginatedNodesSchema = z.object({
  total: z.number(),
  limit: z.number(),
  offset: z.number(),
  data: z.array(NodeHistoryRecordSchema),
  stats: FilteredStatsSchema.nullable().optional(),
})
export type PaginatedNodes = z.infer<typeof PaginatedNodesSchema>

export const EventRecordSchema = z.object({
  id: z.number(),
  timestamp: z.number(),
  topic: z.string(),
  sender: z.string(),
  payload: z.string(),
})
export type EventRecord = z.infer<typeof EventRecordSchema>

export const PaginatedEventsSchema = z.object({
  total: z.number(),
  limit: z.number(),
  offset: z.number(),
  data: z.array(EventRecordSchema),
  stats: FilteredStatsSchema.nullable().optional(),
})
export type PaginatedEvents = z.infer<typeof PaginatedEventsSchema>

export const ScheduleHistoryRecordSchema = z.object({
  id: z.number(),
  timestamp: z.number(),
  schedule_id: z.string(),
  device_id: z.string(),
  action: z.string(),
  event_type: z.string(),
  duration: z.number().nullable().optional(),
  status: z.string(),
})
export type ScheduleHistoryRecord = z.infer<typeof ScheduleHistoryRecordSchema>

export const PaginatedSchedulesHistorySchema = z.object({
  total: z.number(),
  limit: z.number(),
  offset: z.number(),
  data: z.array(ScheduleHistoryRecordSchema),
  stats: FilteredStatsSchema.nullable().optional(),
})
export type PaginatedSchedulesHistory = z.infer<typeof PaginatedSchedulesHistorySchema>

export const HistorySummarySchema = z.object({
  measurements: z.number(),
  batteries: z.number(),
  actuators: z.number(),
  nodes: z.number(),
  schedules: z.number(),
  events: z.number(),
})
export type HistorySummary = z.infer<typeof HistorySummarySchema>

export const SeriesPointSchema = z.object({
  timestamp: z.number(),
  avg: z.number(),
  min: z.number(),
  max: z.number(),
  count: z.number(),
})
export type SeriesPoint = z.infer<typeof SeriesPointSchema>

export const DeviceSeriesItemSchema = z.object({
  device_id: z.string(),
  unit: z.string(),
  points: z.array(SeriesPointSchema),
})
export type DeviceSeriesItem = z.infer<typeof DeviceSeriesItemSchema>

export const MeasurementSeriesResponseSchema = z.object({
  bucket_seconds: z.number(),
  total_raw_points: z.number(),
  series: z.array(DeviceSeriesItemSchema),
})
export type MeasurementSeriesResponse = z.infer<typeof MeasurementSeriesResponseSchema>

export const DiskUsageSchema = z.object({
  db_bytes: z.number(),
  wal_bytes: z.number(),
  shm_bytes: z.number(),
  total_bytes: z.number(),
})
export type DiskUsage = z.infer<typeof DiskUsageSchema>

export const TableStatItemSchema = z.object({
  count: z.number(),
  first_timestamp: z.number().nullable().optional(),
  last_timestamp: z.number().nullable().optional(),
  last_24h_count: z.number().optional().default(0),
})
export type TableStatItem = z.infer<typeof TableStatItemSchema>

export const SensorInventoryItemSchema = z.object({
  id: z.string(),
  count: z.number(),
  error_count: z.number().optional().default(0),
  unit: z.string().optional().default(''),
  min_value: z.number().nullable().optional(),
  max_value: z.number().nullable().optional(),
  first_timestamp: z.number().nullable().optional(),
  last_timestamp: z.number().nullable().optional(),
  is_orphan: z.boolean().optional().default(false),
})
export type SensorInventoryItem = z.infer<typeof SensorInventoryItemSchema>

export const BatteryInventoryItemSchema = z.object({
  id: z.string(),
  provider: z.string().optional().default('unknown'),
  count: z.number(),
  fault_count: z.number().optional().default(0),
  first_timestamp: z.number().nullable().optional(),
  last_timestamp: z.number().nullable().optional(),
  is_orphan: z.boolean().optional().default(false),
})
export type BatteryInventoryItem = z.infer<typeof BatteryInventoryItemSchema>

export const EntityInventoryItemSchema = z.object({
  id: z.string(),
  count: z.number(),
  first_timestamp: z.number().nullable().optional(),
  last_timestamp: z.number().nullable().optional(),
  is_orphan: z.boolean().optional().default(false),
})
export type EntityInventoryItem = z.infer<typeof EntityInventoryItemSchema>

export const StorageStatsSchema = z.object({
  disk: DiskUsageSchema,
  total_records: z.number(),
  last_24h_records: z.number(),
  anomaly_counts: z.object({
    measurement_errors: z.number().default(0),
    battery_faults: z.number().default(0),
    orphan_sensors: z.number().default(0),
    orphan_batteries: z.number().default(0),
    orphan_actuators: z.number().default(0),
  }),
  retention: z.object({
    data_retention_days: z.number(),
    db_auto_purge: z.boolean(),
  }),
  tables: z.record(z.string(), TableStatItemSchema),
  sensors: z.array(SensorInventoryItemSchema).default([]),
  batteries: z.array(BatteryInventoryItemSchema).default([]),
  actuators: z.array(EntityInventoryItemSchema).default([]),
  nodes: z.array(EntityInventoryItemSchema).default([]),
}).passthrough()
export type StorageStats = z.infer<typeof StorageStatsSchema>

export const DeleteBreakdownItemSchema = z.object({
  table: z.string(),
  matched_count: z.number(),
  deleted_count: z.number().optional(),
  first_timestamp: z.number().nullable().optional(),
  last_timestamp: z.number().nullable().optional(),
  entities: z.array(z.object({ entity: z.string(), count: z.number() })).optional().default([]),
})
export type DeleteBreakdownItem = z.infer<typeof DeleteBreakdownItemSchema>

export const DeleteHistoryResponseSchema = z.object({
  dry_run: z.boolean(),
  total_matched: z.number(),
  total_deleted: z.number(),
  breakdown: z.array(DeleteBreakdownItemSchema),
}).passthrough()
export type DeleteHistoryResponse = z.infer<typeof DeleteHistoryResponseSchema>

export const CompactHistoryResponseSchema = z.object({
  dry_run: z.boolean(),
  table: z.string(),
  cutoff_timestamp: z.number(),
  bucket_seconds: z.number(),
  rows_before: z.number(),
  rows_after: z.number(),
  rows_saved: z.number(),
}).passthrough()
export type CompactHistoryResponse = z.infer<typeof CompactHistoryResponseSchema>

export const RenameEntityResponseSchema = z.object({
  dry_run: z.boolean(),
  table: z.string(),
  old_id: z.string(),
  new_id: z.string(),
  matched_count: z.number(),
  updated_count: z.number(),
  first_timestamp: z.number().nullable().optional(),
  last_timestamp: z.number().nullable().optional(),
}).passthrough()
export type RenameEntityResponse = z.infer<typeof RenameEntityResponseSchema>

export const MaintenanceResponseSchema = z.object({
  success: z.boolean(),
  action: z.string(),
  disk_before: DiskUsageSchema,
  disk_after: DiskUsageSchema,
  reclaimed_bytes: z.number(),
  message: z.string(),
}).passthrough()
export type MaintenanceResponse = z.infer<typeof MaintenanceResponseSchema>

export const PurgeHistoryResponseSchema = z.object({
  success: z.boolean(),
  retention_days: z.number(),
  tables: z.array(z.string()).optional(),
  total_deleted: z.number().optional(),
  deleted_by_table: z.record(z.string(), z.number()).optional(),
  message: z.string(),
}).passthrough()
export type PurgeHistoryResponse = z.infer<typeof PurgeHistoryResponseSchema>

/* Active Schedule Schemas */

export const ScheduleStateSchema = z.object({
  id: z.string(),
  enabled: z.boolean(),
  device: z.string().optional().nullable(),
  command: z.string().optional().nullable(),
  args: z.record(z.string(), z.unknown()).optional().nullable(),
  stop_command: z.string().nullable().optional(),
  stop_args: z.record(z.string(), z.unknown()).optional().nullable(),
  duration_seconds: z.number().optional().default(0),
  is_duration_active: z.boolean().optional().default(false),
  run_on_start: z.boolean().optional().default(false),
  time: z.string().nullable().optional(),
  interval: z.number().nullable().optional(),
  cron: z.string().nullable().optional(),
  days: z.array(z.string()).nullable().optional(),
  last_run_timestamp: z.number().nullable().optional(),
}).passthrough()
export type ScheduleState = z.infer<typeof ScheduleStateSchema>

export const TriggerResponseSchema = z.object({
  success: z.boolean(),
  schedule_id: z.string(),
  message: z.string(),
}).passthrough()
export type TriggerResponse = z.infer<typeof TriggerResponseSchema>

/* Sensor Rules Schemas */

export const RuleConditionSchema = z.object({
  device: z.string(),
  property: z.string().optional().default('value'),
  operator: z.string(),
  value: z.unknown(),
}).passthrough()
export type RuleCondition = z.infer<typeof RuleConditionSchema>

export const RuleActionSchema = z.object({
  device: z.string().optional().nullable(),
  command: z.string().optional().nullable(),
  args: z.record(z.string(), z.unknown()).optional().nullable(),
  type: z.string().optional().nullable(),
  channel: z.string().optional().nullable(),
  webhook_id: z.string().optional().nullable(),
  title: z.string().optional().nullable(),
  message: z.string().optional().nullable(),
}).passthrough()
export type RuleAction = z.infer<typeof RuleActionSchema>

export const RuleStateSchema = z.object({
  id: z.string(),
  enabled: z.boolean(),
  condition: RuleConditionSchema,
  actions: z.array(RuleActionSchema),
  retrigger: z.boolean().optional().default(false),
  cooldown: z.number().optional().nullable(),
  recovery_message: z.string().optional().nullable(),
  is_triggered: z.boolean().optional().default(false),
  last_sensor_value: z.unknown().optional().nullable(),
}).passthrough()
export type RuleState = z.infer<typeof RuleStateSchema>

/* Firmware Studio Schemas */

export const BoardProfileSchema = z.object({
  fqbn: z.string(),
  name: z.string().optional().nullable(),
  architecture: z.string().optional().nullable(),
  flash_size: z.string().optional().nullable(),
})
export type BoardProfile = z.infer<typeof BoardProfileSchema>

export const ParameterOptionSchema = z.object({
  value: z.union([z.string(), z.number()]),
  label: z.string(),
})
export type ParameterOption = z.infer<typeof ParameterOptionSchema>

export const ParameterConditionSchema = z.object({
  param: z.string(),
  equals: z.union([z.string(), z.number(), z.boolean()]),
})
export type ParameterCondition = z.infer<typeof ParameterConditionSchema>

export const FirmwareParameterSchema = z.object({
  id: z.string(),
  label: z.string(),
  type: z.enum([
    'string',
    'password',
    'secret',
    'ip',
    'port',
    'number',
    'boolean',
    'select',
    'pin',
    'interval',
  ]),
  required: z.boolean().optional().default(true),
  default: z.unknown().optional().nullable(),
  sensitive: z.boolean().optional().default(false),
  description: z.string().optional().nullable(),
  min: z.number().optional().nullable(),
  max: z.number().optional().nullable(),
  step: z.number().optional().nullable(),
  min_length: z.number().optional().nullable(),
  max_length: z.number().optional().nullable(),
  options: z.array(ParameterOptionSchema).optional().nullable(),
  validation_regex: z.string().optional().nullable(),
  visible_when: ParameterConditionSchema.optional().nullable(),
})
export type FirmwareParameter = z.infer<typeof FirmwareParameterSchema>

export const FirmwareDependencySchema = z.object({
  name: z.string(),
  version: z.string().optional().nullable(),
})

export const FirmwareBuildOptionsSchema = z.object({
  optimize: z.boolean().optional().default(true),
  cpu_freq: z.number().optional().nullable(),
  flash_mode: z.string().optional().nullable(),
})

export const PrebuiltTemplateStatusSchema = z.object({
  template_id: z.string(),
  template_name: z.string().optional(),
  template_version: z.string().optional(),
  fqbn: z.string().optional(),
  available: z.boolean(),
  filename: z.string(),
  size_bytes: z.number().nullable().optional(),
  sha256: z.string().nullable().optional(),
  config_offset: z.number().nullable().optional(),
  crc_valid: z.boolean().optional(),
  valid: z.boolean().optional(),
  error: z.string().nullable().optional(),
}).passthrough()
export type PrebuiltTemplateStatus = z.infer<typeof PrebuiltTemplateStatusSchema>

export const PrebuiltStatusResponseSchema = z.object({
  engine: z.string(),
  requires_local_compiler: z.boolean(),
  prebuilt_dir: z.string().optional(),
  templates: z.array(PrebuiltTemplateStatusSchema),
}).passthrough()
export type PrebuiltStatusResponse = z.infer<typeof PrebuiltStatusResponseSchema>

export const GitHubPrebuiltSyncResponseSchema = z.object({
  repo: z.string(),
  tag: z.string(),
  synced: z.array(PrebuiltTemplateStatusSchema),
  errors: z.array(z.object({ template_id: z.string(), error: z.string() })),
}).passthrough()
export type GitHubPrebuiltSyncResponse = z.infer<typeof GitHubPrebuiltSyncResponseSchema>

export const FirmwareManifestSchema = z.object({
  id: z.string(),
  name: z.string(),
  description: z.string(),
  version: z.string(),
  category: z.string().optional().default('firmata'),
  author: z.string().optional().nullable(),
  board: BoardProfileSchema,
  upload_methods: z.array(z.string()).optional().default(['web_serial', 'binary_download', 'source_download']),
  parameters: z.array(FirmwareParameterSchema).optional().default([]),
  dependencies: z.array(FirmwareDependencySchema).optional().default([]),
  build: FirmwareBuildOptionsSchema.optional().default({ optimize: true }),
  readme: z.string().optional().nullable(),
  prebuilt: PrebuiltTemplateStatusSchema.optional().nullable(),
})
export type FirmwareManifest = z.infer<typeof FirmwareManifestSchema>

export const BuildRecordSchema = z.object({
  id: z.string(),
  timestamp: z.number(),
  template_id: z.string(),
  template_version: z.string(),
  target_fqbn: z.string(),
  status: z.string(),
  status_message: z.string().optional().nullable(),
  compiler_output: z.string().optional().nullable(),
  binary_filename: z.string().optional().nullable(),
  binary_size_bytes: z.number().optional().nullable(),
  checksum_sha256: z.string().optional().nullable(),
  completed_at: z.number().optional().nullable(),
  public_params: z.record(z.string(), z.unknown()).optional().nullable(),
  generated_files_count: z.number().optional(),
})
export type BuildRecord = z.infer<typeof BuildRecordSchema>

export const PaginatedFirmwareHistorySchema = z.object({
  total: z.number(),
  limit: z.number(),
  offset: z.number(),
  builds: z.array(BuildRecordSchema),
})
export type PaginatedFirmwareHistory = z.infer<typeof PaginatedFirmwareHistorySchema>

/* Battery Monitoring Schemas (Multi-Provider Read-Only) */

export const BatteryStatusSchema = z.enum([
  'CONNECTED',
  'DISCONNECTED',
  'RECONNECTING',
  'ERROR',
  'DISABLED',
])
export type BatteryStatus = z.infer<typeof BatteryStatusSchema>

export const ChargeStateSchema = z.enum(['charging', 'discharging', 'idle'])
export type ChargeState = z.infer<typeof ChargeStateSchema>

export const BatteryProtectionFlagSchema = z.object({
  bit: z.number(),
  code: z.string(),
  description_es: z.string(),
  description_en: z.string(),
  severity: z.enum(['info', 'warning', 'critical']).default('warning'),
  is_fault: z.boolean().default(true),
})
export type BatteryProtectionFlag = z.infer<typeof BatteryProtectionFlagSchema>

export const BatteryMosfetStateSchema = z.object({
  charge_enabled: z.boolean(),
  discharge_enabled: z.boolean(),
  heating_enabled: z.boolean().optional().default(false),
  high_current_scale_10x: z.boolean().optional().default(false),
  raw_byte: z.number().nullable().optional(),
})
export type BatteryMosfetState = z.infer<typeof BatteryMosfetStateSchema>

export const BatteryCellMetricsSchema = z.object({
  voltages_mv: z.array(z.number()),
  voltages_v: z.array(z.number()),
  cell_count: z.number(),
  min_mv: z.number(),
  max_mv: z.number(),
  avg_mv: z.number(),
  delta_mv: z.number(),
  min_cell_index: z.number(),
  max_cell_index: z.number(),
  balancing_cells: z.array(z.number()).optional().default([]),
})
export type BatteryCellMetrics = z.infer<typeof BatteryCellMetricsSchema>

export const BatteryTelemetrySchema = z.object({
  soc_percent: z.number(),
  voltage_v: z.number(),
  current_a: z.number().default(0),
  power_w: z.number().default(0),
  charge_state: ChargeStateSchema.default('idle'),
  remaining_capacity_ah: z.number().nullable().optional(),
  nominal_capacity_ah: z.number().nullable().optional(),
  full_charge_capacity_ah: z.number().nullable().optional(),
  soh_percent: z.number().nullable().optional(),
  estimated_remaining_hours: z.number().nullable().optional(),
  cycle_count: z.number().nullable().optional(),
  temperatures_c: z.array(z.number()).optional().default([]),
  min_temperature_c: z.number().nullable().optional(),
  max_temperature_c: z.number().nullable().optional(),
  mosfet: BatteryMosfetStateSchema.nullable().optional(),
  cells: BatteryCellMetricsSchema.nullable().optional(),
  balance_active: z.boolean().optional().default(false),
  balancing_cells: z.array(z.number()).optional().default([]),
  protection_mask: z.number().optional().default(0),
  active_protections: z.array(BatteryProtectionFlagSchema).optional().default([]),
  has_fault: z.boolean().optional().default(false),
  fault_count: z.number().optional().default(0),
  hardware_name: z.string().nullable().optional(),
  software_version: z.string().nullable().optional(),
  production_date: z.string().nullable().optional(),
}).passthrough()
export type BatteryTelemetry = z.infer<typeof BatteryTelemetrySchema>

export const BatteryHealthSchema = z.object({
  connected: z.boolean(),
  last_read_at: z.number().nullable().optional(),
  last_error: z.string().nullable().optional(),
  consecutive_errors: z.number().optional().default(0),
  frames_received: z.number().optional().default(0),
  checksum_errors: z.number().optional().default(0),
  details: z.record(z.string(), z.unknown()).optional().default({}),
}).passthrough()
export type BatteryHealth = z.infer<typeof BatteryHealthSchema>

export const BatteryProviderCapabilitiesSchema = z.object({
  supports_cells: z.boolean().optional().default(false),
  supports_temperatures: z.boolean().optional().default(false),
  supports_protections: z.boolean().optional().default(false),
  supports_mosfet_status: z.boolean().optional().default(false),
  supports_scan: z.boolean().optional().default(false),
  read_only: z.boolean().optional().default(true),
}).passthrough()
export type BatteryProviderCapabilities = z.infer<typeof BatteryProviderCapabilitiesSchema>

export const BatterySnapshotSchema = z.object({
  id: z.string(),
  name: z.string(),
  provider: z.string(),
  status: BatteryStatusSchema,
  enabled: z.boolean().optional().default(true),
  poll_interval: z.number().optional().default(30),
  timestamp: z.number().nullable().optional(),
  timestamp_utc: z.string().nullable().optional(),
  telemetry: BatteryTelemetrySchema.nullable().optional(),
  health: BatteryHealthSchema,
  capabilities: BatteryProviderCapabilitiesSchema.optional(),
}).passthrough()
export type BatterySnapshot = z.infer<typeof BatterySnapshotSchema>

export const BatteryProviderFieldSchema = z.object({
  id: z.string(),
  label: z.string(),
  type: z.enum(['string', 'password', 'secret', 'number', 'boolean', 'select', 'url', 'mac']),
  required: z.boolean().optional().default(false),
  default: z.unknown().optional().nullable(),
  sensitive: z.boolean().optional().default(false),
  placeholder: z.string().optional().nullable(),
  description: z.string().optional().nullable(),
  min: z.number().optional().nullable(),
  max: z.number().optional().nullable(),
  step: z.number().optional().nullable(),
  options: z.array(ParameterOptionSchema).optional().nullable(),
  visible_when: ParameterConditionSchema.optional().nullable(),
})
export type BatteryProviderField = z.infer<typeof BatteryProviderFieldSchema>

export const BatteryProviderMetaSchema = z.object({
  id: z.string(),
  name: z.string(),
  description: z.string(),
  transport: z.string(),
  capabilities: BatteryProviderCapabilitiesSchema,
  config_fields: z.array(BatteryProviderFieldSchema).optional().default([]),
}).passthrough()
export type BatteryProviderMeta = z.infer<typeof BatteryProviderMetaSchema>

export const DiscoveredBatteryDeviceSchema = z.object({
  address: z.string(),
  name: z.string().nullable().optional(),
  rssi: z.number().nullable().optional(),
  service_uuids: z.array(z.string()).optional().default([]),
  is_known_vendor: z.boolean().optional().default(false),
  vendor_hint: z.string().nullable().optional(),
})
export type DiscoveredBatteryDevice = z.infer<typeof DiscoveredBatteryDeviceSchema>

export const BatteryHistoryRecordSchema = z.object({
  id: z.number(),
  timestamp: z.number(),
  battery_id: z.string(),
  provider: z.string(),
  soc_percent: z.number(),
  voltage_v: z.number(),
  current_a: z.number(),
  power_w: z.number(),
  remaining_ah: z.number().nullable().optional(),
  temperature_c: z.number().nullable().optional(),
  cell_min_mv: z.number().nullable().optional(),
  cell_max_mv: z.number().nullable().optional(),
  cell_delta_mv: z.number().nullable().optional(),
  charge_state: z.string(),
  has_fault: z.number(),
  protection_mask: z.number(),
})
export type BatteryHistoryRecord = z.infer<typeof BatteryHistoryRecordSchema>

export const PaginatedBatteriesHistorySchema = z.object({
  total: z.number(),
  limit: z.number(),
  offset: z.number(),
  data: z.array(BatteryHistoryRecordSchema),
  stats: FilteredStatsSchema.nullable().optional(),
})
export type PaginatedBatteriesHistory = z.infer<typeof PaginatedBatteriesHistorySchema>

