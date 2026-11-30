import time
from typing import Any, Dict, List, Optional
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select

from api.dependencies import get_battery_manager, get_database
from batteries.manager import BatteryManager
from batteries.models import (
    BatteryProviderMeta,
    BatterySnapshot,
    DiscoveredBatteryDevice,
)
from batteries.providers.base import BatteryProviderError
from batteries.registry import BATTERY_PROVIDER_REGISTRY
from storage.database import BatteryHistoryModel, Database

router = APIRouter(prefix="/api/v1/batteries", tags=["Batteries"])


class DiscoverBatteriesRequest(BaseModel):
    provider: str = Field(
        default="ecoworthy_ble",
        description="ID del proveedor a escanear (ej. 'ecoworthy_ble').",
    )
    timeout_s: float = Field(
        default=5.0,
        ge=1.0,
        le=15.0,
        description="Duración máxima del escaneo en segundos (1..15).",
    )
    name_filter: Optional[str] = Field(
        default=None,
        description="Filtro opcional por subcadena en el nombre anunciado.",
    )


class BatteryHistoryPoint(BaseModel):
    id: int
    timestamp: float
    battery_id: str
    provider: str
    soc_percent: float
    voltage_v: float
    current_a: float
    power_w: float
    remaining_ah: Optional[float] = None
    temperature_c: Optional[float] = None
    cell_min_mv: Optional[int] = None
    cell_max_mv: Optional[int] = None
    cell_delta_mv: Optional[int] = None
    charge_state: str
    has_fault: int
    protection_mask: int

    model_config = ConfigDict(from_attributes=True)


class PaginatedBatteryHistoryResponse(BaseModel):
    total: int
    limit: int
    offset: int
    data: List[BatteryHistoryPoint]


@router.get(
    "/providers",
    response_model=List[BatteryProviderMeta],
    summary="Listar proveedores de monitorización de baterías disponibles",
    description=(
        "Retorna el catálogo de proveedores enchufables registrados (Eco-Worthy/JBD BLE, HTTP/JSON, Mock), "
        "incluyendo sus capacidades y el esquema dinámico de campos de configuración."
    ),
)
async def list_battery_providers():
    return BATTERY_PROVIDER_REGISTRY.list_metadata()


@router.post(
    "/discover",
    response_model=List[DiscoveredBatteryDevice],
    summary="Escanear dispositivos de batería cercanos (descubrimiento activo)",
    description=(
        "Ejecuta el escaneo de descubrimiento para un proveedor compatible (p. ej. Bluetooth Low Energy "
        "para `ecoworthy_ble`), priorizando coincidencias con OUIs y servicios GATT conocidos."
    ),
)
async def discover_batteries(
    body: DiscoverBatteriesRequest,
    bat_mgr: BatteryManager = Depends(get_battery_manager),
):
    if not BATTERY_PROVIDER_REGISTRY.has(body.provider):
        raise HTTPException(
            status_code=404,
            detail=f"Proveedor de baterías desconocido: '{body.provider}'",
        )
    try:
        return await bat_mgr.discover(
            body.provider,
            timeout_s=body.timeout_s,
            name_filter=body.name_filter,
        )
    except NotImplementedError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except BatteryProviderError as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Error durante el escaneo: {exc}")


@router.get(
    "",
    response_model=List[BatterySnapshot],
    summary="Listar todas las baterías monitorizadas y su telemetría actual",
    description=(
        "Retorna la instantánea de solo lectura de cada batería configurada en `system.yaml`: "
        "SOC %, voltaje, corriente, potencia, celdas individuales, temperaturas NTC, protecciones y salud."
    ),
)
async def list_batteries(
    bat_mgr: BatteryManager = Depends(get_battery_manager),
):
    return bat_mgr.get_all_snapshots()


