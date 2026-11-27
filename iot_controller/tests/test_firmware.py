import os
import shutil
import tempfile
import unittest
from fastapi.testclient import TestClient
from api.app import create_app
from api.dependencies import system_container
from firmware.catalog import FirmwareCatalog
from firmware.compilation.mock_driver import MockCompilerDriver
from firmware.engine import TemplateEngine, format_replacement_value, sanitize_cpp_string
from firmware.manifest import (
    BoardProfile,
    FirmwareManifest,
    FirmwareParameter,
    validate_parameter_value,
    validate_user_parameters,
)
from firmware.repository import FirmwareRepository
from firmware.service import FirmwareService
from firmware.workspace import WorkspaceManager
from storage.database import Database


class TestFirmwareStudio(unittest.IsolatedAsyncioTestCase):
    """Unit and integration test suite for TerraNode Firmware Studio."""

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp()
        self.db_path = os.path.join(self.temp_dir, "test_firmware.db").replace("\\", "/")
        self.db = Database(f"sqlite:///{self.db_path}")

    def tearDown(self):
        self.db.close()
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    async def asyncSetUp(self):
        await self.db.initialize()

    def test_parameter_validation_types(self):
        """Test strict validation of different parameter types."""
        # String parameter
        p_str = FirmwareParameter(id="NAME", label="Name", type="string", min_length=3, max_length=10)
        self.assertEqual(validate_parameter_value(p_str, "NodeMCU"), "NodeMCU")
        with self.assertRaises(ValueError):
            validate_parameter_value(p_str, "ab")
        with self.assertRaises(ValueError):
            validate_parameter_value(p_str, "very_long_name_exceeding_limit")

        # IP address parameter
        p_ip = FirmwareParameter(id="IP", label="Server IP", type="ip")
        self.assertEqual(validate_parameter_value(p_ip, "192.168.1.100"), "192.168.1.100")
        with self.assertRaises(ValueError):
            validate_parameter_value(p_ip, "999.999.999.999")
        with self.assertRaises(ValueError):
            validate_parameter_value(p_ip, "not_an_ip")

        # Port parameter
        p_port = FirmwareParameter(id="PORT", label="Port", type="port")
        self.assertEqual(validate_parameter_value(p_port, "3030"), 3030)
        self.assertEqual(validate_parameter_value(p_port, 80), 80)
        with self.assertRaises(ValueError):
            validate_parameter_value(p_port, 70000)
        with self.assertRaises(ValueError):
            validate_parameter_value(p_port, -1)

        # Number parameter
        p_num = FirmwareParameter(id="NUM", label="Interval", type="number", min=10, max=100)
        self.assertEqual(validate_parameter_value(p_num, 50), 50)
        with self.assertRaises(ValueError):
            validate_parameter_value(p_num, 5)
        with self.assertRaises(ValueError):
            validate_parameter_value(p_num, 200)

        # Boolean parameter
        p_bool = FirmwareParameter(id="ACTIVE", label="Active", type="boolean")
        self.assertTrue(validate_parameter_value(p_bool, "true"))
        self.assertTrue(validate_parameter_value(p_bool, "1"))
        self.assertFalse(validate_parameter_value(p_bool, "false"))
        self.assertFalse(validate_parameter_value(p_bool, "0"))

        # Select parameter
        from firmware.manifest import ParameterOption
        p_sel = FirmwareParameter(
            id="MODE",
            label="Mode",
            type="select",
            options=[ParameterOption(value="0", label="Zero"), ParameterOption(value="1", label="One")],
        )
        self.assertEqual(validate_parameter_value(p_sel, "1"), "1")
        with self.assertRaises(ValueError):
            validate_parameter_value(p_sel, "2")

    def test_cpp_string_sanitization(self):
        """Test escaping of dangerous characters in C++ macro substitutions."""
        injection_attempt = 'secret"; system("reboot"); //'
        sanitized = sanitize_cpp_string(injection_attempt)
        self.assertEqual(sanitized, 'secret\\"; system(\\"reboot\\"); //')

        newlines_attempt = "line1\nline2\rline3\\path"
        sanitized2 = sanitize_cpp_string(newlines_attempt)
        self.assertEqual(sanitized2, "line1\\nline2\\rline3\\\\path")

    def test_catalog_discovery(self):
        """Test discovering templates in iot_hardware/firmware/templates."""
        catalog = FirmwareCatalog()
        manifests = catalog.list_manifests()
        self.assertGreaterEqual(len(manifests), 2)

        template_ids = [m.id for m in manifests]
        self.assertIn("secure_firmata_wifi", template_ids)
        self.assertIn("standard_firmata_wifi", template_ids)

        secure_m = catalog.get_manifest("secure_firmata_wifi")
        self.assertIsNotNone(secure_m)
        self.assertEqual(secure_m.board.fqbn, "esp8266:esp8266:nodemcuv2")

        readme = catalog.get_readme("secure_firmata_wifi")
        self.assertIsNotNone(readme)
        self.assertIn("Autenticación Sysex", readme)

    def test_template_engine_generation(self):
        """Test generating configured files and placeholder replacement."""
        catalog = FirmwareCatalog()
        template_dir = catalog.get_template_dir("secure_firmata_wifi")
        self.assertIsNotNone(template_dir)

        output_dir = os.path.join(self.temp_dir, "generated_test")
        engine = TemplateEngine()

        params = {
            "WIFI_SSID": "TerraNet_Guest",
            "WIFI_PASS": 'Secret\\"WPA\\"Pass',
            "NODE_AUTH_KEY": "secure_token_12345",
            "NODE_HOSTNAME": "greenhouse-node-01",
            "USE_STATIC_IP": "0",
            "STATIC_IP": "",
            "GATEWAY_IP": "",
            "SUBNET_MASK": "",
            "SERVER_PORT": 3030,
            "WATCHDOG_TIMEOUT_MS": 8000,
            "USE_TLS_SECURITY": "0",
        }

        files = engine.generate(template_dir, params, output_dir)
        self.assertGreater(len(files), 0)

        # Verify wifiConfig.h substitution
        wificonfig_path = os.path.join(output_dir, "wifiConfig.h")
        self.assertTrue(os.path.isfile(wificonfig_path))
        with open(wificonfig_path, "r", encoding="utf-8") as f:
            content = f.read()

        self.assertIn('#define SECRET_WIFI_SSID "TerraNet_Guest"', content)
        self.assertIn('#define SECRET_NODE_AUTH_KEY "secure_token_12345"', content)
        self.assertIn("#define USE_STATIC_IP 0", content)
        self.assertIn('#define STATIC_IP_STR ""', content)
        self.assertIn("#define SERVER_PORT 3030", content)
        self.assertNotIn("{{WIFI_SSID}}", content)
        self.assertNotIn("{{NODE_AUTH_KEY}}", content)
        self.assertNotIn("{{USE_STATIC_IP}}", content)
        self.assertNotIn("{{STATIC_IP}}", content)

        # Verify SecureStandardFirmataWiFi.ino watchdog substitution
        ino_path = os.path.join(output_dir, "SecureStandardFirmataWiFi.ino")
        self.assertTrue(os.path.isfile(ino_path))
        with open(ino_path, "r", encoding="utf-8") as f:
            ino_content = f.read()
        self.assertIn("#define WATCHDOG_TIMEOUT_MS         8000", ino_content)

    def test_static_ip_validation_and_generation(self):
        """Test conditional DHCP vs Static IP validation and template generation."""
        self.assertEqual(format_replacement_value(None), "")

        catalog = FirmwareCatalog()
        secure_manifest = catalog.get_manifest("secure_firmata_wifi")
        standard_manifest = catalog.get_manifest("standard_firmata_wifi")
        self.assertIsNotNone(secure_manifest)
        self.assertIsNotNone(standard_manifest)

        base_secure = {
            "WIFI_SSID": "FarmWiFi",
            "WIFI_PASS": "ValidPass123",
            "NODE_AUTH_KEY": "valid_token_3030",
            "NODE_HOSTNAME": "node-01",
            "SERVER_PORT": 3030,
            "WATCHDOG_TIMEOUT_MS": 5000,
            "USE_TLS_SECURITY": "0",
        }

        # 1. DHCP mode ignores static IP fields even if omitted or invalid strings are supplied
        dhcp_validated = validate_user_parameters(
            secure_manifest,
            {**base_secure, "USE_STATIC_IP": "0", "STATIC_IP": "invalid_ignored"},
        )
        self.assertEqual(dhcp_validated["USE_STATIC_IP"], "0")
        self.assertEqual(dhcp_validated["STATIC_IP"], "")
        self.assertEqual(dhcp_validated["GATEWAY_IP"], "")
        self.assertEqual(dhcp_validated["SUBNET_MASK"], "")

        # 2. Static IP mode validates and accepts consistent LAN parameters
        static_validated = validate_user_parameters(
            secure_manifest,
            {
                **base_secure,
                "USE_STATIC_IP": "1",
                "STATIC_IP": "192.168.1.55",
                "GATEWAY_IP": "192.168.1.1",
                "SUBNET_MASK": "255.255.255.0",
            },
        )
        self.assertEqual(static_validated["USE_STATIC_IP"], "1")
        self.assertEqual(static_validated["STATIC_IP"], "192.168.1.55")
        self.assertEqual(static_validated["GATEWAY_IP"], "192.168.1.1")
        self.assertEqual(static_validated["SUBNET_MASK"], "255.255.255.0")

        # 3. Static IP mode rejects mismatched subnet / invalid netmask / gateway collision / broadcast
        invalid_cases = [
            # Gateway in different subnet
            {"STATIC_IP": "192.168.1.55", "GATEWAY_IP": "192.168.0.1", "SUBNET_MASK": "255.255.255.0"},
            # Non-contiguous netmask
            {"STATIC_IP": "192.168.1.55", "GATEWAY_IP": "192.168.1.1", "SUBNET_MASK": "255.0.255.0"},
            # Static IP == Gateway
            {"STATIC_IP": "192.168.1.1", "GATEWAY_IP": "192.168.1.1", "SUBNET_MASK": "255.255.255.0"},
            # Broadcast IP
            {"STATIC_IP": "192.168.1.255", "GATEWAY_IP": "192.168.1.1", "SUBNET_MASK": "255.255.255.0"},
            # Network address IP
            {"STATIC_IP": "192.168.1.0", "GATEWAY_IP": "192.168.1.1", "SUBNET_MASK": "255.255.255.0"},
        ]
        for bad_net in invalid_cases:
            with self.assertRaises(ValueError):
                validate_user_parameters(
                    secure_manifest,
                    {**base_secure, "USE_STATIC_IP": "1", **bad_net},
                )

        # 4. Generate configured files for both templates in Static IP mode
        engine = TemplateEngine()
        secure_out = os.path.join(self.temp_dir, "secure_static")
        engine.generate(catalog.get_template_dir("secure_firmata_wifi"), static_validated, secure_out)
        with open(os.path.join(secure_out, "wifiConfig.h"), "r", encoding="utf-8") as f:
            sec_cfg = f.read()
        self.assertIn("#define USE_STATIC_IP 1", sec_cfg)
        self.assertIn('#define STATIC_IP_STR "192.168.1.55"', sec_cfg)
        self.assertIn('#define GATEWAY_IP_STR "192.168.1.1"', sec_cfg)
        self.assertIn('#define SUBNET_MASK_STR "255.255.255.0"', sec_cfg)

        std_validated = validate_user_parameters(
            standard_manifest,
            {
                "WIFI_SSID": "FarmWiFi",
                "WIFI_PASS": "ValidPass123",
                "SERVER_PORT": 3030,
                "USE_STATIC_IP": "1",
                "STATIC_IP": "10.0.0.42",
                "GATEWAY_IP": "10.0.0.1",
                "SUBNET_MASK": "255.255.255.0",
            },
        )
        std_out = os.path.join(self.temp_dir, "standard_static")
        engine.generate(catalog.get_template_dir("standard_firmata_wifi"), std_validated, std_out)
        with open(os.path.join(std_out, "wifiConfig.h"), "r", encoding="utf-8") as f:
            std_cfg = f.read()
        self.assertIn("#define USE_STATIC_IP 1", std_cfg)
        self.assertIn('#define STATIC_IP_STR "10.0.0.42"', std_cfg)
        self.assertIn('#define GATEWAY_IP_STR "10.0.0.1"', std_cfg)
        self.assertIn('#define SUBNET_MASK_STR "255.255.255.0"', std_cfg)

    async def test_repository_and_database(self):
        """Test persisting and querying build records in SQLite."""
        repo = FirmwareRepository(self.db)
        build_id = "test-build-uuid-001"

        record = await repo.create_build(
            build_id=build_id,
            template_id="secure_firmata_wifi",
            template_version="1.2.0",
            target_fqbn="esp8266:esp8266:nodemcuv2",
            public_params={"NODE_HOSTNAME": "test-node", "SERVER_PORT": 3030},
        )
        self.assertEqual(record["id"], build_id)
        self.assertEqual(record["status"], "QUEUED")

        # Update status
        updated = await repo.update_status(
            build_id=build_id,
            status="COMPILED",
            status_message="Compilación exitosa",
            binary_filename="firmware.bin",
            binary_size_bytes=256000,
            checksum_sha256="abcdef123456",
        )
        self.assertEqual(updated["status"], "COMPILED")
        self.assertEqual(updated["binary_filename"], "firmware.bin")

        # Query back
        fetched = await repo.get_build(build_id)
        self.assertIsNotNone(fetched)
        self.assertEqual(fetched["checksum_sha256"], "abcdef123456")

        total, builds = await repo.list_builds(limit=10, offset=0)
        self.assertEqual(total, 1)
        self.assertEqual(len(builds), 1)

    async def test_full_service_workflow(self):
        """Test full end-to-end service cycle: validate -> generate -> mock compile."""
        service = FirmwareService(
            database=self.db,
            workspaces_dir=os.path.join(self.temp_dir, "workspaces"),
            compiler_driver=MockCompilerDriver(),
        )

        # 1. Validate
        valid_params = {
            "WIFI_SSID": "MyFarmWiFi",
            "WIFI_PASS": "TopSecretPass123",
            "NODE_AUTH_KEY": "farm_secret_auth_token_3030",
            "NODE_HOSTNAME": "greenhouse-soil",
            "SERVER_PORT": 3030,
            "WATCHDOG_TIMEOUT_MS": 5000,
            "USE_TLS_SECURITY": "0",
        }
        validated = service.validate_config("secure_firmata_wifi", valid_params)
        self.assertEqual(validated["WIFI_SSID"], "MyFarmWiFi")

        # 2. Generate
        build = await service.generate_build("secure_firmata_wifi", valid_params)
        build_id = build["id"]
        self.assertEqual(build["status"], "QUEUED")

        # 3. Source zip creation
        zip_path = service.get_source_zip(build_id)
        self.assertIsNotNone(zip_path)
        self.assertTrue(os.path.isfile(zip_path))

        # 4. Compile with mock driver
        compiled = await service.compile_build(build_id)
        self.assertEqual(compiled["status"], "COMPILED")
        self.assertIsNotNone(compiled["binary_filename"])
        self.assertIsNotNone(compiled["checksum_sha256"])

        # 5. Check binary file exists
        bin_path = service.get_binary_path(build_id)
        self.assertIsNotNone(bin_path)
        self.assertTrue(os.path.isfile(bin_path))

    def test_workspace_manager_path_traversal_rejection(self):
        """Verify WorkspaceManager rejects path traversal attempts."""
        from firmware.workspace import WorkspaceManager
        wm = WorkspaceManager(os.path.join(self.temp_dir, "workspaces"))
        for malicious_id in ["../etc/passwd", "..\\system32", "build_evil", "123-not-uuid"]:
            with self.assertRaises(ValueError):
                wm.get_workspace_dir(malicious_id)


