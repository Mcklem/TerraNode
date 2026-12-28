import time
from typing import Any, Dict, List, Literal, Optional, Set
from fastapi import APIRouter, Body, Depends, HTTPException, Path, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from api.dependencies import get_history_repository, system_container
from storage.repositories import ALLOWED_HISTORY_TABLES, HistoryRepository

router = APIRouter(prefix="/api/v1/history", tags=["History"])

HistoryTableLiteral = Literal[
    "measurements",
    "batteries",
    "actuators",
    "nodes",
    "schedules",
    "events",
]


class FilteredStatsResponse(BaseModel):
    count: int = Field(0, description="Total de registros en el filtro activo")
    min_value: Optional[float] = Field(None, description="Valor mínimo (o SOC mínimo en baterías)")
    max_value: Optional[float] = Field(None, description="Valor máximo (o SOC máximo en baterías)")
    avg_value: Optional[float] = Field(None, description="Promedio numérico (o SOC medio en baterías)")
    min_voltage: Optional[float] = Field(None, description="Voltaje mínimo en baterías")
    max_voltage: Optional[float] = Field(None, description="Voltaje máximo en baterías")
    max_delta_mv: Optional[int] = Field(None, description="Máximo desbalanceo de celdas en mV")
    first_timestamp: Optional[float] = Field(None, description="Timestamp Unix más antiguo del conjunto")
    last_timestamp: Optional[float] = Field(None, description="Timestamp Unix más reciente del conjunto")
    error_count: Optional[int] = Field(None, description="Registros con error, valor nulo o alarma BMS")


class MeasurementRecord(BaseModel):
    id: int = Field(..., description="ID autoincremental de la lectura")
    timestamp: float = Field(..., description="Timestamp Unix de la lectura")
    device_id: str = Field(..., description="ID del sensor (ej. 'ldr_01', 'soil_01')")
    value: Optional[float] = Field(None, description="Valor numérico medido")
    unit: Optional[str] = Field(None, description="Unidad de medida ('raw', '%', '°C', 'hPa')")
    status: str = Field(..., description="Estado de la lectura ('OK', 'ERROR')")

    model_config = ConfigDict(from_attributes=True)


class ActuatorHistoryRecord(BaseModel):
    id: int = Field(..., description="ID autoincremental del registro")
    timestamp: float = Field(..., description="Timestamp Unix del cambio de estado")
    device_id: str = Field(..., description="ID del actuador (ej. 'pump_01', 'vent_servo')")
    state: str = Field(..., description="Acción o estado aplicado ('turn_on', 'turn_off', 'ANGLE_90')")
    source: Optional[str] = Field(None, description="Origen de la orden ('LIVE_MANUAL', 'RULE_ENGINE', 'SYSTEM')")
    user_id: Optional[str] = Field(None, description="Operador o regla originaria del comando")

    model_config = ConfigDict(from_attributes=True)


class NodeHistoryRecord(BaseModel):
    id: int = Field(..., description="ID autoincremental del evento de conexión")
    timestamp: float = Field(..., description="Timestamp Unix del evento")
    node_id: str = Field(..., description="ID del nodo hardware (ej. 'weather_01')")
    host: str = Field(..., description="Dirección IP del nodo")
    port: int = Field(..., description="Puerto TCP de comunicación")
    driver: str = Field(..., description="Driver del nodo ('firmata', 'mock')")
    event: str = Field(..., description="Evento de conexión ('CONNECTED', 'DISCONNECTED', 'RECONNECTING')")

    model_config = ConfigDict(from_attributes=True)


class EventRecord(BaseModel):
    id: int = Field(..., description="ID autoincremental del evento")
    timestamp: float = Field(..., description="Timestamp Unix del evento")
    topic: str = Field(..., description="Tópico del evento publicado en EventBus")
    sender: str = Field(..., description="Emisor o componente origen del evento")
    payload: str = Field(..., description="Payload en formato JSON formateado como cadena")

    model_config = ConfigDict(from_attributes=True)


class ScheduleHistoryRecord(BaseModel):
    id: int = Field(..., description="ID autoincremental de la ejecución")
    timestamp: float = Field(..., description="Timestamp Unix del disparo o finalización")
    schedule_id: str = Field(..., description="ID de la tarea programada (ej. 'riego_matutino')")
    device_id: str = Field(..., description="ID del actuador objetivo (ej. 'irrigation_pump')")
    action: str = Field(..., description="Comando o acción ejecutada ('turn_on', 'turn_off')")
    event_type: str = Field(..., description="Fase de la ejecución ('TRIGGERED', 'COMPLETED', 'BLOCKED')")
    duration: Optional[float] = Field(None, description="Duración activa configurada en segundos")
    status: str = Field(..., description="Resultado de la ejecución ('SUCCESS', 'BLOCKED', 'FAILED')")

    model_config = ConfigDict(from_attributes=True)


