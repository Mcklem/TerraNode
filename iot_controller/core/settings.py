import os
import logging
from dataclasses import dataclass
from typing import Optional
from dotenv import load_dotenv

# Search for .env in iot_controller directory first, then fallback to current directory
_controller_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_env_path = os.path.join(_controller_dir, ".env")
if os.path.exists(_env_path):
    load_dotenv(_env_path)
else:
    load_dotenv()


@dataclass
class Settings:
    """Centralized application settings loaded from environment variables and .env file."""

    log_level: str = os.getenv("LOG_LEVEL", "INFO").upper()
    config_path: str = os.getenv("CONFIG_PATH", "config/system.yaml")
    database_url: str = os.getenv("DATABASE_URL", "sqlite:///controller.db")
    mock_nodes: bool = os.getenv("MOCK_NODES", "false").lower() in ("true", "1", "yes")
    log_readings: bool = os.getenv("LOG_READINGS", "true").lower() in ("true", "1", "yes")
    log_rule_evaluations: bool = os.getenv("LOG_RULE_EVALUATIONS", "true").lower() in ("true", "1", "yes")

    # Node default connection settings
    node_arduino_wait: int = int(os.getenv("NODE_ARDUINO_WAIT", "5"))
    node_max_retries: int = int(os.getenv("NODE_MAX_RETRIES", "3"))
    node_timeout: float = float(os.getenv("NODE_TIMEOUT", "12.0"))

    # FastAPI Web Service settings
    enable_api: bool = os.getenv("ENABLE_API", "false").lower() in ("true", "1", "yes")
    # [TN-BE-01] Safe default host binding: restricts API to local machine (127.0.0.1) by default.
    # To expose externally, API_HOST=0.0.0.0 must be explicitly specified alongside API_SECRET_KEY.
    api_host: str = os.getenv("API_HOST", "127.0.0.1")
    api_port: int = int(os.getenv("API_PORT", "8000"))
    api_secret_key: Optional[str] = os.getenv("API_SECRET_KEY", "").strip() or None
    environment: str = os.getenv("ENVIRONMENT", "development").lower()
    cors_origins: str = os.getenv("CORS_ORIGINS", "")

    # Storage retention settings
    data_retention_days: int = int(os.getenv("DATA_RETENTION_DAYS", "30"))
    db_auto_purge: bool = os.getenv("DB_AUTO_PURGE", "true").lower() in ("true", "1", "yes")

    # MCP (Model Context Protocol) Server settings
    enable_mcp: bool = os.getenv("ENABLE_MCP", "false").lower() in ("true", "1", "yes")
    mcp_transport: str = os.getenv("MCP_TRANSPORT", "sse").lower()
    mcp_path: str = os.getenv("MCP_PATH", "/mcp")

    def get_log_level_int(self) -> int:
        """Convert log level string to standard logging integer level."""
        return getattr(logging, self.log_level, logging.INFO)


settings = Settings()
