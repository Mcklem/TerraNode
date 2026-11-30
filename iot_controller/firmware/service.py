import inspect
import os
import re
import uuid
from typing import Any, Dict, List, Optional, Tuple
import httpx
from firmware.catalog import FirmwareCatalog
from firmware.compilation.base import BaseCompilerDriver
from firmware.compilation.prebuilt_patcher import PrebuiltPatcherDriver
from firmware.engine import TemplateEngine
from firmware.manifest import FirmwareManifest, validate_user_parameters
from firmware.repository import FirmwareRepository
from firmware.workspace import WorkspaceManager
from storage.database import Database
from utils.logging import get_logger

GITHUB_REPO_REGEX = re.compile(r"^[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}$")
GITHUB_TAG_REGEX = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
MAX_PREBUILT_BINARY_BYTES = 2 * 1024 * 1024  # 2 MB safety cap


class FirmwareService:
    """Unified service layer orchestrating firmware catalog, generation, binary patching, and storage."""

    def __init__(
        self,
        database: Optional[Database] = None,
        templates_dir: Optional[str] = None,
        workspaces_dir: Optional[str] = None,
        prebuilt_dir: Optional[str] = None,
        compiler_driver: Optional[BaseCompilerDriver] = None,
    ):
        self._logger = get_logger("FirmwareService")
        self.catalog = FirmwareCatalog(templates_dir)
        self.engine = TemplateEngine()
        self.workspace_mgr = WorkspaceManager(workspaces_dir)

        # Database and repository
        self.db = database or Database()
        self.repo = FirmwareRepository(self.db)

        # In-memory ephemeral stores for validated params & secrets during build lifecycle (never persisted to DB)
        self._active_build_secrets: Dict[str, List[str]] = {}
        self._active_build_params: Dict[str, Dict[str, Any]] = {}

        # Always keep a PrebuiltPatcherDriver instance for prebuilt management/status
        self.prebuilt_driver = PrebuiltPatcherDriver(prebuilt_dir=prebuilt_dir)

        # Default compiler driver: Zero-compiler PrebuiltPatcherDriver (no arduino-cli dependency!)
        if compiler_driver:
            self.compiler = compiler_driver
        else:
            self.compiler = self.prebuilt_driver
            self._logger.info(
                "FirmwareService initialized in zero-compiler mode using PrebuiltPatcherDriver."
            )

    def get_prebuilt_status(self) -> Dict[str, Any]:
        """Return prebuilt universal binary availability for all catalog templates."""
        items = []
        for manifest in self.catalog.list_manifests():
            status = self.prebuilt_driver.inspect_prebuilt(manifest.id)
            status["template_name"] = manifest.name
            status["template_version"] = manifest.version
            status["fqbn"] = manifest.board.fqbn
            items.append(status)
        return {
            "engine": "prebuilt_binary_patcher",
            "requires_local_compiler": False,
            "prebuilt_dir": self.prebuilt_driver.prebuilt_dir,
            "templates": items,
        }

    def install_prebuilt_binary(self, template_id: str, raw_bytes: bytes) -> Dict[str, Any]:
        """Validate and store a prebuilt universal ESP8266 `.bin` for a template."""
        manifest = self.catalog.get_manifest(template_id)
        if not manifest:
            raise ValueError(f"Plantilla de firmware no encontrada: '{template_id}'")
        if len(raw_bytes) > MAX_PREBUILT_BINARY_BYTES:
            raise ValueError("El archivo binario supera el límite seguro de 2 MB.")
        return self.prebuilt_driver.save_prebuilt_binary(template_id, raw_bytes, manifest=manifest)

    async def sync_prebuilt_from_github(
        self,
        repo: str,
        tag: str = "firmware-latest",
        template_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Download official prebuilt ESP8266 `.bin` binaries from a GitHub Release
        (works with free public GitHub Releases) and validate every byte before storing.
        """
        repo_clean = str(repo or "").strip()
        tag_clean = str(tag or "firmware-latest").strip()
        if not GITHUB_REPO_REGEX.match(repo_clean):
            raise ValueError("Formato de repositorio GitHub inválido. Usa 'propietario/repositorio'.")
        if not GITHUB_TAG_REGEX.match(tag_clean):
            raise ValueError("Etiqueta de release inválida (solo letras, números, '.', '-' o '_').")

        manifests = self.catalog.list_manifests()
        if template_id:
            manifests = [m for m in manifests if m.id == template_id]
            if not manifests:
                raise ValueError(f"Plantilla de firmware no encontrada: '{template_id}'")

        synced: List[Dict[str, Any]] = []
        errors: List[Dict[str, str]] = []

        async with httpx.AsyncClient(timeout=30.0, follow_redirects=True) as client:
            for manifest in manifests:
                url = f"https://github.com/{repo_clean}/releases/download/{tag_clean}/{manifest.id}.bin"
                try:
                    resp = await client.get(url, headers={"User-Agent": "TerraNode-FirmwareStudio/2.0"})
                    # Guard redirect destination against SSRF (GitHub redirects release assets to *.githubusercontent.com)
                    final_host = (resp.url.host or "").lower()
                    if not (
                        final_host == "github.com"
                        or final_host.endswith(".github.com")
                        or final_host.endswith(".githubusercontent.com")
                    ):
                        raise ValueError(f"Redirección fuera de dominios GitHub bloqueada ({final_host}).")
                    if resp.status_code == 404:
                        errors.append({
                            "template_id": manifest.id,
                            "error": f"No encontrado en release '{tag_clean}' ({url}).",
                        })
                        continue
                    resp.raise_for_status()
                    if len(resp.content) > MAX_PREBUILT_BINARY_BYTES:
                        raise ValueError("El archivo descargado excede 2 MB.")
                    installed = self.prebuilt_driver.save_prebuilt_binary(
                        manifest.id, resp.content, manifest=manifest
                    )
                    synced.append(installed)
                except Exception as exc:
                    errors.append({"template_id": manifest.id, "error": str(exc)})

        return {
            "repo": repo_clean,
            "tag": tag_clean,
            "synced": synced,
            "errors": errors,
        }

    def list_templates(self) -> List[FirmwareManifest]:
        """Returns all discovered templates."""
        return self.catalog.list_manifests()

    def get_template(self, template_id: str) -> Optional[Dict[str, Any]]:
        """Returns template manifest and README documentation."""
        manifest = self.catalog.get_manifest(template_id)
        if not manifest:
            return None
        readme = self.catalog.get_readme(template_id)
        data = manifest.model_dump()
        data["readme"] = readme
        return data

    def validate_config(
        self, template_id: str, raw_params: Dict[str, Any]
    ) -> Dict[str, Any]:
        """Validates configuration parameters against the manifest."""
        manifest = self.catalog.get_manifest(template_id)
        if not manifest:
            raise ValueError(f"Plantilla de firmware no encontrada: '{template_id}'")
        return validate_user_parameters(manifest, raw_params)

    async def generate_build(
        self, template_id: str, raw_params: Dict[str, Any]
    ) -> Dict[str, Any]:
        """Validates inputs, creates an isolated workspace, and generates configured source code."""
        manifest = self.catalog.get_manifest(template_id)
        if not manifest:
            raise ValueError(f"Plantilla de firmware no encontrada: '{template_id}'")

        template_dir = self.catalog.get_template_dir(template_id)
        if not template_dir:
            raise FileNotFoundError(f"Directorio de plantilla no encontrado para '{template_id}'")

        # 1. Validate parameters
        validated_params = validate_user_parameters(manifest, raw_params)

        # 2. Extract public params (excluding sensitive/passwords) for database audit
        sensitive_ids = {p.id for p in manifest.parameters if p.sensitive or p.type in ("password", "secret")}
        public_params = {k: v for k, v in validated_params.items() if k not in sensitive_ids}
        secrets_list = [str(v) for k, v in validated_params.items() if k in sensitive_ids]

        # 3. Create build ID and isolate workspace
        build_id = str(uuid.uuid4())
        workspace_dir = self.workspace_mgr.create_workspace(build_id)

        # Store secrets and validated parameters in memory ONLY for the active build lifecycle
        self._active_build_secrets[build_id] = secrets_list
        self._active_build_params[build_id] = dict(validated_params)

        # 4. Generate configured source files
        try:
            generated_files = self.engine.generate(
                template_dir=template_dir,
                parameters=validated_params,
                output_dir=workspace_dir,
            )

            # 5. Persist record in database
            build_record = await self.repo.create_build(
                build_id=build_id,
                template_id=template_id,
                template_version=manifest.version,
                target_fqbn=manifest.board.fqbn,
                public_params=public_params,
            )

            build_record["generated_files_count"] = len(generated_files)
            return build_record

        except Exception as e:
            self.workspace_mgr.clean_workspace(build_id)
            self._logger.error(f"Error generating build {build_id}: {e}")
            raise

    async def compile_build(
        self, build_id: str, driver_override: Optional[BaseCompilerDriver] = None
    ) -> Dict[str, Any]:
        """Executes compilation for an existing generated build workspace."""
        build_record = await self.repo.get_build(build_id)
        if not build_record:
            raise ValueError(f"Build ID '{build_id}' no encontrado.")

        manifest = self.catalog.get_manifest(build_record["template_id"])
        if not manifest:
            raise ValueError(f"Plantilla '{build_record['template_id']}' ya no existe en el catálogo.")

        workspace_dir = self.workspace_mgr.get_workspace_dir(build_id)
        sketch_path = self.workspace_mgr.get_primary_ino_file(build_id)
        if not sketch_path:
            raise FileNotFoundError(f"Archivo .ino no encontrado en el espacio de trabajo de {build_id}.")

        # Update status to COMPILING
        await self.repo.update_status(
            build_id=build_id,
            status="COMPILING",
            status_message="Generando binario ESP8266 personalizado con inyección de configuración...",
        )

        compiler = driver_override or self.compiler
        secrets_to_redact = self._active_build_secrets.get(build_id, [])
        build_params = self._active_build_params.get(build_id)

        try:
            compile_sig = inspect.signature(compiler.compile)
            compile_kwargs: Dict[str, Any] = {
                "workspace_dir": workspace_dir,
                "sketch_path": sketch_path,
                "manifest": manifest,
                "secrets_to_redact": secrets_to_redact,
            }
            if "parameters" in compile_sig.parameters:
                compile_kwargs["parameters"] = build_params

            result = await compiler.compile(**compile_kwargs)

            if result.success:
                updated = await self.repo.update_status(
                    build_id=build_id,
                    status="COMPILED",
                    status_message="Binario ESP8266 personalizado listo para grabación por Web Serial.",
                    compiler_output=result.compiler_output,
                    binary_filename=result.binary_filename,
                    binary_size_bytes=result.binary_size_bytes,
                    checksum_sha256=result.checksum_sha256,
                )
            else:
                updated = await self.repo.update_status(
                    build_id=build_id,
                    status="FAILED",
                    status_message=f"Error al generar binario: {result.error}",
                    compiler_output=result.compiler_output,
                )

            # Clean memory secrets and parameters once binary is built (keep params on failure so user can retry after uploading prebuilt!)
            if result.success:
                self._active_build_secrets.pop(build_id, None)
                self._active_build_params.pop(build_id, None)
            return updated or {}

        except Exception as e:
            self._logger.error(f"Unexpected error compiling build {build_id}: {e}")
            await self.repo.update_status(
                build_id=build_id,
                status="FAILED",
                status_message=f"Excepción inesperada: {e}",
                compiler_output=str(e),
            )
            self._active_build_secrets.pop(build_id, None)
            self._active_build_params.pop(build_id, None)
            raise

    async def get_build(self, build_id: str) -> Optional[Dict[str, Any]]:
        """Retrieves a build record by ID."""
        return await self.repo.get_build(build_id)

    async def list_history(
        self, limit: int = 50, offset: int = 0
    ) -> Tuple[int, List[Dict[str, Any]]]:
        """Lists build history from controller.db."""
        return await self.repo.list_builds(limit=limit, offset=offset)

    def get_binary_path(self, build_id: str) -> Optional[str]:
        """Returns path to compiled binary if it exists."""
        return self.workspace_mgr.get_binary_path(build_id)

    def get_source_zip(self, build_id: str) -> Optional[str]:
        """Packages and returns path to the configured source zip."""
        return self.workspace_mgr.create_source_zip(build_id)