class BatteryHistoryRecord(BaseModel):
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


class PaginatedMeasurementsResponse(BaseModel):
    total: int = Field(..., description="Número total de registros coincidentes en la base de datos")
    limit: int = Field(..., description="Límite máximo de registros retornados en la página")
    offset: int = Field(..., description="Número de registros desplazados/omitidos")
    data: List[MeasurementRecord] = Field(..., description="Lista de mediciones de sensores")
    stats: Optional[FilteredStatsResponse] = Field(None, description="Estadísticas agregadas sobre todo el filtro")


class PaginatedActuatorsResponse(BaseModel):
    total: int = Field(..., description="Número total de registros de actuadores")
    limit: int = Field(..., description="Límite de registros devueltos")
    offset: int = Field(..., description="Desplazamiento inicial de la consulta")
    data: List[ActuatorHistoryRecord] = Field(..., description="Lista de eventos de actuadores")
    stats: Optional[FilteredStatsResponse] = None


class PaginatedNodesResponse(BaseModel):
    total: int = Field(..., description="Número total de registros de conexión de nodos")
    limit: int = Field(..., description="Límite de registros devueltos")
    offset: int = Field(..., description="Desplazamiento inicial de la consulta")
    data: List[NodeHistoryRecord] = Field(..., description="Lista de eventos de nodos")
    stats: Optional[FilteredStatsResponse] = None


class PaginatedEventsResponse(BaseModel):
    total: int = Field(..., description="Número total de eventos del sistema")
    limit: int = Field(..., description="Límite de registros devueltos")
    offset: int = Field(..., description="Desplazamiento inicial de la consulta")
    data: List[EventRecord] = Field(..., description="Lista de auditoría de eventos")
    stats: Optional[FilteredStatsResponse] = None


class PaginatedSchedulesHistoryResponse(BaseModel):
    total: int = Field(..., description="Número total de registros de auditoría de schedules")
    limit: int = Field(..., description="Límite de registros devueltos")
    offset: int = Field(..., description="Desplazamiento inicial de la consulta")
    data: List[ScheduleHistoryRecord] = Field(..., description="Lista de eventos del scheduler")
    stats: Optional[FilteredStatsResponse] = None


class PaginatedBatteriesHistoryResponse(BaseModel):
    total: int = Field(..., description="Número total de lecturas históricas de baterías")
    limit: int = Field(..., description="Límite de registros devueltos")
    offset: int = Field(..., description="Desplazamiento inicial de la consulta")
    data: List[BatteryHistoryRecord] = Field(..., description="Lista de lecturas de baterías")
    stats: Optional[FilteredStatsResponse] = None


class HistorySummaryResponse(BaseModel):
    measurements: int = Field(0, description="Total de mediciones de sensores")
    batteries: int = Field(0, description="Total de lecturas de baterías")
    actuators: int = Field(0, description="Total de eventos de actuadores")
    nodes: int = Field(0, description="Total de eventos de conexión de nodos")
    schedules: int = Field(0, description="Total de ejecuciones del scheduler")
    events: int = Field(0, description="Total de eventos en el bus")


class SeriesPoint(BaseModel):
    timestamp: float
    avg: float
    min: float
    max: float
    count: int


class DeviceSeriesItem(BaseModel):
    device_id: str
    unit: str
    points: List[SeriesPoint]


class MeasurementSeriesResponse(BaseModel):
    bucket_seconds: int
    total_raw_points: int
    series: List[DeviceSeriesItem]


