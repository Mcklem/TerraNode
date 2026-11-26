import ipaddress
import re
from typing import Any, Dict, List, Literal, Optional, Union
from pydantic import BaseModel, Field, field_validator


ParameterType = Literal[
    "string",
    "password",
    "secret",
    "ip",
    "port",
    "number",
    "boolean",
    "select",
    "pin",
    "interval",
]


class BoardProfile(BaseModel):
    fqbn: str
    name: Optional[str] = None
    architecture: Optional[str] = "esp8266"
    flash_size: Optional[str] = "4M"


class ParameterOption(BaseModel):
    value: Union[str, int, float]
    label: str


class ParameterCondition(BaseModel):
    param: str
    equals: Union[str, int, float, bool]


class FirmwareParameter(BaseModel):
    id: str
    label: str
    type: ParameterType
    required: bool = True
    default: Optional[Any] = None
    sensitive: bool = False
    description: Optional[str] = None
    min: Optional[float] = None
    max: Optional[float] = None
    step: Optional[float] = None
    min_length: Optional[int] = None
    max_length: Optional[int] = None
    options: Optional[List[ParameterOption]] = None
    validation_regex: Optional[str] = None
    visible_when: Optional[ParameterCondition] = None


class Dependency(BaseModel):
    name: str
    version: Optional[str] = None


class BuildOptions(BaseModel):
    optimize: bool = True
    cpu_freq: Optional[int] = None
    flash_mode: Optional[str] = None


class FirmwareManifest(BaseModel):
    id: str
    name: str
    description: str
    version: str
    category: str = "firmata"
    author: Optional[str] = None
    board: BoardProfile
    upload_methods: List[str] = Field(
        default_factory=lambda: ["web_serial", "binary_download", "source_download"]
    )
    parameters: List[FirmwareParameter] = Field(default_factory=list)
    dependencies: List[Dependency] = Field(default_factory=list)
    build: BuildOptions = Field(default_factory=BuildOptions)


def validate_parameter_value(param: FirmwareParameter, raw_value: Any) -> Any:
    """Validates and coerces a single parameter value according to its definition."""
    # Check if empty or missing
    if raw_value is None or raw_value == "":
        if param.required:
            if param.default is not None:
                raw_value = param.default
            else:
                raise ValueError(f"El parámetro '{param.label}' ({param.id}) es obligatorio.")
        else:
            return param.default

    param_type = param.type

    if param_type in ("string", "password", "secret"):
        val_str = str(raw_value).strip()
        if param.min_length is not None and len(val_str) < param.min_length:
            raise ValueError(
                f"'{param.label}' debe tener al menos {param.min_length} caracteres."
            )
        if param.max_length is not None and len(val_str) > param.max_length:
            raise ValueError(
                f"'{param.label}' no puede exceder {param.max_length} caracteres."
            )
        if param.validation_regex:
            if not re.match(param.validation_regex, val_str):
                raise ValueError(f"'{param.label}' no cumple con el formato requerido.")
        return val_str

    elif param_type == "ip":
        val_str = str(raw_value).strip()
        try:
            ipaddress.IPv4Address(val_str)
            return val_str
        except ipaddress.AddressValueError:
            raise ValueError(f"'{param.label}' ({val_str}) no es una dirección IPv4 válida.")

    elif param_type == "port":
        try:
            val_int = int(raw_value)
            if not (1 <= val_int <= 65535):
                raise ValueError()
            return val_int
        except (ValueError, TypeError):
            raise ValueError(f"'{param.label}' debe ser un puerto de red válido entre 1 y 65535.")

    elif param_type in ("number", "interval"):
        try:
            val_num = float(raw_value) if "." in str(raw_value) else int(raw_value)
            if param.min is not None and val_num < param.min:
                raise ValueError(f"'{param.label}' debe ser mayor o igual a {param.min}.")
            if param.max is not None and val_num > param.max:
                raise ValueError(f"'{param.label}' no puede superar {param.max}.")
            return val_num
        except (ValueError, TypeError) as e:
            if str(e):
                raise
            raise ValueError(f"'{param.label}' debe ser un valor numérico válido.")

    elif param_type == "boolean":
        if isinstance(raw_value, bool):
            return raw_value
        val_str = str(raw_value).lower().strip()
        if val_str in ("true", "1", "yes", "on"):
            return True
        elif val_str in ("false", "0", "no", "off"):
            return False
        raise ValueError(f"'{param.label}' debe ser un valor booleano (true/false).")

    elif param_type == "select":
        val_str = str(raw_value).strip()
        if param.options:
            allowed = [str(opt.value) for opt in param.options]
            if val_str not in allowed:
                raise ValueError(
                    f"'{param.label}' contiene un valor inválido '{val_str}'. Opciones: {allowed}."
                )
        return val_str

    elif param_type == "pin":
        val_str = str(raw_value).strip().upper()
        # Common ESP8266 pins: D0-D8, A0, or raw GPIO numbers
        if not re.match(r"^(D[0-8]|A0|GPIO[0-9]{1,2}|[0-9]{1,2})$", val_str):
            raise ValueError(f"'{param.label}' ({val_str}) no es una designación de pin válida.")
        return val_str

    return raw_value