class TestFirmwareApiEndpoints(unittest.TestCase):
    """Test FastAPI REST endpoints for Firmware Studio."""

    @classmethod
    def setUpClass(cls):
        cls.temp_dir = tempfile.mkdtemp()
        cls.db_path = os.path.join(cls.temp_dir, "test_api_firmware.db").replace("\\", "/")
        cls.db = Database(f"sqlite:///{cls.db_path}")

        import asyncio
        asyncio.run(cls.db.initialize())

        # Configure system_container
        system_container.db = cls.db
        cls.service = FirmwareService(
            database=cls.db,
            workspaces_dir=os.path.join(cls.temp_dir, "api_workspaces"),
            compiler_driver=MockCompilerDriver(),
        )
        system_container.firmware_service = cls.service

        app = create_app()
        cls.client = TestClient(app)

    @classmethod
    def tearDownClass(cls):
        cls.db.close()
        shutil.rmtree(cls.temp_dir, ignore_errors=True)

    def test_api_list_templates(self):
        response = self.client.get("/api/v1/firmware/templates")
        self.assertEqual(response.status_code, 200)
        templates = response.json()
        self.assertGreaterEqual(len(templates), 2)

    def test_api_get_template(self):
        response = self.client.get("/api/v1/firmware/templates/secure_firmata_wifi")
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["id"], "secure_firmata_wifi")
        self.assertIn("readme", data)

    def test_api_validate_config(self):
        payload = {
            "parameters": {
                "WIFI_SSID": "FarmWiFi",
                "WIFI_PASS": "ValidPass123",
                "NODE_AUTH_KEY": "valid_token_3030",
                "NODE_HOSTNAME": "node-01",
                "SERVER_PORT": 3030,
                "WATCHDOG_TIMEOUT_MS": 5000,
                "USE_TLS_SECURITY": "0",
            }
        }
        response = self.client.post(
            "/api/v1/firmware/templates/secure_firmata_wifi/validate", json=payload
        )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["valid"])

        # Static IP valid payload
        static_payload = {
            "parameters": {
                **payload["parameters"],
                "USE_STATIC_IP": "1",
                "STATIC_IP": "192.168.1.77",
                "GATEWAY_IP": "192.168.1.1",
                "SUBNET_MASK": "255.255.255.0",
            }
        }
        res_static_ok = self.client.post(
            "/api/v1/firmware/templates/secure_firmata_wifi/validate", json=static_payload
        )
        self.assertEqual(res_static_ok.status_code, 200)
        self.assertEqual(res_static_ok.json()["parameters"]["STATIC_IP"], "192.168.1.77")

        # Static IP mismatched gateway subnet returns 422
        bad_static_payload = {
            "parameters": {
                **payload["parameters"],
                "USE_STATIC_IP": "1",
                "STATIC_IP": "192.168.1.77",
                "GATEWAY_IP": "192.168.0.1",
                "SUBNET_MASK": "255.255.255.0",
            }
        }
        res_static_err = self.client.post(
            "/api/v1/firmware/templates/secure_firmata_wifi/validate", json=bad_static_payload
        )
        self.assertEqual(res_static_err.status_code, 422)

    def test_api_generate_and_compile(self):
        payload = {
            "parameters": {
                "WIFI_SSID": "FarmWiFi",
                "WIFI_PASS": "ValidPass123",
                "NODE_AUTH_KEY": "valid_token_3030",
                "NODE_HOSTNAME": "node-01",
                "SERVER_PORT": 3030,
                "WATCHDOG_TIMEOUT_MS": 5000,
                "USE_TLS_SECURITY": "0",
            }
        }
        # Generate
        gen_res = self.client.post(
            "/api/v1/firmware/templates/secure_firmata_wifi/generate", json=payload
        )
        self.assertEqual(gen_res.status_code, 200)
        build_id = gen_res.json()["id"]

        # Compile
        compile_res = self.client.post(
            f"/api/v1/firmware/builds/{build_id}/compile", json={"force_mock": True}
        )
        self.assertEqual(compile_res.status_code, 200)
        self.assertEqual(compile_res.json()["status"], "COMPILED")

        # Download Binary
        bin_res = self.client.get(f"/api/v1/firmware/builds/{build_id}/binary")
        self.assertEqual(bin_res.status_code, 200)
        self.assertEqual(bin_res.headers["content-type"], "application/octet-stream")

        # Download Source
        src_res = self.client.get(f"/api/v1/firmware/builds/{build_id}/source")
        self.assertEqual(src_res.status_code, 200)
        self.assertEqual(src_res.headers["content-type"], "application/zip")

        # History
        hist_res = self.client.get("/api/v1/firmware/history")
        self.assertEqual(hist_res.status_code, 200)
        self.assertGreaterEqual(hist_res.json()["total"], 1)


