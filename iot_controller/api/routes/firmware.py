import os
from typing import Any, Dict, List, Optional
from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from api.dependencies import get_firmware_service
from firmware.service import FirmwareService

router = APIRouter(prefix="/api/v1/firmware", tags=["Firmware Studio"])


class ConfigurationPayload(BaseModel):
    parameters: Dict[str, Any] = Field(
        default_factory=dict,
        description="Diccionario de valores configurados para la plantilla de firmware.",
    )


class CompilePayload(BaseModel):
    force_mock: bool = Field(
        default=False,
        description="Solo para pruebas automatizadas: fuerza el driver simulado.",
    )


class GitHubPrebuiltSyncPayload(BaseModel):
    repo: str = Field(
        ...,
        description="Repositorio GitHub en formato 'propietario/repositorio' con los releases precompilados.",
    )
    tag: str = Field(
        default="firmware-latest",
        description="Etiqueta del GitHub Release (por defecto 'firmware-latest').",
    )
    template_id: Optional[str] = Field(
        default=None,
        description="Si se especifica, sincroniza solo esa plantilla.",
    )


@router.get("/prebuilt", summary="Estado de los binarios base precompilados (sin compilador local)")
async def get_prebuilt_firmware_status(
    service: FirmwareService = Depends(get_firmware_service),
) -> Dict[str, Any]:
    """Informa qué plantillas tienen su binario universal ESP8266 listo para inyección y flasheo Web Serial."""
    return service.get_prebuilt_status()


@router.post(
    "/prebuilt/{template_id}/upload",
    summary="Subir binario base universal (.bin) compilado en GitHub Actions",
)
async def upload_prebuilt_firmware(
    template_id: str,
    request: Request,
    service: FirmwareService = Depends(get_firmware_service),
) -> Dict[str, Any]:
    """Recibe un archivo .bin (application/octet-stream), valida cabecera ESP8266, CRC8266 y bloque TNCFG_MAGIC_V2!."""
    raw_bytes = await request.body()
    if not raw_bytes:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cuerpo de archivo vacío. Envía el binario .bin como application/octet-stream.",
        )
    try:
        return service.install_prebuilt_binary(template_id, raw_bytes)
    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(e),
        )


@router.post(
    "/prebuilt/sync",
    summary="Descargar binarios base precompilados desde GitHub Releases",
)
async def sync_prebuilt_firmwares(
    payload: GitHubPrebuiltSyncPayload,
    service: FirmwareService = Depends(get_firmware_service),
) -> Dict[str, Any]:
    """Descarga los binarios universales oficiales desde GitHub Releases y verifica su integridad."""
    try:
        return await service.sync_prebuilt_from_github(
            repo=payload.repo,
            tag=payload.tag,
            template_id=payload.template_id,
        )
    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(e),
        )
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Error descargando binarios desde GitHub Releases: {e}",
        )


@router.get("/templates", summary="Listar catálogo de plantillas de firmware")
async def list_templates(
    service: FirmwareService = Depends(get_firmware_service),
) -> List[Dict[str, Any]]:
    """Devuelve la lista de plantillas de firmware disponibles junto con el estado de su binario base."""
    manifests = service.list_templates()
    enriched = []
    for m in manifests:
        d = m.model_dump()
        d["prebuilt"] = service.prebuilt_driver.inspect_prebuilt(m.id)
        enriched.append(d)
    return enriched


@router.get("/templates/{template_id}", summary="Detalles y documentación de plantilla")
async def get_template_details(
    template_id: str,
    service: FirmwareService = Depends(get_firmware_service),
) -> Dict[str, Any]:
    """Devuelve el manifiesto completo, README y estado de binario base de la plantilla especificada."""
    details = service.get_template(template_id)
    if not details:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Plantilla de firmware no encontrada: '{template_id}'",
        )
    details["prebuilt"] = service.prebuilt_driver.inspect_prebuilt(template_id)
    return details


@router.post("/templates/{template_id}/validate", summary="Validar configuración de plantilla")
async def validate_template_config(
    template_id: str,
    payload: ConfigurationPayload,
    service: FirmwareService = Depends(get_firmware_service),
) -> Dict[str, Any]:
    """Valida los parámetros de configuración enviados por el usuario frente al esquema del manifiesto."""
    try:
        validated = service.validate_config(template_id, payload.parameters)
        return {
            "valid": True,
            "template_id": template_id,
            "parameters": validated,
        }
    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(e),
        )


@router.post("/templates/{template_id}/generate", summary="Generar código fuente configurado")
async def generate_configured_firmware(
    template_id: str,
    payload: ConfigurationPayload,
    service: FirmwareService = Depends(get_firmware_service),
) -> Dict[str, Any]:
    """Genera el código fuente personalizado en un espacio de trabajo aislado y registra el build."""
    try:
        build_record = await service.generate_build(template_id, payload.parameters)
        return build_record
    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(e),
        )
    except FileNotFoundError as e:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(e),
        )
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error inesperado al generar código: {e}",
        )


@router.post("/builds/{build_id}/compile", summary="Compilar firmware generado")
async def compile_firmware_build(
    build_id: str,
    payload: Optional[CompilePayload] = None,
    service: FirmwareService = Depends(get_firmware_service),
) -> Dict[str, Any]:
    """Inicia la compilación del firmware en el espacio de trabajo generado."""
    try:
        driver_override = None
        if payload and payload.force_mock:
            from firmware.compilation.mock_driver import MockCompilerDriver
            driver_override = MockCompilerDriver()

        result = await service.compile_build(build_id, driver_override=driver_override)
        return result
    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(e),
        )
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error durante la compilación: {e}",
        )


@router.get("/builds/{build_id}", summary="Estado y metadatos de build")
async def get_build_status(
    build_id: str,
    service: FirmwareService = Depends(get_firmware_service),
) -> Dict[str, Any]:
    """Consulta el estado del build, porcentaje y salida de compilación redactada."""
    record = await service.get_build(build_id)
    if not record:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Build no encontrado: '{build_id}'",
        )
    return record


@router.get("/builds/{build_id}/binary", summary="Descargar binario compilado (.bin)")
async def download_firmware_binary(
    build_id: str,
    service: FirmwareService = Depends(get_firmware_service),
):
    """Descarga el archivo binario compilado listo para flasheo externo o Web Serial."""
    binary_path = service.get_binary_path(build_id)
    if not binary_path or not os.path.isfile(binary_path):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Binario compilado no encontrado para este build. Compila primero el firmware.",
        )
    filename = os.path.basename(binary_path)
    return FileResponse(
        binary_path,
        media_type="application/octet-stream",
        filename=filename,
    )


@router.get("/builds/{build_id}/source", summary="Descargar código fuente configurado (.zip)")
async def download_firmware_source(
    build_id: str,
    service: FirmwareService = Depends(get_firmware_service),
):
    """Descarga el código fuente C++ configurado con todas las variables sustituidas en un archivo .zip."""
    zip_path = service.get_source_zip(build_id)
    if not zip_path or not os.path.isfile(zip_path):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Espacio de trabajo o fuentes no disponibles para descarga.",
        )
    filename = os.path.basename(zip_path)
    return FileResponse(
        zip_path,
        media_type="application/zip",
        filename=filename,
    )


@router.get("/history", summary="Historial de compilaciones")
async def list_firmware_history(
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    service: FirmwareService = Depends(get_firmware_service),
) -> Dict[str, Any]:
    """Lista las compilaciones anteriores registradas en controller.db."""
    total, builds = await service.list_history(limit=limit, offset=offset)
    return {
        "total": total,
        "limit": limit,
        "offset": offset,
        "builds": builds,
    }