class DeleteHistoryRequest(BaseModel):
    table: Optional[HistoryTableLiteral] = Field(None, description="Tabla única objetivo (atajo)")
    tables: Optional[List[HistoryTableLiteral]] = Field(
        None,
        description="Lista de tablas históricas sobre las que aplicar el borrado",
    )
    ids: Optional[List[int]] = Field(None, description="IDs específicos a eliminar (máx. 5000, una sola tabla)")
    from_ts: Optional[float] = Field(None, description="Inicio del periodo (Unix timestamp en segundos)")
    to_ts: Optional[float] = Field(None, description="Fin del periodo (Unix timestamp en segundos)")
    device_ids: Optional[List[str]] = Field(None, description="Filtrar por uno o varios sensores/actuadores")
    battery_ids: Optional[List[str]] = Field(None, description="Filtrar por una o varias baterías")
    node_ids: Optional[List[str]] = Field(None, description="Filtrar por uno o varios nodos")
    schedule_id: Optional[str] = Field(None, description="Filtrar por tarea programada")
    topic: Optional[str] = Field(None, description="Filtrar por tópico de evento")
    sender: Optional[str] = Field(None, description="Filtrar por emisor de evento")
    source: Optional[str] = Field(None, description="Filtrar por origen de orden en actuadores")
    status: Optional[str] = Field(None, description="Filtrar por estado específico")
    unit: Optional[str] = Field(None, description="Filtrar por unidad de medida")
    charge_state: Optional[str] = Field(None, description="Filtrar por estado de carga BMS")
    event: Optional[str] = Field(None, description="Filtrar por tipo de evento de nodo")
    event_type: Optional[str] = Field(None, description="Filtrar por fase de ejecución del scheduler")
    q: Optional[str] = Field(None, description="Filtro de texto libre en eventos o actuadores")
    only_errors: bool = Field(False, description="Seleccionar únicamente lecturas con fallo, valor nulo o alarma")
    min_value: Optional[float] = Field(None, description="Umbral mínimo de valor (o SOC en baterías)")
    max_value: Optional[float] = Field(None, description="Umbral máximo de valor (o SOC en baterías)")
    outside_range: bool = Field(
        False,
        description="Si es True, selecciona valores menores que min_value o mayores que max_value (anomalías)",
    )
    confirm_delete_all: bool = Field(
        False,
        description="Confirmación explícita requerida solo si se desea vaciar tablas completas sin filtros",
    )
    dry_run: bool = Field(
        True,
        description="Si es True, calcula y previsualiza el impacto exacto sin borrar ningún registro",
    )


class CompactHistoryRequest(BaseModel):
    table: Literal["measurements", "batteries"] = Field(
        "measurements",
        description="Serie temporal a compactar ('measurements' o 'batteries')",
    )
    older_than_days: Optional[float] = Field(
        14.0,
        ge=0.0,
        le=3650.0,
        description="Compactar lecturas con antigüedad superior a N días",
    )
    before_ts: Optional[float] = Field(
        None,
        description="Timestamp Unix límite opcional (prioritario sobre older_than_days)",
    )
    bucket_seconds: int = Field(
        900,
        ge=60,
        le=86400,
        description="Tamaño del bloque de agregación en segundos (60..86400, ej. 300=5m, 900=15m, 3600=1h)",
    )
    entity_ids: Optional[List[str]] = Field(
        None,
        description="Lista opcional de sensores o baterías específicas a compactar",
    )
    dry_run: bool = Field(
        True,
        description="Si es True, simula la compactación e informa cuántas filas se ahorrarían",
    )


class RenameEntityRequest(BaseModel):
    table: Literal["measurements", "batteries", "actuators", "schedules", "nodes"] = Field(
        "measurements",
        description="Tabla histórica donde migrar el identificador",
    )
    old_id: str = Field(..., min_length=1, max_length=64, description="Identificador histórico actual (ej. huérfano)")
    new_id: str = Field(..., min_length=1, max_length=64, description="Nuevo identificador destino")
    dry_run: bool = Field(True, description="Si es True, solo cuenta los registros que se migrarían")


class MaintenanceRequest(BaseModel):
    action: Literal["checkpoint", "vacuum"] = Field(
        "checkpoint",
        description="'checkpoint' trunca el fichero WAL; 'vacuum' desfragmenta y devuelve espacio en disco",
    )


def _get_active_entity_sets() -> Dict[str, Optional[Set[str]]]:
    active_sensors: Optional[Set[str]] = None
    active_actuators: Optional[Set[str]] = None
    active_batteries: Optional[Set[str]] = None
    active_nodes: Optional[Set[str]] = None

    dm = system_container.device_manager
    if dm is not None:
        try:
            sensors = {s.id for s in dm.get_sensors()}
            all_devs = {d.id for d in dm.get_all_devices()}
            active_sensors = sensors
            active_actuators = all_devs - sensors
        except Exception:
            pass

    bm = system_container.battery_manager
    if bm is not None:
        try:
            snaps = bm.get_all_snapshots()
            active_batteries = {
                str(getattr(b, "id", None) or (b.get("id") if isinstance(b, dict) else ""))
                for b in snaps
            } - {""}
        except Exception:
            pass

    nm = system_container.node_manager
    if nm is not None:
        try:
            active_nodes = {n.id for n in nm.get_all_nodes()}
        except Exception:
            pass

    return {
        "active_sensor_ids": active_sensors,
        "active_actuator_ids": active_actuators,
        "active_battery_ids": active_batteries,
        "active_node_ids": active_nodes,
    }


def _parse_int_ids(raw_ids: Optional[str]) -> Optional[List[int]]:
    if not raw_ids or not raw_ids.strip():
        return None
    parsed: List[int] = []
    for part in raw_ids.split(","):
        p = part.strip()
        if not p:
            continue
        parsed.append(int(p))
    return parsed


