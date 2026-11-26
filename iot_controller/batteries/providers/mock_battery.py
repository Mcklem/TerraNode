"""
Simulated LiFePO4 battery provider for local development, demos, and automated testing.
"""

from __future__ import annotations

import math
import time
from typing import Any, Dict, List, Optional

from batteries.models import (
    BatteryCellMetrics,
    BatteryHealth,
    BatteryMosfetState,
    BatteryProtectionFlag,
    BatteryProviderCapabilities,
    BatteryProviderMeta,
    BatteryTelemetry,
    ChargeState,
    ProviderConfigField,
    ProviderFieldOption,
)
from batteries.providers.base import BaseBatteryProvider


class MockBatteryProvider(BaseBatteryProvider):
    """Realistic read-only simulated LiFePO4 BMS (4S/8S/16S) for testing and demos."""

    def __init__(self, battery_id: str, config: Dict[str, Any]) -> None:
        super().__init__(battery_id, config)
        self.cell_count: int = max(1, min(int(self.config.get("cell_count", 4)), 16))
        self.nominal_capacity_ah: float = max(1.0, float(self.config.get("nominal_capacity_ah", 100.0)))
        self.soc_percent: float = max(0.0, min(100.0, float(self.config.get("initial_soc", 78.0))))
        self.mode: str = str(self.config.get("mode", "cycle")).lower().strip()
        self.simulate_fault: bool = bool(self.config.get("simulate_fault", False))
        self.cycle_count: int = max(0, int(self.config.get("cycle_count", 42)))

        self._connected: bool = False
        self._tick: int = 0
        self._direction: float = -1.0 if self.mode == "discharging" else 1.0
        self._last_read_at: Optional[float] = None

    @classmethod
    def metadata(cls) -> BatteryProviderMeta:
        return BatteryProviderMeta(
            id="mock",
            name="Batería Simulada LiFePO4 (Mock)",
            description=(
                "Simulador realista de pack LiFePO4 con voltajes por celda, curvas de carga/descarga, "
                "temperaturas NTC y protecciones opcionales para desarrollo y pruebas de reglas."
            ),
            transport="mock",
            capabilities=BatteryProviderCapabilities(
                supports_cells=True,
                supports_temperatures=True,
                supports_protections=True,
                supports_mosfet_status=True,
                supports_scan=False,
                read_only=True,
            ),
            config_fields=[
                ProviderConfigField(
                    id="cell_count",
                    label="Número de celdas en serie",
                    type="select",
                    required=True,
                    default=4,
                    options=[
                        ProviderFieldOption(value=4, label="4S (12.8V LiFePO4)"),
                        ProviderFieldOption(value=8, label="8S (25.6V LiFePO4)"),
                        ProviderFieldOption(value=16, label="16S (51.2V LiFePO4)"),
                    ],
                ),
                ProviderConfigField(
                    id="nominal_capacity_ah",
                    label="Capacidad nominal (Ah)",
                    type="number",
                    required=True,
                    default=100,
                    min=1,
                    max=1000,
                ),
                ProviderConfigField(
                    id="initial_soc",
                    label="SOC inicial (%)",
                    type="number",
                    required=True,
                    default=78,
                    min=0,
                    max=100,
                ),
                ProviderConfigField(
                    id="mode",
                    label="Perfil de simulación",
                    type="select",
                    required=True,
                    default="cycle",
                    options=[
                        ProviderFieldOption(value="cycle", label="Ciclo carga/descarga automático"),
                        ProviderFieldOption(value="charging", label="Cargando (solar)"),
                        ProviderFieldOption(value="discharging", label="Descargando (consumo)"),
                        ProviderFieldOption(value="static", label="Estático (SOC constante)"),
                    ],
                ),
                ProviderConfigField(
                    id="simulate_fault",
                    label="Simular alarma BMS activa",
                    type="boolean",
                    required=False,
                    default=False,
                    description="Activa una bandera de protección de prueba para validar reglas y alertas.",
                ),
            ],
        )

    @property
    def is_connected(self) -> bool:
        return self._connected

    async def connect(self) -> None:
        self._connected = True

    async def disconnect(self) -> None:
        self._connected = False

    async def read_telemetry(self) -> BatteryTelemetry:
        if not self._connected:
            await self.connect()

        self._tick += 1

        # Update simulated SOC smoothly
        if self.mode == "cycle":
            self.soc_percent += 0.5 * self._direction
            if self.soc_percent >= 98.0:
                self.soc_percent = 98.0
                self._direction = -1.0
            elif self.soc_percent <= 15.0:
                self.soc_percent = 15.0
                self._direction = 1.0
            current_a = round(8.5 * self._direction, 2)
        elif self.mode == "charging":
            self.soc_percent = min(100.0, self.soc_percent + 0.4)
            current_a = 10.2 if self.soc_percent < 100.0 else 0.0
        elif self.mode == "discharging":
            self.soc_percent = max(0.0, self.soc_percent - 0.4)
            current_a = -6.8 if self.soc_percent > 0.0 else 0.0
        else:
            current_a = 0.0

        soc = round(self.soc_percent, 1)
        # LiFePO4 approximate open-circuit cell voltage curve (3.00V .. 3.45V)
        base_cell_mv = int(round(3050 + (soc / 100.0) * 330))
        voltages_mv: List[int] = [
            base_cell_mv + int(round(math.sin(self._tick * 0.4 + idx) * 6))
            for idx in range(self.cell_count)
        ]
        min_mv = min(voltages_mv)
        max_mv = max(voltages_mv)
        voltage_v = round(sum(voltages_mv) / 1000.0, 2)
        power_w = round(voltage_v * current_a, 2)
        remaining_ah = round(self.nominal_capacity_ah * (soc / 100.0), 2)

        if current_a > 0:
            charge_state = ChargeState.CHARGING
            est_hours = round((self.nominal_capacity_ah - remaining_ah) / current_a, 2) if remaining_ah < self.nominal_capacity_ah else 0.0
        elif current_a < 0:
            charge_state = ChargeState.DISCHARGING
            est_hours = round(remaining_ah / abs(current_a), 2)
        else:
            charge_state = ChargeState.IDLE
            est_hours = None

        balancing = [voltages_mv.index(max_mv) + 1] if (max_mv - min_mv >= 8 and soc >= 90) else []
        t1 = round(23.5 + math.sin(self._tick * 0.2) * 1.2, 1)
        t2 = round(24.1 + math.cos(self._tick * 0.2) * 1.0, 1)
        temps = [t1, t2]

        protections: List[BatteryProtectionFlag] = []
        protection_mask = 0
        if self.simulate_fault:
            protection_mask = 1 << 6
            protections.append(
                BatteryProtectionFlag(
                    bit=6,
                    code="discharge_over_temperature",
                    description_es="Sobretemperatura en descarga (Simulada)",
                    description_en="Discharge over-temperature protection (Simulated)",
                    severity="critical",
                    is_fault=True,
                )
            )

        self._last_read_at = time.time()

        return BatteryTelemetry(
            soc_percent=soc,
            voltage_v=voltage_v,
            current_a=current_a,
            power_w=power_w,
            charge_state=charge_state,
            remaining_capacity_ah=remaining_ah,
            nominal_capacity_ah=self.nominal_capacity_ah,
            full_charge_capacity_ah=round(self.nominal_capacity_ah * 0.99, 2),
            soh_percent=99.0,
            estimated_remaining_hours=est_hours,
            cycle_count=self.cycle_count,
            temperatures_c=temps,
            min_temperature_c=min(temps),
            max_temperature_c=max(temps),
            mosfet=BatteryMosfetState(
                charge_enabled=True,
                discharge_enabled=not self.simulate_fault,
                heating_enabled=False,
                high_current_scale_10x=False,
                raw_byte=0x03 if not self.simulate_fault else 0x01,
            ),
            cells=BatteryCellMetrics(
                voltages_mv=voltages_mv,
                voltages_v=[round(v / 1000.0, 3) for v in voltages_mv],
                cell_count=self.cell_count,
                min_mv=min_mv,
                max_mv=max_mv,
                avg_mv=round(sum(voltages_mv) / self.cell_count, 1),
                delta_mv=max_mv - min_mv,
                min_cell_index=voltages_mv.index(min_mv) + 1,
                max_cell_index=voltages_mv.index(max_mv) + 1,
                balancing_cells=balancing,
            ),
            balance_active=bool(balancing),
            balancing_cells=balancing,
            protection_mask=protection_mask,
            active_protections=protections,
            has_fault=bool(protections),
            fault_count=len(protections),
            hardware_name=f"TerraNode-MockLiFePO4-{self.cell_count}S",
            software_version="v2.5",
            production_date="2026-01-15",
        )

    def health(self) -> BatteryHealth:
        return BatteryHealth(
            connected=self._connected,
            last_read_at=self._last_read_at,
            last_error=None,
            consecutive_errors=0,
            frames_received=self._tick,
            checksum_errors=0,
            details={"mode": self.mode, "cell_count": self.cell_count},
        )