def is_parameter_active(
    param: FirmwareParameter, resolved_values: Dict[str, Any]
) -> bool:
    """Evaluates whether a conditional parameter is active given already-resolved values."""
    if param.visible_when is None:
        return True

    actual = resolved_values.get(param.visible_when.param)
    expected = param.visible_when.equals
    if isinstance(expected, bool):
        if isinstance(actual, bool):
            return actual is expected
        return str(actual).strip().lower() in (("true", "1", "yes", "on") if expected else ("false", "0", "no", "off"))
    return str(actual) == str(expected)


def _validate_static_ip_network(validated: Dict[str, Any]) -> None:
    """Cross-validates static IP, gateway, and subnet mask consistency when static IP mode is enabled."""
    use_static = validated.get("USE_STATIC_IP")
    if use_static is None or str(use_static).strip().lower() not in ("1", "true"):
        return

    static_ip_str = validated.get("STATIC_IP")
    gateway_str = validated.get("GATEWAY_IP")
    subnet_str = validated.get("SUBNET_MASK")

    if not (static_ip_str and gateway_str and subnet_str):
        return

    # Validate subnet mask is a valid contiguous IPv4 netmask usable for a LAN
    try:
        mask_net = ipaddress.IPv4Network(f"0.0.0.0/{subnet_str}", strict=False)
    except (ipaddress.AddressValueError, ipaddress.NetmaskValueError, ValueError):
        raise ValueError(
            f"'Máscara de subred' ({subnet_str}) no es una máscara de subred IPv4 válida (ej. 255.255.255.0)."
        )

    if str(mask_net.netmask) != str(subnet_str) or not (1 <= mask_net.prefixlen <= 30):
        raise ValueError(
            f"'Máscara de subred' ({subnet_str}) debe ser una máscara de red local válida (ej. 255.255.255.0)."
        )

    ip_obj = ipaddress.IPv4Address(static_ip_str)
    gw_obj = ipaddress.IPv4Address(gateway_str)

    if ip_obj == ipaddress.IPv4Address("0.0.0.0"):
        raise ValueError("'Dirección IP estática' no puede ser 0.0.0.0.")

    network = ipaddress.IPv4Network(f"{static_ip_str}/{subnet_str}", strict=False)

    if ip_obj == network.network_address or ip_obj == network.broadcast_address:
        raise ValueError(
            f"La IP estática ({static_ip_str}) no puede ser la dirección de red ni de broadcast de {network}."
        )

    if gw_obj not in network:
        raise ValueError(
            f"La puerta de enlace ({gateway_str}) no pertenece a la misma subred ({network}) que la IP estática ({static_ip_str})."
        )

    if gw_obj == network.network_address or gw_obj == network.broadcast_address:
        raise ValueError(
            f"La puerta de enlace ({gateway_str}) no puede ser la dirección de red ni de broadcast de {network}."
        )

    if ip_obj == gw_obj:
        raise ValueError(
            f"La IP estática ({static_ip_str}) no puede coincidir con la puerta de enlace ({gateway_str})."
        )


def validate_user_parameters(
    manifest: FirmwareManifest, user_values: Dict[str, Any]
) -> Dict[str, Any]:
    """Validates all user-submitted values against the manifest parameter schema.
    
    Returns a cleaned, validated dictionary with all parameters resolved.
    """
    validated: Dict[str, Any] = {}

    # Pass 1: Resolve unconditional parameters first so visible_when checks are order-independent
    unconditional = [p for p in manifest.parameters if p.visible_when is None]
    conditional = [p for p in manifest.parameters if p.visible_when is not None]

    for param in unconditional:
        raw = user_values.get(param.id)
        validated[param.id] = validate_parameter_value(param, raw)

    # Pass 2: Resolve conditional parameters only when active; inactive ones resolve to empty string
    for param in conditional:
        if is_parameter_active(param, validated):
            raw = user_values.get(param.id)
            validated[param.id] = validate_parameter_value(param, raw)
        else:
            validated[param.id] = ""

    # Pass 3: Cross-parameter network validation (static IP consistency)
    _validate_static_ip_network(validated)

    return validated