@router.get(
    "/{battery_id}",
    response_model=BatterySnapshot,
    summary="Consultar detalle de una batería específica",
    description="Devuelve la última lectura de la batería indicada. Con `refresh=true` fuerza una lectura inmediata al proveedor.",
)
async def get_battery(
    battery_id: str,
    refresh: bool = Query(False, description="Si es True, fuerza una lectura inmediata al BMS/proveedor."),
    bat_mgr: BatteryManager = Depends(get_battery_manager),
):
    bat = bat_mgr.get_battery(battery_id)
    if not bat:
        raise HTTPException(status_code=404, detail=f"Battery '{battery_id}' not found")

    if refresh:
        try:
            return await bat_mgr.read_once(battery_id)
        except Exception as exc:
            raise HTTPException(status_code=503, detail=f"No se pudo leer '{battery_id}': {exc}")

    return bat.snapshot()


@router.get(
    "/{battery_id}/history",
    response_model=PaginatedBatteryHistoryResponse,
    summary="Consultar serie histórica de una batería",
    description="Retorna el historial paginado de SOC, voltaje, corriente, potencia, temperatura y delta de celdas.",
)
async def get_battery_history(
    battery_id: str,
    hours: Optional[float] = Query(None, ge=0.1, le=720.0, description="Filtrar últimas N horas"),
    order: str = Query("desc", description="Orden por timestamp ('desc' o 'asc')"),
    limit: int = Query(200, ge=1, le=1000),
    offset: int = Query(0, ge=0),
    db: Database = Depends(get_database),
):
    cutoff = (time.time() - hours * 3600.0) if hours is not None else None

    def _query(session):
        stmt_count = select(func.count(BatteryHistoryModel.id)).where(
            BatteryHistoryModel.battery_id == battery_id
        )
        order_clause = (
            BatteryHistoryModel.timestamp.asc()
            if order == "asc"
            else BatteryHistoryModel.timestamp.desc()
        )
        stmt_data = (
            select(
                BatteryHistoryModel.id,
                BatteryHistoryModel.timestamp,
                BatteryHistoryModel.battery_id,
                BatteryHistoryModel.provider,
                BatteryHistoryModel.soc_percent,
                BatteryHistoryModel.voltage_v,
                BatteryHistoryModel.current_a,
                BatteryHistoryModel.power_w,
                BatteryHistoryModel.remaining_ah,
                BatteryHistoryModel.temperature_c,
                BatteryHistoryModel.cell_min_mv,
                BatteryHistoryModel.cell_max_mv,
                BatteryHistoryModel.cell_delta_mv,
                BatteryHistoryModel.charge_state,
                BatteryHistoryModel.has_fault,
                BatteryHistoryModel.protection_mask,
            )
            .where(BatteryHistoryModel.battery_id == battery_id)
            .order_by(order_clause)
        )
        if cutoff is not None:
            stmt_count = stmt_count.where(BatteryHistoryModel.timestamp >= cutoff)
            stmt_data = stmt_data.where(BatteryHistoryModel.timestamp >= cutoff)

        total = session.scalar(stmt_count) or 0
        rows = session.execute(stmt_data.limit(limit).offset(offset)).mappings().all()
        return total, [dict(r) for r in rows]

    total, records = await db.run_in_session(_query, read_only=True)
    return {
        "total": total,
        "limit": limit,
        "offset": offset,
        "data": records,
    }


@router.post(
    "/{battery_id}/reconnect",
    response_model=BatterySnapshot,
    summary="Forzar reconexión y lectura de una batería",
    description="Reinicia la conexión del transporte (p. ej. BLE o cliente HTTP) y ejecuta una nueva lectura inmediata.",
)
async def reconnect_battery(
    battery_id: str,
    bat_mgr: BatteryManager = Depends(get_battery_manager),
):
    bat = bat_mgr.get_battery(battery_id)
    if not bat:
        raise HTTPException(status_code=404, detail=f"Battery '{battery_id}' not found")
    try:
        return await bat_mgr.reconnect_battery(battery_id)
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Fallo al reconectar '{battery_id}': {exc}")