def _reference_elf2bin_crc8266(ldata: bytes) -> int:
    """Bit-by-bit reference crc8266 from Arduino ESP8266 elf2bin.py for test verification."""
    crc = 0xFFFFFFFF
    for byte in ldata:
        for mask in (0x80, 0x40, 0x20, 0x10, 0x08, 0x04, 0x02, 0x01):
            bit = crc & 0x80000000
            if (byte & mask) != 0:
                bit = 1 if bit == 0 else 0
            crc = (crc << 1) & 0xFFFFFFFF
            if bit != 0:
                crc = (crc ^ 0x04C11DB7) & 0xFFFFFFFF
    return crc


class TestZeroCompilerBinaryPatcher(unittest.IsolatedAsyncioTestCase):
    """Tests for the compiler-free ESP8266 binary patcher and PrebuiltPatcherDriver."""

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp()
        self.db_path = os.path.join(self.temp_dir, "test_patcher.db").replace("\\", "/")
        self.db = Database(f"sqlite:///{self.db_path}")
        self.prebuilt_dir = os.path.join(self.temp_dir, "prebuilt")
        self.workspaces_dir = os.path.join(self.temp_dir, "workspaces")

    def tearDown(self):
        self.db.close()
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    async def asyncSetUp(self):
        await self.db.initialize()

    def test_crc8266_matches_elf2bin_reference(self):
        from firmware.binary_patcher import build_synthetic_esp8266_binary, crc8266

        samples = [
            b"",
            b"TerraNode ESP8266",
            bytes(range(256)),
            build_synthetic_esp8266_binary(),
        ]
        for sample in samples:
            self.assertEqual(crc8266(sample), _reference_elf2bin_crc8266(sample))

    def test_pack_and_unpack_config_block(self):
        from firmware.binary_patcher import CONFIG_BLOCK_SIZE, pack_config_block, unpack_config_block

        # Static IP + TLS enabled
        block = pack_config_block(
            {
                "WIFI_SSID": "Invernadero_5G",
                "WIFI_PASS": "ClaveUltraSecreta!99",
                "NODE_AUTH_KEY": "tok_auth_abc123",
                "NODE_HOSTNAME": "nodo-norte-01",
                "USE_STATIC_IP": "1",
                "STATIC_IP": "192.168.1.99",
                "GATEWAY_IP": "192.168.1.1",
                "SUBNET_MASK": "255.255.255.0",
                "SERVER_PORT": 3035,
                "WATCHDOG_TIMEOUT_MS": 12000,
                "USE_TLS_SECURITY": "1",
            }
        )
        self.assertEqual(len(block), CONFIG_BLOCK_SIZE)
        decoded = unpack_config_block(block)
        self.assertTrue(decoded["crc32_valid"])
        self.assertTrue(decoded["use_static_ip"])
        self.assertTrue(decoded["use_tls"])
        self.assertEqual(decoded["wifi_ssid"], "Invernadero_5G")
        self.assertEqual(decoded["wifi_pass"], "ClaveUltraSecreta!99")
        self.assertEqual(decoded["node_auth_key"], "tok_auth_abc123")
        self.assertEqual(decoded["node_hostname"], "nodo-norte-01")
        self.assertEqual(decoded["static_ip"], "192.168.1.99")
        self.assertEqual(decoded["gateway_ip"], "192.168.1.1")
        self.assertEqual(decoded["subnet_mask"], "255.255.255.0")
        self.assertEqual(decoded["server_port"], 3035)
        self.assertEqual(decoded["watchdog_timeout_ms"], 12000)

        # DHCP clears static IP strings even if present in dict
        dhcp_block = pack_config_block(
            {
                "WIFI_SSID": "FarmDHCP",
                "USE_STATIC_IP": "0",
                "STATIC_IP": "192.168.1.99",
                "GATEWAY_IP": "192.168.1.1",
                "SUBNET_MASK": "255.255.255.0",
            }
        )
        dhcp_decoded = unpack_config_block(dhcp_block)
        self.assertFalse(dhcp_decoded["use_static_ip"])
        self.assertEqual(dhcp_decoded["static_ip"], "")
        self.assertEqual(dhcp_decoded["gateway_ip"], "")
        self.assertEqual(dhcp_decoded["subnet_mask"], "")

        # Rejects oversized SSID (>= 64 bytes)
        with self.assertRaises(ValueError):
            pack_config_block({"WIFI_SSID": "A" * 64})

    def test_inspect_and_patch_esp8266_binary(self):
        from firmware.binary_patcher import (
            CONFIG_BLOCK_SIZE,
            build_synthetic_esp8266_binary,
            inspect_esp8266_binary,
            patch_esp8266_binary,
            unpack_config_block,
        )

        # Rejects MockCompilerDriver output
        mock_info = inspect_esp8266_binary(b"TERRANODE_FIRMWARE_HEADER\x00" + b"\x00" * 1024)
        self.assertFalse(mock_info.valid_esp8266)
        self.assertIn("simulado", (mock_info.error or "").lower())

        # Valid synthetic base image
        base_bin = build_synthetic_esp8266_binary()
        base_info = inspect_esp8266_binary(base_bin)
        self.assertTrue(base_info.valid_esp8266)
        self.assertTrue(base_info.crc_valid)
        self.assertTrue(base_info.xor_valid)
        self.assertTrue(base_info.has_config_block)
        self.assertIsNotNone(base_info.config_offset)

        # Corruption detection
        corrupted = bytearray(base_bin)
        corrupted[base_info.config_offset + 50] ^= 0xFF
        corrupt_info = inspect_esp8266_binary(corrupted)
        self.assertFalse(corrupt_info.crc_valid)
        self.assertFalse(corrupt_info.xor_valid)

        # First patch
        patched_1 = patch_esp8266_binary(
            base_bin,
            {
                "WIFI_SSID": "TerraWiFi_A",
                "WIFI_PASS": "SuperPassA123",
                "NODE_AUTH_KEY": "auth_key_alpha_99",
                "NODE_HOSTNAME": "nodo-a",
                "USE_STATIC_IP": "1",
                "STATIC_IP": "192.168.10.50",
                "GATEWAY_IP": "192.168.10.1",
                "SUBNET_MASK": "255.255.255.0",
                "SERVER_PORT": 3030,
                "WATCHDOG_TIMEOUT_MS": 9000,
            },
        )
        self.assertEqual(len(patched_1), len(base_bin))
        info_1 = inspect_esp8266_binary(patched_1)
        self.assertTrue(info_1.valid_esp8266)
        self.assertTrue(info_1.crc_valid)
        self.assertTrue(info_1.xor_valid)
        self.assertEqual(info_1.config_offset, base_info.config_offset)
        dec_1 = unpack_config_block(
            patched_1[info_1.config_offset : info_1.config_offset + CONFIG_BLOCK_SIZE]
        )
        self.assertTrue(dec_1["crc32_valid"])
        self.assertEqual(dec_1["wifi_ssid"], "TerraWiFi_A")
        self.assertEqual(dec_1["static_ip"], "192.168.10.50")

        # Second patch (re-patching an already patched binary is idempotent)
        patched_2 = patch_esp8266_binary(
            patched_1,
            {
                "WIFI_SSID": "TerraWiFi_B",
                "WIFI_PASS": "SuperPassB456",
                "NODE_AUTH_KEY": "auth_key_beta_88",
                "NODE_HOSTNAME": "nodo-b",
                "USE_STATIC_IP": "0",
                "SERVER_PORT": 4040,
                "WATCHDOG_TIMEOUT_MS": 15000,
            },
        )
        info_2 = inspect_esp8266_binary(patched_2)
        self.assertTrue(info_2.crc_valid)
        self.assertTrue(info_2.xor_valid)
        dec_2 = unpack_config_block(
            patched_2[info_2.config_offset : info_2.config_offset + CONFIG_BLOCK_SIZE]
        )
        self.assertEqual(dec_2["wifi_ssid"], "TerraWiFi_B")
        self.assertEqual(dec_2["server_port"], 4040)
        self.assertFalse(dec_2["use_static_ip"])
        self.assertEqual(dec_2["static_ip"], "")

    async def test_default_service_zero_compiler_lifecycle(self):
        """Verify default FirmwareService never fakes binaries and patches cleanly once prebuilt is installed."""
        from firmware.binary_patcher import (
            CONFIG_BLOCK_SIZE,
            build_synthetic_esp8266_binary,
            inspect_esp8266_binary,
            unpack_config_block,
        )
        from firmware.compilation.prebuilt_patcher import PrebuiltPatcherDriver

        service = FirmwareService(
            database=self.db,
            workspaces_dir=self.workspaces_dir,
            prebuilt_dir=self.prebuilt_dir,
        )
        self.assertIsInstance(service.compiler, PrebuiltPatcherDriver)

        params = {
            "WIFI_SSID": "MiRedCampo",
            "WIFI_PASS": "SecretoWiFi2026!",
            "NODE_AUTH_KEY": "mi_token_privado_terranode",
            "NODE_HOSTNAME": "nodemcu-solar",
            "USE_STATIC_IP": "1",
            "STATIC_IP": "192.168.1.180",
            "GATEWAY_IP": "192.168.1.1",
            "SUBNET_MASK": "255.255.255.0",
            "SERVER_PORT": 3030,
            "WATCHDOG_TIMEOUT_MS": 10000,
            "USE_TLS_SECURITY": "0",
        }
        build = await service.generate_build("secure_firmata_wifi", params)
        build_id = build["id"]

        # 1. Without prebuilt base binary, compile MUST fail cleanly (no silent mock fallback)
        failed = await service.compile_build(build_id)
        self.assertEqual(failed["status"], "FAILED")
        self.assertIn("PREBUILT_BINARY_MISSING", failed["status_message"])
        self.assertIsNone(service.get_binary_path(build_id))

        # 2. Install valid prebuilt universal binary and retry the SAME build
        installed = service.install_prebuilt_binary(
            "secure_firmata_wifi", build_synthetic_esp8266_binary()
        )
        self.assertTrue(installed["available"])
        self.assertTrue(installed["crc_valid"])

        compiled = await service.compile_build(build_id)
        self.assertEqual(compiled["status"], "COMPILED")
        self.assertNotIn("SecretoWiFi2026!", compiled["compiler_output"])
        self.assertNotIn("mi_token_privado_terranode", compiled["compiler_output"])

        # 3. Verify patched binary on disk has real embedded parameters & valid checksums
        bin_path = service.get_binary_path(build_id)
        self.assertIsNotNone(bin_path)
        with open(bin_path, "rb") as f:
            raw = f.read()
        info = inspect_esp8266_binary(raw)
        self.assertTrue(info.valid_esp8266 and info.crc_valid and info.xor_valid and info.has_config_block)
        decoded = unpack_config_block(raw[info.config_offset : info.config_offset + CONFIG_BLOCK_SIZE])
        self.assertEqual(decoded["wifi_ssid"], "MiRedCampo")
        self.assertEqual(decoded["wifi_pass"], "SecretoWiFi2026!")
        self.assertEqual(decoded["node_auth_key"], "mi_token_privado_terranode")
        self.assertEqual(decoded["static_ip"], "192.168.1.180")


