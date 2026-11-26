from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Any, Dict, List, Literal, Optional, Union
from pydantic import BaseModel, ConfigDict, Field


class BatteryStatus(str, Enum):
    CONNECTED = "CONNECTED"
    DISCONNECTED = "DISCONNECTED"
    RECONNECTING = "RECONNECTING"
    ERROR = "ERROR"
    DISABLED = "DISABLED"


class ChargeState(str, Enum):
    CHARGING = "charging"
    DISCHARGING = "discharging"
    IDLE = "idle"


class ProviderFieldOption(BaseModel):
    value: Union[str, int, float]
    label: str


class ProviderFieldCondition(BaseModel):
    param: str
    equals: Union[str, int, float, bool]


class ProviderConfigField(BaseModel):
    """Declarative configuration field descriptor rendered dynamically in System Manager."""

    id: str
    label: str
    type: Literal["string", "password", "secret", "number", "boolean", "select", "url", "mac"]
    required: bool = False
    default: Optional[Any] = None
    sensitive: bool = False
    placeholder: Optional[str] = None
    description: Optional[str] = None
    min: Optional[float] = None
    max: Optional[float] = None
    step: Optional[float] = None
    options: Optional[List[ProviderFieldOption]] = None
    visible_when: Optional[ProviderFieldCondition] = None


class BatteryProviderCapabilities(BaseModel):
    supports_cells: bool = False
    supports_temperatures: bool = False
    supports_protections: bool = False
    supports_mosfet_status: bool = False
    supports_scan: bool = False
    read_only: bool = True


class BatteryProviderMeta(BaseModel):
    """Metadata describing a registered battery monitoring provider."""

    id: str
    name: str
    description: str
    transport: Literal["ble", "http", "mock", "mqtt", "serial", "cloud"]
    capabilities: BatteryProviderCapabilities = Field(default_factory=BatteryProviderCapabilities)
    config_fields: List[ProviderConfigField] = Field(default_factory=list)


class BatteryProtectionFlag(BaseModel):
    bit: int = Field(ge=0, le=31)
    code: str
    description_es: str
    description_en: str
    severity: Literal["info", "warning", "critical"] = "warning"
    is_fault: bool = True


class BatteryMosfetState(BaseModel):
    charge_enabled: bool
    discharge_enabled: bool
    heating_enabled: bool = False
    high_current_scale_10x: bool = False
    raw_byte: Optional[int] = None


class BatteryCellMetrics(BaseModel):
    voltages_mv: List[int]
    voltages_v: List[float]
    cell_count: int
    min_mv: int
    max_mv: int
    avg_mv: float
    delta_mv: int
    min_cell_index: int = Field(ge=1)
    max_cell_index: int = Field(ge=1)
    balancing_cells: List[int] = Field(default_factory=list)


class BatteryTelemetry(BaseModel):
    """Normalized vendor-agnostic battery telemetry model."""

    model_config = ConfigDict(extra="ignore")

    soc_percent: float = Field(ge=0.0, le=100.0)
    voltage_v: float
    current_a: float = 0.0
    power_w: float = 0.0
    charge_state: ChargeState = ChargeState.IDLE
    remaining_capacity_ah: Optional[float] = None
    nominal_capacity_ah: Optional[float] = None
    full_charge_capacity_ah: Optional[float] = None
    soh_percent: Optional[float] = Field(default=None, ge=0.0, le=100.0)
    estimated_remaining_hours: Optional[float] = None
    cycle_count: Optional[int] = Field(default=None, ge=0)
    temperatures_c: List[float] = Field(default_factory=list)
    min_temperature_c: Optional[float] = None
    max_temperature_c: Optional[float] = None
    mosfet: Optional[BatteryMosfetState] = None
    cells: Optional[BatteryCellMetrics] = None
    balance_active: bool = False
    balancing_cells: List[int] = Field(default_factory=list)
    protection_mask: int = 0
    active_protections: List[BatteryProtectionFlag] = Field(default_factory=list)
    has_fault: bool = False
    fault_count: int = 0
    hardware_name: Optional[str] = None
    software_version: Optional[str] = None
    production_date: Optional[str] = None


class BatteryHealth(BaseModel):
    connected: bool
    last_read_at: Optional[float] = None
    last_error: Optional[str] = None
    consecutive_errors: int = 0
    frames_received: int = 0
    checksum_errors: int = 0
    details: Dict[str, Any] = Field(default_factory=dict)


class BatterySnapshot(BaseModel):
    """Unified battery status + telemetry snapshot served by REST API."""

    id: str
    name: str
    provider: str
    status: BatteryStatus
    enabled: bool = True
    poll_interval: int = 30
    timestamp: Optional[float] = None
    timestamp_utc: Optional[datetime] = None
    telemetry: Optional[BatteryTelemetry] = None
    health: BatteryHealth
    capabilities: BatteryProviderCapabilities = Field(default_factory=BatteryProviderCapabilities)


class DiscoveredBatteryDevice(BaseModel):
    """Candidate battery discovered during an active provider scan (e.g. BLE)."""

    address: str
    name: Optional[str] = None
    rssi: Optional[int] = None
    service_uuids: List[str] = Field(default_factory=list)
    is_known_vendor: bool = False
    vendor_hint: Optional[str] = None


# Canonical evaluatable properties exposed to RuleEngine & ConfigValidator
BATTERY_PROPERTIES: Dict[str, str] = {
    "soc": "Nivel de carga SOC (%)",
    "value": "Nivel de carga principal SOC (%)",
    "voltage": "Voltaje total del pack (V)",
    "current": "Corriente (+ carga / - descarga) (A)",
    "power": "Potencia instantánea (W)",
    "remaining_ah": "Capacidad restante (Ah)",
    "nominal_ah": "Capacidad nominal (Ah)",
    "soh": "Salud de batería SOH (%)",
    "estimated_hours": "Autonomía / tiempo estimado (h)",
    "cycle_count": "Ciclos de carga acumulados",
    "temperature": "Temperatura principal / máx. NTC (°C)",
    "max_temperature": "Temperatura máxima NTC (°C)",
    "min_temperature": "Temperatura mínima NTC (°C)",
    "cell_min_mv": "Voltaje mínimo de celda (mV)",
    "cell_max_mv": "Voltaje máximo de celda (mV)",
    "cell_delta_mv": "Desbalanceo entre celdas Δ (mV)",
    "has_fault": "Fallo / alarma BMS activa (0 = No, 1 = Sí)",
    "fault_count": "Número de alarmas BMS activas",
    "charge_mos": "Estado MOSFET de carga (0 = OFF, 1 = ON)",
    "discharge_mos": "Estado MOSFET de descarga (0 = OFF, 1 = ON)",
    "charge_state": "Estado de flujo (charging / discharging / idle)",
}