@router.get(
    "/summary",
    response_model=HistorySummaryResponse,
    summary="Resumen de contadores de tablas históricas",
    description="Retorna en una sola consulta los totales de registros de todas las categorías históricas.",
)
async def get_history_summary(
    repo: HistoryRepository = Depends(get_history_repository),
):
    return await repo.get_summary()


@router.get(
    "/storage-stats",
    response_model=Dict[str, Any],
    summary="Diagnóstico integral de almacenamiento, anomalías e inventario de entidades",
    description=(
        "Retorna el uso real en disco de SQLite (`db` + `wal` + `shm`), totales y volumen de las últimas 24 h por tabla, "
        "contadores de anomalías y el inventario detallado de sensores, baterías, actuadores y nodos con detección de huérfanos."
    ),
)
async def get_storage_stats(
    repo: HistoryRepository = Depends(get_history_repository),
):
    entity_sets = _get_active_entity_sets()
    return await repo.get_storage_stats(**entity_sets)


@router.get(
    "/measurements",
    response_model=PaginatedMeasurementsResponse,
    summary="Consultar historial avanzado de telemetría de sensores (Paginado)",
    description=(
        "Retorna lecturas históricas de sensores con filtrado avanzado multi-dispositivo, nodo, rango temporal exacto "
        "(`from_ts`..`to_ts` o `hours`), rango de valores (`min_value`..`max_value` o `outside_range` para cazar picos), "
        "estado/errores, ordenación multicriterio y estadísticas agregadas opcionales (`include_stats=true`)."
    ),
)
async def get_measurements_history(
    device_id: Optional[str] = Query(None, description="Filtrar por ID de sensor (o lista separada por comas)"),
    device_ids: Optional[List[str]] = Query(None, description="Filtrar por múltiples IDs de sensor"),
    node_id: Optional[str] = Query(None, description="Filtrar sensores pertenecientes a un nodo concreto"),
    hours: Optional[float] = Query(None, ge=0.05, le=8760.0, description="Filtrar lecturas de las últimas N horas"),
    from_ts: Optional[float] = Query(None, description="Inicio del rango en timestamp Unix (segundos)"),
    to_ts: Optional[float] = Query(None, description="Fin del rango en timestamp Unix (segundos)"),
    status: Optional[str] = Query(None, description="Estado ('OK', 'ERROR', 'NON_OK', 'NULL_VALUE')"),
    only_errors: bool = Query(False, description="Mostrar únicamente lecturas con error o valor nulo"),
    unit: Optional[str] = Query(None, description="Filtrar por unidad ('°C', '%', 'hPa', 'raw')"),
    min_value: Optional[float] = Query(None, description="Valor mínimo"),
    max_value: Optional[float] = Query(None, description="Valor máximo"),
    outside_range: bool = Query(False, description="Invertir rango numérico para buscar valores fuera de [min, max]"),
    sort_by: Literal["timestamp", "value", "device_id", "id"] = Query("timestamp", description="Columna de ordenación"),
    order: Literal["asc", "desc"] = Query("desc", description="Orden de clasificación ('desc' o 'asc')"),
    limit: int = Query(50, ge=1, le=1000, description="Cantidad máxima de registros a retornar"),
    offset: int = Query(0, ge=0, description="Número de registros a omitir para paginación"),
    include_stats: bool = Query(False, description="Incluir estadísticas SQL (min/avg/max/errores) del conjunto filtrado"),
    repo: HistoryRepository = Depends(get_history_repository),
):
    allowed_node_devices: Optional[Set[str]] = None
    if node_id and system_container.device_manager is not None:
        allowed_node_devices = {
            d.id
            for d in system_container.device_manager.get_all_devices()
            if getattr(getattr(d, "node", None), "id", None) == node_id
        }

    return await repo.query_measurements(
        device_id=device_id,
        device_ids=device_ids,
        allowed_node_devices=allowed_node_devices,
        hours=hours,
        from_ts=from_ts,
        to_ts=to_ts,
        status=status,
        only_errors=only_errors,
        unit=unit,
        min_value=min_value,
        max_value=max_value,
        outside_range=outside_range,
        sort_by=sort_by,
        order=order,
        limit=limit,
        offset=offset,
        include_stats=include_stats,
    )


