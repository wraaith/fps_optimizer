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
        assert sm.is_safe_to_intervene({"cpu_usage": 99.0}, "clear_standby_memory") is False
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
        mock_col = MagicMock()
        mock_col.snapshot = {"fps": None}
        with patch("overlay.metrics_collector.get_shared_metrics_collector", return_value=mock_col):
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


class TestAIBoostMonitoringFixes:
    def test_sample_ai_row_maps_snapshot_keys_and_handles_none(self):
        from optimize.ai_boost_service import AIBoostService
        svc = AIBoostService()
        mock_collector = MagicMock()
        mock_collector.snapshot = {"cpu_usage": 42.5, "ram_usage": 78.0}
        svc._collector = mock_collector

        row = svc._sample_ai_row()
        assert row["cpu_percent"] == 42.5
        assert row["mem_percent"] == 78.0
        assert isinstance(row["swap_percent"], float)
        assert row["disk_read_mb"] >= 0.0
        assert row["disk_write_mb"] >= 0.0

        # None values before first collector tick must not crash formatting
        mock_collector.snapshot = {"cpu_usage": None, "ram_usage": None}
        row_none = svc._sample_ai_row()
        assert row_none["cpu_percent"] == 0.0
        assert row_none["mem_percent"] == 0.0

    def test_monitor_only_records_observation_without_fake_action_count(self):
        from optimize.ai_boost_service import AIBoostService
        svc = AIBoostService()
        svc._state = "MONITORING"
        ctrl = InterventionController.get_instance()
        prev_mode = ctrl.mode
        ctrl.set_mode(SentinelMode.MONITOR_ONLY)
        try:
            svc._execute_actions(["CLEAR_STANDBY_MEMORY"], {"cpu_percent": 50.0, "mem_percent": 82.0})
            status = svc.get_status()
            assert status["state"] == "MONITORING"
            assert status["actions_taken"] == 0
            assert "CLEAR_STANDBY_MEMORY" in status["last_observation"]
            assert "Pressure noted" in status["status_msg"]
        finally:
            ctrl.set_mode(prev_mode)


