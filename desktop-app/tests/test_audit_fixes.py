import os
import sys
import time
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "../app")))

from network_stabilizer.snapshot_manager import SnapshotManager
from network_stabilizer.tweaks_engine import TweaksEngine
from optimize.optimizer_service import terminate_processes
from sentinel.intervention_controller import InterventionController
from sentinel.models import SentinelMode
from sentinel.providers import OverlayMetricsProvider
from sentinel.safety_manager import SafetyManager
from sentinel.service import SentinelService


class TestInterventionControllerFixes:
    def test_unknown_string_intervention_fails_instead_of_mocking(self):
        ctrl = InterventionController()
        ctrl.set_mode(SentinelMode.ADVANCED)
        res = ctrl.request_intervention("totally_fake_action")
        assert res["status"] == "failed"
        assert res["system_changed"] is False
        assert "Unsupported" in res["reason"]

    def test_clear_standby_memory_dispatches_real_function(self):
        ctrl = InterventionController()
        ctrl.set_mode(SentinelMode.ADVANCED)
        with patch("optimize.optimizer_service.clear_standby_memory", return_value={"success": True, "freed_mb": 256}) as mock_fn:
            res = ctrl.request_intervention("clear_standby_memory")
        mock_fn.assert_called_once()
        assert res["status"] == "applied"
        assert res["system_changed"] is True
        assert res["details"]["freed_mb"] == 256

    def test_trim_all_working_sets_dispatches_real_function(self):
        ctrl = InterventionController()
        ctrl.set_mode(SentinelMode.ADVANCED)
        with patch("optimize.optimizer_service.trim_all_working_sets", return_value={"trimmed": 4, "skipped": 1, "freed_mb": 80}) as mock_fn:
            res = ctrl.request_intervention("trim_all_working_sets", {"exclude_pids": [123]})
        mock_fn.assert_called_once_with(exclude_pids=[123])
        assert res["status"] == "applied"
        assert res["system_changed"] is True
        assert res["details"]["trimmed"] == 4

    def test_safety_manager_blocks_unsafe_conditions(self):
        sm = SafetyManager()
        assert sm.is_safe_to_intervene({}, "clear_standby_memory") is True
        assert sm.is_safe_to_intervene({"thermal_throttling": True}, "clear_standby_memory") is False
        assert sm.is_safe_to_intervene({"cpu_temp": 98.0}, "lower_background_priority") is False
        assert sm.is_safe_to_intervene({"ram_usage": 12.0}, "trim_all_working_sets") is False

        ctrl = InterventionController()
        ctrl.set_mode(SentinelMode.ADVANCED)
        res = ctrl.request_intervention("clear_standby_memory", {"metrics": {"cpu_temp": 97.0}})
        assert res["status"] == "blocked"


class TestMetricsHealthAndProvidersFixes:
    def test_get_metrics_health_handles_string_fps_and_reads_telemetry(self):
        svc = SentinelService.get_instance()
        mock_collector = MagicMock()
        mock_collector.snapshot = {
            "fps": "FPS: 144.0",
            "raw_fps": 144.0,
            "timestamp": time.time(),
            "telemetry": {
                "frame_time_p50_ms": 6.9,
                "frame_time_p95_ms": 8.2,
                "frame_time_p99_ms": 10.0,
            },
        }
        with patch("overlay.metrics_collector.get_shared_metrics_collector", return_value=mock_collector):
            health = svc.get_metrics_health()

        assert health["fps"]["status"] == "measured"
        assert health["fps"]["value"] == 144.0
        assert health["frame_time_p50_ms"]["value"] == 6.9
        assert health["frame_time_p95_ms"]["value"] == 8.2
        assert health["frame_time_p99_ms"]["value"] == 10.0
        assert health["one_percent_low_fps"]["value"] == 100.0

    def test_overlay_metrics_provider_returns_snapshot_dict(self):
        with patch("overlay.metrics_collector.MetricsCollector") as mock_cls:
            mock_cls.return_value.snapshot = {"fps": None}
            prov = OverlayMetricsProvider()
            assert prov.get_metrics() == {"fps": None}


class TestNetworkAndOptimizerSafetyFixes:
    def test_snapshot_manager_initializes_safe_mode_attrs(self, tmp_path):
        sm = SnapshotManager(state_file_path=str(tmp_path / "state.json"))
        assert sm.in_safe_mode is False
        assert sm.recovery_path is None

    def test_capture_dns_settings_uses_env_var_and_no_get_dnsclient_bug(self):
        te = TweaksEngine()
        fake_proc = MagicMock(returncode=0, stdout='{"Mode":"manual","Addresses":"1.1.1.1,1.0.0.1"}')
        with patch("subprocess.run", return_value=fake_proc) as mock_run:
            res = te.capture_dns_settings("Wi-Fi'Test")

        assert res == {"success": True, "adapter": "Wi-Fi'Test", "mode": "manual", "servers": ["1.1.1.1", "1.0.0.1"]}
        called_cmd = mock_run.call_args[0][0]
        called_kwargs = mock_run.call_args[1]
        assert "Wi-Fi'Test" not in called_cmd[3]
        assert "$env:FPSOPT_ADP" in called_cmd[3]
        assert "Get-DnsClient " not in called_cmd[3]
        assert called_kwargs["env"]["FPSOPT_ADP"] == "Wi-Fi'Test"

    def test_terminate_processes_refuses_system_process(self):
        mock_proc = MagicMock()
        mock_proc.name.return_value = "svchost.exe"
        with patch("optimize.optimizer_service.psutil.Process", return_value=mock_proc):
            res = terminate_processes([123456])
        mock_proc.terminate.assert_not_called()
        assert res["failed"] == 1
        assert res["success"] == 0