@router.get(
    "/measurements/series",
    response_model=MeasurementSeriesResponse,
    summary="Serie temporal agregada / downsampling multi-sensor para gráficas",
    description=(
        "Agrupa lecturas históricas de uno o varios sensores por intervalos temporales (`bucket_seconds`, o automático si se omite) "
        "calculando `avg`, `min`, `max` y `count` en SQLite para visualizar semanas o meses sin saturar el cliente."
    ),
)
async def get_measurements_series(
    device_id: Optional[str] = Query(None, description="Sensor objetivo (o lista separada por comas)"),
    device_ids: Optional[List[str]] = Query(None, description="Lista de sensores a comparar"),
    hours: Optional[float] = Query(None, ge=0.05, le=8760.0, description="Ventana de las últimas N horas"),
    from_ts: Optional[float] = Query(None, description="Timestamp Unix inicial"),
    to_ts: Optional[float] = Query(None, description="Timestamp Unix final"),
    bucket_seconds: Optional[int] = Query(
        None,
        ge=0,
        le=86400,
        description="Tamaño del bucket en segundos (0/None=automático, 1=crudo, 300=5m, 900=15m, 3600=1h, 86400=1d)",
    ),
    max_points: int = Query(320, ge=30, le=1500, description="Objetivo de puntos máximos por serie en modo automático"),
    repo: HistoryRepository = Depends(get_history_repository),
):
    return await repo.query_measurement_series(
        device_id=device_id,
        device_ids=device_ids,
        hours=hours,
        from_ts=from_ts,
        to_ts=to_ts,
        bucket_seconds=bucket_seconds,
        max_points=max_points,
    )


@router.get(
    "/actuators",
    response_model=PaginatedActuatorsResponse,
    summary="Consultar historial de comandos de actuadores (Paginado)",
    description="Retorna el registro histórico de cambios de estado y órdenes ejecutadas en actuadores con filtros avanzados.",
)
async def get_actuators_history(
    device_id: Optional[str] = Query(None, description="Filtrar por ID de actuador (ej. 'pump_01')"),
    device_ids: Optional[List[str]] = Query(None, description="Filtrar por varios actuadores"),
    source: Optional[str] = Query(None, description="Filtrar por origen ('LIVE_MANUAL', 'RULE_ENGINE', 'SCHEDULER', 'SYSTEM')"),
    state: Optional[str] = Query(None, description="Filtrar por estado/acción aplicada"),
    user_id: Optional[str] = Query(None, description="Filtrar por usuario o regla"),
    q: Optional[str] = Query(None, description="Búsqueda libre por texto"),
    hours: Optional[float] = Query(None, ge=0.05, le=8760.0),
    from_ts: Optional[float] = Query(None, description="Timestamp Unix inicial"),
    to_ts: Optional[float] = Query(None, description="Timestamp Unix final"),
    order: Literal["asc", "desc"] = Query("desc"),
    limit: int = Query(50, ge=1, le=1000, description="Cantidad máxima de registros"),
    offset: int = Query(0, ge=0, description="Desplazamiento inicial"),
    include_stats: bool = Query(False),
    repo: HistoryRepository = Depends(get_history_repository),
):
    return await repo.query_actuators(
        device_id=device_id,
        device_ids=device_ids,
        source=source,
        state=state,
        user_id=user_id,
        q=q,
        hours=hours,
        from_ts=from_ts,
        to_ts=to_ts,
        order=order,
        limit=limit,
        offset=offset,
        include_stats=include_stats,
    )


@router.get(
    "/nodes",
    response_model=PaginatedNodesResponse,
    summary="Consultar historial de conexión de nodos (Paginado)",
    description="Retorna la bitácora histórica de eventos de conexión y direccionamiento IP de nodos hardware.",
)
async def get_nodes_history(
    node_id: Optional[str] = Query(None, description="Filtrar por ID específico de nodo (ej. 'weather_01')"),
    node_ids: Optional[List[str]] = Query(None, description="Filtrar por varios IDs de nodo"),
    event: Optional[str] = Query(None, description="Filtrar por evento ('CONNECTED', 'DISCONNECTED', 'RECONNECTING')"),
    driver: Optional[str] = Query(None, description="Filtrar por driver ('firmata', 'secure_firmata', 'mock')"),
    hours: Optional[float] = Query(None, ge=0.05, le=8760.0),
    from_ts: Optional[float] = Query(None, description="Timestamp Unix inicial"),
    to_ts: Optional[float] = Query(None, description="Timestamp Unix final"),
    order: Literal["asc", "desc"] = Query("desc"),
    limit: int = Query(50, ge=1, le=1000, description="Cantidad máxima de registros"),
    offset: int = Query(0, ge=0, description="Desplazamiento inicial"),
    include_stats: bool = Query(False),
    repo: HistoryRepository = Depends(get_history_repository),
):
    return await repo.query_nodes(
        node_id=node_id,
        node_ids=node_ids,
        event=event,
        driver=driver,
        hours=hours,
        from_ts=from_ts,
        to_ts=to_ts,
        order=order,
        limit=limit,
        offset=offset,
        include_stats=include_stats,
    )