class TestSecondAuditWaveFixes:
    def test_benchmark_session_does_not_fabricate_fps_or_baseline(self):
        from services.benchmark_logger import GameplaySession
        empty_s = GameplaySession("Test", "test.exe")
        rec = empty_s.finalize()
        assert rec["avg_fps"] is None
        assert rec["fps_gain"] is None
        assert rec["fps_gain_pct"] is None
        assert rec["stability_score"] is None
        assert rec["is_estimated"] is False

        no_base = GameplaySession("Test", "test.exe")
        for _ in range(10):
            no_base.add_sample(100.0)
        rec2 = no_base.finalize()
        assert rec2["baseline_fps"] is None
        assert rec2["avg_fps"] == 100.0
        assert rec2["fps_gain"] is None

    def test_predictor_empty_string_similarity_is_zero(self):
        from services.predictor import _string_similarity
        assert _string_similarity("", "RTX 4070") == 0.0
        assert _string_similarity("RTX 4070", "") == 0.0

    def test_rust_framebuffer_min_zero_no_panic_and_exact_fps(self):
        import fps_optimizer_native as native
        buf = native.FrameBuffer(window_seconds=2.0, min_valid_frames=0, min_elapsed_seconds=0.0)
        assert buf.compute_metrics() == (False, None, None, None, None)

        buf2 = native.FrameBuffer(window_seconds=2.0, min_valid_frames=10, min_elapsed_seconds=0.5)
        for i in range(60):
            buf2.push_frame(10.0, i * 0.01)  # starts at 0.0!
        ready, fps, p50, _, _ = buf2.compute_metrics()
        assert ready is True
        assert fps == 100.0
        assert p50 == 10.0

    def test_process_cleanup_refuses_without_token_manager(self):
        from sentinel.interventions.legacy_interventions import ProcessCleanupIntervention
        pci = ProcessCleanupIntervention(token_manager=None)
        mock_proc = MagicMock()
        mock_proc.pid = 4242
        mock_proc.name.return_value = "chrome.exe"
        mock_proc.exe.return_value = "C:\\chrome.exe"
        mock_proc.create_time.return_value = 100.0
        with patch("psutil.Process", return_value=mock_proc):
            res = pci.execute({
                "legacy_mode": True,
                "dry_run": False,
                "targets": [{"pid": 4242, "token": "forged_nonempty_token"}],
            })
        assert res.status == "blocked"
        mock_proc.terminate.assert_not_called()

    def test_bufferbloat_offline_returns_na_instead_of_fake_a_plus(self):
        from network_stabilizer.diagnostics_engine import DiagnosticsEngine
        de = DiagnosticsEngine()
        offline = {"samples_count": 0, "median_ms": 0.0}
        with patch.object(de, "ping_target_bounded", return_value=offline):
            res = de.run_controlled_bufferbloat_test()
        assert res["grade"] == "N/A"
        assert res["rating"] == "Unavailable"

    def test_timer_manager_context_and_source_end(self):
        from sentinel.managers.timer_manager import TimerManager, TimerContext
        tm = TimerManager()
        assert tm.begin(TimerContext(source="unit", resolution_ms=1)) is True
        assert tm.end("other_source") is False
        assert tm.end("unit") is True
        assert tm.owns_timer is False

    def test_network_view_apply_and_restore_states_and_combined_tab(self):
        import customtkinter as ctk
        from ui.network_view import NetworkView

        root = ctk.CTk()
        root.withdraw()
        try:
            view = NetworkView(root)
            assert view.tab_keys == ["overview", "tweaks"]

            # No active changes -> Apply enabled, Restore disabled
            view.feature.snapshots.load_applied_changes = lambda: []
            view.feature.snapshots.get_change_log = lambda: []
            view._sync_tweak_states()
            assert view.apply_safe_btn.cget("state") == "normal"
            assert view.apply_safe_btn.cget("text") == "Apply Safe Tweaks"
            assert view.restore_btn.cget("state") == "disabled"
            assert view.restore_btn.cget("text") == "Nothing to Restore"

            # Safe tweaks applied -> Apply locked as Applied ✓, Restore enabled
            view.feature.snapshots.load_applied_changes = lambda: [
                {"category": "power_plan", "setting": "Power Scheme", "status": "verified"}
            ]
            view._sync_tweak_states()
            assert view.apply_safe_btn.cget("state") == "disabled"
            assert view.apply_safe_btn.cget("text") == "Applied ✓"
            assert view.restore_btn.cget("state") == "normal"
            assert view.restore_btn.cget("text") == "Restore Previous Settings"

            # After destroy, widget is genuinely destroyed (no SafeViewMixin leak)
            view.destroy()
            assert view._is_destroyed is True
            assert view.winfo_exists() == 0
        finally:
            root.destroy()

    def test_manual_game_selection_and_running_list(self, tmp_path):
        from optimize.ai_boost_service import AIBoostService
        svc = AIBoostService()
        svc._SELECTED_GAME_FILE = str(tmp_path / "selected_game.json")
        svc.set_manual_game("C:\\Games\\MyGame.exe")
        assert svc._load_selected_game() == "C:\\Games\\MyGame.exe"

        fake_proc = MagicMock()
        fake_proc.pid = 7777
        fake_proc.info = {"pid": 7777, "name": "MyGame.exe", "exe": "C:\\Games\\MyGame.exe"}
        with patch("psutil.process_iter", return_value=[fake_proc]):
            match = svc._get_manual_game_process()
        assert match is not None and match["pid"] == 7777

        svc.clear_manual_game()
        assert svc._load_selected_game() is None
        assert svc._get_manual_game_process() is None