class TestPrebuiltFirmwareApiEndpoints(unittest.TestCase):
    """Test zero-compiler prebuilt binary management and real patching REST endpoints."""

    @classmethod
    def setUpClass(cls):
        cls.temp_dir = tempfile.mkdtemp()
        cls.db_path = os.path.join(cls.temp_dir, "test_api_prebuilt.db").replace("\\", "/")
        cls.db = Database(f"sqlite:///{cls.db_path}")

        import asyncio
        asyncio.run(cls.db.initialize())

        system_container.db = cls.db
        cls.service = FirmwareService(
            database=cls.db,
            workspaces_dir=os.path.join(cls.temp_dir, "api_prebuilt_workspaces"),
            prebuilt_dir=os.path.join(cls.temp_dir, "api_prebuilt_bins"),
        )
        system_container.firmware_service = cls.service

        app = create_app()
        cls.client = TestClient(app)

    @classmethod
    def tearDownClass(cls):
        cls.db.close()
        shutil.rmtree(cls.temp_dir, ignore_errors=True)

    def test_prebuilt_status_upload_patch_and_download(self):
        from firmware.binary_patcher import (
            CONFIG_BLOCK_SIZE,
            build_synthetic_esp8266_binary,
            inspect_esp8266_binary,
            unpack_config_block,
        )

        # 1. Initial status reports zero local compiler & missing prebuilt binaries
        res = self.client.get("/api/v1/firmware/prebuilt")
        self.assertEqual(res.status_code, 200)
        body = res.json()
        self.assertEqual(body["engine"], "prebuilt_binary_patcher")
        self.assertFalse(body["requires_local_compiler"])
        sec_status = next(t for t in body["templates"] if t["template_id"] == "secure_firmata_wifi")
        self.assertFalse(sec_status["available"])

        # 2. Reject invalid / mock upload with 422
        bad_up = self.client.post(
            "/api/v1/firmware/prebuilt/secure_firmata_wifi/upload",
            content=b"TERRANODE_FIRMWARE_HEADER_FAKE",
            headers={"Content-Type": "application/octet-stream"},
        )
        self.assertEqual(bad_up.status_code, 422)

        # 3. Upload valid universal ESP8266 binary
        good_up = self.client.post(
            "/api/v1/firmware/prebuilt/secure_firmata_wifi/upload",
            content=build_synthetic_esp8266_binary(),
            headers={"Content-Type": "application/octet-stream"},
        )
        self.assertEqual(good_up.status_code, 200)
        self.assertTrue(good_up.json()["available"])

        # 4. Template endpoints reflect prebuilt readiness
        tpl_res = self.client.get("/api/v1/firmware/templates/secure_firmata_wifi")
        self.assertEqual(tpl_res.status_code, 200)
        self.assertTrue(tpl_res.json()["prebuilt"]["available"])

        # 5. Generate + real zero-compiler patch + download binary
        gen_res = self.client.post(
            "/api/v1/firmware/templates/secure_firmata_wifi/generate",
            json={
                "parameters": {
                    "WIFI_SSID": "GranjaAPI",
                    "WIFI_PASS": "ClaveAPI2026",
                    "NODE_AUTH_KEY": "token_api_987654",
                    "NODE_HOSTNAME": "nodo-api-01",
                    "USE_STATIC_IP": "1",
                    "STATIC_IP": "192.168.1.205",
                    "GATEWAY_IP": "192.168.1.1",
                    "SUBNET_MASK": "255.255.255.0",
                    "SERVER_PORT": 3030,
                    "WATCHDOG_TIMEOUT_MS": 8000,
                    "USE_TLS_SECURITY": "0",
                }
            },
        )
        self.assertEqual(gen_res.status_code, 200)
        build_id = gen_res.json()["id"]

        comp_res = self.client.post(
            f"/api/v1/firmware/builds/{build_id}/compile",
            json={"force_mock": False},
        )
        self.assertEqual(comp_res.status_code, 200)
        self.assertEqual(comp_res.json()["status"], "COMPILED")

        bin_res = self.client.get(f"/api/v1/firmware/builds/{build_id}/binary")
        self.assertEqual(bin_res.status_code, 200)
        raw = bin_res.content
        info = inspect_esp8266_binary(raw)
        self.assertTrue(info.valid_esp8266 and info.crc_valid and info.xor_valid and info.has_config_block)
        decoded = unpack_config_block(raw[info.config_offset : info.config_offset + CONFIG_BLOCK_SIZE])
        self.assertEqual(decoded["wifi_ssid"], "GranjaAPI")
        self.assertEqual(decoded["static_ip"], "192.168.1.205")
        self.assertEqual(decoded["node_auth_key"], "token_api_987654")

    def test_prebuilt_github_sync_rejects_invalid_repo(self):
        res = self.client.post(
            "/api/v1/firmware/prebuilt/sync",
            json={"repo": "https://evil.example.com/owner/repo", "tag": "firmware-latest"},
        )
        self.assertEqual(res.status_code, 422)


if __name__ == "__main__":
    unittest.main()
