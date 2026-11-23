import asyncio
import json
import unittest
from unittest.mock import MagicMock
from fastapi.testclient import TestClient
from core.settings import Settings
from api.app import create_app
from api.dependencies import system_container
from mcp_server.server import create_mcp_server
from mcp_server.tools.system_tools import register_system_tools
import api.routes.events as events_route


class TestSecurityMasterTaxonomy(unittest.TestCase):
    """Unit tests validating Master Security Vulnerability Taxonomy fixes (TN-HW, TN-BE, TN-AI)."""

    def test_tn_be_01_safe_localhost_binding_default(self):
        """[TN-BE-01] Verify that default API_HOST is restricted to loopback 127.0.0.1."""
        default_settings = Settings()
        self.assertEqual(default_settings.api_host, "127.0.0.1")

    def test_tn_ai_01_mcp_defensive_instructions(self):
        """[TN-AI-01] Verify MCP server instructions enforce anti-prompt injection and physical invariants."""
        mcp = create_mcp_server()
        instructions = getattr(mcp, "instructions", "") or ""
        self.assertIn("UNTRUSTED DATA", instructions)
        self.assertIn("CYBER-PHYSICAL INVARIANTS", instructions)
        self.assertIn("SAFETY RULES PROTECTION", instructions)

    def test_tn_ai_02_toggle_rule_safety_guardrail(self):
        """[TN-AI-02] Verify MCP toggle_rule blocks AI from disabling safety-critical rules without HITL."""
        mock_mcp = MagicMock()
        tools_dict = {}

        def mock_tool(name, description):
            def decorator(func):
                tools_dict[name] = func
                return func
            return decorator

        mock_mcp.tool = mock_tool
        register_system_tools(mock_mcp)

        toggle_rule_fn = tools_dict["toggle_rule"]

        # Setup mock rule engine
        mock_rule_engine = MagicMock()
        mock_rule_engine.rules_config = {
            "riesgo_heladas": {
                "enabled": True,
                "safety_critical": True,
                "condition": {"device": "env_01", "operator": "<", "value": -5},
            },
            "irrigation_comfort_rule": {
                "enabled": True,
                "safety_critical": False,
                "condition": {"device": "soil_01", "operator": "<", "value": 30},
            },
        }
        mock_rule_engine._rule_states = {}
        mock_rule_engine.toggle_rule.side_effect = lambda r_id: False

        system_container.rule_engine = mock_rule_engine

        try:
            # 1. Attempting to disable safety-critical rule MUST be blocked
            res_json = toggle_rule_fn(rule_id="riesgo_heladas", enabled=False)
            res = json.loads(res_json)
            self.assertTrue(res.get("action_blocked"))
            self.assertIn("Safety Invariant Violation", res.get("error", ""))
            self.assertTrue(res.get("safety_critical"))

            # 2. Attempting to disable non-critical rule is permitted
            res_non_critical = toggle_rule_fn(rule_id="irrigation_comfort_rule", enabled=False)
            res_nc = json.loads(res_non_critical)
            self.assertTrue(res_nc.get("success"))
            self.assertFalse(res_nc.get("enabled"))

            # 3. Re-enabling a safety-critical rule is permitted
            mock_rule_engine.rules_config["riesgo_heladas"]["enabled"] = False
            res_enable = toggle_rule_fn(rule_id="riesgo_heladas", enabled=True)
            res_en = json.loads(res_enable)
            self.assertTrue(res_en.get("success"))
            self.assertTrue(res_en.get("enabled"))
        finally:
            system_container.rule_engine = None

    def test_tn_be_04_sse_concurrency_limiting(self):
        """[TN-BE-04] Verify SSE endpoint returns 429 when concurrency ceiling is reached."""
        app = create_app()
        client = TestClient(app)

        # Mock active SSE connections to reach limit
        original_connections = events_route._active_sse_connections
        try:
            events_route._active_sse_connections = events_route.MAX_CONCURRENT_SSE_CONNECTIONS

            # Requesting another SSE connection while at ceiling must yield 429
            resp = client.get("/api/v1/events/stream")
            self.assertEqual(resp.status_code, 429)
            self.assertIn("Too many concurrent SSE connections", resp.json().get("detail", ""))
        finally:
            events_route._active_sse_connections = original_connections

    def test_tn_hw_firmware_defense_comments_and_clamps(self):
        """[TN-HW-01, TN-HW-02, TN-HW-05] Verify firmware files contain audit comments and safety invariants."""
        template_path = "iot_hardware/firmware/templates/secure_firmata_wifi/SecureStandardFirmataWiFi.ino"
        with open(template_path, "r", encoding="utf-8") as f:
            content = f.read()

        # [TN-HW-01] Clamp buffer
        self.assertIn("[TN-HW-01]", content)
        self.assertIn("const byte maxAllowed = sizeof(i2cRxData) - 2;", content)

        # [TN-HW-02] OOB read fix
        self.assertIn("[TN-HW-02]", content)
        self.assertIn("if (i + 1 < I2C_MAX_QUERIES)", content)

        # [TN-HW-05] Autonomous 15-minute hard stop
        self.assertIn("[TN-HW-05]", content)
        self.assertIn("HARD_STOP_MAX_RUNTIME_MS", content)
        self.assertIn("pinTurnedOnMillis", content)


if __name__ == "__main__":
    unittest.main()