@router.get(
    "/schedules",
    response_model=PaginatedSchedulesHistoryResponse,
    summary="Consultar historial de ejecuciones del scheduler (Paginado)",
    description="Retorna la bitácora histórica de disparos, completados y bloqueos de tareas temporales del TimeScheduler.",
)
async def get_schedules_history(
    schedule_id: Optional[str] = Query(None, description="Filtrar por ID de tarea programada"),
    device_id: Optional[str] = Query(None, description="Filtrar por ID de actuador objetivo"),
    device_ids: Optional[List[str]] = Query(None, description="Filtrar por varios actuadores"),
    event_type: Optional[str] = Query(None, description="Filtrar por fase ('TRIGGERED', 'COMPLETED', 'BLOCKED')"),
    status: Optional[str] = Query(None, description="Filtrar por resultado ('SUCCESS', 'BLOCKED', 'FAILED')"),
    hours: Optional[float] = Query(None, ge=0.05, le=8760.0),
    from_ts: Optional[float] = Query(None, description="Timestamp Unix inicial"),
    to_ts: Optional[float] = Query(None, description="Timestamp Unix final"),
    order: Literal["asc", "desc"] = Query("desc"),
    limit: int = Query(50, ge=1, le=1000, description="Cantidad máxima de registros"),
    offset: int = Query(0, ge=0, description="Desplazamiento inicial"),
    include_stats: bool = Query(False),
    repo: HistoryRepository = Depends(get_history_repository),
):
    return await repo.query_schedules(
        schedule_id=schedule_id,
        device_id=device_id,
        device_ids=device_ids,
        event_type=event_type,
        status=status,
        hours=hours,
        from_ts=from_ts,
        to_ts=to_ts,
        order=order,
        limit=limit,
        offset=offset,
        include_stats=include_stats,
    )


@router.get(
    "/events",
    response_model=PaginatedEventsResponse,
    summary="Consultar auditoría general de eventos del sistema (Paginado)",
    description="Retorna el registro histórico de eventos publicados en el EventBus con filtrado por tópico, emisor, fechas y texto.",
)
async def get_events_history(
    topic: Optional[str] = Query(None, description="Filtrar por tópico exacto de evento (ej. 'rule.triggered')"),
    sender: Optional[str] = Query(None, description="Filtrar por componente emisor"),
    q: Optional[str] = Query(None, description="Búsqueda por texto en tópico, emisor o payload JSON"),
    hours: Optional[float] = Query(None, ge=0.05, le=8760.0),
    from_ts: Optional[float] = Query(None, description="Timestamp Unix inicial"),
    to_ts: Optional[float] = Query(None, description="Timestamp Unix final"),
    order: Literal["asc", "desc"] = Query("desc"),
    limit: int = Query(50, ge=1, le=1000, description="Cantidad máxima de registros"),
    offset: int = Query(0, ge=0, description="Desplazamiento inicial"),
    include_stats: bool = Query(False),
    repo: HistoryRepository = Depends(get_history_repository),
):
    return await repo.query_events(
        topic=topic,
        sender=sender,
        q=q,
        hours=hours,
        from_ts=from_ts,
        to_ts=to_ts,
        order=order,
        limit=limit,
        offset=offset,
        include_stats=include_stats,
    )


@router.get(
    "/batteries",
    response_model=PaginatedBatteriesHistoryResponse,
    summary="Consultar historial avanzado de telemetría de baterías (Paginado)",
    description="Retorna el historial persistido de SOC, voltaje, corriente, potencia, temperatura, celdas y alarmas BMS.",
)
async def get_batteries_history(
    battery_id: Optional[str] = Query(None, description="Filtrar por ID de batería (o lista separada por comas)"),
    battery_ids: Optional[List[str]] = Query(None, description="Filtrar por múltiples IDs de batería"),
    provider: Optional[str] = Query(None, description="Filtrar por proveedor BMS"),
    hours: Optional[float] = Query(None, ge=0.05, le=8760.0),
    from_ts: Optional[float] = Query(None, description="Timestamp Unix inicial"),
    to_ts: Optional[float] = Query(None, description="Timestamp Unix final"),
    charge_state: Optional[str] = Query(None, description="Estado de carga ('charging', 'discharging', 'idle')"),
    only_faults: bool = Query(False, description="Mostrar únicamente lecturas con alarma BMS activa"),
    min_soc: Optional[float] = Query(None, description="SOC mínimo (%)"),
    max_soc: Optional[float] = Query(None, description="SOC máximo (%)"),
    min_voltage: Optional[float] = Query(None, description="Voltaje mínimo (V)"),
    max_voltage: Optional[float] = Query(None, description="Voltaje máximo (V)"),
    min_delta_mv: Optional[int] = Query(None, description="Desbalanceo mínimo entre celdas (mV)"),
    outside_range: bool = Query(False, description="Invertir filtro de SOC/voltaje para buscar valores fuera de rango"),
    sort_by: Literal[
        "timestamp",
        "soc_percent",
        "voltage_v",
        "power_w",
        "temperature_c",
        "cell_delta_mv",
        "battery_id",
        "id",
    ] = Query("timestamp"),
    order: Literal["asc", "desc"] = Query("desc", description="Orden de clasificación ('desc' o 'asc')"),
    limit: int = Query(50, ge=1, le=1000, description="Cantidad máxima de registros"),
    offset: int = Query(0, ge=0, description="Desplazamiento inicial"),
    include_stats: bool = Query(False, description="Incluir estadísticas SQL del conjunto filtrado"),
    repo: HistoryRepository = Depends(get_history_repository),
):
    return await repo.query_batteries(
        battery_id=battery_id,
        battery_ids=battery_ids,
        provider=provider,
        hours=hours,
        from_ts=from_ts,
        to_ts=to_ts,
        charge_state=charge_state,
        only_faults=only_faults,
        min_soc=min_soc,
        max_soc=max_soc,
        min_voltage=min_voltage,
        max_voltage=max_voltage,
        min_delta_mv=min_delta_mv,
        outside_range=outside_range,
        sort_by=sort_by,
        order=order,
        limit=limit,
        offset=offset,
        include_stats=include_stats,
    )


@router.get(
    "/export",
    summary="Exportar lecturas o registros históricos filtrados en streaming (CSV o JSON)",
    description=(
        "Genera una descarga directa en streaming (`CSV` o `JSON`) para cualquiera de las 6 tablas históricas "
        "aplicando todos los filtros de búsqueda avanzada, sin el límite de 500 registros de la paginación UI."
    ),
)
async def export_history(
    table: HistoryTableLiteral = Query("measurements", description="Tabla histórica a exportar"),
    format: Literal["csv", "json"] = Query("csv", description="Formato del archivo ('csv' o 'json')"),
    ids: Optional[str] = Query(None, description="Lista opcional de IDs separados por comas"),
    hours: Optional[float] = Query(None, ge=0.05, le=8760.0),
    from_ts: Optional[float] = Query(None),
    to_ts: Optional[float] = Query(None),
    device_id: Optional[str] = Query(None),
    device_ids: Optional[List[str]] = Query(None),
    battery_id: Optional[str] = Query(None),
    battery_ids: Optional[List[str]] = Query(None),
    node_id: Optional[str] = Query(None),
    node_ids: Optional[List[str]] = Query(None),
    schedule_id: Optional[str] = Query(None),
    topic: Optional[str] = Query(None),
    sender: Optional[str] = Query(None),
    source: Optional[str] = Query(None),
    status: Optional[str] = Query(None),
    unit: Optional[str] = Query(None),
    charge_state: Optional[str] = Query(None),
    event: Optional[str] = Query(None),
    event_type: Optional[str] = Query(None),
    q: Optional[str] = Query(None),
    only_errors: bool = Query(False),
    min_value: Optional[float] = Query(None),
    max_value: Optional[float] = Query(None),
    outside_range: bool = Query(False),
    order: Literal["asc", "desc"] = Query("desc"),
    max_rows: int = Query(100000, ge=1, le=250000, description="Tope máximo de seguridad de filas exportadas"),
    repo: HistoryRepository = Depends(get_history_repository),
):
    merged_devices = repo._normalize_id_list(device_id, device_ids) or None
    merged_batteries = repo._normalize_id_list(battery_id, battery_ids) or None
    merged_nodes = repo._normalize_id_list(node_id, node_ids) or None
    parsed_ids = _parse_int_ids(ids)

    stream = await repo.stream_export(
        table=table,
        fmt=format,
        ids=parsed_ids,
        hours=hours,
        from_ts=from_ts,
        to_ts=to_ts,
        device_ids=merged_devices,
        battery_ids=merged_batteries,
        node_ids=merged_nodes,
        schedule_id=schedule_id,
        topic=topic,
        sender=sender,
        source=source,
        status=status,
        unit=unit,
        charge_state=charge_state,
        event=event,
        event_type=event_type,
        q=q,
        only_errors=only_errors,
        min_value=min_value,
        max_value=max_value,
        outside_range=outside_range,
        order=order,
        max_rows=max_rows,
    )

    stamp = time.strftime("%Y%m%d_%H%M%S", time.gmtime())
    filename = f"terranode_{table}_{stamp}.{format}"
    media_type = "text/csv; charset=utf-8" if format == "csv" else "application/json; charset=utf-8"
    return StreamingResponse(
        stream,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.delete(
    "/{table}/{record_id}",
    response_model=Dict[str, Any],
    summary="Eliminar un registro histórico individual por ID",
    description="Borra de forma puntual una lectura o registro histórico específico y registra el evento de auditoría.",
)
async def delete_single_history_record(
    table: HistoryTableLiteral = Path(..., description="Tabla histórica objetivo"),
    record_id: int = Path(..., ge=1, description="ID primario del registro a eliminar"),
    repo: HistoryRepository = Depends(get_history_repository),
):
    try:
        return await repo.delete_single_record(table, record_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.post(
    "/delete",
    response_model=Dict[str, Any],
    summary="Borrado selectivo por periodo, criterios o lote de IDs (con vista previa Dry-Run)",
    description=(
        "Permite previsualizar (`dry_run=true`) o ejecutar (`dry_run=false`) el borrado quirúrgico de lecturas y registros "
        "históricos filtrando por ventana de fechas, dispositivos, estados de error, rangos de valor o lista de IDs."
    ),
)
async def delete_history_records(
    body: DeleteHistoryRequest,
    repo: HistoryRepository = Depends(get_history_repository),
):
    target_tables: List[str] = []
    if body.tables:
        target_tables.extend(body.tables)
    if body.table and body.table not in target_tables:
        target_tables.append(body.table)
    if not target_tables:
        target_tables = ["measurements"]

    return await repo.delete_records(
        tables=target_tables,
        ids=body.ids,
        from_ts=body.from_ts,
        to_ts=body.to_ts,
        device_ids=body.device_ids,
        battery_ids=body.battery_ids,
        node_ids=body.node_ids,
        schedule_id=body.schedule_id,
        topic=body.topic,
        sender=body.sender,
        source=body.source,
        status=body.status,
        unit=body.unit,
        charge_state=body.charge_state,
        event=body.event,
        event_type=body.event_type,
        q=body.q,
        only_errors=body.only_errors,
        min_value=body.min_value,
        max_value=body.max_value,
        outside_range=body.outside_range,
        confirm_delete_all=body.confirm_delete_all,
        dry_run=body.dry_run,
    )


@router.post(
    "/compact",
    response_model=Dict[str, Any],
    summary="Compactar lecturas históricas antiguas mediante downsampling por intervalos",
    description=(
        "Consolida muestras antiguas de alta frecuencia en `measurements` o `batteries` reemplazándolas por su promedio "
        "por intervalo (`bucket_seconds`), reduciendo drásticamente el espacio en tarjeta SD sin perder la tendencia histórica."
    ),
)
async def compact_history_records(
    body: CompactHistoryRequest,
    repo: HistoryRepository = Depends(get_history_repository),
):
    return await repo.compact_history(
        table=body.table,
        older_than_days=body.older_than_days,
        before_ts=body.before_ts,
        bucket_seconds=body.bucket_seconds,
        entity_ids=body.entity_ids,
        dry_run=body.dry_run,
    )


@router.post(
    "/rename-device",
    response_model=Dict[str, Any],
    summary="Migrar o renombrar identificador histórico de un dispositivo o batería",
    description="Reasigna todas las lecturas asociadas a `old_id` hacia `new_id` (útil tras renombrar sensores en `system.yaml`).",
)
async def rename_history_entity(
    body: RenameEntityRequest,
    repo: HistoryRepository = Depends(get_history_repository),
):
    return await repo.rename_entity(
        table=body.table,
        old_id=body.old_id,
        new_id=body.new_id,
        dry_run=body.dry_run,
    )


@router.post(
    "/purge",
    response_model=Dict[str, Any],
    summary="Purgar datos históricos antiguos por días de retención",
    description="Elimina registros históricos con antigüedad mayor a `retention_days` días en todas o en determinadas tablas.",
)
async def purge_history(
    retention_days: int = Query(30, ge=1, le=3650, description="Días de retención histórica a mantener"),
    tables: Optional[List[HistoryTableLiteral]] = Query(
        None,
        description="Tablas específicas a purgar (si se omite, se aplica a las 6 tablas históricas)",
    ),
    repo: HistoryRepository = Depends(get_history_repository),
):
    return await repo.purge_by_retention(
        retention_days=retention_days,
        tables=list(tables) if tables else None,
    )


@router.post(
    "/maintenance",
    response_model=Dict[str, Any],
    summary="Mantenimiento físico de SQLite (WAL Checkpoint y VACUUM)",
    description="Sincroniza y trunca el fichero WAL o desfragmenta la base de datos SQLite devolviendo espacio libre al disco.",
)
async def run_sqlite_maintenance(
    body: MaintenanceRequest = Body(default_factory=MaintenanceRequest),
    repo: HistoryRepository = Depends(get_history_repository),
):
    return await repo.run_maintenance(action=body.action)
